@echo off
setlocal
pushd "%~dp0.."
if not exist ".venv\Scripts\python.exe" (
    echo Install the backend dependencies first. See docs\collab-v1-handoff.md
    pause
    popd
    exit /b 1
)
".venv\Scripts\python.exe" -B "scripts\start_collab_v1.py" %*
if errorlevel 1 pause
popd
endlocal
