-- =============================================================================
-- 003_catalogos_iniciales.sql
-- Valores iniciales de dimensiones pequenias y catalogos. Sin datos de clientes.
-- Ejecutar con plataforma_admin:
--   psql -U plataforma_admin -h localhost -d dw_once -f db/migraciones/003_catalogos_iniciales.sql
--
-- Origen de cada bloque:
--   proyectos y alias   -> PROYECTOS y CIUDAD_PROYECTO de PR-15 src/comun.py, nombres reales de
--                          SmartHome, proyeccion, obra, mercado y Sinco
--   entidades           -> CAJAS y BANCOS de PR-002 src/analisis_ritmo_subsidio.py (incluye las de
--                          ENTIDADES_PASAN de arbol_meta_2026_v3.py)
--   tipos de evento     -> REGLAS_CLASIFICACION de PR-002 src/analisis_conversaciones.py
--
-- No se cargan aqui (los llena la importacion o el ETL a partir de los datos):
--   dim_etapa, dim_torre, dim_unidad, dim_asesor, dim_cliente, cat_etapa_venta
-- =============================================================================
\encoding UTF8
\set ON_ERROR_STOP on

BEGIN;

-- -----------------------------------------------------------------------------
-- Ciudades
-- -----------------------------------------------------------------------------
INSERT INTO core.dim_ciudad (nombre) VALUES ('MADRID'), ('ZIPAQUIRA');

-- -----------------------------------------------------------------------------
-- Proyectos (los 10 que cubren hoy los informes)
-- ciudad y es_vis: solo se llenan los confirmados en comun.py (estudio de mercado VIS de Madrid
-- y Zipaquira); el resto queda NULL hasta confirmarlo con el negocio.
-- -----------------------------------------------------------------------------
INSERT INTO core.dim_proyecto (codigo, nombre, ciudad_id, es_vis, codigo_smarthome)
SELECT p.codigo, p.nombre, c.ciudad_id, p.es_vis, p.codigo_smarthome
FROM (VALUES
    ('VERDEVIVO',             'Verdevivo',                       'MADRID',    true, '1003'),
    ('VERDEOLIVA',            'Verdeoliva',                      'MADRID',    true, '1005'),
    ('VERDELIMA',             'Verdelima',                       'MADRID',    true, '1007'),
    ('VERDEPINO',             'Verdepino',                       'MADRID',    true, '772bf3df'),
    ('TERRABLANCA_CRISTALES', 'Terrablanca Cristales',           'ZIPAQUIRA', true, '93123aea'),
    ('TERRABLANCA_CANDIL',    'Terrablanca Candil',              'ZIPAQUIRA', true, 'd8606278'),
    ('TURQUESA',              'Azul Club Residencial Turquesa',  NULL,        NULL, '1002'),
    ('CELESTE',               'Azul Club Residencial Celeste',   NULL,        NULL, '1001'),
    ('MANANITAS_CASAS',       'Las Mañanitas Casas',             NULL,        NULL, '22653ed1'),
    ('MANANITAS_APTOS_VIS',   'Las Mañanitas Apartamentos VIS',  NULL,        NULL, '1006')
) AS p (codigo, nombre, ciudad, es_vis, codigo_smarthome)
LEFT JOIN core.dim_ciudad c ON c.nombre = p.ciudad;

-- -----------------------------------------------------------------------------
-- Alias por fuente. Normalizados: MAYUSCULAS, un solo espacio, sin sufijo ' TORRE n' (SmartHome)
-- y sin codigo de centro de costo ni etapa (Sinco: 'POM.006 VERDE OLIVA ETAPA 3' -> 'VERDE OLIVA').
-- Regla para el ETL: buscar (fuente, alias); si no esta, buscar el alias en cualquier fuente.
-- -----------------------------------------------------------------------------
INSERT INTO core.proyecto_alias (fuente, alias, proyecto_id)
SELECT a.fuente, a.alias, p.proyecto_id
FROM (VALUES
    -- SmartHome (getSales, getProjectSummary, desistimientos)
    ('smarthome',  'VERDEVIVO',                       'VERDEVIVO'),
    ('smarthome',  'VERDEOLIVA',                      'VERDEOLIVA'),
    ('smarthome',  'VERDELIMA',                       'VERDELIMA'),
    ('smarthome',  'VERDEPINO',                       'VERDEPINO'),
    ('smarthome',  'CRISTALES',                       'TERRABLANCA_CRISTALES'),
    ('smarthome',  'CANDIL',                          'TERRABLANCA_CANDIL'),
    ('smarthome',  'AZUL CLUB RESIDENCIAL TURQUESA',  'TURQUESA'),
    ('smarthome',  'AZUL CLUB RESIDENCIAL CELESTE',   'CELESTE'),
    ('smarthome',  'LAS MAÑANITAS CASAS',             'MANANITAS_CASAS'),
    ('smarthome',  'LAS MAÑANITAS APARTAMENTOS VIS',  'MANANITAS_APTOS_VIS'),
    ('smarthome',  'LAS MAÑANITAS APARTAMENTOS',      'MANANITAS_APTOS_VIS'),
    -- Proyeccion de ventas y escrituracion, metas, pronostico (archivos de PR-15)
    ('proyeccion', 'VERDEVIVO',                       'VERDEVIVO'),
    ('proyeccion', 'VERDEOLIVA',                      'VERDEOLIVA'),
    ('proyeccion', 'VERDELIMA',                       'VERDELIMA'),
    ('proyeccion', 'VERDEPINO',                       'VERDEPINO'),
    ('proyeccion', 'TERRABLANCA CRISTALES',           'TERRABLANCA_CRISTALES'),
    ('proyeccion', 'TERRABLANCA CANDIL',              'TERRABLANCA_CANDIL'),
    ('proyeccion', 'TURQUESA',                        'TURQUESA'),
    ('proyeccion', 'CELESTE',                         'CELESTE'),
    ('proyeccion', 'LAS MAÑANITAS CASAS',             'MANANITAS_CASAS'),
    ('proyeccion', 'LAS MAÑANITAS APARTAMENTOS VIS',  'MANANITAS_APTOS_VIS'),
    -- Programacion de obra (BD Programacion Obra.xlsx)
    ('obra',       'VERDE VIVO',                      'VERDEVIVO'),
    ('obra',       'VERDE OLIVA',                     'VERDEOLIVA'),
    ('obra',       'VERDE LIMA',                      'VERDELIMA'),
    ('obra',       'VERDE PINO',                      'VERDEPINO'),
    ('obra',       'CANDILES',                        'TERRABLANCA_CANDIL'),
    ('obra',       'TURQUESA',                        'TURQUESA'),
    ('obra',       'AZUL TURQUESA',                   'TURQUESA'),
    ('obra',       'CELESTE',                         'CELESTE'),
    ('obra',       'AZUL CELESTE',                    'CELESTE'),
    ('obra',       'MAÑANITAS CASAS',                 'MANANITAS_CASAS'),
    -- Estudio de mercado
    ('mercado',    'VERDEVIVO',                       'VERDEVIVO'),
    ('mercado',    'VERDEOLIVA',                      'VERDEOLIVA'),
    ('mercado',    'VERDELIMA',                       'VERDELIMA'),
    ('mercado',    'VERDEPINO',                       'VERDEPINO'),
    ('mercado',    'TERRABLANCA CRISTALES',           'TERRABLANCA_CRISTALES'),
    ('mercado',    'TERRABLANCA CANDIL',              'TERRABLANCA_CANDIL'),
    -- Centros de costo de Sinco
    ('sinco',      'VERDE VIVO',                      'VERDEVIVO'),
    ('sinco',      'VERDE OLIVA',                     'VERDEOLIVA'),
    ('sinco',      'VERDE LIMA',                      'VERDELIMA'),
    ('sinco',      'VERDE PINO',                      'VERDEPINO'),
    ('sinco',      'TERRABLANCA CRISTALES',           'TERRABLANCA_CRISTALES'),
    ('sinco',      'TERRABLANCA CANDIL',              'TERRABLANCA_CANDIL'),
    ('sinco',      'AZUL TURQUESA',                   'TURQUESA'),
    ('sinco',      'AZUL CELESTE',                    'CELESTE'),
    ('sinco',      'AZUL CLUB RESIDENCIAL CELESTE',   'CELESTE'),
    ('sinco',      'LAS MAÑANITAS CASAS',             'MANANITAS_CASAS'),
    ('sinco',      'LAS MAÑANITAS APARTAMENTOS',      'MANANITAS_APTOS_VIS')
) AS a (fuente, alias, codigo)
JOIN core.dim_proyecto p ON p.codigo = a.codigo;

-- -----------------------------------------------------------------------------
-- Entidades financieras. Los patrones se evaluan sin distinguir mayusculas, por orden:
-- primero las cajas (subsidio), luego los bancos y al final fondos/cooperativas.
-- -----------------------------------------------------------------------------
INSERT INTO core.dim_entidad (tipo, nombre, patron, orden) VALUES
    ('CAJA_COMPENSACION', 'COMPENSAR',                                 'COMPENSAR',   10),
    ('CAJA_COMPENSACION', 'COLSUBSIDIO',                               'COLSUBSIDIO', 20),
    ('CAJA_COMPENSACION', 'CAFAM',                                     'CAFAM',       30),
    ('CAJA_COMPENSACION', 'COMFACUNDI',                                'COMFACUNDI',  40),
    ('CAJA_COMPENSACION', 'COMFENALCO',                                'COMFENALCO',  50),
    ('CAJA_COMPENSACION', 'COMFANDI',                                  'COMFANDI',    60),
    ('CAJA_COMPENSACION', 'CAJAMAG',                                   'CAJAMAG',     70),
    ('CAJA_COMPENSACION', 'COMFAMILIAR',                               'COMFAMILIAR', 80),
    ('CAJA_COMPENSACION', 'CPVM (Caja Promotora de Vivienda Militar)', 'CPVM',        90),
    ('BANCO', 'FNA',                             '(?<![A-Z])FNA(?![A-Z])|FONDO\s*NACIONAL', 110),
    ('BANCO', 'Banco Agrario',                   'AGRARIO',                               120),
    ('BANCO', 'Davivienda',                      'DAVIVIENDA',                            130),
    ('BANCO', 'Bancolombia',                     'BANCOLOMBIA',                           140),
    ('BANCO', 'BBVA',                            'BBVA',                                  150),
    ('BANCO', 'Banco de Bogotá',                 'BOGOT',                                 160),
    ('BANCO', 'Banco Caja Social',               'CAJA\s*SOCIAL|BCSC',                    170),
    ('BANCO', 'Davibank (Scotiabank Colpatria)', 'COLPATRIA|SCOTIA|DAVIBANK',             180),
    ('BANCO', 'AV Villas',                       'VILLAS',                                190),
    ('BANCO', 'Banco Popular',                   'POPULAR',                               200),
    ('BANCO', 'Banco de Occidente',              'OCCIDENTE',                             210),
    ('BANCO', 'Itaú',                            'ITA[UÚ]',                               220),
    ('BANCO', 'Finandina',                       'FINANDINA',                             230),
    ('BANCO', 'Credifamilia',                    'CREDIFAMILIA',                          240),
    ('FONDO', 'Fondo de empleados / cooperativa',
     'FONDO\s*DE\s*EMPLEADOS|FONDO\s*EMPLEADOS|FONDO\s*DE\s*PROFESORES|COOPERATIVA|COOTRA|FEDEF', 900);

-- -----------------------------------------------------------------------------
-- Tramites, estados y categorias
-- -----------------------------------------------------------------------------
INSERT INTO core.cat_tramite (codigo, nombre) VALUES
    ('SUBSIDIO', 'Subsidio'),
    ('CREDITO',  'Crédito');

INSERT INTO core.cat_estado_tramite (codigo, nombre, orden) VALUES
    ('RADICADO', 'Radicado', 1),
    ('APROBADO', 'Aprobado', 2),
    ('NEGADO',   'Negado',   3);

-- Matriz credito x subsidio de 6_dashboard.py (MATRIZ_CATEGORIA)
INSERT INTO core.cat_categoria_tramite (nombre, orden) VALUES
    ('Sin Radicados',   1),
    ('Pdt un Radicado', 2),
    ('Radicados',       3),
    ('Listo',           4);

-- -----------------------------------------------------------------------------
-- Conceptos de los planes mensuales
-- -----------------------------------------------------------------------------
INSERT INTO core.cat_concepto_plan (codigo, nombre) VALUES
    ('PRESUPUESTO_VENTAS',      'Presupuesto de ventas (unidades a vender)'),
    ('PRESUPUESTO_ESCRITURAS',  'Presupuesto de escrituración (unidades a escriturar)'),
    ('PRONOSTICO_VENTAS',       'Pronóstico de ventas'),
    ('AJUSTE_PROYECCION_VENTAS','Ajuste a la proyección de ventas'),
    ('META_VENTAS',             'Meta anual de ventas'),
    ('FACTIBILIDAD_VENTAS',     'Ventas por mes según la factibilidad'),
    ('COSTO_PLANEADO',          'Costo directo planeado (programación de obra)');

-- -----------------------------------------------------------------------------
-- Reglas de clasificacion de eventos de la bitacora (conversaciones).
-- Se evaluan sobre el texto en minusculas y sin tildes, por orden: gana la primera que coincide.
-- 'LLAMADA' y 'CARGUE_INTEGRACION' tienen dos reglas cada uno (igual que hoy).
-- -----------------------------------------------------------------------------
INSERT INTO core.cat_tipo_evento (orden, codigo, canal, naturaleza, direccion, patron) VALUES
    -- Bloque A: interacciones con el cliente
    ( 10, 'LLAMADA',               'TELEFONO',   'INTERACCION', NULL,       '^llamada (?:realizada|recibida):'),
    ( 20, 'WHATSAPP_SALIENTE',     'WHATSAPP',   'INTERACCION', 'SALIENTE', 'se ha enviado por whatsapp|se envia plantilla de whatsapp|se envio plantilla de whatsapp|plantilla de whatsapp'),
    ( 30, 'WHATSAPP_ENTRANTE',     'WHATSAPP',   'INTERACCION', 'ENTRANTE', 'nuevo mensaje por whatsapp|solicitado contacto via whatsapp'),
    ( 40, 'CORREO_APERTURA',       'CORREO',     'INTERACCION', 'ENTRANTE', 'se ha abierto el correo'),
    ( 50, 'CORREO_SALIENTE',       'CORREO',     'INTERACCION', 'SALIENTE', 'se (?:ha )?envi(?:o|a|ado) (?:un )?correo|envio de correo|correo de bienvenida|envio informacion - via mail|se genero envio de cotizacion|activacion - envio correo|se envia correo'),
    ( 60, 'LEAD_BOT',              'CHAT_BOT',   'INTERACCION', 'ENTRANTE', 'desde el bot|contacto bot|marcado la opcion "contacto con asesor"'),
    ( 70, 'REGISTRO_PROSPECTO',    'MIXTO',      'INTERACCION', 'ENTRANTE', '^nuevo registro|se agrega el cliente al sistema|registro por importacion|cliente asignado desde modulo|se asigna lead'),
    ( 80, 'CITA_AGENDADA',         'MIXTO',      'INTERACCION', 'SALIENTE', 'cita agendada|cita programada|visita programada|agendo cita|se ha programado una visita|visita presencial programada|visita virtual programada|llamada programada|peticion de llamada|visita pendiente|llamada confirmacion de cita|whatsapp confirmacion cita'),
    ( 90, 'CITA_NO_ASISTIDA',      'PRESENCIAL', 'INTERACCION', NULL,       'no asistio a cita'),
    (100, 'VISITA',                'PRESENCIAL', 'INTERACCION', 'ENTRANTE', 'visita sala de negocios|visito sala|visito la sala|atendido en sala|visita atendida|cita - presencia|oficina metropolis|visitara la sala'),
    (110, 'COTIZACION',            'MIXTO',      'INTERACCION', 'SALIENTE', 'cotizacion realizada|cliente cotiza|se ha generado el documento de cotizacion|documento de cotizacion'),
    (120, 'LLAMADA_SIN_CONTACTO',  'TELEFONO',   'INTERACCION', 'SALIENTE', 'no contesto'),
    (130, 'LLAMADA',               'TELEFONO',   'INTERACCION', NULL,       'llamada realizada|llamada recibida|nueva llamada|llamada seguimiento|seguimiento - llamada|llamada/whatsapp|call center'),
    (140, 'SEGUIMIENTO_COMERCIAL', 'MIXTO',      'INTERACCION', 'SALIENTE', 'informacion general|se amplio informacion|muy interesado|cliente retoma|seguimiento cliente digital|volver a llamar|contactar al cliente|whatsapp saludo|whatsapp seguimiento|whatsapp despedida'),
    (150, 'DESCARTE',              'MIXTO',      'INTERACCION', NULL,       'no esta interesado|no interesado|dato errado|dar de baja|no tiene cierre financiero'),
    -- Bloque B: back-office
    (160, 'PLAN_DE_PAGOS',         'SISTEMA', 'GESTION_SISTEMA', NULL, 'plan de pagos|plan de pago|reasignado todos los pagos'),
    (170, 'DOCUMENTO_GENERADO',    'SISTEMA', 'GESTION_SISTEMA', NULL, 'se ha generado el documento|ha sido guardado|documento de reasignacion'),
    (180, 'TRAMITE',               'SISTEMA', 'GESTION_SISTEMA', NULL, 'estado de tramites|comentario estado de tramites|los tramites han sido aprobados|legalizacion|escrituracion'),
    (190, 'ACTUALIZACION_DATOS',   'SISTEMA', 'GESTION_SISTEMA', NULL, 'se ha actualizado la informacion|se ha actualizado el detalle|actualizacion automatica|se ha actualizado el prospecto|se ha actualizado el usuario|se ha actualizado el score'),
    (200, 'CARGUE_INTEGRACION',    'SISTEMA', 'GESTION_SISTEMA', NULL, 'cargue automatico|via inte|salesmanago|portal de c|acceso web al portal|paso a paso de portal'),
    (210, 'ESTADO_INMUEBLE',       'SISTEMA', 'GESTION_SISTEMA', NULL, 'estado del inmueble|ha sido liberada|precio ofertado|adicional|se ha cambiado del modulo|la venta ha sido aprobada|reservad|separad'),
    (220, 'REASIGNACION_ASESOR',   'SISTEMA', 'GESTION_SISTEMA', NULL, 'ha sido reasignado|reasignad'),
    (230, 'PAGO_REGISTRADO',       'SISTEMA', 'GESTION_SISTEMA', NULL, '^pago |recibo de caja|se ha registrado el pago|abono'),
    (240, 'CAMBIO_PROYECTO',       'SISTEMA', 'GESTION_SISTEMA', NULL, 'se ha cambiado al proyecto|cambio de proyecto|cambiado automaticamente el usuario'),
    (250, 'NEGOCIACION',           'SISTEMA', 'GESTION_SISTEMA', NULL, 'segundo comprador|la venta ha sido|negociacion|comprador'),
    (260, 'CONSENTIMIENTO',        'SISTEMA', 'GESTION_SISTEMA', NULL, 'habeas ?data|autoriza tratamiento'),
    (270, 'CARGUE_INTEGRACION',    'SISTEMA', 'GESTION_SISTEMA', NULL, 'lahaus|automatizacion|lead processed|sala de venta qr'),
    (280, 'DOCUMENTO_CARGADO',     'SISTEMA', 'GESTION_SISTEMA', NULL, 'se cargo el archivo'),
    (290, 'PREAVISO_MORA',         'SISTEMA', 'GESTION_SISTEMA', NULL, 'preaviso por mora'),
    (300, 'DESISTIMIENTO',         'SISTEMA', 'GESTION_SISTEMA', NULL, 'desistimiento unilateral');

INSERT INTO etl.migracion (version, descripcion)
VALUES ('003', 'Catalogos iniciales: proyectos, alias, entidades, tramites, conceptos y tipos de evento');

COMMIT;
