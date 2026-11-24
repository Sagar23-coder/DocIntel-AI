"""Optional small real LoRA training experiment. Downloads separate HF weights.
Only assistant completion tokens contribute to supervised training loss.
"""
import argparse, json, os, random, re, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
SYSTEM='Use only the given context. Give a short answer followed by [1]. If the answer is absent, output exactly INSUFFICIENT_EVIDENCE.'

def messages(row):
    return [{'role':'system','content':SYSTEM},{'role':'user','content':f"Context [1]: {row['context']}\nQuestion: {row['question']}"}]

def main():
    p=argparse.ArgumentParser();p.add_argument('--epochs',type=int,default=2);p.add_argument('--device',choices=['cpu','cuda'],default='cpu');args=p.parse_args()
    if not 1<=args.epochs<=10: p.error('epochs must be 1–10')
    import torch
    from transformers import AutoTokenizer,AutoModelForCausalLM
    from peft import LoraConfig,get_peft_model
    if args.device=='cuda' and not torch.cuda.is_available(): p.error('CUDA unavailable; use CPU')
    torch.manual_seed(42);random.seed(42)
    base='Qwen/Qwen2.5-0.5B-Instruct'; device=torch.device(args.device)
    data=json.loads((ROOT/'fine_tuning/dataset.json').read_text(encoding='utf-8'))
    out=Path(os.environ.get('DOCINTEL_DATA',ROOT/'data'))/'fine_tuning';out.mkdir(parents=True,exist_ok=True)
    tokenizer=AutoTokenizer.from_pretrained(base,trust_remote_code=False)
    model=AutoModelForCausalLM.from_pretrained(base,torch_dtype=torch.float32,trust_remote_code=False).to(device)
    def encode(row):
        prefix=tokenizer.apply_chat_template(messages(row),tokenize=True,add_generation_prompt=True)
        completion=tokenizer(row['answer'],add_special_tokens=False).input_ids+[tokenizer.eos_token_id]
        ids=torch.tensor([prefix+completion],device=device);labels=torch.tensor([[-100]*len(prefix)+completion],device=device)
        return ids,labels
    def evaluate(m):
        m.eval();results=[]
        with torch.no_grad():
            for row in data['test']:
                ids=tokenizer.apply_chat_template(messages(row),tokenize=True,add_generation_prompt=True,return_tensors='pt').to(device)
                start=time.perf_counter();output=m.generate(ids,attention_mask=torch.ones_like(ids),max_new_tokens=40,do_sample=False,pad_token_id=tokenizer.eos_token_id)
                answer=tokenizer.decode(output[0,ids.shape[1]:],skip_special_tokens=True).strip();expected=row['answer'];normalize=lambda t:' '.join(t.casefold().split())
                results.append({'question':row['question'],'expected':expected,'actual':answer,'exact_match':normalize(answer)==normalize(expected),'ms':round((time.perf_counter()-start)*1000,2)})
        return {'exact_match_rate':sum(r['exact_match'] for r in results)/len(results),'cases':results}
    print('Evaluating base model...',flush=True);before=evaluate(model)
    model=get_peft_model(model,LoraConfig(r=4,lora_alpha=8,lora_dropout=0.05,target_modules=['q_proj','v_proj'],task_type='CAUSAL_LM'))
    optimizer=torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],lr=2e-4);losses=[];start=time.perf_counter();model.train()
    for epoch in range(args.epochs):
        rows=data['train'][:];random.shuffle(rows)
        for row in rows:
            ids,labels=encode(row);optimizer.zero_grad();loss=model(input_ids=ids,attention_mask=torch.ones_like(ids),labels=labels,use_cache=False).loss;loss.backward();optimizer.step();losses.append(float(loss.detach()))
            print(f'Epoch {epoch+1}, step {len(losses)}, loss {losses[-1]:.4f}',flush=True)
    train_seconds=round(time.perf_counter()-start,2);print('Evaluating adapter...',flush=True);after=evaluate(model)
    model.save_pretrained(out/'adapter');tokenizer.save_pretrained(out/'adapter')
    report={'base_model':base,'device':args.device,'train_examples':len(data['train']),'test_examples':len(data['test']),'epochs':args.epochs,'training_seconds':train_seconds,'losses':losses,'before':before,'after':after,'note':'Tiny authored dataset, illustrative only. Adapter is not deployed into Ollama. No claim of improved quality or latency without results.'}
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print('Report:',out/'report.json')
if __name__=='__main__':main()
