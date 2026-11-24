import importlib.util
import pytest
from fastapi.testclient import TestClient
from app import semantic, store
from app.main import app

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path)
    with TestClient(app) as c:
        r=c.post("/api/account/register",json={"username":"fixture_user","password":"fixture-password-123","cloud_consent":True});assert r.status_code==201
        c.headers["X-DocIntel-Workspace"]=r.json()["user"]["workspace"]
        yield c

def test_semantic_request_contract(client,monkeypatch):
    called=[]
    def fake(query,top_k,document_id):
        called.append((query,top_k,document_id))
        return {'query':query,'hits':[],'mode':'Semantic · cosine similarity'}
    monkeypatch.setattr(semantic,'search',fake)
    assert client.post('/api/search',json={'query':'test','mode':'semantic','top_k':3,'document_id':'doc'}).status_code==200
    assert called==[('test',3,'doc')]
    assert client.post('/api/search',json={'query':'test','mode':'invalid'}).status_code==400

def test_semantic_failure_is_explicit_and_bm25_still_works(client,monkeypatch):
    def unavailable(*args): raise semantic.SemanticUnavailable('Ollama offline')
    monkeypatch.setattr(semantic,'search',unavailable)
    assert client.post('/api/search',json={'query':'test','mode':'semantic'}).status_code==503
    assert client.post('/api/search',json={'query':'test','mode':'bm25'}).status_code==200

def test_embedding_request(monkeypatch):
    calls=[]
    class FakeResponse:
        def raise_for_status(self): pass
        def json(self): return {'embeddings':[[1.0,0.0]]}
    class FakeClient:
        def __init__(self,**kwargs): pass
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def post(self,url,json): calls.append((url,json)); return FakeResponse()
    monkeypatch.setattr(semantic.httpx,'Client',FakeClient)
    assert semantic.embed(['hello'],'query')==[[1.0,0.0]]
    assert calls[0][1]['input']==['search_query: hello']
    semantic.embed(['hello'],'document')
    assert calls[1][1]['input']==['search_document: hello']

@pytest.mark.skipif(importlib.util.find_spec('qdrant_client') is None,reason='Qdrant dependency not installed')
def test_real_local_qdrant_with_controlled_vectors(client,monkeypatch):
    # Deterministic test doubles only for the embedding model. The vector DB is real.
    monkeypatch.setattr(semantic,'embed',lambda texts,kind:[[1.,0.] if ('feline' in t or 'cat' in t) else [0.,1.] for t in texts])
    a=client.post('/api/documents',files={'file':('a.txt',b'A feline sleeps.')}).json()['id']
    b=client.post('/api/documents',files={'file':('b.txt',b'A car drives.')}).json()['id']
    assert client.post('/api/semantic/index').json()['new_vectors']==2
    assert client.post('/api/semantic/index').json()['new_vectors']==0
    r=client.post('/api/search',json={'query':'cat','mode':'semantic','top_k':1})
    assert r.status_code==200 and r.json()['hits'][0]['document_id']==a
    r=client.post('/api/search',json={'query':'cat','mode':'semantic','document_id':b})
    assert r.json()['hits'][0]['document_id']==b
    assert client.delete('/api/documents/'+a).status_code==200
    assert client.post('/api/semantic/index').json()['indexed_chunks']==1
    assert client.post('/api/search',json={'query':'cat','mode':'semantic','top_k':5}).json()['hits'][0]['document_id']==b
