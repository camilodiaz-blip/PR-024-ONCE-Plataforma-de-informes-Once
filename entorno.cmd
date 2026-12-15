@echo off
rem Prepara una ventana de cmd para trabajar en el proyecto (fuera de VS Code).
rem Uso: abrir cmd y ejecutar  "G:\...\PR-024-ONCE-Plataforma de informes Once\entorno.cmd"
rem El entorno virtual vive en C: porque G: (Google Drive) es muy lento con miles de archivos.

chcp 65001 > nul
cd /d "%~dp0"

set "UV_PROJECT_ENVIRONMENT=C:\venvs\plataforma-informes"
set "PYTHONPYCACHEPREFIX=C:\venvs\pycache"
set "PYTHONUTF8=1"
set PSQL="C:\Program Files\PostgreSQL\16\bin\psql.exe"
set "PATH=C:\Program Files\PostgreSQL\16\bin;%PATH%"

if not exist "%UV_PROJECT_ENVIRONMENT%\Scripts\python.exe" (
    echo No existe el entorno en %UV_PROJECT_ENVIRONMENT%. Creandolo con uv sync...
    uv sync
)

call "%UV_PROJECT_ENVIRONMENT%\Scripts\activate.bat"
echo Entorno listo: Python en %UV_PROJECT_ENVIRONMENT%, psql en %%PSQL%%
