"""Transparent BM25 lexical baseline. Semantic retrieval is a later phase."""
from collections import Counter
import math,re,time
from .store import db

def tokenize(text):
    return re.findall(r'[^\W_]+',text.casefold(),flags=re.UNICODE)

def search(query, top_k=5, document_id=None, *, log=True):
    start=time.perf_counter()
    with db() as c:
        sql='SELECT ch.id,ch.document_id,ch.page,ch.text,d.name FROM chunks ch JOIN documents d ON ch.document_id=d.id'
        rows=[dict(r) for r in c.execute(sql + (' WHERE d.id=?' if document_id else ''), (document_id,) if document_id else ())]
    terms=set(tokenize(query)); counts=[Counter(tokenize(r['text'])) for r in rows]
    avg=sum(sum(x.values()) for x in counts)/max(len(counts),1) or 1
    df=Counter(t for counts_i in counts for t in terms.intersection(counts_i))
    idf={t:math.log(1+(len(rows)-df[t]+.5)/(df[t]+.5)) for t in terms}
    for row,counts_i in zip(rows,counts):
        length=sum(counts_i.values())
        row['score']=sum(idf[t] * (counts_i[t]*2.2)/(counts_i[t]+1.2*(.25+.75*length/avg)) for t in sorted(terms.intersection(counts_i)))
    hits=sorted((r for r in rows if r['score']>0),key=lambda r:(-r['score'],r['id']))[:top_k]
    for row in hits: row['score']=round(row['score'],4)
    ms=round((time.perf_counter()-start)*1000,2)
    if log:
        with db() as c:
            c.execute('INSERT INTO queries(query,elapsed,hits) VALUES(?,?,?)',(query,ms,len(hits)))
            c.execute('DELETE FROM queries WHERE id NOT IN (SELECT id FROM queries ORDER BY id DESC LIMIT 1000)')
    return {'query':query,'mode':'BM25 keyword baseline','hits':hits,'elapsed_ms':ms,'examined_chunks':len(rows)}
