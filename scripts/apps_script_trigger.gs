/**
 * FRC 3v3 Match Sim - Keyless Google Sheets Menu + Web App Bridge (Apps Script)
 *
 * ZERO Google Cloud Project & ZERO Service Account Keys required!
 * Runs directly under your Google Sheet's owner account.
 *
 * ============================================================================
 * ONE-TIME SETUP (2 MINUTES):
 * ============================================================================
 * 1. Open your Google Sheet -> Extensions -> Apps Script.
 * 2. Paste this entire file into Code.gs and click Save.
 * 3. Reload the Google Sheet. A new "FRC Sim" menu appears in the top bar.
 * 4. Click "FRC Sim -> Configure Webhook Secret" and enter any passphrase you pick
 *    (e.g. a random 24-char string). Save that SAME passphrase as SHEETS_WEBHOOK_SECRET
 *    in your local .env and/or GitHub Actions Secrets.
 * 5. In the Apps Script editor, click:
 *      Deploy -> New deployment -> Select type: Web app
 *      - Execute as: Me
 *      - Who has access: Anyone
 *      -> Click Deploy and copy the Web App URL (https://script.google.com/macros/s/.../exec).
 *    Save that URL as SHEETS_WEBAPP_URL in your local .env and/or GitHub Actions Secrets.
 * 6. (Optional for 1-click Cloud runs from Sheets):
 *    - Click "FRC Sim -> Configure GitHub Token" and paste a fine-grained GitHub PAT
 *      with Actions: Read & Write scoped ONLY to shredman420/frc-match-sim.
 *    - Add SHEETS_WEBAPP_URL and SHEETS_WEBHOOK_SECRET in GitHub repo
 *      Settings -> Secrets and variables -> Actions.
 * ============================================================================
 */

const GITHUB_OWNER = "shredman420";
const GITHUB_REPO = "frc-match-sim";
const WORKFLOW_FILE = "run_sim.yml";
const GITHUB_BRANCH = "main";
const SPREADSHEET_ID = "1pXjrrqOK1i7Mg2RmktRDem4pwLL1N4kSm7AGXZu722U";
const SIM_CONFIG_SHEET = "Sim_Config";
const LEVER_TRACKER_SHEET = "Lever_Tracker";

function getSpreadsheet_() {
  return SpreadsheetApp.getActiveSpreadsheet() || SpreadsheetApp.openById(SPREADSHEET_ID);
}

// ---------------------------------------------------------------------------
// Custom Google Sheets Menu
// ---------------------------------------------------------------------------

function onOpen() {
  const ui = SpreadsheetApp.getUi();
  ui.createMenu("FRC Sim")
    .addItem("Run Simulation (GitHub Actions Cloud)", "triggerGitHubActionsRun")
    .addItem("Request Local Run (.venv Watcher)", "requestLocalWatcherRun")
    .addSeparator()
    .addSubMenu(
      ui
        .createMenu("Set Optimization Mode")
        .addItem("Balanced (Default)", "setModeBalanced")
        .addItem("Quals RP (2 RP Win + Bonus RPs)", "setModeQualsRP")
        .addItem("Elims Win (Playoffs / Win Margin)", "setModeElimsWin")
    )
    .addSeparator()
    .addItem("Configure Webhook Secret (Keyless Bridge)", "configureWebhookSecret")
    .addItem("Configure GitHub Token (Cloud Runs)", "configureGitHubToken")
    .addToUi();
}

function setModeBalanced() {
  setSimConfigValue_("optimization_mode", "balanced");
  SpreadsheetApp.getActiveSpreadsheet().toast("Optimization mode set to: balanced", "FRC Sim", 4);
}

function setModeQualsRP() {
  setSimConfigValue_("optimization_mode", "quals_rp");
  SpreadsheetApp.getActiveSpreadsheet().toast("Optimization mode set to: quals_rp", "FRC Sim", 4);
}

function setModeElimsWin() {
  setSimConfigValue_("optimization_mode", "elims_win");
  SpreadsheetApp.getActiveSpreadsheet().toast("Optimization mode set to: elims_win", "FRC Sim", 4);
}

function requestLocalWatcherRun() {
  const ok = setSimConfigValue_("run_status", "REQUESTED");
  if (!ok) {
    SpreadsheetApp.getUi().alert(
      "Could not find 'run_status' in tab '" + SIM_CONFIG_SHEET + "'."
    );
    return;
  }
  SpreadsheetApp.getActiveSpreadsheet().toast(
    "Set run_status = REQUESTED. Your local watcher (run_sim.cmd --watch) will pick it up.",
    "FRC Sim",
    6
  );
}

function configureWebhookSecret() {
  const ui = SpreadsheetApp.getUi();
  const response = ui.prompt(
    "Configure Webhook Secret",
    "Enter a shared secret passphrase (use the exact same value for SHEETS_WEBHOOK_SECRET in .env and GitHub Secrets):",
    ui.ButtonSet.OK_CANCEL
  );
  if (response.getSelectedButton() !== ui.Button.OK) {
    return;
  }
  const secret = response.getResponseText().trim();
  if (!secret) {
    ui.alert("Secret was empty; no changes saved.");
    return;
  }
  PropertiesService.getScriptProperties().setProperty("WEBHOOK_SECRET", secret);
  SpreadsheetApp.getActiveSpreadsheet().toast(
    "Webhook secret saved securely in Apps Script ScriptProperties.",
    "FRC Sim",
    5
  );
}

function configureGitHubToken() {
  const ui = SpreadsheetApp.getUi();
  const response = ui.prompt(
    "Configure GitHub Actions Token",
    "Paste a fine-grained GitHub PAT with Actions (Read & Write) permission for " +
      GITHUB_OWNER +
      "/" +
      GITHUB_REPO +
      ":",
    ui.ButtonSet.OK_CANCEL
  );
  if (response.getSelectedButton() !== ui.Button.OK) {
    return;
  }
  const token = response.getResponseText().trim();
  if (!token) {
    ui.alert("Token was empty; no changes saved.");
    return;
  }
  PropertiesService.getScriptProperties().setProperty("GITHUB_TOKEN", token);
  SpreadsheetApp.getActiveSpreadsheet().toast(
    "GitHub token saved securely in Apps Script ScriptProperties.",
    "FRC Sim",
    5
  );
}

function triggerGitHubActionsRun() {
  const ui = SpreadsheetApp.getUi();
  const token = PropertiesService.getScriptProperties().getProperty("GITHUB_TOKEN");
  if (!token) {
    ui.alert(
      "GitHub Token Not Configured",
      "Run 'FRC Sim -> Configure GitHub Token' first (requires Actions: Read & Write on " +
        GITHUB_OWNER +
        "/" +
        GITHUB_REPO +
        ").",
      ui.ButtonSet.OK
    );
    return;
  }

  const mode = getSimConfigValue_("optimization_mode") || "";
  const url =
    "https://api.github.com/repos/" +
    GITHUB_OWNER +
    "/" +
    GITHUB_REPO +
    "/actions/workflows/" +
    WORKFLOW_FILE +
    "/dispatches";

  const payload = {
    ref: GITHUB_BRANCH,
    inputs: {
      optimization_mode: mode,
      triggered_by: "google_sheets_apps_script",
    },
  };

  setSimConfigValue_("run_status", "RUNNING (GitHub Actions)");

  const resp = UrlFetchApp.fetch(url, {
    method: "post",
    contentType: "application/json",
    headers: {
      Authorization: "Bearer " + token,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
    },
    payload: JSON.stringify(payload),
    muteHttpExceptions: true,
  });

  const code = resp.getResponseCode();
  if (code === 204) {
    SpreadsheetApp.getActiveSpreadsheet().toast(
      "Simulation dispatched to GitHub Actions! New run_* tab will appear in ~20-40s.",
      "FRC Sim",
      8
    );
  } else {
    setSimConfigValue_("run_status", "ERROR (HTTP " + code + ")");
    ui.alert(
      "GitHub Actions Dispatch Failed (HTTP " + code + ")",
      resp.getContentText(),
      ui.ButtonSet.OK
    );
  }
}

// ---------------------------------------------------------------------------
// Keyless Web App Bridge (doGet / doPost) - No Service Account Key Needed!
// ---------------------------------------------------------------------------

function doGet() {
  return jsonResponse_({
    ok: true,
    service: "frc-match-sim-sheets-bridge",
    spreadsheet: getSpreadsheet_().getName(),
  });
}

function doPost(e) {
  try {
    const rawBody = e && e.postData && e.postData.contents ? e.postData.contents : "{}";
    const req = JSON.parse(rawBody);

    const expectedSecret = PropertiesService.getScriptProperties().getProperty("WEBHOOK_SECRET");
    if (!expectedSecret) {
      return jsonResponse_({
        ok: false,
        error: "WEBHOOK_SECRET is not configured in Apps Script ScriptProperties.",
      });
    }
    if (!req.secret || req.secret !== expectedSecret) {
      return jsonResponse_({ ok: false, error: "Unauthorized: invalid webhook secret." });
    }

    const action = String(req.action || "");
    if (action === "get_config") {
      return jsonResponse_(handleGetConfig_(req));
    }
    if (action === "log_run") {
      return jsonResponse_(handleLogRun_(req));
    }
    return jsonResponse_({ ok: false, error: "Unknown action: " + action });
  } catch (err) {
    return jsonResponse_({ ok: false, error: String(err) });
  }
}

function handleGetConfig_(req) {
  const ss = getSpreadsheet_();
  let sheet = ss.getSheetByName(SIM_CONFIG_SHEET);

  if (!sheet) {
    if (req.create_if_missing && Array.isArray(req.default_rows) && req.default_rows.length > 0) {
      sheet = ss.insertSheet(SIM_CONFIG_SHEET);
      writeRect_(sheet, 1, 1, req.default_rows);
      return { ok: true, created: true, rows: req.default_rows };
    }
    return { ok: false, error: SIM_CONFIG_SHEET + " tab not found." };
  }

  const rows = sheet.getDataRange().getDisplayValues();
  return { ok: true, created: false, rows: rows };
}

function handleLogRun_(req) {
  const ss = getSpreadsheet_();
  const baseTab = String(req.run_tab || "run_sim");
  const runRows = Array.isArray(req.run_rows) ? req.run_rows : [];
  const leverHeaders = Array.isArray(req.lever_headers) ? req.lever_headers : [];
  const leverRows = Array.isArray(req.lever_rows) ? req.lever_rows : [];
  const statusText = String(req.status_text || "COMPLETED");

  // 1. Create unique run_YYYYMMDD_HHMMSS tab
  let runTabName = baseTab;
  let suffix = 1;
  while (ss.getSheetByName(runTabName)) {
    runTabName = baseTab + "_" + suffix;
    suffix++;
  }
  const runSheet = ss.insertSheet(runTabName);
  if (runRows.length > 0) {
    if (runRows.length > 2 && runRows[2][0] === "run_tab") {
      runRows[2][1] = runTabName;
    }
    writeRect_(runSheet, 1, 1, runRows);
    runSheet.getRange(1, 1, 1, 2).setFontWeight("bold").setBackground("#1B365D").setFontColor("#FFFFFF");
    for (let i = 0; i < runRows.length; i++) {
      if (runRows[i][0] === "experiment_type") {
        runSheet
          .getRange(i + 1, 1, 1, runRows[i].length)
          .setFontWeight("bold")
          .setBackground("#D9E1F2");
        break;
      }
    }
    runSheet.autoResizeColumns(1, Math.min(20, maxRowWidth_(runRows)));
  }

  // 2. Upsert Lever_Tracker tab
  let trackerSheet = ss.getSheetByName(LEVER_TRACKER_SHEET);
  let leverWritten = 0;
  if (!trackerSheet) {
    trackerSheet = ss.insertSheet(LEVER_TRACKER_SHEET);
    const allTrackerRows = [leverHeaders].concat(leverRows);
    writeRect_(trackerSheet, 1, 1, allTrackerRows);
    trackerSheet
      .getRange(1, 1, 1, leverHeaders.length)
      .setFontWeight("bold")
      .setBackground("#1B365D")
      .setFontColor("#FFFFFF");
    trackerSheet.setFrozenRows(1);
    trackerSheet.autoResizeColumns(1, leverHeaders.length);
    leverWritten = leverRows.length;
  } else {
    const existing = trackerSheet.getDataRange().getValues();
    if (existing.length === 0 || (existing.length === 1 && existing[0].join("") === "")) {
      const allTrackerRows = [leverHeaders].concat(leverRows);
      writeRect_(trackerSheet, 1, 1, allTrackerRows);
      leverWritten = leverRows.length;
    } else {
      if (leverHeaders.length > 0) {
        writeRect_(trackerSheet, 1, 1, [leverHeaders]);
      }
      const keyToRow = {};
      for (let r = 1; r < existing.length; r++) {
        if (existing[r].length >= 6) {
          const key = [existing[r][2], existing[r][3], existing[r][4], existing[r][5]].join("||");
          keyToRow[key] = r + 1;
        }
      }
      const toAppend = [];
      for (let i = 0; i < leverRows.length; i++) {
        const lr = leverRows[i];
        const key = [lr[2], lr[3], lr[4], lr[5]].join("||");
        if (keyToRow[key]) {
          writeRect_(trackerSheet, keyToRow[key], 1, [lr]);
          leverWritten++;
        } else {
          toAppend.push(lr);
        }
      }
      if (toAppend.length > 0) {
        const startRow = trackerSheet.getLastRow() + 1;
        writeRect_(trackerSheet, startRow, 1, toAppend);
        leverWritten += toAppend.length;
      }
    }
  }

  // 3. Update Sim_Config status & last_run_tab
  const updatedStatus = setSimConfigValue_("run_status", statusText);
  const updatedTab = setSimConfigValue_("last_run_tab", runTabName);

  return {
    ok: true,
    worksheet_name: runTabName,
    lever_rows_written: leverWritten,
    sim_config_updated: updatedStatus || updatedTab,
  };
}

function maxRowWidth_(rows) {
  let maxLen = 1;
  for (let i = 0; i < rows.length; i++) {
    if (rows[i].length > maxLen) maxLen = rows[i].length;
  }
  return maxLen;
}

function writeRect_(sheet, startRow, startCol, rows) {
  if (!rows || rows.length === 0) return;
  const width = maxRowWidth_(rows);
  const normalized = rows.map(function (r) {
    const copy = r.slice();
    while (copy.length < width) copy.push("");
    return copy;
  });
  sheet.getRange(startRow, startCol, normalized.length, width).setValues(normalized);
}

function jsonResponse_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(
    ContentService.MimeType.JSON
  );
}

// ---------------------------------------------------------------------------
// Sim_Config Helpers
// ---------------------------------------------------------------------------

function getSimConfigValue_(key) {
  const sheet = getSpreadsheet_().getSheetByName(SIM_CONFIG_SHEET);
  if (!sheet) return null;
  const rows = sheet.getRange(1, 1, Math.min(sheet.getLastRow(), 40), 2).getValues();
  for (let i = 0; i < rows.length; i++) {
    if (String(rows[i][0]).trim() === key) {
      return String(rows[i][1]).trim();
    }
  }
  return null;
}

function setSimConfigValue_(key, value) {
  const sheet = getSpreadsheet_().getSheetByName(SIM_CONFIG_SHEET);
  if (!sheet) return false;
  const rows = sheet.getRange(1, 1, Math.min(sheet.getLastRow(), 40), 2).getValues();
  for (let i = 0; i < rows.length; i++) {
    if (String(rows[i][0]).trim() === key) {
      sheet.getRange(i + 1, 2).setValue(value);
      return true;
    }
  }
  return false;
}
