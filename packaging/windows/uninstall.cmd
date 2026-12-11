@echo off
rem Run by the MSI before it removes its files: delete what install.cmd made.
rd /s /q "%~dp0venv" "%~dp0python" "%~dp0cache" 2>nul
exit /b 0
