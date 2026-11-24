import json, pytest
from fastapi.testclient import TestClient
from app import store, generation, semantic
from app.main import app
@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path)
    def offline(*a,**k): raise RuntimeError('offline vector fixture')
    monkeypatch.setattr(semantic,'search',offline)
    with TestClient(app) as c:
        r=c.post("/api/account/register",json={"username":"fixture_user","password":"fixture-password-123","cloud_consent":True});assert r.status_code==201
        c.headers["X-DocIntel-Workspace"]=r.json()["user"]["workspace"]
        yield c

def ask(c,q,**kwargs):
    r=c.post('/api/research/auto',json={'query':q,**kwargs});assert r.status_code==200,r.text;return r.json()

def test_cross_chat_explicit_memory_and_delete(client,monkeypatch):
    first=ask(client,'Remember that my preferred language is Python')
    assert first['answer_status']=='memory_action'
    calls=[]
    def invoke(s,p,**k):
        calls.append(p);return 'Python',{}
    monkeypatch.setattr(generation,'invoke',invoke)
    ask(client,'What is my preferred language?')
    assert calls[-1]['saved_user_memory']==['my preferred language is Python']
    m=client.get('/api/memory').json()['items'][0]
    assert client.put('/api/memory/settings',json={'enabled':False}).status_code==200
    ask(client,'What is my preferred language?');assert 'saved_user_memory' not in calls[-1]
    client.delete('/api/memory/'+str(m['id']));assert client.get('/api/memory').json()['items']==[]

def test_subject_overview_and_document_context(client,monkeypatch):
    d=client.post('/api/documents',files={'file':('TQM.txt',b'Total Quality Management. Continuous improvement and customer satisfaction.')}).json()['id']
    def invoke(s,p,**k):
        assert p['evidence'][0]['source']=='TQM.txt'
        return 'The subject is Total Quality Management [1].',{}
    monkeypatch.setattr(generation,'invoke',invoke)
    a=ask(client,'what is the subject',recent_document_id=d)
    assert a['route']=='document' and a['citations']==[1] and a['coverage']['total']==1
    assert 'Total Quality Management' in a['answer'] and a['mode']=='Document overview'

def test_missing_citation_retry(client,monkeypatch):
    client.post('/api/documents',files={'file':('notes.txt',b'Cats have whiskers.')})
    answers=iter(['Cats have whiskers','Cats have whiskers [1]'])
    monkeypatch.setattr(generation,'invoke',lambda *a,**k:(next(answers),{}))
    a=ask(client,'According to notes.txt what do cats have?');assert a['citations']==[1]

def test_stream_result_and_persistence(client,monkeypatch):
    def invoke(*a,**k):
        cb=generation.STREAM.get(); assert cb;cb('Hello');cb(' there');return 'Hello there',{}
    monkeypatch.setattr(generation,'invoke',invoke)
    r=client.post('/api/research/stream',json={'query':'Hello'});assert r.status_code==200
    events=[json.loads(l) for l in r.text.splitlines()]
    assert [x['text'] for x in events if x['type']=='delta']==['Hello',' there']
    result=events[-1]['result'];assert result['answer']=='Hello there'
    assert len(client.get('/api/research/sessions/'+result['session']).json())==1

def test_model_selection(client,monkeypatch):
    monkeypatch.setattr(generation,'installed_models',lambda:['qwen2.5:3b'])
    assert client.put('/api/model',json={'model':'bad'}).status_code==422
    assert client.put('/api/model',json={'model':'qwen2.5:3b'}).json()['model']=='qwen2.5:3b'

def test_session_logout_and_origin(client):
    assert client.post('/api/research/auto',json={'query':'Hello'},headers={'origin':'https://evil.example'}).status_code==403
    assert client.post('/api/account/logout',json={}).status_code==200
    assert client.get('/api/documents').status_code==401
    assert client.get('/api/health').status_code==200

def test_cross_chat_recall_from_user_messages(client,monkeypatch):
    calls=[]
    def invoke(s,p,**k):calls.append(p);return 'Okay',{}
    monkeypatch.setattr(generation,'invoke',invoke)
    a=ask(client,'My name is Arun')
    b=ask(client,'What is my name?')
    assert a['session']!=b['session']
    assert calls[-1]['relevant_previous_chats'][0]['user_message']=='My name is Arun'
    client.put('/api/memory/settings',json={'enabled':False})
    ask(client,'What is my name?');assert 'relevant_previous_chats' not in calls[-1]

def test_overview_retries_refusal(client,monkeypatch):
    ident=client.post('/api/documents',files={'file':('tqm.txt',b'Total Quality Management and continuous improvement.')}).json()['id']
    responses=iter(['INSUFFICIENT_EVIDENCE','Total Quality Management [1]'])
    monkeypatch.setattr(generation,'invoke',lambda *a,**k:(next(responses),{}))
    result=ask(client,'what is the subject',recent_document_id=ident)
    assert result['answer']=='Total Quality Management [1]'
