-- =============================================================================
-- 002_dimensiones.sql
-- Dimensiones y catalogos del modelo en copo de nieve (esquema core).
-- Ejecutar con plataforma_admin:
--   psql -U plataforma_admin -h localhost -d dw_once -f db/migraciones/002_dimensiones.sql
--
-- Jerarquia de ubicacion:
--   dim_ciudad -> dim_proyecto -> dim_etapa -> dim_torre -> dim_unidad
--   (las casas no tienen torre: la unidad apunta directo a la etapa)
-- =============================================================================
\encoding UTF8
\set ON_ERROR_STOP on

BEGIN;

-- -----------------------------------------------------------------------------
-- Ubicacion
-- -----------------------------------------------------------------------------
CREATE TABLE core.dim_ciudad (
    ciudad_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nombre     text NOT NULL UNIQUE                      -- MADRID, ZIPAQUIRA, ...
);

CREATE TABLE core.dim_proyecto (
    proyecto_id      smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    codigo           text NOT NULL UNIQUE,               -- clave estable: VERDELIMA, TERRABLANCA_CANDIL
    nombre           text NOT NULL,                      -- nombre para mostrar en los informes
    ciudad_id        smallint REFERENCES core.dim_ciudad,
    es_vis           boolean,
    codigo_smarthome text UNIQUE,                        -- projectCode de SmartHome: 1007, d8606278
    activo           boolean NOT NULL DEFAULT true,
    creado_en        timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE core.dim_proyecto IS 'Un proyecto inmobiliario. Los nombres de cada fuente se resuelven en core.proyecto_alias';

-- Cada fuente nombra los proyectos distinto (VERDE LIMA, VERDELIMA, Verdelima, CANDILES, ...).
-- El alias se guarda normalizado: mayusculas, sin espacios dobles y sin sufijo " TORRE n".
CREATE TABLE core.proyecto_alias (
    fuente      text     NOT NULL CHECK (fuente IN ('smarthome', 'proyeccion', 'obra', 'mercado', 'sinco', 'manual')),
    alias       text     NOT NULL,
    proyecto_id smallint NOT NULL REFERENCES core.dim_proyecto,
    PRIMARY KEY (fuente, alias)
);
CREATE INDEX ON core.proyecto_alias (proyecto_id);

CREATE TABLE core.dim_etapa (
    etapa_id          smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    proyecto_id       smallint NOT NULL REFERENCES core.dim_proyecto,
    numero            smallint,                          -- NULL = SIN ETAPA
    nombre            text NOT NULL,                     -- ETAPA 1, SIN ETAPA
    fecha_lanzamiento date,
    UNIQUE (proyecto_id, nombre)
);

CREATE TABLE core.dim_torre (
    torre_id    smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    proyecto_id smallint NOT NULL REFERENCES core.dim_proyecto,
    etapa_id    smallint REFERENCES core.dim_etapa,
    numero      smallint NOT NULL,
    UNIQUE (proyecto_id, numero)
);
CREATE INDEX ON core.dim_torre (etapa_id);

-- Clave normalizada de la unidad: 'Torre 1 Apto 0102' y 'TORRE 1 Apto 102' -> 'TORRE 1 APTO 102'.
-- proyecto_id se repite a proposito (las casas no tienen torre) para buscar por proyecto + clave.
CREATE TABLE core.dim_unidad (
    unidad_id        integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    proyecto_id      smallint NOT NULL REFERENCES core.dim_proyecto,
    torre_id         smallint REFERENCES core.dim_torre,
    etapa_id         smallint REFERENCES core.dim_etapa,  -- solo si no tiene torre (casas)
    tipo             text NOT NULL CHECK (tipo IN ('APTO', 'CASA', 'OTRO')),
    numero           integer,                             -- numero de apto o casa
    clave            text NOT NULL,                       -- TORRE 1 APTO 102 | CASA 15 | CUPO
    codigo_smarthome text,                                -- module tal como viene de SmartHome
    area             numeric(8, 2),
    es_unidad        boolean NOT NULL DEFAULT true,       -- false para registros como 'cupo' o 'General'
    UNIQUE (proyecto_id, clave),
    CHECK (torre_id IS NULL OR etapa_id IS NULL)          -- la etapa sale de la torre o va directa, no ambas
);
CREATE INDEX ON core.dim_unidad (torre_id);
CREATE INDEX ON core.dim_unidad (etapa_id);

-- -----------------------------------------------------------------------------
-- Personas
-- -----------------------------------------------------------------------------
-- UNICA tabla con datos personales de clientes. El enmascaramiento y los permisos de columnas
-- se aplican aqui (ver migracion de seguridad). Una fila por prospecto de SmartHome: la misma
-- persona puede tener varios prospectos (uno por proyecto).
CREATE TABLE core.dim_cliente (
    cliente_id            integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id_prospecto          text NOT NULL UNIQUE,          -- prospectId de SmartHome
    nombre                text,
    apellido              text,
    numero_identificacion text,
    creado_en             timestamptz NOT NULL DEFAULT now(),
    actualizado_en        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON core.dim_cliente (numero_identificacion);
COMMENT ON TABLE core.dim_cliente IS 'Datos personales: aplicar la politica de proteccion de datos personales de Once';

CREATE TABLE core.dim_asesor (
    asesor_id    smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nombre       text NOT NULL UNIQUE,
    id_smarthome text UNIQUE,
    activo       boolean NOT NULL DEFAULT true
);

-- Bancos, cajas de compensacion y fondos. 'patron' es la expresion regular con la que se
-- reconoce la entidad en textos libres (bitacora, nombre de cartas, cuotas del plan de pagos).
CREATE TABLE core.dim_entidad (
    entidad_id smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tipo       text NOT NULL CHECK (tipo IN ('BANCO', 'CAJA_COMPENSACION', 'FONDO', 'OTRA')),
    nombre     text NOT NULL UNIQUE,
    patron     text,
    orden      smallint NOT NULL DEFAULT 100              -- orden de evaluacion: gana el primero que coincide
);

-- -----------------------------------------------------------------------------
-- Tiempo
-- -----------------------------------------------------------------------------
CREATE TABLE core.dim_fecha (
    fecha            date PRIMARY KEY,
    anio             smallint NOT NULL,
    trimestre        smallint NOT NULL,
    mes              smallint NOT NULL,
    nombre_mes       text     NOT NULL,
    anio_mes         text     NOT NULL,                   -- 2026-12
    dia              smallint NOT NULL,
    dia_semana       smallint NOT NULL,                   -- 1 = lunes ... 7 = domingo
    es_fin_de_semana boolean  NOT NULL
);

INSERT INTO core.dim_fecha
SELECT d::date,
       extract(year    FROM d)::smallint,
       extract(quarter FROM d)::smallint,
       extract(month   FROM d)::smallint,
       (ARRAY['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto',
              'Septiembre', 'Octubre', 'Noviembre', 'Diciembre'])[extract(month FROM d)],
       to_char(d, 'YYYY-MM'),
       extract(day     FROM d)::smallint,
       extract(isodow  FROM d)::smallint,
       extract(isodow  FROM d) IN (6, 7)
FROM generate_series(date '2015-01-01', date '2035-12-31', interval '1 day') AS d;

-- -----------------------------------------------------------------------------
-- Catalogos
-- -----------------------------------------------------------------------------
CREATE TABLE core.cat_etapa_venta (                      -- etapas del ciclo de venta en SmartHome
    etapa_venta_id smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nombre         text NOT NULL UNIQUE,
    orden          smallint
);

CREATE TABLE core.cat_tramite (                          -- SUBSIDIO, CREDITO
    tramite_id smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    codigo     text NOT NULL UNIQUE,
    nombre     text NOT NULL
);

CREATE TABLE core.cat_estado_tramite (                   -- RADICADO, APROBADO, NEGADO
    estado_tramite_id smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    codigo            text NOT NULL UNIQUE,
    nombre            text NOT NULL,
    orden             smallint NOT NULL
);

CREATE TABLE core.cat_categoria_tramite (                -- Sin Radicados, Pdt un Radicado, Radicados, Listo
    categoria_tramite_id smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    nombre               text NOT NULL UNIQUE,
    orden                smallint NOT NULL
);

-- Reglas para clasificar los eventos de la bitacora (hoy REGLAS_CLASIFICACION en
-- analisis_conversaciones.py). Gana la primera regla, por orden, cuyo patron coincide.
CREATE TABLE core.cat_tipo_evento (
    tipo_evento_id smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    codigo         text NOT NULL,                         -- LLAMADA, WHATSAPP_SALIENTE, ...
    canal          text,
    naturaleza     text,
    direccion      text,
    patron         text NOT NULL,
    orden          smallint NOT NULL UNIQUE
);
CREATE INDEX ON core.cat_tipo_evento (codigo);

-- Conceptos de los planes mensuales (presupuesto, pronostico, metas, costo planeado, ...)
CREATE TABLE core.cat_concepto_plan (
    concepto_plan_id smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    codigo           text NOT NULL UNIQUE,
    nombre           text NOT NULL
);

INSERT INTO etl.migracion (version, descripcion)
VALUES ('002', 'Dimensiones y catalogos del modelo en copo de nieve');

COMMIT;
