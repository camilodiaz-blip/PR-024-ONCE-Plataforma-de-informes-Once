"""Normalizacion de nombres de proyecto y de unidad, comun a todas las fuentes."""
import math
import re
from collections import Counter
from dataclasses import dataclass


def vacio(valor) -> bool:
    return valor is None or (isinstance(valor, float) and math.isnan(valor)) or str(valor).strip() == ""


def espacios(texto) -> str:
    """Un solo espacio entre palabras y sin espacios al inicio o al final."""
    return re.sub(r"\s+", " ", str(texto)).strip()


def alias_proyecto(nombre):
    """Nombre de proyecto tal como se guarda en core.proyecto_alias: MAYUSCULAS, un solo espacio
    y sin sufijo ' TORRE n' (SmartHome divide algunos proyectos por torre: 'Candil Torre 2')."""
    if vacio(nombre):
        return None
    texto = re.sub(r"\s+TORRE\s+\d+$", "", espacios(nombre).upper())
    return texto or None


@dataclass(frozen=True)
class Unidad:
    tipo: str            # APTO | CASA | OTRO
    torre: int | None
    numero: int | None
    clave: str           # TORRE 1 APTO 102 | CASA 15 | CUPO


_RE_APTO = re.compile(r"TORRE (\d+) APTO (\d+)")
_RE_CASA = re.compile(r"CASA (\d+)")


def unidad(modulo):
    """'Torre 1 Apto 0102' / 'TORRE 1  APTO 102' / 'Torre 1 Apto0 102' -> TORRE 1 APTO 102.
    'Casa 015' -> CASA 15. Cualquier otro texto (CUPO, GENERAL, ...) -> tipo OTRO."""
    if vacio(modulo):
        return None
    texto = espacios(modulo).upper().replace("APTO0 ", "APTO ")
    if m := _RE_APTO.fullmatch(texto):
        torre, numero = int(m.group(1)), int(m.group(2))
        return Unidad("APTO", torre, numero, f"TORRE {torre} APTO {numero}")
    if m := _RE_CASA.fullmatch(texto):
        numero = int(m.group(1))
        return Unidad("CASA", None, numero, f"CASA {numero}")
    return Unidad("OTRO", None, None, texto)


class ResolverProyecto:
    """Traduce el nombre de proyecto de una fuente a proyecto_id usando core.proyecto_alias.
    Busca (fuente, alias); si no esta, el alias en cualquier fuente (si apunta a un solo proyecto).
    Los nombres que no resuelve (ej. 'Cliente Digital', 'Azul club residencial Indigo') se cuentan
    en no_resueltos y se ignoran."""

    def __init__(self, con):
        filas = con.execute("SELECT fuente, alias, proyecto_id FROM core.proyecto_alias").fetchall()
        self._por_fuente = {(f, a): p for f, a, p in filas}
        self._cualquiera = {}
        for _, a, p in filas:
            self._cualquiera.setdefault(a, set()).add(p)
        self.no_resueltos = Counter()

    def __call__(self, nombre, fuente="smarthome"):
        a = alias_proyecto(nombre)
        if a is None:
            return None
        pid = self._por_fuente.get((fuente, a))
        if pid is None:
            candidatos = self._cualquiera.get(a, set())
            pid = next(iter(candidatos)) if len(candidatos) == 1 else None
        if pid is None:
            self.no_resueltos[(fuente, a)] += 1
        return pid
