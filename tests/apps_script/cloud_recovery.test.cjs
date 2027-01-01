'use strict';

const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');

const source = readFileSync(join(__dirname, '../../scripts/CloudRecovery.gs'), 'utf8');
const when = Date.parse('2027-01-05T07:20:00Z');
const oldAttempt = 'BIL_MARKET_ONE_SHOT_ATTEMPT_V1';
const oldTrigger = 'BIL_MARKET_ONE_SHOT_TRIGGER_V3';
const oldSchedule = 'apps-script-market-schedule-v3.json';
const iso = ms => new Date(ms).toISOString();
const endpoint = board =>
  'https://iss.moex.com/iss/engines/stock/markets/bonds/boards/' + board + '/securities.json?iss.meta=off';

// Only service interfaces and journal metadata. No other .gs files, accounts or prices.
function iterator(items) {
  let i = 0;
  return {
    hasNext:()=>i < items.length,
    next(){ assert.ok(i < items.length); return items[i++]; }
  };
}

function folder(name, id, files, writes, owner) {
  const file = key => {
    const text = JSON.stringify(files.get(key), null, 2);
    return {
      getName:()=>key, getSize:()=>Buffer.byteLength(text),
      getBlob:()=>({getDataAsString:()=>text})
    };
  };
  return {
    getName:()=>name, getId:()=>id, isTrashed:()=>false,
    getAccess:user=>user === owner ? 'owner' : 'none',
    getSharingAccess:()=> 'private', getEditors:()=>[], getViewers:()=>[],
    getFilesByName:key=>iterator(files.has(key) ? [file(key)] : []),
    createFile(key, text, mime){
      assert.equal(mime,'application/json');
      assert.ok(!files.has(key));
      files.set(key,JSON.parse(text));
      writes.push(key);
      return file(key);
    }
  };
}

function sandbox() {
  const traces = [], calls = [], writes = [], timers = [], previews = [];
  let now = when - 3600000;
  let locked = false;
  const settings = new Map();
  const oldStart = when - 86400000;
  settings.set(oldAttempt, iso(oldStart));
  const boards = ['TQOB', 'TQCB'];
  const health = new Map([
    ['apps-script-market-preflight-v1.json', {
      schema_version:'cloud-market-preflight-v1',status:'MARKET_PREFLIGHT_OK',
      destination_id:'market',boards,moex_requests:0,live_collection:false
    }],
    [oldSchedule, {
      schema_version:'cloud-market-schedule-v3',status:'MARKET_ONE_SHOT_INSTALLED',
      trigger_uid:'previous-clock',moex_requests:0,recurring:false,
      target_at:iso(oldStart),deadline_at:iso(oldStart + 27600000)
    }]
  ]);
  const files = new Map([
    ['cloud-market-attempt-v1.json', {
      schema_version:'cloud-market-attempt-v1',status:'STARTED',started_at:iso(oldStart),boards
    }],
    ['cloud-market-result-v1.json', {
      schema_version:'cloud-market-pilot-v1',status:'PARTIAL_OR_FAILED',network_attempts:1,
      started_at:iso(oldStart),finished_at:iso(oldStart+5000),
      entries:[{board:'TQOB',status:'ERROR',url:endpoint('TQOB'),error_type:'Exception'}]
    }]
  ]);
  const owner = {};
  const folders = [
    folder('Collector Health','health',health,writes,owner),
    folder('Cloud ISS Pilot','market',files,writes,owner)
  ];
  const log = line => traces.push(line);
  const props = {
    getProperty:k=>settings.get(k) ?? null,
    setProperty(k,v){settings.set(k,v); writes.push(k);}
  };
  const ctx = {
    Date:class extends Date {
      constructor(...args){ super(...(args.length ? args : [now])); }
      static now(){return now;}
    },
    console:{log,error:log},
    LockService:{getScriptLock:()=>({
      tryLock(){ if (locked) return false; locked = true; return true; },
      releaseLock(){ locked = false; }
    })},
    PropertiesService:{getScriptProperties:()=>props},
    ScriptApp:{
      EventType:{CLOCK:'clock'},
      getProjectTriggers:()=>timers.slice(),
      newTrigger:handler=>({timeBased:()=>({at:target=>({create(){
        const timer = {target, getUniqueId:()=> 'clock-id', getHandlerFunction:()=>handler,
          getEventType:()=> 'clock'};
        timers.push(timer);
        return timer;
      }})})}),
      deleteTrigger:t=>{assert.ok(timers.includes(t)); timers.splice(timers.indexOf(t),1);}
    },
    Session:{getEffectiveUser:()=>owner},
    DriveApp:{
      Access:{PRIVATE:'private'},Permission:{OWNER:'owner'},
      getFoldersByName:name=>iterator(folders.filter(f=>f.getName()===name))
    },
    UrlFetchApp:{
      getRequest(url, options){previews.push(url);return {url,...options};},
      fetch(url, options){
        calls.push({url,options,locked,reserved:files.has('cloud-recovery-TQOB-start-v4.json')});
        throw Error('Address unavailable https://example.invalid PRIVATE');
      }
    }
  };
  vm.runInNewContext(source,ctx);
  return {ctx,files,health,folders,timers,writes,traces,calls,previews,settings,
    due(){now=when;return {triggerUid:'clock-id'};}};
}

test('loading the standalone file requires no services and exposes the editor commands',()=>{
  const ctx = {};
  vm.runInNewContext(source,ctx);
  for (const command of ['testCloudRecovery','installCloudRecoveryOnce','showCloudRecovery',
      'cancelCloudRecoveryOnce','runCloudRecovery']) {
    assert.equal(typeof ctx[command],'function');
  }
});

test('read-only check prepares both URLs and skips an elapsed date',()=>{
  const {ctx,previews,writes,calls,timers} = sandbox();
  const plan=ctx.testCloudRecovery();
  assert.equal(plan.status,'RECOVERY_READY');
  assert.equal(plan.target_msk,'2027-01-05 10:20');
  assert.equal(plan.moex_requests_now,0);
  assert.deepEqual(previews,[endpoint('TQOB'),endpoint('TQCB')]);
  assert.equal(writes.length+calls.length+timers.length,0);
  assert.equal(ctx.v4Targets_(when-900000).day,'2027-01-05');
  assert.equal(ctx.v4Targets_(when-899999).day,'2027-01-06');
  assert.equal(ctx.v4Targets_(when+86400000).day,'2027-01-08');
  assert.throws(()=>ctx.v4Targets_(Date.parse('2028-01-01T00:00:00Z')),/NO_REVIEWED_DATE/);
});

const blockers = {
  'missing folder':({folders})=>folders.shift(),
  'duplicate folder':({folders})=>folders.push({...folders[1],getId:()=> 'other'}),
  'trashed folder':({folders})=>{ folders[0].isTrashed=()=>true; },
  'link sharing':({folders})=>{ folders[0].getSharingAccess=()=> 'anyone'; },
  'editor without ownership':({folders})=>{ folders[1].getAccess=()=> 'edit'; },
  'extra viewer':({folders})=>{ folders[1].getViewers=()=>[{}]; },
  'extra editor':({folders})=>{ folders[1].getEditors=()=>[{}]; },
  'changed destination':({health})=>{
    health.get('apps-script-market-preflight-v1.json').destination_id='other';
  },
  'old schedule changed':({health})=>{ health.get(oldSchedule).deadline_at=iso(when); },
  'attempt from a different project':({settings})=>settings.delete(oldAttempt),
  'mismatched attempt':({settings})=>settings.set(oldAttempt,iso(when-87000000)),
  'old trigger still armed':({settings})=>settings.set(oldTrigger,'unreviewed'),
  'missing result':({files})=>files.delete('cloud-market-result-v1.json'),
  'old archive present':({files})=>files.set('cloud-market-TQOB-v1.bin.gz',{}),
  'response already received':({prev})=>{ prev.entries[0].http_status=200; },
  'partial response evidence':({prev})=>{ prev.entries[0].raw_bytes=12; },
  'unapproved URL':({prev})=>{ prev.entries[0].url='https://example.invalid/'; },
  'other failure':({prev})=>{ prev.entries[0].error_type='TypeError'; }
};

for (const [reason,change] of Object.entries(blockers)) {
  test('blocks installation for '+reason,()=>{
    const trial=sandbox();
    const {ctx,files,timers,calls,writes}=trial;
    change({...trial,prev:files.get('cloud-market-result-v1.json')});
    assert.throws(()=>ctx.testCloudRecovery());
    assert.throws(()=>ctx.installCloudRecoveryOnce());
    assert.equal(timers.length+calls.length+writes.length,0);
  });
}

test('trigger event cannot authorize installation',()=>{
  const {ctx,timers,calls,writes}=sandbox();
  assert.throws(()=>ctx.installCloudRecoveryOnce({triggerUid:'other'}));
  assert.equal(timers.length+calls.length+writes.length,0);
});

test('changing a folder after installation prevents requests even with matching filenames',()=>{
  const {ctx,folders,files,calls,due}=sandbox();
  ctx.installCloudRecoveryOnce();
  folders[0].getId=()=> 'replaced';
  assert.throws(()=>ctx.runCloudRecovery(due()),/SCHEDULE_CONFLICT/);
  assert.equal(files.has('cloud-recovery-attempt-v4.json'),false);
  assert.equal(calls.length,0);
});

test('no change to an approved time or confirmation can be made through Drive alone',()=>{
  const {ctx,health,calls,due}=sandbox();
  ctx.installCloudRecoveryOnce();
  const plan=health.get('apps-script-recovery-schedule-v4.json');
  assert.equal(plan.confirmation,'EXCLUSIVE_CLOUD_ONCE');
  assert.equal(plan.confirmed_at,iso(when-3600000));
  delete plan.confirmation;
  assert.throws(()=>ctx.runCloudRecovery(due()),/SCHEDULE_CONFLICT/);
  assert.equal(calls.length,0);
});

test('timer rechecks the previous attempt before reserving or fetching',()=>{
  const {ctx,settings,files,calls,due}=sandbox();
  ctx.installCloudRecoveryOnce();
  settings.delete(oldAttempt);
  assert.throws(()=>ctx.runCloudRecovery(due()));
  assert.equal(files.has('cloud-recovery-attempt-v4.json'),false);
  assert.equal(calls.length,0);
});

test('one trigger, one reservation and no repeat on a failed transfer',()=>{
  const {ctx,files,timers,calls,traces,due}=sandbox();
  assert.equal(ctx.installCloudRecoveryOnce().status,'RECOVERY_SCHEDULED');
  assert.equal(ctx.installCloudRecoveryOnce().status,'RECOVERY_ALREADY_SCHEDULED');
  assert.equal(timers.length,1);
  assert.equal(timers[0].target.getTime(),when);
  assert.equal(ctx.runCloudRecovery().status,'TIMER_ONLY');
  assert.equal(ctx.runCloudRecovery({triggerUid:'wrong'}).status,'WRONG_TRIGGER');
  assert.equal(calls.length,0);
  const event=due();
  assert.throws(()=>ctx.runCloudRecovery(event),/TQOB_FETCH_ADDRESS_UNAVAILABLE/);
  assert.equal(timers.length,0);
  assert.ok(calls[0].locked && calls[0].reserved);
  assert.equal(calls[0].options.validateHttpsCertificates,true);
  assert.equal(calls[0].options.followRedirects,false);
  assert.equal(calls[0].options.timeoutSeconds,30);
  const saved = files.get('cloud-recovery-result-v4.json');
  assert.equal(saved.entries[0].stage,'FETCH');
  assert.equal(saved.entries[0].http_status,null);
  assert.equal(ctx.showCloudRecovery().status,'PARTIAL_OR_FAILED');
  assert.throws(()=>ctx.runCloudRecovery(event),/RECOVERY_ALREADY_RESERVED/);
  ctx.installCloudRecoveryOnce();
  assert.equal(timers.length,0);
  assert.equal(calls.length,1);
  assert.doesNotMatch(JSON.stringify([traces,saved]),/PRIVATE|example.invalid|clock-id/);
});

test('cancel disarms the matching timer and preserves the reservation',()=>{
  const {ctx,timers,calls,due}=sandbox();
  ctx.installCloudRecoveryOnce();
  ctx.cancelCloudRecoveryOnce();
  assert.equal(timers.length,0);
  assert.throws(()=>ctx.runCloudRecovery(due()),/RECOVERY_ALREADY_RESERVED/);
  assert.equal(ctx.installCloudRecoveryOnce().status,'RECOVERY_CANCELLED');
  assert.equal(calls.length+timers.length,0);
});
