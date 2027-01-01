// Google Apps Script V8. Only bilCheckCloud is a standalone entry point.
// Private helpers belong inside the pilot's existing permission and slot guards.
function bilBoardUrl_(board) {
  if (board !== 'TQOB' && board !== 'TQCB') throw new Error('BOARD');
  return 'https://iss.moex.com/iss/engines/stock/markets/bonds/boards/' +
    board + '/securities.json?iss.meta=off';
}

function bilOptions_(options) {
  const timeout = options.timeoutSeconds === undefined ? 30 : options.timeoutSeconds;
  if ((options.method || 'get').toLowerCase() !== 'get' ||
      options.payload !== undefined || !Number.isInteger(timeout) || timeout < 1) {
    throw new Error('OPTIONS');
  }
  // Rebuild rather than forward caller headers, credentials or arbitrary options.
  return {
    method: 'get',
    headers: {Accept: 'application/json'},
    muteHttpExceptions: true,
    followRedirects: false,
    validateHttpsCertificates: true,
    timeoutSeconds: Math.min(timeout, 30)
  };
}

function bilCategory_(error) {
  // Exception messages can contain response bodies, URLs and credentials.
  const reason = String(error && error.message || '').slice(0, 512);
  if (['BOARD', 'OPTIONS', 'URL', 'BAD_STATUS', 'EMPTY_BODY', 'BODY_LIMIT',
       'ARCHIVE_MISMATCH', 'MISSING', 'DUPLICATE', 'BAD_MARKER'].includes(reason)) return reason;
  if (/quota|too many|limit exceeded/i.test(reason)) return 'QUOTA';
  if (/permission|authori[sz]|access denied|insufficient scope/i.test(reason)) return 'PERMISSION';
  if (/timed?\s*out|deadline exceeded/i.test(reason)) return 'TIMEOUT';
  if (/ssl|tls|certificate/i.test(reason)) return 'TLS';
  if (/dns|resolve host|host not found/i.test(reason)) return 'DNS';
  if (/unavailable|connection|socket|address not reachable/i.test(reason)) return 'UNAVAILABLE';
  return 'UNKNOWN';
}

function bilStage_(entry, stage, run) {
  const stages = ['REQUEST_SETUP', 'FETCH', 'HTTP', 'BODY', 'JSON', 'SCHEMA',
    'GZIP', 'DRIVE_WRITE', 'READBACK', 'RESULT_WRITE', 'MARKERS', 'REQUEST_CHECK',
    'TRIGGER_CHECK'];
  if (!stages.includes(stage)) throw new Error('STAGE');
  const board = ['TQOB', 'TQCB'].includes(entry.board) ? entry.board : null;
  const start = Date.now();
  const previous = entry.diagnostic && entry.diagnostic.http_status;
  const d = entry.diagnostic = {
    stage: stage, http_status: Number.isInteger(previous) && previous >= 100 &&
      previous <= 599 ? previous : null, category: 'STARTED', elapsed_ms: 0
  };
  console.log(JSON.stringify({board: board, stage: stage, state: 'STARTED'}));
  try {
    const result = run();
    d.elapsed_ms = Date.now() - start;
    d.category = 'OK';
    return result;
  } catch (error) {
    d.elapsed_ms = Date.now() - start;
    d.category = stage === 'HTTP' && d.http_status !== null && d.http_status !== 200
      ? 'HTTP_' + d.http_status : bilCategory_(error);
    console.error(JSON.stringify({board: board, diagnostic: d}));
    // Older catch blocks may persist only error.name.
    const failure = new Error(stage + '/' + d.category);
    failure.name = 'BIL_' + stage + '_' + d.category;
    throw failure;
  }
}

// Replace one fetch call inside the authorized loop. No retry, redirect or fallback.
function bilFetchBoard_(entry, url, options = {}) {
  entry.diagnostic = null;
  const request = bilStage_(entry, 'REQUEST_SETUP', () => {
    if (url !== bilBoardUrl_(entry.board)) throw new Error('URL');
    return bilOptions_(options);
  });
  const response = bilStage_(entry, 'FETCH', () => UrlFetchApp.fetch(url, request));
  bilStage_(entry, 'HTTP', () => {
    const status = response.getResponseCode();
    if (!Number.isInteger(status) || status < 100 || status > 599) throw new Error('BAD_STATUS');
    entry.diagnostic.http_status = status;
    if (status !== 200) throw new Error('HTTP');
  });
  bilStage_(entry, 'BODY', () => {
    // UrlFetchApp buffers the response. This is a post-download check only.
    const size = response.getContent().length;
    if (!size) throw new Error('EMPTY_BODY');
    if (size > 4 * 1024 * 1024) throw new Error('BODY_LIMIT');
  });
  return response;
}

// Only the file just created by this invocation, never an arbitrary external gzip.
function bilCheckArchive_(entry, file, raw) {
  return bilStage_(entry, 'READBACK', () => {
    if (!raw.length || raw.length > 4 * 1024 * 1024 || file.getSize() > 5 * 1024 * 1024) {
      throw new Error('BODY_LIMIT');
    }
    const digest = bytes => Utilities.computeDigest(
      Utilities.DigestAlgorithm.SHA_256, bytes
    ).join(',');
    const saved = file.getBlob();
    saved.setContentType('application/x-gzip');
    const decoded = Utilities.ungzip(saved).getBytes();
    if (decoded.length !== raw.length || digest(decoded) !== digest(raw)) {
      throw new Error('ARCHIVE_MISMATCH');
    }
    return true;
  });
}

function bilUnique_(iterator) {
  if (!iterator.hasNext()) throw new Error('MISSING');
  const result = iterator.next();
  if (iterator.hasNext()) throw new Error('DUPLICATE');
  return result;
}

function bilReadMarker_(folder, filename, version) {
  const file = bilUnique_(folder.getFilesByName(filename));
  if (file.getSize() > 65536) throw new Error('BAD_MARKER');
  const data = JSON.parse(file.getBlob().getDataAsString('UTF-8'));
  if (!data || data.schema_version !== version) throw new Error('BAD_MARKER');
  return data;
}

// Never echo untrusted marker strings, even if they look like an error message.
function bilFailureCode_(entry) {
  const d = entry.diagnostic;
  const code = d && typeof d.stage === 'string' && typeof d.category === 'string'
    ? 'BIL_' + d.stage + '_' + d.category : entry.error_type;
  if (typeof code !== 'string' || code.length > 64) return 'UNKNOWN';
  const stage = /^BIL_(REQUEST_SETUP|FETCH|HTTP|BODY|JSON|SCHEMA|GZIP|DRIVE_WRITE|READBACK|RESULT_WRITE)_/;
  const category = /^(BOARD|OPTIONS|URL|BAD_STATUS|EMPTY_BODY|BODY_LIMIT|ARCHIVE_MISMATCH|QUOTA|PERMISSION|TIMEOUT|TLS|DNS|UNAVAILABLE|UNKNOWN|HTTP_[1-5][0-9]{2})$/;
  return stage.test(code) && category.test(code.replace(stage, '')) ? code : 'UNKNOWN';
}

function bilAuditPilot_(schedule, attempt, result) {
  const time = value => {
    if (typeof value !== 'string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/.test(value) ||
        !Number.isFinite(Date.parse(value)) || new Date(value).toISOString() !== value) {
      throw new Error('BAD_MARKER');
    }
    return Date.parse(value);
  };
  const target = time(schedule.target_at);
  const deadline = time(schedule.deadline_at);
  const start = time(attempt.started_at);
  const finish = time(result.finished_at);
  const boards = ['TQOB', 'TQCB'];
  if (schedule.status !== 'MARKET_ONE_SHOT_INSTALLED' || schedule.recurring !== false ||
      attempt.status !== 'STARTED' || JSON.stringify(attempt.boards) !== JSON.stringify(boards) ||
      result.started_at !== attempt.started_at || target >= deadline || start > finish ||
      !Array.isArray(result.entries) || result.entries.length > boards.length ||
      result.network_attempts !== result.entries.length) throw new Error('BAD_MARKER');
  const entries = result.entries.map((entry, i) => {
    if (!entry || entry.board !== boards[i] || entry.url !== bilBoardUrl_(boards[i])) {
      throw new Error('BAD_MARKER');
    }
    if (typeof entry.status !== 'string' || !entry.status) throw new Error('BAD_MARKER');
    const failed = entry.status === 'ERROR';
    return {board: boards[i], error: failed, failure: failed ? bilFailureCode_(entry) : null};
  });
  return {
    previous_run: result.status === 'PARTIAL_OR_FAILED' ||
      entries.length < boards.length || entries.some(e => e.error)
      ? 'FAILED_OR_PARTIAL' : 'NEEDS_ARCHIVE_VERIFICATION',
    start_in_window: start >= target && start < deadline,
    finished_by_deadline: finish <= deadline,
    started_at: attempt.started_at,
    start_delay_ms: start - target,
    elapsed_ms: finish - start,
    entries: entries,
    without_entry: boards.slice(entries.length),
    recurring: false
  };
}

// Read the single v1 attempt/result pair. This never approves a new request.
function bilCheckCloud() {
  const report = {moex_requests: 0, quote_freshness: 'UNKNOWN'};
  const request = {};
  try {
    bilStage_(request, 'REQUEST_CHECK', () => {
      for (const board of ['TQOB', 'TQCB']) {
        const url = bilBoardUrl_(board);
        // getRequest prepares settings without making the HTTP request.
        const preview = UrlFetchApp.getRequest(url, bilOptions_({}));
        if (preview.url !== url || String(preview.method).toLowerCase() !== 'get') {
          throw new Error('OPTIONS');
        }
      }
    });
    report.request_check = 'PREPARED_ONLY';
  } catch (error) {
    report.request_check = request.diagnostic;
  }
  const markers = {};
  let triggerId = null;
  try {
    report.audit = bilStage_(markers, 'MARKERS', () => {
      const health = bilUnique_(DriveApp.getFoldersByName('Collector Health'));
      const pilot = bilUnique_(DriveApp.getFoldersByName('Cloud ISS Pilot'));
      const preflight = bilReadMarker_(health, 'apps-script-market-preflight-v1.json',
        'cloud-market-preflight-v1');
      if (preflight.destination_id !== pilot.getId() || preflight.status !== 'MARKET_PREFLIGHT_OK') {
        throw new Error('BAD_MARKER');
      }
      const schedule = bilReadMarker_(health, 'apps-script-market-schedule-v3.json',
        'cloud-market-schedule-v3');
      if (typeof schedule.trigger_uid === 'string' && schedule.trigger_uid) {
        triggerId = schedule.trigger_uid;
      }
      return bilAuditPilot_(schedule,
        bilReadMarker_(pilot, 'cloud-market-attempt-v1.json', 'cloud-market-attempt-v1'),
        bilReadMarker_(pilot, 'cloud-market-result-v1.json', 'cloud-market-pilot-v1')
      );
    });
  } catch (error) {
    report.audit = markers.diagnostic;
  }
  const triggers = {};
  try {
    report.triggers = bilStage_(triggers, 'TRIGGER_CHECK', () => {
      // Only triggers owned by this account in this project. Never expose identifiers.
      const clocks = ScriptApp.getProjectTriggers().filter(
        t => t.getEventType() === ScriptApp.EventType.CLOCK
      );
      return {
        clock_count: clocks.length,
        original_clock_present: triggerId === null ? null :
          clocks.some(t => t.getUniqueId() === triggerId)
      };
    });
  } catch (error) {
    report.triggers = triggers.diagnostic;
  }
  console.log(JSON.stringify(report));
  return report;
}
