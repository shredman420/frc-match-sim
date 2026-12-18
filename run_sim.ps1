<#
.SYNOPSIS
    One-command launcher for FRC 3v3 Match Sim using the local .venv.

.EXAMPLE
    .\run_sim.ps1                   # Local kickoff analysis
    .\run_sim.ps1 -FromSheet        # Pull Sim_Config from Google Sheet, run, write back
    .\run_sim.ps1 -Watch            # Poll Sim_Config and auto-run when status = REQUESTED
    .\run_sim.ps1 -Mode quals_rp    # Rank levers for Qualification Ranking Points
    .\run_sim.ps1 -Mode elims_win   # Rank levers for Elimination Match Wins
#>
param(
    [switch]$FromSheet,
    [switch]$Watch,
    [ValidateSet("", "balanced", "quals_rp", "elims_win")]
    [string]$Mode = "",
    [int]$Matches = 0,
    [int]$Interval = 15,
    [ValidateSet("auto", "webapp", "gspread", "gsheets_cli")]
    [string]$Backend = "auto"
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot

$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Error "Local .venv not found at $VenvPython. Create it with: python -m venv .venv; .\.venv\Scripts\pip install -e '.[all]'"
}

if ($Watch) {
    & $VenvPython -m experiments.sheet_runner --watch --interval $Interval --backend $Backend
    exit $LASTEXITCODE
}

$ArgsList = @("-m", "experiments.kickoff_analysis", "--backend", $Backend)
if ($FromSheet) { $ArgsList += "--from-sheet" }
if ($Mode -ne "") { $ArgsList += @("--mode", $Mode) }
if ($Matches -gt 0) { $ArgsList += @("--matches", "$Matches") }

& $VenvPython @ArgsList
exit $LASTEXITCODE
