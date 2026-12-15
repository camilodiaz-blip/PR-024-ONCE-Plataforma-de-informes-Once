"""Paso 5 de la importacion inicial: listas y ajustes del negocio, y KPIs historicos (PR-002).

  - referencia.corte_comite   cortes_comite.csv: se agregan los meses que falten y se avisa si alguno difiere
  - referencia.lista_unidad   unidades_meta_v4.csv -> lista META_2026_V4
  - referencia.ajuste         (creado_por = 'importacion_inicial'; se reemplazan en cada ejecucion)
        causales_pasan_2027.csv             -> CAMBIO_PERIODO_PROGRAMADO agregado por proyecto y causal,
                                               2026 -> 2027, vigente hasta el 2027-01-01 (es de la meta 2026)
        listas_en_legalizacion_manual.csv   -> ESTADO_MANUAL EN_LEGALIZACION por unidad
        listas_pendientes_avaluo_manual.csv -> ESTADO_MANUAL PENDIENTE_AVALUO por unidad
        clientes_desistidos.csv             -> DESISTIMIENTO_MANUAL por cliente y unidad
                                               (solo se leen proyecto, id_prospecto y modulo)
     vigente_desde = fecha de modificacion de cada archivo.
  - referencia.kpi_historico  data/historico/*.csv en formato largo (archivo, corte, proyecto, periodo, indicador)
"""
from collections import Counter
from datetime import date

import pandas as pd

from comun import normalizar as nz
from etl.importacion import fuentes

MARCA = "importacion_inicial"
FIN_META_2026 = date(2027, 1, 1)
_COLUMNAS_ID_KPI = {"fecha_corte", "proyecto", "anio", "periodo", "orden"}


def _texto(v):
    return None if nz.vacio(v) else nz.espacios(v)


def ejecutar(con, cfg, corrida):
    resolver = nz.ResolverProyecto(con)
    codigo = dict(con.execute("SELECT proyecto_id, codigo FROM core.dim_proyecto").fetchall())
    unidad_id = {(p, c): i for i, p, c in con.execute("SELECT unidad_id, proyecto_id, clave FROM core.dim_unidad")}
    cliente_id = {p.strip().lower(): i for p, i in con.execute("SELECT id_prospecto, cliente_id FROM core.dim_cliente")}

    def _unidad(proyecto, modulo):
        pid = resolver(proyecto)
        u = nz.unidad(modulo)
        return pid, (unidad_id.get((pid, u.clave)) if pid is not None and u else None)

    # ------------------------------------------------------------------ cortes de comite
    with corrida.paso("referencia: cortes de comite") as info:
        cc, _ = fuentes.referencia_pr002(cfg, "cortes_comite.csv", ["anio_mes", "fecha_corte_comite", "observacion"])
        actuales = dict(con.execute("SELECT anio_mes, fecha_corte FROM referencia.corte_comite").fetchall())
        nuevos, distintos = [], []
        for r in cc.to_dict("records"):
            f = pd.Timestamp(r["fecha_corte_comite"]).date()
            if r["anio_mes"] not in actuales:
                nuevos.append((r["anio_mes"], f, _texto(r["observacion"])))
            elif actuales[r["anio_mes"]] != f:
                distintos.append(f"{r['anio_mes']}: DW={actuales[r['anio_mes']]} archivo={f}")
        with con.cursor() as cur:
            cur.executemany("INSERT INTO referencia.corte_comite (anio_mes, fecha_corte, observacion) VALUES (%s, %s, %s)",
                            nuevos)
        print(f"   en el archivo: {len(cc)}  ya estaban: {len(cc) - len(nuevos)}  nuevos: {len(nuevos)}")
        if distintos:
            corrida.advertir(f"cortes de comite con fecha distinta (se deja la del DW): {distintos}")
        info["leidas"], info["escritas"] = len(cc), len(nuevos)

    # ------------------------------------------------------------------ lista META_2026_V4
    with corrida.paso("referencia: lista de unidades META_2026_V4") as info:
        m, _ = fuentes.referencia_pr002(cfg, "unidades_meta_v4.csv", ["proyecto", "etapa", "unidad"])
        lista_id = con.execute("SELECT lista_id FROM referencia.lista WHERE codigo = 'META_2026_V4'").fetchone()[0]
        ids, faltan, etapa_archivo = set(), [], {}
        for r in m.to_dict("records"):
            pid, uid = _unidad(r["proyecto"], r["unidad"])
            if uid is None:
                faltan.append(f"{r['proyecto']} {r['unidad']}")
                continue
            ids.add(uid)
            etapa_archivo[uid] = f"ETAPA {int(r['etapa'])}" if not nz.vacio(r["etapa"]) else None
        con.execute("DELETE FROM referencia.lista_unidad WHERE lista_id = %s", (lista_id,))
        with con.cursor() as cur:
            cur.executemany("INSERT INTO referencia.lista_unidad (lista_id, unidad_id) VALUES (%s, %s)",
                            [(lista_id, u) for u in sorted(ids)])
        # La etapa del archivo vs. la de la unidad en el DW (solo informativo)
        etapa_dw = dict(con.execute(
            "SELECT u.unidad_id, e.nombre FROM core.dim_unidad u "
            "LEFT JOIN core.dim_torre t USING (torre_id) "
            "LEFT JOIN core.dim_etapa e ON e.etapa_id = coalesce(t.etapa_id, u.etapa_id) "
            "WHERE u.unidad_id = ANY(%s)", (sorted(ids),)).fetchall())
        distinta = Counter(f"archivo {etapa_archivo[u]} / DW {etapa_dw.get(u) or 'SIN ETAPA'}"
                           for u in ids if etapa_archivo[u] != etapa_dw.get(u))
        print(f"   unidades en el archivo: {len(m)}  cargadas: {len(ids)}")
        if distinta:
            print(f"   etapa del archivo distinta a la del DW (informativo): {dict(distinta)}")
        if faltan:
            corrida.advertir(f"{len(faltan)} unidades de la lista meta no estan en dim_unidad: {faltan[:10]}")
        info["leidas"], info["escritas"] = len(m), len(ids)

    # ------------------------------------------------------------------ ajustes
    with corrida.paso("referencia: ajustes (causales, legalizacion, avaluo, desistidos)") as info:
        tipo = dict(con.execute("SELECT codigo, tipo_ajuste_id FROM referencia.cat_tipo_ajuste").fetchall())
        causal = {(t, n): i for i, t, n in con.execute("SELECT causal_id, tipo_ajuste_id, nombre FROM referencia.cat_causal")}
        con.execute("DELETE FROM referencia.ajuste WHERE creado_por = %s", (MARCA,))
        filas, leidas, problemas = [], 0, []
        # (tipo, causal, proyecto, unidad, cliente, anterior, nuevo, unidades, desde, hasta, observacion)

        c, desde = fuentes.referencia_pr002(cfg, "causales_pasan_2027.csv", ["proyecto", "causal", "unidades"])
        leidas += len(c)
        t = tipo["CAMBIO_PERIODO_PROGRAMADO"]
        agregadas = Counter()
        for r in c.to_dict("records"):
            pid = resolver(r["proyecto"])
            cid = causal.get((t, _texto(r["causal"])))
            if pid is None or cid is None:
                problemas.append(f"causal sin homologar: {r['proyecto']} / {r['causal']}")
                continue
            agregadas[(pid, cid)] += int(r["unidades"])
        filas += [(t, cid, pid, None, None, "2026", "2027", n, desde, FIN_META_2026, "causales_pasan_2027.csv")
                  for (pid, cid), n in agregadas.items()]

        for archivo, estado in (("listas_en_legalizacion_manual.csv", "EN_LEGALIZACION"),
                                ("listas_pendientes_avaluo_manual.csv", "PENDIENTE_AVALUO")):
            d, desde = fuentes.referencia_pr002(cfg, archivo, ["proyecto", "modulo"])
            leidas += len(d)
            for r in d.drop_duplicates().to_dict("records"):
                pid, uid = _unidad(r["proyecto"], r["modulo"])
                if uid is None:
                    problemas.append(f"{archivo}: unidad no encontrada {r['proyecto']} {r['modulo']}")
                    continue
                filas.append((tipo["ESTADO_MANUAL"], None, pid, uid, None, None, estado, None, desde, None, archivo))

        d, desde = fuentes.referencia_pr002(cfg, "clientes_desistidos.csv", ["proyecto", "id_prospecto", "modulo"])
        leidas += len(d)
        for r in d.to_dict("records"):
            pid, uid = _unidad(r["proyecto"], r["modulo"])
            cli = cliente_id.get(str(r["id_prospecto"]).strip().lower())
            if pid is None or cli is None:
                problemas.append(f"desistido sin proyecto o cliente en el DW (fila {len(filas) + 1})")
                continue
            filas.append((tipo["DESISTIMIENTO_MANUAL"], None, pid, uid, cli, None, None, None, desde, None,
                          "clientes_desistidos.csv"))

        with con.cursor() as cur:
            cur.executemany(
                "INSERT INTO referencia.ajuste (tipo_ajuste_id, causal_id, proyecto_id, unidad_id, cliente_id, "
                "  valor_anterior, valor_nuevo, unidades, vigente_desde, vigente_hasta, observacion, creado_por) "
                f"VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, '{MARCA}')", filas)
        for obs, n in sorted(Counter(f[10] for f in filas).items()):
            print(f"   {obs:<38} {n} ajustes")
        por_proyecto = Counter()
        for (pid, _), n in agregadas.items():
            por_proyecto[codigo[pid]] += n
        print(f"   unidades que pasan a 2027 segun causales: {sum(agregadas.values())}  por proyecto: {dict(por_proyecto)}")
        if problemas:
            corrida.advertir(f"{len(problemas)} filas de ajustes sin homologar: {problemas[:10]}")
        info["leidas"], info["escritas"] = leidas, len(filas)

    # ------------------------------------------------------------------ KPIs historicos
    with corrida.paso("referencia: KPIs historicos de PR-002") as info:
        filas, leidas, sin_proyecto = [], 0, Counter()
        resumen = {}
        for archivo, df in fuentes.kpis_historicos(cfg).items():
            leidas += len(df)
            indicadores = [c for c in df.columns if c not in _COLUMNAS_ID_KPI]
            n_archivo = 0
            for r in df.to_dict("records"):
                pid = resolver(r["proyecto"])
                if pid is None:
                    sin_proyecto[(archivo, r["proyecto"])] += 1
                    continue
                if "orden" in df.columns:          # categorias por mes
                    orden = str(r["orden"]).split(".")[0]
                    periodo = "SIN_FECHA" if orden == "999999" else f"{orden[:4]}-{orden[4:6]}"
                elif "anio" in df.columns:         # KPI por anio o 'Todos'
                    periodo = "TODOS" if str(r["anio"]).strip().upper() == "TODOS" else str(r["anio"]).split(".")[0]
                else:
                    periodo = "TODOS"
                for ind in indicadores:
                    valor = pd.to_numeric(r[ind], errors="coerce")
                    if pd.notna(valor):            # vacio = el indicador no existia en ese corte
                        filas.append((archivo, pd.Timestamp(r["fecha_corte"]).date(), pid, periodo, ind, float(valor)))
                        n_archivo += 1
            resumen[archivo] = (len(df), df["fecha_corte"].nunique(), n_archivo)
        con.execute("DELETE FROM referencia.kpi_historico")
        with con.cursor() as cur:
            with cur.copy("COPY referencia.kpi_historico (archivo, fecha_corte, proyecto_id, periodo, indicador, valor) "
                          "FROM STDIN") as cp:
                for f in filas:
                    cp.write_row(f)
        for archivo, (n, cortes, valores) in resumen.items():
            print(f"   {archivo:<40} filas {n:5d}  cortes {cortes:3d}  valores {valores:6d}")
        if sin_proyecto:
            corrida.advertir(f"KPIs con proyecto sin homologar: {dict(sin_proyecto)}")
        info["leidas"], info["escritas"] = leidas, len(filas)

    # ------------------------------------------------------------------ validacion
    with corrida.paso("referencia: validacion") as info:
        for tipo_aj, n, u in con.execute(
                "SELECT t.codigo, count(*), sum(a.unidades) FROM referencia.v_ajuste_vigente a "
                "JOIN referencia.cat_tipo_ajuste t USING (tipo_ajuste_id) GROUP BY 1 ORDER BY 1"):
            print(f"   ajustes vigentes hoy  {tipo_aj:<28} {n:4d}" + (f"  ({u} unidades)" if u else ""))
        n_lista = con.execute("SELECT count(*) FROM referencia.lista_unidad lu JOIN referencia.lista l USING (lista_id) "
                              "WHERE l.codigo = 'META_2026_V4'").fetchone()[0]
        print(f"   unidades en META_2026_V4: {n_lista}")
        # Las unidades con ajuste manual: en que estado estan hoy segun la ultima foto
        for estado, escrit, n in con.execute("""
                SELECT a.valor_nuevo, e.escriturado, count(*)
                FROM referencia.ajuste a
                LEFT JOIN core.hecho_estado_negocio e ON e.unidad_id = a.unidad_id AND e.valido_hasta IS NULL
                WHERE a.creado_por = %s AND a.valor_nuevo IN ('EN_LEGALIZACION', 'PENDIENTE_AVALUO')
                GROUP BY 1, 2 ORDER BY 1, 2""", (MARCA,)):
            txt = {True: "ya escrituradas", False: "sin escriturar", None: "sin negocio vigente"}[escrit]
            print(f"   {estado:<17} {txt:<20} {n}")
        n_desist = con.execute("""
            SELECT count(*) FILTER (WHERE e.negocio_id IS NOT NULL)
            FROM referencia.ajuste a JOIN core.hecho_negocio n ON n.cliente_id = a.cliente_id
            LEFT JOIN core.hecho_estado_negocio e ON e.negocio_id = n.negocio_id AND e.valido_hasta IS NULL
            WHERE a.creado_por = %s AND a.observacion = 'clientes_desistidos.csv'""", (MARCA,)).fetchone()[0]
        print(f"   desistidos manuales con estado vigente en la ultima foto: {n_desist} "
              "(PR-002 los saca de las fotos; con la carga diaria nueva, el mart debera excluirlos)")
        info["leidas"], info["escritas"] = None, None
