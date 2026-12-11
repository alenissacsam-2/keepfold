@echo off
rem Run by the MSI (SYSTEM, deferred) in the install folder: build venv\ from the payload.
setlocal
set "UV_PYTHON_INSTALL_DIR=%~dp0python"
set "UV_CACHE_DIR=%~dp0cache"
set "UV_NO_CONFIG=1"
"%~dp0uv.exe" venv --python 3.14 "%~dp0venv" || exit /b 1
for %%W in ("%~dp0keepfold-*.whl") do set "WHEEL=%%~fW"
"%~dp0uv.exe" pip install --python "%~dp0venv\Scripts\python.exe" -c "%~dp0constraints.txt" "%WHEEL%" || exit /b 1
exit /b 0
