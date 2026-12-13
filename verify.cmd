@echo off
rem ---------------------------------------------------------------
rem  FabLoop one-click self-check.
rem  Keep this file pure ASCII: cmd.exe parses scripts with the OEM
rem  code page, so non-ASCII comment bytes can be misread as command
rem  separators and get executed. Chinese output comes from the Python
rem  side instead, rendered through chcp 65001.
rem ---------------------------------------------------------------
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo.
echo   FabLoop self-check launcher
echo   ------------------------------------------------------------
echo.

rem There can be several "python" on a machine and most of them lie:
rem   WindowsApps\python.exe  Store placeholder, opens the Store
rem   py.exe default 3.15     binary exists but runs with no output
rem   D:\Python312            the one that actually works
rem So do not trust a PATH lookup; execute each candidate and keep the
rem first one that exits 0.
set "PY="

python -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY=python"

if not defined PY (
  py -3.12 -c "import sys" >nul 2>&1
  if not errorlevel 1 set "PY=py -3.12"
)
if not defined PY (
  py -3 -c "import sys" >nul 2>&1
  if not errorlevel 1 set "PY=py -3"
)
if not defined PY (
  py -c "import sys" >nul 2>&1
  if not errorlevel 1 set "PY=py"
)

if not defined PY (
  echo   [x] No working Python found.
  echo.
  echo   Install Python 3.10+ from https://www.python.org/downloads/
  echo   and tick "Add python.exe to PATH" during setup.
  echo.
  echo   Already installed but still failing? The Microsoft Store alias
  echo   may be hijacking it: Settings ^> Apps ^> Advanced app settings
  echo   ^> App execution aliases ^> turn off python.exe and python3.exe
  echo.
  pause
  exit /b 1
)

echo   Interpreter : %PY%
%PY% -c "import sys;print('  Python ' + sys.version.split()[0] + '  (' + sys.executable + ')')"

rem Missing deps are installed automatically: nobody should have to
rem learn pip in order to run one self-check.
%PY% -c "import pytest, pytest_cov, jinja2" >nul 2>&1
if errorlevel 1 (
  echo.
  echo   First run: installing dependencies, about 1 minute...
  %PY% -m pip install --disable-pip-version-check -q -r "%~dp0requirements.txt"
  if errorlevel 1 (
    echo.
    echo   [x] Dependency install failed. Check the network, then run:
    echo       %PY% -m pip install -r "%~dp0requirements.txt"
    echo.
    pause
    exit /b 1
  )
  echo   Dependencies ready.
)

echo.
%PY% "%~dp0tools\verify_all.py"
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" (
  echo   Some checks FAILED. Screenshot the [FAIL] lines above.
) else (
  echo   ALL PASSED
)
echo.
pause
exit /b %RC%
