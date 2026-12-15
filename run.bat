@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
python -c "import sys;sys.exit(sys.version_info < (3,11))"
if errorlevel 1 (
  echo Please install Python 3.11 or newer and add it to PATH.
  pause
  exit /b 1
)
python -m stzb_auto %*
if errorlevel 1 (
  echo python -m stzb_auto doctor
  pause
  exit /b 1
)
exit /b 0
