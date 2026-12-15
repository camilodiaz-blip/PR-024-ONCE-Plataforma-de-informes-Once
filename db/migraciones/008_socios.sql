-- =============================================================================
-- 008_socios.sql
-- Ajustes de esquema para el paso 4 de la importacion (informe a Socios, PR-15):
--   1. Costo: core.hecho_costo (vacia) se reemplaza por dos tablas con la forma de sus fuentes:
--        - hecho_avance_obra:  hoja 'Valor Ganado' de BD Programacion Obra.xlsx. Serie quincenal de
--                              valores ACUMULADOS (planeado, ganado, real) por etapa.
--        - hecho_costo_sinco:  'Consumido' ACUMULADO por centro de costo y mes (Sinco).
--      El costo de cada mes (acumulado del mes - acumulado del mes anterior) se calcula en mart.
--   2. hecho_desistimiento.proyecto_id: hay desistimientos sin unidad reconocible.
--   3. Concepto de plan PRECIO_VENTA_PROYECTADO (precio de venta por etapa de la proyeccion).
--   4. cat_rubro_factibilidad: item de la factibilidad -> rubro y signo (antes diccionario RUBROS
--      en factibilidad_staging.py de PR-15).
-- Ejecutar con plataforma_admin:
--   psql -U plataforma_admin -h localhost -d dw_once -f db/migraciones/008_socios.sql
-- =============================================================================
\encoding UTF8
\set ON_ERROR_STOP on

BEGIN;

-- -----------------------------------------------------------------------------
-- 1. Costo
-- -----------------------------------------------------------------------------
DROP TABLE core.hecho_costo;

CREATE TABLE core.hecho_avance_obra (
    proyecto_id     smallint NOT NULL REFERENCES core.dim_proyecto,
    etapa_id        smallint NOT NULL REFERENCES core.dim_etapa,
    fecha           date     NOT NULL,                   -- 'Fecha Proyecto' (quincenal)
    fecha_medicion  date,                                -- 'Fecha de Corte': NULL = fecha sin medicion
    presupuesto     numeric(18, 2),
    planeado_acum   numeric(18, 2),
    ganado_acum     numeric(18, 2),
    real_acum       numeric(18, 2),
    corrida_id      integer REFERENCES etl.corrida,
    PRIMARY KEY (proyecto_id, etapa_id, fecha)
);
COMMENT ON TABLE core.hecho_avance_obra IS
    'Programacion de obra, hoja Valor Ganado. Valores acumulados; las fechas futuras traen lo planeado';

CREATE TABLE core.hecho_costo_sinco (
    centro_costos  text     NOT NULL,                    -- Nombre_Proyecto de Sinco.Adpro_EstadoProyectos
    proyecto_id    smallint NOT NULL REFERENCES core.dim_proyecto,
    etapa_id       smallint REFERENCES core.dim_etapa,   -- NULL = centro de costo de todo el proyecto (ej. Verde Pino)
    anio           smallint NOT NULL,
    mes            smallint NOT NULL CHECK (mes BETWEEN 1 AND 12),
    consumido_acum numeric(18, 2),                       -- NULL = Sinco no trae valor ese mes
    corrida_id     integer REFERENCES etl.corrida,
    PRIMARY KEY (centro_costos, anio, mes)
);
CREATE INDEX ON core.hecho_costo_sinco (proyecto_id, etapa_id);

-- -----------------------------------------------------------------------------
-- 2. Desistimientos
-- -----------------------------------------------------------------------------
ALTER TABLE core.hecho_desistimiento
    ADD COLUMN proyecto_id smallint REFERENCES core.dim_proyecto,
    ADD COLUMN corrida_id  integer  REFERENCES etl.corrida;
COMMENT ON COLUMN core.hecho_desistimiento.fecha_venta IS
    'Primera etapa de venta (ciclos Compra, CONVERSIÓN, LEAGLIZA / VINCULA/, TRAMITES sin Reserva; o La Haus en Separación)';
COMMENT ON COLUMN core.hecho_desistimiento.fecha_desistimiento IS
    'Primera entrada al ciclo DESISTIDO en o despues de la fecha de venta';

-- -----------------------------------------------------------------------------
-- 3. Planes
-- -----------------------------------------------------------------------------
INSERT INTO core.cat_concepto_plan (codigo, nombre)
VALUES ('PRECIO_VENTA_PROYECTADO', 'Precio de venta por unidad según la proyección');
COMMENT ON TABLE core.hecho_plan_mensual IS
    'Planes. FACTIBILIDAD_VENTAS: anio/mes = mes de lanzamiento y cantidad = ventas por mes de la factibilidad. '
    'META_VENTAS y PRECIO_VENTA_PROYECTADO: mes NULL (valor del anio)';

-- -----------------------------------------------------------------------------
-- 4. Factibilidad
-- -----------------------------------------------------------------------------
CREATE TABLE core.cat_rubro_factibilidad (
    item   text PRIMARY KEY,                             -- ITEM tal como viene en FactibilidadesPorProyecto.xlsx
    rubro  text NOT NULL,
    signo  smallint CHECK (signo IN (-1, 1)),            -- aporte a la utilidad; NULL para la fila de utilidad
    orden  smallint NOT NULL                             -- orden del estado de resultados
);
INSERT INTO core.cat_rubro_factibilidad (item, rubro, signo, orden) VALUES
    ('Total Ventas',                'ventas',              1,  1),
    ('(-) Lote',                    'lote',               -1,  2),
    ('(-) Urbanismo Externo',       'costos_indirectos',  -1,  3),
    ('(-) Costos Directos',         'costos_directos',    -1,  4),
    ('(-) Costos Indirectos',       'costos_indirectos',  -1,  5),
    ('(-) Estructuración',          'costos_indirectos',  -1,  6),
    ('(-) Interventoria',           'costos_indirectos',  -1,  7),
    ('(-) Beneficios',              'beneficios',         -1,  8),
    ('(-) Costos Financieros',      'costos_financieros', -1,  9),
    ('(+) Devolucion de Iva',       'otros_ingresos',      1, 10),
    ('(+) Rendimientos',            'otros_ingresos',      1, 11),
    ('(+) Rendimientos Fiduciaria', 'otros_ingresos',      1, 12),
    ('(+) Rendimientos y Arras',    'otros_ingresos',      1, 13),
    ('Utilidad del Proyecto',       'utilidad',         NULL, 14);
COMMENT ON TABLE core.hecho_factibilidad IS
    'Todas las versiones (version = fecha AAAA-MM-DD) por item, en MILES de pesos. Rubros: core.cat_rubro_factibilidad';

INSERT INTO etl.migracion (version, descripcion)
VALUES ('008', 'Socios: avance de obra y costo Sinco, desistimientos con proyecto, precio proyectado, rubros de factibilidad');

COMMIT;
