-- =============================================================================
-- 007_tareas_pagos.sql
-- Ajustes de esquema para el paso 3 de la importacion (tareas y pagos de SmartHome):
--   1. hecho_tarea: la clave (id_lista_smarthome, tarea) estaba mal. prospectTaskListId es el id
--      de la PLANTILLA de la lista (lo comparten miles de prospectos), no de la lista de cada
--      cliente. La clave natural es (negocio, lista, tarea). Se quita 'comentarios' (texto libre,
--      ningun calculo lo usa y puede traer datos personales) y se agrega en que cargas se vio.
--   2. hecho_tramite: la clave incluye la fuente, para que convivan el hito de las fotos
--      historicas y el de la tarea (el mart prefiere 'tarea' y usa 'historico' de respaldo).
--   3. cat_tarea_tramite: que tarea de SmartHome es que hito de tramite (antes nombres fijos en
--      5_no_escriturados_staging.py y ppt_ritmo_tramites_datos.py). Nuevo tramite
--      LEGALIZACION_CREDITO (lo usa el ritmo de tramites).
--   4. cat_tipo_pago con los PaymentType de SmartHome; hecho_pago guarda el nombre del tipo de
--      pago (PaymentTypeName: COLSUBSIDIO, CAFAM, ...; de ahi sale la caja en el ritmo) y la
--      fecha de la carga.
-- Ejecutar con plataforma_admin:
--   psql -U plataforma_admin -h localhost -d dw_once -f db/migraciones/007_tareas_pagos.sql
-- =============================================================================
\encoding UTF8
\set ON_ERROR_STOP on

BEGIN;

-- -----------------------------------------------------------------------------
-- 1. hecho_tarea (vacia hasta ahora)
-- -----------------------------------------------------------------------------
ALTER TABLE core.hecho_tarea DROP CONSTRAINT hecho_tarea_id_lista_smarthome_tarea_key;
ALTER TABLE core.hecho_tarea DROP COLUMN comentarios;
ALTER TABLE core.hecho_tarea ALTER COLUMN lista SET NOT NULL;
ALTER TABLE core.hecho_tarea
    ADD COLUMN primera_carga date,                       -- primera carga de SmartHome que la trajo
    ADD COLUMN ultima_carga  date;                       -- ultima carga que la trajo
ALTER TABLE core.hecho_tarea ADD CONSTRAINT hecho_tarea_negocio_lista_tarea_key UNIQUE (negocio_id, lista, tarea);
CREATE INDEX ON core.hecho_tarea (tarea);
COMMENT ON COLUMN core.hecho_tarea.id_lista_smarthome IS 'prospectTaskListId: id de la plantilla de la lista (no es unico por cliente)';
COMMENT ON COLUMN core.hecho_tarea.tarea IS 'CompanyTask con un solo espacio entre palabras y sin espacios al borde';

-- -----------------------------------------------------------------------------
-- 2. hecho_tramite: la fuente entra en la clave
-- -----------------------------------------------------------------------------
DO $$
DECLARE nombre text;
BEGIN
    SELECT conname INTO nombre FROM pg_constraint
    WHERE conrelid = 'core.hecho_tramite'::regclass AND contype = 'u';
    EXECUTE format('ALTER TABLE core.hecho_tramite DROP CONSTRAINT %I', nombre);
END $$;
ALTER TABLE core.hecho_tramite ADD CONSTRAINT hecho_tramite_clave
    UNIQUE (negocio_id, tramite_id, estado_tramite_id, fecha, fuente);

-- -----------------------------------------------------------------------------
-- 3. Tareas que son hitos de tramite
-- -----------------------------------------------------------------------------
INSERT INTO core.cat_tramite (codigo, nombre) VALUES ('LEGALIZACION_CREDITO', 'Legalización del crédito');

CREATE TABLE core.cat_tarea_tramite (
    tarea             text PRIMARY KEY,                  -- igual a hecho_tarea.tarea (nombre EXACTO de SmartHome)
    tramite_id        smallint NOT NULL REFERENCES core.cat_tramite,
    estado_tramite_id smallint NOT NULL REFERENCES core.cat_estado_tramite,
    UNIQUE (tramite_id, estado_tramite_id)
);

INSERT INTO core.cat_tarea_tramite (tarea, tramite_id, estado_tramite_id)
SELECT v.tarea, t.tramite_id, e.estado_tramite_id
FROM (VALUES
    ('Radicacion subsidio',             'SUBSIDIO',             'RADICADO'),
    ('Aprobación del subisidio',        'SUBSIDIO',             'APROBADO'),   -- asi esta escrito en SmartHome
    ('Negación Subsidio',               'SUBSIDIO',             'NEGADO'),
    ('Radicacion documentos en banco',  'CREDITO',              'RADICADO'),
    ('Fecha Aprobacion',                'CREDITO',              'APROBADO'),
    ('Fecha Negación Crédito',          'CREDITO',              'NEGADO'),
    ('Radicacion leglizacion credito',  'LEGALIZACION_CREDITO', 'RADICADO'),   -- asi esta escrito en SmartHome
    ('Aprobación legalizacion credito', 'LEGALIZACION_CREDITO', 'APROBADO'),
    ('Negacion Legalización Crédito',   'LEGALIZACION_CREDITO', 'NEGADO')
) AS v (tarea, tramite, estado)
JOIN core.cat_tramite t ON t.codigo = v.tramite
JOIN core.cat_estado_tramite e ON e.codigo = v.estado;

-- -----------------------------------------------------------------------------
-- 4. Pagos
-- -----------------------------------------------------------------------------
INSERT INTO core.cat_tipo_pago (tipo_pago_id, nombre) VALUES
    (0, 'Separación'),
    (1, 'Cuota'),
    (2, 'Subsidio'),
    (3, 'Cesantías'),
    (4, 'Ahorro'),
    (5, 'Crédito'),
    (6, 'Gastos de escrituración');

ALTER TABLE core.hecho_pago
    ADD COLUMN concepto    text,                         -- PaymentTypeName (COLSUBSIDIO, Cuota Adicionales, ...)
    ADD COLUMN fecha_carga date;                         -- raw_fecha_cargue
COMMENT ON COLUMN core.hecho_pago.tipo_transaccion IS 'TransactionType: ScheduledPayment (plan), Payment (pagado), OverduePayment (vencido)';
CREATE INDEX ON core.hecho_pago (tipo_pago_id);

INSERT INTO etl.migracion (version, descripcion)
VALUES ('007', 'Tareas (clave por negocio), tareas -> tramites, tipos de pago y concepto del pago');

COMMIT;
