@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo 未找到 Python，请先安装 Python 3.10+
  pause
  exit /b 1
)
set "PYTHONPATH=%~dp0"
set PYTHONSAFEPATH=
python -m pip install -r requirements.txt -q
python "%~dp0app.py"
if errorlevel 1 (
  echo.
  echo 启动失败。可把上方红色报错发我。
)
pause
