import pytest
from fastapi.testclient import TestClient
from app import store
from app.main import app
from app.ingestion import chunk

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path)
    with TestClient(app) as c:
        r=c.post("/api/account/register",json={"username":"fixture_user","password":"fixture-password-123","cloud_consent":True});assert r.status_code==201
        c.headers["X-DocIntel-Workspace"]=r.json()["user"]["workspace"]
        yield c

def test_health(client):
    assert client.get('/api/health').json()['status']=='online'

def test_ingestion_search_delete(client):
    raw=b'Retrieval augmented generation uses document context. Embeddings encode text meaning.'
    r=client.post('/api/documents',files={'file':('rag.txt',raw,'text/plain')}); assert r.status_code==201
    doc=r.json()['id']; assert client.get('/api/documents').json()[0]['chunks']==1
    r=client.post('/api/search',json={'query':'embeddings','document_id':doc}); assert r.status_code==200 and r.json()['hits'][0]['document_id']==doc
    assert client.get('/api/documents/'+doc).json()['chunks'][0]['text'].startswith('Retrieval')
    assert client.get('/api/stats').json()['queries']==1
    assert client.delete('/api/documents/'+doc).status_code==200
    assert client.post('/api/search',json={'query':'embeddings'}).json()['hits']==[]

def test_duplicate_and_invalid(client):
    raw=b'Hello world'
    assert client.post('/api/documents',files={'file':('one.txt',raw)}).status_code==201
    assert client.post('/api/documents',files={'file':('two.txt',raw)}).status_code==409
    assert client.post('/api/documents',files={'file':('bad.exe',b'bad')}).status_code==422
    assert client.post('/api/documents',files={'file':('empty.txt',b'  ')}).status_code==422
    assert client.post('/api/search',json={'query':'  '}).status_code==422

def test_pdf_page(client):
    import fitz
    with fitz.open() as pdf:
        pdf.new_page().insert_text((72,72),'First page about apples')
        pdf.new_page().insert_text((72,72),'Second page about vector databases')
        data=pdf.tobytes()
    assert client.post('/api/documents',files={'file':('sample.pdf',data,'application/pdf')}).status_code==201
    assert client.post('/api/search',json={'query':'vector databases'}).json()['hits'][0]['page']==2

def test_docx(client):
    import io
    from docx import Document
    doc=Document();doc.add_paragraph('Neural networks learn representations.');buf=io.BytesIO();doc.save(buf)
    assert client.post('/api/documents',files={'file':('sample.docx',buf.getvalue())}).status_code==201
    assert client.post('/api/search',json={'query':'neural'}).json()['hits']

def test_chunk_overlap():
    parts=chunk(' '.join(str(x) for x in range(200)))
    assert len(parts)==2 and parts[0].split()[-30:]==parts[1].split()[:30]
