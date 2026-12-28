'use strict';

const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const test = require('node:test');
const vm = require('node:vm');
const { createHash } = require('node:crypto');
const { gzipSync, gunzipSync } = require('node:zlib');

const source = readFileSync(join(__dirname, '../../scripts/CloudDiagnostics.gs'), 'utf8');
const start = new Date(20000).toISOString();

// Protocol-only examples. No securities or market responses in this suite.
function metadata() {
  const pilot = {
    'cloud-market-attempt-v1.json': {
      schema_version: 'cloud-market-attempt-v1', boards: ['TQOB', 'TQCB'],
      status: 'STARTED', started_at: start,
    },
    'cloud-market-result-v1.json': {
      schema_version: 'cloud-market-pilot-v1', started_at: start,
      finished_at: new Date(22000).toISOString(), status: 'PARTIAL_OR_FAILED',
      network_attempts: 1, entries: [{
        board: 'TQOB', status: 'ERROR', error_type: 'PRIVATE_MARKER',
        url: 'https://iss.moex.com/iss/engines/stock/markets/bonds/boards/TQOB/securities.json?iss.meta=off',
      }],
    },
  };
  const health = {
    'apps-script-market-preflight-v1.json': {
      schema_version: 'cloud-market-preflight-v1', status: 'MARKET_PREFLIGHT_OK',
      destination_id: 'PRIVATE_MARKER',
    },
    'apps-script-market-schedule-v3.json': {
      schema_version: 'cloud-market-schedule-v3', status: 'MARKET_ONE_SHOT_INSTALLED',
      target_at: new Date(0).toISOString(), deadline_at: new Date(60000).toISOString(),
      recurring: false, trigger_uid: 'PRIVATE_MARKER',
    },
  };
  return { pilot, health };
}

function iterator(items) {
  return { hasNext: () => items.length > 0, next: () => items.shift() };
}

function audit({ pilot, health }, { duplicate = false, denied = false, active = false } = {}) {
  const logs = [];
  const previews = [];
  let fetches = 0;
  const app = {
    console: { log: line => logs.push(line), error: line => logs.push(line) },
    ScriptApp: {
      EventType: { CLOCK: 'CLOCK' },
      getProjectTriggers: () => [
        { getEventType: () => 'ON_OPEN' },
        { getEventType: () => 'CLOCK', getUniqueId: () => active ? 'PRIVATE_MARKER' : 'OTHER' },
      ],
    },
    UrlFetchApp: {
      getRequest(url, options) {
        previews.push(url);
        if (denied) throw Error('Permission required PRIVATE_MARKER');
        return { url, method: options.method };
      },
      fetch() { fetches++; throw Error('unexpected fetch'); },
    },
    DriveApp: {
      getFoldersByName(name) {
        const files = { 'Cloud ISS Pilot': pilot, 'Collector Health': health }[name];
        const folder = {
          getId: () => 'PRIVATE_MARKER',
          getFilesByName(filename) {
            if (!files[filename]) return iterator([]);
            const raw = JSON.stringify(files[filename]);
            const file = {
              getSize: () => raw.length,
              getBlob: () => ({ getDataAsString: () => raw }),
            };
            return iterator(duplicate ? [file, file] : [file]);
          },
        };
        return iterator([folder]);
      },
    },
  };
  vm.runInNewContext(source, app);
  const report = app.bilCheckCloud();
  assert.equal(fetches, 0);
  assert.equal(report.moex_requests, 0);
  assert.equal(report.quote_freshness, 'UNKNOWN');
  assert.doesNotMatch(JSON.stringify([logs, report]), /PRIVATE_MARKER|https?:/);
  if (!denied) assert.equal(previews.length, 2);
  return report;
}

test('the first board failed and the second has no entry', () => {
  const data = audit(metadata());
  assert.equal(data.request_check, 'PREPARED_ONLY');
  assert.equal(data.audit.previous_run, 'FAILED_OR_PARTIAL');
  assert.equal(data.audit.entries[0].error, true);
  assert.equal(data.audit.entries[0].failure, 'UNKNOWN');
  assert.equal(data.audit.without_entry.join(), 'TQCB');
  assert.equal(data.audit.start_in_window, true);
  assert.equal(data.audit.start_delay_ms, 20000);
  assert.equal(data.audit.elapsed_ms, 2000);
  assert.equal(data.triggers.clock_count, 1);
  assert.equal(data.triggers.original_clock_present, false);
});

test('reports the original timer even when the result is missing', () => {
  const files = metadata();
  delete files.pilot['cloud-market-result-v1.json'];
  const report = audit(files, { active: true });
  assert.equal(report.audit.category, 'MISSING');
  assert.equal(report.triggers.original_clock_present, true);
});

test('only allowlisted diagnostics survive an error-name-only journal', () => {
  const files = metadata();
  const entry = files.pilot['cloud-market-result-v1.json'].entries[0];
  entry.error_type = 'BIL_HTTP_HTTP_429';
  assert.equal(audit(files).audit.entries[0].failure, 'BIL_HTTP_HTTP_429');
  entry.error_type = 'BIL_FETCH_PRIVATE_MARKER';
  assert.equal(audit(files).audit.entries[0].failure, 'UNKNOWN');
  entry.diagnostic = {stage: 'FETCH', category: 'TIMEOUT', details: 'PRIVATE_MARKER'};
  assert.equal(audit(files).audit.entries[0].failure, 'BIL_FETCH_TIMEOUT');
});

test('missing request permission does not hide a prior collection failure', () => {
  const data = audit(metadata(), { denied: true });
  assert.equal(data.request_check.category, 'PERMISSION');
  assert.equal(data.audit.previous_run, 'FAILED_OR_PARTIAL');
});

test('an unfinished attempt or ambiguous markers cannot be treated as success', () => {
  const files = metadata();
  assert.equal(audit(files, { duplicate: true }).audit.category, 'DUPLICATE');
  delete files.pilot['cloud-market-result-v1.json'];
  assert.equal(audit(files).audit.category, 'MISSING');
});

for (const [label, change] of [
  ['different attempt', result => { result.started_at = new Date(0).toISOString(); }],
  ['inconsistent count', result => { result.network_attempts++; }],
  ['wrong URL', result => { result.entries[0].url += '?other'; }],
  ['finish before start', result => { result.finished_at = new Date(0).toISOString(); }],
  ['wrong board', result => { result.entries[0].board = 'TQCB'; }],
]) {
  test('invalid markers are rejected for ' + label, () => {
    const files = metadata();
    change(files.pilot['cloud-market-result-v1.json']);
    assert.equal(audit(files).audit.category, 'BAD_MARKER');
  });
}

test('two successful entries alone never prove archive integrity', () => {
  const files = metadata();
  const result = files.pilot['cloud-market-result-v1.json'];
  result.entries[0].status = 'OK';
  result.entries.push({
    board: 'TQCB', status: 'OK', url: result.entries[0].url.replace('TQOB', 'TQCB'),
  });
  result.status = 'OK';
  result.network_attempts = 2;
  assert.equal(audit(files).audit.previous_run, 'NEEDS_ARCHIVE_VERIFICATION');
});

test('Drive readback checks the original bytes, including equal-length corruption', () => {
  const app = {
    console: { log() {}, error() {} },
    Utilities: {
      DigestAlgorithm: { SHA_256: 'sha256' },
      computeDigest: (method, bytes) => createHash(method).update(bytes).digest(),
      ungzip: blob => ({ getBytes: () => gunzipSync(blob.bytes) }),
    },
  };
  vm.runInNewContext(source, app);
  const raw = Buffer.from([0, 0x80, 0xff]);
  const bytes = gzipSync(raw);
  const file = {
    getSize: () => bytes.length,
    getBlob: () => ({ bytes, setContentType() {} }),
  };
  const entry = { board: 'TQCB' };
  assert.equal(app.bilCheckArchive_(entry, file, raw), true);
  assert.throws(() => app.bilCheckArchive_(entry, file, Buffer.from([0, 0x81, 0xff])),
    /READBACK\/ARCHIVE_MISMATCH/);
});
