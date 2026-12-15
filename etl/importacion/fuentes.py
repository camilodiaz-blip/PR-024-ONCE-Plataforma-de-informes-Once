"""Lectura de los archivos de PR-002 y PR-15, SOLO LECTURA y solo con las columnas permitidas.

Regla de datos personales: cada lector pide explicitamente sus columnas (usecols / columns), de
modo que nombre, cedula, correo, telefono, direccion, etc. no se cargan en memoria salvo donde
un paso los necesita (y ahi la cedula se convierte en huella de inmediato).
"""
import glob
import re
from functools import lru_cache
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

from comun.config import Config


def _csv(ruta: Path, columnas) -> pd.DataFrame:
    return pd.read_csv(ruta, encoding="utf-8-sig", usecols=columnas, dtype=str,
                       keep_default_na=False, na_values=[""])


def _parquet(ruta: Path, columnas) -> pd.DataFrame:
    disponibles = set(pq.read_schema(ruta).names)
    return pd.read_parquet(ruta, columns=[c for c in columnas if c in disponibles])


# ----------------------------------------------------------------------------- PR-002
def pr002(cfg: Config) -> Path:
    return cfg.ruta_pr002 / "data"


def fotos_historicas(cfg: Config) -> list[tuple[str, Path]]:
    """[(fecha 'YYYYMMDD', ruta)] de data/historico/clientes_detallado_YYYYMMDD.parquet, en orden."""
    salida = []
    for ruta in sorted(glob.glob(str(pr002(cfg) / "historico" / "clientes_detallado_*.parquet"))):
        if m := re.search(r"_(\d{8})\.parquet$", ruta):
            salida.append((m.group(1), Path(ruta)))
    return salida


@lru_cache(maxsize=1)
def _fotos_dimensiones(cfg: Config) -> pd.DataFrame:
    partes = []
    for fecha, ruta in fotos_historicas(cfg):
        df = _parquet(ruta, ["proyecto", "modulo", "asesor", "etapa_venta"])
        partes.append(df.assign(foto=fecha))
    return pd.concat(partes, ignore_index=True)


def fotos_para_dimensiones(cfg: Config) -> pd.DataFrame:
    """Columnas proyecto, modulo, asesor (no en las fotos antiguas), etapa_venta, foto. Sin datos personales."""
    return _fotos_dimensiones(cfg)


def clientes_actual_para_dimensiones(cfg: Config) -> pd.DataFrame:
    return _csv(pr002(cfg) / "analytics" / "clientes_detallado.csv",
                ["proyecto", "modulo", "asesor", "etapa_venta"])


# Columnas de las fotos que usa el paso de negocios. Las unicas personales son nombre, apellido
# (se guardan) y numero_identificacion (se convierte en huella al leer y se descarta).
COLUMNAS_FOTO_NEGOCIOS = [
    "proyecto", "id_prospecto", "nombre", "apellido", "numero_identificacion", "modulo", "etapa_venta",
    "encargo", "numero_escritura", "fecha_cierre", "fecha_escritura", "fecha_escritura_programada",
    "escritura_programada_anio", "escritura_programada_mes",
    "asesor", "escriturado", "en_alcance_no_escriturado", "subsidio", "credito", "pago_6_cuotas",
    "fecha_subsidio_aprobado", "subsidio_aprobado", "fecha_subsidio_radicado", "subsidio_radicado",
    "fecha_credito_aprobado", "credito_aprobado", "fecha_credito_radicado", "credito_radicado",
    "fecha_credito_negado", "credito_negado", "unidades_atadas",
]


def fotos_para_negocios(cfg: Config):
    """Genera (fecha_corte, DataFrame) por cada foto, en orden. La cedula se reemplaza por su
    huella (columna 'huella') apenas se lee; numero_identificacion no sale de esta funcion."""
    from comun.huella import huella
    for fecha, ruta in fotos_historicas(cfg):
        df = _parquet(ruta, COLUMNAS_FOTO_NEGOCIOS)
        if "numero_identificacion" in df:
            df["huella"] = [huella(c, cfg.clave_huella) for c in df.pop("numero_identificacion")]
        yield pd.Timestamp(fecha).date(), df


def clientes_raw_negocio(cfg: Config) -> pd.DataFrame:
    """Datos del negocio que no estan en las fotos, del raw de getSales (data/raw/clientes/*.parquet).
    SOLO estas columnas: el raw trae datos personales y credenciales del portal que no se leen."""
    partes = [_parquet(Path(r), ["prospectId", "offerPrice", "totalValue", "createdDate", "moduleRegistrationNumber"])
              for r in sorted(glob.glob(str(pr002(cfg) / "raw" / "clientes" / "*.parquet")))]
    return pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()


def referencia_unidades(cfg: Config) -> pd.DataFrame:
    """Unidades mencionadas en las listas de referencia (proyecto, modulo). Sin datos personales:
    de clientes_desistidos.csv solo se leen proyecto y modulo."""
    ref = pr002(cfg) / "referencia"
    partes = [
        _csv(ref / "unidades_meta_v4.csv", ["proyecto", "unidad"]).rename(columns={"unidad": "modulo"}),
        _csv(ref / "listas_en_legalizacion_manual.csv", ["proyecto", "modulo"]),
        _csv(ref / "listas_pendientes_avaluo_manual.csv", ["proyecto", "modulo"]),
        _csv(ref / "clientes_desistidos.csv", ["proyecto", "modulo"]),
    ]
    return pd.concat(partes, ignore_index=True)


def tareas_smarthome(cfg: Config) -> pd.DataFrame:
    """Todas las cargas de getTasks (data/raw/no_escriturados/tareas_tramites*.parquet), concatenadas
    en orden de archivo. NO se lee 'comments': es texto libre y ningun calculo lo usa."""
    columnas = ["prospectId", "taskListName", "CompanyTask", "prospectTaskListId",
                "scheduleDate", "startDate", "endDate", "raw_fecha_cargue"]
    rutas = sorted(glob.glob(str(pr002(cfg) / "raw" / "no_escriturados" / "tareas_tramites*.parquet")))
    partes = [_parquet(Path(r), columnas) for r in rutas]
    return pd.concat(partes, ignore_index=True) if partes else pd.DataFrame(columns=columnas)


def pagos_smarthome(cfg: Config) -> tuple[str, pd.DataFrame]:
    """(nombre del archivo, DataFrame) de la carga MAS RECIENTE de GetPaymentsRecords
    (data/raw/pagos/pagos_raw_YYYYMMDD.parquet). Sin datos personales (no trae prospecto)."""
    rutas = sorted(glob.glob(str(pr002(cfg) / "raw" / "pagos" / "pagos_raw_*.parquet")))
    if not rutas:
        raise FileNotFoundError("no hay archivos pagos_raw_*.parquet en PR-002")
    columnas = ["Project", "Module", "Date", "Amount", "TransactionType", "Type", "PaymentType",
                "PaymentTypeName", "raw_fecha_cargue"]
    return Path(rutas[-1]).name, _parquet(Path(rutas[-1]), columnas)


def referencia_pr002(cfg: Config, archivo: str, columnas) -> tuple[pd.DataFrame, "date"]:
    """(DataFrame, fecha de modificacion del archivo) de data/referencia de PR-002. De
    clientes_desistidos.csv se piden SOLO proyecto, id_prospecto y modulo (no nombre ni cedula)."""
    from datetime import date
    ruta = pr002(cfg) / "referencia" / archivo
    return _csv(ruta, columnas), date.fromtimestamp(ruta.stat().st_mtime)


def kpis_historicos(cfg: Config) -> dict[str, pd.DataFrame]:
    """data/historico/*.csv de PR-002 (indicadores agregados por proyecto, sin datos personales)."""
    return {r.name: pd.read_csv(r, encoding="utf-8-sig", dtype=str)
            for r in sorted((pr002(cfg) / "historico").glob("*.csv"))}


def usuarios_smarthome(cfg: Config) -> pd.DataFrame:
    """Usuarios (empleados) de SmartHome: solo userId y nombre. Sin correo ni celular."""
    rutas = sorted(glob.glob(str(pr002(cfg) / "raw" / "usuarios" / "usuarios_*.parquet")))
    if not rutas:
        return pd.DataFrame(columns=["userId", "firstName", "lastName"])
    return _parquet(Path(rutas[-1]), ["userId", "firstName", "lastName"])


# ----------------------------------------------------------------------------- PR-15
def pr015(cfg: Config) -> Path:
    return cfg.ruta_pr015 / "data"


def ventas_smarthome(cfg: Config) -> pd.DataFrame:
    """data/raw/ventas.csv (getProjectSummary): unidad, area y etapa de venta. Sin datos personales."""
    return _csv(pr015(cfg) / "raw" / "ventas.csv", ["project", "module", "area", "stage"])


def proyeccion_etapas(cfg: Config) -> pd.DataFrame:
    """Etapas y torres de cada proyecto segun la proyeccion: 'T1 - T7' = torres 1 y 7 (lista, no rango)."""
    df = _csv(pr015(cfg) / "raw" / "proyeccion_ventas_escrituracion_2026.csv", ["proyecto", "etapa", "torres"])
    return df.drop_duplicates()


def lanzamiento_etapas(cfg: Config) -> pd.DataFrame:
    return _csv(pr015(cfg) / "raw" / "lanzamiento_etapas.csv", ["proyecto", "etapa", "fecha_lanzamiento"])


def estado_torres(cfg: Config) -> pd.DataFrame:
    """EstadoProyectos.xlsx: PROYECTO, TORRE, ESTADO (lanzado, enConstruccion, terminada, porLanzar)."""
    return pd.read_excel(pr015(cfg) / "raw" / "EstadoProyectos.xlsx", usecols=["PROYECTO", "TORRE", "ESTADO"])


def fechas_proyectos(cfg: Config) -> pd.DataFrame:
    return _csv(pr015(cfg) / "analytics" / "fechas_proyectos.csv",
                ["proyecto", "fecha_inicio", "fuente_inicio", "fecha_terminacion"])


# Columnas de ventas.csv que se cargan. NO se leen owner, locationSource, activityStatus ni el
# resto: ningun calculo las usa.
COLUMNAS_VENTAS = ["id", "project", "module", "closeDate", "createdDate", "offerPrice", "modulePrice", "garagePrice",
                   "storagePrice", "featuresPrice", "discount", "financialDiscount", "financialCost", "totalValue",
                   "moduleStatus", "saleStatus", "probability", "saleCycle", "stage"]


def ventas_comercial(cfg: Config) -> pd.DataFrame:
    """data/raw/ventas.csv (getProjectSummary): registro comercial de cada unidad."""
    return _csv(pr015(cfg) / "raw" / "ventas.csv", COLUMNAS_VENTAS)


def desistimientos_historial(cfg: Config) -> pd.DataFrame:
    """Cambios de ciclo/etapa de los prospectos que alguna vez desistieron. Sin datos personales."""
    return _csv(pr015(cfg) / "raw" / "desistimientos_historial.csv", ["prospectId", "fecha", "ciclo", "etapa"])


def desistimientos_detalle(cfg: Config) -> pd.DataFrame:
    return _csv(pr015(cfg) / "raw" / "desistimientos_detalle.csv", ["prospectId", "proyecto", "module", "totalValue"])


def proyeccion_plan(cfg: Config) -> pd.DataFrame:
    return _csv(pr015(cfg) / "raw" / "proyeccion_ventas_escrituracion_2026.csv",
                ["proyecto", "etapa", "anio", "mes", "unidades_vender", "unidades_escriturar"])


def plan_simple(cfg: Config, archivo: str, columnas) -> pd.DataFrame:
    """ajuste_proyeccion_ventas.csv, pronostico_ventas.csv, metas_ventas.csv, factibilidad_ventas.csv."""
    return _csv(pr015(cfg) / "raw" / archivo, columnas)


def precios_proyeccion(cfg: Config) -> pd.DataFrame:
    """Precio de venta por etapa: 'Proyección en ventas 2026 proyectos actuales.xlsx' (raiz de PR-15),
    hoja 'Consol. Inven. Existente (2)'. El proyecto viene solo en la primera fila de cada bloque."""
    hoja = pd.read_excel(cfg.ruta_pr015 / "Proyección en ventas 2026 proyectos actuales.xlsx",
                         sheet_name="Consol. Inven. Existente (2)", usecols=["PROYECTO", "ETAPAS", "PRECIO DE VENTA"])
    hoja["PROYECTO"] = hoja["PROYECTO"].ffill()
    return hoja[hoja["ETAPAS"].astype(str).str.startswith("ETAPA")]


def valor_ganado(cfg: Config) -> pd.DataFrame:
    """BD Programacion Obra.xlsx, hoja 'Valor Ganado' (sin las filas de totales)."""
    df = pd.read_excel(pr015(cfg) / "raw" / "BD Programacion Obra.xlsx", sheet_name="Valor Ganado",
                       usecols=["Proyecto", "Etapa", "Presupuesto", "Fecha de Corte", "Fecha Proyecto",
                                "Valor planeado", "Valor ganado", "Costo real"])
    return df[df["Proyecto"].notna() & df["Fecha Proyecto"].notna()]


def costo_sinco(cfg: Config) -> pd.DataFrame:
    """Consumido acumulado por centro de costo y mes (Sinco.Adpro_EstadoProyectos)."""
    return _csv(pr015(cfg) / "raw" / "costo_sinco.csv", ["fecha", "Nombre_Proyecto", "Consumido"])


def factibilidades(cfg: Config) -> pd.DataFrame:
    return pd.read_excel(pr015(cfg) / "raw" / "FactibilidadesPorProyecto.xlsx",
                         usecols=["PROYECTO", "FECHA", "ITEM", "VALOR"])


def archivos_mercado(cfg: Config) -> list[Path]:
    return sorted(p for p in (pr015(cfg) / "raw" / "mercado").glob("mercado_*.xlsx") if not p.name.startswith("~$"))


def staging_pr015(cfg: Config, archivo: str) -> pd.DataFrame:
    """Archivos de data/staging de PR-15, solo para validar (no se cargan)."""
    return pd.read_csv(pr015(cfg) / "staging" / archivo, encoding="utf-8-sig")
