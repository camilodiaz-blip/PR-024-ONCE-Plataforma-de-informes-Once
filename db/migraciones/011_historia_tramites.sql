-- =============================================================================
-- 011_historia_tramites.sql
-- core.hecho_estado_negocio guarda ademas, en cada corte:
--   - anio_programado / mes_programado: periodo programado EFECTIVO de escrituracion. Es la fecha
--     programada de SmartHome o, si no hay y el negocio no esta escriturado, la fecha de la ultima
--     cuota del plan de pagos (5_no_escriturados_staging.py de PR-002). Base de la grafica por mes
--     y del selector de anio del informe de escrituracion.
--   - las marcas de tramite conocidas en ese corte: subsidio radicado/aprobado, credito
--     radicado/aprobado y credito negado. Con ellas se reconstruyen la subcategoria y los
--     indicadores de gestion de cualquier corte pasado (la fecha de un hito no siempre coincide
--     con el dia en que se registro).
-- NULL = la foto de ese corte no traia la columna.
-- Despues de aplicarla, volver a correr el paso 2:  python -m etl.importacion.importar --paso negocios
-- Ejecutar con plataforma_admin:
--   psql -U plataforma_admin -h localhost -d dw_once -f db/migraciones/011_historia_tramites.sql
-- =============================================================================
\encoding UTF8
\set ON_ERROR_STOP on

BEGIN;

ALTER TABLE core.hecho_estado_negocio
    ADD COLUMN anio_programado   smallint,
    ADD COLUMN mes_programado    smallint CHECK (mes_programado BETWEEN 1 AND 12),
    ADD COLUMN subsidio_radicado boolean,
    ADD COLUMN subsidio_aprobado boolean,
    ADD COLUMN credito_radicado  boolean,
    ADD COLUMN credito_aprobado  boolean,
    ADD COLUMN credito_negado    boolean;

COMMENT ON COLUMN core.hecho_estado_negocio.anio_programado IS
    'Anio programado efectivo: fecha programada de SmartHome o, sin ella y sin escriturar, la ultima cuota';
COMMENT ON COLUMN core.hecho_estado_negocio.fecha_escritura_programada IS
    'Fecha programada tal como la trae SmartHome (puede ser NULL aunque haya anio_programado)';

CREATE INDEX ON core.hecho_estado_negocio (anio_programado) WHERE valido_hasta IS NULL;

INSERT INTO etl.migracion (version, descripcion)
VALUES ('011', 'Historia de negocios: periodo programado efectivo y marcas de tramite por corte');

COMMIT;
