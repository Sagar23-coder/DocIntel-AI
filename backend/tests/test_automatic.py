import pytest
from fastapi.testclient import TestClient
from app import store, generation, semantic
from app.main import app

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path)
    def offline(*a,**k): raise semantic.SemanticUnavailable('test without vector runtime')
    monkeypatch.setattr(semantic,'search',offline)
    with TestClient(app) as c:
        r=c.post("/api/account/register",json={"username":"fixture_user","password":"fixture-password-123","cloud_consent":True});assert r.status_code==201
        c.headers["X-DocIntel-Workspace"]=r.json()["user"]["workspace"]
        yield c

def upload(c,name,text):
    return c.post('/api/documents',files={'file':(name,text.encode())}).json()['id']

def ask(c,question,**kw):
    r=c.post('/api/research/auto',json={'query':question,**kw});assert r.status_code==200,r.text
    return r.json()

def test_general_without_documents_and_memory(client,monkeypatch):
    calls=[]
    def invoke(system,payload,**options):
        calls.append(payload);return 'General model answer',{'total_tokens':10}
    monkeypatch.setattr(generation,'invoke',invoke)
    a=ask(client,'What is RAG?'); assert a['route']=='general' and not a['hits'] and not a['citations']
    b=ask(client,'Explain that more',session=a['session']); assert b['route']=='general'
    assert calls[1]['conversation']==[{'question':'What is RAG?','answer':'General model answer'}]
    assert client.get('/api/stats').json()['queries']==0
    assert len(client.get('/api/research/sessions/'+a['session']).json())==2

def test_explicit_document_needs_source(client,monkeypatch):
    def never(*a,**k): pytest.fail('Must not invoke general model')
    monkeypatch.setattr(generation,'invoke',never)
    a=ask(client,'Summarize my PDF');assert a['route']=='document' and a['answer_status']=='no_evidence'
    upload(client,'notes.txt','RAG uses retrieval.')
    a=ask(client,'What does missing.pdf say?');assert a['answer_status']=='no_evidence' and 'missing.pdf' in a['answer']

def test_auto_grounded_and_unrelated(client,monkeypatch):
    upload(client,'rag.txt','RAG means Retrieval-Augmented Generation. The capital of France is not stated here.')
    def invoke(system,payload,**options):
        if 'candidate_passages' in payload: return ('DOCUMENT' if 'RAG' in payload['question'] else 'GENERAL'),{}
        if 'evidence' in payload: return 'Retrieval-Augmented Generation [1]',{}
        assert 'evidence' not in payload and 'candidate_passages' not in payload
        return 'Paris',{}
    monkeypatch.setattr(generation,'invoke',invoke)
    a=ask(client,'What is RAG?');assert a['route']=='document' and a['citations']==[1]
    assert any(t['stage']=='Retrieval fallback' for t in a['trace'])
    b=ask(client,'What is the capital of France?',session=a['session']);assert b['route']=='general' and b['answer']=='Paris' and not b['hits']

def test_explicit_refusal_no_silent_fallback(client,monkeypatch):
    ident=upload(client,'rag.txt','RAG means Retrieval-Augmented Generation.')
    def invoke(system,payload,**options):
        assert 'evidence' in payload
        return 'INSUFFICIENT_EVIDENCE',{}
    monkeypatch.setattr(generation,'invoke',invoke)
    a=ask(client,'According to rag.txt what is RAG?');assert a['route']=='document' and a['answer_status']=='no_evidence' and a['document_id']==ident

def test_recent_document_followup_and_social(client,monkeypatch):
    a=upload(client,'a.txt','Cats have whiskers.');upload(client,'b.txt','Cars have wheels.')
    def invoke(system,payload,**options):
        if 'previous_questions' in payload:return 'Cats whiskers',{}
        if 'evidence' in payload:
            assert all(e['source']=='a.txt' for e in payload['evidence']);return 'Cats have whiskers [1]',{}
        assert not payload['conversation'];return 'Hello!',{}
    monkeypatch.setattr(generation,'invoke',invoke)
    r=ask(client,'What cats are in this document?',recent_document_id=a);assert r['document_id']==a and r['route']=='document'
    f=ask(client,'What about them?',session=r['session']);assert f['document_id']==a and f['rewritten_query']=='Cats whiskers'
    g=ask(client,'hello',session=r['session']);assert g['route']=='general'

def test_implicit_no_evidence_falls_back(client,monkeypatch):
    upload(client,'a.txt','Cats have whiskers.')
    def invoke(system,payload,**options):
        if 'candidate_passages' in payload:return 'DOCUMENT',{}
        if 'evidence' in payload:return 'INSUFFICIENT_EVIDENCE',{}
        return 'General response',{}
    monkeypatch.setattr(generation,'invoke',invoke)
    r=ask(client,'How do cats fly?');assert r['route']=='general' and r['answer']=='General response' and not r['hits']
