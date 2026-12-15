"""Paso 2 de la importacion inicial: clientes, negocios, historia de estados y tramites.

Convierte las fotos data/historico/clientes_detallado_YYYYMMDD.parquet de PR-002 en:
  - core.dim_cliente            nombre, apellido y huella de la cedula (ultimo dato conocido)
  - core.hecho_negocio          un negocio por prospecto (ultimo dato conocido)
  - core.hecho_estado_negocio   historia: una fila nueva SOLO cuando algo cambia (SCD tipo 2)
  - core.hecho_tramite          hitos de subsidio/credito (radicado, aprobado, negado) con fecha

Reglas de la historia:
  - Si el prospecto no aparece en una foto, su estado se cierra en esa fecha; si reaparece, se abre otro.
  - Columnas que no existian en las fotos antiguas (asesor, unidades_atadas, credito negado...) quedan
    NULL (desconocido) en esos cortes.
  - La categoria de tramite se calcula con la matriz de 6_dashboard.py (MATRIZ_CATEGORIA); queda NULL
    en las fotos que no traen todas las marcas que necesita.

Al final reconstruye cada corte desde la historia y lo compara contra la foto original.
"""
from collections import Counter, defaultdict

import pandas as pd

from comun import normalizar as nz
from etl.importacion import fuentes

# Estados de cada tramite para la matriz (ver 6_dashboard._estado_tramite)
_MATRIZ = {
    ("NR", "NR"): "Sin Radicados",
    ("R", "NR"): "Pdt un Radicado", ("A", "NR"): "Pdt un Radicado", ("NR", "R"): "Pdt un Radicado",
    ("NR", "A"): "Pdt un Radicado",
    ("R", "R"): "Radicados", ("A", "R"): "Radicados", ("R", "A"): "Radicados",
    ("A", "A"): "Listo",
}
_COLS_CATEGORIA = ("subsidio", "credito", "subsidio_aprobado", "subsidio_radicado", "credito_aprobado", "credito_radicado")

# (tramite, estado, columna de fecha)
_HITOS = [("SUBSIDIO", "RADICADO", "fecha_subsidio_radicado"), ("SUBSIDIO", "APROBADO", "fecha_subsidio_aprobado"),
          ("CREDITO", "RADICADO", "fecha_credito_radicado"), ("CREDITO", "APROBADO", "fecha_credito_aprobado"),
          ("CREDITO", "NEGADO", "fecha_credito_negado")]

# Atributos de la historia, en el orden de las columnas de core.hecho_estado_negocio
_ATRIBUTOS = ("unidad_id", "etapa_venta_id", "asesor_id", "escriturado", "fecha_escritura_programada",
              "en_alcance_no_escriturado", "requiere_subsidio", "requiere_credito", "pago_6_cuotas",
              "categoria_tramite_id", "unidades_atadas",
              "anio_programado", "mes_programado", "subsidio_radicado", "subsidio_aprobado",
              "credito_radicado", "credito_aprobado", "credito_negado")
# Marcas de tramite por corte (en el orden de _ATRIBUTOS). Se cuentan tambien en la validacion.
_MARCAS = ("subsidio_radicado", "subsidio_aprobado", "credito_radicado", "credito_aprobado", "credito_negado")


def _bool(v):
    return None if pd.isna(v) else bool(int(v))


def _int(v):
    return None if pd.isna(v) else int(v)


def _texto(v):
    return None if nz.vacio(v) else nz.espacios(v)


def _fecha(v):
    if nz.vacio(v):
        return None
    f = pd.to_datetime(v, errors="coerce")
    return None if pd.isna(f) else f.date()


def _fecha_mdy(v):
    """Fechas de tramite 'M/D/AAAA' (verificado: el primer numero nunca pasa de 12)."""
    if nz.vacio(v):
        return None
    f = pd.to_datetime(str(v).strip(), format="%m/%d/%Y", errors="coerce")
    return None if pd.isna(f) else f.date()


def _estado_tramite(necesita, aprobado, radicado):
    if not necesita or aprobado:
        return "A"
    return "R" if radicado else "NR"


def _categoria(r, columnas):
    if not all(c in columnas for c in _COLS_CATEGORIA):
        return None
    vals = {c: (0 if pd.isna(r[c]) else int(r[c])) for c in _COLS_CATEGORIA}
    e_credito = _estado_tramite(vals["credito"] == 1, vals["credito_aprobado"] == 1, vals["credito_radicado"] == 1)
    e_subsidio = _estado_tramite(vals["subsidio"] == 1, vals["subsidio_aprobado"] == 1, vals["subsidio_radicado"] == 1)
    return _MATRIZ[(e_credito, e_subsidio)]


def ejecutar(con, cfg, corrida):
    resolver = nz.ResolverProyecto(con)
    unidad_id = {(p, c): i for i, p, c in con.execute("SELECT unidad_id, proyecto_id, clave FROM core.dim_unidad")}
    etapa_venta_id = {n: i for i, n in con.execute("SELECT etapa_venta_id, nombre FROM core.cat_etapa_venta")}
    asesor_id = {n.upper(): i for i, n in con.execute("SELECT asesor_id, nombre FROM core.dim_asesor")}
    categoria_id = {n: i for i, n in con.execute("SELECT categoria_tramite_id, nombre FROM core.cat_categoria_tramite")}
    tramite_id = {c: i for i, c in con.execute("SELECT tramite_id, codigo FROM core.cat_tramite")}
    estado_tramite_id = {c: i for i, c in con.execute("SELECT estado_tramite_id, codigo FROM core.cat_estado_tramite")}

    # ------------------------------------------------------------------ lectura de las fotos
    with corrida.paso("negocios: lectura de las fotos") as info:
        cliente = {}                 # id_prospecto -> {nombre, apellido, huella}
        negocio = {}                 # id_prospecto -> {proyecto_id, fecha_cierre, ...}
        estados = {}                 # fecha -> {id_prospecto: tupla de atributos}
        hitos = {}                   # (id_prospecto, tramite, estado) -> fecha (la de la foto mas reciente)
        resumen_fotos = {}           # fecha -> {proyecto_id: (prospectos, escriturados, en_alcance)}
        sin_unidad, sin_proyecto, filas = Counter(), Counter(), 0
        _proyectos_vistos = defaultdict(set)    # id_prospecto -> proyectos en los que aparecio

        for corte, df in fuentes.fotos_para_negocios(cfg):
            columnas = set(df.columns)
            estados[corte] = {}
            resumen = defaultdict(lambda: [0] * 9)
            for r in df.to_dict("records"):
                filas += 1
                pid = resolver(r["proyecto"], "smarthome")
                prospecto = r["id_prospecto"]
                if pid is None or nz.vacio(prospecto):
                    sin_proyecto[r["proyecto"]] += 1
                    continue
                # Cliente y negocio: el ultimo dato no vacio gana
                c = cliente.setdefault(prospecto, {})
                for campo in ("nombre", "apellido", "huella"):
                    if campo in r and not nz.vacio(r[campo]):
                        c[campo] = nz.espacios(r[campo])
                n = negocio.setdefault(prospecto, {})
                n["proyecto_id"] = pid
                _proyectos_vistos[prospecto].add(pid)
                for campo, valor in (("fecha_cierre", _fecha(r.get("fecha_cierre"))),
                                     ("fecha_escritura", _fecha(r.get("fecha_escritura"))),
                                     ("encargo", _texto(r.get("encargo"))),
                                     ("numero_escritura", _texto(r.get("numero_escritura")))):
                    if valor is not None:
                        n[campo] = valor
                # Estado en este corte
                u = nz.unidad(r.get("modulo"))
                uid = unidad_id.get((pid, u.clave)) if u else None
                if u and uid is None:
                    sin_unidad[(pid, u.clave)] += 1
                cat = _categoria(r, columnas)
                estados[corte][prospecto] = (
                    uid,
                    etapa_venta_id.get(_texto(r.get("etapa_venta"))),
                    asesor_id.get((_texto(r.get("asesor")) or "").upper()) if "asesor" in columnas else None,
                    _bool(r.get("escriturado")),
                    _fecha(r.get("fecha_escritura_programada")),
                    _bool(r.get("en_alcance_no_escriturado")),
                    _bool(r.get("subsidio")),
                    _bool(r.get("credito")),
                    _bool(r["pago_6_cuotas"]) if "pago_6_cuotas" in columnas else None,
                    categoria_id[cat] if cat else None,
                    _int(r["unidades_atadas"]) if "unidades_atadas" in columnas else None,
                    _int(r.get("escritura_programada_anio")),
                    _int(r.get("escritura_programada_mes")),
                    *(_bool(r[c]) if c in columnas else None for c in _MARCAS),
                )
                # Hitos de tramite
                for tramite, estado, col in _HITOS:
                    if col in columnas and (f := _fecha_mdy(r.get(col))) is not None:
                        hitos[(prospecto, tramite, estado)] = f
                # Resumen de la foto para la validacion: prospectos, escriturados, en alcance, cada
                # marca de tramite y una suma de control del periodo programado (anio*100 + mes)
                s = resumen[pid]
                s[0] += 1
                s[1] += int(_bool(r.get("escriturado")) or 0)
                s[2] += int(_bool(r.get("en_alcance_no_escriturado")) or 0)
                for k, c in enumerate(_MARCAS, start=3):
                    s[k] += int(_bool(r[c]) or 0) if c in columnas else 0
                anio, mes = _int(r.get("escritura_programada_anio")), _int(r.get("escritura_programada_mes"))
                s[8] += anio * 100 + mes if anio is not None and mes is not None else 0
            resumen_fotos[corte] = dict(resumen)
            print(f"   {corte}: {len(estados[corte])} prospectos")

        if sin_proyecto:
            corrida.advertir(f"filas con proyecto no reconocido (se ignoran): {dict(sin_proyecto)}")
        if sin_unidad:
            corrida.advertir(f"{len(sin_unidad)} unidades de las fotos no estan en dim_unidad (estado queda sin unidad)")
        info["leidas"], info["escritas"] = filas, None

    # ------------------------------------------------------------------ clientes
    with corrida.paso("negocios: clientes (nombre, apellido, huella)") as info:
        with con.cursor() as cur:
            cur.executemany(
                "INSERT INTO core.dim_cliente (id_prospecto, nombre, apellido, identificacion_huella) "
                "VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (id_prospecto) DO UPDATE SET nombre = excluded.nombre, apellido = excluded.apellido, "
                "  identificacion_huella = coalesce(excluded.identificacion_huella, core.dim_cliente.identificacion_huella), "
                "  actualizado_en = now()",
                [(p, c.get("nombre"), c.get("apellido"), c.get("huella")) for p, c in cliente.items()])
        cliente_id = dict(con.execute("SELECT id_prospecto, cliente_id FROM core.dim_cliente").fetchall())
        sin_huella = sum(1 for c in cliente.values() if not c.get("huella"))
        print(f"   clientes: {len(cliente)}  sin cedula (sin huella): {sin_huella}")
        info["leidas"], info["escritas"] = len(cliente), len(cliente)

    # ------------------------------------------------------------------ negocios
    with corrida.paso("negocios: hecho_negocio") as info:
        raw = fuentes.clientes_raw_negocio(cfg)
        extra = {}
        if not raw.empty:
            raw = raw.drop_duplicates("prospectId", keep="last")
            for r in raw.to_dict("records"):
                extra[r["prospectId"]] = (
                    _fecha(r.get("createdDate")),
                    _texto(r.get("moduleRegistrationNumber")),
                    None if pd.isna(r.get("offerPrice")) else float(r["offerPrice"]),
                    None if pd.isna(r.get("totalValue")) else float(r["totalValue"]),
                )
        with con.cursor() as cur:
            cur.executemany(
                "INSERT INTO core.hecho_negocio (cliente_id, proyecto_id, fecha_creacion, fecha_cierre, encargo, "
                "  numero_escritura, fecha_escritura, matricula, precio_oferta, valor_total) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (cliente_id) DO UPDATE SET proyecto_id = excluded.proyecto_id, "
                "  fecha_creacion = coalesce(excluded.fecha_creacion, core.hecho_negocio.fecha_creacion), "
                "  fecha_cierre = excluded.fecha_cierre, encargo = excluded.encargo, "
                "  numero_escritura = excluded.numero_escritura, fecha_escritura = excluded.fecha_escritura, "
                "  matricula = coalesce(excluded.matricula, core.hecho_negocio.matricula), "
                "  precio_oferta = coalesce(excluded.precio_oferta, core.hecho_negocio.precio_oferta), "
                "  valor_total = coalesce(excluded.valor_total, core.hecho_negocio.valor_total), "
                "  actualizado_en = now()",
                [(cliente_id[p], n["proyecto_id"], *(extra.get(p, (None, None, None, None))[:1]),
                  n.get("fecha_cierre"), n.get("encargo"), n.get("numero_escritura"), n.get("fecha_escritura"),
                  *extra.get(p, (None, None, None, None))[1:])
                 for p, n in negocio.items()])
        negocio_id = {p: i for p, i in con.execute(
            "SELECT c.id_prospecto, n.negocio_id FROM core.hecho_negocio n JOIN core.dim_cliente c USING (cliente_id)")}
        con_raw = sum(1 for p in negocio if p in extra)
        print(f"   negocios: {len(negocio)}  con datos del raw de SmartHome (precio, matricula): {con_raw}")
        if proyectos_por_prospecto := {p: s for p, s in _proyectos_vistos.items() if len(s) > 1}:
            print(f"   prospectos que cambiaron de proyecto entre fotos: {len(proyectos_por_prospecto)} "
                  "(hecho_negocio queda con el proyecto actual; la historia conserva la unidad de cada corte)")
        info["leidas"], info["escritas"] = len(negocio), len(negocio)

    # ------------------------------------------------------------------ historia de estados (SCD2)
    with corrida.paso("negocios: historia de estados") as info:
        cortes = sorted(estados)
        abiertos = {}                # id_prospecto -> (valido_desde, atributos)
        filas_scd = []
        for corte in cortes:
            presentes = estados[corte]
            for prospecto in list(abiertos):
                if prospecto not in presentes:                       # desaparecio: se cierra
                    desde, attrs = abiertos.pop(prospecto)
                    filas_scd.append((prospecto, desde, corte, attrs))
            for prospecto, attrs in presentes.items():
                actual = abiertos.get(prospecto)
                if actual is None:
                    abiertos[prospecto] = (corte, attrs)
                elif actual[1] != attrs:                             # cambio: se cierra y se abre otro
                    filas_scd.append((prospecto, actual[0], corte, actual[1]))
                    abiertos[prospecto] = (corte, attrs)
        filas_scd += [(p, desde, None, attrs) for p, (desde, attrs) in abiertos.items()]

        con.execute("DELETE FROM core.hecho_estado_negocio WHERE negocio_id = ANY(%s)", (list(negocio_id.values()),))
        with con.cursor() as cur:
            cur.executemany(
                f"INSERT INTO core.hecho_estado_negocio (negocio_id, valido_desde, valido_hasta, {', '.join(_ATRIBUTOS)}, corrida_id) "
                f"VALUES (%s, %s, %s, {', '.join(['%s'] * len(_ATRIBUTOS))}, %s)",
                [(negocio_id[p], desde, hasta, *attrs, corrida.id) for p, desde, hasta, attrs in filas_scd])
        fotos_filas = sum(len(v) for v in estados.values())
        print(f"   filas en las {len(cortes)} fotos: {fotos_filas}  ->  filas de historia: {len(filas_scd)} "
              f"({100 * len(filas_scd) / fotos_filas:.1f}%)")
        info["leidas"], info["escritas"] = fotos_filas, len(filas_scd)

    # ------------------------------------------------------------------ tramites
    with corrida.paso("negocios: tramites (hitos historicos)") as info:
        con.execute("DELETE FROM core.hecho_tramite WHERE fuente = 'historico' AND negocio_id = ANY(%s)",
                    (list(negocio_id.values()),))
        with con.cursor() as cur:
            cur.executemany(
                "INSERT INTO core.hecho_tramite (negocio_id, tramite_id, estado_tramite_id, fecha, fuente) "
                "VALUES (%s, %s, %s, %s, 'historico') ON CONFLICT DO NOTHING",
                [(negocio_id[p], tramite_id[t], estado_tramite_id[e], f) for (p, t, e), f in hitos.items()])
        por_tipo = Counter((t, e) for (_, t, e) in hitos)
        for (t, e), n in sorted(por_tipo.items()):
            print(f"   {t:<8} {e:<9} {n}")
        info["leidas"], info["escritas"] = len(hitos), len(hitos)

    # ------------------------------------------------------------------ validacion contra las fotos
    with corrida.paso("negocios: validacion (historia vs. fotos)") as info:
        # El proyecto de cada corte es el de la unidad en ese momento: algunos prospectos cambian
        # de proyecto en SmartHome conservando el mismo id (hecho_negocio guarda el proyecto actual).
        diferencias = 0
        for corte in cortes:
            dw = {pid: tuple(v) for pid, *v in con.execute(
                "SELECT coalesce(u.proyecto_id, n.proyecto_id), count(*), count(*) FILTER (WHERE e.escriturado), "
                "       count(*) FILTER (WHERE e.en_alcance_no_escriturado), "
                + "".join(f"count(*) FILTER (WHERE e.{c}), " for c in _MARCAS)
                + "       coalesce(sum(e.anio_programado * 100 + e.mes_programado), 0) "
                "FROM core.hecho_estado_negocio e JOIN core.hecho_negocio n USING (negocio_id) "
                "LEFT JOIN core.dim_unidad u ON u.unidad_id = e.unidad_id "
                "WHERE e.valido_desde <= %s AND (e.valido_hasta IS NULL OR e.valido_hasta > %s) "
                "GROUP BY 1", (corte, corte))}
            foto = {pid: tuple(v) for pid, v in resumen_fotos[corte].items()}
            if dw != foto:
                diferencias += 1
                for pid in sorted(set(dw) | set(foto)):
                    if dw.get(pid) != foto.get(pid):
                        print(f"   DIFERENCIA {corte} proyecto_id={pid}: DW={dw.get(pid)} foto={foto.get(pid)}")
        if diferencias:
            info["estado"] = "ADVERTENCIA"
            corrida.advertir(f"{diferencias} cortes no cuadran contra la foto original")
        else:
            print(f"   Los {len(cortes)} cortes cuadran exacto por proyecto: prospectos, escriturados, en alcance, "
                  "las 5 marcas de tramite y el periodo programado.")
        info["leidas"], info["escritas"] = len(cortes), None
