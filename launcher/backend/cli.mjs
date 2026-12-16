import {create} from './real.mjs';
import {createInterface} from 'node:readline/promises';
import path from 'node:path';

const [cmd='status',...args]=process.argv.slice(2);
const backend=await create();
const {call}=backend;
const pause=ms=>new Promise(r=>setTimeout(r,ms));
const state=()=>call('state');
const report=s=>{
  console.log('Xcode',s.version.xcode, s.version.build||'',s.xcode.status);
  for(const item of s.setup.steps)console.log(item.id,item.status,item.error||item.note||'');
  if(s.xcode.run)console.log('Run',s.xcode.run);
  if(s.xcode.error)console.error(s.xcode.error);
};
try{
  switch(cmd){
    case 'status':
      await pause(1100);
      report(await state());break;
    case 'export':console.log(await call('projects.export',{id:args[0]}));break;
    case 'verify':{
      const result=await call('xcode.verify');
      console.log(JSON.stringify(result,null,2));
      if(!result.ok){report(await state());process.exitCode=1}
      break;
    }
    case 'setup':{
      if(args.length)await call('setup.xip',{path:path.resolve(args[0])});
      else await call('setup.run');
      while((await state()).setup.running)await pause(1000);
      const s=await state();report(s);
      if(s.setup.steps.some(x=>x.status==='failed'||x.status==='blocked'))process.exitCode=1;
      break;
    }
    case 'license':{
      if(!process.stdin.isTTY)throw Error('Review the licence in an interactive terminal.');
      console.log(await call('license.text'));
      const rl=createInterface({input:process.stdin,output:process.stdout});
      try{
        const reply=await rl.question('Type I AGREE to accept the displayed Xcode licence, or press Enter to decline. ');
        if(reply==='I AGREE')await call('license.accept');
      }finally{rl.close()}
      report(await state());break;
    }
    case 'start':{
      backend.on((type,data)=>{if(type==='log')console.log(data.lines[0].text)});
      await call('xcode.launch',{project:args[0]?path.resolve(args[0]):null});
      const until=Date.now()+40*60*1000;
      while((await state()).xcode.status==='starting'&&Date.now()<until)await pause(2000);
      const s=await state();report(s);
      if(s.xcode.status!=='running')process.exitCode=1;
      break;
    }
    case 'show':await pause(1100);await call('xcode.show');break;
    case 'stop':{
      await call('xcode.stop');
      for(let i=0;i<35&&(await state()).xcode.status==='stopping';i++)await pause(1000);
      const s=await state();report(s);
      if(s.xcode.status!=='stopped')process.exitCode=1;
      break;
    }
    default:throw Error('Expected status, setup [XIP], license, verify, start [folder], export [run-id], show or stop.');
  }
}catch(e){console.error(e.message);process.exitCode=1}
finally{await backend.close()}
