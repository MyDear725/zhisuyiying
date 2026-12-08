import base64
import gzip
import io
import json
import zipfile
from types import SimpleNamespace

import nibabel as nib
import numpy as np
import pytest

from conftest import TEACHER, requires_data


@requires_data
def test_class_edit_preserves_others_conflicts_and_review_export(client, monkeypatch):
    from app import bi_jros
    from app.imaging import extract_slice, encode_mask
    from app.store import load_case
    item = next((x for x in client.get('/api/admin/assistant/cases', headers=TEACHER).json() if x['dataset_id']=='oasis_local'), None)
    if item is None:
        pytest.skip('本机未导入 OASIS 数据，跳过真实病例逐类编辑验证')
    case = load_case(item['id'])
    raw = np.zeros(case.image.shape, np.uint8)
    raw[30:60,80:110,40:80] = 11
    raw[65:80,80:110,40:80] = 22
    monkeypatch.setattr(bi_jros, 'status', lambda: {'configured':True})
    monkeypatch.setattr(bi_jros, 'predict', lambda image: (raw.copy(), {'checkpoint_sha256':'test'}))
    run = client.post('/api/admin/assistant/start', headers=TEACHER, json={'case_id':item['id'],'engine':'bi_jros','request_id':'class-review-test'}).json()
    lv = run['label_version_id']; si=96
    url=f'/api/admin/labels/{lv}/classes/slices/{si}'
    initial=client.get(url,headers=TEACHER).json()
    original=extract_slice(raw,item['plane'],si)
    mask=(original==11).astype(np.uint8)
    mask[0,0]=1
    mask[original==22]=1  # Painting across another class must not overwrite it.
    first=np.argwhere(original==11)[0];mask[tuple(first)]=0
    body={'height':initial['height'],'width':initial['width'],'mask':encode_mask(mask),'label_value':11,'revision':0}
    preview_url=url+'/preview-dice'
    assert client.post(preview_url,json=body).status_code==403
    score=client.post(preview_url,json=body,headers=TEACHER).json()
    from app.scoring import counts, overlap_metrics
    gt=case.label_slice(item['plane'],si)==11
    assert score['before']['dice']==overlap_metrics(counts(original==11,gt))[0]
    assert score['after']['dice']==overlap_metrics(counts(mask.astype(bool)&(original!=22),gt))[0]
    assert client.get(url,headers=TEACHER).json()==initial
    assert client.put(url,json=body).status_code==403
    response=client.put(url,json=body,headers=TEACHER)
    assert response.status_code==200,response.text
    result=response.json()
    edited=np.frombuffer(base64.b64decode(result['labels']),np.uint8).reshape(original.shape)
    assert edited[0,0]==11 and edited[tuple(first)]==0
    np.testing.assert_array_equal(edited[original==22],original[original==22])
    assert result['protected_pixels']==int((original==22).sum())
    assert client.post(preview_url,json=body,headers=TEACHER).status_code==409
    rescore=client.post(preview_url,json=body|{'revision':1},headers=TEACHER).json()
    assert rescore['before']==rescore['after']==score['after']
    assert client.put(url,json=body,headers=TEACHER).status_code==409
    assert client.put(url,json=body|{'revision':1,'label_value':999},headers=TEACHER).status_code==422
    assert client.get(url,headers=TEACHER).json()['labels']==result['labels']
    approved=client.post(f'/api/admin/labels/{lv}/approve',headers=TEACHER,json={}).json()['id']
    assert client.put(url,json=body|{'revision':1},headers=TEACHER).status_code==409
    assert client.get(f'/api/admin/labels/{approved}/classes/slices/{si}',headers=TEACHER).json()['labels']==result['labels']
    data=client.get(f'/api/admin/labels/{approved}/export',headers=TEACHER)
    with zipfile.ZipFile(io.BytesIO(data.content)) as z:
        manifest=json.loads(z.read('manifest.json'))
        fixed=nib.Nifti1Image.from_bytes(gzip.decompress(z.read(manifest['primary_annotation_file'])))
        prediction=nib.Nifti1Image.from_bytes(gzip.decompress(z.read(manifest['raw_model_output']['file'])))
        np.testing.assert_array_equal(np.asarray(prediction.dataobj),raw)
        np.testing.assert_array_equal(extract_slice(np.asarray(fixed.dataobj),item['plane'],si),edited)
        np.testing.assert_array_equal(fixed.affine,np.array(case.meta['orig_affine']))

    reopen = f'/api/admin/workflow/versions/{approved}/reopen'
    request = {'request_id': 'continue-reviewed-version'}
    assert client.post(reopen,json=request).status_code==403
    fork = client.post(reopen,json=request,headers=TEACHER).json()
    assert (fork['base_version_id'],fork['resume_slice'],fork['resume_class'],fork['saved_count'])==(approved,si,11,1)
    assert client.post(reopen,json=request,headers=TEACHER).json()['id']==fork['id']
    draft = fork['label_version_id']
    draft_url = f'/api/admin/labels/{draft}/classes/slices/{si}'
    assert client.get(draft_url,headers=TEACHER).json()['labels']==result['labels']
    original_url = f'/api/admin/labels/{approved}/classes/slices/{si}'
    mask[0,1]=1
    changed = client.put(draft_url,json=body|{'mask':encode_mask(mask),'revision':1},headers=TEACHER).json()
    assert changed['labels']!=result['labels']
    assert client.get(original_url,headers=TEACHER).json()['labels']==result['labels']
    checkpoint=client.post(f'/api/admin/labels/{draft}/approve',headers=TEACHER,json={}).json()['id']
    assert client.get(f'/api/admin/workflow/versions/{checkpoint}',headers=TEACHER).json()['base_version_id']==approved
    restored=client.post(reopen,json={'request_id':'restore-earlier-checkpoint'},headers=TEACHER).json()['label_version_id']
    assert restored!=draft
    assert client.get(f'/api/admin/labels/{restored}/classes/slices/{si}',headers=TEACHER).json()['labels']==result['labels']
    assert client.get(f'/api/admin/labels/{checkpoint}/classes/slices/{si}',headers=TEACHER).json()['labels']==changed['labels']
    for v in (draft,restored,checkpoint):
        raw_slice=client.get(f'/api/admin/labels/{v}/bi-jros/slices/{si}',headers=TEACHER).json()['labels']
        assert raw_slice==initial['labels']


def test_llm_tool_call_and_actual_receipt(monkeypatch):
    from app import assistant
    monkeypatch.setenv('ZSYY_AGENT_BASE_URL','https://example.invalid/v1')
    monkeypatch.setenv('ZSYY_AGENT_MODEL','test')
    calls=[]
    tool={'id':'call_test','type':'function','function':{'name':'select_class','arguments':'{"label_value":22}'}}
    def post(url,**kw):
        calls.append(kw['json'])
        msg={'tool_calls':[tool]} if len(calls)==1 else {'content':'标签22已选中，请修正轮廓。'}
        return SimpleNamespace(raise_for_status=lambda:None,json=lambda:{'choices':[{'message':msg}]})
    monkeypatch.setattr(assistant.httpx,'post',post)
    result=assistant.advise('我想调整编号22那一块','llm',{'stage':'edit','method':'bi_jros','secret_path':'DO_NOT_SEND'})
    assert result['action']=='select_class' and result['arguments']=={'label_value':22}
    assert 'DO_NOT_SEND' not in json.dumps(calls)
    names=[t['function']['name'] for t in calls[0]['tools']]
    assert 'review_finish' in names and 'approve' not in names and 'select_box' not in names and 'correct_add' in names
    assert assistant.observe(tool,'已选择标签22')['reply'].startswith('标签22')
    assert calls[1]['messages'][-1]['role']=='tool'
    assert calls[1]['messages'][-1]['content']=='已选择标签22'


def test_local_context_and_unavailable_model(monkeypatch):
    from app import assistant
    monkeypatch.setattr(assistant.bi_jros,'status',lambda:{'configured':True})
    assert assistant.advise('帮我分割这例脑影像','local',{'stage':'choose','dataset_id':'oasis_local'})['action']=='start_bijros'
    for method in ('bi_jros','bi_jros_atlas'):
        for stage, tool in (('edit','correct_add'),('correction','select_box')):
            for instruction in ('帮我画','框选','AI 框选修正'):
                assert assistant.advise(instruction,'local',{'stage':stage,'method':method})['action']==tool
    assert assistant.advise('修正标签11','local',{'stage':'edit','method':'bi_jros'})['arguments']=={'label_value':11}
    assert 'action' not in assistant.advise('不要修正标签11','local',{'stage':'edit','method':'bi_jros'})


@pytest.mark.parametrize('name,args',[('approve','{}'),('select_class','{"label_value":999}'),('save_draft','{"path":"x"}')])
def test_llm_invalid_tool_is_rejected(monkeypatch,name,args):
    from app import assistant
    monkeypatch.setenv('ZSYY_AGENT_BASE_URL','https://example.invalid/v1')
    monkeypatch.setenv('ZSYY_AGENT_MODEL','test')
    monkeypatch.setattr(assistant.httpx,'post',lambda *a,**kw:SimpleNamespace(raise_for_status=lambda:None,json=lambda:{'choices':[{'message':{'tool_calls':[{'id':'x','function':{'name':name,'arguments':args}}]}}]}))
    with pytest.raises(assistant.svc.ServiceError):
        assistant.advise('给我操作一下','llm',{'stage':'edit','method':'bi_jros'})
