"""Configuracion del proyecto, leida del archivo .env de la raiz (nunca se sube a Git)."""
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

RAIZ = Path(__file__).resolve().parents[1]

_OBLIGATORIAS = ("DW_HOST", "DW_PORT", "DW_NOMBRE", "DW_USUARIO_ETL", "DW_CLAVE_ETL",
                 "DW_CLAVE_HUELLA", "RUTA_PR002", "RUTA_PR015")


@dataclass(frozen=True)
class Config:
    dw_host: str
    dw_port: int
    dw_nombre: str
    dw_usuario_etl: str
    dw_clave_etl: str = ""        # no se muestra en repr
    clave_huella: bytes = b""     # no se muestra en repr
    ruta_pr002: Path = Path()
    ruta_pr015: Path = Path()
    smarthome_empresa: str = ""   # codigo de empresa del API de SmartHome: es la credencial; no se muestra

    def __repr__(self):
        return (f"Config(dw={self.dw_usuario_etl}@{self.dw_host}:{self.dw_port}/{self.dw_nombre}, "
                f"pr002={self.ruta_pr002}, pr015={self.ruta_pr015})")


def cargar() -> Config:
    valores = dotenv_values(RAIZ / ".env")
    faltan = [k for k in _OBLIGATORIAS if not valores.get(k)]
    if faltan:
        raise SystemExit(f"Faltan variables en {RAIZ / '.env'}: {', '.join(faltan)} (ver .env.example)")
    return Config(
        dw_host=valores["DW_HOST"],
        dw_port=int(valores["DW_PORT"]),
        dw_nombre=valores["DW_NOMBRE"],
        dw_usuario_etl=valores["DW_USUARIO_ETL"],
        dw_clave_etl=valores["DW_CLAVE_ETL"],
        clave_huella=bytes.fromhex(valores["DW_CLAVE_HUELLA"]),
        ruta_pr002=Path(valores["RUTA_PR002"]),
        ruta_pr015=Path(valores["RUTA_PR015"]),
        smarthome_empresa=valores.get("SMARTHOME_EMPRESA") or "",
    )
