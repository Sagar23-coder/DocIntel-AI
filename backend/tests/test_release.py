import pytest
from fastapi.testclient import TestClient
from app import store,generation,benchmark
from app.main import app

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path)
    with TestClient(app) as c:
        r=c.post("/api/account/register",json={"username":"fixture_user","password":"fixture-password-123","cloud_consent":True});assert r.status_code==201
        c.headers["X-DocIntel-Workspace"]=r.json()["user"]["workspace"]
        yield c

def test_metrics():
    assert benchmark.metrics(['a','c','b'],['a','b'],3)=={'precision':2/3,'recall':1,'mrr':1}
    assert benchmark.metrics(['x','a'],['a'],2)['mrr']==.5
    assert benchmark.metrics(['x'],[],3) is None

def test_playground_comparison_no_history(client,monkeypatch):
    client.post('/api/documents',files={'file':('test.txt',b'RAG means Retrieval-Augmented Generation.')})
    monkeypatch.setattr(generation,'installed_models',lambda:['local-model'])
    calls=[]
    def invoke(system,payload,**options):
        calls.append(options)
        return ('Grounded answer [1]' if 'evidence' in payload else 'General answer'),{}
    monkeypatch.setattr(generation,'invoke',invoke)
    req={'query':'RAG','mode':'bm25','model':'local-model','strategy':'both','temperature':.2,'max_tokens':128}
    r=client.post('/api/playground',json=req);assert r.status_code==200,r.text
    d=r.json();assert d['document']['answer']=='Grounded answer [1]' and d['general']['answer']=='General answer'
    assert calls==[{'model':'local-model','temperature':.2,'max_tokens':128}]*2
    assert client.get('/api/research/sessions').json()==[]
    assert client.get('/api/stats').json()['queries']==0
    assert client.post('/api/playground',json={**req,'model':'not-installed'}).status_code==422

def test_isolated_benchmark(client):
    client.post('/api/documents',files={'file':('private.txt',b'Private user content.')})
    assert client.get('/api/evaluation/latest').json() is None
    r=client.post('/api/evaluation',json={'modes':['bm25'],'top_k':3}); assert r.status_code==200,r.text
    result=r.json()['results'][0]; assert result['status']=='complete' and len(result['cases'])==8
    assert 0<=result['recall']<=1 and result['mean_retrieval_ms']>=0
    assert client.get('/api/evaluation/latest').json()==r.json()
    assert [d['name'] for d in client.get('/api/documents').json()]==['private.txt']
    assert client.get('/api/stats').json()['queries']==0
    assert client.get('/api/experiment/latest').json() is None
