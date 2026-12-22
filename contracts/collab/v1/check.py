"""python check.py 验证独立空白实例。python check.py --seed 填充本机 8091 的空白 Mock。"""
import json,sys,threading,base64
from urllib.request import Request,build_opener,ProxyHandler
from urllib.error import HTTPError
from mock_server import make
from copy import deepcopy
from urllib.parse import urlsplit
def exercise(base,method_id='manual_drawing'):
    http=build_opener(ProxyHandler({}));tokens={};log=[]
    def call(actor,path,body=None,status=200,verb=None):
        method=verb or ('GET' if body is None else 'POST')
        headers={"Content-Type":"application/json"}
        if actor in tokens:headers['Authorization']='Bearer '+tokens[actor]
        req=Request(base+'/api/collab/v1'+path,method=method,data=json.dumps(body).encode() if body is not None else None,headers=headers)
        try:res=http.open(req,timeout=5)
        except HTTPError as e:res=e
        with res:data=json.loads(res.read().decode());actual=res.status
        if actual!=status:raise AssertionError((actor,path,actual,status,data))
        record=deepcopy(data)
        if 'access_token' in record:record['access_token']='DEMO_TOKEN_'+actor
        if actual!=200:record['request_id']=(body or {}).get('request_id') or 'mock-trace-%02d'%len(log)
        log.append(dict(actor=actor,method=method,path='/api/collab/v1'+path,body=body,status=actual,response=record))
        return data
    call('guest','/me',status=401)
    for u in ('admin','student','reviewer','doctor'):
        session=call(u,'/auth/login',dict(username=u,password='demo-only'))
        tokens[u]=session['access_token']
        assert call(u,'/me')['user_id']==u
    assert len(call('admin','/users')['items'])==4
    assert call('admin','/datasets')['items'][0]['task_id']=='task-demo'
    new=dict(request_id='p-1',name='影像协作练习',dataset_id='ds-demo',task_id='task-demo',method_id='ours_medsam2_bijros',member_ids=['student','reviewer','doctor'])
    call('student','/projects',new,403)
    assert call('admin','/projects',new)['project_id']=='p1'
    assert call('student','/projects')['items'][0]['name']==new['name']
    assert len(call('admin','/projects/p1/cases?assigned=false')['items'])==1
    assign=dict(request_id='a-1',case_id='case-demo',student_id='student',reviewer_id='reviewer',doctor_id='doctor')
    a=call('admin','/projects/p1/assignments',assign)
    assert a['owner_id']=='student' and a['lock_version']==0
    assert call('admin','/projects/p1/assignments',assign)==a
    call('admin','/projects/p1/assignments',dict(assign,request_id='a-2'),409)
    assert not call('admin','/projects/p1/cases?assigned=false')['items']
    assert call('student','/assignments?mine=true&state=assigned')['items'][0]['assignment_id']=='a1'
    A='/assignments/a1'
    call('admin',A,status=403)
    start=dict(request_id='start-1',expected_lock_version=0,method_id=method_id)
    run=call('student',A+'/runs',start)
    assert call('student',A+'/runs/'+run['run_id'])['status']=='ready'
    assert call('student',A)['can_edit']
    q='?plane=coronal&slice_index=7&label_value=1&include_labels=true'
    assert call('student',A+'/frame'+q)['revision']==0
    g=dict(label_version_id=101,expected_revision=0,expected_lock_version=1)
    pos=dict(plane='coronal',slice_index=7,label_value=1)
    box=[3,4,5,6]
    edit=dict(**g,**pos,request_id='edit-1',manual_add=dict(bbox=box,mask='AQEBAQ=='))
    call('reviewer',A+'/edits',edit,403)
    edited=call('student',A+'/edits',edit)
    assert edited['version']['revision']==1 and edited['lock_version']==1
    assert call('student',A+'/edits',edit)==edited
    assert call('student',A+'/edits',dict(edit,label_value=2),409)['code']=='IDEMPOTENCY_MISMATCH'
    assert call('student',A+'/edits',dict(edit,request_id='edit-stale'),409)['code']=='STALE_REVISION'
    g['expected_revision']=1
    call('student',A+'/edits',dict(edit,request_id='conflict',expected_revision=1,label_value=2),422)
    note=dict(**g,request_id='note-1',kind='question',location=dict(**pos,box=box),body='这里的边界应该保留吗？')
    bad=dict(note,request_id='bad-box',location=dict(**pos,box=[3,4,17,6]))
    call('student',A+'/notes',bad,422)
    recorded=call('student',A+'/notes',note)
    assert recorded['lock_version']==2 and recorded['version']['revision']==1
    submit=dict(**g,request_id='submit-1',action='submit',active_seconds=18)
    assert call('student',A+'/transitions',submit,409)['code']=='STALE_ASSIGNMENT'
    submit['expected_lock_version']=2
    call('student',A+'/transitions',dict(submit,request_id='forged',action='finalize'),403)
    sent=call('student',A+'/transitions',submit)
    assert sent['state']=='in_review' and sent['owner_id']=='reviewer' and not sent['can_edit']
    assert call('student',A+'/transitions',submit)==sent
    call('student',A+'/edits',dict(edit,request_id='edit-after',expected_revision=1,expected_lock_version=3),403)
    assert not call('student','/assignments?mine=true')['items']
    assert call('student','/assignments?mine=false')['items'][0]['state']=='in_review'
    assert call('reviewer','/assignments?mine=true')['items'][0]['assignment_id']=='a1'
    recv=call('reviewer',A)
    assert recv['notes'][0]['location']==note['location'] and recv['version']==sent['snapshots'][-1]['version']
    current=call('reviewer',A+'/frame'+q+'&label_version_id=101&view_revision=1')
    prev=call('reviewer',A+'/frame'+q+'&label_version_id=101&view_revision=0')
    assert sum(base64.b64decode(current['mask']))-sum(base64.b64decode(prev['mask']))==4
    orthogonal=call('reviewer',A+'/frame?plane=axial&slice_index=4&label_value=1')
    assert base64.b64decode(orthogonal['mask'])[7*16+3]==1
    call('doctor','/auth/logout',verb='POST')
    call('doctor','/me',status=401)
    print('PASS',method_id,len(log),'requests | a1 -> reviewer | v101 r1 | coronal #8 ROI [3,4,5,6)')
    return log
def fresh(method_id):
    with make(0) as server:
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        try:return exercise('http://127.0.0.1:'+str(server.server_port),method_id)
        finally:server.shutdown();worker.join()
if __name__=='__main__':
    if sys.argv[1:]==['--seed']:
        base='http://127.0.0.1:8091'
        with build_opener(ProxyHandler({})).open(base+'/',timeout=5) as r:
            if json.loads(r.read()).get('mock')!='智溯医影 v1 · 仅本地合成样本':raise SystemExit('Expected a fresh v1 mock')
        exercise(base)
    elif not sys.argv[1:]:
        for m in ('manual_drawing','ours_medsam2_bijros'):fresh(m)
    else:raise SystemExit('python check.py [--seed]')
