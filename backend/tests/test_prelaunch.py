"""Regression checks tied to the seven-check launch PDF (no real cloud calls)."""
import io, zipfile, logging, json, pytest
from fastapi.testclient import TestClient
from app import store,security,generation,cloud,accounts,ingestion
from app.main import app

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path)
    with TestClient(app) as c:
        yield c

def register(c,name='review_user'):
    r=c.post('/api/account/register',json={'username':name,'password':'fixture-password-123','cloud_consent':False})
    assert r.status_code==201,r.text
    c.headers['X-DocIntel-Workspace']=r.json()['user']['workspace']

@pytest.mark.parametrize('body',[
    {'query':'Hello','top_k':'3'}, {'query':'Hello','top_k':True},
    {'query':'Hello','unexpected':'not allowed'}, {'query':'x'*2001},
    {'query':123}, {'query':'Hello','document_id':'../private'},
])
def test_strict_search_schema(client,body):
    register(client);r=client.post('/api/search',json=body)
    assert r.status_code==400 and r.json()['detail']=='Invalid request. Check the supplied fields and limits.'

def test_strict_auth_and_nested_guest_inputs(client):
    assert client.post('/api/account/register',json={'username':'test','password':'fixture-password-123','cloud_consent':'true'}).status_code==400
    assert client.post('/api/guest/chat',json={'query':'hello','cloud_consent':True,'history':[{'query':'hello','answer':'hi','extra':1}]}).status_code==400
    assert client.post('/api/guest/chat',json={'query':'hello','cloud_consent':1}).status_code==400
    assert client.post('/api/guest/chat',json={'query':'hello','cloud_consent':True,'documents':[{'id':'00000000-0000-0000-0000-000000000000','name':'a.txt','pages':[['1','text']]}]}).status_code==400

def test_path_query_and_multipart(client):
    register(client)
    assert client.get('/api/documents?owner=other').status_code==400
    assert client.get('/api/documents/bad!id').status_code==400
    assert client.post('/api/documents',files={'file':('a.txt',b'valid')},data={'owner':'other'}).status_code==400
    assert client.post('/api/documents',files=[('file',('a.txt',b'valid')),('file',('b.txt',b'valid'))]).status_code==400
    assert client.post('/api/semantic/index',json={'unexpected':True}).status_code==400
    assert client.post('/api/search',content=b'{"query":"hello"}',headers={'content-type':'text/plain'}).status_code==415
    assert client.get('/api/documents').json()==[]

def test_upload_real_content(client):
    register(client)
    fake_doc=io.BytesIO()
    with zipfile.ZipFile(fake_doc,'w') as z:z.writestr('somefile.txt','text')
    for name,raw in [('renamed.txt',b'MZ\0\x01'),('renamed.pdf',b'not a PDF'),('renamed.docx',fake_doc.getvalue())]:
        assert client.post('/api/documents',files={'file':(name,raw)}).status_code==422
        assert client.post('/api/account/logout',json={}).status_code==200
        assert client.post('/api/guest/extract',content=raw,headers={'X-DocIntel-Filename':name}).status_code==422
        r=client.post('/api/account/login',json={'username':'review_user','password':'fixture-password-123'});assert r.status_code==200
        client.headers['X-DocIntel-Workspace']=r.json()['user']['workspace']
    assert client.get('/api/documents').json()==[]

def test_per_account_ai_limit_and_retry_after(client,monkeypatch,caplog):
    register(client);monkeypatch.setitem(security.ROUTE_LIMITS,'ai',(10,2,60));monkeypatch.setattr(generation,'invoke',lambda *a,**k:('Answer',{}))
    assert client.post('/api/research/auto',json={'query':'Hello'}).status_code==200
    assert client.post('/api/research/auto',json={'query':'Hello'}).status_code==200
    with caplog.at_level(logging.WARNING):
        r=client.post('/api/research/auto',json={'query':'private-marker'})
    assert r.status_code==429 and r.headers['retry-after']=='60'
    assert 'status=429' in caplog.text and 'private-marker' not in caplog.text

def test_ip_limit_shared_between_accounts(client,tmp_path,monkeypatch):
    register(client,'a_user');monkeypatch.setitem(security.ROUTE_LIMITS,'upload',(1,10,3600))
    assert client.post('/api/documents',files={'file':('a.txt',b'private text')}).status_code==201
    with TestClient(app) as other:
        register(other,'b_user');r=other.post('/api/documents',files={'file':('b.txt',b'public text')})
        assert r.status_code==429 and r.headers['retry-after']=='3600'

def test_cross_account_preferences_and_source_query(client,monkeypatch):
    register(client,'owner_user');d=client.post('/api/documents',files={'file':('owner.txt',b'unique confidential marker')}).json()['id']
    assert client.post('/api/memory',json={'text':'owner private preference'}).status_code==201
    with TestClient(app) as other:
        register(other,'different_user')
        assert other.get('/api/documents/'+d).status_code==404
        assert other.delete('/api/documents/'+d).status_code==404
        assert other.post('/api/search',json={'query':'confidential','document_id':d}).json()['hits']==[]
        assert other.put('/api/memory/settings',json={'enabled':False}).status_code==200
        assert other.get('/api/memory').json()['items']==[]
        assert client.get('/api/memory').json()['enabled'] is True
        assert 'owner private preference' in client.get('/api/memory').text

def test_errors_hide_provider_messages(client,monkeypatch,caplog):
    register(client)
    def fail(*a,**kw):raise cloud.CloudError('private-marker /internal/path secret')
    monkeypatch.setattr(generation,'invoke',fail)
    r=client.post('/api/research/auto',json={'query':'Hello'})
    assert r.status_code==503 and 'private-marker' not in r.text and 'internal/path' not in caplog.text
    assert 'no-store' in r.headers['cache-control']

def test_route_inventory_every_api_route_has_rate_class_and_saved_routes_default_private():
    for r in app.routes:
        if not getattr(r,'path','').startswith('/api/'):continue
        for method in r.methods:
            assert security.route_class(r.path,method) in security.ROUTE_LIMITS
            if r.path.startswith('/api/guest/') or r.path in ('/api/health','/api/usage'):assert (r.path,method) in security.PUBLIC_ROUTES
            if r.path.startswith(('/api/research','/api/memory','/api/documents','/api/semantic','/api/stats','/api/playground','/api/evaluation','/api/knowledge-map')):assert (r.path,method) not in security.PUBLIC_ROUTES
