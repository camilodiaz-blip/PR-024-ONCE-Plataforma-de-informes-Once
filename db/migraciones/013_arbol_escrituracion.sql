-- =============================================================================
-- 013_arbol_escrituracion.sql
-- Arbol de la meta DENTRO del informe de escrituracion (seccion "Seguimiento desde el comite" de
-- 6_dashboard.py de PR-002 = arbol_meta_2026_v3.calcular_por_proyecto(usar_causales=False)).
-- El arbol no es un informe aparte.
--
-- 1. referencia.regla_meta: reglas del arbol por anio y proyecto (los proyectos con fila son los
--    que tienen meta ese anio).
-- 2. mart.escrituracion_arbol(corte): una fila por cliente con su caja del arbol al corte.
-- 3. Limpieza de lo que solo servia para el arbol aparte (v3 con causales y v4 con lista):
--    lista META_2026_V4, causales de "pasan a 2027" y el informe ARBOL_META.
--
-- Despues de aplicarla, volver a correr el paso 5 (ya sin lista ni causales):
--   python -m etl.importacion.importar --paso referencia
-- Ejecutar con plataforma_admin:
--   psql -U plataforma_admin -h localhost -d dw_once -f db/migraciones/013_arbol_escrituracion.sql
-- =============================================================================
\encoding UTF8
\set ON_ERROR_STOP on

BEGIN;

-- -----------------------------------------------------------------------------
-- 1. Reglas del arbol por anio y proyecto
-- -----------------------------------------------------------------------------
CREATE TABLE referencia.regla_meta (
    anio                     smallint NOT NULL,
    proyecto_id              smallint NOT NULL REFERENCES core.dim_proyecto,
    sin_subsidio             boolean  NOT NULL DEFAULT false,
    listas_pendientes_rph    boolean  NOT NULL DEFAULT false,
    listas_pendientes_avaluo boolean  NOT NULL DEFAULT false,
    pasan_anio_siguiente     text     NOT NULL DEFAULT 'NINGUNO'
                             CHECK (pasan_anio_siguiente IN ('NINGUNO', 'TODOS', 'SEGUN_ENTIDAD')),
    entidades_pasan          smallint[],
    PRIMARY KEY (anio, proyecto_id),
    CHECK ((pasan_anio_siguiente = 'SEGUN_ENTIDAD') = (entidades_pasan IS NOT NULL))
);
COMMENT ON TABLE referencia.regla_meta IS
    'Reglas del arbol de la meta de escrituracion por anio y proyecto. Solo los proyectos con fila tienen meta ese anio';
COMMENT ON COLUMN referencia.regla_meta.sin_subsidio IS
    'Se clasifica como si el subsidio no se requiriera, aunque SmartHome lo marque';
COMMENT ON COLUMN referencia.regla_meta.listas_pendientes_rph IS
    'Sus listas quedan pendientes de RPH';
COMMENT ON COLUMN referencia.regla_meta.listas_pendientes_avaluo IS
    'Sus listas quedan pendientes de avaluo, salvo las unidades con ajuste EN_LEGALIZACION';
COMMENT ON COLUMN referencia.regla_meta.pasan_anio_siguiente IS
    'Nivel final: si sus listas pendientes (RPH, avaluo) y radicados pasan al anio siguiente: NINGUNO, TODOS o SEGUN_ENTIDAD del credito';
COMMENT ON COLUMN referencia.regla_meta.entidades_pasan IS
    'core.dim_entidad.entidad_id de los creditos que pasan (con SEGUN_ENTIDAD)';

INSERT INTO referencia.regla_meta (anio, proyecto_id, sin_subsidio, listas_pendientes_rph, listas_pendientes_avaluo,
                                   pasan_anio_siguiente, entidades_pasan)
SELECT 2026, p.proyecto_id, v.sin_subsidio, v.rph, v.avaluo, v.pasan,
       CASE WHEN v.pasan = 'SEGUN_ENTIDAD' THEN
           (SELECT array_agg(e.entidad_id ORDER BY e.entidad_id) FROM core.dim_entidad e
            WHERE e.tipo = 'BANCO' AND e.nombre IN ('FNA', 'Banco Agrario'))
       END
FROM (VALUES
        ('CELESTE',               true,  false, false, 'NINGUNO'),
        ('TURQUESA',              true,  false, true,  'TODOS'),
        ('TERRABLANCA_CANDIL',    false, true,  false, 'TODOS'),
        ('TERRABLANCA_CRISTALES', false, true,  false, 'SEGUN_ENTIDAD'),
        ('VERDELIMA',             false, false, false, 'NINGUNO'),
        ('VERDEOLIVA',            false, false, false, 'NINGUNO'),
        ('VERDEPINO',             false, false, false, 'NINGUNO'),
        ('VERDEVIVO',             false, false, false, 'NINGUNO')
     ) AS v (codigo, sin_subsidio, rph, avaluo, pasan)
JOIN core.dim_proyecto p ON p.codigo = v.codigo;

DO $$
BEGIN
    IF (SELECT count(*) FROM referencia.regla_meta WHERE anio = 2026) <> 8 THEN
        RAISE EXCEPTION 'regla_meta 2026: se esperaban 8 proyectos';
    END IF;
    IF (SELECT cardinality(entidades_pasan) FROM referencia.regla_meta r JOIN core.dim_proyecto p USING (proyecto_id)
        WHERE r.anio = 2026 AND p.codigo = 'TERRABLANCA_CRISTALES') <> 2 THEN
        RAISE EXCEPTION 'regla_meta 2026: no se encontraron las entidades FNA y Banco Agrario';
    END IF;
END $$;

-- -----------------------------------------------------------------------------
-- 2. Arbol al corte: una fila por cliente
-- -----------------------------------------------------------------------------
-- Reglas (arbol_meta_2026.calcular y arbol_meta_2026_v3.pasan_por_banco de PR-002), con anio = anio
-- del corte y solo proyectos con regla_meta en ese anio:
--   esc            escriturada con fecha de escritura en el anio
--   pendientes programadas en el anio, en este orden:
--     negado         credito negado (cualquier estado)
--     rph / avaluo / legalizacion   listas (subsidio y credito aprobados o no requeridos, o unidad con
--                    ajuste PENDIENTE_AVALUO): RPH si el proyecto lo indica; avaluo si el proyecto lo
--                    indica y la unidad no tiene ajuste EN_LEGALIZACION; si no, legalizacion
--     rad_sub        subsidio radicado y credito aprobado      rad_cre   subsidio aprobado y credito radicado
--     nada_aprobado  subsidio y credito radicados              sin_radicar  el resto (falta radicar algo)
--   movidas        estuvo pendiente programada en el anio en un corte anterior y hoy esta en un anio posterior
--   desist         estuvo pendiente programada en el anio, ya no existe y en su ultimo corte seguia en el anio
--   revendida      desistimiento cuya unidad ya cuenta en el arbol con el cliente nuevo (no se suma)
-- pasa_anio_siguiente (nivel final): rph, avaluo, rad_sub o rad_cre de un proyecto que pasa TODOS, o
--   SEGUN_ENTIDAD con un credito de esas entidades en core.hecho_financiacion.
-- desde_comite: esc con escritura posterior al comite; movidas y desist cuyo ultimo corte en el anio
--   es el del comite o posterior. Comite = el del mes del corte, o el anterior si es el mismo dia o despues.
-- "Cortes anteriores en el anio" = intervalos de la historia que empiezan antes del corte y siguen vigentes
-- despues del 1 de enero.
CREATE FUNCTION mart.escrituracion_arbol(p_corte date)
RETURNS TABLE (
    proyecto_id          smallint,
    proyecto             text,
    negocio_id           integer,
    id_prospecto         text,
    cliente              text,
    torre                text,
    modulo               text,
    caja                 text,
    pasa_anio_siguiente  boolean,
    desde_comite         boolean
)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
WITH par AS (
    SELECT p_corte AS corte,
           extract(year FROM p_corte)::smallint AS anio,
           (SELECT CASE WHEN c.fecha_corte < p_corte THEN c.fecha_corte
                        ELSE (SELECT max(c2.fecha_corte) FROM referencia.corte_comite c2 WHERE c2.fecha_corte < p_corte)
                   END
            FROM referencia.corte_comite c
            WHERE c.anio_mes = to_char(p_corte, 'YYYY-MM')) AS comite
    WHERE seguridad.puede_abrir('ESCRITURACION')
),
regla AS (
    SELECT r.* FROM referencia.regla_meta r JOIN par ON r.anio = par.anio
),
hist AS (
    SELECT e.negocio_id, e.valido_desde, e.valido_hasta, e.unidad_id,
           coalesce(u.proyecto_id, n.proyecto_id) AS proyecto_id,
           coalesce(e.escriturado, false) AS escriturado,
           e.anio_programado, n.fecha_escritura,
           e.requiere_subsidio, e.subsidio_radicado, e.subsidio_aprobado,
           e.requiere_credito, e.credito_radicado, e.credito_aprobado, e.credito_negado
    FROM core.hecho_estado_negocio e
    JOIN core.hecho_negocio n   ON n.negocio_id = e.negocio_id
    LEFT JOIN core.dim_unidad u ON u.unidad_id = e.unidad_id
),
hoy AS (                         -- estado al corte, proyectos con meta
    SELECT h.*, r.sin_subsidio, r.listas_pendientes_rph, r.listas_pendientes_avaluo,
           r.pasan_anio_siguiente AS regla_pasan, r.entidades_pasan
    FROM hist h JOIN regla r ON r.proyecto_id = h.proyecto_id CROSS JOIN par
    WHERE h.valido_desde <= par.corte AND (h.valido_hasta IS NULL OR h.valido_hasta > par.corte)
),
antes AS (                       -- cortes anteriores al corte dentro del anio, proyectos con meta
    SELECT h.*
    FROM hist h JOIN regla r ON r.proyecto_id = h.proyecto_id CROSS JOIN par
    WHERE h.valido_desde < par.corte
      AND (h.valido_hasta IS NULL OR h.valido_hasta > make_date(par.anio, 1, 1))
),
ultimo_pendiente AS (            -- ultimo intervalo pendiente programado en el anio
    SELECT DISTINCT ON (a.negocio_id) a.negocio_id, a.valido_hasta
    FROM antes a CROSS JOIN par
    WHERE NOT a.escriturado AND a.anio_programado = par.anio
    ORDER BY a.negocio_id, a.valido_desde DESC
),
ultimo_corte AS (                -- estado en el ultimo corte anterior
    SELECT DISTINCT ON (a.negocio_id) a.negocio_id, a.proyecto_id, a.unidad_id,
           CASE WHEN a.escriturado THEN NULL ELSE a.anio_programado END AS anio_programado
    FROM antes a
    ORDER BY a.negocio_id, a.valido_desde DESC
),
estado_manual AS (
    SELECT a.unidad_id, a.valor_nuevo AS estado
    FROM referencia.ajuste a
    JOIN referencia.cat_tipo_ajuste t ON t.tipo_ajuste_id = a.tipo_ajuste_id
    CROSS JOIN par
    WHERE t.codigo = 'ESTADO_MANUAL' AND a.unidad_id IS NOT NULL
      AND a.vigente_desde <= par.corte AND (a.vigente_hasta IS NULL OR a.vigente_hasta > par.corte)
),
pendientes AS (
    SELECT h.*,
           CASE WHEN h.sin_subsidio OR NOT coalesce(h.requiere_subsidio, false)
                     OR coalesce(h.subsidio_aprobado, false) THEN 'A'
                WHEN coalesce(h.subsidio_radicado, false) THEN 'R' ELSE 'NR' END AS e_sub,
           CASE WHEN NOT coalesce(h.requiere_credito, false) OR coalesce(h.credito_aprobado, false) THEN 'A'
                WHEN coalesce(h.credito_radicado, false) THEN 'R' ELSE 'NR' END AS e_cre,
           EXISTS (SELECT 1 FROM estado_manual m
                   WHERE m.unidad_id = h.unidad_id AND m.estado = 'PENDIENTE_AVALUO') AS avaluo_manual,
           EXISTS (SELECT 1 FROM estado_manual m
                   WHERE m.unidad_id = h.unidad_id AND m.estado = 'EN_LEGALIZACION') AS en_legalizacion
    FROM hoy h CROSS JOIN par
    WHERE NOT h.escriturado AND h.anio_programado = par.anio
),
cajas_pendientes AS (
    SELECT p.negocio_id, p.proyecto_id, p.unidad_id, p.regla_pasan, p.entidades_pasan,
           CASE WHEN coalesce(p.credito_negado, false) THEN 'negado'
                WHEN p.avaluo_manual OR (p.e_sub = 'A' AND p.e_cre = 'A') THEN
                     CASE WHEN p.listas_pendientes_rph THEN 'rph'
                          WHEN p.listas_pendientes_avaluo AND NOT p.en_legalizacion THEN 'avaluo'
                          ELSE 'legalizacion' END
                WHEN p.e_sub = 'R' AND p.e_cre = 'A' THEN 'rad_sub'
                WHEN p.e_sub = 'A' AND p.e_cre = 'R' THEN 'rad_cre'
                WHEN p.e_sub = 'R' AND p.e_cre = 'R' THEN 'nada_aprobado'
                ELSE 'sin_radicar'
           END AS caja
    FROM pendientes p
),
contadas AS (                    -- escrituradas, pendientes y movidas
    SELECT h.negocio_id, h.proyecto_id, h.unidad_id, 'esc'::text AS caja, false AS pasa,
           (par.comite IS NOT NULL AND h.fecha_escritura > par.comite) AS desde_comite
    FROM hoy h CROSS JOIN par
    WHERE h.escriturado AND extract(year FROM h.fecha_escritura) = par.anio
    UNION ALL
    SELECT c.negocio_id, c.proyecto_id, c.unidad_id, c.caja,
           c.caja IN ('rph', 'avaluo', 'rad_sub', 'rad_cre')
           AND (c.regla_pasan = 'TODOS'
                OR (c.regla_pasan = 'SEGUN_ENTIDAD'
                    AND EXISTS (SELECT 1 FROM core.hecho_financiacion f
                                WHERE f.negocio_id = c.negocio_id AND f.entidad_id = ANY (c.entidades_pasan)))),
           NULL::boolean
    FROM cajas_pendientes c
    UNION ALL
    SELECT h.negocio_id, h.proyecto_id, h.unidad_id, 'movidas', false,
           coalesce(u.valido_hasta, 'infinity'::date) > coalesce(par.comite, '-infinity'::date)
    FROM ultimo_pendiente u
    JOIN hoy h ON h.negocio_id = u.negocio_id
    CROSS JOIN par
    WHERE NOT h.escriturado AND h.anio_programado > par.anio
),
todas AS (
    SELECT * FROM contadas
    UNION ALL
    SELECT f.negocio_id, f.proyecto_id, f.unidad_id,
           CASE WHEN f.unidad_id IN (SELECT c.unidad_id FROM contadas c WHERE c.unidad_id IS NOT NULL)
                THEN 'revendida' ELSE 'desist' END,
           false,
           coalesce(u.valido_hasta, 'infinity'::date) > coalesce(par.comite, '-infinity'::date)
    FROM ultimo_pendiente u
    JOIN ultimo_corte f ON f.negocio_id = u.negocio_id
    CROSS JOIN par
    WHERE f.anio_programado = par.anio
      AND NOT EXISTS (SELECT 1 FROM hoy h WHERE h.negocio_id = u.negocio_id)
)
SELECT t.proyecto_id, p.nombre, t.negocio_id, cl.id_prospecto,
       nullif(concat_ws(' ', nullif(trim(cl.nombre), ''), nullif(trim(cl.apellido), '')), ''),
       coalesce('Torre ' || tr.numero, 'Sin torre'), un.codigo_smarthome,
       t.caja, t.pasa, t.desde_comite
FROM todas t
JOIN core.dim_proyecto p   ON p.proyecto_id = t.proyecto_id
JOIN core.hecho_negocio n  ON n.negocio_id = t.negocio_id
JOIN core.dim_cliente cl   ON cl.cliente_id = n.cliente_id
LEFT JOIN core.dim_unidad un ON un.unidad_id = t.unidad_id
LEFT JOIN core.dim_torre tr  ON tr.torre_id = un.torre_id;
$$;

COMMENT ON FUNCTION mart.escrituracion_arbol(date) IS
    'Arbol de la meta del informe de escrituracion al corte: una fila por cliente con su caja (esc, legalizacion, rph, avaluo, rad_sub, rad_cre, negado, sin_radicar, nada_aprobado, movidas, desist, revendida). Cero filas si el usuario de la sesion no puede abrir ESCRITURACION';

REVOKE ALL ON FUNCTION mart.escrituracion_arbol(date) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION mart.escrituracion_arbol(date) TO app_lector;

-- -----------------------------------------------------------------------------
-- 3. Limpieza de lo que solo servia para el arbol aparte
-- -----------------------------------------------------------------------------
-- Lista META_2026_V4 (arbol v4)
DROP TABLE referencia.lista_unidad;
DROP TABLE referencia.lista;

-- Causales de "pasan a 2027" (arbol v3 con causales): eran los unicos ajustes de periodo
DROP VIEW referencia.v_ajuste_vigente;
DELETE FROM referencia.ajuste a USING referencia.cat_tipo_ajuste t
WHERE t.tipo_ajuste_id = a.tipo_ajuste_id AND t.codigo = 'CAMBIO_PERIODO_PROGRAMADO';
ALTER TABLE referencia.ajuste
    DROP COLUMN causal_id,
    DROP COLUMN unidades,          -- con ella se va el CHECK de agregado / individual
    DROP COLUMN valor_anterior,
    ADD CHECK (unidad_id IS NOT NULL OR cliente_id IS NOT NULL);
DROP TABLE referencia.cat_causal;
DELETE FROM referencia.cat_tipo_ajuste WHERE codigo = 'CAMBIO_PERIODO_PROGRAMADO';
ALTER TABLE referencia.cat_tipo_ajuste DROP CONSTRAINT cat_tipo_ajuste_formato_valor_check;
ALTER TABLE referencia.cat_tipo_ajuste ADD CHECK (formato_valor IN ('ESTADO', 'NINGUNO'));
COMMENT ON TABLE referencia.ajuste IS
    'Ajustes manuales por unidad o cliente (estado manual, desistimiento manual), vigentes entre vigente_desde y vigente_hasta';

CREATE OR REPLACE FUNCTION referencia.validar_ajuste() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    formato text;
BEGIN
    SELECT t.formato_valor INTO formato
    FROM referencia.cat_tipo_ajuste t WHERE t.tipo_ajuste_id = NEW.tipo_ajuste_id;

    IF formato = 'ESTADO' THEN
        IF NOT EXISTS (SELECT 1 FROM referencia.cat_estado_manual e WHERE e.codigo = NEW.valor_nuevo) THEN
            RAISE EXCEPTION 'Ajuste de estado: % no esta en referencia.cat_estado_manual', NEW.valor_nuevo;
        END IF;
    ELSIF formato = 'NINGUNO' THEN
        IF NEW.valor_nuevo IS NOT NULL THEN
            RAISE EXCEPTION 'Este tipo de ajuste no lleva valor_nuevo';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

CREATE VIEW referencia.v_ajuste_vigente AS
SELECT a.*
FROM referencia.ajuste a
WHERE a.vigente_desde <= current_date
  AND (a.vigente_hasta IS NULL OR a.vigente_hasta > current_date)
  AND a.materializado_en IS NULL;

-- Informe ARBOL_META: el arbol va dentro de ESCRITURACION
DELETE FROM seguridad.permiso_informe pi USING seguridad.informe i
WHERE i.informe_id = pi.informe_id AND i.codigo = 'ARBOL_META';
DELETE FROM seguridad.informe WHERE codigo = 'ARBOL_META';

INSERT INTO etl.migracion (version, descripcion)
VALUES ('013', 'Arbol de la meta dentro del informe de escrituracion (regla_meta, escrituracion_arbol) y limpieza de lista y causales');

COMMIT;
