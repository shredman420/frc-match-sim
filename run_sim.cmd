@echo off
REM One-command launcher for FRC 3v3 Match Sim (works in PowerShell & CMD without ExecutionPolicy issues)
REM Examples:
REM   .\run_sim.cmd                       -> Local kickoff baseline
REM   .\run_sim.cmd --from-sheet          -> Pull Sim_Config from Google Sheet, run, write back
REM   .\run_sim.cmd --mode quals_rp       -> Rank levers for Qualification Ranking Points
REM   .\run_sim.cmd --mode elims_win      -> Rank levers for Playoff/Elimination Match Wins
REM   .\run_sim.cmd --watch               -> Poll Sim_Config and auto-run on REQUESTED

setlocal
set "REPO_DIR=%~dp0"
set "VENV_PY=%REPO_DIR%.venv\Scripts\python.exe"

if not exist "%VENV_PY%" (
    echo ERROR: Local .venv not found at %VENV_PY%
    exit /b 1
)

if /I "%~1"=="--watch" (
    shift
    "%VENV_PY%" -m experiments.sheet_runner --watch %*
    exit /b %ERRORLEVEL%
)

"%VENV_PY%" -m experiments.kickoff_analysis %*
exit /b %ERRORLEVEL%
