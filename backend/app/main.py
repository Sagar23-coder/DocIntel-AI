from contextlib import asynccontextmanager
import sqlite3
import json, os, queue, threading
from pathlib import Path
from fastapi.responses import StreamingResponse, JSONResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi import Request
from typing import Literal
from fastapi import FastAPI, UploadFile, File, HTTPException, Path as ApiPath
from pydantic import Field
from .validation import InputModel, Identifier, UUIDText, PageText, StrictStr, StrictInt, StrictBool, StrictFloat
from . import store, semantic, advanced, generation, knowledge, automatic, memory, cloud
from .ingestion import ingest,MAX_SIZE
from . import security, accounts, guest
from contextvars import copy_context
from .retrieval import search

@asynccontextmanager
async def lifespan(app):
    if os.name!='nt': os.umask(0o077)
    security.validate_configuration(); yield

app=FastAPI(title='DocIntel AI',version='4.1.0',lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)

from fastapi.exceptions import RequestValidationError
@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    return JSONResponse({'detail':'Invalid request. Check the supplied fields and limits.'},status_code=400)

from starlette.exceptions import HTTPException as StarletteHTTPException
@app.exception_handler(StarletteHTTPException)
async def safe_http_error(request,exc):
    # Handlers intentionally raise fixed, user-safe messages. Framework/parser details stay private.
    code=exc.status_code
    if not request.url.path.startswith('/api/') and code==404:
        return HTMLResponse('<!doctype html><html lang="en"><meta charset="utf-8"><title>DocIntel — Page unavailable</title><body><main><h1>Page unavailable</h1><p>This page could not be found.</p><a href="/">Return to DocIntel</a></main></body></html>',status_code=404)
    messages={400:'Invalid request. Check the supplied fields and limits.',404:'Resource not found.',405:'Method not allowed.',413:'Request or file exceeds the allowed size.',415:'Unsupported content type.',422:'Unable to process the supplied input.'}
    message=messages.get(code)
    if message is None:
        if code==429:message='Too many requests or usage limit reached. Try again later.'
        elif code>=500:
            import uuid
            ref=uuid.uuid4().hex[:12]
            security.audit_event(code,'service_failure',ref)
            message='Workspace operation unavailable. Try again later. Reference: '+ref
        else:message=exc.detail if isinstance(exc.detail,str) and len(exc.detail)<=200 else 'Request denied.'
    return JSONResponse({'detail':message},status_code=code,headers=exc.headers)

class Query(InputModel):
    query:StrictStr=Field(min_length=1,max_length=2000)
    top_k:StrictInt=Field(default=5,ge=1,le=20)
    document_id:Identifier|None=None
    mode:Literal['bm25','semantic']='bm25'

@app.get('/api/health')
def health(): return {'status':'online','version':'4.1.0','retrieval':'BM25 + semantic + hybrid','generation':'Groq or local LangChain/Ollama','semantic':'available with Ollama and Qdrant'}

@app.get('/api/documents')
def docs(): return store.documents()

@app.post('/api/documents',status_code=201)
async def upload(request:Request):
    from starlette.datastructures import UploadFile as StarletteUpload
    from starlette.concurrency import run_in_threadpool
    if not request.headers.get('content-type','').lower().startswith('multipart/form-data;'):
        raise HTTPException(400,'Expected one document attachment.')
    async with request.form(max_files=1,max_fields=0) as form:
        values=form.multi_items()
        if len(values)!=1 or values[0][0]!='file' or not isinstance(values[0][1],StarletteUpload):
            raise HTTPException(400,'Expected one document attachment.')
        file=values[0][1]
        raw=await file.read(MAX_SIZE+1)
        return await run_in_threadpool(upload_bytes,file.filename or 'untitled',raw)

@security.limited
def upload_bytes(name,raw):
    if len(raw)>MAX_SIZE: raise HTTPException(413,'Maximum file size is 20 MB.')
    try:
        with semantic.LOCK: return ingest(name,raw)
    except (FileExistsError,sqlite3.IntegrityError) as e: raise HTTPException(409,'This document has already been indexed.') from e
    except Exception as e: raise HTTPException(422,'Unable to extract document. Check supported file format and size.') from e

@app.get('/api/documents/{ident}')
def preview(ident:Identifier):
    with store.db() as c:
        doc=c.execute('SELECT id,name,size,created FROM documents WHERE id=?',(ident,)).fetchone()
        if not doc: raise HTTPException(404,'Document not found.')
        return {'document':dict(doc),'chunks':[dict(r) for r in c.execute('SELECT id,page,text FROM chunks WHERE document_id=? ORDER BY id',(ident,))]}

@app.delete('/api/documents/{ident}')
@security.limited
def delete(ident:Identifier):
    with accounts.exclusive(), semantic.LOCK:
        with store.db() as c:
            if not c.execute('SELECT id FROM documents WHERE id=?',(ident,)).fetchone(): raise HTTPException(404,'Document not found.')
            try: semantic.purge_document(ident)
            except Exception as e: raise HTTPException(503,'Vector deletion failed; document retained.') from e
            c.execute('DELETE FROM documents WHERE id=?',(ident,))
            # Research snapshots can contain deleted text; clear history conservatively.
            c.execute('DELETE FROM research_turns')
            c.execute('DELETE FROM queries')
            c.execute('DELETE FROM saved_memory')
    return {'deleted':True}

@app.post('/api/search')
@security.limited
def query(body:Query):
    if not body.query.strip(): raise HTTPException(422,'Enter a search query.')
    if body.mode=='semantic':
        try: return semantic.search(body.query.strip(),body.top_k,body.document_id)
        except Exception as e: raise HTTPException(503,'Semantic search unavailable. Check the embedding service.') from e
    return search(body.query.strip(),body.top_k,body.document_id)

@app.get('/api/semantic/status')
def semantic_status(): return semantic.status()

@app.post('/api/semantic/index')
@security.limited
def semantic_index():
    try: return semantic.build()
    except Exception as e: raise HTTPException(503,'Vector indexing unavailable. Check the embedding service.') from e

@app.get('/api/stats')
def stats():
    with store.db() as c:
        d=c.execute('SELECT COUNT(*) FROM documents').fetchone()[0]
        ch=c.execute('SELECT COUNT(*) FROM chunks').fetchone()[0]
        q=c.execute('SELECT COUNT(*),AVG(elapsed) FROM queries').fetchone()
        return {'documents':d,'chunks':ch,'queries':q[0],'average_ms':round(q[1],2) if q[1] is not None else None,'recent':[dict(r) for r in c.execute('SELECT query,elapsed,hits,created FROM queries ORDER BY id DESC LIMIT 20')]}


class ResearchQuery(Query):
    mode:Literal['bm25','semantic','hybrid']='hybrid'
    generate:StrictBool=True
    rerank:StrictBool=False
    session:StrictStr|None=Field(default=None,max_length=64,pattern=r'^[a-zA-Z0-9-]+$')

@app.get('/api/usage')
def api_usage(): return cloud.snapshot()

@app.get('/api/generation/status')
def generation_status(): return generation.status()

@app.post('/api/research')
@security.limited
def research(body:ResearchQuery):
    if not body.query.strip(): raise HTTPException(422,'Enter a research question.')
    if security.deployment()=='public' and body.rerank:raise HTTPException(403,'Cross-encoder experiments are reserved for local use.')
    try: return advanced.research(body.query.strip(),body.mode,body.top_k,body.document_id,body.rerank,body.generate,body.session)
    except Exception as e: raise HTTPException(security.error_status(e),security.safe_error(e,'Research unavailable. Check the configured model and retrieval services.')) from e

class AutoQuery(InputModel):
    query:StrictStr=Field(min_length=1,max_length=8000)
    session:StrictStr|None=Field(default=None,max_length=64,pattern=r'^[a-zA-Z0-9-]+$')
    recent_document_id:Identifier|None=None

@app.post('/api/research/auto')
@security.limited
def auto_research(body:AutoQuery):
    if not body.query.strip(): raise HTTPException(422,'Enter a question.')
    try: return automatic.research(body.query.strip(),body.session,body.recent_document_id)
    except Exception as exc: raise HTTPException(security.error_status(exc),security.safe_error(exc,'AI research unavailable. Check the configured model and retrieval services.')) from exc

@app.get('/api/research/sessions')
def list_sessions(): return advanced.session_list()

@app.get('/api/research/sessions/{session}')
def get_session(session:Identifier): return advanced.history(session)

@app.delete('/api/research/sessions/{session}')
def delete_session(session:Identifier):
    with accounts.exclusive(), store.db() as c:
        c.execute('DELETE FROM research_turns WHERE session=?',(session,))
        c.execute('DELETE FROM queries')
    return {'deleted':True}

@app.get('/api/knowledge-map')
@security.limited
def knowledge_map():
    try: return knowledge.build()
    except Exception as e: raise HTTPException(503,'Knowledge map unavailable. Build the vector index first.') from e


class PlaygroundQuery(Query):
    mode:Literal['bm25','semantic','hybrid']='hybrid'
    model:StrictStr=Field(min_length=1,max_length=100)
    temperature:StrictFloat=Field(default=0,ge=0,le=1)
    max_tokens:StrictInt=Field(default=350,ge=64,le=1000)
    rerank:StrictBool=False
    strategy:Literal['document','general','both']='document'

@app.post('/api/playground')
@security.limited
def playground(body:PlaygroundQuery):
    if not body.query.strip(): raise HTTPException(422,'Enter a question.')
    if security.deployment()=='public' and body.rerank:raise HTTPException(403,'Cross-encoder experiments are reserved for local use.')
    if security.deployment()=='public' and body.model!=cloud.MODEL:raise HTTPException(403,'Local inference is reserved for local use.')
    if body.model not in generation.available_models(): raise HTTPException(422,'Select an available generation model.')
    options={'model':body.model,'temperature':body.temperature,'max_tokens':body.max_tokens}
    try:
        from time import perf_counter
        result={'model':body.model,'strategy':body.strategy}
        if body.strategy in ('document','both'):
            result['document']=advanced.research(body.query.strip(),body.mode,body.top_k,body.document_id,body.rerank,True,options=options,persist=False)
        if body.strategy in ('general','both'):
            start=perf_counter()
            answer,usage=generation.invoke('Answer the question accurately. If uncertain, say so. No documents or tools are available. Do not invent sources.',{'question':body.query.strip()},**options)
            result['general']={'answer':answer,'usage':usage,'ms':round((perf_counter()-start)*1000,2)}
        return result
    except Exception as exc: raise HTTPException(security.error_status(exc),security.safe_error(exc,'Playground failed. Check model availability.')) from exc

class BenchmarkQuery(InputModel):
    modes:list[Literal['bm25','semantic','hybrid','hybrid_rerank']]=Field(default=['bm25','semantic','hybrid'],min_length=1,max_length=4)
    top_k:StrictInt=Field(default=3,ge=1,le=10)
    generate:StrictBool=False

@app.post('/api/evaluation')
@security.limited
def evaluation(body:BenchmarkQuery):
    from .benchmark import run_isolated
    if security.deployment()=='public': raise HTTPException(403,'Benchmark execution is reserved for local development.')
    try: return run_isolated(list(dict.fromkeys(body.modes)),body.top_k,body.generate)
    except Exception as exc: raise HTTPException(503,'Evaluation failed. Check the configured retrieval services.') from exc

@app.get('/api/evaluation/latest')
def latest_evaluation():
    from .benchmark import latest
    return latest()

@app.get('/api/experiment/latest')
def latest_experiment():
    import json
    path=store.data_path()/'fine_tuning'/'report.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else None


@app.post('/api/research/stream')
def stream_research(body:AutoQuery):
    if not body.query.strip(): raise HTTPException(422,'Enter a question.')
    events=queue.Queue(maxsize=512)
    context=copy_context(); owner=store.USER.get(); cancelled=threading.Event()
    def publish(kind,**data):
        if cancelled.is_set(): raise RuntimeError('Client disconnected')
        events.put(json.dumps({'type':kind,**data},ensure_ascii=False)+'\n',timeout=5)
    def worker():
        try:
            with security.work_slot():
                publish('status',message='Understanding your question…')
                result=automatic.research(body.query.strip(),body.session,body.recent_document_id,emit=lambda text:publish('delta',text=text))
                publish('result',result=result)
        except HTTPException as exc:
            if not cancelled.is_set(): publish('error',message=exc.detail)
        except Exception as exc:
            if not cancelled.is_set(): publish('error',message=security.safe_error(exc,'AI research unavailable. Check the configured model and retrieval services.'))
        finally:
            if owner: accounts.leave(owner)
            if not cancelled.is_set():
                try: events.put(None,timeout=5)
                except queue.Full: pass
    def generate_events():
        if owner and not accounts.enter(owner): return
        thread=threading.Thread(target=lambda:context.run(worker),daemon=True);thread.start()
        try:
            while True:
                try: item=events.get(timeout=5)
                except queue.Empty:
                    if not thread.is_alive():break
                    yield '{"type":"heartbeat"}\n';continue
                if item is None:break
                yield item
        finally:cancelled.set()
    return StreamingResponse(generate_events(),media_type='application/x-ndjson',headers={'Cache-Control':'no-cache','X-Accel-Buffering':'no'})

class MemoryItem(InputModel):
    text:StrictStr=Field(min_length=1,max_length=1000)
class MemorySetting(InputModel):
    enabled:StrictBool
class ModelSetting(InputModel):
    model:StrictStr=Field(min_length=1,max_length=100)

@app.get('/api/memory')
def memory_list(): return {'enabled':memory.enabled(),'items':memory.items()}
@app.post('/api/memory',status_code=201)
def memory_add(body:MemoryItem):
    try: return memory.add(body.text)
    except ValueError as e: raise HTTPException(422,str(e)) from e
@app.delete('/api/memory/{ident}')
def memory_delete(ident:int=ApiPath(ge=1,le=9223372036854775807)):
    with accounts.exclusive():memory.remove(ident)
    return {'deleted':True}
@app.delete('/api/memory')
def memory_clear():
    with accounts.exclusive():memory.clear()
    return {'deleted':True}
@app.put('/api/memory/settings')
def memory_setting(body:MemorySetting):
    store.set_setting('memory_enabled',str(body.enabled).lower());return {'enabled':memory.enabled()}
@app.put('/api/model')
def model_setting(body:ModelSetting):
    if security.deployment()=='public' and body.model!=cloud.MODEL:raise HTTPException(403,'Local inference is reserved for local use.')
    if body.model not in generation.available_models() or body.model.split(':')[0] in ('nomic-embed-text','mxbai-embed-large','all-minilm','bge-m3','snowflake-arctic-embed','qwen3-embedding'): raise HTTPException(422,'Select an installed generation model.')
    store.set_setting('generation_model',body.model);return generation.status()


class CloudSetting(InputModel):
    enabled:StrictBool
@app.get('/api/cloud-consent')
def cloud_consent():return {'enabled':store.setting('cloud_consent','false')=='true'}
@app.put('/api/cloud-consent')
def set_cloud_consent(body:CloudSetting):
    store.set_setting('cloud_consent',str(body.enabled).lower());return {'enabled':body.enabled}

# Every saved-workspace route requires a valid account session.
app.include_router(accounts.router)
app.include_router(guest.router)
app.add_middleware(security.Boundary)

# Production serves the compiled SPA and API from one origin. Keep this mount last.
dist=Path(os.environ.get('DOCINTEL_FRONTEND',Path(__file__).resolve().parents[2]/'frontend'/'dist'))
if (dist/'index.html').is_file():
    app.mount('/',StaticFiles(directory=dist,html=True),name='frontend')
