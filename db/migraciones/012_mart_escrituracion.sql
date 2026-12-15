-- =============================================================================
-- 012_mart_escrituracion.sql
-- Vistas del informe "Pendientes por escriturar" (6_dashboard.py de PR-002):
--   mart.escrituracion_negocio  una fila por negocio y por intervalo de la historia (SCD2). La app
--                               elige el corte con:
--                                   valido_desde <= :corte AND (valido_hasta IS NULL OR valido_hasta > :corte)
--                               y la misma vista sirve para hoy, el corte semanal y el de comite.
--   mart.escrituracion_corte    fechas de corte disponibles, marcando las de comite.
-- Reglas de PR-002 que se conservan:
--   - Escrituradas: categoria 'Escrituradas', ubicadas por el mes de la escritura REAL.
--   - No escrituradas: categoria principal guardada por el paso 2 (matriz credito x subsidio) y
--     ubicadas por el periodo programado efectivo (anio_programado / mes_programado).
--   - Subcategoria solo para 'Pdt un Radicado' y 'Radicados': 'Subsidio (x)-Credito (y)', con
--     x, y en 'No radicado' | 'radicado' | 'aprobado' (lo que no se requiere cuenta como aprobado).
--   - Motivo pendiente: 'Subsidio', 'Crédito' o 'Subsidio y Crédito' (requerido y sin aprobar).
--   - Cliente: nombre completo (ESCRITURACION tiene muestra_nombres = true).
-- Seguridad: las dos vistas devuelven cero filas si el usuario de la sesion (app.usuario) no puede
-- abrir ESCRITURACION. Va en un subselect para que se evalue una sola vez por consulta.
-- Ejecutar con plataforma_admin:
--   psql -U plataforma_admin -h localhost -d dw_once -f db/migraciones/012_mart_escrituracion.sql
-- =============================================================================
\encoding UTF8
\set ON_ERROR_STOP on

BEGIN;

CREATE VIEW mart.escrituracion_negocio AS
WITH base AS (
    SELECT
        e.negocio_id,
        e.valido_desde,
        e.valido_hasta,
        cl.id_prospecto,
        p.proyecto_id,
        p.codigo                                                        AS proyecto_codigo,
        p.nombre                                                        AS proyecto,
        coalesce('Torre ' || t.numero, 'Sin torre')                     AS torre,
        u.codigo_smarthome                                              AS modulo,
        nullif(concat_ws(' ', nullif(trim(cl.nombre), ''), nullif(trim(cl.apellido), '')), '') AS cliente,
        coalesce(e.escriturado, false)                                  AS escriturado,
        n.fecha_escritura,
        e.fecha_escritura_programada,
        e.anio_programado,
        e.mes_programado,
        e.en_alcance_no_escriturado,
        e.requiere_subsidio,
        e.requiere_credito,
        e.subsidio_radicado,
        e.subsidio_aprobado,
        e.credito_radicado,
        e.credito_aprobado,
        e.credito_negado,
        e.pago_6_cuotas,
        e.unidades_atadas,
        ct.nombre                                                       AS categoria_tramite,
        -- Estado de cada tramite: A = aprobado o no requerido, R = radicado, NR = sin radicar
        CASE WHEN NOT coalesce(e.requiere_subsidio, false) OR coalesce(e.subsidio_aprobado, false) THEN 'aprobado'
             WHEN coalesce(e.subsidio_radicado, false) THEN 'radicado'
             ELSE 'No radicado' END                                     AS estado_subsidio,
        CASE WHEN NOT coalesce(e.requiere_credito, false) OR coalesce(e.credito_aprobado, false) THEN 'aprobado'
             WHEN coalesce(e.credito_radicado, false) THEN 'radicado'
             ELSE 'No radicado' END                                     AS estado_credito
    FROM core.hecho_estado_negocio e
    JOIN core.hecho_negocio n            ON n.negocio_id = e.negocio_id
    JOIN core.dim_cliente cl             ON cl.cliente_id = n.cliente_id
    LEFT JOIN core.dim_unidad u          ON u.unidad_id = e.unidad_id
    JOIN core.dim_proyecto p             ON p.proyecto_id = coalesce(u.proyecto_id, n.proyecto_id)
    LEFT JOIN core.dim_torre t           ON t.torre_id = u.torre_id
    LEFT JOIN core.cat_categoria_tramite ct ON ct.categoria_tramite_id = e.categoria_tramite_id
    WHERE (SELECT seguridad.puede_abrir('ESCRITURACION'))
),
periodo AS (
    SELECT b.*,
           CASE WHEN b.escriturado THEN extract(year  FROM b.fecha_escritura)::smallint ELSE b.anio_programado END AS anio,
           CASE WHEN b.escriturado THEN extract(month FROM b.fecha_escritura)::smallint ELSE b.mes_programado  END AS mes
    FROM base b
)
SELECT
    negocio_id,
    valido_desde,
    valido_hasta,
    id_prospecto,
    proyecto_id,
    proyecto_codigo,
    proyecto,
    torre,
    modulo,
    cliente,
    escriturado,
    fecha_escritura,
    fecha_escritura_programada,
    anio,
    mes,
    CASE WHEN anio IS NULL OR mes IS NULL
         THEN CASE WHEN escriturado THEN 'Sin fecha de escritura' ELSE 'Sin fecha proyectada' END
         ELSE (ARRAY['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto',
                     'Septiembre','Octubre','Noviembre','Diciembre'])[mes] || ' ' || anio
    END                                                                 AS periodo,
    coalesce(anio * 100 + mes, 999999)                                  AS orden_periodo,
    CASE WHEN escriturado THEN 'Escrituradas' ELSE categoria_tramite END AS categoria,
    CASE WHEN NOT escriturado AND categoria_tramite IN ('Pdt un Radicado', 'Radicados')
         THEN 'Subsidio (' || estado_subsidio || ')-Credito (' || estado_credito || ')'
    END                                                                 AS subcategoria,
    CASE WHEN NOT escriturado THEN nullif(concat_ws(' y ',
             CASE WHEN requiere_subsidio AND NOT coalesce(subsidio_aprobado, false) THEN 'Subsidio' END,
             CASE WHEN requiere_credito  AND NOT coalesce(credito_aprobado,  false) THEN 'Crédito'  END), '')
    END                                                                 AS motivo_pendiente,
    (NOT escriturado AND categoria_tramite IS DISTINCT FROM 'Listo')    AS pendiente,
    en_alcance_no_escriturado,
    requiere_subsidio,
    requiere_credito,
    subsidio_radicado,
    subsidio_aprobado,
    credito_radicado,
    credito_aprobado,
    credito_negado,
    pago_6_cuotas,
    unidades_atadas
FROM periodo;

COMMENT ON VIEW mart.escrituracion_negocio IS
    'Informe Pendientes por escriturar: una fila por negocio e intervalo de la historia. Filtrar por corte: valido_desde <= corte < coalesce(valido_hasta, infinito)';
COMMENT ON COLUMN mart.escrituracion_negocio.anio IS
    'Escrituradas: anio de la escritura real. No escrituradas: anio programado efectivo';
COMMENT ON COLUMN mart.escrituracion_negocio.categoria IS
    'Escrituradas | Listo | Radicados | Pdt un Radicado | Sin Radicados. NULL si la foto del corte no traia las marcas de tramite (corte 2026-07-24)';
COMMENT ON COLUMN mart.escrituracion_negocio.unidades_atadas IS
    'NULL = la foto del corte no traia el dato (2026-07-24 a 2026-10-26, 2026-11-03, 2026-11-09)';
COMMENT ON COLUMN mart.escrituracion_negocio.cliente IS
    'Nombre vigente del cliente (no se guarda historia del nombre)';
COMMENT ON COLUMN mart.escrituracion_negocio.fecha_escritura IS
    'Fecha de escritura vigente; ubica a las escrituradas en todos los cortes';
COMMENT ON COLUMN mart.escrituracion_negocio.pendiente IS
    'No escriturado y no Listo: filas de la tabla "Clientes pendientes de aprobacion"';

-- Cortes disponibles: fechas en que la historia registro algun cambio, mas los cortes de comite.
-- Una foto sin ningun cambio (ej. 2026-09-03) no aparece: su estado es identico al corte anterior.
CREATE VIEW mart.escrituracion_corte AS
SELECT f.fecha_corte,
       c.anio_mes IS NOT NULL AS es_comite,
       c.anio_mes             AS comite_anio_mes
FROM (SELECT valido_desde AS fecha_corte FROM core.hecho_estado_negocio
      UNION
      SELECT fecha_corte FROM referencia.corte_comite) f
LEFT JOIN referencia.corte_comite c ON c.fecha_corte = f.fecha_corte
WHERE (SELECT seguridad.puede_abrir('ESCRITURACION'));

COMMENT ON VIEW mart.escrituracion_corte IS
    'Fechas de corte del informe Pendientes por escriturar; es_comite marca los cortes de comite';

-- app_lector ya recibe SELECT por los privilegios por defecto del esquema mart (001); se repite
-- explicito para que la migracion no dependa de eso.
GRANT SELECT ON mart.escrituracion_negocio, mart.escrituracion_corte TO app_lector;

INSERT INTO etl.migracion (version, descripcion)
VALUES ('012', 'Mart del informe de escrituracion: escrituracion_negocio y escrituracion_corte');

COMMIT;
