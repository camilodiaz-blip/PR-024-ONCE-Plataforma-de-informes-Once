"""Importacion inicial a dw_once desde PR-002 y PR-15 (solo lectura sobre esos proyectos).

Uso (desde la raiz del proyecto, con el entorno activado: entorno.cmd):
    python -m etl.importacion.importar --paso dimensiones --simular   # hace todo y lo deshace
    python -m etl.importacion.importar --paso dimensiones             # guarda

Cada ejecucion queda registrada en etl.corrida / etl.corrida_paso (tambien las simulaciones).
"""
import argparse
import sys
import time

from comun import config
from comun.bd import Corrida, conectar
from etl.importacion import (p1_dimensiones, p2_negocios, p3_tareas_pagos, p4_socios, p5_referencia,
                              p6_financiacion)

PASOS = {
    "dimensiones": p1_dimensiones.ejecutar,
    "negocios": p2_negocios.ejecutar,
    "tareas_pagos": p3_tareas_pagos.ejecutar,
    "socios": p4_socios.ejecutar,
    "referencia": p5_referencia.ejecutar,
    "financiacion": p6_financiacion.ejecutar,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--paso", required=True, choices=[*PASOS, "todos"])
    parser.add_argument("--simular", action="store_true",
                        help="ejecuta todo dentro de una transaccion y la deshace al final")
    args = parser.parse_args()

    cfg = config.cargar()
    seleccion = list(PASOS) if args.paso == "todos" else [args.paso]
    inicio = time.time()
    print(f"Importacion inicial: {', '.join(seleccion)}{'  (SIMULACION: no se guarda nada)' if args.simular else ''}")

    with Corrida(cfg, "importacion_inicial") as corrida, conectar(cfg) as con:
        print(f"corrida_id = {corrida.id}")
        for nombre in seleccion:
            PASOS[nombre](con, cfg, corrida)
        if args.simular:
            con.rollback()
            corrida.mensaje = ("SIMULACION (deshecha). " + (corrida.mensaje or "")).strip()
            print("\nSIMULACION: se deshicieron todos los cambios.")
        else:
            con.commit()
            print("\nCambios guardados.")
    print(f"Estado de la corrida: {corrida.estado}. Duracion: {time.time() - inicio:.0f} s")
    return 0 if corrida.estado != "ERROR" else 1


if __name__ == "__main__":
    sys.exit(main())
