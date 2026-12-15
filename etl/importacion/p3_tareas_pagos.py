"""Paso 3 de la importacion inicial: tareas y pagos de SmartHome (raw de PR-002).

  - core.hecho_tarea     una fila por (negocio, lista, tarea) con el ultimo valor conocido. Se leen
                         TODAS las cargas de getTasks: una tarea que ya no viene en la ultima carga
                         se conserva (ultima_carga dice hasta cuando se vio). Sin 'comments'.
  - core.hecho_tramite   hitos con fuente 'tarea', segun core.cat_tarea_tramite. Fecha = fin, si no
                         inicio, si no programada (mismo criterio que 5_no_escriturados_staging.py).
  - core.hecho_pago      plan de pagos y pagos de la carga MAS RECIENTE (se reemplaza completo).
                         La fuente no trae prospecto: se une por proyecto + unidad.

Al final valida: totales de pagos por proyecto contra el archivo, 'requiere subsidio/credito' de la
ultima foto contra los pagos, y los hitos de las fotos contra los de las tareas.
"""
import unicodedata
from collections import Counter

import numpy as np
import pandas as pd

from comun import normalizar as nz
from etl.importacion import fuentes

_CLAVE_TAREA = ["negocio_id", "lista", "tarea"]


def _texto(v):
    """Un solo espacio, sin espacios al borde y tildes en forma NFC (para comparar nombres exactos)."""
    return None if nz.vacio(v) else unicodedata.normalize("NFC", nz.espacios(v))


def _fechas(serie, formato):
    f = pd.to_datetime(serie.astype("string").str.strip(), format=formato, errors="coerce")
    return [None if pd.isna(x) else x.date() for x in f]


def ejecutar(con, cfg, corrida):
    negocio_id = {p.strip().lower(): i for p, i in con.execute(
        "SELECT c.id_prospecto, n.negocio_id FROM core.hecho_negocio n JOIN core.dim_cliente c USING (cliente_id)")}

    # ------------------------------------------------------------------ tareas
    with corrida.paso("tareas: hecho_tarea (todas las cargas)") as info:
        t = fuentes.tareas_smarthome(cfg)
        info["leidas"] = len(t)
        t["negocio_id"] = t["prospectId"].astype("string").str.strip().str.lower().map(negocio_id)
        sin_negocio = t.loc[t["negocio_id"].isna(), "prospectId"].nunique()
        t["lista"] = t["taskListName"].map(_texto)
        t["tarea"] = t["CompanyTask"].map(_texto)
        t = t.dropna(subset=_CLAVE_TAREA)
        t["carga"] = pd.to_datetime(t["raw_fecha_cargue"].astype("string"), format="%Y%m%d", errors="coerce")
        t["orden"] = np.arange(len(t))

        cargas = t.groupby(_CLAVE_TAREA)["carga"].agg(["min", "max"])
        # Ultimo valor: la carga mas reciente y, dentro de ella, la primera fila del archivo
        # (los pocos duplicados dentro de una carga se resuelven como en PR-002: gana el primero).
        ultimo = (t.sort_values(["carga", "orden"], ascending=[True, False], na_position="first")
                   .drop_duplicates(_CLAVE_TAREA, keep="last")
                   .set_index(_CLAVE_TAREA).join(cargas).reset_index())
        filas = list(zip(
            ultimo["negocio_id"].astype(int).tolist(),
            ultimo["prospectTaskListId"].map(_texto),
            ultimo["lista"], ultimo["tarea"],
            _fechas(ultimo["scheduleDate"], "%m/%d/%Y"),
            _fechas(ultimo["startDate"], "%m/%d/%Y"),
            _fechas(ultimo["endDate"], "%m/%d/%Y"),
            [None if pd.isna(x) else x.date() for x in ultimo["min"]],
            [None if pd.isna(x) else x.date() for x in ultimo["max"]],
        ))
        with con.cursor() as cur:
            cur.executemany(
                "INSERT INTO core.hecho_tarea (negocio_id, id_lista_smarthome, lista, tarea, fecha_programada, "
                "  fecha_inicio, fecha_fin, primera_carga, ultima_carga) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (negocio_id, lista, tarea) DO UPDATE SET "
                "  id_lista_smarthome = excluded.id_lista_smarthome, fecha_programada = excluded.fecha_programada, "
                "  fecha_inicio = excluded.fecha_inicio, fecha_fin = excluded.fecha_fin, "
                "  primera_carga = least(core.hecho_tarea.primera_carga, excluded.primera_carga), "
                "  ultima_carga = greatest(core.hecho_tarea.ultima_carga, excluded.ultima_carga), "
                "  actualizado_en = now()",
                filas)

        ultima_carga = t["carga"].max()
        vigentes = int((ultimo["max"] == ultima_carga).sum())
        print(f"   filas leidas: {info['leidas']}  cargas: {t['raw_fecha_cargue'].nunique()}  "
              f"(ultima {ultima_carga:%Y-%m-%d})")
        print(f"   tareas (negocio, lista, tarea): {len(filas)}  en la ultima carga: {vigentes}  "
              f"solo en cargas anteriores: {len(filas) - vigentes}")
        if sin_negocio:
            corrida.advertir(f"{sin_negocio} prospectos de las tareas no tienen negocio en el DW (se ignoran)")
        if sin_carga := int(t["carga"].isna().sum()):
            print(f"   filas sin raw_fecha_cargue (se toman como las mas antiguas): {sin_carga}")
        info["escritas"] = len(filas)

    # ------------------------------------------------------------------ tareas -> tramites
    with corrida.paso("tareas: hitos de tramite (fuente tarea)") as info:
        con.execute("DELETE FROM core.hecho_tramite WHERE fuente = 'tarea'")
        cur = con.execute(
            "INSERT INTO core.hecho_tramite (negocio_id, tramite_id, estado_tramite_id, fecha, fuente, tarea_id) "
            "SELECT t.negocio_id, c.tramite_id, c.estado_tramite_id, "
            "       coalesce(t.fecha_fin, t.fecha_inicio, t.fecha_programada), 'tarea', t.tarea_id "
            "FROM core.hecho_tarea t JOIN core.cat_tarea_tramite c USING (tarea) "
            "WHERE coalesce(t.fecha_fin, t.fecha_inicio, t.fecha_programada) IS NOT NULL "
            "ON CONFLICT DO NOTHING")
        info["escritas"] = cur.rowcount
        faltan = [r[0] for r in con.execute(
            "SELECT c.tarea FROM core.cat_tarea_tramite c "
            "WHERE NOT EXISTS (SELECT 1 FROM core.hecho_tarea t WHERE t.tarea = c.tarea)")]
        if faltan:
            corrida.advertir(f"tareas de cat_tarea_tramite que no aparecen en SmartHome: {faltan}")
        print("   tramite               estado     tareas  fotos  misma fecha  otra fecha  solo en fotos")
        for tramite, estado, n_tarea, n_hist, igual, otra, solo_hist in con.execute("""
                SELECT t.codigo, e.codigo,
                       count(*) FILTER (WHERE h.fuente = 'tarea'),
                       count(*) FILTER (WHERE h.fuente = 'historico'),
                       count(*) FILTER (WHERE h.fuente = 'historico' AND EXISTS (
                           SELECT 1 FROM core.hecho_tramite x WHERE x.fuente = 'tarea' AND x.negocio_id = h.negocio_id
                             AND x.tramite_id = h.tramite_id AND x.estado_tramite_id = h.estado_tramite_id
                             AND x.fecha = h.fecha)),
                       count(*) FILTER (WHERE h.fuente = 'historico' AND NOT EXISTS (
                           SELECT 1 FROM core.hecho_tramite x WHERE x.fuente = 'tarea' AND x.negocio_id = h.negocio_id
                             AND x.tramite_id = h.tramite_id AND x.estado_tramite_id = h.estado_tramite_id
                             AND x.fecha = h.fecha) AND EXISTS (
                           SELECT 1 FROM core.hecho_tramite x WHERE x.fuente = 'tarea' AND x.negocio_id = h.negocio_id
                             AND x.tramite_id = h.tramite_id AND x.estado_tramite_id = h.estado_tramite_id)),
                       count(*) FILTER (WHERE h.fuente = 'historico' AND NOT EXISTS (
                           SELECT 1 FROM core.hecho_tramite x WHERE x.fuente = 'tarea' AND x.negocio_id = h.negocio_id
                             AND x.tramite_id = h.tramite_id AND x.estado_tramite_id = h.estado_tramite_id))
                FROM core.hecho_tramite h
                JOIN core.cat_tramite t USING (tramite_id)
                JOIN core.cat_estado_tramite e USING (estado_tramite_id)
                GROUP BY t.codigo, e.codigo, e.orden ORDER BY t.codigo, e.orden"""):
            print(f"   {tramite:<21} {estado:<9} {n_tarea:7d} {n_hist:6d} {igual:12d} {otra:11d} {solo_hist:14d}")
        info["leidas"] = None

    # ------------------------------------------------------------------ pagos
    with corrida.paso("pagos: hecho_pago (carga mas reciente)") as info:
        archivo, p = fuentes.pagos_smarthome(cfg)
        info["leidas"] = len(p)
        resolver = nz.ResolverProyecto(con)
        unidad_id = {(pid, c): u for u, pid, c in con.execute("SELECT unidad_id, proyecto_id, clave FROM core.dim_unidad")}
        mapa, sin_proyecto, sin_unidad = {}, Counter(), Counter()
        for (proyecto, modulo), n in p.groupby(["Project", "Module"], dropna=False).size().items():
            pid = resolver(proyecto, "smarthome")
            u = nz.unidad(modulo)
            uid = unidad_id.get((pid, u.clave)) if pid is not None and u else None
            if pid is None:
                sin_proyecto[proyecto] += n
            elif uid is None:
                sin_unidad[(proyecto, modulo)] += n
            mapa[(proyecto, modulo)] = (uid, pid)
        p["unidad_id"] = [mapa.get(k, (None, None))[0] for k in zip(p["Project"], p["Module"])]
        p["proyecto_id"] = [mapa.get(k, (None, None))[1] for k in zip(p["Project"], p["Module"])]
        p = p[p["unidad_id"].notna()]

        # Tipos de pago nuevos que no esten en el catalogo
        conocidos = {r[0] for r in con.execute("SELECT tipo_pago_id FROM core.cat_tipo_pago")}
        if nuevos := sorted(set(int(x) for x in p["PaymentType"].dropna()) - conocidos):
            with con.cursor() as cur:
                cur.executemany("INSERT INTO core.cat_tipo_pago (tipo_pago_id, nombre) VALUES (%s, %s)",
                                [(n, f"Tipo {n}") for n in nuevos])
            corrida.advertir(f"PaymentType nuevos agregados a cat_tipo_pago sin nombre: {nuevos}")

        fechas = _fechas(p["Date"], "%Y-%m-%d")
        filas = zip(
            p["unidad_id"].astype(int).tolist(),
            fechas,
            [None if pd.isna(v) else round(float(v), 2) for v in p["Amount"]],
            p["TransactionType"].map(_texto),
            [None if pd.isna(v) else int(v) for v in p["Type"]],
            [None if pd.isna(v) else int(v) for v in p["PaymentType"]],
            p["PaymentTypeName"].map(_texto),
            _fechas(p["raw_fecha_cargue"], "%Y%m%d"),
            [corrida.id] * len(p),
        )
        con.execute("DELETE FROM core.hecho_pago")
        with con.cursor() as cur:
            with cur.copy("COPY core.hecho_pago (unidad_id, fecha, valor, tipo_transaccion, tipo, tipo_pago_id, "
                          "concepto, fecha_carga, corrida_id) FROM STDIN") as cp:
                for fila in filas:
                    cp.write_row(fila)

        print(f"   archivo: {archivo}  filas: {info['leidas']}  cargadas: {len(p)}")
        if sin_proyecto:
            print(f"   proyectos fuera del DW (se ignoran): {dict(sin_proyecto)}")
        if sin_unidad:
            corrida.advertir(f"{len(sin_unidad)} unidades de pagos no estan en dim_unidad "
                             f"({sum(sin_unidad.values())} filas ignoradas)")
        if sin_fecha := sum(1 for f in fechas if f is None):
            print(f"   pagos sin fecha valida: {sin_fecha}")
        info["escritas"] = len(p)

    # ------------------------------------------------------------------ validacion
    with corrida.paso("pagos: validacion") as info:
        # 1. Totales por proyecto: archivo vs. DW
        archivo_tot = p.groupby("proyecto_id").agg(n=("Amount", "size"), valor=("Amount", "sum"))
        dw_tot = {pid: (n, float(v or 0)) for pid, n, v in con.execute(
            "SELECT u.proyecto_id, count(*), sum(p.valor) FROM core.hecho_pago p "
            "JOIN core.dim_unidad u USING (unidad_id) GROUP BY 1")}
        codigos = dict(con.execute("SELECT proyecto_id, codigo FROM core.dim_proyecto").fetchall())
        diferencias = 0
        for pid, r in archivo_tot.iterrows():
            n_dw, v_dw = dw_tot.get(pid, (0, 0.0))
            if n_dw != r["n"] or abs(v_dw - r["valor"]) > 0.01 * r["n"]:
                diferencias += 1
                print(f"   DIFERENCIA {codigos[pid]}: archivo={r['n']} / {r['valor']:,.0f}  DW={n_dw} / {v_dw:,.0f}")
        if not diferencias:
            print(f"   Filas y valores por proyecto cuadran con el archivo ({len(archivo_tot)} proyectos).")

        # 2. 'requiere subsidio / credito' de la ultima foto vs. pagos tipo 2 / tipo 5 de la unidad
        vigentes, dif_sub, dif_cre = con.execute("""
            SELECT count(*),
                   count(*) FILTER (WHERE e.requiere_subsidio IS DISTINCT FROM coalesce(s.sub, false)),
                   count(*) FILTER (WHERE e.requiere_credito  IS DISTINCT FROM coalesce(s.cre, false))
            FROM core.hecho_estado_negocio e
            LEFT JOIN LATERAL (
                SELECT bool_or(p.tipo_pago_id = 2) AS sub, bool_or(p.tipo_pago_id = 5) AS cre
                FROM core.hecho_pago p WHERE p.unidad_id = e.unidad_id) s ON true
            WHERE e.valido_hasta IS NULL AND e.unidad_id IS NOT NULL""").fetchone()
        print(f"   negocios vigentes con unidad: {vigentes}  'requiere subsidio' distinto a pagos: {dif_sub}  "
              f"'requiere credito' distinto a pagos: {dif_cre}")
        if dif_sub or dif_cre:
            print("   (diferencias esperables si la ultima foto se calculo con otra carga de pagos, o si el "
                  "nombre del proyecto en la foto y en pagos no coincidian en PR-002)")
        if diferencias:
            info["estado"] = "ADVERTENCIA"
            corrida.advertir(f"{diferencias} proyectos con pagos que no cuadran contra el archivo")
        info["leidas"], info["escritas"] = len(archivo_tot), None
