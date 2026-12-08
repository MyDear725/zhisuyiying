from dataclasses import replace
import httpx
import pytest
from fastapi.testclient import TestClient
from app import db, assistant_profiles
from app.config import get_settings
from app.main import create_app

H = {'X-Demo-Role':'teacher'}
ROOT = '/api/admin/assistant'

@pytest.fixture
def configured(tmp_path):
    settings = replace(get_settings(), db_path=tmp_path/'app.db')
    c = db.connect(settings.db_path); db.init_schema(c); c.close()
    with TestClient(create_app(settings)) as client:
        yield client, settings


def add(client, **changes):
    payload = {'name':'日常标注','base_url':'https://example.test/v1/','model':'model-a','api_key':'test-secret-not-real'} | changes
    r=client.post(ROOT+'/profiles',json=payload,headers=H)
    assert r.status_code==200,r.text
    assert 'test-secret-not-real' not in r.text and 'api_key' not in r.json()['profiles'][0]
    return r.json()['active_id']


def test_persistence_selection_and_actual_request(configured, monkeypatch):
    client, settings=configured
    a=add(client)
    b=add(client,name='另一模型',model='model-b',api_key='second-secret')
    assert client.post(ROOT+'/selection',json={'mode':'llm','profile_id':a},headers=H).status_code==200
    seen=[]
    def post(url,**kwargs):
        seen.append((url,kwargs))
        return httpx.Response(200,json={'choices':[{'message':{'content':'先框选再修正'}}]},request=httpx.Request('POST',url))
    monkeypatch.setattr(assistant_profiles.httpx,'post',post)
    with TestClient(create_app(settings)) as reopened:
        state=reopened.get(ROOT+'/profiles',headers=H).json()
        assert state['active_id']==a and len(state['profiles'])==2
        result=reopened.post(ROOT+'/message',json={'assistant':'active','message':'如何修正轮廓？'},headers=H)
        assert result.status_code==200 and result.json()['uses_llm']
    assert seen[0][0]=='https://example.test/v1/chat/completions'
    assert seen[0][1]['json']['model']=='model-a'
    assert seen[0][1]['headers']['Authorization']=='Bearer test-secret-not-real'
    assert seen[0][1]['follow_redirects'] is False
    assert client.post(f'{ROOT}/profiles/{b}/test',headers=H).json()['ok']
    assert seen[-1][1]['json']['model']=='model-b'
    assert client.get(ROOT+'/profiles',headers=H).json()['active_id']==a


def test_edit_keep_clear_delete_and_disable(configured, monkeypatch):
    client,_=configured; a=add(client)
    def no_network(*a,**k): raise AssertionError('Unexpected model request')
    monkeypatch.setattr(assistant_profiles.httpx,'post',no_network)
    body={'name':'改备注','base_url':'https://example.test/v1','model':'model-c'}
    assert client.put(f'{ROOT}/profiles/{a}',json=body,headers=H).json()['profiles'][0]['has_key']
    assert not client.put(f'{ROOT}/profiles/{a}',json=body|{'api_key':''},headers=H).json()['profiles'][0]['has_key']
    assert client.post(ROOT+'/selection',json={'mode':'local'},headers=H).status_code==200
    result=client.post(ROOT+'/message',json={'assistant':'active','message':'如何修正？'},headers=H)
    assert result.json()['uses_llm'] is False
    client.post(ROOT+'/selection',json={'mode':'llm','profile_id':a},headers=H)
    removed=client.delete(f'{ROOT}/profiles/{a}',headers=H).json()
    assert removed=={'mode':'local','active_id':None,'profiles':[]}
    assert client.post(ROOT+'/selection',json={'mode':'llm','profile_id':a},headers=H).status_code==404


@pytest.mark.parametrize('url',['file:///etc/passwd','https://key:secret@example.test/v1','https://example.test/v1?api_key=x','http://example.test/v1'])
def test_bad_urls_rejected(configured,url):
    client,_=configured
    assert client.post(ROOT+'/profiles',headers=H,json={'name':'x','model':'y','base_url':url}).status_code==422
    assert client.get(ROOT+'/profiles',headers=H).json()['profiles']==[]


def test_auth_and_failure_redaction(configured,monkeypatch):
    client,_=configured
    assert client.get(ROOT+'/profiles').status_code==403
    a=add(client)
    def post(url,**kwargs):
        return httpx.Response(401,json={'detail':'test-secret-not-real'},request=httpx.Request('POST',url))
    monkeypatch.setattr(assistant_profiles.httpx,'post',post)
    response=client.post(f'{ROOT}/profiles/{a}/test',headers=H)
    assert response.status_code==502 and 'test-secret-not-real' not in response.text
    assert len(client.get(ROOT+'/profiles',headers=H).json()['profiles'])==1


def test_endpoint_normalization_and_optional_key(configured):
    client,_=configured
    add(client,base_url='http://127.0.0.1:9999/v1/chat/completions/',api_key='')
    p=client.get(ROOT+'/profiles',headers=H).json()['profiles'][0]
    assert p['base_url']=='http://127.0.0.1:9999/v1' and not p['has_key']


def test_selected_profile_drives_tools_and_receipts(configured, monkeypatch):
    client, _ = configured
    add(client, model='tool-model')
    seen = []
    tool = {'id':'call-brush', 'type':'function', 'function':{'name':'select_brush','arguments':'{}'}}
    def post(url, **kwargs):
        seen.append((url, kwargs))
        msg = {'tool_calls':[tool]} if len(seen) == 1 else {'content':'画笔已经打开。'}
        return httpx.Response(200, json={'choices':[{'message':msg}]}, request=httpx.Request('POST',url))
    monkeypatch.setattr(assistant_profiles.httpx, 'post', post)
    reply = client.post(ROOT+'/message', headers=H, json={
        'assistant':'active', 'message':'请给我一个调整方案', 'context':{'stage':'edit','method':'medsam'}})
    assert reply.status_code == 200, reply.text
    assert reply.json()['tool_call'] == tool
    receipt = client.post(ROOT+'/observe', headers=H, json={'tool_call':tool,'result':'已打开画笔'})
    assert receipt.json()['reply'] == '画笔已经打开。'
    assert len(seen) == 2
    for url, kwargs in seen:
        assert url == 'https://example.test/v1/chat/completions'
        assert kwargs['json']['model'] == 'tool-model'
        assert kwargs['headers']['Authorization'] == 'Bearer test-secret-not-real'
        assert kwargs['follow_redirects'] is False
    assert seen[1][1]['json']['messages'][-1]['content'] == '已打开画笔'
    client.post(ROOT+'/selection',headers=H,json={'mode':'local'})
    assert client.post(ROOT+'/observe',headers=H,json={'tool_call':tool,'result':'已打开画笔'}).json()['reply']=='已打开画笔'
    assert len(seen)==2
