"""智溯医影 v1.0.0 联调替身。仅合成数据和本机演示，重启清空。Python 3.10+。"""
import base64, json, re, uuid, sys, time
from copy import deepcopy as copy
from pathlib import Path
from datetime import datetime,timezone
from urllib.parse import urlsplit,parse_qs
from http.server import BaseHTTPRequestHandler,HTTPServer

ROOT=Path(__file__).resolve().parent
DOC=json.loads((ROOT/'openapi.json').read_text('utf-8'))
S=DOC['components']['schemas']
ROUTES=[(re.compile(re.sub(r'{(\w+)}',r'(?P<\1>[^/]+)',path)),method.upper(),spec)
        for path,methods in DOC['paths'].items() for method,spec in methods.items()]
def now(delta=0):return datetime.fromtimestamp(time.time()+delta,timezone.utc).isoformat()
def user(uid,name,role):return dict(user_id=uid,display_name=name,role=role,is_admin=uid=='admin')
USERS={x['user_id']:x for x in [user("admin","派单管理员","student"),user("student","初学者","student"),user("reviewer","研究生","reviewer"),user("doctor","终审医生","doctor")]}
METHODS=['manual_drawing','ours_medsam2_bijros']
CAT=dict(dataset_id="ds-demo",task_id="task-demo",name="合成几何体 · 非临床影像",labels={"1":"模拟结构甲","2":"模拟结构乙"},methods=[dict(method_id=m,name=name,available=True,reason='仅模拟，不加载模型') for m,name in zip(METHODS,['手动','Ours'])])
def sample(assigned):return dict(case_id="case-demo",display_name="模拟样本 001",age_months=12,sequence="T1",assigned=assigned)
def check(ok,code=422,kind="INVALID_INPUT",message="请求字段不符合协议",**kw):
    if not ok:raise ValueError(code,dict(code=kind,detail=message,**kw))
def forbid(ok):check(ok,403,'FORBIDDEN','当前身份或处理阶段不允许此操作')
def found(ok):check(ok,404,'NOT_FOUND','记录不存在或不可见')
def validate(v,t):
    if "$ref" in t: return validate(v,S[t["$ref"].split("/")[-1]])
    if "anyOf" in t:return v is None or validate(v,t["anyOf"][0])
    kind=t["type"]
    if kind=="object":
        if not isinstance(v,dict):return False
        return all(k in v for k in t.get("required",[])) and all(k in t["properties"] and validate(x,t["properties"][k]) for k,x in v.items())
    if kind=="array": return isinstance(v,list) and t.get("minItems",0)<=len(v)<=t.get("maxItems",9999) and all(validate(x,t["items"]) for x in v)
    if kind=="integer":return type(v)==int and t.get("minimum",0)<=v<=t.get("maximum",2**53-1)
    if kind=="boolean":return type(v)==bool
    return isinstance(v,str) and t.get("minLength",0)<=len(v)<=t.get("maxLength",1000000) and v in t.get("enum",[v])
def check_box(bb):check(0<=bb[0]<bb[2]<=16 and 0<=bb[1]<bb[3]<=16,422,'INVALID_REGION','范围须落在 16×16 内')
def point(q):return {k:q[k] for k in ['plane','slice_index','label_value']}
def location(q):
    check(q['slice_index']<16 and q['label_value'] in (1,2),422,'INVALID_REGION','合成样本只有 16 层、两个类别')
    if 'box' in q:check_box(q['box'])
def xyz(q,x,y):
    z=q['slice_index']
    return {'axial':(x,y,z),'coronal':(x,z,y),'sagittal':(z,x,y)}[q['plane']]
def encode(data):return base64.b64encode(bytes(data)).decode('ascii')
def pack(data):return encode(sum(data[i+j]<<j for j in range(8)) for i in range(0,len(data),8))
def orient(p):
    edges={'axial':'APRL','coronal':'SIRL','sagittal':'SIAP'}[p]
    return {k:dict(letter=c,zh=dict(zip("APRLIS","前后右左下上"))[c]) for k,c in zip(['top','bottom','left','right'],edges)}
def view(a,uid):
    out=copy(a)
    owner=uid==a['owner_id']
    out['can_edit']=owner and a['state']=='annotating'
    out['allowed_actions']=['submit'] if out['can_edit'] else []
    if uid=='admin':out.update(notes=[],snapshots=[],resume=None)
    return out
def entry(a,uid,stage):
    snaps=a['snapshots']
    snaps.append(dict(snapshot_id='snap-'+str(len(snaps)+1),version=copy(a['version']),stage=stage,actor_id=uid,created_at=now(),parent_snapshot_id=snaps[-1]['snapshot_id'] if snaps else None,valid=True,active_seconds=0))
def items(xs):return {"items":list(xs)}
class Demo:
    def __init__(self):
        self.tokens={};self.receipts={};self.p=None;self.a=None;self.run=None;self.history=[]
    def request(self,spec,token,path,q,data):
        op=spec["operationId"]
        if op!='login':
            check(token in self.tokens and self.tokens[token][1]>time.time(),401,"UNAUTHENTICATED","请重新登录")
            uid=self.tokens[token][0]
        check(spec['x-mock'],503,'NOT_MOCKED','仅首轮接口提供模拟服务')
        if 'requestBody' in spec:check(validate(data,spec['requestBody']['content']['application/json']['schema']))
        else:check(not data)
        params={x["name"]:x for x in spec["parameters"] if x["in"]=="query"}
        check(q.keys()<=params.keys())
        for k,p in params.items():
            if k not in q:check(not p['required']);continue
            schema=p['schema']
            if schema.get('type')=='integer':check(q[k].isdigit());q[k]=int(q[k])
            if schema.get('type')=='boolean':check(q[k] in ['true','false']);q[k]=q[k]=='true'
            check(validate(q[k],schema))
        if op=='login':
            uid=data["username"]
            check(uid in USERS and data["password"]=="demo-only",401,"UNAUTHENTICATED","模拟账号或口令错误")
            tok=uuid.uuid4().hex;self.tokens[tok]=(uid,time.time()+3600)
            return dict(access_token=tok,user=USERS[uid],expires_at=now(3600))
        if op=='logout':del self.tokens[token];return dict(ok=True)
        if op=='me':return USERS[uid]
        key=(uid,data.get('request_id'))
        sig=[op,path,q,data]
        if key in self.receipts:
            old,reply=self.receipts[key]
            check(sig==old,409,"IDEMPOTENCY_MISMATCH","同一请求号对应不同内容")
            return copy(reply)
        result=self.handle(uid,op,path,q,data)
        if key[1]:self.receipts[key]=(sig,copy(result))
        return result
    def handle(self,u,op,path,q,d):
        p=self.p;a=self.a;admin=USERS[u]['is_admin']
        if op=='users':forbid(admin);return items(USERS.values())
        if op=='datasets':return items([CAT] if admin or (p and u in p['member_ids']) else [])
        if op=='projects':return items([p] if p and (admin or u in p['member_ids']) else [])
        if op=='createProject':
            forbid(admin);check(p is None,409,"PROJECT_EXISTS","模拟服务仅保留一个项目，请重启重置")
            check(d['dataset_id']=='ds-demo' and d['task_id']=='task-demo' and d['method_id'] in METHODS and set(d['member_ids'])=={'student','reviewer','doctor'})
            self.p=dict(project_id='p1',settings_revision=0,learning_enabled=False,external_allowed=False,protocol_version=None,**{k:v for k,v in d.items() if k!='request_id'})
            return self.p
        if 'project_id' in path:forbid(admin);found(p and p['project_id']==path['project_id'])
        if op=='samples':return items([sample(bool(a))] if q.get('assigned',bool(a))==bool(a) else [])
        if op=='assign':
            check(a is None,409,"CASE_ASSIGNED","该病例已分配")
            check(d['case_id']=='case-demo' and all(d[k+'_id']==k for k in ['student','reviewer','doctor']))
            self.a=dict(assignment_id="a1",project_id="p1",task_id='task-demo',state='assigned',owner_id='student',lock_version=0,version=None,method_id=None,write_regions=[],notes=[],snapshots=[],resume=None,**{k:v for k,v in d.items() if k!='request_id'})
            return view(self.a,u)
        if op=='inbox':
            ok=a and (admin or u==a['student_id'] or (u==a['reviewer_id'] and a['state']=='in_review'))
            if ok and q.get('mine',True):ok=a['owner_id']==u
            if ok:ok=all(q.get(k,a[k])==a[k] for k in ['project_id','state'])
            return items([view(a,u)] if ok else [])
        found(a and a['assignment_id']==path['assignment_id'])
        forbid(u==a['student_id'] or (u==a['reviewer_id'] and a['state']=='in_review'))
        if op=='detail':return view(a,u)
        if op=='run':found(self.run and self.run['run_id']==path['run_id']);return self.run
        if op=='frame':
            location(q);v=a['version'];found(v)
            check(('label_version_id' in q)==('view_revision' in q))
            rev=q.get('view_revision',v['revision'])
            found(q.get('label_version_id',v['label_version_id'])==v['label_version_id'] and rev<len(self.history))
            voxels=[xyz(q,x,y) for y in range(16) for x in range(16)]
            gray=[max(0,210-3*sum((k-7)**2 for k in pt)) for pt in voxels]
            layers={v0:[int(self.history[rev].get(pt)==v0) for pt in voxels] for v0 in [1,2]}
            out=dict(**point(q),label_version_id=v['label_version_id'],revision=rev,width=16,height=16,total=16,image=encode(gray),mask=encode(layers[q['label_value']]),protected_mask=encode(layers[3-q['label_value']]),spacing=[1,1],orientation=orient(q['plane']))
            if q.get('include_labels'):out['label_layers']={str(k):pack(ls) for k,ls in layers.items() if any(ls)}
            return out
        forbid(a['owner_id']==u)
        check(a['lock_version']==d['expected_lock_version'],409,'STALE_ASSIGNMENT','工作单已更新',current_lock_version=a['lock_version'])
        if op=='start':
            check(a['state']=='assigned',409,'INVALID_STATE','已有初稿，请续画')
            m=d['method_id'];check(m in ['manual_drawing',p['method_id']])
            self.history=[{(x,y,8):1 for x in range(6,10) for y in range(6,10)} if m==METHODS[1] else {}]
            a.update(state='annotating',version=dict(label_version_id=101,revision=0),method_id=m,lock_version=1)
            entry(a,u,'initial')
            self.run=dict(run_id="run1",assignment_id="a1",status='ready',version=copy(a['version']),reason='合成示例，未运行模型')
            return self.run
        check(a['state']=='annotating' and u=='student',409,'INVALID_STATE','模拟服务只实现初标到首次提交')
        v=a['version']
        check(v['revision']==d['expected_revision'] and v['label_version_id']==d['label_version_id'],409,'STALE_REVISION','请重新读取掩码',current_revision=v['revision'])
        if op=='edit':
            location(d);vol=self.history[-1].copy();seen=set()
            for key in ['manual_add','manual_remove']:
                if key not in d:continue
                patch=d[key];check_box(patch['bbox']);x0,y0,x1,y1=patch['bbox']
                try:buf=base64.b64decode(patch['mask'],validate=True)
                except Exception:check(False)
                check(len(buf)==(x1-x0)*(y1-y0) and set(buf)<={0,1})
                for j,v0 in enumerate(buf):
                    if not v0:continue
                    pt=xyz(d,x0+j%(x1-x0),y0+j//(x1-x0));check(pt not in seen);seen.add(pt)
                    check(vol.get(pt) in [None,d['label_value']],422,'PROTECTED_LABEL','区域涉及其他类别')
                    if key=='manual_add':vol[pt]=d['label_value']
                    else:vol.pop(pt,None)
            check(vol!=self.history[-1],422,'NO_CHANGE','无有效像素变化')
            self.history.append(vol);v['revision']+=1;a['resume']=point(d)
        elif op=='note':
            check(d['kind']=='question' and 'reply_to' not in d);location(d['location'])
            a['notes'].append(dict(assignment_id=a['assignment_id'],note_id='n'+str(len(a['notes'])+1),kind='question',author_id=u,version=copy(v),location=d['location'],body=d['body'],created_at=now(),resolved=False,published=False,confirmed_error=False,reply_to=None))
            a['resume']=point(d['location']);a['lock_version']+=1
        elif op=='transition':
            forbid(d['action']=='submit');check('note_ids' not in d)
            entry(a,u,'student');a['snapshots'][-1]['active_seconds']=d.get('active_seconds',0)
            a.update(state='in_review',owner_id='reviewer',lock_version=a['lock_version']+1)
        return view(a,u)
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def reply(self,status,obj):
        raw=json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(status)
        origin=self.headers.get('Origin','')
        if re.fullmatch(r'http://(127\.0\.0\.1|localhost)(:\d+)?',origin):
            self.send_header('Access-Control-Allow-Origin',origin)
        self.send_header("Access-Control-Allow-Headers","Authorization, Content-Type")
        self.send_header("Access-Control-Allow-Methods","GET, POST, PATCH, OPTIONS")
        self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    def do_OPTIONS(self):self.reply(200,{})
    def do_GET(self):
        rid=uuid.uuid4().hex
        try:
            url=urlsplit(self.path)
            if url.path=='/' and self.command=='GET':return self.reply(200,{"mock":"智溯医影 v1 · 仅本地合成样本","api":"/api/collab/v1","docs":"README.html"})
            match=next(((rx.fullmatch(url.path),spec) for rx,m,spec in ROUTES if self.command==m and rx.fullmatch(url.path)),None)
            found(match);path,spec=match
            size=int(self.headers.get('Content-Length','0'));check(0<=size<=1000000)
            body=json.loads(self.rfile.read(size)) if size else {};check(isinstance(body,dict))
            if isinstance(body.get('request_id'),str) and body['request_id']:rid=body['request_id']
            query=parse_qs(url.query,keep_blank_values=True);check(all(len(v)==1 for v in query.values()))
            auth=self.headers.get('Authorization','')
            result=self.server.demo.request(spec,auth[7:] if auth.startswith('Bearer ') else '',path.groupdict(),{k:v[0] for k,v in query.items()},body)
            self.reply(200,result)
        except ValueError as e:
            code,res=e.args if len(e.args)==2 and isinstance(e.args[1],dict) else (422,dict(code='INVALID_INPUT',detail='无效请求'))
            self.reply(code,dict(request_id=rid,**res))
    do_POST=do_PATCH=do_GET
def make(port):
    http=HTTPServer(('127.0.0.1',port),Handler);http.demo=Demo();return http
if __name__=='__main__':
    h=make(int(sys.argv[1]) if len(sys.argv)>1 else 8091)
    print('Mock ready http://127.0.0.1:%d/api/collab/v1   Ctrl+C to stop'%h.server_port,flush=True)
    try:h.serve_forever()
    except KeyboardInterrupt:pass
    finally:h.server_close()
