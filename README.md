# FRC 3v3 Match Simulation & Kickoff Lever Engine

A clean, modular **Python 3.10+** 3v3 FIRST Robotics Competition (FRC) match simulator, parameter sweep engine, Monte Carlo rollout evaluator, and **Sheet-driven Google Sheets trigger loop** built for early-season post-kickoff game analysis.

The core simulation, Monte Carlo rollouts, and CSV exports run using **only the Python standard library**. Optional packages unlock unit testing (`pytest`), local summary PNG charts (`matplotlib`/`numpy`), and automatic Google Sheets reporting (`gspread`/`google-auth`).

---

## Repository Structure

```text
frc-match-sim/
├── .github/workflows/
│   └── run_sim.yml             # One-click GitHub Actions cloud runner (workflow_dispatch)
├── engine/
│   ├── rules.py                # Kickoff-swappable GameRules dataclass
│   ├── models.py               # RobotProfile, RobotRuntime, MatchState, MatchPhase, MacroAction
│   ├── simulator.py            # Deterministic-with-seed step_match / simulate_match loop
│   ├── rollouts.py             # Monte Carlo rollouts, sweeps, Quals RP vs. Elims Win scoring
│   ├── sheets_config.py        # Sim_Config schema & parser (Sheet-driven rule knobs + rosters)
│   └── sheets_logger.py        # run_YYYYMMDD_HHMMSS tabs, Lever_Tracker upsert, Sim_Config sync
├── experiments/
│   ├── kickoff_analysis.py     # Main CLI runner (local or --from-sheet)
│   └── sheet_runner.py         # One-shot (--once) or polling watcher (--watch) for Sim_Config
├── scripts/
│   └── apps_script_trigger.gs  # Google Sheets "FRC Sim" menu (Cloud & Local triggers)
├── tests/
│   └── test_simulator.py       # pytest verification suite
├── run_sim.ps1                 # One-command Windows PowerShell launcher (.venv)
├── .env.example                # Google Sheets environment variable template
├── .gitignore
├── pyproject.toml
└── requirements.txt
```

---

## Local Setup

### 1. Create and activate a virtual environment (Python 3.10+)

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 2. Install optional dependencies

```bash
pip install -e ".[all]"
```

Or install selectively:
```bash
pip install -e ".[dev]"          # pytest only
pip install -e ".[dev,charts]"   # pytest + matplotlib + numpy
pip install -e ".[dev,sheets]"   # pytest + gspread + google-auth
```

---

## Quick One-Command Usage

### Local Runs (Windows PowerShell)
```powershell
.\run_sim.ps1                   # Run local kickoff baseline (balanced mode)
.\run_sim.ps1 -Mode quals_rp    # Rank levers for Qualification Ranking Points (2 RP/win + Bonus RPs)
.\run_sim.ps1 -Mode elims_win   # Rank levers for Playoff/Elimination Match Wins
.\run_sim.ps1 -FromSheet        # Pull live knobs from Sim_Config tab, run, and write back to Sheets
.\run_sim.ps1 -Watch            # Poll Sim_Config every 15s and auto-run when run_status = REQUESTED
```

### Cross-Platform CLI Commands
```bash
pytest -v
python -m experiments.kickoff_analysis
python -m experiments.kickoff_analysis --mode quals_rp --matches 500
python -m experiments.kickoff_analysis --from-sheet
python -m experiments.sheet_runner --watch --interval 15
```

---

## Quals RP vs. Elims Win Ranking Lens

Every run calculates **both** strategic lenses in `Lever_Tracker` and the terminal table:

- **`quals_rp` (Qualification Ranking Points):** Models `expected_rp_delta = 2 * dWin + dScoringBonus + dEndgameBonus`. Rewards cycle-time and endgame gains that lift both wins and bonus thresholds, while flagging strategies like `2_cyclers_1_defender` as `AVOID / REGRESSION` when they sacrifice the Scoring RP.
- **`elims_win` (Eliminations / Playoffs):** Weights pure win probability (`dWin`) and score margin (`dScoreDiff`) while ignoring qualification bonus RPs—correctly surfacing `2_cyclers_1_defender` as `HIGH PRIORITY` when suppressing the opposing alliance wins playoff matches.
- **`balanced` (Default):** Blended early-season view across win rate, average score, and bonus RP rate.

---

## Sheet-Driven Control Panel (`Sim_Config`) & Triggering From Google Sheets

Instead of editing Python files for every manual update or scouting tweak, edit the **`Sim_Config`** tab directly in Google Sheets:
- **Run controls:** `optimization_mode` (`balanced` / `quals_rp` / `elims_win`), `n_matches`, `base_seed`, `sweep_parameter` (e.g., `cycle_time`, `score_accuracy`, `endgame_time`, `rules.scoring_bonus_cycles`), `sweep_values`, `sweep_baseline`, `sweep_robot_indices`.
- **Game rule knobs:** Every field in `engine/rules.py` (`auto_duration`, `teleop_cycle_points`, `scoring_bonus_cycles`, `defense_slowdown_per_defender`, etc.).
- **3v3 Robot Profiles:** Editable scouting table for Red and Blue robots (`red_hero`, `red_partner_1`, `red_partner_2`, `blue_1`, `blue_2`, `blue_3`).

### Trigger Path A — Keyless One-Click Cloud Runs (Apps Script Web App + GitHub Actions)
**Zero Google Cloud Project and zero Service Account JSON keys required!** Apps Script runs directly under your Google Sheet owner account and exposes a secret-protected Web App endpoint:

1. **Install & deploy the Apps Script bridge (2 minutes):**
   - Open your Google Sheet -> **Extensions -> Apps Script**.
   - Paste [scripts/apps_script_trigger.gs](scripts/apps_script_trigger.gs) into `Code.gs` and click **Save**.
   - Reload the Google Sheet -> click **FRC Sim -> Configure Webhook Secret** and enter any random passphrase (e.g., `frc-sim-2026-secret-...`).
   - Back in the Apps Script editor, click **Deploy -> New deployment -> Select type: Web app**:
     - **Execute as:** `Me`
     - **Who has access:** `Anyone`
     - Click **Deploy**, authorize when prompted, and copy the **Web App URL** (`https://script.google.com/macros/s/.../exec`).
2. **Add 2 GitHub Actions Secrets** in `Settings -> Secrets and variables -> Actions` on `shredman420/frc-match-sim`:
   - `SHEETS_WEBAPP_URL` -> Your deployed Apps Script Web App URL.
   - `SHEETS_WEBHOOK_SECRET` -> The exact passphrase you entered in Step 1.
3. **Connect the in-Sheet Run button:**
   - Click **FRC Sim -> Configure GitHub Token** in your Sheet and paste a fine-grained GitHub PAT with **Actions: Read & Write** scoped only to `shredman420/frc-match-sim`.
4. **Run anytime:** Edit any rule knob or robot profile in `Sim_Config` and click **FRC Sim -> Run Simulation (GitHub Actions Cloud)**. Within ~30 seconds, a new `run_YYYYMMDD_HHMMSS` tab appears, `Lever_Tracker` updates, and `Sim_Config` flips to `COMPLETED`.

### Trigger Path B — Local `.venv` Runner / Watcher (Also Keyless!)
1. Put `SHEETS_WEBAPP_URL` and `SHEETS_WEBHOOK_SECRET` in `.env` (no GCP key needed!).
2. Run once or start the live watcher:
   ```powershell
   .\run_sim.cmd --from-sheet    # Pull Sim_Config -> simulate -> write back
   .\run_sim.cmd --watch         # Poll Sim_Config and auto-run when status = REQUESTED
   ```
3. In Google Sheets, click **FRC Sim -> Request Local Run (.venv Watcher)** (or type `REQUESTED` into `Sim_Config` -> `run_status`). Your laptop automatically runs the sim and writes results back to the Sheet.

---

## Building Charts & Ranking Levers in Google Sheets

1. **Cycle-Time Line Chart (`run_YYYYMMDD_HHMMSS`):** Select `parameter_sweep` rows for `parameter_value`, `red_win_rate`, and `avg_red_score` -> **Insert -> Chart -> Combo/Line chart**, put `avg_red_score` on the right axis, and check **Reverse axis order** on the X-axis so faster cycle times read left-to-right.
2. **Macro Strategy Bar Chart (`run_YYYYMMDD_HHMMSS`):** Select `macro_rollout` rows for `label` and `win_rate_delta` -> **Insert -> Chart -> Column chart** and enable data labels.
3. **Rank High-Impact Levers (`Lever_Tracker`):** Enable **Data -> Create a filter** on Row 1 and sort descending by `impact_score`, `quals_rp_impact`, or `elims_win_impact` depending on whether you are preparing for Qualification matches or Alliance Selection / Playoffs.
