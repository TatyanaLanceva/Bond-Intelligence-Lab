// Bond Intelligence Lab | Google Apps Script V8 | Cloud recovery for v3
// Add this as a separate script in the SAME project. Keep the existing private v3.
// 1. testCloudRecovery() performs no market requests and changes no state.
// 2. installCloudRecoveryOnce() explicitly arms one future attempt.
// 3. showCloudRecovery() reads and verifies the result. Never invoke the handler manually.
// Uses the calendar, allowlisted URLs, handoff and private folder bindings of v3.
// No portfolio, sample quotes, private identifiers or credentials belong in this module.

function testCloudRecovery() {
  return v4Guard_("CHECK", () => v4Prepare_(false));
}

function installCloudRecoveryOnce() {
  return v4Guard_("INSTALL", () => v4Prepare_(true));
}

function showCloudRecovery() {
  return v4Guard_("STATUS", () => v4Status_(v4Folders_()));
}

function cancelCloudRecoveryOnce() {
  return v4Guard_("CANCEL", () => v4Cancel_());
}

// Fixed names are deliberate: precisely one recovery of the verified v3 failure.
// The date and trigger identity are stored at installation, never rolled forward on failure.
const V4 = Object.freeze({
  scheduled: "apps-script-recovery-schedule-v4.json",
  attempt: "cloud-recovery-attempt-v4.json",
  result: "cloud-recovery-result-v4.json",
  scheduleKey: "BIL_RECOVERY_ONCE_V4",
  attemptKey: "BIL_RECOVERY_STARTED_V4",
  cancelled: "BIL_RECOVERY_CANCELLED_V4",
  handler: "runCloudRecovery",
  minGap: 900000,
  margin: 120000
});

function v4Assert_(ok, code) {
  if (!ok) {
    const err = new Error(code);
    err.bilCode = code;
    throw err;
  }
}

function v4Guard_(stage, action) {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(5000)) throw new Error("BLOCKED_BUSY");
  try {
    return action();
  } catch (e) {
    const code = v4Reason_(e);
    console.error(JSON.stringify({stage: stage, reason: code}));
    throw new Error(stage + "/" + code);
  } finally { lock.releaseLock(); }
}

function v4Report_(status, info) {
  const report = Object.assign({status: status, moex_requests_now: 0}, info || {});
  console.log(JSON.stringify(report));
  return report;
}

function v4Folders_() {
  v4Assert_(typeof BIL_MARKET_FOLDER === "string" && typeof CLOUD_PILOT_FOLDER === "string" &&
    typeof BIL_MARKET_BOARDS !== "undefined" &&
    JSON.stringify(BIL_MARKET_BOARDS) === JSON.stringify(["TQOB", "TQCB"]) &&
    typeof BIL_MARKET_HANDOFF !== "undefined" && typeof bilHandoffValid_ === "function" &&
    typeof bilMarketWriteNew_ === "function" && typeof bilMarketInspect_ === "function" &&
    typeof bilMarketUrl_ === "function" && typeof cloudPilotCalendar_ === "function" &&
    typeof cloudArchiveFindOne_ === "function" && typeof cloudArchiveSha256_ === "function" &&
    typeof BIL_MARKET_MAX_BYTES === "number" && BIL_MARKET_MAX_BYTES === 4194304,
    "KEEP_PRIVATE_V3_IN_SAME_PROJECT");
  const health = DriveApp.getFolderById(CLOUD_PILOT_FOLDER);
  const market = DriveApp.getFolderById(BIL_MARKET_FOLDER);
  v4Assert_(health.getId() === CLOUD_PILOT_FOLDER && market.getId() === BIL_MARKET_FOLDER &&
    market.getName() === "Cloud ISS Pilot", "FOLDER_MISMATCH");
  v4Assert_(health.getSharingAccess() === DriveApp.Access.PRIVATE &&
    market.getSharingAccess() === DriveApp.Access.PRIVATE, "REVIEW_DRIVE_SHARING");
  return {health: health, market: market, props: PropertiesService.getScriptProperties()};
}

function v4Read_(folder, name, optional) {
  const f = cloudArchiveFindOne_(folder, name);
  if (!f && optional) return null;
  v4Assert_(f && f.getSize() > 0 && f.getSize() <= 65536, "MISSING_OR_INVALID_MARKER");
  const m = JSON.parse(f.getBlob().getDataAsString("UTF-8"));
  v4Assert_(m && typeof m === "object" && !Array.isArray(m), "INVALID_MARKER");
  return m;
}

function v4Prior_(ctx) {
  const h = ctx.health, m = ctx.market;
  const pre = v4Read_(h, "apps-script-market-preflight-v1.json");
  const old = v4Read_(h, BIL_MARKET_SCHEDULE_MARKER);
  const start = v4Read_(m, "cloud-market-attempt-v1.json");
  const end = v4Read_(m, "cloud-market-result-v1.json");
  const boards = JSON.stringify(BIL_MARKET_BOARDS);
  v4Assert_(pre.schema_version === "cloud-market-preflight-v1" &&
    pre.status === "MARKET_PREFLIGHT_OK" && pre.moex_requests === 0 &&
    pre.live_collection === false && pre.destination_id === BIL_MARKET_FOLDER &&
    JSON.stringify(pre.boards) === boards, "PREFLIGHT_MISMATCH");
  v4Assert_(old.schema_version === "cloud-market-schedule-v3" &&
    old.status === "MARKET_ONE_SHOT_INSTALLED" && old.recurring === false &&
    Date.parse(old.target_at) === Date.parse(BIL_MARKET_TARGET) &&
    Date.parse(old.deadline_at) === Date.parse(BIL_MARKET_DEADLINE), "OLD_SCHEDULE_MISMATCH");
  const first = end.entries && end.entries[0];
  const started = Date.parse(start.started_at), finished = Date.parse(end.finished_at);
  v4Assert_(Number.isFinite(started) && Number.isFinite(finished) &&
    new Date(started).toISOString() === start.started_at &&
    new Date(finished).toISOString() === end.finished_at &&
    started >= Date.parse(old.target_at) && finished >= started &&
    finished < Date.parse(old.deadline_at) &&
    cloudPilotCalendar_(new Date(started)) === "WINDOW_OPEN", "PREVIOUS_WINDOW_MISMATCH");
  v4Assert_(start.schema_version === "cloud-market-attempt-v1" && start.status === "STARTED" &&
    ctx.props.getProperty(BIL_MARKET_ATTEMPT_KEY) === start.started_at &&
    JSON.stringify(start.boards) === boards && end.schema_version === "cloud-market-pilot-v1" &&
    end.started_at === start.started_at &&
    end.status === "PARTIAL_OR_FAILED" && end.network_attempts === 1 &&
    Array.isArray(end.entries) && end.entries.length === 1 &&
    first && first.board === "TQOB" && first.url === bilMarketUrl_("TQOB") &&
    first.status === "ERROR" && first.error_type === "Exception" &&
    !("retrieved_at" in first) && !("http_status" in first) && !("archive_id" in first),
    "PREVIOUS_RUN_REQUIRES_REVIEW");
  v4Assert_(!ctx.props.getProperty(BIL_MARKET_TRIGGER_KEY), "PREVIOUS_TRIGGER_STILL_ARMED");
  for (const board of BIL_MARKET_BOARDS) {
    v4Assert_(!cloudArchiveFindOne_(m, "cloud-market-" + board + "-v1.bin.gz"),
      "UNEXPECTED_PREVIOUS_ARCHIVE");
  }
  v4Assert_(Date.now() >= finished + V4.minGap, "INTERVAL_NOT_ELAPSED");
  return end.finished_at;
}

function v4Targets_(ms) {
  for (const day of cloudPilotDates_()) {
    const target = Date.parse(day + "T10:20:00+03:00");
    if (target >= ms + 300000) {
      return {day: day, target_at: new Date(target).toISOString(),
        deadline_at: new Date(day + "T18:00:00+03:00").toISOString()};
    }
  }
  v4Assert_(false, "NO_REVIEWED_DATE");
}

function v4ScheduleValid_(s) {
  const target = Date.parse(s.target_at);
  v4Assert_(cloudPilotDates_().includes(s.day) &&
    target === Date.parse(s.day + "T10:20:00+03:00") &&
    Date.parse(s.deadline_at) === Date.parse(s.day + "T18:00:00+03:00") &&
    cloudPilotCalendar_(new Date(target)) === "WINDOW_OPEN" &&
    bilHandoffValid_(BIL_MARKET_HANDOFF, Date.now(), target) &&
    target >= Date.parse(s.previous_finished_at) + V4.minGap, "OUTSIDE_APPROVED_HANDOFF");
}

function v4Triggers_(own) {
  return ScriptApp.getProjectTriggers().filter(t =>
    t.getHandlerFunction() === "runCloudMarketPilot" ||
    t.getHandlerFunction() === V4.handler || t.getHandlerFunction() === "cloudSchedulePilot" ||
    (typeof t.getEventType === "function" && t.getEventType() === ScriptApp.EventType.CLOCK)
  ).filter(t => !own || t.getHandlerFunction() !== V4.handler || t.getUniqueId() !== own);
}

function v4Path_(board) { return "cloud-recovery-" + board + "-v4.bin.gz"; }
function v4Reservation_(board) { return "cloud-recovery-" + board + "-start-v4.json"; }

function v4Unused_(ctx) {
  v4Assert_(!ctx.props.getProperty(V4.attemptKey) && !ctx.props.getProperty(V4.cancelled),
    "RECOVERY_ALREADY_RESERVED");
  for (const name of [V4.attempt, V4.result, ...BIL_MARKET_BOARDS.map(v4Path_),
      ...BIL_MARKET_BOARDS.map(v4Reservation_)]) {
    v4Assert_(!cloudArchiveFindOne_(ctx.market, name), "RECOVERY_FILES_ALREADY_EXIST");
  }
}

function v4Plan_(ctx) {
  const saved = ctx.props.getProperty(V4.scheduleKey);
  const marker = v4Read_(ctx.health, V4.scheduled, true);
  if (!marker && !saved) return null;
  v4Assert_(marker && saved && JSON.stringify(marker) === saved &&
    marker.schema_version === "cloud-recovery-schedule-v4" && marker.recurring === false &&
    typeof marker.previous_finished_at === "string" && typeof marker.trigger_uid === "string" &&
    marker.trigger_uid.length > 0, "SCHEDULE_CONFLICT");
  v4ScheduleValid_(marker);
  return marker;
}

function v4Prepare_(install) {
  const ctx = v4Folders_();
  if (v4Plan_(ctx)) return v4Status_(ctx);
  const last = v4Prior_(ctx);
  v4Unused_(ctx);
  v4Assert_(v4Triggers_(null).length === 0, "OTHER_TIMER_PRESENT");
  cloudPilotSelfTest_();
  for (const board of BIL_MARKET_BOARDS) {
    const url = v4Url_(board);
    const preview = UrlFetchApp.getRequest(url, v4Options_());
    v4Assert_(preview.url === url && String(preview.method || "get").toLowerCase() === "get",
      "REQUEST_MISMATCH");
  }
  const plan = v4Targets_(Date.now());
  plan.previous_finished_at = last;
  v4ScheduleValid_(plan);
  const display = {target_msk: plan.day + " 10:20", recurring: false, previous_stage: "FETCH"};
  if (!install) return v4Report_("RECOVERY_READY", display);
  const trigger = ScriptApp.newTrigger(V4.handler).timeBased().at(new Date(plan.target_at)).create();
  try {
    const id = trigger.getUniqueId();
    v4Assert_(typeof id === "string" && id.length, "MISSING_TRIGGER_UID");
    const schedule = Object.assign({schema_version: "cloud-recovery-schedule-v4",
      trigger_uid: id, recurring: false}, plan);
    bilMarketWriteNew_(ctx.health, V4.scheduled, schedule);
    ctx.props.setProperty(V4.scheduleKey, JSON.stringify(schedule));
    v4Assert_(v4Plan_(ctx).trigger_uid === id, "SCHEDULE_CONFLICT");
  } catch (e) {
    // Keep an ambiguous reservation blocked even if trigger cleanup fails.
    ctx.props.setProperty(V4.cancelled, "INSTALL_ERROR");
    ScriptApp.deleteTrigger(trigger);
    throw e;
  }
  return v4Report_("RECOVERY_SCHEDULED", display);
}

function v4Remove_(uid) {
  for (const t of ScriptApp.getProjectTriggers()) {
    if (t.getHandlerFunction() === V4.handler && t.getUniqueId() === uid) ScriptApp.deleteTrigger(t);
  }
}

function v4Cancel_() {
  const ctx = v4Folders_();
  const s = v4Plan_(ctx);
  if (!s || ctx.props.getProperty(V4.attemptKey)) return v4Status_(ctx);
  ctx.props.setProperty(V4.cancelled, "CANCELLED");
  v4Remove_(s.trigger_uid);
  return v4Report_("RECOVERY_CANCELLED");
}

// The platform buffers a response before getContent. The 4 MiB test is post-download.
function v4Url_(board) {
  const url = bilMarketUrl_(board);
  v4Assert_((board === "TQOB" || board === "TQCB") &&
    url === "https://iss.moex.com/iss/engines/stock/markets/bonds/boards/" +
      board + "/securities.json?iss.meta=off", "REQUEST_MISMATCH");
  return url;
}

function v4Options_() {
  return {method:"get", followRedirects:false, muteHttpExceptions:true,
    validateHttpsCertificates:true, timeoutSeconds:30, headers:{Accept:"application/json"}};
}

// Never log unknown messages, HTTP bodies, headers, file identifiers or stack traces.
function v4Reason_(e) {
  if (e && typeof e.bilCode === "string" && /^[A-Z0-9_]{1,70}$/.test(e.bilCode)) return e.bilCode;
  if (e && e.name === "SyntaxError") return "INVALID_JSON";
  const s = String(e && e.message || "").slice(0, 512);
  const code = s.match(/(?:returned code|response code|HTTP(?: status)?|код ответа)\s*[:=]?\s*([1-5]\d\d)\b/i);
  if (code) return "REPORTED_HTTP_" + code[1];
  if (/quota|too many|limit exceeded|квот|превышен.*лимит/i.test(s)) return "QUOTA";
  if (/timed?\s*out|deadline exceeded|врем[яени]+ ожидания|тайм-аут/i.test(s)) return "TIMEOUT";
  if (/certificate|ssl|tls|сертификат/i.test(s)) return "TLS";
  if (/dns|host not found|resolve host|разрешить имя/i.test(s)) return "DNS";
  if (/address unavailable|address not reachable|адрес недоступен/i.test(s)) return "ADDRESS_UNAVAILABLE";
  if (/permission|authori[sz]|access denied|insufficient scope|доступ запрещен|нет прав|разрешени/i.test(s)) return "PERMISSION";
  if (/connection|socket|соединени/i.test(s)) return "CONNECTION";
  if (/invalid argument|invalid parameter|недопустимый аргумент/i.test(s)) return "INVALID_ARGUMENT";
  if (/service unavailable|service error|недоступен сервис/i.test(s)) return "SERVICE";
  if (/duplicate pilot file/i.test(s)) return "DUPLICATE_FILE";
  if (/^(?:Conflicting marker|Marker readback failed)$/i.test(s)) return "MARKER_ERROR";
  if (/invalid table|duplicate board row|missing source keys|invalid response/i.test(s)) return "INVALID_TABLE";
  if (/empty board/i.test(s)) return "EMPTY_BOARD";
  if (e && e.name === "TypeError") return "TYPE_ERROR";
  return "UNKNOWN";
}

function v4Step_(entry, stage, fn) {
  entry.stage = stage;
  const t = Date.now();
  console.log(JSON.stringify({board: entry.board, stage: stage, status:"STARTED"}));
  try { return fn(); }
  finally { entry.stage_ms = Date.now() - t; }
}

function v4Window_(s, started) {
  const ms = Date.now();
  return ms >= Date.parse(s.target_at) && Date.parse(s.deadline_at) - ms >= V4.margin &&
    ms >= started && ms - started < V4.margin &&
    cloudPilotCalendar_(new Date(ms)) === "WINDOW_OPEN";
}

function v4Inspect_(data, board) {
  const report = bilMarketInspect_(data, board);
  const marketKeys = new Set(data.marketdata.data.map(row =>
    row[data.marketdata.columns.indexOf("SECID")]));
  for (const part of [data.securities, data.marketdata, data.marketdata_yields]) {
    if (!part) continue;
    const idx = part.columns.indexOf("SECID");
    v4Assert_(part.data.every(row => row[idx].trim() === row[idx] && marketKeys.has(row[idx])),
      "KEY_MISMATCH");
  }
  if (Object.prototype.hasOwnProperty.call(data, "marketdata_yields")) {
    v4Assert_(data.marketdata_yields && Array.isArray(data.marketdata_yields.data), "INVALID_TABLE");
  }
  v4Assert_(!report.missing_market && !report.missing_reference && !report.orphan_yields, "KEY_MISMATCH");
  for (const key of report.cursor_blocks) {
    const table = data[key.slice(0, -7)], cursor = data[key];
    v4Assert_(table && Array.isArray(table.data) && cursor && Array.isArray(cursor.columns) &&
      Array.isArray(cursor.data) && cursor.data.length === 1 && Array.isArray(cursor.data[0]) &&
      cursor.columns.length === cursor.data[0].length &&
      new Set(cursor.columns).size === cursor.columns.length, "BAD_CURSOR");
    const row = cursor.data[0], columns = cursor.columns;
    v4Assert_(row[columns.indexOf("INDEX")] === 0 &&
      row[columns.indexOf("TOTAL")] === table.data.length, "PARTIAL_CURSOR");
  }
  for (const field of ["LOW","HIGH","TRADEDATE"]) {
    const i = data.marketdata.columns.indexOf(field);
    report[field.toLowerCase() + "_populated"] = i < 0 ? null :
      data.marketdata.data.filter(row => row[i] !== null && row[i] !== "").length;
  }
  return report;
}

function v4Archive_(ctx, entry, bytes) {
  const name = v4Path_(entry.board);
  const packed = v4Step_(entry, "GZIP", () => {
    const raw = Utilities.newBlob(bytes, "application/octet-stream", entry.board + ".bin");
    entry.raw_sha256 = cloudArchiveSha256_(raw);
    const compressed = Utilities.gzip(raw, name);
    entry.gzip_sha256 = cloudArchiveSha256_(compressed);
    entry.gzip_bytes = compressed.getBytes().length;
    return compressed;
  });
  const file = v4Step_(entry, "DRIVE_WRITE", () => {
    v4Assert_(!cloudArchiveFindOne_(ctx.market, name), "ARCHIVE_EXISTS");
    return ctx.market.createFile(packed);
  });
  entry.archive_name = name;
  return v4Step_(entry, "READBACK", () => v4Decode_(entry, file));
}

function v4Decode_(entry, file) {
  v4Assert_(entry.archive_name === v4Path_(entry.board) && file &&
    file.getName() === entry.archive_name && file.getSize() === entry.gzip_bytes &&
    entry.gzip_bytes > 0 && entry.gzip_bytes <= BIL_MARKET_MAX_BYTES + 65536 &&
    entry.raw_bytes > 0 && entry.raw_bytes <= BIL_MARKET_MAX_BYTES, "ARCHIVE_SIZE");
  const saved = file.getBlob();
  v4Assert_(cloudArchiveSha256_(saved) === entry.gzip_sha256, "GZIP_MISMATCH");
  saved.setContentType("application/x-gzip");
  const decoded = Utilities.ungzip(saved);
  v4Assert_(decoded.getBytes().length === entry.raw_bytes &&
    cloudArchiveSha256_(decoded) === entry.raw_sha256, "RAW_MISMATCH");
  return decoded;
}

function v4Board_(ctx, s, result, board) {
  const entry = {board:board, status:"ERROR", http_status:null, stage:"RESERVE"};
  result.entries.push(entry);
  try {
    const url = v4Url_(board);
    const started = Date.parse(result.started_at);
    v4Step_(entry, "RESERVE", () => {
      v4Assert_(v4Window_(s, started), "WINDOW_CLOSED");
      bilMarketWriteNew_(ctx.market, v4Reservation_(board), {
        schema_version:"cloud-recovery-reservation-v4", board:board, status:"STARTED",
        source:url, started_at:result.started_at, reserved_at:new Date().toISOString()
      });
      v4Assert_(v4Window_(s, started), "WINDOW_CLOSED");
    });
    const response = v4Step_(entry, "FETCH", () => {
      entry.requested_at = new Date().toISOString();
      result.network_attempts++;
      return UrlFetchApp.fetch(url, v4Options_());
    });
    entry.fetch_ms = entry.stage_ms;
    entry.retrieved_at = new Date().toISOString();
    v4Step_(entry, "HTTP", () => {
      const code = response.getResponseCode();
      v4Assert_(Number.isInteger(code) && code >= 100 && code <= 599, "INVALID_HTTP_STATUS");
      entry.http_status = code;
      v4Assert_(code === 200, "HTTP_" + code);
    });
    const bytes = v4Step_(entry, "BODY", () => {
      const body = response.getContent();
      entry.raw_bytes = body.length;
      v4Assert_(body.length > 0, "EMPTY_BODY");
      v4Assert_(body.length <= BIL_MARKET_MAX_BYTES, "BODY_LIMIT");
      return body;
    });
    // Preserve the exact successful body before decoding. No error page becomes a quote.
    const decoded = v4Archive_(ctx, entry, bytes);
    const data = v4Step_(entry, "JSON", () => JSON.parse(decoded.getDataAsString("UTF-8")));
    entry.inspection = v4Step_(entry, "SCHEMA", () => v4Inspect_(data, board));
    entry.status = "OBSERVED_DIAGNOSTIC";
    entry.stage = "VERIFIED";
    return true;
  } catch (e) {
    entry.failure = v4Reason_(e);
    console.error(JSON.stringify({board:board, stage:entry.stage, failure:entry.failure,
      http_status:entry.http_status, stage_ms:entry.stage_ms}));
    return false;
  }
}

function runCloudRecovery(e) {
  return v4Guard_("RECOVERY", () => {
    if (!e || !e.triggerUid) return v4Report_("TIMER_ONLY");
    const ctx = v4Folders_(), s = v4Plan_(ctx);
    if (!s || String(e.triggerUid) !== s.trigger_uid) return v4Report_("WRONG_TRIGGER");
    v4Unused_(ctx);
    v4Assert_(!v4Triggers_(s.trigger_uid).length, "OTHER_TIMER_PRESENT");
    v4Assert_(s.previous_finished_at === v4Prior_(ctx), "PREVIOUS_RESULT_CHANGED");
    const begin = Date.now();
    v4Assert_(v4Window_(s, begin), "WINDOW_CLOSED");
    const started = new Date(begin).toISOString();
    // Never clear either reservation by age. A crash requires manual reconciliation.
    ctx.props.setProperty(V4.attemptKey, started);
    bilMarketWriteNew_(ctx.market, V4.attempt, {
      schema_version:"cloud-recovery-attempt-v4", status:"STARTED",
      target_at:s.target_at, started_at:started, boards:BIL_MARKET_BOARDS
    });
    const result = {schema_version:"cloud-recovery-result-v4", status:"PARTIAL_OR_FAILED",
      started_at:started, target_at:s.target_at, network_attempts:0, entries:[],
      coverage:"UNKNOWN", quote_freshness:"UNKNOWN", executable_price:false};
    for (const board of BIL_MARKET_BOARDS) {
      if (result.network_attempts) Utilities.sleep(1000);
      if (!v4Board_(ctx, s, result, board)) break;
    }
    const rows = result.entries;
    if (rows.length === 2 && rows.every(r => r.status === "OBSERVED_DIAGNOSTIC")) {
      const skew = Date.parse(rows[1].retrieved_at) - Date.parse(rows[0].retrieved_at);
      result.skew_ms = skew;
      if (skew < 0 || skew > V4.margin) result.failure = "BOARD_SKEW";
      else if (Date.now() >= Date.parse(s.deadline_at)) result.failure = "LATE_FINISH";
      else result.status = "OBSERVED_PAIR_DIAGNOSTIC";
    }
    result.finished_at = new Date().toISOString();
    try {
      bilMarketWriteNew_(ctx.market, V4.result, result);
    } catch (error) {
      console.error(JSON.stringify({stage:"RESULT_WRITE", failure:v4Reason_(error)}));
      v4Assert_(false, "RESULT_WRITE_FAILED");
    }
    v4Remove_(s.trigger_uid);
    console.log(JSON.stringify(v4Summary_(result)));
    const last = rows[rows.length-1];
    if (result.status !== "OBSERVED_PAIR_DIAGNOSTIC") {
      v4Assert_(false, result.failure || (last.board + "_" + last.stage + "_" + last.failure));
    }
    return result.status;
  });
}

function v4Summary_(result) {
  const safeFailure = value => {
    if (!value) return null;
    const known = ["BOARD_SKEW", "LATE_FINISH", "WINDOW_CLOSED", "INVALID_HTTP_STATUS",
      "EMPTY_BODY", "BODY_LIMIT", "ARCHIVE_EXISTS", "ARCHIVE_SIZE", "GZIP_MISMATCH",
      "RAW_MISMATCH", "INVALID_TABLE", "KEY_MISMATCH", "BAD_CURSOR", "PARTIAL_CURSOR",
      "QUOTA", "TIMEOUT", "TLS", "DNS", "ADDRESS_UNAVAILABLE", "PERMISSION", "CONNECTION",
      "INVALID_ARGUMENT", "SERVICE", "DUPLICATE_FILE", "MARKER_ERROR", "EMPTY_BOARD",
      "INVALID_JSON", "TYPE_ERROR", "UNKNOWN"];
    return typeof value === "string" && (known.includes(value) ||
      /^(REPORTED_)?HTTP_[1-5][0-9]{2}$/.test(value)) ? value : "UNKNOWN";
  };
  const stages = ["RESERVE","FETCH","HTTP","BODY","GZIP","DRIVE_WRITE","READBACK",
    "JSON","SCHEMA","VERIFIED"];
  const count = n => Number.isInteger(n) && n >= 0 && n <= 10000 ? n : null;
  return {status:result.status, network_attempts:count(result.network_attempts),
    failure:safeFailure(result.failure), quote_freshness:"UNKNOWN",
    entries:result.entries.map(r => ({
      board:BIL_MARKET_BOARDS.includes(r.board) ? r.board : null,
      stage:stages.includes(r.stage) ? r.stage : "UNKNOWN", http_status:count(r.http_status),
      failure:safeFailure(r.failure), market_rows:r.inspection ? count(r.inspection.market_rows) : null,
      low_populated:r.inspection ? count(r.inspection.low_populated) : null
    }))};
}

function v4Status_(ctx) {
  const s = v4Plan_(ctx);
  if (!s) {
    v4Unused_(ctx);
    return v4Report_("NO_RECOVERY_SCHEDULE");
  }
  const attempt = v4Read_(ctx.market, V4.attempt, true);
  const started = ctx.props.getProperty(V4.attemptKey);
  const result = v4Read_(ctx.market, V4.result, true);
  if (!attempt && !started && !result) {
    if (ctx.props.getProperty(V4.cancelled)) return v4Report_("RECOVERY_CANCELLED");
    v4Unused_(ctx);
    const found = ScriptApp.getProjectTriggers().some(t =>
      t.getHandlerFunction() === V4.handler && t.getUniqueId() === s.trigger_uid);
    const pending = found && Date.now() < Date.parse(s.deadline_at) - V4.margin &&
      !v4Triggers_(s.trigger_uid).length;
    return v4Report_(pending ? "RECOVERY_ALREADY_SCHEDULED" : "CHECK_TIMER",
      {target_msk:s.day + " 10:20", recurring:false});
  }
  v4Assert_(started && attempt && attempt.started_at === started &&
    attempt.schema_version === "cloud-recovery-attempt-v4" && attempt.status === "STARTED" &&
    attempt.target_at === s.target_at && result && result.started_at === started &&
    result.target_at === s.target_at && result.schema_version === "cloud-recovery-result-v4" &&
    ["PARTIAL_OR_FAILED","OBSERVED_PAIR_DIAGNOSTIC"].includes(result.status) &&
    Array.isArray(result.entries) && result.entries.length > 0 && result.entries.length <= 2 &&
    Date.parse(started) >= Date.parse(s.target_at) && Date.parse(result.finished_at) >= Date.parse(started),
    "INCOMPLETE_OR_CONFLICTING_RUN");
  if (result.status === "OBSERVED_PAIR_DIAGNOSTIC") {
    v4Assert_(result.entries.length === 2 && result.network_attempts === 2 &&
      Date.parse(result.finished_at) < Date.parse(s.deadline_at), "BAD_PAIR");
    let previous = Date.parse(started);
    result.entries.forEach((entry, i) => {
      const board = BIL_MARKET_BOARDS[i];
      const retrieved = Date.parse(entry.retrieved_at);
      const reserve = v4Read_(ctx.market, v4Reservation_(board));
      v4Assert_(reserve.started_at === started && reserve.board === board &&
        reserve.source === bilMarketUrl_(board) && entry.status === "OBSERVED_DIAGNOSTIC" &&
        entry.http_status === 200 && entry.board === board && entry.stage === "VERIFIED" &&
        retrieved >= previous && retrieved <= Date.parse(result.finished_at) &&
        (!i || retrieved - previous <= V4.margin), "BAD_PAIR");
      previous = retrieved;
      const decoded = v4Decode_(entry, cloudArchiveFindOne_(ctx.market, v4Path_(board)));
      const check = v4Inspect_(JSON.parse(decoded.getDataAsString("UTF-8")), board);
      v4Assert_(JSON.stringify(check) === JSON.stringify(entry.inspection), "ARCHIVE_CHANGED");
    });
  }
  const summary = v4Summary_(result);
  summary.moex_requests_now = 0;
  console.log(JSON.stringify(summary));
  return summary;
}
