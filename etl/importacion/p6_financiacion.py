"""Paso 6: entidad del credito (core.hecho_financiacion, tipo_pago CREDITO) desde el API de SmartHome.

Solo para los negocios que la necesitan: los de proyectos con regla_meta.pasan_anio_siguiente =
'SEGUN_ENTIDAD' que en algun corte del anio estuvieron pendientes programados en ese anio (hoy
Cristales). Mismo criterio de PR-002 (arbol_meta_2026_v3.py):
  1. BITACORA: ultimo cambio del campo "banco del credito" ("Se ha cambiado el banco del credito de 'X'
     a 'Y'") o de la entidad de la cuota de credito del plan, segun la bitacora del cliente.
  2. CARTA: si la bitacora no lo tiene (o falla la consulta), el nombre de la carta de aprobacion
     del credito cargada en SmartHome (archivos de getSales; se ignoran cartas de cajas de compensacion
     y, si hay otras, las de preaprobacion).
La entidad se reconoce con los patrones de core.dim_entidad. Solo se guarda negocio, entidad, el
nombre del banco de la bitacora y la fuente: ni el texto de la bitacora ni el nombre de los archivos.
Requiere SMARTHOME_EMPRESA en .env. Cada ejecucion reemplaza lo cargado.
"""
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from comun.smarthome import ErrorSmartHome, SmartHome

HILOS = 3   # como PR-002 (MAX_WORKERS_RAFAGA_CORTA)
_RE_CAMBIO_BANCO = re.compile(r"banco del credito de '[^']*' a '([^']*)'", re.I)
_RE_CAMBIO_ENTIDAD_PLAN = re.compile(r"cuota Cr.dito Entidad: .+? a (.+?)\s*$", re.I)
_RE_CARTA_CAJA = re.compile(r"COMPENSAR|COLSUBSIDIO|CAFAM|SUBSIDIO", re.I)


def _banco_bitacora(eventos):
    """Ultimo valor del banco del credito segun la bitacora, o None."""
    cambios = []
    for e in eventos:
        texto = str(e.get("content") or "")
        for m in list(_RE_CAMBIO_BANCO.finditer(texto)) + list(_RE_CAMBIO_ENTIDAD_PLAN.finditer(texto)):
            cambios.append((str(e.get("date")), m.group(1).strip()))
    return max(cambios)[1] if cambios else None


def ejecutar(con, cfg, corrida):
    api = SmartHome(cfg.smarthome_empresa)
    # Todas las entidades: un credito tambien puede ser de una caja (ej. CAFAM) o de una fiduciaria
    entidades = [(i, re.compile(p, re.I)) for i, p in con.execute(
        "SELECT entidad_id, patron FROM core.dim_entidad ORDER BY orden")]
    nombre_entidad = dict(con.execute("SELECT entidad_id, nombre FROM core.dim_entidad").fetchall())

    def _entidad(texto):
        return next((i for i, patron in entidades if patron.search(texto or "")), None)

    def _entidad_carta(titulos):
        cartas = [t for t in titulos if re.search(r"APROB", t, re.I) and not _RE_CARTA_CAJA.search(t)]
        cartas = [t for t in cartas if not re.search(r"PRE.?APROB", t, re.I)] or cartas
        return next((e for e in map(_entidad, cartas) if e), None)

    with corrida.paso("financiacion: entidad del credito (bitacora y cartas de SmartHome)") as info:
        anio = con.execute("SELECT extract(year FROM max(valido_desde))::int FROM core.hecho_estado_negocio").fetchone()[0]
        candidatos = con.execute("""
            SELECT DISTINCT n.negocio_id, cl.id_prospecto, p.codigo, p.codigo_smarthome
            FROM core.hecho_estado_negocio e
            JOIN core.hecho_negocio n   ON n.negocio_id = e.negocio_id
            JOIN core.dim_cliente cl    ON cl.cliente_id = n.cliente_id
            LEFT JOIN core.dim_unidad u ON u.unidad_id = e.unidad_id
            JOIN core.dim_proyecto p    ON p.proyecto_id = coalesce(u.proyecto_id, n.proyecto_id)
            JOIN referencia.regla_meta r ON r.proyecto_id = p.proyecto_id AND r.anio = %(anio)s
                                         AND r.pasan_anio_siguiente = 'SEGUN_ENTIDAD'
            WHERE NOT coalesce(e.escriturado, false) AND e.anio_programado = %(anio)s
              AND (e.valido_hasta IS NULL OR e.valido_hasta > make_date(%(anio)s, 1, 1))
            ORDER BY 1""", {"anio": anio}).fetchall()
        print(f"   anio de la meta: {anio}  negocios a consultar: {len(candidatos)} "
              f"{dict(Counter(c[2] for c in candidatos))}")

        # Titulos de los archivos por prospecto (de getSales se toma solo el titulo; el resto se descarta)
        titulos = {}
        for codigo_sh in sorted({c[3] for c in candidatos}):
            for v in api.ventas(codigo_sh):
                titulos[v.get("prospectId")] = [str(f.get("title") or "") for f in (v.get("files") or [])
                                                if isinstance(f, dict)]

        def _consultar(c):
            negocio_id, prospecto, _, codigo_sh = c
            try:
                return negocio_id, _banco_bitacora(api.eventos(codigo_sh, prospecto)), False
            except ErrorSmartHome:
                return negocio_id, None, True

        with ThreadPoolExecutor(HILOS) as ex:
            bancos = list(ex.map(_consultar, candidatos))

        filas, fuentes_n, errores = [], Counter(), 0
        for (negocio_id, prospecto, codigo, _), (_, banco, error) in zip(candidatos, bancos):
            errores += error
            if banco:
                filas.append((negocio_id, _entidad(banco), banco, "BITACORA"))
            elif (e := _entidad_carta(titulos.get(prospecto, []))) is not None:
                filas.append((negocio_id, e, None, "CARTA"))
            else:
                continue
            fuentes_n[(codigo, filas[-1][3])] += 1

        con.execute("DELETE FROM core.hecho_financiacion WHERE tipo_pago = 'CREDITO'")
        with con.cursor() as cur:
            cur.executemany(
                "INSERT INTO core.hecho_financiacion (negocio_id, tipo_pago, entidad_id, entidad_texto, fuente, corrida_id) "
                "VALUES (%s, 'CREDITO', %s, %s, %s, %s)", [(*f, corrida.id) for f in filas])

        for (codigo, fuente), n in sorted(fuentes_n.items()):
            print(f"   {codigo:<24} {fuente:<9} {n}")
        sin = len(candidatos) - len(filas)
        print(f"   con entidad o banco: {len(filas)}  sin dato: {sin}")
        print(f"   entidades: {dict(Counter(nombre_entidad.get(f[1], 'NO RECONOCIDA') for f in filas).most_common())}")
        no_reconocidas = sorted({f[2] for f in filas if f[1] is None})
        if no_reconocidas:
            corrida.advertir(f"bancos de la bitacora sin entidad en core.dim_entidad: {no_reconocidas}")
        if errores:
            corrida.advertir(f"{errores} consultas de bitacora fallaron (se uso la carta si habia)")
        info["leidas"], info["escritas"] = len(candidatos), len(filas)
