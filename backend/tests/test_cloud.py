import json,time
import httpx,pytest
from fastapi.testclient import TestClient
from app import cloud,generation,store,semantic
from app.main import app

@pytest.fixture
def workspace(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path)
    monkeypatch.setenv('GROQ_API_KEY','fixture-secret')
    monkeypatch.setenv('DOCINTEL_ALLOW_CLOUD','true')
    monkeypatch.setattr(generation,'installed_models',lambda:['local-model'])
    monkeypatch.setattr(semantic,'search',lambda *a,**k: (_ for _ in ()).throw(RuntimeError('offline')))
    with TestClient(app) as c:
        r=c.post("/api/account/register",json={"username":"fixture_user","password":"fixture-password-123","cloud_consent":True});assert r.status_code==201
        c.headers["X-DocIntel-Workspace"]=r.json()["user"]["workspace"]
        yield c

def transport(monkeypatch,handler):
    original=httpx.Client
    monkeypatch.setattr(cloud.httpx,'Client',lambda *a,**k:original(*a,**k,transport=httpx.MockTransport(handler)))

HEADERS={'x-ratelimit-limit-requests':'1000','x-ratelimit-remaining-requests':'999','x-ratelimit-reset-requests':'2h3m4.5s','x-ratelimit-limit-tokens':'8000','x-ratelimit-remaining-tokens':'7600','x-ratelimit-reset-tokens':'7.66s'}

def test_default_groq_and_quota(workspace,monkeypatch):
    def handle(request):
        assert request.url==httpx.URL(cloud.URL)
        assert request.headers['authorization']=='Bearer fixture-secret'
        body=json.loads(request.content);assert body['model']==cloud.MODEL and body['include_reasoning'] is False
        return httpx.Response(200,headers=HEADERS,json={'choices':[{'message':{'content':'Retrieval-Augmented Generation','reasoning':'private'}}],'usage':{'prompt_tokens':50,'completion_tokens':20,'total_tokens':70}})
    transport(monkeypatch,handle)
    assert workspace.get('/api/generation/status').json()['model']==cloud.MODEL
    initial=workspace.get('/api/usage').json();assert not initial['reported']
    response=workspace.post('/api/research/auto',json={'query':'What is RAG?'});assert response.status_code==200,response.text
    assert response.json()['answer']=='Retrieval-Augmented Generation'
    result=workspace.get('/api/usage').json();assert result['reported']['daily_requests']['remaining']==999
    assert result['reported']['minute_tokens']['remaining']==7600
    assert result['app_usage']['last_24h']=={'requests':1,'tokens':70,'known_token_requests':1}
    assert result['app_usage']['last_7d']==result['app_usage']['last_24h']
    assert result['weekly_provider_limit'] is None and 'fixture-secret' not in json.dumps(result)

def test_stream_counts_and_filters_reasoning(workspace,monkeypatch):
    chunks=[{'choices':[{'delta':{'reasoning':'not visible','content':'Hello'}}]}, {'choices':[{'delta':{'content':' world'}}]}, {'choices':[],'usage':{'prompt_tokens':30,'completion_tokens':10,'total_tokens':40}}]
    body=''.join('data: '+json.dumps(c)+'\n\n' for c in chunks)+'data: [DONE]\n\n'
    transport(monkeypatch,lambda req:httpx.Response(200,headers=HEADERS,text=body))
    r=workspace.post('/api/research/stream',json={'query':'Hello'});assert r.status_code==200
    events=[json.loads(l) for l in r.text.splitlines()];assert [e['text'] for e in events if e['type']=='delta']==['Hello',' world'];assert events[-1]['result']['answer']=='Hello world'
    assert workspace.get('/api/usage').json()['app_usage']['last_7d']['tokens']==40

def test_rate_limit_no_retry(workspace,monkeypatch):
    requests=[]
    def handler(req):
        requests.append(req);return httpx.Response(429,headers={**HEADERS,'x-ratelimit-remaining-requests':'0','retry-after':'60'},json={'error':{'message':'do not echo fixture-secret'}})
    transport(monkeypatch,handler)
    r=workspace.post('/api/research/auto',json={'query':'Hello'});assert r.status_code==429 and 'limit' in r.text and 'retry-after' in r.headers and 'fixture-secret' not in r.text
    q=workspace.get('/api/usage').json();assert q['last_status']==429 and q['reported']['daily_requests']['remaining']==0 and q['retry_at']>time.time()
    assert len(requests)==1 and q['app_usage']['last_24h']['known_token_requests']==0

def test_consent_and_local_model(workspace,monkeypatch):
    assert workspace.put('/api/model',json={'model':'local-model'}).json()['provider']=='Ollama'
    assert workspace.put('/api/model',json={'model':cloud.MODEL}).json()['provider']=='Groq'
    monkeypatch.setenv('DOCINTEL_ALLOW_CLOUD','false')
    assert workspace.get('/api/usage').json()['enabled'] is False
    assert workspace.put('/api/model',json={'model':cloud.MODEL}).status_code==422
    with pytest.raises(cloud.CloudError): cloud.invoke('','')

def test_staleness_and_rolling_usage(workspace,monkeypatch):
    from app import accounts
    with accounts.db() as c: uid=c.execute('SELECT id FROM users').fetchone()[0]
    with cloud.ledger() as c:
        now=time.time();c.execute('INSERT INTO calls(account,at,status,total_tokens,headers,observed,principal) VALUES(?,?,?,?,?,?,?)',(cloud.account(),now-2*86400,200,100,json.dumps(cloud.headers_snapshot(httpx.Headers(HEADERS))),now-2*86400,uid))
    q=workspace.get('/api/usage').json();assert q['reported']['daily_requests']['stale'];assert q['app_usage']['last_24h']['requests']==0;assert q['app_usage']['last_7d']['requests']==1

def test_document_answer_uses_cloud_and_citations(workspace,monkeypatch):
    doc=workspace.post('/api/documents',files={'file':('TQM.txt',b'Total Quality Management. Continuous improvement and customer satisfaction.')}).json()['id']
    def handler(req):
        payload=json.loads(json.loads(req.content)['messages'][1]['content'])
        assert 'Total Quality Management' in payload['evidence'][0]['text']
        return httpx.Response(200,headers=HEADERS,json={'choices':[{'message':{'content':'The subject is Total Quality Management [1].'}}],'usage':{'total_tokens':85}})
    transport(monkeypatch,handler)
    result=workspace.post('/api/research/auto',json={'query':'What is the subject?','recent_document_id':doc})
    assert result.status_code==200,result.text
    assert result.json()['citations']==[1] and 'Total Quality Management' in result.json()['answer']
    assert workspace.get('/api/usage').json()['app_usage']['last_24h']['tokens']==85
