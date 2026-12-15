-- =============================================================================
-- 009_kpi_periodo.sql
-- referencia.kpi_historico necesita el periodo de cada indicador: los historicos de PR-002 traen
-- los KPI por anio ('Todos', '2026', ...) y las categorias por mes ('2026-05', 'Sin fecha proyectada').
--   periodo: 'TODOS' | 'SIN_FECHA' | 'AAAA' | 'AAAA-MM'
-- Ejecutar con plataforma_admin:
--   psql -U plataforma_admin -h localhost -d dw_once -f db/migraciones/009_kpi_periodo.sql
-- =============================================================================
\encoding UTF8
\set ON_ERROR_STOP on

BEGIN;

DO $$
DECLARE nombre text;
BEGIN
    SELECT conname INTO nombre FROM pg_constraint
    WHERE conrelid = 'referencia.kpi_historico'::regclass AND contype = 'u';
    EXECUTE format('ALTER TABLE referencia.kpi_historico DROP CONSTRAINT %I', nombre);
END $$;

ALTER TABLE referencia.kpi_historico
    ADD COLUMN periodo text NOT NULL DEFAULT 'TODOS'
        CHECK (periodo ~ '^(TODOS|SIN_FECHA|\d{4}|\d{4}-(0[1-9]|1[0-2]))$');
ALTER TABLE referencia.kpi_historico ADD CONSTRAINT kpi_historico_clave
    UNIQUE NULLS NOT DISTINCT (archivo, fecha_corte, proyecto_id, periodo, indicador);
COMMENT ON TABLE referencia.kpi_historico IS
    'KPIs historicos de PR-002 (data/historico/*.csv) en formato largo: base del comparativo contra cortes '
    'pasados que no se pueden recalcular (ej. gestion de unidades atadas) y de la validacion de los informes';

INSERT INTO etl.migracion (version, descripcion)
VALUES ('009', 'Periodo en referencia.kpi_historico');

COMMIT;
