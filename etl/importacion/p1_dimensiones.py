"""Paso 1 de la importacion inicial: dimensiones.

  - fechas de inicio y terminacion de los proyectos   -> core.dim_proyecto
  - etapas (con fecha de lanzamiento)                 -> core.dim_etapa
  - torres (con etapa y estado de obra)               -> core.dim_torre
  - unidades (clave normalizada, area)                -> core.dim_unidad
  - asesores (con id de usuario de SmartHome)         -> core.dim_asesor
  - etapas de venta de SmartHome                      -> core.cat_etapa_venta

Todo con "insertar o actualizar": correrlo varias veces no duplica datos.
"""
import re
from collections import Counter

import pandas as pd

from comun import normalizar as nz
from etl.importacion import fuentes

ESTADOS_TORRE = {"lanzado": "LANZADO", "enconstruccion": "EN_CONSTRUCCION",
                 "terminada": "TERMINADA", "porlanzar": "POR_LANZAR"}


def _fecha(valor):
    return None if nz.vacio(valor) else pd.Timestamp(valor).date()


def _fechas_proyecto(con, cfg, corrida, resolver):
    with corrida.paso("dimensiones: fechas de los proyectos") as info:
        df = fuentes.fechas_proyectos(cfg)
        n = 0
        for r in df.itertuples(index=False):
            pid = resolver(r.proyecto, "proyeccion")
            if pid is None:
                continue
            con.execute(
                "UPDATE core.dim_proyecto SET fecha_inicio = %s, fuente_fecha_inicio = %s, fecha_terminacion = %s "
                "WHERE proyecto_id = %s",
                (_fecha(r.fecha_inicio), r.fuente_inicio, _fecha(r.fecha_terminacion), pid))
            n += 1
        info["leidas"], info["escritas"] = len(df), n


def _etapas(con, cfg, corrida, resolver):
    """Crea las etapas y devuelve {(proyecto_id, torre): etapa_id} segun la proyeccion."""
    with corrida.paso("dimensiones: etapas") as info:
        proy = fuentes.proyeccion_etapas(cfg)
        lanz = fuentes.lanzamiento_etapas(cfg)
        fechas_lanz = {}
        for r in lanz.itertuples(index=False):
            pid = resolver(r.proyecto, "proyeccion")
            if pid is not None and not nz.vacio(r.fecha_lanzamiento):
                fechas_lanz[(pid, nz.espacios(r.etapa).upper())] = pd.Timestamp(r.fecha_lanzamiento + "-01").date()

        torre_etapa, conflictos, n = {}, [], 0
        for r in proy.itertuples(index=False):
            pid = resolver(r.proyecto, "proyeccion")
            if pid is None or nz.vacio(r.etapa):
                continue
            nombre = nz.espacios(r.etapa).upper()
            numero = int(m.group()) if (m := re.search(r"\d+", nombre)) else None
            etapa_id = con.execute(
                "INSERT INTO core.dim_etapa (proyecto_id, numero, nombre, fecha_lanzamiento) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (proyecto_id, nombre) DO UPDATE SET numero = excluded.numero, "
                "  fecha_lanzamiento = coalesce(excluded.fecha_lanzamiento, core.dim_etapa.fecha_lanzamiento) "
                "RETURNING etapa_id",
                (pid, numero, nombre, fechas_lanz.get((pid, nombre)))).fetchone()[0]
            n += 1
            for t in re.findall(r"T\s*(\d+)", str(r.torres or "").upper()):
                clave = (pid, int(t))
                if clave in torre_etapa and torre_etapa[clave] != etapa_id:
                    conflictos.append(clave)
                    continue
                torre_etapa[clave] = etapa_id
        if conflictos:
            corrida.advertir(f"torres asignadas a mas de una etapa en la proyeccion (se deja la primera): {conflictos}")
        info["leidas"], info["escritas"] = len(proy), n
        return torre_etapa


def _torres_y_unidades(con, cfg, corrida, resolver, torre_etapa):
    with corrida.paso("dimensiones: torres y unidades") as info:
        # Unidades de todas las fuentes. ventas.csv va primero: de ahi salen area y codigo SmartHome.
        ventas = fuentes.ventas_smarthome(cfg).rename(columns={"project": "proyecto", "module": "modulo"})
        otras = pd.concat([fuentes.fotos_para_dimensiones(cfg)[["proyecto", "modulo"]],
                           fuentes.clientes_actual_para_dimensiones(cfg)[["proyecto", "modulo"]],
                           fuentes.referencia_unidades(cfg)], ignore_index=True).drop_duplicates()
        todas = pd.concat([ventas[["proyecto", "modulo", "area"]], otras.assign(area=None)], ignore_index=True)

        unidades = {}                        # (pid, clave) -> dict
        for r in todas.itertuples(index=False):
            pid = resolver(r.proyecto, "smarthome")
            u = nz.unidad(r.modulo)
            if pid is None or u is None:
                continue
            actual = unidades.setdefault((pid, u.clave), {"u": u, "codigo": None, "area": None})
            if actual["codigo"] is None and not nz.vacio(r.area):
                actual["codigo"], actual["area"] = nz.espacios(r.modulo), float(r.area)
            elif actual["codigo"] is None:
                actual["codigo"] = nz.espacios(r.modulo)

        # Estado de obra por torre (EstadoProyectos.xlsx)
        estados = {}
        for r in fuentes.estado_torres(cfg).itertuples(index=False):
            pid = resolver(r.PROYECTO, "obra")
            estado = ESTADOS_TORRE.get(re.sub(r"\s+", "", str(r.ESTADO)).lower())
            if pid is None or nz.vacio(r.TORRE):
                continue
            if estado is None:
                corrida.advertir(f"estado de torre no reconocido: {r.ESTADO!r}")
            estados[(pid, int(r.TORRE))] = estado

        # Torres: de las unidades, del estado de obra y de la proyeccion
        torres = ({(pid, d["u"].torre) for (pid, _), d in unidades.items() if d["u"].torre is not None}
                  | set(estados) | set(torre_etapa))
        with con.cursor() as cur:
            cur.executemany(
                "INSERT INTO core.dim_torre (proyecto_id, numero, etapa_id, estado) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (proyecto_id, numero) DO UPDATE SET "
                "  etapa_id = coalesce(excluded.etapa_id, core.dim_torre.etapa_id), "
                "  estado   = coalesce(excluded.estado,   core.dim_torre.estado)",
                [(pid, t, torre_etapa.get((pid, t)), estados.get((pid, t))) for pid, t in sorted(torres)])
        torre_id = {(p, n): i for i, p, n in con.execute("SELECT torre_id, proyecto_id, numero FROM core.dim_torre")}

        with con.cursor() as cur:
            cur.executemany(
                "INSERT INTO core.dim_unidad (proyecto_id, torre_id, tipo, numero, clave, codigo_smarthome, area, es_unidad) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (proyecto_id, clave) DO UPDATE SET "
                "  torre_id = excluded.torre_id, tipo = excluded.tipo, numero = excluded.numero, "
                "  codigo_smarthome = coalesce(excluded.codigo_smarthome, core.dim_unidad.codigo_smarthome), "
                "  area = coalesce(excluded.area, core.dim_unidad.area), es_unidad = excluded.es_unidad",
                [(pid, torre_id.get((pid, d["u"].torre)) if d["u"].torre is not None else None,
                  d["u"].tipo, d["u"].numero, clave, d["codigo"], d["area"], d["u"].tipo != "OTRO")
                 for (pid, clave), d in sorted(unidades.items())])

        codigo = dict(con.execute("SELECT proyecto_id, codigo FROM core.dim_proyecto").fetchall())
        otros = Counter(clave for (_, clave), d in unidades.items() if d["u"].tipo == "OTRO")
        if otros:
            print(f"   registros que no son unidades (tipo OTRO): {dict(otros)}")
        sin_etapa = {}
        for pid, t in sorted(torres):
            if (pid, t) not in torre_etapa:
                sin_etapa.setdefault(codigo[pid], []).append(t)
        if sin_etapa:
            print("   torres sin etapa en la proyeccion:")
            for cod, ts in sorted(sin_etapa.items()):
                print(f"     {cod}: torres {ts}")
        print("   unidades por proyecto (APTO/CASA):")
        por_proyecto = Counter(codigo[pid] for (pid, _), d in unidades.items() if d["u"].tipo != "OTRO")
        for cod, n in sorted(por_proyecto.items()):
            print(f"     {cod}: {n}")
        info["leidas"], info["escritas"] = len(todas), len(unidades)
        print(f"   torres: {len(torres)}  unidades: {len(unidades)}")


def _asesores(con, cfg, corrida):
    with corrida.paso("dimensiones: asesores") as info:
        nombres = pd.concat([fuentes.fotos_para_dimensiones(cfg).get("asesor", pd.Series(dtype=str)),
                             fuentes.clientes_actual_para_dimensiones(cfg)["asesor"]]).dropna()
        unicos = {}                          # MAYUSCULAS -> nombre tal como aparece primero
        for n in nombres:
            if not nz.vacio(n):
                unicos.setdefault(nz.espacios(n).upper(), nz.espacios(n))

        usuarios = fuentes.usuarios_smarthome(cfg)
        id_por_nombre = {}
        for r in usuarios.itertuples(index=False):
            clave = nz.espacios(f"{r.firstName or ''} {r.lastName or ''}").upper()
            id_por_nombre.setdefault(clave, r.userId)

        with con.cursor() as cur:
            cur.executemany(
                "INSERT INTO core.dim_asesor (nombre, id_smarthome) VALUES (%s, %s) "
                "ON CONFLICT (nombre) DO UPDATE SET "
                "  id_smarthome = coalesce(core.dim_asesor.id_smarthome, excluded.id_smarthome)",
                [(nombre, id_por_nombre.get(clave)) for clave, nombre in sorted(unicos.items())])
        con_id = sum(1 for clave in unicos if clave in id_por_nombre)
        print(f"   asesores: {len(unicos)}  con id de SmartHome: {con_id}")
        info["leidas"], info["escritas"] = len(nombres), len(unicos)


def _etapas_venta(con, cfg, corrida):
    with corrida.paso("dimensiones: etapas de venta") as info:
        valores = pd.concat([fuentes.fotos_para_dimensiones(cfg)["etapa_venta"],
                             fuentes.clientes_actual_para_dimensiones(cfg)["etapa_venta"],
                             fuentes.ventas_smarthome(cfg)["stage"]]).dropna()
        unicos = sorted({nz.espacios(v) for v in valores if not nz.vacio(v)})
        with con.cursor() as cur:
            cur.executemany("INSERT INTO core.cat_etapa_venta (nombre) VALUES (%s) ON CONFLICT (nombre) DO NOTHING",
                            [(v,) for v in unicos])
        info["leidas"], info["escritas"] = len(valores), len(unicos)


def ejecutar(con, cfg, corrida):
    resolver = nz.ResolverProyecto(con)
    _fechas_proyecto(con, cfg, corrida, resolver)
    torre_etapa = _etapas(con, cfg, corrida, resolver)
    _torres_y_unidades(con, cfg, corrida, resolver, torre_etapa)
    _asesores(con, cfg, corrida)
    _etapas_venta(con, cfg, corrida)
    if resolver.no_resueltos:
        print("\n   Nombres de proyecto ignorados (no estan en proyecto_alias):")
        for (fuente, alias), n in resolver.no_resueltos.most_common():
            print(f"     {n:>6}  [{fuente}] {alias}")
