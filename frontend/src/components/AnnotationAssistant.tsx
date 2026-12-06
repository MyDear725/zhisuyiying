import { useState } from "react";
import { api } from "../lib/api";

export default function AnnotationAssistant({context,execute,disabled=false}:{context:Record<string,unknown>;execute:(name:string,args:Record<string,number>)=>Promise<string>;disabled?:boolean}) {
 const [message,setMessage]=useState("");
 const [busy,setBusy]=useState(false);
 const [history,setHistory]=useState<{request:string;result:string}[]>([]);
 const [status,setStatus]=useState("");
 const ask=async(text=message)=>{
  if(!text.trim()||busy||disabled)return;
  setBusy(true);setStatus("正在检查当前步骤…");
  let result="";
  try {
   const reply=await api.post<{reply:string;action?:string;arguments?:Record<string,number>;tool_call?:unknown}>("/api/admin/assistant/message",{assistant:localStorage.getItem("zsyy.assistant")??"local",message:text,context});
   if(reply.action){
    setStatus("正在执行工具，请稍候…");
    try{result=await execute(reply.action,reply.arguments??{});}catch(e){result="操作未完成："+(e as Error).message;}
    setStatus(result);
    if(reply.tool_call){
     const receipt=await api.post<{reply:string}>("/api/admin/assistant/observe",{tool_call:reply.tool_call,result}).catch(()=>null);
     if(receipt)result += "\n助手："+receipt.reply;
    }
   }else result=reply.reply;
  }catch(e){result=(e as Error).message;}
  setHistory(h=>[...h.slice(-3),{request:text,result}]);setStatus("");setBusy(false);setMessage("");
 };
 const atlasPrompts=context.stage==="edit"&&context.method==="bi_jros_atlas"&&!context.finished
  ? context.dirty?["保存草稿"]:context.review_pending?["为什么先看这片","预览孤立小块","这处没问题","先放一放"]:["先看哪里","为什么先看这片","预览孤立小块"]
  : null;
 return <section className="annotation-assistant" aria-label="单助手工具调用">
  <strong>告诉我，你想做什么</strong><p className="small muted">{localStorage.getItem("zsyy.assistant")==="llm"?"大模型选择工具 · 本机执行":"本地助手 · 无需联网"}</p>
  <label className="field">描述你的操作问题<textarea value={message} maxLength={2000} placeholder={context.stage==="atlas"?"例如：按样例分割":context.stage==="choose"?"例如：帮我画":context.stage==="correction"?"例如：新增少一点，或把这次修改带到后一片":"例如：修正标签11、保存草稿、下一片"} onChange={e=>setMessage(e.target.value)}/></label>
  <button className="btn" disabled={busy||disabled||!message.trim()} onClick={()=>void ask()}>询问助手</button>
  <div className="assistant-next-actions">{(atlasPrompts??(context.stage==="atlas"?["按样例分割"]:context.stage==="choose"?["帮我画"]:context.pending_regions?["为什么要我确认","补入此区","此区保持原状"]:context.stage==="correction"?[...(context.cortex_review?["自动复核"]:[]),...(context.knowledge_review&&context.dirty?["知识复核"]:[]),...(context.knowledge_result?["解释当前区域"]:[]),"改了哪里","新增少一点","少擦一点","预览后一片"]:context.finished?["下载结果"]:["修正轮廓","保存草稿","下一片","完成标注"])).map(t=><button className="btn" aria-label={`让助手${t}`} key={t} disabled={busy||disabled} onClick={()=>void ask(t)}>{t}</button>)}</div>
  {status&&<p aria-live="polite">{status}</p>}
  <div className="assistant-receipts" aria-live="polite">{history.slice(-1).map((h,i)=><div key={i}><strong>{h.request}</strong><p style={{whiteSpace:"pre-line"}}>{h.result}</p></div>)}{history.length>1&&<details><summary>此前操作（{history.length-1}）</summary>{history.slice(0,-1).map((h,i)=><p key={i}>{h.request}：{h.result}</p>)}</details>}</div>
 </section>;
}
