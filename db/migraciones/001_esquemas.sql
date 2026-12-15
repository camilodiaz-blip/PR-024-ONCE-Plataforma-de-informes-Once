-- =============================================================================
-- 001_esquemas.sql
-- Esquemas del DW, tabla de control de migraciones y permisos por esquema.
-- Ejecutar con plataforma_admin:
--   psql -U plataforma_admin -h localhost -d dw_once -f db/migraciones/001_esquemas.sql
-- =============================================================================
\encoding UTF8
\set ON_ERROR_STOP on

BEGIN;

-- -----------------------------------------------------------------------------
-- Esquemas
-- -----------------------------------------------------------------------------
CREATE SCHEMA etl        AUTHORIZATION plataforma_admin;
CREATE SCHEMA raw        AUTHORIZATION plataforma_admin;
CREATE SCHEMA staging    AUTHORIZATION plataforma_admin;
CREATE SCHEMA core       AUTHORIZATION plataforma_admin;
CREATE SCHEMA referencia AUTHORIZATION plataforma_admin;
CREATE SCHEMA mart       AUTHORIZATION plataforma_admin;
CREATE SCHEMA seguridad  AUTHORIZATION plataforma_admin;

COMMENT ON SCHEMA etl        IS 'Control: migraciones aplicadas, corridas del ETL y sus pasos';
COMMENT ON SCHEMA raw        IS 'Respuestas de las fuentes tal cual (jsonb) con fecha de cargue';
COMMENT ON SCHEMA staging    IS 'Datos de las fuentes limpios y tipados, antes de integrarse a core';
COMMENT ON SCHEMA core       IS 'Modelo en copo de nieve: dimensiones (dim_), hechos (hecho_) y catalogos (cat_)';
COMMENT ON SCHEMA referencia IS 'Datos mantenidos a mano por el negocio: ajustes y sus catalogos';
COMMENT ON SCHEMA mart       IS 'Vistas que consume la app: contrato entre el ETL y los informes';
COMMENT ON SCHEMA seguridad  IS 'Usuarios, grupos, permisos por informe y por datos, auditoria';

-- -----------------------------------------------------------------------------
-- Control de migraciones: cada archivo de db/migraciones registra aqui su version
-- -----------------------------------------------------------------------------
CREATE TABLE etl.migracion (
    version      text        PRIMARY KEY,
    descripcion  text        NOT NULL,
    aplicada_en  timestamptz NOT NULL DEFAULT now(),
    aplicada_por text        NOT NULL DEFAULT current_user
);

-- -----------------------------------------------------------------------------
-- Permisos
--   etl_escritor: lee y escribe en raw, staging, core, referencia y etl.
--   app_lector:   solo mart (y lo que se otorgue explicitamente en seguridad).
-- Los privilegios por defecto aplican a las tablas que plataforma_admin cree despues.
-- -----------------------------------------------------------------------------
GRANT USAGE ON SCHEMA raw, staging, core, referencia, etl TO etl_escritor;
GRANT USAGE ON SCHEMA mart, seguridad TO app_lector;

ALTER DEFAULT PRIVILEGES FOR ROLE plataforma_admin IN SCHEMA raw, staging, core, referencia, etl
    GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON TABLES TO etl_escritor;
ALTER DEFAULT PRIVILEGES FOR ROLE plataforma_admin IN SCHEMA raw, staging, core, referencia, etl
    GRANT USAGE, SELECT ON SEQUENCES TO etl_escritor;
ALTER DEFAULT PRIVILEGES FOR ROLE plataforma_admin IN SCHEMA mart
    GRANT SELECT ON TABLES TO app_lector;

INSERT INTO etl.migracion (version, descripcion)
VALUES ('001', 'Esquemas, control de migraciones y permisos por esquema');

COMMIT;
