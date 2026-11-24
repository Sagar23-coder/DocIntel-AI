import json, sqlite3, time
from fastapi.testclient import TestClient
from app import store, generation, cloud, accounts, security, semantic
from app.main import app

CREDS={'password':'fixture-password-123','cloud_consent':True}
def reg(client,name):
    r=client.post('/api/account/register',json={**CREDS,'username':name});assert r.status_code==201,r.text
    client.headers["X-DocIntel-Workspace"]=r.json()["user"]["workspace"]

def test_guest_never_writes_content(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path)
    monkeypatch.setattr(generation,'invoke',lambda s,p,**kw:('Temporary answer',{}))
    with TestClient(app) as c:
        assert c.get('/api/account/me').json()=={'user':None}
        assert c.get('/api/documents').status_code==401
        doc=c.post('/api/guest/extract',content=b'guest-only-private-marker',headers={'Content-Type':'application/octet-stream','X-DocIntel-Filename':'temporary.txt'}).json()
        r=c.post('/api/guest/chat',json={'query':'Hello','documents':[doc],'cloud_consent':True});assert r.status_code==200,r.text
        assert not list(tmp_path.rglob('*'))
        assert c.get('/api/research/sessions').status_code==401
        assert c.post('/api/guest/chat',json={'query':'Hello'}).status_code==400

def test_guest_context_and_document(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path)
    def invoke(s,p,**kw):
        if 'evidence' in p:return 'Temporary document [1]',{}
        assert p.get('conversation')==[{'question':'hello','answer':'hi'}];return 'Continued',{}
    monkeypatch.setattr(generation,'invoke',invoke)
    with TestClient(app) as c:
        doc=c.post('/api/guest/extract',content=b'Total Quality Management.',headers={'X-DocIntel-Filename':'sample.txt'}).json()
        r=c.post('/api/guest/chat',json={'query':'What is the subject?','documents':[doc],'recent_document_id':doc['id'],'cloud_consent':True});assert r.status_code==200,r.text
        assert r.json()['citations']==[1]
        r=c.post('/api/guest/chat',json={'query':'Hello','history':[{'query':'hello','answer':'hi'}],'cloud_consent':True});assert r.status_code==200,r.text
        assert not list(tmp_path.rglob('*'))

def test_account_isolation_stream_and_delete(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path)
    monkeypatch.setattr(generation,'invoke',lambda s,p,**kw:('Account A response',{}))
    with TestClient(app) as a, TestClient(app) as b:
        reg(a,'account_a');reg(b,'account_b')
        doc=a.post('/api/documents',files={'file':('a.txt',b'private A marker')}).json()['id']
        assert a.post('/api/memory',json={'text':'private A preference'}).status_code==201
        r=a.post('/api/research/stream',json={'query':'hello'});assert r.status_code==200,r.text
        result=[json.loads(l)['result'] for l in r.text.splitlines() if json.loads(l)['type']=='result'][0];sid=result['session']
        assert len(a.get('/api/research/sessions/'+sid).json())==1
        assert b.get('/api/documents').json()==[] and b.get('/api/documents/'+doc).status_code==404
        assert b.delete('/api/documents/'+doc).status_code==404
        assert b.get('/api/research/sessions/'+sid).json()==[]
        assert b.get('/api/memory').json()['items']==[]
        assert b.delete('/api/research/sessions/'+sid).status_code==200
        assert len(a.get('/api/research/sessions/'+sid).json())==1
        assert a.post('/api/account/logout',json={}).status_code==200
        assert a.get('/api/memory').status_code==401
        r=a.post('/api/account/login',json={**CREDS,'username':'account_a'});assert r.status_code==200
        a.headers['X-DocIntel-Workspace']=r.json()['user']['workspace']
        assert len(a.get('/api/memory').json()['items'])==1
        assert a.request('DELETE','/api/account',json={'password':CREDS['password']}).status_code==200
        assert a.get('/api/documents').status_code==401
        assert len(list((tmp_path/'accounts').iterdir()))==1
        assert b.get('/api/documents').json()==[]

def test_global_and_personal_quota(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path);monkeypatch.setenv('GROQ_API_KEY','fixture-secret');monkeypatch.setenv('DOCINTEL_ALLOW_CLOUD','true');monkeypatch.setenv('DOCINTEL_USER_DAILY_CALLS','1');monkeypatch.setenv('DOCINTEL_GLOBAL_DAILY_CALLS','2')
    from pytest import raises
    token=store.USER.set('fixture-a')
    try:
        cloud.record_start(10)
        with raises(cloud.CloudError):cloud.record_start(10)
    finally:store.USER.reset(token)
    token=store.USER.set('fixture-b')
    try:cloud.record_start(10)
    finally:store.USER.reset(token)
    with raises(cloud.CloudError):cloud.record_start(10)

def test_session_credentials_not_plaintext(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path)
    with TestClient(app) as c:
        reg(c,'account_a');cookie=c.cookies.get(accounts.COOKIE)
        raw=(tmp_path/'accounts.sqlite3').read_bytes()
        assert CREDS['password'].encode() not in raw and cookie.encode() not in raw
        with accounts.db() as db:db.execute('UPDATE sessions SET expires=?',(time.time()-1,))
        assert c.get('/api/documents').status_code==401

def test_stale_tab_cannot_access_new_account(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path)
    with TestClient(app) as c:
        reg(c,'account_a');old=c.headers['X-DocIntel-Workspace'];reg(c,'account_b')
        assert c.post('/api/memory',json={'text':'wrong workspace'},headers={'X-DocIntel-Workspace':old}).status_code==409
        assert c.get('/api/memory').json()['items']==[]
        assert c.get('/api/documents',headers={'X-DocIntel-Workspace':old}).status_code==409

def test_guest_cloud_ledger_does_not_save_content(tmp_path,monkeypatch):
    import httpx
    monkeypatch.setattr(store,'DATA',tmp_path);monkeypatch.setenv('GROQ_API_KEY','fixture-secret');monkeypatch.setenv('DOCINTEL_ALLOW_CLOUD','true')
    orig=httpx.Client
    def handler(req):
        assert req.headers['authorization']=='Bearer fixture-secret'
        assert b'fixture-secret' not in req.content
        return httpx.Response(200,json={'choices':[{'message':{'content':'answer'}}],'usage':{'total_tokens':10}})
    monkeypatch.setattr(cloud.httpx,'Client',lambda *a,**kw:orig(*a,**kw,transport=httpx.MockTransport(handler)))
    with TestClient(app) as c:
        r=c.post('/api/guest/chat',json={'query':'guest-private-marker fixture-secret','cloud_consent':True});assert r.status_code==200,r.text
        assert not (tmp_path/'docintel.sqlite3').exists() and not (tmp_path/'accounts').exists()
        path=tmp_path/'groq_usage.sqlite3';assert path.is_file()
        raw=path.read_bytes();assert b'guest-private-marker' not in raw and b'fixture-secret' not in raw and b'answer' not in raw
        with cloud.ledger() as db:assert db.execute('SELECT principal FROM calls').fetchone()[0]=='guest-pool'

def test_account_consent_and_auth_throttling(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path);monkeypatch.setenv('GROQ_API_KEY','fixture-secret');monkeypatch.setenv('DOCINTEL_ALLOW_CLOUD','true')
    with TestClient(app) as c:
        r=c.post('/api/account/register',json={'username':'privacy_test','password':CREDS['password']});assert r.status_code==201
        c.headers['X-DocIntel-Workspace']=r.json()['user']['workspace']
        assert c.get('/api/usage').json()['enabled'] is False
        assert c.put('/api/cloud-consent',json={'enabled':True}).status_code==200
        assert c.get('/api/usage').json()['enabled'] is True
        assert c.post('/api/account/logout',json={}).status_code==200
        for _ in range(7):assert c.post('/api/account/login',json={'username':'privacy_test','password':'wrong-password-123'}).status_code==401
        assert c.post('/api/account/login',json={'username':'privacy_test','password':CREDS['password']}).status_code==429
