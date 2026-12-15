-- =============================================================================
-- 005_referencia_ajustes.sql
-- Listas mantenidas a mano por el negocio (esquema referencia):
--   - corte_comite:      fecha del corte de comite de cada mes (antes cortes_comite.csv)
--   - lista / lista_unidad: listas con nombre de unidades (antes unidades_meta_v4.csv)
--   - ajuste:            tabla flexible de ajustes temporales. Reemplaza causales_pasan_2027.csv,
--                        listas_en_legalizacion_manual.csv, listas_pendientes_avaluo_manual.csv y
--                        clientes_desistidos.csv
-- Ejecutar con plataforma_admin:
--   psql -U plataforma_admin -h localhost -d dw_once -f db/migraciones/005_referencia_ajustes.sql
-- =============================================================================
\encoding UTF8
\set ON_ERROR_STOP on

BEGIN;

-- -----------------------------------------------------------------------------
-- Cortes de comite: una fila por mes. Base del comparativo "hoy vs. comite".
-- -----------------------------------------------------------------------------
CREATE TABLE referencia.corte_comite (
    anio_mes    text PRIMARY KEY CHECK (anio_mes ~ '^\d{4}-(0[1-9]|1[0-2])$'),   -- 2026-12
    fecha_corte date NOT NULL,
    observacion text
);

INSERT INTO referencia.corte_comite (anio_mes, fecha_corte) VALUES
    ('2026-09', '2026-09-01'),
    ('2026-10', '2026-10-14'),
    ('2026-11', '2026-11-04'),
    ('2026-12', '2026-12-07');

-- -----------------------------------------------------------------------------
-- Listas de unidades con nombre (ej. unidades de la meta 2026 que usa el arbol v4).
-- Las unidades se cargan en la importacion inicial (necesitan core.dim_unidad).
-- -----------------------------------------------------------------------------
CREATE TABLE referencia.lista (
    lista_id    smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    codigo      text NOT NULL UNIQUE,                    -- META_2026_V4
    nombre      text NOT NULL,
    descripcion text,
    activa      boolean NOT NULL DEFAULT true,
    creado_en   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE referencia.lista_unidad (
    lista_id  smallint NOT NULL REFERENCES referencia.lista ON DELETE CASCADE,
    unidad_id integer  NOT NULL REFERENCES core.dim_unidad,
    PRIMARY KEY (lista_id, unidad_id)
);
CREATE INDEX ON referencia.lista_unidad (unidad_id);

INSERT INTO referencia.lista (codigo, nombre, descripcion) VALUES
    ('META_2026_V4', 'Unidades meta de escrituración 2026 (v4)',
     'Lista del negocio que usa el árbol de meta v4 (antes data/referencia/unidades_meta_v4.csv)');

-- -----------------------------------------------------------------------------
-- Ajustes temporales
-- -----------------------------------------------------------------------------
-- Clases de ajuste. formato_valor indica que se espera en valor_anterior / valor_nuevo:
--   PERIODO: 'AAAA' o 'AAAA-MM'   ESTADO: codigo de estado manual   NINGUNO: sin valores
CREATE TABLE referencia.cat_tipo_ajuste (
    tipo_ajuste_id smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    codigo         text NOT NULL UNIQUE,
    nombre         text NOT NULL,
    descripcion    text,
    formato_valor  text NOT NULL CHECK (formato_valor IN ('PERIODO', 'ESTADO', 'NINGUNO'))
);

INSERT INTO referencia.cat_tipo_ajuste (codigo, nombre, formato_valor, descripcion) VALUES
    ('CAMBIO_PERIODO_PROGRAMADO', 'Cambio del periodo programado de escrituración', 'PERIODO',
     'La escritura pasa de un año o mes a otro (ej. 2026 -> 2027, 2026-11 -> 2027-02) mientras SmartHome lo refleja'),
    ('ESTADO_MANUAL', 'Estado asignado a mano', 'ESTADO',
     'Estado que el negocio conoce y la fuente no registra (ej. en legalización, pendiente de avalúo)'),
    ('DESISTIMIENTO_MANUAL', 'Desistimiento registrado a mano', 'NINGUNO',
     'Cliente que desistió y aún no figura así en SmartHome');

-- Estados validos para los ajustes ESTADO_MANUAL (valor_nuevo guarda el codigo)
CREATE TABLE referencia.cat_estado_manual (
    codigo text PRIMARY KEY,
    nombre text NOT NULL
);

INSERT INTO referencia.cat_estado_manual (codigo, nombre) VALUES
    ('EN_LEGALIZACION',  'En legalización'),
    ('PENDIENTE_AVALUO', 'Pendiente de avalúo');

-- Causales: por que se hizo el ajuste
CREATE TABLE referencia.cat_causal (
    causal_id      smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tipo_ajuste_id smallint NOT NULL REFERENCES referencia.cat_tipo_ajuste,
    nombre         text NOT NULL,
    activa         boolean NOT NULL DEFAULT true,
    UNIQUE (tipo_ajuste_id, nombre)
);

INSERT INTO referencia.cat_causal (tipo_ajuste_id, nombre)
SELECT t.tipo_ajuste_id, c.nombre
FROM referencia.cat_tipo_ajuste t,
     (VALUES ('Sin Radicados'),
             ('Pdt un Radicado'),
             ('Crédito negado'),
             ('Crédito cambio condiciones laborales'),
             ('Crédito menor valor, se da plazo para cancelar la diferencia'),
             ('Rechazo del subsidio por inconsistencia en la caja'),
             ('Rechazo del subsidio por inconsistencia en estado civil'),
             ('Reportes en centrales debe tener paz y salvos'),
             ('Cliente en mora, se da más plazo para cancelar la cuota'),
             ('Fecha de entrega candil T7')) AS c (nombre)
WHERE t.codigo = 'CAMBIO_PERIODO_PROGRAMADO';

-- Un ajuste. Siempre de un proyecto; ademas puede ser de una unidad o de un cliente, o ser
-- agregado (solo proyecto + numero de unidades, como las causales de hoy).
-- Deja de aplicar cuando vence (vigente_hasta) o cuando el ETL detecta que la fuente ya refleja
-- el cambio (materializado_en).
CREATE TABLE referencia.ajuste (
    ajuste_id       integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tipo_ajuste_id  smallint NOT NULL REFERENCES referencia.cat_tipo_ajuste,
    causal_id       smallint REFERENCES referencia.cat_causal,
    proyecto_id     smallint NOT NULL REFERENCES core.dim_proyecto,
    unidad_id       integer  REFERENCES core.dim_unidad,
    cliente_id      integer  REFERENCES core.dim_cliente,
    valor_anterior  text,                                -- ej. '2026' o '2026-12'
    valor_nuevo     text,                                -- ej. '2027-03' o 'EN_LEGALIZACION'
    unidades        integer CHECK (unidades > 0),        -- solo ajustes agregados por proyecto
    vigente_desde   date NOT NULL DEFAULT current_date,
    vigente_hasta   date,
    materializado_en date,
    observacion     text,
    creado_por      text NOT NULL DEFAULT current_user,  -- la app pondra el correo del usuario
    creado_en       timestamptz NOT NULL DEFAULT now(),
    -- agregado (unidades) o individual (unidad o cliente), no ambos ni ninguno
    CHECK ((unidades IS NOT NULL) <> (unidad_id IS NOT NULL OR cliente_id IS NOT NULL)),
    CHECK (vigente_hasta IS NULL OR vigente_hasta > vigente_desde)
);
CREATE INDEX ON referencia.ajuste (proyecto_id);
CREATE INDEX ON referencia.ajuste (unidad_id);
CREATE INDEX ON referencia.ajuste (cliente_id);

-- Valida valor_anterior / valor_nuevo segun el formato del tipo de ajuste
CREATE FUNCTION referencia.validar_ajuste() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    formato text;
BEGIN
    SELECT t.formato_valor INTO formato
    FROM referencia.cat_tipo_ajuste t WHERE t.tipo_ajuste_id = NEW.tipo_ajuste_id;

    IF formato = 'PERIODO' THEN
        IF NEW.valor_nuevo IS NULL
           OR NEW.valor_nuevo !~ '^\d{4}(-(0[1-9]|1[0-2]))?$'
           OR (NEW.valor_anterior IS NOT NULL AND NEW.valor_anterior !~ '^\d{4}(-(0[1-9]|1[0-2]))?$') THEN
            RAISE EXCEPTION 'Ajuste de periodo: valor_anterior/valor_nuevo deben ser AAAA o AAAA-MM (recibido % -> %)',
                NEW.valor_anterior, NEW.valor_nuevo;
        END IF;
    ELSIF formato = 'ESTADO' THEN
        IF NOT EXISTS (SELECT 1 FROM referencia.cat_estado_manual e WHERE e.codigo = NEW.valor_nuevo) THEN
            RAISE EXCEPTION 'Ajuste de estado: % no esta en referencia.cat_estado_manual', NEW.valor_nuevo;
        END IF;
    ELSIF formato = 'NINGUNO' THEN
        IF NEW.valor_anterior IS NOT NULL OR NEW.valor_nuevo IS NOT NULL THEN
            RAISE EXCEPTION 'Este tipo de ajuste no lleva valor_anterior ni valor_nuevo';
        END IF;
    END IF;

    IF NEW.causal_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM referencia.cat_causal c
        WHERE c.causal_id = NEW.causal_id AND c.tipo_ajuste_id = NEW.tipo_ajuste_id) THEN
        RAISE EXCEPTION 'La causal % no corresponde al tipo de ajuste %', NEW.causal_id, NEW.tipo_ajuste_id;
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER ajuste_validar
    BEFORE INSERT OR UPDATE ON referencia.ajuste
    FOR EACH ROW EXECUTE FUNCTION referencia.validar_ajuste();

-- Ajustes que aplican hoy
CREATE VIEW referencia.v_ajuste_vigente AS
SELECT a.*
FROM referencia.ajuste a
WHERE a.vigente_desde <= current_date
  AND (a.vigente_hasta IS NULL OR a.vigente_hasta > current_date)
  AND a.materializado_en IS NULL;

INSERT INTO etl.migracion (version, descripcion)
VALUES ('005', 'Referencia: cortes de comite, listas de unidades y tabla flexible de ajustes');

COMMIT;
