-- =============================================================================
-- 006_seguridad.sql
-- 1. Completa ciudad y VIS de los proyectos (confirmado por el negocio 2026-12-15).
-- 2. Gobernanza: usuarios, grupos, informes, permisos por informe, por datos (proyecto/torre)
--    y por columnas (nombre del cliente en claro o enmascarado), y auditoria.
--
-- Ejecutar con plataforma_admin, pasando el correo del primer administrador (no queda en el archivo):
--   psql -U plataforma_admin -h localhost -d dw_once -v admin_email=correo@onceconstructora.com -f db/migraciones/006_seguridad.sql
--
-- Como se aplica la seguridad:
--   - La app (rol app_lector) solo lee el esquema mart. No tiene acceso a core ni a las tablas
--     de seguridad.
--   - En cada conexion/transaccion la app ejecuta:  SET app.usuario = '<correo autenticado por SSO>'
--   - Las vistas de mart filtran filas con seguridad.puede_ver(proyecto_id, torre_id) y enmascaran
--     el nombre del cliente con seguridad.nombre_cliente(nombre, apellido).
--   - Si la app no fija app.usuario, o el usuario no existe o esta inactivo: no ve ninguna fila.
--   - La identidad la garantiza la app (SSO): app_lector podria fijar cualquier correo, por eso
--     sus credenciales solo viven en el servidor de la app.
-- =============================================================================
\encoding UTF8
\set ON_ERROR_STOP on

\if :{?admin_email}
\else
    \echo 'Falta el correo del administrador: agregue  -v admin_email=correo@onceconstructora.com'
    \quit
\endif

BEGIN;

-- =============================================================================
-- 1. Ciudad y VIS de los proyectos
-- =============================================================================
INSERT INTO core.dim_ciudad (nombre) VALUES ('GIRARDOT');

UPDATE core.dim_proyecto p
SET ciudad_id = c.ciudad_id, es_vis = v.es_vis
FROM (VALUES ('TURQUESA',            'MADRID',   false),
             ('CELESTE',             'MADRID',   false),
             ('MANANITAS_CASAS',     'GIRARDOT', true),
             ('MANANITAS_APTOS_VIS', 'GIRARDOT', true)) AS v (codigo, ciudad, es_vis)
JOIN core.dim_ciudad c ON c.nombre = v.ciudad
WHERE p.codigo = v.codigo;

-- =============================================================================
-- 2. Tablas de seguridad
-- =============================================================================
CREATE TABLE seguridad.usuario (
    email      text PRIMARY KEY CHECK (email = lower(email) AND email LIKE '%@%'),
    nombre     text,
    activo     boolean NOT NULL DEFAULT true,
    creado_en  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE seguridad.grupo (
    grupo_id smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    codigo   text NOT NULL UNIQUE,
    nombre   text NOT NULL
);

CREATE TABLE seguridad.usuario_grupo (
    email    text     NOT NULL REFERENCES seguridad.usuario ON DELETE CASCADE,
    grupo_id smallint NOT NULL REFERENCES seguridad.grupo ON DELETE CASCADE,
    PRIMARY KEY (email, grupo_id)
);

-- Informes de la plataforma: cada uno es una pagina de Dash (ruta)
CREATE TABLE seguridad.informe (
    informe_id smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    codigo     text NOT NULL UNIQUE,
    nombre     text NOT NULL,
    ruta       text NOT NULL UNIQUE,
    orden      smallint NOT NULL DEFAULT 100,
    activo     boolean NOT NULL DEFAULT true
);

-- Que informes puede abrir cada grupo (arma el menu)
CREATE TABLE seguridad.permiso_informe (
    grupo_id   smallint NOT NULL REFERENCES seguridad.grupo ON DELETE CASCADE,
    informe_id smallint NOT NULL REFERENCES seguridad.informe ON DELETE CASCADE,
    PRIMARY KEY (grupo_id, informe_id)
);

-- Que filas ve cada grupo. proyecto_id NULL = todos los proyectos; torre_id NULL = todas las torres
CREATE TABLE seguridad.permiso_datos (
    permiso_datos_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    grupo_id    smallint NOT NULL REFERENCES seguridad.grupo ON DELETE CASCADE,
    proyecto_id smallint REFERENCES core.dim_proyecto,
    torre_id    smallint REFERENCES core.dim_torre,
    CHECK (torre_id IS NULL OR proyecto_id IS NOT NULL),
    UNIQUE NULLS NOT DISTINCT (grupo_id, proyecto_id, torre_id)
);

-- Nombre del cliente en claro o enmascarado ('Cristian C.'). Si un usuario esta en varios
-- grupos, gana CLARO. Sin fila = ENMASCARADO.
CREATE TABLE seguridad.permiso_columnas (
    grupo_id smallint PRIMARY KEY REFERENCES seguridad.grupo ON DELETE CASCADE,
    nivel    text NOT NULL CHECK (nivel IN ('ENMASCARADO', 'CLARO'))
);

CREATE TABLE seguridad.auditoria (
    auditoria_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email        text NOT NULL,
    informe      text NOT NULL,
    accion       text NOT NULL CHECK (accion IN ('INGRESO', 'VER', 'FILTRAR', 'DESCARGAR')),
    filtros      jsonb,
    ts           timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON seguridad.auditoria (email, ts DESC);
CREATE INDEX ON seguridad.auditoria (ts DESC);

-- =============================================================================
-- 3. Funciones (SECURITY DEFINER: corren con permisos de plataforma_admin, asi app_lector
--    no necesita leer las tablas de seguridad)
-- =============================================================================
-- Correo del usuario de la sesion, o NULL si la app no lo fijo o el usuario no esta activo
CREATE FUNCTION seguridad.usuario_actual() RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT u.email
    FROM seguridad.usuario u
    WHERE u.email = lower(nullif(current_setting('app.usuario', true), ''))
      AND u.activo;
$$;

-- ¿El usuario de la sesion puede ver filas de este proyecto/torre?
CREATE FUNCTION seguridad.puede_ver(p_proyecto_id smallint, p_torre_id smallint DEFAULT NULL) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1
        FROM seguridad.usuario_grupo ug
        JOIN seguridad.permiso_datos pd ON pd.grupo_id = ug.grupo_id
        WHERE ug.email = seguridad.usuario_actual()
          AND (pd.proyecto_id IS NULL OR pd.proyecto_id = p_proyecto_id)
          AND (pd.torre_id    IS NULL OR pd.torre_id    = p_torre_id)
    );
$$;

-- ¿El usuario de la sesion ve el nombre de los clientes en claro?
CREATE FUNCTION seguridad.ve_nombres() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1
        FROM seguridad.usuario_grupo ug
        JOIN seguridad.permiso_columnas pc ON pc.grupo_id = ug.grupo_id
        WHERE ug.email = seguridad.usuario_actual()
          AND pc.nivel = 'CLARO'
    );
$$;

-- Nombre del cliente segun el permiso: 'Cristian Camilo Rojas' o 'Cristian R.'
CREATE FUNCTION seguridad.nombre_cliente(p_nombre text, p_apellido text) RETURNS text
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT CASE
        WHEN seguridad.ve_nombres() THEN initcap(trim(concat_ws(' ', trim(p_nombre), trim(p_apellido))))
        ELSE nullif(trim(concat_ws(' ',
                 initcap(split_part(trim(p_nombre), ' ', 1)),
                 CASE WHEN coalesce(trim(p_apellido), '') <> '' THEN upper(left(trim(p_apellido), 1)) || '.' END)), '')
    END;
$$;

-- Informes que puede abrir el usuario de la sesion (para armar el menu)
CREATE FUNCTION seguridad.informes_permitidos()
RETURNS TABLE (codigo text, nombre text, ruta text, orden smallint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT DISTINCT i.codigo, i.nombre, i.ruta, i.orden
    FROM seguridad.usuario_grupo ug
    JOIN seguridad.permiso_informe pi ON pi.grupo_id = ug.grupo_id
    JOIN seguridad.informe i          ON i.informe_id = pi.informe_id
    WHERE ug.email = seguridad.usuario_actual()
      AND i.activo
    ORDER BY i.orden, i.nombre;
$$;

-- Registra en auditoria una accion del usuario de la sesion
CREATE FUNCTION seguridad.registrar(p_informe text, p_accion text, p_filtros jsonb DEFAULT NULL) RETURNS void
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    INSERT INTO seguridad.auditoria (email, informe, accion, filtros)
    SELECT coalesce(seguridad.usuario_actual(), '(sin usuario)'), p_informe, p_accion, p_filtros;
$$;

-- Solo app_lector (y el duenio) ejecutan estas funciones
REVOKE EXECUTE ON FUNCTION seguridad.usuario_actual(), seguridad.puede_ver(smallint, smallint),
    seguridad.ve_nombres(), seguridad.nombre_cliente(text, text), seguridad.informes_permitidos(),
    seguridad.registrar(text, text, jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION seguridad.usuario_actual(), seguridad.puede_ver(smallint, smallint),
    seguridad.ve_nombres(), seguridad.nombre_cliente(text, text), seguridad.informes_permitidos(),
    seguridad.registrar(text, text, jsonb) TO app_lector;

-- =============================================================================
-- 4. Datos iniciales
-- =============================================================================
INSERT INTO seguridad.grupo (codigo, nombre) VALUES
    ('ADMIN',     'Administradores'),
    ('GERENCIA',  'Gerencia'),
    ('TRAMITES',  'Trámites'),
    ('COMERCIAL', 'Comercial'),
    ('SOCIOS',    'Socios');

INSERT INTO seguridad.informe (codigo, nombre, ruta, orden) VALUES
    ('ESCRITURACION',  'Pendientes por escriturar', '/escrituracion',  10),
    ('ARBOL_META',     'Árbol de la meta',          '/arbol-meta',     20),
    ('RITMO_TRAMITES', 'Ritmo de trámites',         '/ritmo-tramites', 30),
    ('SOCIOS',         'Informe a socios',          '/socios',         40),
    ('ADMIN_ETL',      'Corridas del ETL',          '/admin/etl',      90);

-- ADMIN: todos los informes, todos los datos, nombres en claro
INSERT INTO seguridad.permiso_informe (grupo_id, informe_id)
SELECT g.grupo_id, i.informe_id FROM seguridad.grupo g CROSS JOIN seguridad.informe i WHERE g.codigo = 'ADMIN';

INSERT INTO seguridad.permiso_datos (grupo_id, proyecto_id, torre_id)
SELECT grupo_id, NULL, NULL FROM seguridad.grupo WHERE codigo = 'ADMIN';

INSERT INTO seguridad.permiso_columnas (grupo_id, nivel)
SELECT grupo_id, 'CLARO' FROM seguridad.grupo WHERE codigo = 'ADMIN';

-- Primer administrador (correo pasado con -v admin_email=...)
INSERT INTO seguridad.usuario (email, nombre) VALUES (lower(:'admin_email'), 'Administrador');
INSERT INTO seguridad.usuario_grupo (email, grupo_id)
SELECT lower(:'admin_email'), grupo_id FROM seguridad.grupo WHERE codigo = 'ADMIN';

INSERT INTO etl.migracion (version, descripcion)
VALUES ('006', 'Ciudad y VIS de proyectos; seguridad: usuarios, grupos, informes, permisos y auditoria');

COMMIT;
