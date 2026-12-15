-- =============================================================================
-- 00_base_y_roles.sql
-- Crea los roles y la base de datos dw_once.
-- Se ejecuta UNA sola vez, con el superusuario postgres:
--   psql -U postgres -h localhost -f db/init/00_base_y_roles.sql
-- Despues asignar las claves de forma interactiva (no quedan en ningun archivo):
--   \password plataforma_admin
--   \password etl_escritor
--   \password app_lector
-- =============================================================================
\encoding UTF8
\set ON_ERROR_STOP on

-- Roles
--   plataforma_admin: duenio de la base y de los esquemas; corre las migraciones.
--   etl_escritor:     carga los datos (importacion inicial y ETL); no se filtra por RLS.
--   app_lector:       usuario de la app Dash; solo lectura y sujeto a RLS. No es duenio de nada.
CREATE ROLE plataforma_admin LOGIN;
CREATE ROLE etl_escritor     LOGIN BYPASSRLS;
CREATE ROLE app_lector       LOGIN;

-- Base de datos
CREATE DATABASE dw_once
    OWNER plataforma_admin
    ENCODING 'UTF8'
    TEMPLATE template0;

ALTER DATABASE dw_once SET timezone TO 'America/Bogota';

-- Solo nuestros roles pueden conectarse
REVOKE ALL ON DATABASE dw_once FROM PUBLIC;
GRANT CONNECT ON DATABASE dw_once TO etl_escritor, app_lector;
