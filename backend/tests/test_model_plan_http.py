"""Model plan -> preview -> human acceptance, against synthetic images only."""
import base64
import gzip
import sqlite3

from fastapi.testclient import TestClient
import nibabel as nib
import numpy as np
import pytest

from app.config import get_settings
from app.main import create_app
from app.review_agent import vision


@pytest.fixture
def workbench(tmp_path, monkeypatch):
    monkeypatch.setenv('ZSYY_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('ZSYY_DB_PATH', str(tmp_path/'test.db'))
    monkeypatch.setattr(vision, '_config', lambda: ('test','model',''))
    monkeypatch.setattr(vision.secrets, 'randbelow', lambda _:2345)
    with TestClient(create_app(get_settings()), headers={'X-Demo-Role':'teacher'}) as api:
        image = np.zeros((31,37,9), np.float32)
        image[8:24,10:28,:] = 120
        volume = nib.Nifti1Image(image, np.diag([-1.1,1.5,4,1]))
        task = 'msd_task02_heart'
        imported = api.post('/api/admin/cases/import-target', data={'task_id':task},
                            files={'image':('synthetic.nii.gz',gzip.compress(volume.to_bytes()))}).json()
        case = imported['case_id']
        box = [7,8,24,29]
        payload = dict(case_id=case,task_id=task,request_id='synthetic-run',method_id='seeded_region_growing',
                       prompt=dict(plane='axial',slice_index=3,label_value=1,box=box,seed_xy=[12,13]))
        assert api.post('/api/admin/segmentation/runs',json=payload).status_code==200
        run = api.get('/api/admin/segmentation/runs/synthetic-run').json()
        assert run['status']=='succeeded'
        question = dict(case_id=case,task_id=task,label_version_id=run['label_version_id'],expected_revision=0,
                        plane='axial',slice_index=3,label_value=1,box=box,consent_external=True,message='请只收窄右边一层')
        query = {k:question[k] for k in ('case_id','task_id','label_version_id','plane','slice_index','label_value')}
        yield api, question, query, tmp_path/'test.db'


def response(question, **changes):
    return dict(view_check='3345', reply='只收窄右侧一层，保留其余轮廓。', action='remove',
                edit_plan=dict(operation='shrink',bbox=question['box'],component_ids=[],region_ids=[],
                               radius_px=1,direction='right',reason='只收窄右侧')) | changes


def test_http_preview_exact_save_and_reject_stale_plan(workbench, monkeypatch):
    api, question, query, _ = workbench
    monkeypatch.setattr(vision,'_completion',lambda *a:(response(question),'synthetic-request'))
    before = api.get('/api/admin/imaging/frame',params=query).json()
    r = api.post('/api/admin/corrections/ask',json=question)
    assert r.status_code==200,r.text
    answer = r.json()
    assert answer['execution']['added_pixels']==0 and answer['execution']['removed_pixels']>0
    assert answer['execution']['operation']=='shrink'
    unchanged = api.get('/api/admin/imaging/frame',params=query).json()
    assert unchanged['mask']==before['mask'] and unchanged['revision']==0
    selection = dict(preview_id=answer['preview']['preview_id'],expected_revision=0,
                     accepted_region_ids=[r['region_id'] for r in answer['preview']['regions']])
    score = api.post('/api/admin/corrections/score',json=selection)
    assert score.status_code==200,score.text
    saved = api.post('/api/admin/corrections/accept',json=selection|{'request_id':'accept-model-plan','mask_digest':score.json()['mask_digest']})
    assert saved.status_code==200,saved.text
    after = api.get('/api/admin/imaging/frame',params=query).json()
    old = np.frombuffer(base64.b64decode(before['mask']),np.uint8).reshape(before['height'],before['width']).astype(bool)
    current = np.frombuffer(base64.b64decode(after['mask']),np.uint8).reshape(old.shape).astype(bool)
    assert not (current & ~old).any()
    assert int((old & ~current).sum())==answer['execution']['removed_pixels']
    yy,xx = np.where(old & ~current)
    assert all(not old[y,x+1] for y,x in zip(yy,xx))  # Only original right-edge pixels removed.
    history = api.get(f"/api/admin/imaging/versions/{question['label_version_id']}/history").json()
    assert history['history'][0]['model_plan']['operation']=='shrink'
    assert history['history'][0]['saved_pixels']['removed']==answer['execution']['removed_pixels']
    assert api.post('/api/admin/corrections/ask',json=question).status_code==409


@pytest.mark.parametrize('changes',[{'edit_plan':None},{'action':'none','edit_plan':None}])
def test_no_valid_instruction_means_no_preview_or_write(workbench, monkeypatch, changes):
    api,question,query,_ = workbench
    monkeypatch.setattr(vision,'_completion',lambda *a:(response(question,**changes),'synthetic-request'))
    before = api.get('/api/admin/imaging/frame',params=query).json()
    answer = api.post('/api/admin/corrections/ask',json=question).json()
    assert 'preview' not in answer
    after = api.get('/api/admin/imaging/frame',params=query).json()
    assert after['revision']==0 and after['mask']==before['mask']


def test_concurrent_revision_during_model_call_discards_plan(workbench, monkeypatch):
    api,question,_,path = workbench
    def remote(*args):
        with sqlite3.connect(path) as conn:
            conn.execute('UPDATE imaging_versions SET revision=revision+1 WHERE id=?',(question['label_version_id'],))
        return response(question),'synthetic-request'
    monkeypatch.setattr(vision,'_completion',remote)
    assert api.post('/api/admin/corrections/ask',json=question).status_code==409
    with sqlite3.connect(path) as conn:
        assert conn.execute('SELECT COUNT(*) FROM imaging_previews').fetchone()[0]==0


def test_model_geometry_endpoint_never_calls_local_solver(workbench, monkeypatch):
    from app import review_agent
    api,question,query,_ = workbench
    monkeypatch.setattr(review_agent,'propose',lambda *a,**k:pytest.fail('Local rules ran'))
    question = question | {'previous_advice':'只删除框内指定小块，其他部分不变。'}
    def remote(payload,config):
        assert question['previous_advice'] in str(payload)
        return response(question,edit_plan=dict(operation='paint',bbox=question['box'],
            component_ids=[],region_ids=[],radius_px=None,direction='all',reason='模型指定小块',
            remove_polygons=[[[12,13],[14,13],[14,15],[12,15]]],add_polygons=[])),'synthetic-request'
    monkeypatch.setattr(vision,'_completion',remote)
    before = api.get('/api/admin/imaging/frame',params=query).json()
    answer = api.post('/api/admin/corrections/ask',json=question)
    assert answer.status_code==200,answer.text
    answer = answer.json()
    assert answer['execution']['operation']=='paint' and answer['execution']['removed_pixels']==9
    assert answer['execution']['image_segmentation_used'] is False
    assert api.get('/api/admin/imaging/frame',params=query).json()['mask']==before['mask']


def test_old_refine_instruction_cannot_fall_back_to_graph_cut(workbench,monkeypatch):
    from app import review_agent
    api,question,_,_ = workbench
    monkeypatch.setattr(review_agent,'propose',lambda *a,**k:pytest.fail('Local rules ran'))
    payload = response(question)
    payload['edit_plan'].update(operation='refine',radius_px=None,direction='all')
    monkeypatch.setattr(vision,'_completion',lambda *a:(payload,'synthetic-request'))
    answer = api.post('/api/admin/corrections/ask',json=question).json()
    assert 'preview' not in answer and answer['execution']['status']=='needs_clarification'


def test_model_can_paint_explicit_polygon_on_empty_manual_draft(workbench,monkeypatch):
    api,question,_,_ = workbench
    draft = api.post('/api/admin/imaging/manual-drafts',json={
        'case_id':question['case_id'],'task_id':question['task_id'],'request_id':'empty-model-paint'}).json()
    question = question | {'label_version_id':draft['label_version_id'],'message':'请按模型轮廓补画'}
    payload = response(question,action='add',edit_plan=dict(operation='paint',bbox=question['box'],
        component_ids=[],region_ids=[],radius_px=None,direction='all',reason='模型明确指定补画位置',
        add_polygons=[[[12,13],[14,13],[14,15],[12,15]]],remove_polygons=[]))
    monkeypatch.setattr(vision,'_completion',lambda *a:(payload,'synthetic-request'))
    r = api.post('/api/admin/corrections/ask',json=question)
    assert r.status_code==200,r.text
    assert r.json()['execution']['added_pixels']==9
