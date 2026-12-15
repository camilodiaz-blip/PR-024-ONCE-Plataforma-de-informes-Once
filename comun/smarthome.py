"""Cliente minimo, de solo lectura, del API REST de SmartHome.

El codigo de empresa (SMARTHOME_EMPRESA en .env) va en la ruta y es la credencial: nunca se imprime ni
se guarda. Los errores se reportan sin la URL.

Las respuestas traen datos personales (nombres, cedulas, contactos, usuario y clave web del cliente):
quien llama debe sacar solo los campos que necesita y no guardar ni imprimir la respuesta.
"""
import gzip
import json
import time
import urllib.error
import urllib.request

BASE = "https://api.smart-home.com.co/api/v1"
TIMEOUT = 30          # segundos por llamada
REINTENTOS = 2


class ErrorSmartHome(Exception):
    pass


class SmartHome:
    def __init__(self, empresa: str):
        if not empresa:
            raise SystemExit("Falta SMARTHOME_EMPRESA en .env (codigo de empresa del API de SmartHome)")
        self._empresa = empresa

    def _get(self, operacion: str, *partes: str) -> dict:
        url = "/".join([BASE, operacion, self._empresa, *partes])
        ultimo = None
        for intento in range(REINTENTOS + 1):
            try:
                req = urllib.request.Request(url, headers={"Accept-Encoding": "gzip"})
                with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                    cuerpo = r.read()
                if cuerpo[:2] == b"\x1f\x8b":
                    cuerpo = gzip.decompress(cuerpo)
                return json.loads(cuerpo)
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
                ultimo = e
                time.sleep(2 * (intento + 1))
        # Sin la URL: lleva la credencial
        raise ErrorSmartHome(f"{operacion} fallo despues de {REINTENTOS + 1} intentos: {type(ultimo).__name__}")

    def ventas(self, proyecto: str) -> list[dict]:
        """getSales: negocios del proyecto (trae datos personales: filtrar al usarlo)."""
        return self._get("getSales", proyecto).get("prospects") or []

    def eventos(self, proyecto: str, prospecto: str) -> list[dict]:
        """getProspectEvents: bitacora del cliente (texto libre con datos personales: no guardarlo)."""
        return self._get("getProspectEvents", proyecto, prospecto).get("events") or []
