"""Paso 4 de la importacion inicial: datos del informe a Socios (PR-15, solo lectura).

  - core.hecho_unidad_comercial   ventas.csv (getProjectSummary): registro comercial por unidad
  - core.dim_cliente               prospectos desistidos que no estaban: SOLO el id, sin nombre
  - core.hecho_historial_etapa     cambios de ciclo/etapa de los prospectos desistidos
  - core.hecho_desistimiento       una fila por prospecto desistido, con fecha de venta y de desistimiento
                                   (misma regla de ventas_staging.ventas_desistidas de PR-15)
  - core.hecho_plan_mensual        proyeccion, ajuste, pronostico, metas, factibilidad de ventas y
                                   precio de venta proyectado (version '2026')
  - core.hecho_avance_obra         hoja 'Valor Ganado' de la programacion de obra (acumulados)
  - core.hecho_costo_sinco         consumido acumulado por centro de costo y mes
  - core.hecho_factibilidad        todas las versiones de cada factibilidad, por item (miles de pesos)
  - core.hecho_mercado             todos los estudios de mercado
Las etapas que traen obra o Sinco y no estan en la proyeccion se crean en core.dim_etapa (sin torres).

Al final recalcula desde el DW ventas brutas y desistimientos por proyecto y mes, costo planeado
por etapa, factibilidad inicial y ultima, y filas de mercado, y los compara contra data/staging de PR-15.
"""
import re
import unicodedata
import warnings
from collections import Counter, defaultdict

import numpy as np
import pandas as pd

from comun import normalizar as nz
from etl.importacion import fuentes

VERSION_PLAN = "2026"
# Ciclos/etapas de SmartHome que significan venta (ventas_staging.py de PR-15)
CICLOS_VENTA = {"Compra", "CONVERSIÓN", "LEAGLIZA / VINCULA/", "TRAMITES"}
CICLO_LA_HAUS = "Proceso de ventas Comercial_La Haus"
# Centros de costo de Sinco que no son obra de un proyecto (comun.py de PR-15)
NO_OBRA = ("ADMINISTRATIVO", "PRUEBAS", "SUMMA")
UTILIDAD = "Utilidad del Proyecto"

# Los Excel exportados del tablero de mercado no traen estilos: openpyxl avisa, pero no afecta los datos
warnings.filterwarnings("ignore", message="Workbook contains no default style", category=UserWarning)


# ----------------------------------------------------------------------------- conversiones
def _num(v):
    if v is None or nz.vacio(v):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if np.isnan(f) else f


def _int(v):
    f = _num(v)
    return None if f is None else int(round(f))


def _texto(v):
    return None if v is None or nz.vacio(v) else nz.espacios(v)


def _fecha(v):
    if v is None or nz.vacio(v):
        return None
    f = pd.to_datetime(v, errors="coerce")
    return None if pd.isna(f) else f.date()


def _numero_etapa(texto):
    m = re.search(r"(\d+)", str(texto))
    return int(m.group(1)) if m else None


class Etapas:
    """etapa_id de (proyecto, numero). Crea en dim_etapa las que no existan (y las anota)."""

    def __init__(self, con):
        self.con = con
        self.ids = {(p, n): i for i, p, n in con.execute("SELECT etapa_id, proyecto_id, nombre FROM core.dim_etapa")}
        self.creadas = []

    def __call__(self, proyecto_id, numero):
        if proyecto_id is None or numero is None:
            return None
        nombre = f"ETAPA {int(numero)}"
        if (proyecto_id, nombre) not in self.ids:
            self.ids[(proyecto_id, nombre)] = self.con.execute(
                "INSERT INTO core.dim_etapa (proyecto_id, numero, nombre) VALUES (%s, %s, %s) RETURNING etapa_id",
                (proyecto_id, int(numero), nombre)).fetchone()[0]
            self.creadas.append((proyecto_id, nombre))
        return self.ids[(proyecto_id, nombre)]


def _centro_sinco(nombre):
    """'POM.006 VERDE OLIVA ETAPA 3' -> ('VERDE OLIVA', 3); 'POM.009 VERDE PINO' -> ('VERDE PINO', None).
    (None, None) si no es obra (proyecto_etapa_sinco de PR-15)."""
    texto = str(nombre).strip().upper()
    if any(p in texto for p in NO_OBRA):
        return None, None
    texto = re.sub(r"^[A-Z]{2,4}[.-]\S*\s+", "", texto)
    texto = re.sub(r"\bT-\d+\s*Y\s*T-\d+\b", "", texto)
    etapa = re.search(r"\b(?:ETAPA\s*(?:NO\.?\s*)?|E)(\d+)\b", texto)
    base = texto[:etapa.start()] if etapa else texto
    base = re.sub(r"^PROYECTO\s+", "", base).strip()
    return base or None, (int(etapa.group(1)) if etapa else None)


def _clave_ciudad(nombre):
    return unicodedata.normalize("NFKD", str(nombre)).encode("ascii", "ignore").decode().strip().upper()


def _meses_de_filtros(texto):
    linea = next((l for l in str(texto).splitlines() if l.strip().startswith("date_month")), "")
    fechas = pd.to_datetime(re.findall(r"\d{2}/\d{2}/\d{4}", linea), format="%d/%m/%Y")
    return sorted({f.to_period("M") for f in fechas})


def _insertar(con, tabla, columnas, filas):
    with con.cursor() as cur:
        cur.executemany(f"INSERT INTO {tabla} ({', '.join(columnas)}) VALUES ({', '.join(['%s'] * len(columnas))})",
                        filas)


# ----------------------------------------------------------------------------- paso
def ejecutar(con, cfg, corrida):
    resolver = nz.ResolverProyecto(con)
    etapas = Etapas(con)
    codigo = dict(con.execute("SELECT proyecto_id, codigo FROM core.dim_proyecto").fetchall())
    unidad_id = {(p, c): i for i, p, c in con.execute("SELECT unidad_id, proyecto_id, clave FROM core.dim_unidad")}

    def _unidad(pid, modulo):
        u = nz.unidad(modulo)
        return unidad_id.get((pid, u.clave)) if pid is not None and u else None

    # ------------------------------------------------------------------ unidades comerciales
    with corrida.paso("socios: unidades comerciales (ventas.csv)") as info:
        v = fuentes.ventas_comercial(cfg)
        info["leidas"] = len(v)
        etapa_venta = {n: i for i, n in con.execute("SELECT etapa_venta_id, nombre FROM core.cat_etapa_venta")}
        filas, sin_proyecto, sin_unidad = [], Counter(), Counter()
        for r in v.to_dict("records"):
            pid = resolver(r["project"], "smarthome")
            if pid is None:
                sin_proyecto[_texto(r["project"])] += 1
                continue
            uid = _unidad(pid, r["module"])
            if uid is None:
                sin_unidad[(codigo[pid], _texto(r["module"]))] += 1
                continue
            filas.append((
                r["id"], uid, _fecha(r["createdDate"]), _fecha(r["closeDate"]),
                _num(r["offerPrice"]), _num(r["modulePrice"]), _num(r["garagePrice"]), _num(r["storagePrice"]),
                _num(r["featuresPrice"]), _num(r["discount"]), _num(r["financialDiscount"]), _num(r["financialCost"]),
                _num(r["totalValue"]),
                None if _int(r["moduleStatus"]) is None else str(_int(r["moduleStatus"])),
                None if _int(r["saleStatus"]) is None else str(_int(r["saleStatus"])),
                _int(r["probability"]), _texto(r["saleCycle"]), etapa_venta.get(_texto(r["stage"]))))
        con.execute("DELETE FROM core.hecho_unidad_comercial")
        _insertar(con, "core.hecho_unidad_comercial",
                  ["registro_id", "unidad_id", "fecha_creacion", "fecha_cierre", "precio_oferta", "precio_modulo",
                   "precio_parqueadero", "precio_deposito", "precio_adicionales", "descuento", "descuento_financiero",
                   "costo_financiero", "valor_total", "estado_modulo", "estado_venta", "probabilidad", "ciclo_venta",
                   "etapa_venta_id"], filas)
        vendidas = sum(1 for f in filas if f[14] == "2")
        print(f"   registros: {len(filas)}  vendidos (saleStatus 2): {vendidas}")
        if sin_proyecto:
            print(f"   proyectos fuera del DW (se ignoran): {dict(sin_proyecto)}")
        if sin_unidad:
            corrida.advertir(f"{sum(sin_unidad.values())} registros de ventas.csv sin unidad en dim_unidad: "
                             f"{dict(sin_unidad.most_common(10))}")
        info["escritas"] = len(filas)

    # ------------------------------------------------------------------ desistimientos
    with corrida.paso("socios: desistimientos e historial de etapas") as info:
        h = fuentes.desistimientos_historial(cfg)
        d = fuentes.desistimientos_detalle(cfg)
        info["leidas"] = len(h) + len(d)
        h["fecha"] = pd.to_datetime(h["fecha"], format="mixed")

        # Fecha de venta y de desistimiento (ventas_staging.ventas_desistidas de PR-15)
        es_venta = ((h["ciclo"].isin(CICLOS_VENTA) & (h["etapa"] != "Reserva"))
                    | ((h["ciclo"] == CICLO_LA_HAUS) & (h["etapa"] == "Separación")))
        venta = h[es_venta].groupby("prospectId")["fecha"].min().rename("fecha_venta")
        desist = (h[h["ciclo"] == "DESISTIDO"].merge(venta, on="prospectId")
                  .query("fecha >= fecha_venta").groupby("prospectId")["fecha"].min())

        # Prospectos que no estan en dim_cliente: solo el id (sin nombre ni ningun otro dato)
        def _ids():
            return {p.strip().lower(): i for p, i in con.execute("SELECT id_prospecto, cliente_id FROM core.dim_cliente")}
        cliente_id = _ids()
        nuevos = sorted({str(p).strip().lower() for p in pd.concat([h["prospectId"], d["prospectId"]]).dropna()}
                        - set(cliente_id))
        with con.cursor() as cur:
            cur.executemany("INSERT INTO core.dim_cliente (id_prospecto) VALUES (%s) ON CONFLICT DO NOTHING",
                            [(p,) for p in nuevos])
        cliente_id = _ids()

        # Historial
        hist = h.dropna(subset=["prospectId", "etapa"]).copy()
        hist["cliente_id"] = hist["prospectId"].str.strip().str.lower().map(cliente_id)
        hist["etapa_txt"] = hist["etapa"].map(_texto)
        hist = hist.drop_duplicates(["cliente_id", "fecha", "etapa_txt"])
        con.execute("DELETE FROM core.hecho_historial_etapa")
        _insertar(con, "core.hecho_historial_etapa", ["cliente_id", "fecha", "ciclo", "etapa"],
                  [(int(c), f.to_pydatetime(), _texto(ci), e) for c, f, ci, e in
                   zip(hist["cliente_id"], hist["fecha"], hist["ciclo"], hist["etapa_txt"])])

        # Desistimientos
        filas, sin_unidad, sin_proyecto = [], Counter(), Counter()
        for r in d.to_dict("records"):
            pid = resolver(r["proyecto"], "smarthome")
            if pid is None:
                sin_proyecto[_texto(r["proyecto"])] += 1
            uid = _unidad(pid, r["module"])
            if uid is None and pid is not None:
                u = nz.unidad(r["module"])
                sin_unidad[u.tipo if u else "SIN MODULO"] += 1
            fv, fd = venta.get(r["prospectId"]), desist.get(r["prospectId"])
            filas.append((cliente_id[str(r["prospectId"]).strip().lower()], uid, pid,
                          None if fv is None or pd.isna(fv) else fv.date(),
                          None if fd is None or pd.isna(fd) else fd.date(),
                          _num(r["totalValue"]), corrida.id))
        con.execute("DELETE FROM core.hecho_desistimiento")
        _insertar(con, "core.hecho_desistimiento",
                  ["cliente_id", "unidad_id", "proyecto_id", "fecha_venta", "fecha_desistimiento", "valor_total",
                   "corrida_id"], filas)
        con_venta = sum(1 for f in filas if f[3] is not None and f[4] is not None)
        print(f"   historial: {len(h)} filas -> {len(hist)} (sin duplicados)   prospectos nuevos en dim_cliente "
              f"(solo id): {len(nuevos)}")
        print(f"   desistidos: {len(filas)}  con venta previa (cuentan en ventas brutas): {con_venta}  "
              f"reservas/cotizaciones (no cuentan): {len(filas) - con_venta}")
        if sin_proyecto:
            print(f"   proyecto fuera del DW (quedan sin proyecto): {dict(sin_proyecto)}")
        if sin_unidad:
            print(f"   con proyecto pero sin unidad (cupos o sin modulo; cuentan por proyecto): {dict(sin_unidad)}")
            if reales := sin_unidad["APTO"] + sin_unidad["CASA"]:
                corrida.advertir(f"{reales} desistimientos de apartamentos/casas que no estan en dim_unidad")
        info["escritas"] = len(hist) + len(filas)

    # ------------------------------------------------------------------ planes
    with corrida.paso("socios: planes (proyeccion, ajuste, pronostico, metas, factibilidad, precios)") as info:
        concepto = {c: i for i, c in con.execute("SELECT concepto_plan_id, codigo FROM core.cat_concepto_plan")}
        filas, sin_proyecto, leidas = [], Counter(), 0

        def _pid(nombre):
            pid = resolver(nombre, "proyeccion")
            if pid is None:
                sin_proyecto[_texto(nombre)] += 1
            return pid

        for r in fuentes.proyeccion_plan(cfg).to_dict("records"):
            leidas += 1
            if (pid := _pid(r["proyecto"])) is None:
                continue
            eid = etapas(pid, _numero_etapa(r["etapa"]))
            for cod, col in (("PRESUPUESTO_VENTAS", "unidades_vender"), ("PRESUPUESTO_ESCRITURAS", "unidades_escriturar")):
                filas.append((concepto[cod], pid, eid, _int(r["anio"]), _int(r["mes"]), _num(r[col]), None))
        for archivo, cod in (("ajuste_proyeccion_ventas.csv", "AJUSTE_PROYECCION_VENTAS"),
                             ("pronostico_ventas.csv", "PRONOSTICO_VENTAS")):
            for r in fuentes.plan_simple(cfg, archivo, ["proyecto", "anio", "mes", "unidades_vender"]).to_dict("records"):
                leidas += 1
                if (pid := _pid(r["proyecto"])) is not None:
                    filas.append((concepto[cod], pid, None, _int(r["anio"]), _int(r["mes"]), _num(r["unidades_vender"]), None))
        for r in fuentes.plan_simple(cfg, "metas_ventas.csv",
                                     ["proyecto", "anio", "meta_anual_unidades", "meta_anual_valor"]).to_dict("records"):
            leidas += 1
            cantidad, valor = _num(r["meta_anual_unidades"]), _num(r["meta_anual_valor"])
            if (pid := _pid(r["proyecto"])) is not None and (cantidad is not None or valor is not None):
                filas.append((concepto["META_VENTAS"], pid, None, _int(r["anio"]), None, cantidad, valor))
        for r in fuentes.plan_simple(cfg, "factibilidad_ventas.csv",
                                     ["proyecto", "fecha_lanzamiento", "factibilidad_ventas_mes"]).to_dict("records"):
            leidas += 1
            anio, mes = (int(x) for x in str(r["fecha_lanzamiento"]).split("-")[:2])
            if (pid := _pid(r["proyecto"])) is not None:
                filas.append((concepto["FACTIBILIDAD_VENTAS"], pid, None, anio, mes, _num(r["factibilidad_ventas_mes"]), None))
        for r in fuentes.precios_proyeccion(cfg).to_dict("records"):
            leidas += 1
            precio = _num(r["PRECIO DE VENTA"])
            if precio and (pid := _pid(r["PROYECTO"])) is not None:   # 0 o vacio = sin precio en la hoja
                filas.append((concepto["PRECIO_VENTA_PROYECTADO"], pid, etapas(pid, _numero_etapa(r["ETAPAS"])),
                              int(VERSION_PLAN), None, None, precio))

        con.execute("DELETE FROM core.hecho_plan_mensual WHERE version = %s", (VERSION_PLAN,))
        _insertar(con, "core.hecho_plan_mensual",
                  ["concepto_plan_id", "proyecto_id", "etapa_id", "anio", "mes", "cantidad", "valor", "version", "corrida_id"],
                  [(*f, VERSION_PLAN, corrida.id) for f in filas])
        nombre_concepto = {i: c for c, i in concepto.items()}
        for c, n in sorted(Counter(nombre_concepto[f[0]] for f in filas).items()):
            print(f"   {c:<26} {n}")
        if sin_proyecto:
            print(f"   proyectos sin homologar (se ignoran): {dict(sin_proyecto)}")
        info["leidas"], info["escritas"] = leidas, len(filas)

    # ------------------------------------------------------------------ avance de obra
    with corrida.paso("socios: avance de obra (Valor Ganado)") as info:
        g = fuentes.valor_ganado(cfg)
        info["leidas"] = len(g)
        filas, sin_proyecto = [], Counter()
        for r in g.to_dict("records"):
            pid = resolver(r["Proyecto"], "obra")
            if pid is None:
                sin_proyecto[_texto(r["Proyecto"])] += 1
                continue
            filas.append((pid, etapas(pid, _int(r["Etapa"])), _fecha(r["Fecha Proyecto"]), _fecha(r["Fecha de Corte"]),
                          _num(r["Presupuesto"]), _num(r["Valor planeado"]), _num(r["Valor ganado"]),
                          _num(r["Costo real"]), corrida.id))
        con.execute("DELETE FROM core.hecho_avance_obra")
        _insertar(con, "core.hecho_avance_obra",
                  ["proyecto_id", "etapa_id", "fecha", "fecha_medicion", "presupuesto", "planeado_acum", "ganado_acum",
                   "real_acum", "corrida_id"], filas)
        print(f"   filas: {len(filas)}  etapas: {len({(f[0], f[1]) for f in filas})}  "
              f"con medicion: {sum(1 for f in filas if f[3])}")
        if sin_proyecto:
            corrida.advertir(f"proyectos de la programacion de obra sin homologar: {dict(sin_proyecto)}")
        info["escritas"] = len(filas)

    # ------------------------------------------------------------------ costo Sinco
    with corrida.paso("socios: costo consumido Sinco") as info:
        s = fuentes.costo_sinco(cfg)
        info["leidas"] = len(s)
        s["centro"] = s["Nombre_Proyecto"].map(_texto)
        s["fecha"] = pd.to_datetime(s["fecha"])
        s["consumido"] = pd.to_numeric(s["Consumido"], errors="coerce")
        s = (s.groupby(["centro", s["fecha"].dt.year.rename("anio"), s["fecha"].dt.month.rename("mes")])["consumido"]
              .sum(min_count=1).reset_index())
        filas, descartados = [], Counter()
        for centro, g in s.groupby("centro"):
            base, numero = _centro_sinco(centro)
            pid = resolver(base, "sinco") if base else None
            if pid is None:
                descartados[centro] += len(g)
                continue
            eid = etapas(pid, numero)
            filas += [(centro, pid, eid, int(a), int(m), _num(c), corrida.id)
                      for a, m, c in zip(g["anio"], g["mes"], g["consumido"])]
        con.execute("DELETE FROM core.hecho_costo_sinco")
        _insertar(con, "core.hecho_costo_sinco",
                  ["centro_costos", "proyecto_id", "etapa_id", "anio", "mes", "consumido_acum", "corrida_id"], filas)
        print(f"   centros de costo de obra: {len({f[0] for f in filas})}  filas: {len(filas)}  "
              f"meses sin valor: {sum(1 for f in filas if f[5] is None)}")
        print(f"   centros descartados (no son obra o fuera del DW): {sorted(descartados)}")
        info["escritas"] = len(filas)

    # ------------------------------------------------------------------ factibilidades
    with corrida.paso("socios: factibilidades (todas las versiones)") as info:
        f = fuentes.factibilidades(cfg)
        info["leidas"] = len(f)
        f["ITEM"] = f["ITEM"].map(_texto)
        f["FECHA"] = pd.to_datetime(f["FECHA"])
        rubros = {i: (s_, o) for i, s_, o in con.execute("SELECT item, signo, orden FROM core.cat_rubro_factibilidad")}
        filas, desconocidos = [], set()
        for proyecto, g in f.groupby("PROYECTO"):
            pid = resolver(proyecto, "proyeccion")
            if pid is None:
                corrida.advertir(f"factibilidad de un proyecto sin homologar: {proyecto}")
                continue
            items = g[g["ITEM"] != UTILIDAD].groupby(["FECHA", "ITEM"])["VALOR"].sum()
            # Utilidad calculada por fecha, para ubicar las filas de utilidad que vienen con fecha
            # equivocada (misma regla de factibilidad_staging.py de PR-15)
            calculada = defaultdict(float)
            for (fecha, item), valor in items.items():
                if item in rubros and rubros[item][0] is not None:
                    calculada[fecha] += rubros[item][0] * (0 if pd.isna(valor) else valor)
            utilidad = {}
            for r in g[g["ITEM"] == UTILIDAD].itertuples():
                fecha = min(calculada, key=lambda x: abs(calculada[x] - r.VALOR)) if calculada else r.FECHA
                if abs(calculada.get(fecha, np.inf) - r.VALOR) > 1 and r.FECHA in calculada:
                    fecha = r.FECHA
                if fecha != r.FECHA:
                    print(f"   {codigo[pid]}: la utilidad del {r.FECHA:%Y-%m-%d} corresponde a la factibilidad "
                          f"del {pd.Timestamp(fecha):%Y-%m-%d} (coincide con la calculada)")
                utilidad[fecha] = r.VALOR
            for (fecha, item), valor in items.items():
                desconocidos |= {item} - set(rubros)
                filas.append((pid, f"{fecha:%Y-%m-%d}", fecha.date(), "ITEM", item, _num(valor),
                              rubros.get(item, (None, 99))[1]))
            for fecha, valor in utilidad.items():
                filas.append((pid, f"{pd.Timestamp(fecha):%Y-%m-%d}", pd.Timestamp(fecha).date(), "ITEM", UTILIDAD,
                              _num(valor), rubros[UTILIDAD][1]))
        con.execute("DELETE FROM core.hecho_factibilidad")
        _insertar(con, "core.hecho_factibilidad",
                  ["proyecto_id", "version", "fecha", "nivel", "concepto", "valor", "orden"], filas)
        print(f"   proyectos: {len({x[0] for x in filas})}  versiones: {len({(x[0], x[1]) for x in filas})}  items: {len(filas)}")
        if desconocidos:
            corrida.advertir(f"items de factibilidad sin rubro en cat_rubro_factibilidad: {sorted(desconocidos)}")
        info["escritas"] = len(filas)

    # ------------------------------------------------------------------ mercado
    with corrida.paso("socios: estudios de mercado") as info:
        ciudad_id = {n: i for i, n in con.execute("SELECT ciudad_id, nombre FROM core.dim_ciudad")}
        filas, leidas = [], 0
        for archivo in fuentes.archivos_mercado(cfg):
            m = re.fullmatch(r"mercado_(.+?)(?:_(\d+)_meses)?_(\d{6})", archivo.stem)
            if not m:
                corrida.advertir(f"archivo de mercado con nombre no reconocido: {archivo.name}")
                continue
            ciudad, ventana, corte = _clave_ciudad(m.group(1)), m.group(2), m.group(3)
            crudo = pd.read_excel(archivo, sheet_name=0)
            texto = next((str(t) for t in crudo.iloc[:, 0] if str(t).startswith("Filtros aplicados")), "")
            meses = _meses_de_filtros(texto)
            if ventana:     # la ventana del nombre manda (el texto de filtros no siempre se actualiza)
                ventana = int(ventana)
                hasta = pd.Period(f"{corte[:4]}-{corte[4:]}", "M")
                desde = hasta - (ventana - 1)
            elif meses:
                desde, hasta, ventana = meses[0], meses[-1], len(meses)
            else:
                corrida.advertir(f"{archivo.name}: sin periodo en el nombre ni en los filtros (se omite)")
                continue
            if ciudad not in ciudad_id:
                corrida.advertir(f"{archivo.name}: ciudad {ciudad} no esta en dim_ciudad (se omite)")
                continue
            df = crudo[crudo["Constructora"].notna() & crudo["Proyecto"].notna()]
            leidas += len(df)
            for r in df.to_dict("records"):
                once = "ONCE CONSTRUCTORA" in str(r["Constructora"]).upper()
                filas.append((pd.Timestamp(f"{corte[:4]}-{corte[4:]}-01").date(), ciudad_id[ciudad], ventana,
                              _texto(r["Constructora"]), _texto(r["Proyecto"]), _texto(r.get("Segmento")),
                              _num(r.get("Brutas Promedio Mes")), _num(r.get("Netas Promedio Mes")),
                              _num(r.get("Desistimientos Prom")), _num(r.get("Precio Promedio")),
                              _int(r.get("# Unidades")), _int(r.get("Inventario")), once,
                              resolver(r["Proyecto"], "mercado") if once else None,
                              desde.start_time.date(), hasta.start_time.date(), ventana))
            print(f"   {archivo.name}: {len(df)} proyectos, {desde} a {hasta} ({ventana} meses)")
        con.execute("DELETE FROM core.hecho_mercado")
        _insertar(con, "core.hecho_mercado",
                  ["corte", "ciudad_id", "ventana_meses", "constructora", "proyecto_mercado", "segmento",
                   "brutas_prom_mes", "netas_prom_mes", "desist_prom_mes", "precio_promedio", "unidades", "inventario",
                   "es_once", "proyecto_id", "periodo_desde", "periodo_hasta", "meses"], filas)
        if sin := [f[4] for f in filas if f[12] and f[13] is None]:
            corrida.advertir(f"proyectos Once del mercado sin homologar: {sin}")
        info["leidas"], info["escritas"] = leidas, len(filas)

    if etapas.creadas:
        print(f"\n   Etapas creadas en dim_etapa (vienen de obra/Sinco, sin torres): "
              f"{[f'{codigo[p]} {n}' for p, n in etapas.creadas]}")

    _validar(con, cfg, corrida, resolver, codigo)


# ----------------------------------------------------------------------------- validacion
def _validar(con, cfg, corrida, resolver, codigo):
    with corrida.paso("socios: validacion contra data/staging de PR-15") as info:
        problemas = 0

        def _comparar(titulo, dw, pr15, tolerancia):
            nonlocal problemas
            dif = [(k, dw.get(k), pr15.get(k)) for k in sorted(set(dw) | set(pr15), key=str)
                   if dw.get(k) is None or pr15.get(k) is None or dw[k][0] != pr15[k][0]
                   or abs(dw[k][1] - pr15[k][1]) > tolerancia]
            if dif:
                problemas += 1
                print(f"   {titulo}: {len(dif)} diferencias de {len(pr15)} (primeras 10):")
                for k, a, b in dif[:10]:
                    print(f"      {k}: DW={a} PR-15={b}")
            else:
                print(f"   {titulo}: cuadra exacto ({len(pr15)} grupos)")

        def _staging_por_proyecto(archivo):
            s = fuentes.staging_pr015(cfg, archivo)
            s["pid"] = s["proyecto"].map(lambda p: resolver(p, "proyeccion"))
            s = s.groupby(["pid", "anio", "mes"])[["cantidad", "valor"]].sum()
            return {(codigo[int(p)], int(a), int(m)): (int(c), float(v)) for (p, a, m), (c, v) in s.iterrows()}

        # 1. Ventas brutas y desistimientos por proyecto y mes
        brutas = {(codigo[p], a, m): (n, float(v)) for p, a, m, n, v in con.execute("""
            WITH b AS (
                SELECT u.proyecto_id, c.fecha_cierre AS fecha, coalesce(c.valor_total, 0) AS valor
                FROM core.hecho_unidad_comercial c JOIN core.dim_unidad u USING (unidad_id)
                WHERE c.estado_venta = '2' AND c.fecha_cierre IS NOT NULL
                UNION ALL
                SELECT d.proyecto_id, d.fecha_venta, coalesce(d.valor_total, 0)
                FROM core.hecho_desistimiento d
                WHERE d.proyecto_id IS NOT NULL AND d.fecha_venta IS NOT NULL AND d.fecha_desistimiento IS NOT NULL)
            SELECT proyecto_id, extract(year FROM fecha)::int, extract(month FROM fecha)::int, count(*), sum(valor)
            FROM b GROUP BY 1, 2, 3""")}
        _comparar("ventas brutas por proyecto y mes", brutas, _staging_por_proyecto("ventas_brutas.csv"), 10)
        desist = {(codigo[p], a, m): (n, float(v)) for p, a, m, n, v in con.execute("""
            SELECT proyecto_id, extract(year FROM fecha_desistimiento)::int, extract(month FROM fecha_desistimiento)::int,
                   count(*), sum(coalesce(valor_total, 0))
            FROM core.hecho_desistimiento
            WHERE proyecto_id IS NOT NULL AND fecha_venta IS NOT NULL AND fecha_desistimiento IS NOT NULL
            GROUP BY 1, 2, 3""")}
        _comparar("desistimientos por proyecto y mes", desist, _staging_por_proyecto("desistimientos.csv"), 10)

        # 2. Costo planeado: la suma de los meses de PR-15 = ultimo acumulado planeado de la etapa
        s = fuentes.staging_pr015(cfg, "costo_planeado.csv")
        s["pid"] = s["proyecto"].map(lambda p: resolver(p, "proyeccion"))
        pr15 = {(codigo[int(p)], e): (0, float(v)) for (p, e), v in s.groupby(["pid", "etapa"])["valor"].sum().items()}
        dw = {(codigo[p], e): (0, float(v)) for p, e, v in con.execute("""
            SELECT DISTINCT ON (a.proyecto_id, a.etapa_id) a.proyecto_id, e.nombre, a.planeado_acum
            FROM core.hecho_avance_obra a JOIN core.dim_etapa e USING (etapa_id)
            WHERE a.planeado_acum IS NOT NULL ORDER BY a.proyecto_id, a.etapa_id, a.fecha DESC""")}
        dw = {k: v for k, v in dw.items() if k in pr15}       # PR-15 descarta etapas de prueba o sin costo real
        _comparar("costo planeado total por etapa", dw, pr15, 100)

        # 3. Factibilidad inicial y ultima por item (PR-15 en millones, DW en miles)
        s = fuentes.staging_pr015(cfg, "factibilidades_detalle.csv")
        s["pid"] = s["proyecto"].map(lambda p: resolver(p, "proyeccion"))
        pr15 = {(codigo[int(p)], ver, it): (0, float(v)) for p, ver, it, v in zip(s["pid"], s["version"], s["item"], s["valor"])}
        dw = {}
        for p, ver, concepto, valor, primera, ultima in con.execute("""
                SELECT proyecto_id, version, concepto, valor,
                       version = min(version) OVER (PARTITION BY proyecto_id),
                       version = max(version) OVER (PARTITION BY proyecto_id)
                FROM core.hecho_factibilidad"""):
            for nombre, es in (("inicial", primera), ("ultima", ultima)):
                if es:
                    dw[(codigo[p], nombre, concepto)] = (0, round(float(valor or 0) / 1000, 1))
        _comparar("factibilidad inicial y ultima por item", dw, pr15, 0.11)

        # 4. Mercado: filas por corte, ciudad y ventana (PR-15 solo guarda el corte mas reciente)
        s = fuentes.staging_pr015(cfg, "mercado.csv")
        pr15 = {(str(c), ci, int(v)): (int(n), 0.0) for (c, ci, v), n in s.groupby(["corte", "ciudad", "ventana_meses"]).size().items()}
        dw = {(f"{c:%Y%m}", ci, v): (n, 0.0) for c, ci, v, n in con.execute(
            "SELECT m.corte, c.nombre, m.ventana_meses, count(*) FROM core.hecho_mercado m "
            "JOIN core.dim_ciudad c USING (ciudad_id) GROUP BY 1, 2, 3")}
        dw = {k: v for k, v in dw.items() if (k[1], k[2]) in {(x[1], x[2]) for x in pr15} and k[0] in {x[0] for x in pr15}}
        _comparar("mercado: proyectos por corte, ciudad y ventana", dw, pr15, 0)

        if problemas:
            info["estado"] = "ADVERTENCIA"
            corrida.advertir(f"{problemas} validaciones de socios no cuadran contra PR-15")
        info["leidas"], info["escritas"] = 5, None
