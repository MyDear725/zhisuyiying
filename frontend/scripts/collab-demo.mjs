// Local-only frontend + the protocol's in-memory test service. Never start a
// demo client against an occupied port (it contains known demo credentials).
import { spawn } from "node:child_process";
import { once } from "node:events";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const python=process.env.PYTHON || (process.platform==="win32"?"python":"python3");
const script=fileURLToPath(new URL("../../contracts/collab/v1/mock_server.py",import.meta.url));
const mock=spawn(python,["-B",script,"8091"],{windowsHide:true,stdio:["ignore","pipe","inherit"]});
let vite;
let stopping=false;
async function stop(code){
  if(stopping)return;
  stopping=true;
  mock.kill();
  await vite?.close();
  process.exitCode=code;
}
process.once("SIGINT",()=>stop(0));
process.once("SIGTERM",()=>stop(0));
mock.once("exit",()=>{if(!stopping)void stop(1);});
try{
  const started=await Promise.race([once(mock.stdout,"data"),once(mock,"exit")]);
  if(!String(started[0]).includes("Mock ready"))throw Error("模拟服务未启动。请检查 Python 和 8091 端口。");
  process.env.VITE_COLLAB_TARGET="http://127.0.0.1:8091";
  vite=await createServer({mode:"collab-mock",server:{host:"127.0.0.1",port:5173,strictPort:true}});
  await vite.listen();
  console.log("协作标注演练  http://127.0.0.1:5173/collab  ·  Ctrl+C 退出并清空演练记录");
}catch(error){
  console.error(error.message);
  await stop(1);
}
