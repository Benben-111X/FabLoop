@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo.
echo   正在准备自检环境，第一次跑大约需要 1 到 2 分钟……
echo.

rem 光看 where 找到没有不够：这台机器上 py.exe 存在但实际叫不动（静默失败）。
rem 所以要真的执行一次 -c "import sys"，谁活着用谁。
set "PY="
python -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY=python"
if not defined PY (
  py -3 -c "import sys" >nul 2>&1
  if not errorlevel 1 set "PY=py -3"
)
if not defined PY (
  echo   [x] 没有找到可用的 Python。
  echo.
  echo   请到 https://www.python.org/downloads/ 安装 Python 3.10 或更高版本。
  echo   安装第一步务必勾选 "Add python.exe to PATH"，装完再双击本文件。
  echo.
  pause
  exit /b 1
)

%PY% "%~dp0tools\verify_all.py"
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" (
  echo   有检查项没通过，请看上面标着 [FAIL] 的行。
  echo   把那些行连同下面的说明截图发给作者即可。
) else (
  echo   全 部 通 过
)
echo.
pause
exit /b %RC%
