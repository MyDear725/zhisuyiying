/// <reference types="vite/client" />
import type { Assignment, Frame, Operations, Error as RequestError, Session, User } from "../../../contracts/collab/v1/contracts";
import { newRequestId } from "../lib/api";
import { decodeFrame, type FrameQuery } from "../lib/imaging";

// Only the protocol mock accepts its well-known password and uses array (non-RAS) coordinates.
export const demo = import.meta.env.DEV && import.meta.env.MODE === "collab-mock";
export const localFixture = import.meta.env.DEV && import.meta.env.MODE === "collab-fixture";
const root = "/api/collab/v1";
export const roleNames = { student: "初学者", reviewer: "研究生", doctor: "终审医生" };
export function worklistNames(user:User) {
  switch(user.role){
    case "student": return {inbox:user.is_admin?"我的任务":"我的标注",records:null};
    case "reviewer": return {inbox:"复核收件箱",records:"我的标注"};
    case "doctor": return {inbox:"终审收件箱",records:"终审档案"};
  }
}
export const stateNames = { assigned: "待标注", annotating: "标注中", in_review: "待研究生复核",
  revision_requested: "待返修", in_final: "待医生终审", finalized: "已终审" };

export class ApiFailure extends Error {
  constructor(readonly status:number, message:string) { super(message); }
}
export function problem(e:unknown) { return e instanceof Error ? e.message : "操作失败，请重试。"; }

async function request<T>(path:string, token:string, signal?:AbortSignal, body?:unknown, method=body===undefined?"GET":"POST",onResponse?:(res:Response)=>void):Promise<T> {
  const headers:Record<string,string> = {};
  if (token) headers.Authorization="Bearer "+token;
  if (body !== undefined) headers["Content-Type"]="application/json";
  const offline=demo ? "无法连接模拟服务，请检查本机联调服务。" : localFixture ?
    "本机协作服务未连接，请检查 8092 端口的联调后端。" : "协作服务暂不可用，请确认后端已接入协作接口。";
  let res:Response;
  try {
    res = await fetch(root+path, {method,headers,signal,
      cache:"no-store",body:body===undefined?undefined:JSON.stringify(body)});
  } catch(err) {
    if(signal?.aborted) throw err;
    throw new ApiFailure(0,offline);
  }
  if(!res.headers.get("content-type")?.includes("application/json")) throw new ApiFailure(res.status,offline);
  const data = await res.json();
  if (!res.ok) throw new ApiFailure(res.status,res.status===404 && path==="/auth/login" ? offline : (data as RequestError).detail || offline);
  onResponse?.(res);
  return data as T;
}
export async function signIn(username:string,password:string) {
  const session=await request<Session>("/auth/login","",undefined,{username,password});
  let integrated=false;
  const me=await request<User>("/me",session.access_token,undefined,undefined,"GET",
    res=>{integrated=res.headers.get("X-Platform")==="integrated";});
  return {...session,user:me,integrated};
}

type Body<K extends keyof Operations> = Omit<Operations[K]["body"],"request_id">;
export type Client = ReturnType<typeof createClient>;
const key = encodeURIComponent;
const job = (id:string)=>"/assignments/"+key(id);
export function createClient(token:()=>string, expired:()=>void) {
  // On transport failure, reuse the exact same request ID for the same operation.
  const pending=new Map<string,string>();
  async function send<K extends keyof Operations>(path:string, signal?:AbortSignal, data?:object,onResponse?:(res:Response)=>void):Promise<Operations[K]["response"]> {
    const auth=token();
    try { return await request<Operations[K]["response"]>(path,auth,signal,data,undefined,onResponse); }
    catch(e){ if(e instanceof ApiFailure && e.status===401 && token()===auth)expired(); throw e; }
  }
  async function write<K extends keyof Operations>(path:string, data:Body<K>):Promise<Operations[K]["response"]> {
    const sig=JSON.stringify([path,data]);
    const request_id=pending.get(sig) ?? newRequestId();
    pending.set(sig,request_id);
    try {
      const result=await send<K>(path,undefined,{...data,request_id});
      pending.delete(sig);
      return result;
    } catch(e) {
      if(e instanceof ApiFailure && e.status>=400 && e.status<500 && e.status!==401)pending.delete(sig);
      throw e;
    }
  }
  return {
    logout:()=>request("/auth/logout",token(),undefined,undefined,"POST"),
    users:(signal:AbortSignal)=>send<"users">("/users",signal),
    projects:(signal:AbortSignal)=>send<"projects">("/projects",signal),
    datasets:(signal:AbortSignal)=>send<"datasets">("/datasets",signal),
    samples:(project:string,signal:AbortSignal)=>send<"samples">("/projects/"+key(project)+"/cases?assigned=false",signal),
    create:(data:Body<"createProject">)=>write<"createProject">("/projects",data),
    assign:(project:string,data:Body<"assign">)=>write<"assign">("/projects/"+key(project)+"/assignments",data),
    inbox:(signal:AbortSignal,project?:string)=>send<"inbox">("/assignments?mine=false"+(project?"&project_id="+key(project):""),signal),
    detail:(id:string,signal?:AbortSignal)=>send<"detail">(job(id),signal),
    start:(id:string,data:Body<"start">)=>write<"start">(job(id)+"/runs",data),
    run:(id:string,run:string,signal:AbortSignal)=>send<"run">(job(id)+"/runs/"+key(run),signal),
    edit:(id:string,data:Body<"edit">)=>write<"edit">(job(id)+"/edits",data),
    note:(id:string,data:Body<"note">)=>write<"note">(job(id)+"/notes",data),
    submit:(id:string,data:Body<"transition">)=>write<"transition">(job(id)+"/transitions",data),
    async frame(id:string,q:FrameQuery,signal?:AbortSignal){
      let infant=false;
      const read=async(index:number):Promise<Frame>=>{
        const params=new URLSearchParams({plane:q.plane,slice_index:String(index),label_value:String(q.label_value),
          include_labels:"true",label_version_id:String(q.label_version_id),view_revision:String(q.view_revision)});
        const f=await send<"frame">(job(id)+"/frame?"+params,signal,undefined,res=>{infant=res.headers.get("X-Review-Protocol")==="infant";});
        if(f.plane!==q.plane || f.slice_index!==index || f.label_value!==q.label_value ||
          f.label_version_id!==q.label_version_id || f.revision!==q.view_revision)
          throw Error("影像与所选修订不一致，请重新读取。");
        return f;
      };
      // No volume dimensions on Assignment. Probe slice zero only on first entry.
      let f=await read(q.slice_index??0);
      if(q.slice_index==null && f.total>1)f=await read(Math.floor(f.total/2));
      return decodeFrame(q.case_id,{...f,infant_review:infant});
    },
  };
}
export function guard(a:Assignment) {
  if(!a.version)throw Error("尚未生成初稿。");
  return {expected_lock_version:a.lock_version,label_version_id:a.version.label_version_id,expected_revision:a.version.revision};
}
