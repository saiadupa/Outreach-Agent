@echo off
REM Outreach Agent — global installer for Windows (cmd or PowerShell).
REM
REM Installs Outreach Agent via pipx so the `outreach_agent` command is on your PATH
REM and works from any directory. No venv to activate ever again.
REM
REM Run from this folder:    install.bat

setlocal

echo.
echo === Outreach Agent installer ===
echo.

REM 1. Pick a Python: prefer 3.12, then 3.13, then "python"
set "PY="
for %%V in (3.12 3.13) do (
    if not defined PY (
        py -%%V --version >nul 2>&1
        if not errorlevel 1 set "PY=py -%%V"
    )
)
if not defined PY (
    python --version >nul 2>&1
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    echo [error] Python 3.12+ not found. Install from https://python.org and re-run.
    exit /b 1
)
echo Using Python: %PY%

REM 2. Ensure pipx is available
%PY% -m pipx --version >nul 2>&1
if errorlevel 1 (
    echo Installing pipx for the current user...
    %PY% -m pip install --user --upgrade pipx
    if errorlevel 1 (
        echo [error] pipx install failed.
        exit /b 1
    )
)

REM 3. Make sure pipx's shim directory is on PATH
%PY% -m pipx ensurepath >nul 2>&1

REM 4. Install Outreach Agent in EDITABLE mode so future `git pull` updates
REM    are immediately effective without needing to reinstall.
REM    Sidesteps a pipx-with-UV-venv bug where --force silently keeps
REM    stale .py files in site-packages.
%PY% -m pipx list 2>nul | findstr /I /R /C:"package outreach.agent" >nul
if not errorlevel 1 (
    echo Removing existing Outreach Agent install for a clean replacement...
    %PY% -m pipx uninstall outreach-agent >nul 2>&1
)

echo Installing Outreach Agent via pipx (editable mode)...
%PY% -m pipx install --editable "%~dp0."
if errorlevel 1 (
    echo [error] pipx install of Outreach Agent failed.
    exit /b 1
)

echo.
echo === Done. ===
echo.
echo Open a NEW terminal window, then try:
echo     outreach_agent setup
echo     outreach_agent
echo.
echo If `outreach_agent` still isn't found in a new terminal, your user PATH
echo wasn't updated yet. Run:   %PY% -m pipx ensurepath
echo then close and re-open the terminal.
endlocal
