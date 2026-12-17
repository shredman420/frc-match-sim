# FRC 3v3 Match Simulation & Kickoff Lever Engine

A clean, modular **Python 3.10+** 3v3 FIRST Robotics Competition (FRC) match simulator, parameter sweep engine, Monte Carlo rollout evaluator, and Google Sheets lever tracker built for **early-season post-kickoff game analysis**.

The core simulation, Monte Carlo rollouts, and CSV exports run using **only the Python standard library**. Optional packages unlock unit testing (`pytest`), local summary PNG charts (`matplotlib`/`numpy`), and automatic Google Sheets reporting (`gspread`/`google-auth`).

---

## Repository Structure

```text
frc-match-sim/
├── engine/
│   ├── rules.py           # Kickoff-swappable GameRules dataclass (edit here after Kickoff!)
│   ├── models.py          # RobotProfile, RobotRuntime, MatchState, MatchPhase, MacroAction
│   ├── simulator.py       # Deterministic-with-seed step_match / simulate_match loop
│   ├── rollouts.py        # evaluate_macro_rollouts, sweep_parameter, delta helpers
│   └── sheets_logger.py   # Timestamped run_YYYYMMDD_HHMMSS tabs + Lever_Tracker upsert
├── experiments/
│   └── kickoff_analysis.py # CLI runner: cycle-time sweep, macro rollouts, CSV, PNG, Sheets
├── tests/
│   └── test_simulator.py  # pytest verification suite
├── .env.example           # Google Sheets environment variable template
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

The core simulation works with zero third-party installs. To install everything (tests, charts, and Google Sheets):

```bash
pip install -e ".[all]"
```

Or install selectively via `pyproject.toml` extras or `requirements.txt`:

```bash
pip install -e ".[dev]"          # pytest only
pip install -e ".[dev,charts]"   # pytest + matplotlib + numpy
pip install -e ".[dev,sheets]"   # pytest + gspread + google-auth
# or:
pip install -r requirements.txt
```

---

## Running Tests & Analysis

### Run the test suite
```bash
pytest -v
```

### Run the kickoff analysis script
```bash
python -m experiments.kickoff_analysis
```

Optional CLI flags:
```bash
python -m experiments.kickoff_analysis --matches 500 --seed 2026 --output-dir outputs
python -m experiments.kickoff_analysis --no-chart --skip-sheets
```

What this produces:
- Readable terminal summary of the Hero-robot cycle-time sweep, alliance macro strategy rollouts, and top-ranked levers.
- `outputs/kickoff_results.csv` — flat CSV backup with all metrics and delta columns (`win_rate_delta`, `score_delta`, `bonus_rate_delta`, `score_diff_delta`).
- `outputs/kickoff_summary.png` — 2-panel chart (cycle-time line chart + macro strategy delta bar chart), saved automatically when `matplotlib` is installed.
- Google Sheets upload to a new `run_YYYYMMDD_HHMMSS` tab and `Lever_Tracker` update when configured (gracefully skipped with a clear status message when unconfigured).

---

## Swapping in Real Game Rules After Kickoff

All game-specific constants are isolated in `engine/rules.py` (`GameRules`) so you can adapt to Kickoff Day rules in minutes **without rewriting `engine/simulator.py`**:

1. **Edit `engine/rules.py`** (`GameRules` defaults or create a new season preset like `RULES_2027 = GameRules(...)`):
   - **Match timing**: `auto_duration`, `teleop_duration`, `endgame_duration`, `dt`.
   - **Point values**: `auto_cycle_points`, `teleop_cycle_points`, `endgame_default_points`.
   - **Ranking Point (RP) / Bonus thresholds**: `scoring_bonus_cycles`, `endgame_bonus_points`, plus optional in-match bonus points (`scoring_bonus_match_points`, `endgame_bonus_match_points`).
   - **Defense tuning**: `defense_slowdown_per_defender`, `max_defense_slowdown`, `defense_auto_allowed`.
   - **Match variance**: `cycle_time_jitter`.

2. **Update robot archetypes in `experiments/kickoff_analysis.py`**:
   - Edit `build_default_alliances()` with post-kickoff estimates for `cycle_time`, `auto_cycle_time`, `score_accuracy`, `endgame_time`, `endgame_points`, `endgame_reliability`, and `defense_resistance`.

3. **Add new sweeps or macro strategies**:
   - Use `sweep_parameter(..., parameter_name="score_accuracy", values=[0.7, 0.8, 0.9, 0.98])` or `parameter_name="endgame_points"` or even `parameter_name="rules.scoring_bonus_cycles"`.
   - Add custom `PolicyFn(state, robot) -> MacroAction` callbacks to `build_default_macro_scenarios()` (e.g., defensive switch when ahead by 20+ points, or abandoning endgame if scoring RP is 1 cycle away).

---

## Google Sheets Setup Instructions

To automatically publish each run to a new timestamped tab (`run_YYYYMMDD_HHMMSS`) and maintain a cumulative `Lever_Tracker` tab:

1. **Create a Google Cloud Project** in [Google Cloud Console](https://console.cloud.google.com/).
2. **Enable APIs**: Under *APIs & Services -> Library*, enable:
   - **Google Sheets API**
   - **Google Drive API**
3. **Create a Service Account**:
   - Go to *IAM & Admin -> Service Accounts -> Create Service Account*.
   - Open the created account -> *Keys -> Add Key -> Create new key -> JSON* and save the file locally (e.g., `secrets/service-account.json` — keep it out of Git!).
4. **Share your target Google Sheet**:
   - Create or open a Google Sheet.
   - Click **Share** and grant **Editor** access to the Service Account's `client_email` (found inside the JSON key file, ending in `@...iam.gserviceaccount.com`).
   - Copy the `SPREADSHEET_ID` from the Sheet URL:
     `https://docs.google.com/spreadsheets/d/<SPREADSHEET_ID>/edit`
5. **Configure `.env`**:
   ```bash
   cp .env.example .env
   ```
   Edit `.env`:
   ```env
   SPREADSHEET_ID=your_actual_spreadsheet_id
   GOOGLE_SERVICE_ACCOUNT_JSON=C:/path/to/service-account-key.json
   ```
6. Install the Sheets extra and run:
   ```bash
   pip install -e ".[sheets]"
   python -m experiments.kickoff_analysis
   ```

> **Note:** Local runs and `pytest` never require credentials. If `SPREADSHEET_ID` or credentials are unset, `engine/sheets_logger.py` skips upload cleanly and prints a friendly notice.

---

## Building Charts & Ranking Levers in Google Sheets

After running `python -m experiments.kickoff_analysis`, your spreadsheet will have two key views:

### 1. Line Chart (Cycle-Time Sweep) on `run_YYYYMMDD_HHMMSS`
1. Open the newest `run_YYYYMMDD_HHMMSS` tab.
2. Select the `parameter_sweep` rows for columns **`parameter_value`** (X-axis), **`red_win_rate`**, and **`avg_red_score`** (hold `Ctrl`/`Cmd` to select non-adjacent columns).
3. Click **Insert -> Chart** and set **Chart type** to **Line chart** (or **Combo chart**).
4. Under **Customize -> Series**, assign `avg_red_score` to the **Right axis** and `red_win_rate` to the **Left axis** (format `red_win_rate` as `%`).
5. Optional: Check **Reverse axis order** on the horizontal axis so faster cycle times read left-to-right.

### 2. Bar Chart (Macro Strategy Deltas) on `run_YYYYMMDD_HHMMSS`
1. Select the `macro_rollout` rows for **`label`** and **`win_rate_delta`** (and optionally **`score_delta`**).
2. Click **Insert -> Chart** and choose **Column chart** or **Bar chart**.
3. Enable **Data labels** under **Customize -> Series** so drivers and strategy leads can immediately compare percentage-point win-rate swings vs. the baseline.

### 3. Ranking High-Impact Levers in `Lever_Tracker`
1. Open the **`Lever_Tracker`** tab. Every run upserts tested levers with `baseline_value`, `test_value`, `win_rate_delta`, `score_delta`, `bonus_rate_delta`, `impact_score`, and `season_focus_verdict`.
2. Turn on **Data -> Create a filter** on Row 1.
3. Sort column **`impact_score`** (`Z -> A`, descending) to surface the highest-ROI robot capabilities and match strategies at the top.
4. Add **Format -> Conditional formatting** on **`season_focus_verdict`**:
   - Text is `HIGH PRIORITY` -> Green fill
   - Text is `MODERATE LEVER` -> Yellow fill
   - Text is `AVOID / REGRESSION` -> Light red fill

---

## Git & GitHub Setup Instructions

Initialize a local repository and push to GitHub when you are ready:

```bash
git init
git branch -M main
git add .
git commit -m "Initial commit: FRC 3v3 match sim, sweeps, rollouts, and Sheets logger"
```

### Option A: Create & push with GitHub CLI (`gh`)
```bash
gh repo create frc-match-sim --private --source=. --remote=origin --push
```
*(Replace `--private` with `--public` if you want a public repository.)*

### Option B: Push to an existing empty GitHub repo
```bash
git remote add origin https://github.com/<your-username>/frc-match-sim.git
git push -u origin main
```
