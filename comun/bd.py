"""Conexion a dw_once y registro de corridas del ETL (etl.corrida / etl.corrida_paso).

El registro de corridas usa una conexion aparte en autocommit: queda guardado aunque la
transaccion de datos se deshaga (simulacion o error).
"""
import traceback
from contextlib import contextmanager

import psycopg

from comun.config import Config


def conectar(cfg: Config, autocommit: bool = False) -> psycopg.Connection:
    return psycopg.connect(host=cfg.dw_host, port=cfg.dw_port, dbname=cfg.dw_nombre,
                           user=cfg.dw_usuario_etl, password=cfg.dw_clave_etl,
                           autocommit=autocommit, application_name="plataforma-etl",
                           connect_timeout=15)


class Corrida:
    """Una corrida del ETL. Uso:

        with Corrida(cfg, 'importacion_inicial') as corrida:
            with corrida.paso('dimensiones: etapas') as info:
                ...
                info['leidas'], info['escritas'] = 10, 8
    """

    def __init__(self, cfg: Config, pipeline: str, fecha_corte=None):
        self._log = conectar(cfg, autocommit=True)
        self.id = self._log.execute(
            "INSERT INTO etl.corrida (pipeline, fecha_corte) VALUES (%s, %s) RETURNING corrida_id",
            (pipeline, fecha_corte)).fetchone()[0]
        self.estado = "OK"
        self.mensaje = None

    def __enter__(self):
        return self

    def __exit__(self, tipo, error, tb):
        if error is not None:
            self.estado, self.mensaje = "ERROR", f"{tipo.__name__}: {error}"[:2000]
        self._log.execute(
            "UPDATE etl.corrida SET fin = now(), estado = %s, mensaje = %s WHERE corrida_id = %s",
            (self.estado, self.mensaje, self.id))
        self._log.close()
        return False

    def advertir(self, mensaje: str):
        """Marca la corrida con ADVERTENCIA (sin detenerla) y acumula el mensaje."""
        print(f"  ADVERTENCIA: {mensaje}")
        if self.estado == "OK":
            self.estado = "ADVERTENCIA"
        self.mensaje = (f"{self.mensaje} | {mensaje}" if self.mensaje else mensaje)[:2000]

    @contextmanager
    def paso(self, nombre: str):
        paso_id = self._log.execute(
            "INSERT INTO etl.corrida_paso (corrida_id, paso) VALUES (%s, %s) RETURNING corrida_paso_id",
            (self.id, nombre)).fetchone()[0]
        info = {"leidas": None, "escritas": None, "estado": "OK"}
        print(f"\n== {nombre}")
        try:
            yield info
        except Exception:
            self._log.execute(
                "UPDATE etl.corrida_paso SET fin = now(), estado = 'ERROR', error = %s WHERE corrida_paso_id = %s",
                (traceback.format_exc()[-2000:], paso_id))
            raise
        self._log.execute(
            "UPDATE etl.corrida_paso SET fin = now(), estado = %s, filas_leidas = %s, filas_escritas = %s "
            "WHERE corrida_paso_id = %s",
            (info["estado"], info["leidas"], info["escritas"], paso_id))
        print(f"   leidas: {info['leidas']}  escritas: {info['escritas']}  estado: {info['estado']}")
