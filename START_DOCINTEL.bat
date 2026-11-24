@echo off
setlocal
cd /d "%~dp0"
title DocIntel AI - Local Workspace
where node >nul 2>&1 || (echo Install Node.js 22 LTS. & goto fail)
where npm >nul 2>&1 || (echo npm is missing. & goto fail)
rem Do not inherit Python configuration from an incompatible activated environment.
set "PYTHONHOME="
set "PYTHONPATH="
set "VIRTUAL_ENV="
call :ensure_venv
if errorlevel 1 goto fail
if /i not "%~1"=="--test" if /i not "%~1"=="--audit" if not exist .env (
  copy /y .env.example .env >nul || goto fail
  echo A private .env file was created. Configure your Groq key and cloud consent there.
  echo Close Notepad after saving. Leave the cloud disabled for local-only usage. 
  start /wait notepad.exe .env
)
.venv\Scripts\python.exe -m pip install -r backend\requirements.txt || goto fail
pushd frontend
if exist package-lock.json (
  call npm ci --ignore-scripts --no-audit --no-fund
) else (
  call npm install --ignore-scripts --no-audit --no-fund
)
if errorlevel 1 (popd & goto fail)
call npm run build
if errorlevel 1 (popd & goto fail)
popd
if /i "%~1"=="--audit" (
  .venv\Scripts\python.exe -m pip install pip-audit || goto fail
  .venv\Scripts\python.exe scripts\audit_release.py || goto fail
  exit /b 0
)
if /i "%~1"=="--test" (
  pushd backend
  ..\.venv\Scripts\python.exe -m pytest -q
  if errorlevel 1 (popd & goto fail)
  popd
  echo Automated checks passed.
  exit /b 0
)
echo Starting one local server for both UI and API. Ctrl+C stops it.
.venv\Scripts\python.exe scripts\run_local.py
if errorlevel 1 goto fail
exit /b 0
:ensure_venv
rem Reuse a working supported environment even if the system defaults to 3.14.
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -I -c "import sys; sys.exit(0 if sys.version_info[:2] in ((3,11),(3,12)) and sys.prefix != sys.base_prefix else 1)" >nul 2>&1
  if not errorlevel 1 (
    echo Compatible virtual environment found.
    exit /b 0
  )
)
call :find_python
if defined PY_EXE goto create_venv
where winget.exe >nul 2>&1
if errorlevel 1 (
  echo Python 3.11 or 3.12 is required. Windows Package Manager is unavailable.
  echo Install Python 3.12 from https://www.python.org/downloads/windows/ and rerun this file.
  exit /b 1
)
echo A compatible Python interpreter was not found. Python 3.14 will be kept.
choice /C YN /N /M "Install Python 3.12 alongside your existing Python using winget? [Y/N] "
if errorlevel 2 exit /b 1
if not errorlevel 1 exit /b 1
winget.exe install --id Python.Python.3.12 --exact --source winget --scope user --accept-package-agreements --accept-source-agreements --disable-interactivity
rem The installer may update PATH only for future terminals; check known paths too.
call :find_python
if not defined PY_EXE (
  echo Python 3.12 could not be located. Close this terminal, restart VS Code and run again.
  echo If installation failed, install Python 3.12 from python.org before retrying.
  exit /b 1
)
:create_venv
rem Keep the old environment intact; never remove data or overwrite unknown folders.
if exist ".venv" (
  if not exist ".venv\pyvenv.cfg" (
    echo The .venv path is not a recognized Python environment. Rename it manually and retry.
    exit /b 1
  )
  call :backup_venv
  if errorlevel 1 exit /b 1
)
echo Creating supported Python virtual environment...
"%PY_EXE%" %PY_ARG% -I -m venv .venv
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -I -c "import sys; sys.exit(0 if sys.version_info[:2] in ((3,11),(3,12)) and sys.prefix != sys.base_prefix else 1)"
if errorlevel 1 exit /b 1
exit /b 0
:backup_venv
set "VENV_BACKUP=.venv-incompatible-%RANDOM%-%RANDOM%"
if exist "%VENV_BACKUP%" goto backup_venv
ren ".venv" "%VENV_BACKUP%"
if errorlevel 1 (
  echo Could not move the old virtual environment. Stop running Python processes and retry.
  exit /b 1
)
echo Previous virtual environment retained as %VENV_BACKUP%.
exit /b 0
:find_python
set "PY_EXE="
set "PY_ARG="
call :try_python py.exe -3.12
call :try_python "%LocalAppData%\Programs\Python\Python312\python.exe"
call :try_python "%ProgramFiles%\Python312\python.exe"
call :try_python py.exe -3.11
call :try_python "%LocalAppData%\Programs\Python\Python311\python.exe"
call :try_python "%ProgramFiles%\Python311\python.exe"
call :try_python python.exe
exit /b 0
:try_python
if defined PY_EXE exit /b 0
"%~1" %~2 -I -c "import sys; sys.exit(0 if sys.version_info[:2] in ((3,11),(3,12)) and sys.prefix == sys.base_prefix else 1)" >nul 2>&1
if errorlevel 1 exit /b 0
set "PY_EXE=%~1"
set "PY_ARG=%~2"
exit /b 0
:fail
echo Setup or startup failed. Review the message above. Existing data is not deleted.
pause
exit /b 1
