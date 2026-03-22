@echo off
set PYTHONIOENCODING=utf-8
set PYEXE=%~dp0..\python_path.txt

:: Use python from PATH, fallback to py launcher
where python >nul 2>&1
if %errorlevel% == 0 (
    python -m pip install -q -r "%~dp0requirements.txt"
    python -u "%~dp0scripts\run_re.py"
) else (
    py -m pip install -q -r "%~dp0requirements.txt"
    py -u "%~dp0scripts\run_re.py"
)
