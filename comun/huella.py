"""Huella de la cedula: HMAC-SHA256 con la clave DW_CLAVE_HUELLA del .env.

Solo sirve para comparar igualdad (ej. unidades atadas: cedula en SmartHome vs. estado de
cuentas). No permite recuperar la cedula ni probar cedulas por fuerza bruta sin la clave.
La cedula NUNCA se guarda en claro.
"""
import hashlib
import hmac
import re

from comun.normalizar import vacio


def huella(cedula, clave: bytes):
    """Huella en hex de la cedula normalizada (solo digitos, sin ceros a la izquierda), o None."""
    if vacio(cedula):
        return None
    texto = str(cedula).strip()
    if texto.endswith(".0"):          # cedulas leidas como numero decimal
        texto = texto[:-2]
    digitos = re.sub(r"\D", "", texto).lstrip("0")
    if not digitos:
        return None
    return hmac.new(clave, digitos.encode("ascii"), hashlib.sha256).hexdigest()
