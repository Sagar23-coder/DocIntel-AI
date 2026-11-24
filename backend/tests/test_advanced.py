import pytest
from fastapi.testclient import TestClient
from app import store, advanced, generation, knowledge, semantic
from app.main import app

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path)
    with TestClient(app) as c:
        r=c.post("/api/account/register",json={"username":"fixture_user","password":"fixture-password-123","cloud_consent":True});assert r.status_code==201
        c.headers["X-DocIntel-Workspace"]=r.json()["user"]["workspace"]
        yield c

def upload(c,name,text):
    return c.post('/api/documents',files={'file':(name,text.encode())}).json()['id']

def test_fusion_deduplicates_and_rewards_overlap():
    a={'id':1,'document_id':'x','score':99}; b={'id':2,'document_id':'x','score':.1}; c={'id':3,'document_id':'y','score':.8}
    hits=advanced.fuse([[a,b],[c,b]])
    assert [h['id'] for h in hits][0]==2 and len(hits)==3

def test_grounded_research_history_and_scope(client,monkeypatch):
    a=upload(client,'cats.txt','Cats are mammals and have whiskers.'); b=upload(client,'cars.txt','Cars use engines.')
    calls=[]
    def invoke(system,payload,**kwargs):
        calls.append(payload)
        if 'previous_questions' in payload: return 'cats whiskers',{}
        assert all(e['source']=='cats.txt' for e in payload['evidence'])
        return 'Cats have whiskers. [1]',{'total_tokens':23}
    monkeypatch.setattr(generation,'invoke',invoke)
    req={'query':'cats','mode':'bm25','document_id':a}
    r=client.post('/api/research',json=req); assert r.status_code==200,r.text
    first=r.json(); assert first['answer']=='Cats have whiskers. [1]' and first['citations']==[1]
    assert first['trace'] and first['usage']['total_tokens']==23
    r=client.post('/api/research',json={**req,'query':'What about them?','session':first['session']}); assert r.status_code==200,r.text
    assert r.json()['rewritten_query']=='cats whiskers' and calls[1]['previous_questions']==['cats']
    assert len(client.get('/api/research/sessions/'+first['session']).json())==2
    assert client.get('/api/research/sessions').json()[0]['turns']==2
    assert client.get('/api/stats').json()['queries']==2
    assert client.delete('/api/documents/'+b).status_code==200
    assert client.get('/api/research/sessions').json()==[]

def test_invalid_citation_and_empty_evidence(client,monkeypatch):
    upload(client,'a.txt','zebra stripes')
    monkeypatch.setattr(generation,'invoke',lambda *args,**kwargs:('Invented answer [999]',{}))
    r=client.post('/api/research',json={'query':'zebra','mode':'bm25'}).json()
    assert r['answer_status']=='invalid_citations' and r['citations']==[] and 'Invented' not in r['answer']
    r=client.post('/api/research',json={'query':'unmatchableword','mode':'bm25'}).json()
    assert r['answer_status']=='no_evidence'

def test_generation_failure_and_retrieval_only(client,monkeypatch):
    upload(client,'a.txt','zebra stripes')
    def fail(*args,**kwargs): raise generation.GenerationError('offline')
    monkeypatch.setattr(generation,'invoke',fail)
    assert client.post('/api/research',json={'query':'zebra','mode':'bm25'}).status_code==503
    r=client.post('/api/research',json={'query':'zebra','mode':'bm25','generate':False})
    assert r.status_code==200 and r.json()['answer'] is None

def test_hybrid_and_reranking_contract(client,monkeypatch):
    upload(client,'a.txt','zebra stripes'); upload(client,'b.txt','zebra grass')
    def fake(q,k,scope,**kwargs):
        rows=semantic.rows(); return {'hits':[{**r,'score':.8} for r in reversed(rows)],'examined_chunks':len(rows),'new_vectors':0}
    monkeypatch.setattr(semantic,'search',fake)
    class Reranker:
        def predict(self,pairs,**kwargs): return [1 if 'grass' in p[1] else 0 for p in pairs]
    monkeypatch.setattr(advanced,'cross_encoder',lambda:Reranker())
    r=client.post('/api/research',json={'query':'zebra','mode':'hybrid','generate':False,'rerank':True,'top_k':1})
    assert r.status_code==200,r.text
    assert r.json()['hits'][0]['name']=='b.txt' and r.json()['hits'][0]['rerank_score']==1
    assert client.get('/api/stats').json()['queries']==1

def test_map_pca():
    records=[{'id':'a','name':'A','chunks':2,'vector':[1.,0.]},{'id':'b','name':'B','chunks':1,'vector':[.99,.01]},{'id':'c','name':'C','chunks':1,'vector':[0.,1.]}]
    p=knowledge.project(records)
    assert len(p['nodes'])==3 and len(p['edges'])==1
    assert all(-1<=n['x']<=1 and -1<=n['y']<=1 for n in p['nodes'])
    assert knowledge.project([])=={'nodes':[],'edges':[]}
    assert knowledge.project(records[:1])['nodes'][0]['x']==0
