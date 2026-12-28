'use strict';

const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');

const source = readFileSync(join(__dirname, '../../scripts/CloudRecovery.gs'), 'utf8');
const when = Date.parse('2030-01-03T07:20:00Z');
const iso = ms => new Date(ms).toISOString();
const endpoint = board =>
  'https://iss.moex.com/iss/engines/stock/markets/bonds/boards/' + board + '/securities.json?iss.meta=off';

// v3 interface only. No account data, Drive files, real requests or prices.
function sandbox() {
  const traces = [], calls = [], writes = [], timers = [], previews = [];
  let now = when - 3600000;
  let locked = false;
  const settings = new Map();
  const oldStart = when - 86400000;
  settings.set('old-attempt', iso(oldStart));
  const boards = ['TQOB', 'TQCB'];
  const files = new Map([
    ['apps-script-market-preflight-v1.json', {
      schema_version:'cloud-market-preflight-v1',status:'MARKET_PREFLIGHT_OK',
      destination_id:'market',boards,moex_requests:0,live_collection:false
    }],
    ['schedule', {
      schema_version:'cloud-market-schedule-v3',status:'MARKET_ONE_SHOT_INSTALLED',
      target_at:iso(oldStart),deadline_at:iso(oldStart + 3600000),recurring:false
    }],
    ['cloud-market-attempt-v1.json', {
      schema_version:'cloud-market-attempt-v1',status:'STARTED',started_at:iso(oldStart),boards
    }],
    ['cloud-market-result-v1.json', {
      schema_version:'cloud-market-pilot-v1',status:'PARTIAL_OR_FAILED',network_attempts:1,
      started_at:iso(oldStart),finished_at:iso(oldStart+5000),
      entries:[{board:'TQOB',status:'ERROR',url:endpoint('TQOB'),error_type:'Exception'}]
    }]
  ]);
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
    DriveApp:{Access:{PRIVATE:'private'},getFolderById:id=>({
      getId:()=>id,getName:()=> 'Cloud ISS Pilot',getSharingAccess:()=> 'private'
    })},
    UrlFetchApp:{
      getRequest(url, options){previews.push(url);return {url,...options};},
      fetch(url, options){
        calls.push({url,options,locked,reserved:files.has('cloud-recovery-TQOB-start-v4.json')});
        throw Error('Address unavailable https://example.invalid PRIVATE');
      }
    },
    BIL_MARKET_FOLDER:'market',CLOUD_PILOT_FOLDER:'health',BIL_MARKET_BOARDS:boards,
    BIL_MARKET_MAX_BYTES:4194304,BIL_MARKET_ATTEMPT_KEY:'old-attempt',
    BIL_MARKET_TRIGGER_KEY:'old-trigger',BIL_MARKET_SCHEDULE_MARKER:'schedule',
    BIL_MARKET_TARGET:iso(oldStart),BIL_MARKET_DEADLINE:iso(oldStart+3600000),
    BIL_MARKET_HANDOFF:{},bilHandoffValid_:()=>true,bilMarketUrl_:endpoint,
    cloudPilotDates_:()=>['2030-01-03'],cloudPilotSelfTest_:()=>8,
    cloudPilotCalendar_:()=> 'WINDOW_OPEN',cloudArchiveSha256_(){},bilMarketInspect_(){},
    cloudArchiveFindOne_(_folder,name){
      if (!files.has(name)) return null;
      const text = JSON.stringify(files.get(name));
      return {getSize:()=>text.length,getBlob:()=>({getDataAsString:()=>text})};
    },
    bilMarketWriteNew_(_folder,name,data){
      assert.ok(!files.has(name));files.set(name,structuredClone(data));writes.push(name);
    }
  };
  vm.runInNewContext(source,ctx);
  return {ctx,files,timers,writes,traces,calls,previews,settings,
    due(){now=when;return {triggerUid:'clock-id'};}};
}

test('standalone module never requests market data without v3',()=>{
  const ctx = {};
  vm.runInNewContext(source,ctx);
  assert.throws(()=>ctx.v4Folders_(),/KEEP_PRIVATE_V3/);
});

test('read-only check prepares both URLs and skips an elapsed date',()=>{
  const {ctx,previews,writes,calls,timers} = sandbox();
  const plan=ctx.testCloudRecovery();
  assert.equal(plan.status,'RECOVERY_READY');
  assert.equal(plan.target_msk,'2030-01-03 10:20');
  assert.deepEqual(previews,[endpoint('TQOB'),endpoint('TQCB')]);
  assert.equal(writes.length+calls.length+timers.length,0);
  assert.throws(()=>ctx.v4Targets_(when-1),/NO_REVIEWED_DATE/);
});

for (const reason of ['ambiguous','inconsistent','handoff','changed-url','unverified-trigger']) {
  test('blocks installation when '+reason,()=>{
    const {ctx,files,timers,calls,settings}=sandbox();
    const prev=files.get('cloud-market-result-v1.json');
    if(reason==='ambiguous') files.delete('cloud-market-result-v1.json');
    if(reason==='inconsistent') prev.entries[0].http_status=200;
    if(reason==='handoff') ctx.bilHandoffValid_=()=>false;
    if(reason==='changed-url') ctx.bilMarketUrl_=()=> 'https://example.invalid/';
    if(reason==='unverified-trigger') settings.set('old-trigger','unreviewed');
    assert.throws(()=>ctx.installCloudRecoveryOnce());
    assert.equal(timers.length+calls.length,0);
  });
}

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
