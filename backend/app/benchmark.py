"""Reproducible isolated corpus benchmark. No user's documents are modified."""
import argparse, json, os, subprocess, sys, tempfile, time
from pathlib import Path
from . import store

FIXTURE=Path(__file__).resolve().parents[2]/'evaluation'/'dataset.json'

def metrics(ranked, relevant, k):
    relevant=set(relevant); ranked=ranked[:k]; matched=set(ranked)&relevant
    if not relevant: return None
    return {'precision':len(matched)/k,'recall':len(matched)/len(relevant),'mrr':next((1/i for i,key in enumerate(ranked,1) if key in relevant),0.0)}

def evaluate(modes,k,generate=False):
    from . import advanced, generation, semantic
    from .ingestion import ingest
    fixture=json.loads(FIXTURE.read_text(encoding='utf-8')); store.init()
    for doc in fixture['documents']: ingest(doc['name'],doc['text'].encode())
    output=[]
    for mode in modes:
        rows=[]; actual='hybrid' if mode=='hybrid_rerank' else mode
        try:
            # Index setup is separate from per-query timings; cold model loading can still affect timings.
            start=time.perf_counter()
            if actual!='bm25': semantic.build()
            index_ms=round((time.perf_counter()-start)*1000,2) if actual!='bm25' else None
            for case in fixture['questions']:
                result=advanced.research(case['query'],actual,k,None,mode=='hybrid_rerank',generate,persist=False)
                retrieved=[h['name'] for h in result['hits']]
                row={'query':case['query'],'expected':case['answer'],'relevant':case['relevant'],'retrieved':retrieved,'metrics':metrics(retrieved,case['relevant'],k),'retrieval_ms':result['elapsed_ms'],'total_ms':result['total_ms']}
                if generate:
                    answer=result['answer'] or ''; row.update(answer=answer,answer_status=result['answer_status'],citation_ids=result['citations'],expected_phrase_hit=(case['answer'].casefold() in answer.casefold()) if case['answer'] else None,abstained=result['answer_status']=='no_evidence')
                rows.append(row)
            scored=[r['metrics'] for r in rows if r['metrics'] is not None]
            avg=lambda key:round(sum(r[key] for r in scored)/len(scored),4)
            report={'mode':mode,'status':'complete','index_ms':index_ms,'precision':avg('precision'),'recall':avg('recall'),'mrr':avg('mrr'),'mean_retrieval_ms':round(sum(r['retrieval_ms'] for r in rows)/len(rows),2),'mean_total_ms':round(sum(r['total_ms'] for r in rows)/len(rows),2),'cases':rows}
            if generate:
                answered=[r for r in rows if r['expected_phrase_hit'] is not None]; unknown=[r for r in rows if not r['relevant']]
                report.update(expected_phrase_rate=sum(r['expected_phrase_hit'] for r in answered)/len(answered),abstention_rate=sum(r['abstained'] for r in unknown)/len(unknown),citation_id_valid_rate=sum(r['answer_status']=='citation_ids_valid' for r in answered)/len(answered))
            output.append(report)
        except Exception as exc: output.append({'mode':mode,'status':'error','error':'Benchmark operation failed. Check model and retrieval availability.','cases':rows})
    return {'dataset':fixture['name'],'top_k':k,'generation':generate,'model':generation.active_model(),'results':output,'note':'One chunk per fixture document. Precision denominator is k. Retrieval metrics exclude unanswerable questions. Phrase matching and citation-ID checks are proxies, not factual faithfulness. Inspect answers manually. Timing includes per-query work; first use may be cold.'}

def latest():
    path=store.data_path()/'evaluation_latest.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else None

def run_isolated(modes,k,generate):
    with tempfile.TemporaryDirectory(prefix='docintel_eval_') as temp:
        from . import generation, cloud
        env={**os.environ,'DOCINTEL_DATA':temp,'DOCINTEL_LLM':generation.active_model(),'DOCINTEL_GROQ_USAGE_DB':str(cloud.usage_path().resolve()),'DOCINTEL_ALLOW_CLOUD':'true' if generation.active_model()==cloud.MODEL and cloud.enabled() else 'false'}
        proc=subprocess.run([sys.executable,'-m','app.benchmark','--worker','--modes',','.join(modes),'--top-k',str(k)]+(['--generate'] if generate else []),cwd=Path(__file__).resolve().parents[1],env=env,capture_output=True,text=True,encoding='utf-8',timeout=1800)
        if proc.returncode: raise RuntimeError('Benchmark worker failed')
        report=json.loads(proc.stdout); report['completed_at']=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
    store.data_path().mkdir(parents=True,exist_ok=True)
    import uuid
    tmp=store.data_path()/f'evaluation_{uuid.uuid4().hex}.tmp';tmp.write_text(json.dumps(report,indent=2),encoding='utf-8');tmp.replace(store.data_path()/'evaluation_latest.json')
    return report

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--worker',action='store_true');parser.add_argument('--modes',default='bm25,semantic,hybrid');parser.add_argument('--top-k',type=int,default=3);parser.add_argument('--generate',action='store_true');args=parser.parse_args()
    modes=args.modes.split(',')
    if not 1<=args.top_k<=10 or not set(modes)<= {'bm25','semantic','hybrid','hybrid_rerank'}: parser.error('Invalid options')
    if args.worker and not Path(os.environ.get('DOCINTEL_DATA','')).name.startswith('docintel_eval_'): parser.error('Worker requires isolated temporary directory')
    # Third-party libraries may print progress; reserve worker stdout for JSON.
    from contextlib import redirect_stdout
    with redirect_stdout(sys.stderr):
        report=evaluate(modes,args.top_k,args.generate) if args.worker else run_isolated(modes,args.top_k,args.generate)
    print(json.dumps(report,ensure_ascii=True))
