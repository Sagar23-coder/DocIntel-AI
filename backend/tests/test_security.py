import io, zipfile
import pytest
from fastapi.testclient import TestClient
from app import store, security, generation, semantic, ingestion
from app.main import app

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path)
    with TestClient(app) as c:
        r=c.post("/api/account/register",json={"username":"fixture_user","password":"fixture-password-123","cloud_consent":True});assert r.status_code==201
        c.headers["X-DocIntel-Workspace"]=r.json()["user"]["workspace"]
        yield c


def test_public_fails_closed(monkeypatch):
    monkeypatch.setenv('DOCINTEL_DEPLOYMENT','public')
    with pytest.raises(RuntimeError,match='explicit allowed hostnames'):
        security.validate_configuration()
    with pytest.raises(RuntimeError):
        with TestClient(app): pass


def test_local_disallows_public_host(client,monkeypatch):
    monkeypatch.setenv('DOCINTEL_ALLOWED_HOSTS','public.example')
    assert client.get('/api/health',headers={'host':'public.example'}).status_code==400
    with pytest.raises(RuntimeError): security.validate_configuration()


def test_public_https_origin_and_auth(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path)
    monkeypatch.setenv('DOCINTEL_DEPLOYMENT','public')
    monkeypatch.setenv('DOCINTEL_ALLOWED_HOSTS','public.example')
    monkeypatch.setenv('DOCINTEL_ENCRYPTED_STORAGE_CONFIRMED','true')
    monkeypatch.setenv('DOCINTEL_PARSER_URL','http://parser:8001')
    with TestClient(app,base_url='https://public.example') as c:
        assert c.get('/api/documents').status_code==401
        assert c.get('http://public.example/api/health',headers={'x-forwarded-proto':'https'}).status_code==403
        assert c.get('https://other.example/api/health').status_code==400
        payload={'username':'fixture_public','password':'fixture-password-123','cloud_consent':True}
        assert c.post('/api/account/register',json=payload).status_code==403
        r=c.post('/api/account/register',json=payload,headers={'origin':'https://public.example'})
        assert r.status_code==201 and 'Secure' in r.headers['set-cookie'] and 'HttpOnly' in r.headers['set-cookie']
        c.headers['X-DocIntel-Workspace']=r.json()['user']['workspace']
        assert c.get('/api/documents').status_code==200
        assert c.post('/api/memory',json={'text':'fixture'},headers={'origin':'https://evil.example'}).status_code==403
        assert c.post('/api/memory',json={'text':'fixture'},headers={'origin':'https://public.example'}).status_code==201


def test_response_headers_and_no_openapi(client):
    r=client.get('/api/health')
    assert r.headers['cache-control']=='no-store'
    assert r.headers['x-frame-options']=='DENY'
    assert "script-src 'self'" in r.headers['content-security-policy']
    assert client.get('/openapi.json').status_code==404


def test_private_errors_not_echoed(client,monkeypatch):
    def fail(*args,**kwargs): raise RuntimeError('internal secret and machine path')
    monkeypatch.setattr(generation,'invoke',fail)
    r=client.post('/api/research/auto',json={'query':'Hello'})
    assert r.status_code==503 and 'internal secret' not in r.text
    r=client.post('/api/research/auto',json={'query':{'secret':'never echo this'}})
    assert r.status_code==400 and 'never echo this' not in r.text


def test_upload_bounds_and_zip_expansion(client,monkeypatch):
    assert client.post('/api/documents',content=b'',headers={'content-length':str(security.MAX_BODY+1)}).status_code==413
    monkeypatch.setattr(ingestion,'MAX_TEXT',8)
    assert client.post('/api/documents',files={'file':('big.txt',b'a long text')}).status_code==422
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for i in range(1001): z.writestr(str(i),'')
    assert client.post('/api/documents',files={'file':('large.docx',stream.getvalue())}).status_code==422
    assert client.get('/api/documents').json()==[]


def test_heavy_operation_limit(client):
    assert security.WORK.acquire(blocking=False)
    assert security.WORK.acquire(blocking=False)
    try:
        assert client.post('/api/research/auto',json={'query':'Hello'}).status_code==429
    finally:
        security.WORK.release(); security.WORK.release()
