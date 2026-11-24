"""Bounded coverage for document overview questions, including questions without keywords."""
import re,time
from . import semantic
PATTERN=re.compile(r'\b(?:summari[sz]e|summary|overview|main (?:topic|idea|points)|(?:what|which) (?:is|was) (?:the |its |this )?(?:subject|topic|document|file|pdf)(?:\b|\?)|what (?:is|are) (?:it|this|these) about|(?:subject|topic) kya|kis (?:subject|topic)|saaransh)\b',re.I)

def collect(scope, named, trace):
    start=time.perf_counter()
    allowed={d['id'] for d in named} if named else ({scope} if scope else None)
    rows=[r for r in semantic.rows() if allowed is None or r['document_id'] in allowed]
    # Cover the beginning/end and distributed passages, within the existing generation budget.
    n=len(rows); selected=[]
    if n:
        limit=min(12,n); indexes=sorted({round(i*(n-1)/max(1,limit-1)) for i in range(limit)})
        used=0
        for i in indexes:
            row=rows[i]
            if used+len(row['text'])>9500: continue
            selected.append({**row,'score':0.0});used+=len(row['text'])
    elapsed=round((time.perf_counter()-start)*1000,2)
    detail=f'{len(selected)} of {n} passages selected in document order'
    trace.append({'stage':'Document overview','ms':elapsed,'detail':detail})
    return {'mode':'Document overview','score_type':'not ranked','hits':selected,'elapsed_ms':elapsed,'examined_chunks':n,'new_vectors':0,'coverage':{'selected':len(selected),'total':n}}
