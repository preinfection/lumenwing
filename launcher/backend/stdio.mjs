// Local child process for the native launcher. One JSON object per UTF-8 line.
// stdout carries only protocol messages. No listener, network port or shell.
import { createInterface } from 'node:readline';
import { create } from './real.mjs';

const write = value => process.stdout.write(JSON.stringify(value)+'\n');
const backend = await create();
const input = createInterface({input:process.stdin, crlfDelay:Infinity});
const unsubscribe = backend.on((event,data)=>write({event,data}));
try {
  for await (const line of input) {
    let id=null;
    try {
      if (line.length>65536) throw Error('Request too long.');
      const request=JSON.parse(line);
      if (!Number.isSafeInteger(request.id) || typeof request.method!=='string')
        throw Error('Expected an integer id and a method.');
      id=request.id;
      const args=request.args??{};
      if (typeof args!=='object'||Array.isArray(args)) throw Error('Expected named arguments.');
      const value=await backend.call(request.method,args);
      write({id,value:value??null});
    } catch(e) {
      write({id,error:String(e.message||e)});
    }
  }
} finally {
  unsubscribe();
  await backend.close();
}
