"""Valida mart.escrituracion_negocio / mart.escrituracion_corte contra el informe de PR-002.

Uso (desde la raiz del proyecto):
    python -m etl.validacion.escrituracion --usuario correo@onceconstructora.com

Se conecta como plataforma_admin (pide la clave; o la toma de PGPASSWORD) y consulta las vistas
como lo haria la app: con app.usuario = el correo dado, que debe poder abrir ESCRITURACION.
No escribe nada.

Comprueba:
  1. Seguridad: sin usuario de sesion las vistas no devuelven filas; con el usuario, si.
  2. Cortes: cada foto de PR-002 (data/historico) esta en mart.escrituracion_corte, con sus comites.
  3. Por cada informe_escrituracion_AAAAMMDD.html cuya fecha es una foto y que trae id_prospecto
     (desde 2026-10-26), cliente por cliente (CATEGORIA_TRAMITES): proyecto, torre, modulo, nombre,
     categoria, subcategoria, periodo y unidades atadas. Y la tabla de pendientes (PENDIENTES):
     modulo, motivo, categoria y periodo.
     Diferencias esperadas, que salen como AVISO y no como ERROR: nombres corregidos despues del
     corte y escrituradas cuya fecha de escritura se corrigio despues (el DW guarda las vigentes), y
     unidades atadas de las fotos que no traian el dato.
  4. data/historico/indicadores_por_proyecto.csv: conteo por corte, proyecto, periodo y categoria.
  5. Arbol de la meta (mart.escrituracion_arbol) por proyecto y por cada cifra contra ARBOL_META del
     informe (desde 2026-12-14) y DATOS de arbol_meta_escrituracion_v3_AAAAMMDD.html (mismo calculo).
     Diferencia esperada (AVISO): los "pasan" de proyectos SEGUN_ENTIDAD cuando el banco del credito cambio
     despues del corte (core.hecho_financiacion guarda el vigente) o si no se ha corrido el paso financiacion.
No imprime nombres de clientes: solo id_prospecto y modulo.
"""
import argparse
import getpass
import json
import os
import re
import sys
import unicodedata
from collections import Counter
from datetime import date

import pandas as pd
import psycopg

from comun import config
from comun import normalizar as nz

CATEGORIAS = {"Escrituradas", "Listo", "Radicados", "Pdt un Radicado", "Sin Radicados"}
CAMPOS_CLIENTE = ("proyecto_id", "torre", "modulo", "cliente", "categoria", "subcategoria", "orden", "unidades_atadas")
MAX_EJEMPLOS = 5


def _fecha(aaaammdd):
    return date(int(aaaammdd[:4]), int(aaaammdd[4:6]), int(aaaammdd[6:]))


def _constante_js(texto, nombre):
    m = re.search(r"^const %s = (.*);\s*$" % nombre, texto, re.M)
    return json.loads(m.group(1)) if m else None


def _int0(v):
    return 0 if v is None or (isinstance(v, float) and pd.isna(v)) else int(v)


def _texto(v):
    """Texto con un solo espacio entre palabras (PR-002 trae modulos como 'Torre 6  Apto 0201')."""
    return None if v is None or (isinstance(v, float) and pd.isna(v)) or str(v).strip() == "" else " ".join(str(v).split())


def _nombre(v):
    """Nombre para comparar: mayusculas, sin tildes y con un solo espacio."""
    t = unicodedata.normalize("NFKD", v or "").encode("ascii", "ignore").decode()
    return " ".join(t.upper().split())


# Campo de la vista -> clave en CATEGORIA_TRAMITES del HTML, y como se normaliza el valor del HTML
_CLAVE_HTML = {"proyecto_id": "proyecto", "torre": "torre", "modulo": "modulo", "cliente": "cliente",
               "categoria": "categoria", "subcategoria": "subcategoria", "orden": "orden",
               "unidades_atadas": "unidades_atadas"}
_VALOR_HTML = {"torre": _texto, "modulo": _texto, "cliente": _texto, "categoria": lambda v: v,
               "subcategoria": lambda v: v, "orden": lambda v: v, "unidades_atadas": _int0}


class Reporte:
    def __init__(self):
        self.fallas = 0

    def ok(self, msg):
        print(f"   OK  {msg}")

    def aviso(self, msg, ejemplos=()):
        print(f"   AVISO  {msg}")
        for e in list(ejemplos)[:MAX_EJEMPLOS]:
            print(f"          {e}")

    def falla(self, msg, ejemplos=()):
        self.fallas += 1
        print(f"   ERROR  {msg}")
        for e in list(ejemplos)[:MAX_EJEMPLOS]:
            print(f"          {e}")


def _conectar(cfg, usuario_bd):
    clave = os.environ.get("PGPASSWORD") or getpass.getpass(f"Clave de {usuario_bd}: ")
    return psycopg.connect(host=cfg.dw_host, port=cfg.dw_port, dbname=cfg.dw_nombre, user=usuario_bd,
                           password=clave, autocommit=True, application_name="plataforma-validacion",
                           connect_timeout=15)


def _vista_al_corte(con, corte):
    filas = con.execute(
        "SELECT id_prospecto, proyecto_id, torre, modulo, cliente, categoria, subcategoria, orden_periodo, "
        "       unidades_atadas, pendiente, motivo_pendiente "
        "FROM mart.escrituracion_negocio "
        "WHERE valido_desde <= %s AND (valido_hasta IS NULL OR valido_hasta > %s)", (corte, corte)).fetchall()
    return filas


def validar_seguridad(con, usuario, rep):
    print("\n== 1. Seguridad")
    con.execute("SELECT set_config('app.usuario', '', false)")
    n = con.execute("SELECT (SELECT count(*) FROM mart.escrituracion_negocio) + "
                    "(SELECT count(*) FROM mart.escrituracion_corte)").fetchone()[0]
    if n == 0:
        rep.ok("sin usuario de sesion las vistas no devuelven filas")
    else:
        rep.falla(f"sin usuario de sesion las vistas devuelven {n} filas")
    con.execute("SELECT set_config('app.usuario', %s, false)", (usuario,))
    n = con.execute("SELECT count(*) FROM mart.escrituracion_negocio").fetchone()[0]
    if n == 0:
        raise SystemExit(f"   {usuario} no puede abrir ESCRITURACION (o no existe / no esta activo): "
                         "no se puede seguir validando")
    rep.ok(f"con {usuario}: {n} filas en mart.escrituracion_negocio")


def validar_cortes(con, fotos, rep):
    print("\n== 2. Cortes")
    cortes = {f: (c, a) for f, c, a in con.execute(
        "SELECT fecha_corte, es_comite, comite_anio_mes FROM mart.escrituracion_corte")}
    comites = dict(con.execute("SELECT fecha_corte, anio_mes FROM referencia.corte_comite").fetchall())
    # Una foto sin cambios no aparece como corte: su estado es el del corte anterior
    sin_cambios = [f for f in fotos if f not in cortes]
    rep.ok(f"{len(cortes)} cortes; {sum(c for c, _ in cortes.values())} de comite "
           f"({', '.join(str(f) for f in sorted(comites))})")
    if sin_cambios:
        print(f"   (fotos sin ningun cambio respecto al corte anterior, no listadas como corte: "
              f"{', '.join(str(f) for f in sin_cambios)})")
    malos = [f for f, a in comites.items() if cortes.get(f) != (True, a)]
    if malos:
        rep.falla("cortes de comite mal marcados", malos)
    # Una fila por negocio en cada corte
    dup = con.execute(
        "SELECT c.fecha_corte, count(*) - count(DISTINCT e.negocio_id) FROM mart.escrituracion_corte c "
        "JOIN mart.escrituracion_negocio e ON e.valido_desde <= c.fecha_corte "
        "     AND (e.valido_hasta IS NULL OR e.valido_hasta > c.fecha_corte) "
        "GROUP BY 1 HAVING count(*) <> count(DISTINCT e.negocio_id)").fetchall()
    if dup:
        rep.falla("hay negocios con mas de una fila vigente en un corte", dup)
    else:
        rep.ok("cada negocio tiene una sola fila vigente en cada corte")


def validar_html(con, resolver, ruta_html, corte, rep):
    texto = ruta_html.read_text(encoding="utf-8")
    registros = _constante_js(texto, "CATEGORIA_TRAMITES")
    pendientes = _constante_js(texto, "PENDIENTES") or []
    if (registros is None or not {r["categoria"] for r in registros} <= CATEGORIAS
            or "id_prospecto" not in registros[0]):
        print(f"   {corte}: omitido (informe de una version anterior del dashboard, sin id_prospecto)")
        return

    dw_filas = _vista_al_corte(con, corte)
    dw = {f[0]: dict(zip(CAMPOS_CLIENTE, f[1:9])) for f in dw_filas}
    html = {}
    for r in registros:
        pid = resolver(r["proyecto"])
        if pid is None:          # proyecto que no se carga al DW (ej. Indigo)
            continue
        html[r["id_prospecto"]] = {c: _VALOR_HTML[c](r[_CLAVE_HTML[c]]) if c != "proyecto_id" else pid
                                   for c in CAMPOS_CLIENTE}

    errores, avisos = [], []
    solo_dw, solo_html = set(dw) - set(html), set(html) - set(dw)
    if solo_dw or solo_html:
        errores.append((f"clientes solo en el DW: {len(solo_dw)}, solo en el HTML: {len(solo_html)}",
                        sorted(solo_dw)[:3] + sorted(solo_html)[:3]))
    comunes = sorted(set(dw) & set(html))
    for campo in CAMPOS_CLIENTE:
        if campo == "cliente":
            # El DW guarda el nombre vigente: los cambios de nombre posteriores al corte son esperados.
            # El nombre no se imprime.
            dif = [i for i in comunes if _nombre(dw[i]["cliente"]) != _nombre(html[i]["cliente"])]
            if dif:
                avisos.append((f"nombre: {len(dif)} clientes con otro nombre (el DW guarda el nombre vigente)", dif))
            continue
        if campo == "unidades_atadas":
            sin_dato = sum(1 for i in comunes if dw[i][campo] is None)
            if sin_dato:
                avisos.append((f"unidades atadas: la foto no traia el dato ({sin_dato} clientes sin comparar)", ()))
            dif = [(i, dw[i][campo], html[i][campo]) for i in comunes
                   if dw[i][campo] is not None and dw[i][campo] != html[i][campo]]
        else:
            dif = [(i, dw[i][campo], html[i][campo]) for i in comunes if dw[i][campo] != html[i][campo]]
        if campo == "orden":
            # Escrituradas: el DW usa la fecha de escritura vigente (pudo corregirse despues del corte)
            esc = [d for d in dif if dw[d[0]]["categoria"] == "Escrituradas"]
            if esc:
                avisos.append((f"periodo: {len(esc)} escrituradas con otra fecha de escritura (el DW usa la vigente)",
                               [f"{i}: DW={d} HTML={h}" for i, d, h in esc]))
            dif = [d for d in dif if d not in esc]
        if dif:
            errores.append((f"{campo}: {len(dif)} clientes distintos", [f"{i}: DW={d!r} HTML={h!r}" for i, d, h in dif]))

    # Tabla de pendientes (el HTML no trae id_prospecto): multiconjunto de
    # (proyecto, modulo, motivo, categoria mostrada, periodo)
    p_dw = Counter((f[1], f[3], f[10], f[6] or f[5], f[7]) for f in dw_filas if f[9])
    p_html = Counter((pid, _texto(p["modulo"]), _texto(p["motivo"]), p["categoria"], p["orden"])
                     for p in pendientes if (pid := resolver(p["proyecto"])) is not None)
    if p_dw != p_html:
        ej = [f"solo DW: {k}" for k in (p_dw - p_html)] + [f"solo HTML: {k}" for k in (p_html - p_dw)]
        errores.append((f"pendientes: DW {sum(p_dw.values())} vs HTML {sum(p_html.values())}", ej))

    for msg, ej in errores:
        rep.falla(f"{corte}: {msg}", ej)
    if not errores:
        rep.ok(f"{corte}: {len(dw)} clientes y {sum(p_html.values())} pendientes, iguales al HTML")
    for msg, ej in avisos:
        rep.aviso(f"{corte}: {msg}", ej if "nombre" not in msg else ())


def validar_indicadores(con, resolver, ruta_csv, fotos, rep):
    print("\n== 4. indicadores_por_proyecto.csv (conteos por corte, proyecto, periodo y categoria)")
    csv = pd.read_csv(ruta_csv, encoding="utf-8-sig")
    categorias = [c for c in csv.columns if c in CATEGORIAS]
    for fecha, grupo in csv.groupby("fecha_corte"):
        corte = date.fromisoformat(fecha)
        if corte not in fotos:
            print(f"   {corte}: omitido (no hay foto de esa fecha)")
            continue
        esperado = Counter()
        for _, r in grupo.iterrows():
            pid = resolver(r["proyecto"])
            if pid is None:
                continue
            for c in categorias:
                if r[c]:
                    esperado[(pid, int(r["orden"]), c)] += int(r[c])
        obtenido = Counter({(pid, orden, cat): n for pid, orden, cat, n in con.execute(
            "SELECT proyecto_id, orden_periodo, categoria, count(*) FROM mart.escrituracion_negocio "
            "WHERE valido_desde <= %s AND (valido_hasta IS NULL OR valido_hasta > %s) GROUP BY 1, 2, 3",
            (corte, corte))})
        if esperado == obtenido:
            rep.ok(f"{corte}: {sum(obtenido.values())} clientes en {len(obtenido)} grupos, iguales")
        else:
            claves = sorted(set(esperado) | set(obtenido), key=str)
            ej = [f"proyecto_id={k[0]} periodo={k[1]} {k[2]}: DW={obtenido.get(k, 0)} CSV={esperado.get(k, 0)}"
                  for k in claves if esperado.get(k, 0) != obtenido.get(k, 0)]
            if all(k[2] == "Escrituradas" for k in claves if esperado.get(k, 0) != obtenido.get(k, 0)):
                rep.aviso(f"{corte}: {len(ej)} grupos distintos, solo en Escrituradas (el DW usa la fecha de "
                          "escritura vigente)", ej)
            else:
                rep.falla(f"{corte}: {len(ej)} grupos distintos", ej)


# Cifras del arbol de PR-002 (arbol_meta_2026_v3.calcular_por_proyecto) a partir de las cajas
# El arbol v3 del 2026-11-30 se genero con una version anterior del calculo de PR-002: sin quitar el
# espacio final de 'VERDELIMA ' en las fotos del 24-jul al 3-ago (perdia esos clientes: menos
# desistimientos y revendidas en Verdelima) y con otra regla en Turquesa. Desde el 2026-12-01 el calculo
# es el vigente.
ARBOL_DESDE = date(2026, 12, 1)
_CIFRAS_ARBOL = ("esc", "esc_desde", "listas", "rph", "rad_sub", "rad_cre", "movidas", "movidas_desde", "negado",
                 "sin_radicar", "nada_aprobado", "desist", "desist_desde", "revendidas",
                 "pasan_rph", "pasan_ava", "pasan_sub", "pasan_cre", "legal_turq")


def _cifras_dw(con, corte):
    reglas = {pid: (avaluo, pasan) for pid, avaluo, pasan in con.execute(
        "SELECT proyecto_id, listas_pendientes_avaluo, pasan_anio_siguiente FROM referencia.regla_meta "
        "WHERE anio = %s", (corte.year,))}
    res = {pid: Counter() for pid in reglas}
    for pid, caja, pasa, desde in con.execute(
            "SELECT proyecto_id, caja, pasa_anio_siguiente, desde_comite FROM mart.escrituracion_arbol(%s)", (corte,)):
        c = res[pid]
        nombre = {"legalizacion": "listas", "avaluo": "listas", "revendida": "revendidas"}.get(caja, caja)
        c[nombre] += 1
        if desde and caja in ("esc", "movidas", "desist"):
            c[f"{caja}_desde"] += 1
        if pasa:
            c[{"rph": "pasan_rph", "avaluo": "pasan_ava", "rad_sub": "pasan_sub", "rad_cre": "pasan_cre"}[caja]] += 1
        if caja == "legalizacion" and reglas[pid][0]:
            c["legal_turq"] += 1
    return res, {pid for pid, (_, pasan) in reglas.items() if pasan == "SEGUN_ENTIDAD"}


def validar_arbol(con, resolver, informes, arboles_v3, fotos, rep):
    print("\n== 5. Arbol de la meta (seccion del informe de escrituracion)")
    fuentes_arbol = {}
    for corte, ruta in arboles_v3.items():
        datos = _constante_js(ruta.read_text(encoding="utf-8"), "DATOS")
        if datos:
            fuentes_arbol[corte] = (datos, ruta.name)
    for corte, ruta in informes.items():
        datos = _constante_js(ruta.read_text(encoding="utf-8"), "ARBOL_META")
        if datos:
            fuentes_arbol[corte] = (datos, ruta.name)
    for corte in sorted(fuentes_arbol):
        datos, archivo = fuentes_arbol[corte]
        if corte not in fotos:
            print(f"   {corte}: omitido (no hay foto de esa fecha)")
            continue
        if corte < ARBOL_DESDE:
            print(f"   {corte}: omitido ({archivo} es de una version anterior del calculo de PR-002)")
            continue
        dw, por_entidad = _cifras_dw(con, corte)
        errores, avisos = [], []
        for nombre, cifras in datos.items():
            pid = resolver(nombre)
            if pid is None or pid not in dw:
                errores.append(f"{nombre}: proyecto sin regla_meta en el DW")
                continue
            for k in _CIFRAS_ARBOL:
                if k not in cifras:
                    continue
                if dw[pid][k] != cifras[k]:
                    linea = f"{nombre}: {k} DW={dw[pid][k]} PR-002={cifras[k]}"
                    (avisos if k.startswith("pasan_") and pid in por_entidad else errores).append(linea)
        if errores:
            rep.falla(f"{corte} ({archivo}): {len(errores)} cifras distintas", errores)
        else:
            rep.ok(f"{corte} ({archivo}): {len(datos)} proyectos, todas las cifras iguales")
        if avisos:
            rep.aviso(f"{corte}: pasan segun la entidad del credito (el DW usa la entidad vigente, que pudo cambiar "
                      "despues del corte; o falta correr el paso financiacion)", avisos)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--usuario", required=True, help="correo de un usuario que puede abrir ESCRITURACION")
    parser.add_argument("--usuario-bd", default="plataforma_admin")
    args = parser.parse_args()

    cfg = config.cargar()
    datos = cfg.ruta_pr002 / "data"
    fotos = sorted(_fecha(m.group(1)) for p in (datos / "historico").glob("clientes_detallado_*.parquet")
                   if (m := re.fullmatch(r"clientes_detallado_(\d{8})\.parquet", p.name)))
    informes = {_fecha(m.group(1)): p for p in (datos / "reportes").glob("informe_escrituracion_*.html")
                if (m := re.fullmatch(r"informe_escrituracion_(\d{8})\.html", p.name))}
    arboles_v3 = {_fecha(m.group(1)): p for p in (datos / "reportes").glob("arbol_meta_escrituracion_v3_*.html")
                  if (m := re.fullmatch(r"arbol_meta_escrituracion_v3_(\d{8})\.html", p.name))}

    rep = Reporte()
    with _conectar(cfg, args.usuario_bd) as con:
        resolver = nz.ResolverProyecto(con)
        validar_seguridad(con, args.usuario.strip().lower(), rep)
        validar_cortes(con, fotos, rep)
        print("\n== 3. Informes HTML de PR-002, cliente por cliente")
        for corte in sorted(informes):
            if corte in fotos:
                validar_html(con, resolver, informes[corte], corte, rep)
        validar_indicadores(con, resolver, datos / "historico" / "indicadores_por_proyecto.csv", set(fotos), rep)
        validar_arbol(con, resolver, informes, arboles_v3, set(fotos), rep)
        if resolver.no_resueltos:
            print(f"\n   Proyectos de PR-002 sin equivalente en el DW (no se comparan): "
                  f"{dict(resolver.no_resueltos)}")

    print(f"\n{'Todo cuadra.' if not rep.fallas else f'{rep.fallas} validaciones con diferencias.'}")
    sys.exit(1 if rep.fallas else 0)


if __name__ == "__main__":
    main()
