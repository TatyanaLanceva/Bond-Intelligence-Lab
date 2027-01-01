'use strict';

const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const test = require('node:test');
const { inspect } = require('node:util');
const vm = require('node:vm');

const source = readFileSync(join(__dirname, '../../scripts/CloudDiagnostics.gs'), 'utf8');
const maxBytes = 4 * 1024 * 1024;
const url = board =>
  `https://iss.moex.com/iss/engines/stock/markets/bonds/boards/${board}/securities.json?iss.meta=off`;

// Only transport metadata is needed. No quotes, live services or credentials.
function harness({ code = 200, bytes = 1, failure } = {}) {
  const calls = [];
  const errors = [];
  const logs = [];
  const response = {
    getResponseCode: () => code,
    getContent() {
      assert.equal(code, 200, 'must not read error bodies');
      return { length: bytes };
    },
  };
  const context = {
    console: {
      error: (...args) => errors.push(args),
      log: (...args) => logs.push(args),
    },
    UrlFetchApp: {
      fetch(target, options) {
        calls.push({ target, options });
        if (failure) throw new Error(`${failure} ${target} PRIVATE_MARKER`);
        return response;
      },
    },
  };
  vm.runInNewContext(source, context);
  return { ...context, response, calls, errors, logs };
}

function expectSafeError(run, app, entry, stage) {
  assert.throws(run, error => {
    assert.doesNotMatch(String(error), /https?:|PRIVATE_MARKER/);
    assert.equal(error.name, 'BIL_' + stage + '_' + entry.diagnostic.category);
    return true;
  });
  assert.ok(app.errors.length > 0);
  const diagnostic = entry.diagnostic;
  assert.equal(diagnostic.stage, stage);
  assert.ok(Number.isFinite(diagnostic.elapsed_ms) && diagnostic.elapsed_ms >= 0);
  assert.ok(diagnostic.category);
  const output = inspect([diagnostic, app.errors, app.logs], { depth: null });
  assert.doesNotMatch(output, /https?:|PRIVATE_MARKER/);
}

for (const [board, options, bytes] of [
  ['TQOB', {}, maxBytes],
  ['TQCB', { method: 'get', headers: { Accept: 'application/json' }, timeoutSeconds: 10 }, 1],
]) {
  test(`${board} passes through the original response with bounded HTTPS options`, () => {
    const app = harness({ bytes });
    const response = app.bilFetchBoard_({ board }, url(board), options);
    assert.strictEqual(response, app.response);
    assert.equal(app.calls.length, 1);
    assert.equal(app.calls[0].target, url(board));
    const opts = app.calls[0].options;
    assert.equal(opts.muteHttpExceptions, true);
    assert.equal(opts.followRedirects, false);
    assert.equal(opts.validateHttpsCertificates, true);
    assert.ok(opts.timeoutSeconds > 0 && opts.timeoutSeconds <= 30);
    if (options.timeoutSeconds) assert.equal(opts.timeoutSeconds, 10);
    assert.equal(app.errors.length, 0);
  });
}

test('caps the timeout and drops caller credentials and insecure options', () => {
  const app = harness();
  app.bilFetchBoard_({ board: 'TQOB' }, url('TQOB'), {
    headers: { Authorization: 'PRIVATE_MARKER' },
    timeoutSeconds: 300,
    validateHttpsCertificates: false,
    followRedirects: true,
    muteHttpExceptions: false,
  });
  assert.equal(app.calls.length, 1);
  const { options } = app.calls[0];
  assert.equal(options.timeoutSeconds, 30);
  assert.equal(options.validateHttpsCertificates, true);
  assert.equal(options.followRedirects, false);
  assert.equal(options.muteHttpExceptions, true);
  assert.doesNotMatch(inspect([options, app.logs, app.errors]), /PRIVATE_MARKER/);
});

for (const [label, board, target, options] of [
  ['wrong board', 'TQOB', url('TQCB'), {}],
  ['unsupported board', 'TQBR', url('TQBR'), {}],
  ['modified query', 'TQOB', url('TQOB') + '&extra=PRIVATE_MARKER', {}],
  ['plaintext HTTP', 'TQOB', url('TQOB').replace('https:', 'http:'), {}],
  ['POST', 'TQOB', url('TQOB'), { method: 'post' }],
  ['payload', 'TQOB', url('TQOB'), { payload: 'PRIVATE_MARKER' }],
  ['zero timeout', 'TQOB', url('TQOB'), { timeoutSeconds: 0 }],
]) {
  test(`rejects ${label} before fetch`, () => {
    const app = harness();
    assert.throws(() => app.bilFetchBoard_({ board }, target, options));
    assert.equal(app.calls.length, 0);
  });
}

for (const [label, config, stage, status, category] of [
  ['redirect', { code: 302 }, 'HTTP', 302, 'HTTP_302'],
  ['rate limit', { code: 429 }, 'HTTP', 429, 'HTTP_429'],
  ['unavailable', { code: 503 }, 'HTTP', 503, 'HTTP_503'],
  ['timeout', { failure: 'timeout' }, 'FETCH', null, 'TIMEOUT'],
  ['certificate', { failure: 'certificate error' }, 'FETCH', null, 'TLS'],
  ['unknown exception', { failure: 'Exception' }, 'FETCH', null, 'UNKNOWN'],
  ['empty body', { bytes: 0 }, 'BODY', 200, 'EMPTY_BODY'],
  ['oversized body', { bytes: maxBytes + 1 }, 'BODY', 200, 'BODY_LIMIT'],
]) {
  test(`records ${label} without retries or sensitive details`, () => {
    const app = harness(config);
    const entry = { board: 'TQOB' };
    expectSafeError(() => app.bilFetchBoard_(entry, url(entry.board)), app, entry, stage);
    assert.equal(app.calls.length, 1);
    assert.equal(entry.diagnostic.http_status, status);
    assert.equal(entry.diagnostic.category, category);
  });
}

test('distinguishes a Drive write failure after a successful HTTP response', () => {
  const app = harness();
  const entry = { board: 'TQCB' };
  const response = app.bilFetchBoard_(entry, url(entry.board));
  assert.strictEqual(app.bilStage_(entry, 'DRIVE_WRITE', () => response), response);
  const fail = () => { throw new Error('PRIVATE_MARKER'); };
  expectSafeError(() => app.bilStage_(entry, 'DRIVE_WRITE', fail), app, entry, 'DRIVE_WRITE');
  assert.equal(entry.diagnostic.http_status, 200);
  assert.equal(app.calls.length, 1);
});
