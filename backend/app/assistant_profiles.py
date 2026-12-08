"""Persisted local assistant connections. Secrets are never returned by read APIs."""
import os
from urllib.parse import urlsplit, urlunsplit
import httpx
from . import db
from .services import ServiceError


def normalize_url(value):
    value = value.strip().rstrip('/')
    if value.endswith('/chat/completions'):
        value = value[:-len('/chat/completions')]
    try:
        parts = urlsplit(value)
        _ = parts.port
    except ValueError:
        raise ServiceError(422, '服务地址格式不正确')
    if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ServiceError(422, '请填写不带账号、查询参数或片段的 HTTP(S) 服务地址')
    if parts.scheme == 'http' and parts.hostname not in ('localhost', '127.0.0.1', '::1'):
        raise ServiceError(422, '远程服务请使用 HTTPS；本机服务可使用 HTTP')
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip('/'), '', ''))


def state(conn):
    rows = conn.execute('SELECT id,name,base_url,model,api_key,created_at FROM assistant_profiles ORDER BY id DESC').fetchall()
    selected = conn.execute('SELECT mode,profile_id FROM assistant_selection WHERE id=1').fetchone()
    return {'mode': selected['mode'] if selected else 'local',
            'active_id': selected['profile_id'] if selected else None,
            'profiles': [{k: row[k] for k in ('id','name','base_url','model','created_at')} | {'has_key': bool(row['api_key'])} for row in rows]}


def get_profile(conn, profile_id):
    row = conn.execute('SELECT * FROM assistant_profiles WHERE id=?', (profile_id,)).fetchone()
    if row is None:
        raise ServiceError(404, '这条模型配置不存在，请刷新后重试')
    return dict(row)


def select(conn, mode, profile_id=None):
    if mode == 'llm':
        if profile_id is None:
            raise ServiceError(422, '请选择一条已保存的模型配置')
        get_profile(conn, profile_id)
    with conn:
        conn.execute('INSERT INTO assistant_selection(id,mode,profile_id) VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET mode=excluded.mode,profile_id=excluded.profile_id', (mode, profile_id))
    return state(conn)


def save(conn, name, base_url, model, api_key):
    base_url = normalize_url(base_url)
    name, model, api_key = name.strip(), model.strip(), api_key.strip()
    if not model or not name:
        raise ServiceError(422, '请填写备注名称和模型名')
    if '\n' in api_key or '\r' in api_key:
        raise ServiceError(422, 'API Key 不能包含换行')
    with conn:
        cursor = conn.execute('INSERT INTO assistant_profiles(name,base_url,model,api_key,created_at) VALUES(?,?,?,?,?)', (name,base_url,model,api_key,db.now_iso()))
        conn.execute('INSERT INTO assistant_selection(id,mode,profile_id) VALUES(1,\'llm\',?) ON CONFLICT(id) DO UPDATE SET mode=excluded.mode,profile_id=excluded.profile_id', (cursor.lastrowid,))
    return state(conn)


def connection(conn=None):
    if conn is not None:
        current = state(conn)
        if current['active_id'] is not None:
            return get_profile(conn, current['active_id'])
    if os.environ.get('ZSYY_AGENT_BASE_URL') and os.environ.get('ZSYY_AGENT_MODEL'):
        return {'base_url': normalize_url(os.environ['ZSYY_AGENT_BASE_URL']), 'model': os.environ['ZSYY_AGENT_MODEL'], 'api_key': os.environ.get('ZSYY_AGENT_API_KEY','')}
    return None


def chat(config, message):
    headers = {'Authorization': 'Bearer ' + config['api_key']} if config['api_key'] else {}
    try:
        response = httpx.post(config['base_url'] + '/chat/completions', headers=headers, timeout=30, follow_redirects=False,
            json={'model':config['model'], 'temperature':0, 'messages':[
                {'role':'system','content':'你是医学影像标注流程助手。只解释如何框选、画笔修正、保存和复核，不给诊断、不声称已处理影像。回复不超过150字。'},
                {'role':'user','content':message}]})
        if response.status_code in (401,403):
            raise ServiceError(502, '认证失败，请检查 API Key 和模型访问权限')
        if response.status_code == 404:
            raise ServiceError(502, '接口或模型不存在，请检查服务地址与模型名')
        if response.status_code == 429:
            raise ServiceError(502, '服务限流或额度不足，请稍后重试并检查账户额度')
        response.raise_for_status()
        reply = response.json()['choices'][0]['message']['content']
        if not isinstance(reply,str) or not reply.strip():
            raise ValueError('empty reply')
        return reply[:2000]
    except httpx.TimeoutException:
        raise ServiceError(503, '连接超时，请检查服务地址和网络后重试') from None
    except (httpx.HTTPError,KeyError,ValueError,IndexError,TypeError):
        raise ServiceError(503, '服务调用失败，请检查地址、模型名和接口兼容性') from None


def update(conn, profile_id, name, base_url, model, api_key):
    old = get_profile(conn, profile_id)
    base_url = normalize_url(base_url)
    name, model = name.strip(), model.strip()
    if not name or not model:
        raise ServiceError(422, '请填写备注名称和模型名')
    key = old['api_key'] if api_key is None else api_key.strip()
    if '\n' in key or '\r' in key:
        raise ServiceError(422, 'API Key 不能包含换行')
    with conn:
        conn.execute('UPDATE assistant_profiles SET name=?,base_url=?,model=?,api_key=? WHERE id=?', (name,base_url,model,key,profile_id))
    return state(conn)


def remove(conn, profile_id):
    get_profile(conn, profile_id)
    with conn:
        conn.execute("UPDATE assistant_selection SET mode='local',profile_id=NULL WHERE profile_id=?", (profile_id,))
        conn.execute('DELETE FROM assistant_profiles WHERE id=?',(profile_id,))
    return state(conn)
