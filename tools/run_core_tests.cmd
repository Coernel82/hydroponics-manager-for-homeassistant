@echo off
rem Runs the pure core test suite with the core virtualenv (no Home Assistant needed).
setlocal
set "ROOT=%~dp0.."
"%ROOT%\.venv-core\Scripts\python.exe" -B -m pytest "%ROOT%\tests\core" -p no:cacheprovider -W ignore %*
exit /b %ERRORLEVEL%
