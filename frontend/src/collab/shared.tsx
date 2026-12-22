import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import type { User, Project, Dataset } from "../../../contracts/collab/v1/contracts";
import { problem, type Client } from "./client";

export interface Workspace {
  integrated?:boolean;
  api:Client; user:User; projects:Project[]; datasets:Dataset[];
  setGuard:(flag:boolean)=>void;
}

export function useRead<T>(read:(signal:AbortSignal)=>Promise<T>,id:string) {
  const [tick,setTick]=useState(0);
  const [result,setResult]=useState<{id:string;data?:T;error?:string}>();
  const [loading,setLoading]=useState(true);
  const readRef=useRef(read);
  readRef.current=read;
  useEffect(()=>{
    const c=new AbortController();
    setLoading(true);
    readRef.current(c.signal).then(data=>{
      if(!c.signal.aborted)setResult({id,data});
    }).catch(e=>{if(!c.signal.aborted)setResult({id,error:problem(e)});})
      .finally(()=>{if(!c.signal.aborted)setLoading(false);});
    return ()=>c.abort();
  },[id,tick]);
  const refresh=useCallback(()=>setTick(t=>t+1),[]);
  return {data:result?.id===id?result.data:undefined,error:result?.id===id?result.error:undefined,
    loading,refresh,replace:(data:T)=>setResult({id,data})};
}

export function useWrite(){
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const active=useRef(false);
  async function run(work:()=>Promise<void>) {
    if(active.current)return;
    active.current=true;setBusy(true);setError("");
    try{await work();} catch(e){setError(problem(e));}
    finally{active.current=false;setBusy(false);}
  }
  return {busy,error,run,clear:()=>setError("")};
}
export function Pending({state}:{state:{error?:string;refresh:()=>void}}) {
  return state.error ? <div className="co-alert" role="alert">{state.error}
    <button type="button" onClick={state.refresh}>重新读取</button></div> : <p role="status" className="co-muted">正在读取…</p>;
}

export function Status({children}:{children:ReactNode}){
  return <span className="co-pill">{children}</span>;
}
