import { createInterface } from 'node:readline';
import { execFile, spawn } from 'node:child_process';
import { promisify } from 'node:util';
import { randomUUID, createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
const root=fileURLToPath(new URL('../../',import.meta.url));
const exec=promisify(execFile);
const win=(file,args,opts={})=>exec(file,args,{cwd:root,windowsHide:true,timeout:65000,maxBuffer:2**21,...opts}).then(r=>r.stdout.trim());
const psEnv=()=>({...process.env,PSModulePath:path.join(process.env.SystemRoot,'System32','WindowsPowerShell','v1.0','Modules')});
// Detached wsl.exe can keep a pipe open long after PowerShell exits. Use a file
// handle and watch the parent exit so startup never waits for Xcode to quit.
export async function launchHost(args,profile,id){
  const file=path.join(profile,id+'.log');
  const handle=await fs.open(file,'wx');
  let code;
  try {
    code=await new Promise((resolve,reject)=>{
      const p=spawn('powershell.exe',['-NoProfile','-NoLogo','-NonInteractive',...args],{
        cwd:root,windowsHide:true,stdio:['ignore',handle.fd,handle.fd],env:psEnv()
      });
      p.once('error',reject);
      p.once('exit',resolve);
    });
  } finally {await handle.close()}
  if(code!==0)throw Error((await tail(file,1200)).trim()||'PowerShell startup failed.');
}
const ps=(args,opts)=>win('powershell.exe',['-NoLogo','-NoProfile','-NonInteractive',...args],{...opts,env:psEnv()});
const distro='Ubuntu-24.04', wslroot='\\\\wsl.localhost\\'+distro+'\\root\\';
const linux=p=>{
  if(!/^[a-z]:\\/i.test(p)) throw Error('Use a local Windows drive.');
  return '/mnt/'+p[0].toLowerCase()+p.slice(2).replaceAll('\\','/');
};
const runtime=(args,opts)=>win('wsl.exe',['-d',distro,'-u','root','--exec','python3','-B',linux(path.join(root,'launcher/backend/runtime.py')),...args],opts).then(JSON.parse);
const read=async p=>JSON.parse((await fs.readFile(p,'utf8')).replace(/^\uFEFF/,''));
const exists=async p=>!!(await fs.stat(p).catch(()=>null))?.isFile();
const digest=async p=>createHash('sha256').update(await fs.readFile(p)).digest('hex');

const phaseNames=['host','kernel','cache','frameworks','appkit','window'];
const stopped=()=>({status:'stopped',phase:null,progress:0,started:null,run:null,project:null,windows:0,error:null,icon:null,phases:phaseNames.map(id=>({id,status:'waiting',ms:null}))});
const cleanError=e=>String(e.stderr||e.message||e).trim().slice(-450);
const bridge='xnu_m2v_before_gpu_present.dll';
const manifest=await read(path.join(root,'launcher/backend/native-27.2.json'));
const expected=manifest['windows/'+bridge];
async function wslDrive(){
  const output=await ps(['-Command',String.raw`$d=Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss' | Get-ItemProperty | Where-Object DistributionName -eq Ubuntu-24.04
if($d.Version -eq 2 -and $d.BasePath -match '([A-Za-z]:)\\'){ $Matches[1] }`]);
  if(!/^[a-z]:$/i.test(output))throw Error('Check the Ubuntu-24.04 WSL 2 install location.');
  return output+'\\';
}
const flagKeys=['services','filePanels','prestart','reuseCaches','gpuPresent'];
const ranges={minutes:[5,600],memoryGB:[4,12],keepRuns:[1,100]};
function settings(base,patch){
  const next=structuredClone(base);
  for(const [k,v] of Object.entries(patch)){
    if(k==='paths'){
      for(const [key,p] of Object.entries(v)){
        if(p===base.paths[key])continue;
        if(!['runs','bin'].includes(key))throw Error('This runtime requires its Xcode and macOS files in the WSL installation directories.');
        if(typeof p!=='string'||!/^[a-z]:\\/i.test(p)||/[\r\n"]/.test(p))throw Error('Choose a local Windows folder.');
        next.paths[key]=path.resolve(p);
      }
    }else if(flagKeys.includes(k)&&typeof v==='boolean')next[k]=v;
    else if(Object.hasOwn(ranges,k)&&Number.isInteger(v)&&v>=ranges[k][0]&&v<=ranges[k][1])next[k]=v;
    else if(k==='appearance'&&['dark','light'].includes(v)||k==='windows'&&['separate','single','first'].includes(v))next[k]=v;
    else if(k==='cpu'&&v==='dynarmic')next.cpu=v;
    else throw Error(k==='cpu'?'This Xcode package currently requires Dynarmic.':'Unsupported setting: '+k);
  }
  if(!next.services)next.filePanels=false;
  if(next.gpuPresent)throw Error('GPU presentation needs a separate, unverified DLL pair.');
  return next;
}
async function tail(file,limit=32768){
  let f;
  try{
    f=await fs.open(file,'r');
    const size=(await f.stat()).size;
    const buf=Buffer.alloc(Math.min(size,limit));
    await f.read(buf,0,buf.length,size-buf.length);
    return buf.toString('utf8');
  }catch{return ''}finally{await f?.close()}
}
// Separate pending work from failed checks. An existing partial install
// is never classified as a fresh destination.
const helperOnly=h=>h.wsl.length===1&&h.wsl[0].startsWith('Run python3 tools/simulator/build_task_link_native.py');
const xipMinimum=12*2**30;
export function setupPlan(h,{hasBundle,missingBridge,presenter,accepted,xip,storage}){
  const plan={};
  const pending=(id,note,status='pending')=>{plan[id]={status,note,error:null,progress:0}};
  if(hasBundle&&!h.depsMissing&&helperOnly(h))pending('wsl','Build local helpers');
  if(hasBundle&&!h.bundle&&!h.depsMissing&&h.emulator.length)pending('emulator','Included in launcher');
  if(hasBundle&&((missingBridge&&presenter?.startsWith('Install the Lumenwing Windows bridge'))||
      (!h.bundle&&h.presenter.length&&presenter===h.presenter[0])))pending('presenter','Included in launcher');
  if(h.xcodeMissing){
    pending('xcode',xip?'Archive selected':'Choose Xcode_27.2.xip',xip?'pending':'needs');
    if(h.macOSMissing&&h.packagesMissing)pending('system','After Xcode');
    if(!accepted)pending('license','After installation');
  }else if(!h.xcode.length){
    if(h.macOSMissing)pending('system','Download from Apple');
    if(!accepted&&plan.system)pending('license','After installation');
  }
  if(h.xcodeMissing&&storage.free<xipMinimum&&!h.wsl.length&&!h.emulator.length&&!presenter){
    const free=(storage.free/2**30).toFixed(1);
    plan.xcode={status:'blocked',progress:0,note:'More space needed',
      error:'Extracting Xcode_27.2.xip needs 12 GiB free on '+storage.drive+' ('+free+' GiB available). Free space, then check again.'};
  }
  return plan;
}
// Sample the latest byte counters once a second, independently of the
// downloader's chunk frequency. A quiet connection must also update the UI.
export function trackDownload(publish, clock=()=>performance.now()){
  const id=randomUUID();
  let current, samples=[], lastByte, timer, finished=false;
  function tick(end){
    if(!current||finished)return;
    const now=clock();
    const {done,total,network,phase}=current;
    let speed=null,eta=null;
    if(!end&&phase==='download'){
      samples.push({now,network});
      while(samples.length>5)samples.shift();
      const first=samples[0];
      const elapsed=now-first.now;
      if(now-lastByte>=3000){
        speed=0;
        samples=[{now,network}];
      }else if(elapsed>=500&&network>first.network){
        speed=Math.round(1000*(network-first.network)/elapsed);
        if(speed>0&&done<total)eta=Math.ceil((total-done)/speed);
      }
    }
    publish({id,t:Date.now(),done,total,phase:end||phase,speed,eta});
  }
  return {
    line(line){
      if(finished)return;
      const m=/^LW_RANGE (\d+) (\d+) (\d+) (prepare|download|cache|mount|stage)$/.exec(line);
      if(!m)return;
      const [done,total,network]=m.slice(1,4).map(Number);
      const phase=m[4];
      if(![done,total,network].every(Number.isSafeInteger)||total<=0||network>done||done>total)return;
      if(current&&(current.total!==total||current.done>done||current.network>network))return;
      const now=clock();
      if(current?.phase!==phase){
        samples=[{now,network}];
        lastByte=now;
      }else if(network>current.network)lastByte=now;
      current={done,total,network,phase};
      if(!timer){
        tick();
        timer=setInterval(tick,1000);
      }
    },
    finish(status){
      if(finished)return;
      clearInterval(timer);
      tick(status);
      finished=true;
    }
  };
}

export async function available(){return process.platform==='win32'}
export async function create({profile=process.env.LUMENWING_PROFILE||path.join(process.env.LOCALAPPDATA,'Lumenwing','launcher')}={}){
  await fs.mkdir(profile,{recursive:true});
  const cfg=path.join(profile,'settings.json');
  const data=await read(cfg).catch(e=>{if(e.code!=='ENOENT')throw e;return {}});
  const local=await read(path.join(process.env.LOCALAPPDATA,'Lumenwing','runtime.json')).catch(e=>{if(e.code!=='ENOENT')throw e;return {}});
  const packaged=path.join(root,'runtime');
  const installed=path.join(process.env.LOCALAPPDATA,'Lumenwing','native-27.2-v002');
  // A saved profile may still point to the previous default DLL directory.
  if(data.settings?.paths?.bin===path.join(process.env.LOCALAPPDATA,'Lumenwing','native-27.2')){
    delete data.settings.paths.bin;
  }
  const hasBundle=await exists(path.join(packaged,'windows',bridge));
  const defaults={appearance:'light',windows:'separate',cpu:'dynarmic',memoryGB:8,minutes:60,services:true,filePanels:false,
    prestart:true,reuseCaches:true,gpuPresent:false,keepRuns:10,paths:{xcode:wslroot+'macrun-apps\\Xcode27_2',system:wslroot+'macrun-tools\\os-files-27.2',
    runs:path.resolve(root,'../lumenwing-runs'),bin:process.env.LUMENWING_BIN||(hasBundle||await exists(path.join(installed,bridge))?installed:null)||local.bin||path.join(root,'build')}};
  const S={demo:false,version:{lumenwing:'0.0.2',xcode:'27.2',build:null},host:{cpu:os.cpus()[0]?.model,threads:os.cpus().length,memory:os.totalmem(),gpu:null,wsl:null},
    ready:false,setup:{running:false,xip:data.xip||null,steps:['wsl','emulator','presenter','xcode','system','license'].map(id=>({id,status:'missing',progress:0,done:0,total:0,error:null}))},
    license:{accepted:false},xcode:data.active||stopped(),projects:data.projects||[],runs:data.runs||[],settings:settings(defaults,data.settings||{}),
    storage:{drive:'C:',xcode:0,system:0,runs:0,derived:0,free:0}};
  const listeners=new Set();
  let hardware,shownLicense=null,monitor,closed=false,writing=Promise.resolve(),busy=false,cancelSetup=false,requestStop=false,previous,phaseStart,activeLog=[],viewerError=null,lastLog='',launching=false;
  const emit=(type,value)=>{if(!closed)for(const f of listeners)f(type,structuredClone(value))};
  const send=()=>emit('state',S);
  function save(){
    const payload=JSON.stringify({settings:S.settings,xip:S.setup.xip,license:data.license,projects:S.projects,runs:S.runs,
      active:['starting','running','stopping'].includes(S.xcode.status)?S.xcode:null},null,2);
    writing=writing.catch(()=>{}).then(async()=>{const temp=cfg+'.'+randomUUID();await fs.writeFile(temp,payload,{flag:'wx'});await fs.rename(temp,cfg)});
    return writing;
  }
  const runDir=id=>{
    if(!/^lw-[0-9a-f-]{36}$/.test(id))throw Error('Invalid session name.');
    const dir=S.runs.find(r=>r.id===id)?.runRoot||S.settings.paths.runs;
    return path.join(dir,'live',id);
  };
  function log(src,text,level='info'){
    const line={t:Date.now(),src,text,level};
    activeLog.push(line);if(activeLog.length>2000)activeLog.shift();
    emit('log',{run:S.xcode.run,lines:[line]});
  }
  function step(id,problem,needs=false){
    const st=S.setup.steps.find(x=>x.id===id);
    st.note=null;st.error=problem||null;st.status=problem?(needs?'needs':'failed'):'done';st.progress=problem?0:1;
  }
  async function scan(){
    let problem=null;
    try{hardware=await runtime(['probe']);S.host.wsl='Ubuntu 24.04';}
    catch(e){hardware=null;problem='Check Ubuntu-24.04 in WSL 2. '+cleanError(e)}
    const prerequisite=hardware?.wsl?.length||hardware?.depsMissing;
    step('wsl',problem||(prerequisite&&(!helperOnly(hardware)||hardware.depsMissing)?
      'Run Install.ps1 from the extracted ZIP. Missing '+(hardware.wsl.join(', ')||'Python CPU bindings'):hardware.wsl.join(', ')));
    if(!hardware){for(const id of ['emulator','presenter','xcode','system','license'])step(id,'Waiting for Ubuntu-24.04.',true);S.ready=false;S.license.accepted=false;return}
    S.version.build=hardware.build;
    let presenter=hardware.presenter[0];
    const bin=S.settings.paths.bin;
    const dll=path.join(bin,bridge);
    const missingBridge=!await exists(dll);
    if(missingBridge)presenter=hasBundle?'Install the Lumenwing Windows bridge in '+bin:
      'Extract the entire Windows ZIP and run Install.ps1. Missing Windows bridge in '+bin;
    else if(await digest(dll)!==expected)presenter='The Windows bridge differs from the v0.0.2 package.';
    else if(S.settings.windows!=='separate'){
      const viewer='macrun_native_viewer_direct.dll';
      if(!await exists(path.join(bin,viewer))||await digest(path.join(bin,viewer))!==manifest['windows/'+viewer])
        presenter='Single-window viewer DLL is missing or differs from the v0.0.2 package.';
    }
    try{await win('python',['-c','import sys;sys.exit(sys.version_info<(3,11))'])}
    catch{presenter='Install Python 3.11 or later for Windows and add it to PATH.'}
    step('presenter',presenter);step('emulator',hardware.emulator[0]);
    step('xcode',hardware.xcode[0]);
    if(hardware.xcode.length&&!hardware.xcodeMissing)
      step('xcode','The existing Xcode installation is incomplete or the wrong version. Expected Xcode 27.2 (27B51). '+hardware.xcode[0]);
    step('system',hardware.system.includes('iOS 27.2 simulator (24B8117)')&&!hardware.macOSMissing&&!hardware.packagesMissing?
      'Run Install.ps1 to install the iOS runtime required by Xcode services.':hardware.system[0]);
    for(const [id,total] of [['xcode',10348922356],['system',29604000000]]){
      const st=S.setup.steps.find(x=>x.id===id);
      st.total=total;st.done=st.status==='done'?total:0;
    }
    S.license.accepted=!!(hardware.license&&(hardware.accepted||hardware.license===data.license));
    step('license',S.license.accepted?null:'Read the Xcode licence.',true);
    S.ready=false;
    try{
      const drive=await wslDrive();
      const volume=await fs.statfs(drive);
      S.storage.drive=drive.slice(0,2);
      S.storage.free=Math.min(volume.bavail*volume.bsize,hardware.free);
      const plan=setupPlan(hardware,{hasBundle,missingBridge:missingBridge&&bin===installed,presenter,
        accepted:S.license.accepted,xip:S.setup.xip,storage:S.storage});
      for(const st of S.setup.steps)if(plan[st.id])Object.assign(st,plan[st.id]);
      S.ready=S.setup.steps.every(s=>s.status==='done');
    }catch(e){step('wsl',cleanError(e));S.ready=false;S.storage.free=0}
    const inventory=hardware.sizes;
    if(inventory){
      S.storage.xcode=inventory['/root/macrun-apps/Xcode27_2/Xcode.app']?.logicalBytes||0;
      S.storage.system=Object.entries(inventory).filter(([p])=>p.startsWith('/root/macrun-tools/')).reduce((n,[,e])=>n+e.logicalBytes,0);
    }
  }
  async function installMacOS(st){
    const cancel=path.join(profile,'cancel-'+randomUUID());
    const tools='/root/macrun-tools';
    const args=['-d',distro,'-u','root','--exec','env',
      'PATH='+tools+'/ipsw-v3.1.741:'+tools+'/apfs-fuse/build:/usr/bin:/bin:/usr/sbin:/sbin',
      'python3','-B',linux(path.join(root,'launcher/backend/restore.py')),'--download','--cancel',linux(cancel)];
    const child=spawn('wsl.exe',args,{cwd:root,windowsHide:true,stdio:['ignore','pipe','pipe']});
    let errors='',signal;
    child.stderr.setEncoding('utf8').on('data',data=>{errors=(errors+data).slice(-1200)});
    const lines=createInterface({input:child.stdout});
    const meter=trackDownload(transfer=>{
      S.setup.transfer=transfer;
      st.done=transfer.done;
      st.total=transfer.total;
      st.progress=Math.min(0.99,st.done/st.total);
      send();
    });
    let result='failed';
    lines.on('line',meter.line);
    const timer=setInterval(()=>{
      if((cancelSetup||closed)&&!signal)
        signal=fs.writeFile(cancel,'stop',{flag:'wx'}).catch(err=>log('host',cleanError(err),'warn'));
    },250);
    try{
      const code=await new Promise((resolve,reject)=>{
        child.once('error',reject);
        child.once('close',resolve);
      });
      if(code!==0&&!cancelSetup&&!closed)throw Error(errors.trim()||'macOS restore failed.');
      result=code===0?'complete':'cancelled';
    }finally{
      clearInterval(timer);
      meter.finish(result);
      delete S.setup.transfer;
      lines.close();
      if(signal){await signal;await fs.rm(cancel,{force:true})}
    }
  }

  async function setup(){
    if(S.setup.running||launching||!['stopped','crashed'].includes(S.xcode.status))return;
    let stage='xcode';
    cancelSetup=false;S.setup.running=true;send();
    try{
      await scan();
      if(cancelSetup||closed)return;
      if(hardware?.active?.length){
        emit('toast',{kind:'error',text:'Close the running guest before setup.'});return;
      }
      if(hasBundle&&hardware&&!hardware.depsMissing&&helperOnly(hardware)){
        stage='wsl';
        const st=S.setup.steps[0];
        st.status='running';st.note=null;st.error=null;send();
        await win('wsl.exe',['-d',distro,'-u','root','--exec','python3','-B',linux(path.join(root,'tools/simulator/build_task_link_native.py'))],{timeout:180000});
        await scan();
        if(cancelSetup||closed)return;
      }
      if(!hardware||S.setup.steps[0].status!=='done'){
        emit('toast',{kind:'error',text:'Run Install.ps1 from the extracted ZIP first. See START-HERE.txt.'});
        return;
      }
      if(hasBundle&&(!hardware.bundle||hardware.emulator.length||hardware.presenter.length||!await exists(path.join(installed,bridge)))){
        stage='emulator';
        const st=S.setup.steps.find(x=>x.id===stage);
        st.status='running';st.note=null;st.error=null;send();
        await ps(['-File',path.join(root,'launcher/install-runtime.ps1'),'-Bundle',packaged],{timeout:600000});
        await scan();
        if(cancelSetup||closed)return;
        if(!hardware||hardware.emulator.length||hardware.presenter.length||S.setup.steps.find(s=>s.id==='presenter').status!=='done')return;
      }
      if(S.setup.steps.some(s=>['presenter','emulator'].includes(s.id)&&s.status!=='done')){
        emit('toast',{kind:'error',text:'Resolve the native runtime checks before importing Apple files. See launcher/backend/SETUP.md.'});
        return;
      }
      if(hardware?.xcodeMissing&&S.setup.xip){
        stage='xcode';
        if(S.storage.free<xipMinimum)throw Error('Extraction needs at least 12 GiB free on the WSL host drive.');
        const st=S.setup.steps.find(x=>x.id==='xcode');st.status='running';st.note=null;st.error=null;send();
        await runtime(['install',linux(S.setup.xip)],{timeout:7200000});
        await scan();
        if(cancelSetup||closed)return;
      }
      if(hardware?.packagesMissing&&!hardware.xcode.length){
        stage='system';
        if(S.storage.free<1024**3)throw Error('Free at least 1 GiB before staging the Xcode packages.');
        const st=S.setup.steps.find(x=>x.id===stage);
        st.status='running';st.note=null;st.error=null;send();
        await runtime(['packages'],{timeout:1800000});
        await scan();
        if(cancelSetup||closed)return;
      }
      if(hardware?.macOSMissing&&!hardware.xcode.length&&!hardware.packagesMissing&&
         !hardware.active.length&&!hardware.emulator.length&&!hardware.presenter.length){
        stage='system';
        if(S.storage.free<40*2**30)throw Error('macOS import needs 40 GiB free on the WSL host drive.');
        const st=S.setup.steps.find(x=>x.id===stage);
        st.status='running';st.note=null;st.error=null;st.progress=0;send();
        await installMacOS(st);
        await scan();
        if(cancelSetup||closed)return;
      }
      const next=S.setup.steps.find(x=>x.status!=='done');
      if(next?.status==='failed'&&!['license','xcode'].includes(next.id))
        emit('toast',{kind:'error',text:'See launcher/backend/SETUP.md to finish '+next.id+' setup. '+next.error});
    }catch(e){
      // Let the next Choose action replace a stale or invalid input archive.
      if(stage==='xcode'&&S.setup.xip&&!hardware?.build){
        S.setup.xip=null;
        try{await save()}catch(err){log('host',cleanError(err),'warn')}
      }
      step(stage,cleanError(e));S.ready=false;
    }finally{
      S.setup.running=false;
      if(cancelSetup)emit('toast',{kind:'info',text:'Setup stopped. Completed files were kept.'});
      cancelSetup=false;send();
    }
  }
  async function project(p){
    if(typeof p!=='string'||!/^[a-z]:\\/i.test(p)||/[\r\n"]/.test(p))throw Error('Choose a local .xcodeproj directory.');
    const full=path.resolve(p), folder=/\.xcodeproj$/i.test(full)?path.dirname(full):full;
    if(folder===path.parse(full).root)throw Error('Use a dedicated project folder.');
    const children=await fs.readdir(folder,{withFileTypes:true});
    const names=children.filter(e=>e.isDirectory()&&/\.xcodeproj$/i.test(e.name));
    if(names.length!==1)throw Error('Choose a folder with exactly one .xcodeproj. Standalone packages and workspaces are not supported yet.');
    const file=path.join(folder,names[0].name);
    if(/\.xcodeproj$/i.test(full)&&file.toLowerCase()!==full.toLowerCase())throw Error('Select the existing project.');
    if(!await exists(path.join(file,'project.pbxproj')))throw Error('Missing project.pbxproj.');
    const item=S.projects.find(e=>e.path===file)||{id:randomUUID(),name:path.basename(file,'.xcodeproj'),path:file,kind:'project'};
    item.opened=Date.now();S.projects=[item,...S.projects.filter(x=>x.id!==item.id)].slice(0,40);await save();send();return item;
  }
  function phase(id){
    const x=S.xcode, i=phaseNames.indexOf(id);
    if(i<=phaseNames.indexOf(x.phase))return;
    const now=Date.now();
    for(const [n,p] of x.phases.entries()){
      if(n<i){if(p.status==='running')p.ms=now-(phaseStart||x.started);p.status='done'}
      if(n===i)p.status='running';
    }
    phaseStart=now;x.phase=id;x.progress=(i+1)/7;send();
  }
  async function finish(reason,error=null){
    clearInterval(monitor);
    const x=S.xcode;
    if(!x.run||!['starting','running','stopping'].includes(x.status))return;
    S.runs.unshift({id:x.run,started:x.started,ended:Date.now(),project:x.project,runRoot:S.settings.paths.runs,end:reason});
    S.runs=S.runs.slice(0,S.settings.keepRuns);
    log('host',error||'Session ended.',error?'error':'info');
    S.xcode={...stopped(),status:error?'crashed':'stopped',error,run:x.run};
    await save();send();emit('stats',null);if(error)emit('toast',{kind:'error',text:error});
  }
  async function tick(){
    if(busy||closed)return;
    busy=true;
    try{
      const x=S.xcode, id=x.run, dir=runDir(id);
      const control=await read(path.join(dir,'labelled-live-processes.json')).catch(()=>null);
      const source=control?.source;
      if(!control){
        if(!launching&&Date.now()-x.started>90000)await finish('crashed','No guest process receipt. Check launch.stderr.txt.');
        return;
      }
      if(!/^\/root\/macrun-prof\/macrun-xcode-scroll-trace-[a-zA-Z0-9_-]+$/.test(source))throw Error('Invalid guest path.');
      const src=wslroot+source.slice(6).replaceAll('/','\\');
      const [info,frames,out,err]=await Promise.all([runtime(['stats',id,source]),tail(path.join(dir,'presentation.jsonl'),65536),
        tail(path.join(dir,'launch.stdout.txt'),1500),tail(path.join(dir,'launch.stderr.txt'),1000)]);
      const boot=info.phases||[];
      if(x!==S.xcode)return;
      if(!info.alive&&info.foreign){
          if(!x.error){x.error='This guest belongs to a different launcher folder. Open the original launcher to manage it.';send()}
          return;
      }
      if(!info.alive){
        if(requestStop||x.status==='stopping')await finish(requestStop==='kill'?'killed':'quit');
        else if(/source_exit 0\b/.test(out))await finish('quit');
        else await finish('crashed',err.trim().slice(-250)||'The guest exited. Check the run logs.');
        return;
      }
      if(!viewerError&&!requestStop&&x.status!=='stopping'&&/Native Windows direct renderer exit [1-9]/.test(out)){
        const detail=await tail(path.join(dir,'server.stderr.txt'),1024);
        viewerError='Windows viewer exited. The guest may still be running. Export saved edits before stopping. '+detail.trim().split('\n').pop().slice(-220);
        x.error=viewerError;log('window',viewerError,'error');send();emit('toast',{kind:'error',text:viewerError});
      }
      if(requestStop){const op=requestStop;await runtime([op,id]);if(requestStop===op)requestStop=false;return}
      if(x.status==='stopping')return;
      if(x.status==='starting'){
        if(x.phase==='host'){
          log('kernel','Guest process started.');
          if(x.project)log('host','Your editable copy is under '+src+'\\home\\private\\var\\root\\dev');
        }
        phase('kernel');
        if(boot.includes('loader_constructed'))phase('cache');
        if(boot.includes('loader_initialized'))phase('frameworks');
        if(boot.includes('guest_started'))phase('appkit');
        if(out.includes('Xcode window ready'))phase('window');
      }
      const line=out.trim().split('\n').pop();
      if(line&&line!==lastLog&&!line.startsWith('{')){lastLog=line;log(x.phase||'window',line)}
      const frame=frames.trim().split('\n').reverse().map(v=>{try{return JSON.parse(v)}catch{return null}})
        .find(r=>r?.source_epoch_verified&&r.drawn_qpc_ns&&r.source_alive&&r.source==='guest');
      if(frame&&x.status==='starting'&&out.includes('Xcode window ready')){
        phase('window');x.status='running';x.progress=1;x.phase=null;x.windows=1;
        x.phases.at(-1).status='done';x.phases.at(-1).ms=Date.now()-phaseStart;
        log('window','Xcode drew its first frame.');await save();send();
      }
      const now=Date.now(),seq=frame?.presentation_sequence||0;
      if(previous&&x.status==='running'){
        const dt=Math.max(1,now-previous.time);
        emit('stats',{cpu:Math.max(0,Math.min(100,Math.round((info.cpu-previous.cpu)/(10*dt*S.host.threads)))),
          memory:info.memory,memoryLimit:S.settings.memoryGB*2**30,threads:info.threads,
          latency:null,fps:Math.max(0,Math.round(1000*(seq-previous.seq)/dt))});
      }
      previous={time:now,cpu:info.cpu,seq};
    }catch(e){log('host',cleanError(e),'warn')}finally{busy=false}
  }
  function watch(){clearInterval(monitor);monitor=setInterval(tick,3500);tick()}
  async function launch(p){
    if(S.setup.running||launching||['running','starting','stopping'].includes(S.xcode.status))throw Error('Close the current Xcode session first.');
    launching=true;
    try{
      await scan();send();
      if(!S.ready)throw Error('Finish setup first.');
      if(hardware.active?.length)throw Error('Another launcher profile already has Xcode open. Close it there first.');
      if(S.storage.free<800*2**20)throw Error('Low disk space. Free space on the WSL host drive first.');
      const item=p?await project(p):null;
      const name='lw-'+randomUUID(), opts=S.settings;
      const args=['-File',path.join(root,'tools/live/xcode-live.ps1'),'-Name',name,'-RunRoot',opts.paths.runs,'-BinDir',opts.paths.bin,
        '-Minutes',String(opts.minutes),'-MemoryGB',String(opts.memoryGB),'-BootTiming','-BatchTaskLinks','-SwiftInline','-RenderBatchSize','32',
        '-BackendDirectory',hardware.cpu];
      if(hardware.accepted||data.license===hardware.license)args.push('-AcceptXcodeLicense');
      if(hardware.bundle)args.push('-PackagedRuntime');
      if(hardware.cachedSweep)args.push('-CachedTaskLinkSweep');
      if(hardware.kernel)args.push('-CompiledKernelDirectory',hardware.kernel);
      if(hardware.quantum)args.push('-NativeQuantumLibrary',hardware.quantum);
      if(opts.windows==='single')args.push('-Desktop');
      if(opts.windows==='first')args.push('-FirstWindowOnly');
      if(opts.services)args.push('-SystemServices');
      if(opts.filePanels)args.push('-FilePanelService');
      if(opts.appearance==='dark')args.push('-Dark');
      if(opts.prestart)args.push('-PrestartRenderer');
      if(opts.reuseCaches){
        args.push('-ReuseSdkCache');
        if(hardware.index)args.push('-IndexCacheSourceDirectory',hardware.index,'-SdkModuleSourceDirectory',hardware.index);
      }
      const prefs=process.env.LUMENWING_PREFERENCES_SOURCE;
      if(prefs&&/^\/root\/macrun-prof\/macrun-xcode-scroll-trace-[A-Za-z0-9_-]+$/.test(prefs))args.push('-PreferencesSourceDirectory',prefs);
      if(item)args.push('-ProjectFolder',path.dirname(item.path));
      S.xcode={...stopped(),status:'starting',run:name,started:Date.now(),project:item?.name||null,projectPath:item?.path||null};
      activeLog=[];viewerError=null;lastLog='';previous=null;requestStop=false;phase('host');
      await save();log('host','Starting the Windows viewer and WSL guest.');
      if(item)emit('toast',{kind:'info',text:'Xcode edits a session copy. Its path will appear in the log.'});
      try{await launchHost(args,profile,name);if(!closed)watch()}
      catch(e){await finish('crashed',cleanError(e));throw e}
    }finally{launching=false}
  }
  async function stop(action){
    const x=S.xcode;
    if(!['running','starting','stopping'].includes(x.status))return;
    requestStop=action;x.status='stopping';send();await save();if(!launching)await tick();
  }
  async function show(){
    if(viewerError)throw Error(viewerError);
    if(S.xcode.status!=='running')throw Error('Xcode has no visible window yet.');
    const pid=(await read(path.join(runDir(S.xcode.run),'processes.json'))).server_pid;
    if(!Number.isSafeInteger(pid)||pid<=0)throw Error('Invalid viewer PID.');
    await ps(['-Command',"$p=Get-Process -Id "+pid+" -ErrorAction Stop;if(!$p.MainWindowHandle -or !(New-Object -ComObject WScript.Shell).AppActivate($p.Id)){throw 'Unable to focus the viewer'}"]);
  }
  const methods={
    state:()=>structuredClone(S),
    'setup.run':()=>{void setup()},
    'setup.cancel':()=>{
      if(!S.setup.running||cancelSetup)return;
      cancelSetup=true;
      emit('toast',{kind:'info',text:'Finishing the current step before stopping setup.'});
    },
    'setup.xip':async({path:p})=>{
      if(typeof p!=='string'||!/^[a-z]:\\/i.test(p)||path.basename(p).toLowerCase()!=='xcode_27.2.xip'||!await exists(p))throw Error('Choose the Xcode_27.2.xip file from Apple.');
      if(S.setup.running)throw Error('Setup is already running.');
      if(!hardware?.xcodeMissing)throw Error('Check the current Xcode installation before choosing an archive. Existing files will be preserved.');
      S.setup.xip=p;await save();void setup();
    },
    'license.text':async()=>{const text=await runtime(['license']);if(!text.trim())throw Error('No licence text.');shownLicense=hardware?.license;return text},
    'license.accept':async()=>{if(!shownLicense||shownLicense!==hardware?.license)throw Error('Read the installed Xcode licence first.');
      data.license=shownLicense;await save();await scan();send()},
    'xcode.launch':({project})=>launch(project),
    'xcode.open':({project})=>!project||[S.xcode.projectPath,S.xcode.projectPath&&path.dirname(S.xcode.projectPath)].some(p=>p&&p.toLowerCase()===path.resolve(project).toLowerCase())?show():launch(project),
    'xcode.stop':()=>stop('stop'),'xcode.kill':()=>stop('kill'),'xcode.show':show,
    'xcode.verify':async()=>{const r=await runtime(['verify'],{timeout:600000});await scan();send();return {...r,ok:r.ok&&S.ready,error:r.errors[0]||S.setup.steps.find(s=>s.error)?.error||null}},
    'projects.export':async({id=S.xcode.run||S.runs[0]?.id})=>{
      const active=['starting','running','stopping'].includes(S.xcode.status);
      const entry=active&&S.xcode.run===id?S.xcode:S.runs.find(r=>r.id===id);
      if(!entry?.project)throw Error('Choose a session launched with a project.');
      const dir=runDir(id);
      const record=await read(path.join(dir,'labelled-live-processes.json'));
      if(record.output!=='/root/macrun-prof/xcode-'+id)throw Error('Session receipt mismatch.');
      const zip=path.join(dir,'project-'+randomUUID()+'.zip');
      const r=await runtime(['export',record.source,linux(zip),entry.project],{timeout:900000});
      return {...r,path:zip};
    },
    'projects.add':({path})=>project(path),
    'projects.remove':async({id})=>{S.projects=S.projects.filter(p=>p.id!==id);await save();send()},
    'runs.log':async({id})=>{
      if(id===S.xcode.run&&activeLog.length)return structuredClone(activeLog);
      const entry=S.runs.find(r=>r.id===id);
      if(!entry||!/^lw-[0-9a-f-]+$/.test(id))return [];
      const lines=[];
      for(const f of ['launch.stdout.txt','launch.stderr.txt','server.stderr.txt']){
        for(const line of (await tail(path.join(runDir(id),f))).split('\n')){
          if(line.trim()&&!line.startsWith('{'))lines.push({src:'host',t:entry.started,level:f.includes('stderr')?'warn':'info',text:line.slice(0,600)});
        }
      }
      return lines;
    },
    'runs.remove':async({id})=>{S.runs=S.runs.filter(r=>r.id!==id);await save();send()},
    'settings.set':async patch=>{
      if(launching||S.setup.running||['running','starting','stopping'].includes(S.xcode.status))throw Error('Change runtime settings between sessions.');
      const next=settings(S.settings,patch);
      for(const run of S.runs)run.runRoot??=S.settings.paths.runs;
      S.settings=next;await save();await scan();send();
    },
    'storage.refresh':async()=>{
      await scan();
      if(hardware){
        const ids=new Set(S.runs.map(r=>r.id));
        if(S.xcode.run)ids.add(S.xcode.run);
        let windowsBytes=0;
        const sources=[];
        for(const id of ids){
          const dir=runDir(id);
          const rec=await read(path.join(dir,'labelled-live-processes.json')).catch(()=>null);
          if(rec?.source&&rec.output==='/root/macrun-prof/xcode-'+id)sources.push(rec.source);
          for(const location of [dir,path.join(dir,'snapshots')]){
            for(const f of await fs.readdir(location,{withFileTypes:true}).catch(()=>[])){
              if(f.isFile())windowsBytes+=(await fs.stat(path.join(location,f.name)).catch(()=>null))?.size||0;
            }
          }
        }
        const size=await runtime(['sizes',...sources],{timeout:120000});
        S.storage.runs=size.runs+windowsBytes;
        S.storage.derived=size.derived;
      }
      send();return structuredClone(S.storage);
    },
    'storage.freeMemory':()=>{throw Error('Shared WSL memory is managed by Windows. Other sessions have been left running.')},
    'storage.clearRuns':()=>{throw Error('Run directories can contain edited projects. Use the run folder to review them first.')},
    'storage.clearDerived':()=>{throw Error('The installed cache is shared with earlier runs and has been preserved.')},
  };
  await Promise.all([scan(),ps(['-Command','(Get-CimInstance Win32_VideoController | Where-Object { $_.Name -notmatch "Virtual|Remote|Basic Display" } | Select-Object -First 1).Name'],{timeout:5000}).then(name=>S.host.gpu=name||null).catch(()=>{})]);
  if(['starting','running','stopping'].includes(S.xcode.status)&&/^lw-[a-f0-9-]{36}$/.test(S.xcode.run))watch();
  return {
    async call(method,args={}){if(!Object.hasOwn(methods,method))throw Error('Unknown launcher command.');return methods[method](args)},
    on(f){listeners.add(f);return()=>listeners.delete(f)},
    close(){closed=true;clearInterval(monitor);listeners.clear();return writing}
  };
}
