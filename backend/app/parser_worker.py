"""Bounded child parser, receives file bytes on stdin; never receives application secrets."""
import sys,json,os
if os.name!='nt':
    import resource
    resource.setrlimit(resource.RLIMIT_CPU,(8,10))
    resource.setrlimit(resource.RLIMIT_AS,(512*1024*1024,512*1024*1024))
    resource.setrlimit(resource.RLIMIT_FSIZE,(0,0))
# Imports app package; parser process disables dotenv loading before import.
from .ingestion import extract,MAX_SIZE,MAX_TEXT

def main():
    raw=sys.stdin.buffer.read(MAX_SIZE+1)
    if len(raw)>MAX_SIZE:raise ValueError('Too large')
    result=extract(sys.argv[1],raw)
    if sum(len(t) for _,t in result)>MAX_TEXT:raise ValueError('Too large')
    sys.stdout.write(json.dumps(result,ensure_ascii=True))
if __name__=='__main__':main()
