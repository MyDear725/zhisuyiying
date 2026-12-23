import { useEffect, useState, type PointerEvent } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import type { Session } from "../../../contracts/collab/v1/contracts";
import { createClient, demo, localFixture, roleNames, signIn } from "./client";
import { useWrite } from "./shared";
import peak from "./scenery/peak.webp";
import shore from "./scenery/shore.webp";
import forest from "./scenery/forest.webp";
import dunes from "./scenery/dunes.webp";

const identities = [
  {id:"admin", title:"管理员", image:peak, detail:"创建项目，分配任务"},
  {id:"student", title:roleNames.student, image:shore, detail:"勾画标注，框选提问"},
  {id:"reviewer", title:roleNames.reviewer, image:forest, detail:"高级标注者 · 复核与精修"},
  {id:"doctor", title:roleNames.doctor, image:dunes, detail:"修订终审，或退回修改"},
] as const;
type Identity = typeof identities[number];
type AccessProps = {renew?:Session; onLogin:(s:Session & {integrated?:boolean})=>void};

// Measure the stationary button. Only its inner picture tilts, so the hit area never moves.
function tilt(event:PointerEvent<HTMLButtonElement>){
  if(event.pointerType!=="mouse")return;
  const button=event.currentTarget;
  const rect=button.getBoundingClientRect();
  const dx=(event.clientX-rect.left)/rect.width-.5;
  const dy=(event.clientY-rect.top)/rect.height-.5;
  button.style.setProperty("--turn-x",(-dy*8)+"deg");
  button.style.setProperty("--turn-y",(dx*9)+"deg");
}

function Directory({select}:{select:(id:string)=>void}){
  return <main className="co-directory">
    <h1>选择你的身份</h1>
    <div className="co-identities">
      {identities.map(({id,title,detail,image})=>
        <button type="button" className="co-identity" key={id} aria-label={title}
          onPointerMove={tilt} onClick={()=>select(id)}>
          <span className="co-landscape">
            <img src={image} alt="" width="900" height="1200" draggable={false}/>
            <span className="co-caption"><strong>{title}</strong><small>{detail}</small></span>
          </span>
        </button>
      )}
    </div>
  </main>;
}

function SignIn({choice,back,onLogin,renew}:AccessProps & {choice:Identity;back:()=>void}){
  const [name,setName]=useState(demo||localFixture?(renew?.user.user_id??choice.id):"");
  const [password,setPassword]=useState(demo?"demo-only":"");
  const {run,busy,error}=useWrite();
  function login(){
    void run(async()=>{
      const session=await signIn(name.trim(),password);
      const user=session.user;
      // The selected entrance is a preference. Only /me grants roles and admin privileges.
      const matches=renew ? user.user_id===renew.user.user_id && user.role===renew.user.role &&
        user.is_admin===renew.user.is_admin : choice.id==="admin" ? user.is_admin : !user.is_admin && user.role===choice.id;
      if(!matches){
        await createClient(()=>session.access_token,()=>{}).logout();
        throw Error(renew?"请使用原账号重新登录，避免将笔迹写入其他账号。":
          "账号与所选身份不符，请更换账号或重新选择身份。");
      }
      onLogin(session);
    });
  }
  return <main className="co-login">
    <div className="co-login-photo" aria-hidden="true">
      <img src={choice.image} alt="" width="900" height="1200"/>
    </div>
    <section className="co-login-form">
      {!renew && <button type="button" className="co-back" disabled={busy} onClick={back}>
        <span aria-hidden="true">←</span> 重新选择身份
      </button>}
      <h1>{renew?"会话已过期":choice.title+"登录"}</h1>
      <p>{renew?"请用原账号重新登录，本页笔迹仍会保留。":demo?"已填入演练账号和密码，点击登录即可体验。":
        localFixture?"请使用首次启动协作服务时生成的本机测试口令。":"请使用项目管理员分配的账号。"}</p>
      <form onSubmit={e=>{e.preventDefault();login();}}>
        <label>账号<input required value={name} autoComplete={demo?"off":"username"} onChange={e=>setName(e.target.value)} placeholder="输入项目账号"/></label>
        <label>密码<input required type="password" value={password} autoComplete={demo?"off":"current-password"} onChange={e=>setPassword(e.target.value)} placeholder="输入密码"/></label>
        {error && <div className="co-alert" role="alert">{error}</div>}
        <button className="co-primary" disabled={busy}>{busy?"正在登录…":"登录"}</button>
      </form>
    </section>
  </main>;
}

export default function Access({renew,onLogin}:AccessProps){
  const [params,setParams]=useSearchParams();
  const location=useLocation();
  const navigate=useNavigate();
  const id=renew?(renew.user.is_admin?"admin":renew.user.role):params.get("identity");
  const choice=identities.find(item=>item.id===id);
  useEffect(()=>{window.scrollTo(0,0);},[choice]);
  if(!choice)return <Directory select={identity=>setParams(prev=>{prev.set("identity",identity);return prev;},{state:{directory:true}})}/>;
  function back(){
    if(location.state?.directory)navigate(-1);
    else setParams({},{replace:true});
  }
  return <SignIn key={choice.id} choice={choice} back={back} renew={renew} onLogin={session=>{
    if(!renew){
      // Restore bookmarked cases only after authenticating the matching account.
      const home=choice.id==="admin"?"/collab/dispatch":"/collab/inbox";
      const personal=session.integrated && session.user.is_admin &&
        !location.pathname.startsWith("/collab") && location.pathname!=="/";
      const params=new URLSearchParams(location.search);
      params.delete("identity");
      navigate(personal?location.pathname+(params.size?"?"+params:""):
        location.pathname.startsWith("/collab/task/")?location.pathname:home,{replace:true});
    }
    onLogin(session);
  }}/>;
}
