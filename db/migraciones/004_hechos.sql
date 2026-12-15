-- =============================================================================
-- 004_hechos.sql
-- Control de corridas del ETL, ajustes a dimensiones y tablas de hechos (esquema core).
-- Ejecutar con plataforma_admin:
--   psql -U plataforma_admin -h localhost -d dw_once -f db/migraciones/004_hechos.sql
--
-- Datos personales (regla: solo lo que se usa en un calculo):
--   - core.dim_cliente guarda nombre, apellido y la HUELLA de la cedula (nunca la cedula).
--   - NO se cargan nunca: cedula en claro, correo, telefonos, direccion, ciudad ni usuario/clave
--     del portal (webAccessUserName / webAccessPassword) que trae el raw de SmartHome; tampoco
--     correo ni celular de los asesores.
--   - No se carga la bitacora de SmartHome (getProspectEvents): el informe de conversaciones no se
--     migra a la plataforma, y la entidad del credito sale del plan de pagos (hecho_financiacion,
--     fuente: resumen bancario de SmartHome), no del texto de los eventos.
-- =============================================================================
\encoding UTF8
\set ON_ERROR_STOP on

BEGIN;

-- =============================================================================
-- 1. Control de corridas del ETL
-- =============================================================================
CREATE TABLE etl.corrida (
    corrida_id     integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    pipeline       text NOT NULL,                        -- importacion_inicial, escrituracion, socios, ...
    fecha_corte    date,                                 -- fecha de los datos que deja la corrida
    inicio         timestamptz NOT NULL DEFAULT now(),
    fin            timestamptz,
    estado         text NOT NULL DEFAULT 'EN_CURSO'
                   CHECK (estado IN ('EN_CURSO', 'OK', 'ADVERTENCIA', 'ERROR')),
    mensaje        text,
    ejecutado_por  text NOT NULL DEFAULT current_user
);

CREATE TABLE etl.corrida_paso (
    corrida_paso_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    corrida_id      integer NOT NULL REFERENCES etl.corrida ON DELETE CASCADE,
    paso            text NOT NULL,
    inicio          timestamptz NOT NULL DEFAULT now(),
    fin             timestamptz,
    estado          text NOT NULL DEFAULT 'EN_CURSO'
                    CHECK (estado IN ('EN_CURSO', 'OK', 'ADVERTENCIA', 'ERROR', 'OMITIDO')),
    filas_leidas    integer,
    filas_escritas  integer,
    error           text
);
CREATE INDEX ON etl.corrida_paso (corrida_id);

-- =============================================================================
-- 2. Ajustes a dimensiones (atributos encontrados en PR-15)
-- =============================================================================
-- Fechas del proyecto (antes staging/fechas_proyectos.csv)
ALTER TABLE core.dim_proyecto
    ADD COLUMN fecha_inicio        date,
    ADD COLUMN fuente_fecha_inicio text,
    ADD COLUMN fecha_terminacion   date;

-- Estado de obra de la torre (antes EstadoProyectos.xlsx)
ALTER TABLE core.dim_torre
    ADD COLUMN estado text CHECK (estado IN ('LANZADO', 'EN_CONSTRUCCION', 'TERMINADA', 'POR_LANZAR'));

-- Minimizacion de datos personales: solo se guarda lo que se usa en un calculo.
-- La cedula solo se usa para comparar igualdad (unidades atadas: cedula en SmartHome vs. cedula
-- en el estado de cuentas para la misma unidad). Se reemplaza por una huella HMAC-SHA256 de la
-- cedula normalizada (solo digitos), calculada por el ETL con una clave secreta del .env
-- (DW_CLAVE_HUELLA). Sin la clave no se puede recuperar la cedula ni probar cedulas por fuerza bruta.
ALTER TABLE core.dim_cliente
    DROP COLUMN numero_identificacion,
    ADD COLUMN identificacion_huella text;               -- hex de HMAC-SHA256
CREATE INDEX ON core.dim_cliente (identificacion_huella);
COMMENT ON TABLE core.dim_cliente IS
    'Unica tabla con datos de clientes: nombre, apellido y huella de la cedula. No guardar correo, telefono, direccion ni cedula en claro';
COMMENT ON COLUMN core.dim_cliente.identificacion_huella IS
    'HMAC-SHA256 de la cedula (solo digitos) con la clave DW_CLAVE_HUELLA. Solo sirve para comparar igualdad';

-- El costo planeado vive en core.hecho_costo con el resto del costo, no en los planes
DELETE FROM core.cat_concepto_plan WHERE codigo = 'COSTO_PLANEADO';

-- El informe de conversaciones no se migra: se elimina el catalogo de reglas de clasificacion
-- de eventos creado en 002 y llenado en 003.
DROP TABLE core.cat_tipo_evento;

-- Entidades: se agregan los tipos y entidades que aparecen en el plan de pagos de SmartHome
-- (resumen bancario): fiduciarias (separacion y cuotas) y fondos de cesantias.
ALTER TABLE core.dim_entidad DROP CONSTRAINT dim_entidad_tipo_check;
ALTER TABLE core.dim_entidad ADD CONSTRAINT dim_entidad_tipo_check
    CHECK (tipo IN ('BANCO', 'CAJA_COMPENSACION', 'FIDUCIARIA', 'FONDO_CESANTIAS', 'FONDO', 'OTRA'));

INSERT INTO core.dim_entidad (tipo, nombre, patron, orden) VALUES
    ('CAJA_COMPENSACION', 'COMFABOY',               'COMFABOY',                 92),
    ('CAJA_COMPENSACION', 'Caja Honor',             'CAJA\s*HONOR',             95),
    ('BANCO',             'La Hipotecaria',         'HIPOTECARIA',             245),
    ('FIDUCIARIA',        'Fiduciaria Credicorp',   'CREDICORP',               300),
    ('FIDUCIARIA',        'Fiduciaria Alianza',     'ALIANZA',                 310),
    ('FONDO_CESANTIAS',   'Porvenir',               'PORVENIR',                400),
    ('FONDO_CESANTIAS',   'Protección',             'PROTECCI[OÓ]N',           410),
    ('FONDO_CESANTIAS',   'Colfondos',              'COLFONDOS',               420);

-- Tipos de pago del plan de pagos de SmartHome (PaymentType / PaymentTypeName)
CREATE TABLE core.cat_tipo_pago (
    tipo_pago_id smallint PRIMARY KEY,                   -- PaymentType de SmartHome
    nombre       text NOT NULL
);

-- =============================================================================
-- 3. Negocios de escrituracion (PR-002)
-- =============================================================================
-- Un negocio por prospecto con venta. Atributos que no cambian o casi no cambian.
CREATE TABLE core.hecho_negocio (
    negocio_id         integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cliente_id         integer  NOT NULL UNIQUE REFERENCES core.dim_cliente,
    proyecto_id        smallint NOT NULL REFERENCES core.dim_proyecto,
    fecha_creacion     date,
    fecha_cierre       date,
    encargo            text,                              -- agreementNumber
    numero_escritura   text,
    fecha_escritura    date,
    matricula          text,                              -- moduleRegistrationNumber
    precio_oferta      numeric(16, 2),
    valor_total        numeric(16, 2),
    creado_en          timestamptz NOT NULL DEFAULT now(),
    actualizado_en     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON core.hecho_negocio (proyecto_id);

-- Historia del estado del negocio (SCD tipo 2): una fila nueva SOLO cuando algo cambia.
-- Reemplaza las fotos clientes_detallado_YYYYMMDD. El estado a una fecha F es la fila con
-- valido_desde <= F y (valido_hasta IS NULL o valido_hasta > F).
-- En las fotos antiguas faltan columnas (asesor, torre, pago_6_cuotas, credito radicado/negado,
-- unidades_atadas): se cargan como NULL = desconocido, no como cambio.
CREATE TABLE core.hecho_estado_negocio (
    estado_negocio_id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    negocio_id                 integer NOT NULL REFERENCES core.hecho_negocio,
    valido_desde               date    NOT NULL,
    valido_hasta               date,                      -- NULL = vigente (fin exclusivo)
    unidad_id                  integer  REFERENCES core.dim_unidad,
    etapa_venta_id             smallint REFERENCES core.cat_etapa_venta,
    asesor_id                  smallint REFERENCES core.dim_asesor,
    escriturado                boolean,
    fecha_escritura_programada date,
    en_alcance_no_escriturado  boolean,
    requiere_subsidio          boolean,
    requiere_credito           boolean,
    pago_6_cuotas              boolean,
    categoria_tramite_id       smallint REFERENCES core.cat_categoria_tramite,
    estado_credito             text,                      -- resumen bancario: Aprobado, PreAprobado, Pendiente, Rechazado, Contado
    estado_tramites            text,                      -- resumen bancario: Aprobado, Sin Aprobar
    unidades_atadas            smallint,
    corrida_id                 integer REFERENCES etl.corrida,
    UNIQUE (negocio_id, valido_desde),
    CHECK (valido_hasta IS NULL OR valido_hasta > valido_desde)
);
CREATE UNIQUE INDEX hecho_estado_negocio_vigente ON core.hecho_estado_negocio (negocio_id) WHERE valido_hasta IS NULL;
CREATE INDEX ON core.hecho_estado_negocio (unidad_id);
CREATE INDEX ON core.hecho_estado_negocio (valido_desde, valido_hasta);

-- Tareas de tramites de SmartHome. Se actualizan y NUNCA se borran: asi no se pierden las
-- fechas de los clientes que ya escrituraron (hoy el paso 4 solo trae no escriturados).
CREATE TABLE core.hecho_tarea (
    tarea_id          integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    negocio_id        integer NOT NULL REFERENCES core.hecho_negocio,
    id_lista_smarthome text   NOT NULL,                   -- prospectTaskListId
    lista             text,                               -- taskListName
    tarea             text   NOT NULL,                    -- CompanyTask
    fecha_programada  date,
    fecha_inicio      date,
    fecha_fin         date,
    comentarios       text,
    actualizado_en    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id_lista_smarthome, tarea)
);
CREATE INDEX ON core.hecho_tarea (negocio_id);

-- Un hito de tramite: "subsidio radicado el 3-mar en Compensar". Sale de las tareas (o de las
-- fotos historicas en la importacion inicial). Base del ritmo de tramites y del arbol de meta.
CREATE TABLE core.hecho_tramite (
    hecho_tramite_id  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    negocio_id        integer  NOT NULL REFERENCES core.hecho_negocio,
    tramite_id        smallint NOT NULL REFERENCES core.cat_tramite,
    estado_tramite_id smallint NOT NULL REFERENCES core.cat_estado_tramite,
    fecha             date     NOT NULL,
    fecha_estimada    boolean  NOT NULL DEFAULT false,    -- ej. radicacion de credito estimada (aprobacion - 42,5 dias)
    entidad_id        smallint REFERENCES core.dim_entidad,
    fuente            text NOT NULL CHECK (fuente IN ('tarea', 'historico', 'manual')),
    tarea_id          integer REFERENCES core.hecho_tarea,
    UNIQUE (negocio_id, tramite_id, estado_tramite_id, fecha)
);
CREATE INDEX ON core.hecho_tramite (tramite_id, estado_tramite_id, fecha);

-- Financiacion del negocio segun el plan de pagos (resumen bancario de SmartHome): por cada tipo
-- de pago, la entidad y el monto. De aqui salen el banco del credito y la caja del subsidio
-- (antes se buscaban en la bitacora y en el nombre de las cartas). Valor vigente: cada corrida
-- reemplaza las filas del negocio. Si la fuente trae varias entidades juntas
-- ('FIDUCIARIA CREDICORP + PORVENIR') entidad_id queda NULL y se conserva entidad_texto.
CREATE TABLE core.hecho_financiacion (
    negocio_id    integer NOT NULL REFERENCES core.hecho_negocio,
    tipo_pago     text    NOT NULL CHECK (tipo_pago IN ('SEPARACION', 'CUOTA', 'SUBSIDIO', 'CESANTIAS', 'AHORRO', 'CREDITO')),
    entidad_id    smallint REFERENCES core.dim_entidad,
    entidad_texto text,                                   -- nombre tal como viene de SmartHome
    monto         numeric(16, 2),
    corrida_id    integer REFERENCES etl.corrida,
    PRIMARY KEY (negocio_id, tipo_pago)
);
CREATE INDEX ON core.hecho_financiacion (entidad_id);

-- Plan de pagos y pagos (GetPaymentsRecords). La fuente no trae id por registro: cada corrida
-- reemplaza la tabla completa.
CREATE TABLE core.hecho_pago (
    pago_id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    unidad_id        integer NOT NULL REFERENCES core.dim_unidad,
    fecha            date,
    valor            numeric(16, 2),
    tipo_transaccion text,                                -- TransactionType (ej. nombre de la cuota)
    tipo             smallint,                            -- Type
    tipo_pago_id     smallint REFERENCES core.cat_tipo_pago,
    corrida_id       integer REFERENCES etl.corrida
);
CREATE INDEX ON core.hecho_pago (unidad_id);

-- Historial de etapas del prospecto (cambios de ciclo/etapa en SmartHome)
CREATE TABLE core.hecho_historial_etapa (
    cliente_id integer NOT NULL REFERENCES core.dim_cliente,
    fecha      timestamptz NOT NULL,
    ciclo      text,
    etapa      text NOT NULL,
    PRIMARY KEY (cliente_id, fecha, etapa)
);

CREATE TABLE core.hecho_desistimiento (
    desistimiento_id    integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cliente_id          integer NOT NULL REFERENCES core.dim_cliente,
    unidad_id           integer REFERENCES core.dim_unidad,
    fecha_venta         date,
    fecha_desistimiento date,
    valor_total         numeric(16, 2),
    UNIQUE NULLS NOT DISTINCT (cliente_id, unidad_id)
);

-- =============================================================================
-- 4. Ventas, planes y costo (PR-15)
-- =============================================================================
-- Registro comercial de cada unidad (getProjectSummary). Ojo: la fuente repite apartamentos
-- (una copia vendida y otra disponible); la deduplicacion se hace en mart, no aqui.
CREATE TABLE core.hecho_unidad_comercial (
    registro_id          text PRIMARY KEY,                -- id de SmartHome
    unidad_id            integer NOT NULL REFERENCES core.dim_unidad,
    fecha_creacion       date,
    fecha_cierre         date,
    precio_oferta        numeric(16, 2),
    precio_modulo        numeric(16, 2),
    precio_parqueadero   numeric(16, 2),
    precio_deposito      numeric(16, 2),
    precio_adicionales   numeric(16, 2),
    descuento            numeric(16, 2),
    descuento_financiero numeric(16, 2),
    costo_financiero     numeric(16, 2),
    valor_total          numeric(16, 2),
    estado_modulo        text,
    estado_venta         text,
    probabilidad         smallint,
    ciclo_venta          text,
    etapa_venta_id       smallint REFERENCES core.cat_etapa_venta,
    actualizado_en       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON core.hecho_unidad_comercial (unidad_id);
CREATE INDEX ON core.hecho_unidad_comercial (fecha_cierre);

-- Planes: presupuesto, pronostico, ajustes, metas, factibilidad. mes NULL = valor anual.
-- version distingue cada entrega del plan (ej. '2026', '2026-10 ajuste').
CREATE TABLE core.hecho_plan_mensual (
    plan_id          integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    concepto_plan_id smallint NOT NULL REFERENCES core.cat_concepto_plan,
    proyecto_id      smallint NOT NULL REFERENCES core.dim_proyecto,
    etapa_id         smallint REFERENCES core.dim_etapa,
    anio             smallint NOT NULL,
    mes              smallint CHECK (mes BETWEEN 1 AND 12),
    cantidad         numeric(12, 2),
    valor            numeric(18, 2),
    version          text NOT NULL,
    corrida_id       integer REFERENCES etl.corrida,
    UNIQUE NULLS NOT DISTINCT (concepto_plan_id, proyecto_id, etapa_id, anio, mes, version)
);

-- Costo directo: presupuesto, planeado, ganado y real (programacion de obra) y consumido (Sinco).
-- anio/mes NULL para valores totales (ej. presupuesto de la etapa).
CREATE TABLE core.hecho_costo (
    costo_id    integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    proyecto_id smallint NOT NULL REFERENCES core.dim_proyecto,
    etapa_id    smallint REFERENCES core.dim_etapa,
    tipo        text NOT NULL CHECK (tipo IN ('PRESUPUESTO', 'PLANEADO', 'GANADO', 'REAL', 'CONSUMIDO_SINCO')),
    anio        smallint,
    mes         smallint CHECK (mes BETWEEN 1 AND 12),
    valor       numeric(18, 2),
    fecha_corte date NOT NULL,
    corrida_id  integer REFERENCES etl.corrida,
    UNIQUE NULLS NOT DISTINCT (proyecto_id, etapa_id, tipo, anio, mes, fecha_corte)
);

-- Facturas de escrituracion del ERP (FM 'Inmuebles por mandato'). Sin datos del comprador.
CREATE TABLE core.hecho_factura (
    factura_id     integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    numero         text NOT NULL UNIQUE,
    fecha_fiscal   date,
    proyecto_id    smallint REFERENCES core.dim_proyecto,
    etapa_id       smallint REFERENCES core.dim_etapa,
    unidad_id      integer  REFERENCES core.dim_unidad,
    matricula      text,
    subtotal       numeric(16, 2),
    centro_costos  text
);
CREATE INDEX ON core.hecho_factura (proyecto_id, fecha_fiscal);

-- Factibilidades por version: rubros (resumen) e items (detalle)
CREATE TABLE core.hecho_factibilidad (
    proyecto_id smallint NOT NULL REFERENCES core.dim_proyecto,
    version     text NOT NULL,
    fecha       date,
    nivel       text NOT NULL CHECK (nivel IN ('RUBRO', 'ITEM')),
    concepto    text NOT NULL,
    valor       numeric(18, 2),
    orden       smallint,
    PRIMARY KEY (proyecto_id, version, nivel, concepto)
);

-- Estudio de mercado por corte, ciudad y ventana de meses
CREATE TABLE core.hecho_mercado (
    corte            date     NOT NULL,
    ciudad_id        smallint NOT NULL REFERENCES core.dim_ciudad,
    ventana_meses    smallint NOT NULL,
    constructora     text     NOT NULL,
    proyecto_mercado text     NOT NULL,
    segmento         text,
    brutas_prom_mes  numeric(10, 2),
    netas_prom_mes   numeric(10, 2),
    desist_prom_mes  numeric(10, 2),
    precio_promedio  numeric(16, 2),
    unidades         integer,
    inventario       integer,
    es_once          boolean NOT NULL DEFAULT false,
    proyecto_id      smallint REFERENCES core.dim_proyecto,  -- solo si es un proyecto de Once
    periodo_desde    date,
    periodo_hasta    date,
    meses            smallint,
    PRIMARY KEY (corte, ciudad_id, ventana_meses, constructora, proyecto_mercado)
);

-- =============================================================================
-- 5. KPIs historicos de PR-002, solo para comparar cifras durante la validacion
-- =============================================================================
CREATE TABLE referencia.kpi_historico (
    archivo     text NOT NULL,                            -- kpis_por_proyecto.csv, ...
    fecha_corte date NOT NULL,
    proyecto_id smallint REFERENCES core.dim_proyecto,    -- NULL = total
    indicador   text NOT NULL,
    valor       numeric(18, 4),
    UNIQUE NULLS NOT DISTINCT (archivo, fecha_corte, proyecto_id, indicador)
);

INSERT INTO etl.migracion (version, descripcion)
VALUES ('004', 'Corridas del ETL, ajustes a dimensiones y tablas de hechos');

COMMIT;
