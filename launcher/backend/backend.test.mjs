import assert from 'node:assert/strict';
import {test} from 'node:test';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {create,launchHost,setupPlan,trackDownload} from './real.mjs';
import {fileURLToPath} from 'node:url';

const windows = {skip:process.platform!=='win32'};
const sample=fileURLToPath(new URL('../../tools/cli/fixtures/Hello/',import.meta.url));
test('PowerShell exits without waiting for a detached process and reports errors',windows,async()=>{
  const profile=await fs.mkdtemp(path.join(os.tmpdir(),'lw-process-'));
  const start=Date.now();
  await launchHost(['-Command',"Start-Process powershell.exe -WindowStyle Hidden -ArgumentList '-NoProfile -Command Start-Sleep -Seconds 12'; Write-Output ok"],profile,'success');
  assert.ok(Date.now()-start<11000);
  assert.match(await fs.readFile(path.join(profile,'success.log'),'utf8'),/ok/);
  await assert.rejects(launchHost(['-Command',"Write-Error 'test failure';exit 1"],profile,'failure'),/test failure/);
});
test('profile isolation, project history and guardrails',windows,async()=>{
  const profile=await fs.mkdtemp(path.join(os.tmpdir(),'lw-profile-'));
  let b=await create({profile});
  try{
    const s=await b.call('state');
    assert.equal(s.demo,false);
    assert.equal(s.xcode.status,'stopped');
    assert.deepEqual(s.runs,[]);
    assert.deepEqual(s.projects,[]);
    await assert.rejects(b.call('license.accept'),/Read/);
    await assert.rejects(b.call('settings.set',{minutes:-1}),/Unsupported/);
    await assert.rejects(b.call('settings.set',{memoryGB:40}),/Unsupported/);
    await assert.rejects(b.call('does.not.exist'),/Unknown/);
    await assert.rejects(b.call('setup.xip',{path:sample}),/Choose/);
    await assert.rejects(b.call('storage.clearRuns'),/edited projects/);
    const item=await b.call('projects.add',{path:sample});
    await b.call('projects.add',{path:item.path});
    await b.close();
    b=await create({profile});
    const saved=await b.call('state');
    assert.equal(saved.projects.length,1);
    assert.equal(saved.projects[0].id,item.id);
    await b.call('projects.remove',{id:item.id});
    assert.ok((await fs.stat(item.path)).isDirectory());
    assert.equal((await b.call('state')).projects.length,0);
  }finally{await b.close()}
});

test('setup cancellation stops after the current check without installing',windows,async()=>{
  const profile=await fs.mkdtemp(path.join(os.tmpdir(),'lw-cancel-'));
  const b=await create({profile});
  try{
    const notices=[];
    let resolve;
    const done=new Promise(r=>{resolve=r});
    const unsub=b.on((event,data)=>{
      if(event==='toast')notices.push(data.text);
      if(event==='state'&&!data.setup.running)resolve();
    });
    await b.call('setup.run');
    assert.equal((await b.call('state')).setup.running,true);
    await b.call('setup.cancel');
    await b.call('setup.cancel');
    let timer;
    try{
      await Promise.race([done,new Promise((_,reject)=>{
        timer=setTimeout(()=>reject(Error('Setup did not acknowledge cancellation')),90000);
      })]);
    }finally{clearTimeout(timer);unsub()}
    assert.equal(notices.filter(t=>t.startsWith('Finishing')).length,1);
    assert.ok(notices.some(t=>t.startsWith('Setup stopped')));
    const s=await b.call('state');
    assert.equal(s.setup.running,false);
    assert.equal(s.xcode.status,'stopped');
    assert.deepEqual(s.runs,[]);
  }finally{await b.close()}
});

function freshSetup(overrides={},options={}){
  return setupPlan({xcodeMissing:true,xcode:['/root/missing'],macOSMissing:true,packagesMissing:true,
    wsl:[],presenter:[],emulator:[],bundle:true,...overrides},
    {storage:{drive:'C:',free:100*2**30},accepted:false,hasBundle:true,...options});
}
test('fresh setup queues the bundled components and waits for Xcode before macOS',()=>{
  const plan=freshSetup({wsl:['Run python3 tools/simulator/build_task_link_native.py from Ubuntu'],
    emulator:['/root/missing'],bundle:false},{missingBridge:true,presenter:'Install the Lumenwing Windows bridge in Test'});
  for(const name of ['wsl','emulator','presenter','system','license']){
    assert.equal(plan[name].status,'pending');
    assert.equal(plan[name].error,null);
  }
  assert.equal(plan.xcode.status,'needs');
  assert.match(plan.xcode.note,/Xcode_27.2.xip/);
  assert.equal(plan.system.note,'After Xcode');
});
test('space is checked at the Xcode step, including after a refresh',()=>{
  const storage={drive:'E:',free:2.5*2**30};
  const plan=freshSetup({},{storage});
  assert.equal(plan.xcode.status,'blocked');
  assert.match(plan.xcode.error,/12 GiB free on E: .*2.5 GiB/);
  assert.equal(plan.system.status,'pending');
  assert.equal(freshSetup({emulator:['missing']},{storage}).xcode.status,'needs');
  storage.free=12*2**30;
  assert.equal(freshSetup({},{storage}).xcode.status,'needs');
  assert.equal(freshSetup({},{storage,xip:'selected'}).xcode.status,'pending');
});
test('partial installs and mismatched dependencies retain their diagnostic errors',()=>{
  const plan=freshSetup({xcodeMissing:false,macOSMissing:false,emulator:['bad checksum'],wsl:['missing clang']},
    {presenter:'DLL mismatch'});
  assert.deepEqual(plan,{});
  const next=freshSetup({xcodeMissing:false,xcode:[],packagesMissing:false});
  assert.equal(next.system.status,'pending');
  assert.equal(next.system.note,'Download from Apple');
});

test('transfer samples once per second, excludes cache, handles stalls and stops cleanly',t=>{
  t.mock.timers.enable({apis:['setInterval']});
  let now=0;
  const events=[];
  const meter=trackDownload(e=>events.push(e),()=>now);
  const tick=()=>{now+=1000;t.mock.timers.tick(1000)};
  meter.line('bad response');
  meter.line('LW_RANGE 4 3 5 download');
  assert.equal(events.length,0);
  meter.line('LW_RANGE 0 1000 0 prepare');
  meter.line('LW_RANGE 400 1000 0 cache');
  tick();
  assert.equal(events.at(-1).speed,null);
  meter.line('LW_RANGE 400 1000 0 download');
  for(let i=1;i<=100;i++)meter.line('LW_RANGE '+(400+i)+' 1000 '+i+' download');
  assert.equal(events.length,2);
  tick();
  assert.equal(events.length,3);
  assert.equal(events.at(-1).speed,100);
  assert.equal(events.at(-1).eta,5);
  tick();tick();tick();
  assert.equal(events.at(-1).speed,0);
  assert.equal(events.at(-1).eta,null);
  meter.line('LW_RANGE 600 1000 200 download');
  tick();
  assert.equal(events.at(-1).speed,100);
  meter.line('LW_RANGE 600 1000 200 mount');
  tick();
  assert.equal(events.at(-1).speed,null);
  assert.equal(events.at(-1).eta,null);
  meter.line('LW_RANGE 1000 1000 600 stage');
  meter.finish('complete');
  const count=events.length;
  tick();
  meter.finish('failed');
  assert.equal(events.length,count);
  assert.equal(events.at(-1).phase,'complete');
  assert.equal(events.at(-1).done,1000);
  assert.equal(new Set(events.map(e=>e.id)).size,1);
});
test('failed and cancelled downloads finish once with the last known count',()=>{
  for(const phase of ['failed','cancelled']){
    const events=[];
    const meter=trackDownload(e=>events.push(e));
    meter.line('LW_RANGE 0 1000 0 prepare');
    meter.line('LW_RANGE 300 1000 200 download');
    meter.finish(phase);
    assert.equal(events.at(-1).phase,phase);
    assert.equal(events.at(-1).done,300);
    assert.equal(events.at(-1).speed,null);
  }
});
