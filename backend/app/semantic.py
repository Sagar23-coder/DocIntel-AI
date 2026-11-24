"""Local semantic search: Ollama embeddings + persistent Qdrant.
SQLite remains the authoritative document store. A Qdrant index can be rebuilt.
"""
import importlib.util
import os
import math
import time
import uuid
from threading import RLock

import httpx
from . import store

MODEL = 'nomic-embed-text'
BASE_URL = os.environ.get('DOCINTEL_OLLAMA_URL','http://127.0.0.1:11434').rstrip('/')
COLLECTION = 'docintel_nomic_v1'
LOCK = RLock()
BATCH = 16

class SemanticUnavailable(RuntimeError):
    pass


def embed(texts, kind):
    prefix = 'search_query: ' if kind == 'query' else 'search_document: '
    try:
        with httpx.Client(timeout=120, trust_env=False) as client:
            response = client.post(BASE_URL + '/api/embed', json={
                'model': MODEL, 'input': [prefix + text for text in texts], 'truncate': False,
            })
            response.raise_for_status()
            vectors = response.json()['embeddings']
        if len(vectors) != len(texts) or not vectors or not vectors[0]:
            raise ValueError('Unexpected embedding response')
        dim = len(vectors[0])
        if any(len(v) != dim or not all(math.isfinite(x) for x in v) or not any(v) for v in vectors):
            raise ValueError('Invalid embedding vector')
        return vectors
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise SemanticUnavailable('Embedding failed. Check Ollama and the Nomic embedding model.') from exc


def rows():
    with store.db() as c:
        return [dict(r) for r in c.execute('SELECT ch.id,ch.document_id,ch.page,ch.text,d.name FROM chunks ch JOIN documents d ON ch.document_id=d.id ORDER BY ch.id')]


def point_id(row):
    # SQLite may reuse integer IDs after deletion. Include document UUID and text.
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{row['document_id']}:{row['id']}:{row['text']}"))


def open_index():
    try:
        from qdrant_client import QdrantClient
    except ImportError as exc:
        raise SemanticUnavailable('Install project Python dependencies before using semantic search.') from exc
    return QdrantClient(path=str(store.data_path() / 'qdrant'))


def existing(client):
    if not client.collection_exists(COLLECTION):
        return set()
    ids, offset = set(), None
    while True:
        points, offset = client.scroll(COLLECTION, limit=256, offset=offset, with_payload=False, with_vectors=False)
        ids.update(str(p.id) for p in points)
        if offset is None:
            return ids


def sync(client, current):
    from qdrant_client import models
    wanted = {point_id(r): r for r in current}
    present = existing(client)
    stale = list(present - wanted.keys())
    if stale:
        client.delete(COLLECTION, points_selector=models.PointIdsList(points=stale), wait=True)
    missing = [(pid, row) for pid, row in wanted.items() if pid not in present]
    for i in range(0, len(missing), BATCH):
        batch = missing[i:i+BATCH]
        vectors = embed([row['text'] for _, row in batch], 'document')
        if not client.collection_exists(COLLECTION):
            client.create_collection(COLLECTION, vectors_config=models.VectorParams(size=len(vectors[0]), distance=models.Distance.COSINE))
        client.upsert(COLLECTION, points=[models.PointStruct(id=pid, vector=vector, payload={'document_id': row['document_id'], 'chunk_id': row['id']}) for (pid,row),vector in zip(batch,vectors)], wait=True)
    return wanted, len(missing)


def status():
    current = rows()
    installed = importlib.util.find_spec('qdrant_client') is not None
    model_ready = False
    try:
        with httpx.Client(timeout=1.5, trust_env=False) as client:
            response = client.get(BASE_URL + '/api/tags'); response.raise_for_status()
            model_ready = any(m.get('name', m.get('model','')) in (MODEL, MODEL+':latest') for m in response.json().get('models', []))
    except (httpx.HTTPError, ValueError, TypeError):
        pass
    indexed = 0
    index_error = None
    # Avoid waiting for a long indexing operation on a status request.
    if installed and (store.data_path()/'qdrant').exists() and LOCK.acquire(blocking=False):
        try:
            client = open_index()
            try:
                indexed = len(existing(client) & {point_id(r) for r in current})
            finally:
                client.close()
        except Exception as exc:
            index_error = 'Vector index unavailable. Check storage and rebuild the index.'
            indexed = None
        finally:
            LOCK.release()
    elif installed and (store.data_path()/'qdrant').exists():
        indexed = None
    return {'model':MODEL,'model_ready':model_ready,'qdrant_installed':installed,'ready':installed and model_ready and index_error is None,'indexed_chunks':indexed,'total_chunks':len(current),'index_error':index_error}


def build():
    with LOCK:
        client = open_index()
        try:
            wanted, added = sync(client, rows())
            return {'indexed_chunks':len(wanted),'new_vectors':added,'model':MODEL}
        finally:
            client.close()


def purge_document(document_id):
    if not (store.data_path()/'qdrant').exists():
        return
    from qdrant_client import models
    with LOCK:
        client = open_index()
        try:
            if client.collection_exists(COLLECTION):
                client.delete(COLLECTION, points_selector=models.FilterSelector(filter=models.Filter(must=[models.FieldCondition(key='document_id',match=models.MatchValue(value=document_id))])), wait=True)
        finally:
            client.close()


def search(query, top_k=5, document_id=None, *, log=True, trace=None):
    start = time.perf_counter()
    with LOCK:
        current = rows()
        scoped = [r for r in current if not document_id or r['document_id']==document_id]
        hits = []
        added = 0
        if scoped:
            client = open_index()
            try:
                from qdrant_client import models
                t = time.perf_counter()
                wanted, added = sync(client,current)
                if trace is not None: trace.append({"stage":"Vector index sync","ms":round((time.perf_counter()-t)*1000,2),"detail":f"{added} new vectors"})
                t = time.perf_counter()
                vector = embed([query], 'query')[0]
                if trace is not None: trace.append({"stage":"Query embedding","ms":round((time.perf_counter()-t)*1000,2),"detail":f"{len(vector)} dimensions"})
                t = time.perf_counter()
                query_filter = models.Filter(must=[models.FieldCondition(key='document_id',match=models.MatchValue(value=document_id))]) if document_id else None
                points = client.query_points(COLLECTION, query=vector, query_filter=query_filter, limit=top_k, with_payload=False).points
                for p in points:
                    row = wanted.get(str(p.id))
                    if row and (not document_id or row['document_id']==document_id):
                        hits.append({**row,'score':round(float(p.score),4)})
                if trace is not None: trace.append({"stage":"Vector retrieval","ms":round((time.perf_counter()-t)*1000,2),"detail":f"{len(hits)} candidates"})
            finally:
                client.close()
        ms = round((time.perf_counter()-start)*1000,2)
        if log:
            with store.db() as c:
                c.execute('INSERT INTO queries(query,elapsed,hits) VALUES(?,?,?)',(query,ms,len(hits)))
                c.execute('DELETE FROM queries WHERE id NOT IN (SELECT id FROM queries ORDER BY id DESC LIMIT 1000)')
    return {'query':query,'mode':'Semantic · cosine similarity','score_type':'cosine similarity','hits':hits,'elapsed_ms':ms,'examined_chunks':len(scoped),'new_vectors':added}
