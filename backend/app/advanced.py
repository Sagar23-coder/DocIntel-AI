"""Hybrid ranking, optional cross-encoder, timed research and conversation storage."""
import json, math, time, uuid
from functools import lru_cache
from threading import RLock
from . import generation, retrieval, semantic, store

RERANK_LOCK=RLock()
@lru_cache(maxsize=1)
def cross_encoder():
    from sentence_transformers import CrossEncoder
    return CrossEncoder('cross-encoder/ms-marco-MiniLM-L6-v2',device='cpu',max_length=512)

def rerank(query,hits):
    if not hits: return []
    try:
        with RERANK_LOCK:
            scores=cross_encoder().predict([(query,h['text']) for h in hits],batch_size=8,show_progress_bar=False)
        scored=[{**h,'rerank_score':round(float(s),4)} for h,s in zip(hits,scores)]
        if len(scored)!=len(hits) or not all(math.isfinite(h['rerank_score']) for h in scored): raise ValueError('Invalid scores')
        return sorted(scored,key=lambda h:h['rerank_score'],reverse=True)
    except Exception as exc: raise RuntimeError('Cross-encoder unavailable. Install the optional dependencies described in the README.') from exc

def fuse(rankings,k=60):
    merged={}
    for hits in rankings:
        for rank,h in enumerate(hits,1):
            key=(h['document_id'],h['id'])
            if key not in merged: merged[key]={**h,'score':0.0}
            merged[key]['score']+=1/(k+rank)
    return sorted(({**h,'score':round(h['score'],6)} for h in merged.values()),key=lambda h:h['score'],reverse=True)

def retrieve(query,mode,top_k,scope,use_rerank,trace):
    start=time.perf_counter(); limit=min(20, max(top_k,top_k*3)) if use_rerank or mode=='hybrid' else top_k
    parts=[]; new_vectors=0; examined=0
    if mode in ('bm25','hybrid'):
        t=time.perf_counter(); r=retrieval.search(query,limit,scope,log=False); parts.append(r['hits']); examined=r['examined_chunks']
        trace.append({'stage':'BM25 retrieval','ms':round((time.perf_counter()-t)*1000,2),'detail':f"{len(r['hits'])} candidates"})
    if mode in ('semantic','hybrid'):
        r=semantic.search(query,limit,scope,log=False,trace=trace); parts.append(r['hits']); examined=r['examined_chunks']; new_vectors=r['new_vectors']
    if mode=='hybrid':
        t=time.perf_counter(); hits=fuse(parts); trace.append({'stage':'Reciprocal rank fusion','ms':round((time.perf_counter()-t)*1000,2),'detail':f'{len(hits)} unique candidates'})
    else: hits=parts[0]
    if use_rerank:
        t=time.perf_counter(); hits=rerank(query,hits); trace.append({'stage':'Cross-encoder reranking','ms':round((time.perf_counter()-t)*1000,2),'detail':f'{len(hits)} scored passages'})
    hits=hits[:top_k]
    return {'query':query,'mode':{'bm25':'BM25 keyword baseline','semantic':'Semantic · cosine similarity','hybrid':'Hybrid · RRF'}[mode],'score_type':{'bm25':'BM25 score','semantic':'cosine similarity','hybrid':'RRF score'}[mode],'hits':hits,'elapsed_ms':round((time.perf_counter()-start)*1000,2),'examined_chunks':examined,'new_vectors':new_vectors}

def history(session,limit=100):
    with store.db() as c:
        return [json.loads(r['result']) for r in c.execute('SELECT result FROM research_turns WHERE session=? ORDER BY id DESC LIMIT ?',(session,limit))][::-1]

def session_list():
    with store.db() as c:
        return [dict(r) for r in c.execute('SELECT t.session,t.question AS title,s.turns FROM research_turns t JOIN (SELECT session,MIN(id) AS first_id,MAX(id) AS last_id,COUNT(*) AS turns FROM research_turns GROUP BY session) s ON t.id=s.first_id ORDER BY s.last_id DESC LIMIT 50')]

def research(question,mode,top_k,scope,use_rerank,generate,session=None,options=None,persist=True,*,prepared=None):
    session=session or str(uuid.uuid4()); trace=[]; start=time.perf_counter(); scope=scope or ''
    # Scope-specific previous user questions, never previous answers as evidence.
    with store.db() as c:
        previous=[r['question'] for r in c.execute('SELECT question FROM research_turns WHERE session=? AND scope=? ORDER BY id DESC LIMIT 4',(session,scope))][::-1]
    effective=question
    if previous and generate and prepared is None:
        t=time.perf_counter(); effective=generation.rewrite(question,previous); trace.append({'stage':'Conversational query rewrite','ms':round((time.perf_counter()-t)*1000,2),'detail':effective})
    if prepared is None:
        result=retrieve(effective,mode,top_k,scope or None,use_rerank,trace)
    else:
        effective,result,trace=prepared
        result=dict(result)
    result.update(query=question,rewritten_query=effective,session=session,document_id=scope or None,trace=trace,answer=None,citations=[],answer_status='retrieval_only',usage={})
    if generate:
        # Budget by characters conservatively; preserve complete passages and matching IDs.
        t=time.perf_counter(); context=[]; used=0; seen=set()
        for h in result['hits']:
            text=h['text']; normalized=' '.join(text.casefold().split())
            if normalized in seen or used+len(text.encode())>3800: continue
            seen.add(normalized); context.append(h); used+=len(text.encode())
        trace.append({'stage':'Context construction','ms':round((time.perf_counter()-t)*1000,2),'detail':f'{len(context)} unique passages · {used} text characters'})
        result['hits']=context
        t=time.perf_counter(); ans,ids,usage,status=generation.answer(effective,context,**(options or {}))
        trace.append({'stage':'Generation and citation ID checks','ms':round((time.perf_counter()-t)*1000,2),'detail':status})
        result.update(answer=ans,citations=ids,usage=usage,answer_status=status)
    result['total_ms']=round((time.perf_counter()-start)*1000,2)
    if not persist: return result
    return save_result(result)

def save_result(result):
    question=result['query']; session=result['session']; scope=result.get('document_id') or ''
    # Do not store evidence if a document was concurrently deleted. Same lock as delete.
    with semantic.LOCK, store.db() as c:
        for h in result['hits']:
            if not c.execute('SELECT 1 FROM documents WHERE id=?',(h['document_id'],)).fetchone(): raise RuntimeError('Sources changed during research. Please retry.')
        if result.get('route')!='general' and not (result.get('route')=='document' and result['examined_chunks']==0):
            c.execute('INSERT INTO queries(query,elapsed,hits) VALUES(?,?,?)',(question,result['elapsed_ms'],len(result['hits'])))
        c.execute('INSERT INTO research_turns(session,scope,question,result) VALUES(?,?,?,?)',(session,scope,question,json.dumps(result,ensure_ascii=False)))
        c.execute('DELETE FROM research_turns WHERE id NOT IN (SELECT id FROM research_turns ORDER BY id DESC LIMIT 1000)')
        c.execute('DELETE FROM queries WHERE id NOT IN (SELECT id FROM queries ORDER BY id DESC LIMIT 1000)')
    return result
