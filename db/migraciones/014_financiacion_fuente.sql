-- =============================================================================
-- 014_financiacion_fuente.sql
-- core.hecho_financiacion guarda la ENTIDAD DEL CREDITO de los negocios que la necesitan (arbol de la
-- meta: proyectos con regla_meta.pasan_anio_siguiente = 'SEGUN_ENTIDAD'). El resumen bancario de
-- SmartHome no existe en su API REST, y el plan de pagos dice solo "Credito", sin entidad. Por eso se
-- toma como en PR-002 (arbol_meta_2026_v3.py):
--   BITACORA  ultimo cambio del campo "banco del credito" en la bitacora del cliente
--   CARTA     si la bitacora no lo tiene, el nombre de la carta de aprobacion cargada en SmartHome
-- Solo se guarda la entidad: ni el texto de la bitacora ni el nombre de los archivos.
-- Ejecutar con plataforma_admin:
--   psql -U plataforma_admin -h localhost -d dw_once -f db/migraciones/014_financiacion_fuente.sql
-- =============================================================================
\encoding UTF8
\set ON_ERROR_STOP on

BEGIN;

ALTER TABLE core.hecho_financiacion
    ADD COLUMN fuente text CHECK (fuente IN ('BITACORA', 'CARTA'));

COMMENT ON TABLE core.hecho_financiacion IS
    'Entidad del credito por negocio (por ahora solo tipo_pago CREDITO, para el arbol de la meta). Fuente: bitacora o carta de aprobacion de SmartHome';
COMMENT ON COLUMN core.hecho_financiacion.entidad_texto IS
    'Nombre del banco tal como quedo en la bitacora (solo fuente BITACORA); NULL si viene de la carta';
COMMENT ON COLUMN core.hecho_financiacion.fuente IS
    'BITACORA: ultimo cambio del banco del credito en la bitacora. CARTA: nombre de la carta de aprobacion';

INSERT INTO etl.migracion (version, descripcion)
VALUES ('014', 'Entidad del credito: fuente (bitacora o carta) en core.hecho_financiacion');

COMMIT;
