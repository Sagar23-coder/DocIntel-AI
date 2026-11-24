"""2D PCA of real document centroids; capped sample and cosine edges."""
from . import semantic

def project(records):
    import numpy as np
    if not records: return {'nodes':[],'edges':[]}
    x=np.asarray([r['vector'] for r in records],dtype=float)
    x=x/np.maximum(np.linalg.norm(x,axis=1,keepdims=True),1e-12)
    center=x-x.mean(axis=0); _,_,vt=np.linalg.svd(center,full_matrices=False)
    xy=center@vt[:2].T
    if xy.shape[1]<2: xy=np.pad(xy,((0,0),(0,2-xy.shape[1])))
    scale=max(float(np.abs(xy).max()),1e-9); xy=xy/scale
    nodes=[{k:v for k,v in r.items() if k!='vector'}|{'x':float(xy[i,0]),'y':float(xy[i,1])} for i,r in enumerate(records)]
    similarity=x@x.T; edges=[]
    for i in range(len(records)):
        for j in range(i+1,len(records)):
            score=float(similarity[i,j])
            if score>=.65: edges.append({'source':records[i]['id'],'target':records[j]['id'],'similarity':round(score,4)})
    return {'nodes':nodes,'edges':edges}

def build():
    import numpy as np
    with semantic.LOCK:
        current=semantic.rows(); client=semantic.open_index()
        try:
            if not client.collection_exists(semantic.COLLECTION): return {'nodes':[],'edges':[],'sampled_chunks':0,'total_chunks':len(current)}
            # deterministic sample of indexed chunks, no inference or fabricated coordinates
            groups={}; names={}; sampled=0; current_by_id={semantic.point_id(r):r for r in current}; offset=None
            while sampled<300:
                points,offset=client.scroll(semantic.COLLECTION,limit=min(100,300-sampled),offset=offset,with_payload=False,with_vectors=True)
                for point in points:
                    row=current_by_id.get(str(point.id))
                    if row is None or not isinstance(point.vector,list): continue
                    ident=row['document_id']; names[ident]=row['name']; groups.setdefault(ident,[]).append(point.vector); sampled+=1
                if offset is None: break
            records=[{'id':ident,'name':names[ident],'chunks':len(v),'vector':np.mean(v,axis=0).tolist()} for ident,v in groups.items()]
            return project(records)|{'sampled_chunks':sampled,'total_chunks':len(current)}
        finally: client.close()
