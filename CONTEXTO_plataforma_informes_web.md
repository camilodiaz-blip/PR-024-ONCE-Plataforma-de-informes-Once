# Contexto: Plataforma web de informes (Once Constructora)

> Documento de arranque para un proyecto **nuevo e independiente**. Sirve como contexto inicial
> (puede copiarse como `CLAUDE.md` / `README.md` del nuevo repositorio).
> Fecha de redacción: 2026-12-11.

## 1. Objetivo

Llevar los informes que hoy se generan como HTML/Excel estáticos (empezando por el **informe de
escrituración / pendientes por escriturar**) a una **plataforma web** donde:

- Los datos viven en **PostgreSQL** (no más CSV ni parquet).
- Los usuarios entran con **SSO de Google Workspace** (dominio de Once).
- Existe **gobernanza**: a cada usuario/grupo se le da acceso a **informes específicos** y, dentro
  de cada informe, solo a **ciertos datos** (proyecto / torre), con datos personales enmascarados
  según su rol.
- Los ETL corren de forma programada y su estado es visible.

## 2. Regla principal: NO afectar el proyecto actual

El proyecto existente sigue operando tal cual mientras la plataforma se construye y valida:

- **Proyecto actual (solo referencia, NO modificar):**
  `G:\Unidades compartidas\SPGC TI\8. Proyectos\PR-002-ONCE-Informe Pendientes Escriturar`
- No editar archivos de ese repositorio, no escribir en su carpeta `data/`, no cambiar su `.venv`,
  no hacer commits en él.
- Si se necesita su código o sus datos: **leer y copiar** al nuevo proyecto (o leer los parquet/CSV
  solo en modo lectura durante la migración inicial).
- Ambos sistemas corren **en paralelo** hasta que las cifras de la plataforma cuadren con el
  informe actual (comparar los KPIs de varios cortes antes de apagar el flujo viejo).
- El nuevo repositorio **no debe vivir en G: (Google Drive para escritorio)**: el acceso a archivos
  allí es muy lento (en el proyecto actual cargar `cacert.pem` desde G: tardaba ~38 s por conexión).
  Usar disco local + remoto git.

## 3. Decisiones ya tomadas

| Tema | Decisión |
|---|---|
| Front de informes | **Flask + Dash** en un solo proceso (gunicorn). Nada de Django. Lo más liviano posible. |
| Componentes UI | Dash Pages (multipágina) + `dash-mantine-components` o `dash-bootstrap-components` |
| Gráficas | Plotly (`plotly.graph_objects`), reutilizando la lógica del proyecto actual |
| Autenticación | OIDC con Google Workspace (Authlib en Flask). Sin contraseñas propias |
| Autorización | Tablas `seguridad.*` en Postgres + **Row-Level Security** (RLS) |
| Base de datos | PostgreSQL 17 en contenedor, volumen persistente en disco de la instancia |
| Orquestación ETL | **Cron dentro del contenedor (supercronic)** + tabla `etl.corridas` visible en una página admin de Dash. Airflow descartado por pesado. Prefect como opción futura si crecen los flujos |
| Proxy / HTTPS | Caddy (Let's Encrypt automático) |
| Infraestructura | **AWS Lightsail**, una instancia Ubuntu con Docker Compose (2 GB RAM de inicio) |

## 4. Arquitectura

```
Lightsail (Ubuntu + Docker Compose)   firewall: 80/443 abiertos, 22 restringido a IP de oficina
│
├─ caddy      :80/:443 → HTTPS → proxy a dash:8050
├─ dash       gunicorn + Flask (login, permisos, admin) + Dash (páginas de informes)
│             usuario BD: app_lector (solo SELECT en mart.*, sujeto a RLS)
├─ etl        scripts Python de cargue + supercronic   (sin puertos expuestos)
│             usuario BD: etl_escritor
├─ postgres   sin puertos expuestos, volumen pgdata
└─ backup     pg_dump diario → S3 / Lightsail Object Storage (retención 30 días)
              + snapshots automáticos de Lightsail
```

### Estructura sugerida del repositorio

```
plataforma-informes/
├─ docker-compose.yml
├─ Caddyfile
├─ .env.example            # nunca subir .env real
├─ db/
│  ├─ init/                # 00_roles.sql, 01_esquemas.sql, 02_seguridad.sql, 03_rls.sql
│  └─ migraciones/
├─ comun/                  # paquete compartido: conexión BD, config, utilidades
├─ etl/
│  ├─ Dockerfile
│  ├─ crontab
│  └─ pipelines/escrituracion/   # pasos portados del proyecto actual
└─ app/
   ├─ Dockerfile
   ├─ servidor.py          # Flask: login, before_request, admin
   ├─ app.py               # Dash: layout base, menú según permisos
   └─ pages/               # un archivo por informe
```

## 5. Modelo de datos (esquemas de Postgres)

| Esquema | Contenido |
|---|---|
| `raw` | Respuestas de las APIs tal cual (`jsonb`) + fecha de cargue |
| `staging` | Datos limpios y tipados |
| `core` | Entidades: clientes, unidades, ventas, pagos, tareas/trámites, estado de cuentas |
| `historico` | Fotos por corte: una tabla con columna `fecha_corte` (reemplaza los `clientes_detallado_YYYYMMDD.parquet`) |
| `referencia` | Listas mantenidas a mano: desistidos, causales que pasan a 2027, cortes de comité, listas de legalización/avalúo manual, unidades meta |
| `mart` | Vistas/tablas que consume cada informe: el **contrato** entre ETL y app |
| `seguridad` | Usuarios, grupos, informes, permisos, auditoría |
| `etl` | `corridas` y `corridas_pasos` (inicio, fin, estado, error, filas) |

La lógica de negocio (categorías de trámite, árbol de comité, motivo pendiente, KPIs) se mueve al
ETL o a SQL en `mart`. **La app solo consulta y pinta.**

### Gobernanza

```
seguridad.usuario(email, nombre, activo)
seguridad.grupo(nombre)                             -- Gerencia, Trámites, Comercial, Admin...
seguridad.usuario_grupo(email, grupo)
seguridad.informe(codigo, nombre, ruta)             -- escrituracion, arbol_meta, conversaciones...
seguridad.permiso_informe(grupo, informe)           -- ¿puede abrirlo? (arma el menú)
seguridad.permiso_datos(grupo, proyecto, torre)     -- ¿qué filas ve? (torre NULL = todas)
seguridad.permiso_columnas(grupo, nivel)            -- datos personales en claro o enmascarados
seguridad.auditoria(email, informe, filtros, ts)
```

- RLS: la app ejecuta `SET app.usuario = '<email>'` por conexión/transacción; las políticas filtran
  por `permiso_datos`. `app_lector` **no** es dueño de las tablas ni tiene `BYPASSRLS`.
- Cédula, teléfono y correo enmascarados por defecto (política de protección de datos personales de
  Once, aplicar siempre).
- Las descargas a Excel también respetan permisos y quedan en auditoría.

## 6. Insumos del proyecto actual (para portar)

### Pipeline vigente (`src/main.py` del proyecto actual)

1. `1_cargue_clientes_raw.py`: ventas/clientes por proyecto (SmartHome `getSales`)
2. `2_cargue_clientes_staging.py`
3. `3_cargue_pagos_raw.py`: todos los pagos en una sola llamada (`GetPaymentsRecords`)
4. `4_no_escriturados__tareas_raw.py`: tareas/trámites, una llamada por cliente
5. `5_no_escriturados_staging.py`: consolidado `clientes_detallado`
6. `cargue_estado_cuentas_raw.py`: estado de cuentas desde Google Drive (cuenta de servicio)
7. `actualizar_unidades_atadas.py` y `actualizar_unidades_atadas_fiducia.py`
8. `6_dashboard.py`: genera el HTML con Plotly (~2.200 líneas: KPIs, funnel, categorías de trámite, árbol de comité, filtro por torre)
9. `publicar_informe_drive.py`: sube a Drive (deja de ser necesario en la plataforma)

Fuera del pipeline principal: circuito de conversaciones (`cargue_conversaciones_*`,
`analisis_conversaciones.py`, `dashboard_conversaciones.py`), árbol de meta (`arbol_meta_2026_v4.py`),
análisis de ritmo de subsidio, generación de PPT.

### Proyectos que cubre hoy

Azul Club Residencial Celeste, Azul Club Residencial Turquesa, Candil, Cristales, Las Mañanitas
Apartamentos VIS, Las Mañanitas Casas, VERDELIMA, Verdeoliva, Verdepino, Verdevivo.

### Lecciones aprendidas de la API de SmartHome (conservar en el ETL nuevo)

- Concurrencia moderada: 8 workers en lotes grandes y 3 en ráfagas cortas, con 0,4 s entre
  lanzamientos. Con más, el servidor corta conexiones.
- `getSales` / `GetPaymentsRecords` pueden tardar más de 37 s en empezar a responder: timeout
  `(15, 300)` para descargas grandes y 30 s para el resto.
- Reintentar los proyectos fallidos uno por uno tras 20 s (2 reintentos).
- Si faltan tareas de muchos clientes, **detener** y no publicar (el informe saldría mal).
- Control de calidad antes de publicar: no publicar si la foto del día cae mucho frente al corte
  anterior.
- Año objetivo de escrituración parametrizable (`ANIO_OBJETIVO_ESCRITURA`, hoy 2026).
- Zona horaria `America/Bogota` en los contenedores.

### Migración inicial de datos

- Cargar a `historico` todos los `data/historico/clientes_detallado_*.parquet` (desde 2026-07-24).
- Cargar los CSV de `data/referencia/` a `referencia.*`.
- Cargar los KPIs históricos (`data/historico/kpis_*.csv`, `indicadores_por_proyecto.csv`).
- Solo lectura sobre los archivos originales; trabajar sobre copias.

## 7. Fases

1. **Fase 0, infraestructura y datos:** compose con postgres + etl; esquemas; migración de históricos y
   referencia; el ETL escribe en Postgres. Validar contra el informe actual.
2. **Fase 1, portal:** Flask + Dash con SSO, `seguridad.*`, RLS, Caddy con HTTPS. Primer informe:
   escrituración.
3. **Fase 2:** árbol de meta, conversaciones, ritmo de subsidio. Página admin de corridas ETL.
4. **Fase 3 (opcional):** formularios para editar las listas de `referencia` desde la app, con
   auditoría.

## 8. Preguntas abiertas

- ¿Habrá usuarios externos (fiduciaria, bancos) o solo cuentas del dominio de Once?
- Número de usuarios esperado y frecuencia de cortes (¿semanal como hoy o más frecuente?).
- Dominio/subdominio para la plataforma.
- ¿Se mantiene la exportación a Excel/PPT y para qué roles?
- Dónde quedan los secretos (`.env` en el servidor vs. un gestor de secretos).

## 9. Convenciones

- Idioma del código, comentarios y documentación: español.
- Commits y PR sin líneas de atribución a Claude.
- Nunca subir `.env`, tokens de SmartHome/Sinco, credenciales de Google ni volcados con datos de
  clientes al repositorio.
- Toda salida con datos de clientes sigue la política de protección de datos personales de Once.
