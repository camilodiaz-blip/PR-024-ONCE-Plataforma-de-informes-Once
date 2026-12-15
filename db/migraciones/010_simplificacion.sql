-- =============================================================================
-- 010_simplificacion.sql
-- Simplificacion acordada el 2026-12-15:
--   1. Seguridad SOLO por informe (quien abre que informe). Se quitan:
--        - seguridad por fila:    seguridad.permiso_datos, seguridad.puede_ver()
--        - seguridad por columna: seguridad.permiso_columnas, seguridad.ve_nombres(), seguridad.nombre_cliente()
--      Se agrega seguridad.puede_abrir(informe): las vistas del mart la usan como respaldo de la app
--      (todo o nada: si el usuario no puede abrir el informe, la vista no devuelve filas).
--      Los nombres de clientes se deciden por informe (seguridad.informe.muestra_nombres): completos
--      en escrituracion y arbol de meta; los demas informes no llevan nombres.
--   2. Limpieza de lo que no se usa:
--        - core.hecho_factura: se decidio no cargar facturas (ningun informe las usa)
--        - core.dim_fecha:     calendario; PostgreSQL genera fechas sin tabla
--        - esquemas raw y staging: vacios. Los datos crudos no se copian a la base (traen datos
--          personales) y los pasos intermedios del ETL usan tablas temporales.
-- Ejecutar con plataforma_admin:
--   psql -U plataforma_admin -h localhost -d dw_once -f db/migraciones/010_simplificacion.sql
-- =============================================================================
\encoding UTF8
\set ON_ERROR_STOP on

BEGIN;

-- -----------------------------------------------------------------------------
-- 1. Seguridad por informe
-- -----------------------------------------------------------------------------
DROP FUNCTION seguridad.nombre_cliente(text, text);
DROP FUNCTION seguridad.ve_nombres();
DROP FUNCTION seguridad.puede_ver(smallint, smallint);
DROP TABLE seguridad.permiso_columnas;
DROP TABLE seguridad.permiso_datos;

ALTER TABLE seguridad.informe
    ADD COLUMN muestra_nombres boolean NOT NULL DEFAULT false;
COMMENT ON COLUMN seguridad.informe.muestra_nombres IS
    'El informe muestra el nombre completo del cliente. Quien puede abrir el informe lo ve; los demas informes no llevan nombres';
UPDATE seguridad.informe SET muestra_nombres = true WHERE codigo IN ('ESCRITURACION', 'ARBOL_META');

-- ¿El usuario de la sesion puede abrir este informe? (la app y las vistas del mart la usan)
CREATE FUNCTION seguridad.puede_abrir(p_informe text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1
        FROM seguridad.usuario_grupo ug
        JOIN seguridad.permiso_informe pi ON pi.grupo_id = ug.grupo_id
        JOIN seguridad.informe i          ON i.informe_id = pi.informe_id
        WHERE ug.email = seguridad.usuario_actual()
          AND i.codigo = p_informe
          AND i.activo
    );
$$;
REVOKE EXECUTE ON FUNCTION seguridad.puede_abrir(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION seguridad.puede_abrir(text) TO app_lector;

-- -----------------------------------------------------------------------------
-- 2. Limpieza
-- -----------------------------------------------------------------------------
DROP TABLE core.hecho_factura;
DROP TABLE core.dim_fecha;
-- Sin CASCADE: si alguno tuviera algo adentro, la migracion falla y no se borra nada
DROP SCHEMA raw;
DROP SCHEMA staging;

INSERT INTO etl.migracion (version, descripcion)
VALUES ('010', 'Seguridad solo por informe; se quitan hecho_factura, dim_fecha y los esquemas raw y staging');

COMMIT;

-- Verificacion: deben quedar 6 tablas y 4 funciones en seguridad, y ningun esquema raw/staging
SELECT 'tabla' AS tipo, table_name AS nombre FROM information_schema.tables WHERE table_schema = 'seguridad'
UNION ALL
SELECT 'funcion', routine_name FROM information_schema.routines WHERE routine_schema = 'seguridad'
UNION ALL
SELECT 'esquema', schema_name FROM information_schema.schemata WHERE schema_name IN ('raw', 'staging')
ORDER BY 1, 2;
