// Local synthetic cases only. The Python launcher prints its one-time credentials to the terminal.
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { createServer as createProbe } from "node:net";
import { setTimeout as wait } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const root = new URL("../../",import.meta.url);
const windows = process.platform==="win32";
const venv = fileURLToPath(new URL(windows?".venv/Scripts/python.exe":".venv/bin/python",root));
const python = process.env.PYTHON || (existsSync(venv) ? venv : windows?"python":"python3");
const args = process.argv.slice(2);
if(!/^(?:--unassigned )?(?:--instance [1-9]\d* )?$/.test(args.length ? args.join(" ")+" " : "")){
  console.error("用法 npm run dev:collab -- [--unassigned] [--instance 2]");
  process.exit(1);
}
const host="127.0.0.1";
function checkFree(port){
  return new Promise((resolve,reject)=>{
    const probe=createProbe();
    probe.once("error",()=>reject(Error("端口 "+port+" 被占用。请先检查已启动的服务。")));
    probe.listen(port,host,()=>probe.close(resolve));
  });
}

let vite, server, stopping=false;
async function stop(code){
  if(stopping)return;
  stopping=true;
  process.exitCode=code;
  server?.kill();
  await vite?.close();
}
process.once("SIGINT",()=>void stop(0));
process.once("SIGTERM",()=>void stop(0));
try{
  await Promise.all([checkFree(5173),checkFree(8092)]);
  server=spawn(python,["-B","-u","scripts/start_collab_v1.py",...args],{
    cwd:root,stdio:"inherit",windowsHide:true,
  });
  server.once("error",()=>{console.error("无法启动 Python，请检查 PYTHON 路径和后端依赖。");void stop(1);});
  server.once("exit",()=>void stop(1));
  const deadline=Date.now()+60000;
  while(!stopping){
    const res=await fetch("http://127.0.0.1:8092/api/collab/v1/me",{signal:AbortSignal.timeout(2000)}).catch(()=>null);
    if(res?.status===401 && (await res.json()).code==="UNAUTHENTICATED")break;
    if(Date.now()>deadline)throw Error("本机协作后端启动超时。");
    await wait(250);
  }
  if(!stopping){
    vite=await createServer({mode:"collab-fixture",server:{host,port:5173,strictPort:true}});
    await vite.listen();
    console.log("本机协作  http://127.0.0.1:5173/collab  ·  Ctrl+C 退出，已保存记录保留在本机");
  }
}catch(error){
  console.error(error.message);
  await stop(1);
}
