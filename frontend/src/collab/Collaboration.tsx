import { Brain01Icon } from "@hugeicons/core-free-icons";
import { HugeiconsIcon } from "@hugeicons/react";
import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Navigate, Route, Routes, useNavigate } from "react-router-dom";
import type { Session } from "../../../contracts/collab/v1/contracts";
import { createClient, demo, localFixture } from "./client";
import { setWorkspaceSession } from "../lib/api";
import Access from "./Access";
import { Pending, useRead, type Workspace } from "./shared";
import Dispatch from "./Dispatch";
import { Inbox, Task } from "./Tasks";
import "./collab.css";

function Brand(){
  return <div className="co-brand"><span><HugeiconsIcon icon={Brain01Icon} size={21}/></span>智溯医影</div>;
}

export type Portal = Pick<Workspace,"user"|"api"|"setGuard"|"integrated"> & {
  safeToLeave:()=>boolean; logout:()=>void;
};

export default function Collaboration({children}:{children:(portal:Portal)=>ReactNode}){
  const [session,setSession]=useState<Session & {integrated?:boolean}>();
  const [expired,setExpired]=useState(false);
  const [guarded,setGuard]=useState(false);
  const navigate=useNavigate();
  const credential=useRef("");
  const user=session?.user;
  const api=useMemo(()=>createClient(()=>credential.current,()=>setExpired(true)),[user?.user_id]);
  const safeToLeave=useCallback(()=>{
    // The original editors register beforeunload guards. SPA links and logout
    // no longer unload the document, so check those guards explicitly.
    const clean=window.dispatchEvent(new Event("beforeunload",{cancelable:true}));
    return clean||window.confirm("本页还有未保存的操作。确定离开吗？");
  },[]);
  useEffect(()=>{
    if(!guarded)return;
    const warn=(e:BeforeUnloadEvent)=>{e.preventDefault(); e.returnValue=true;};
    window.addEventListener("beforeunload",warn);
    return ()=>window.removeEventListener("beforeunload",warn);
  },[guarded]);
  function enter(s:Session){
    credential.current=s.access_token;
    setWorkspaceSession({token:s.access_token,admin:s.user.is_admin,expire:()=>setExpired(true)});
    setSession(s);setExpired(false);
  }
  async function logout(){
    if(!safeToLeave())return;
    try {await api.logout();} catch { /* clear local access even if the service is offline */ }
    credential.current="";setSession(undefined);setExpired(false);setGuard(false);
    setWorkspaceSession();navigate("/",{replace:true});
  }
  return <>
    {(!session || expired) && <div className="co co-entry">
      <header className="co-bar">
        <Brand/>
        <div className="co-account">
          {demo && <span className="co-mode">本机演练</span>}
          {localFixture && <span className="co-mode">本机协作 · 合成病例</span>}
          {user && <button onClick={logout}>退出登录</button>}
        </div>
      </header>
      <Access renew={session} onLogin={enter}/>
    </div>}
    {user && <div hidden={expired}>{children({user,api,setGuard,safeToLeave,logout,integrated:session?.integrated})}</div>}
  </>;
}

export function Space(props:Portal){
  const {api,user}=props;
  const catalog=useRead(async s=>Promise.all([api.projects(s),api.datasets(s)]),user.user_id);
  if(!catalog.data)return <div className="co-main"><Pending state={catalog}/></div>;
  const [projects,datasets]=catalog.data;
  const space={...props,projects:projects.items,datasets:datasets.items};
  return <div className="co-main">
    <Routes>
      {user.is_admin && <Route path="dispatch" element={<Dispatch {...space} refresh={catalog.refresh}/>}/>}
      <Route path="inbox" element={<Inbox {...space} refreshCatalog={catalog.refresh}/>}/>
      <Route path="task/:id" element={<Task {...space}/>}/>
      <Route path="*" element={<Navigate replace to={user.is_admin?"/collab/dispatch":"/collab/inbox"}/>}/>
    </Routes>
    {(demo||localFixture)&&<footer className="co-foot">
      {demo?"合成影像 · 重启模拟服务后清空记录":"合成影像 · 已保存的标注和任务保留在本机"}
    </footer>}
  </div>;
}
