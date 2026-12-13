@echo off
rem ---------------------------------------------------------------
rem  FabLoop CLI wrapper: same as "python tools\cli.py ...".
rem  Keep this file pure ASCII and CRLF: cmd.exe parses batch files
rem  with the OEM code page, so non-ASCII bytes can be misread.
rem  Do not trust a PATH lookup for "python" - the Microsoft Store
rem  alias can hijack it and just open the Store. Probe by executing.
rem ---------------------------------------------------------------
setlocal
cd /d "%~dp0"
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
  echo   [x] No working Python found. See README section 7.
  exit /b 1
)

%PY% "%~dp0tools\cli.py" %*
