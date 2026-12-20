#!/usr/bin/env bash
# Run from a clean checkout of main. No builds, pulls, published ports or deployments.
# bash scripts/DSIG_FINAL99_V7_6.sh [--self-test]
set -euo pipefail
umask 077
exec python3 - "$@" <<'PY'
import fcntl, hashlib, json, math, os, pathlib, shutil, subprocess, sys, time

models = ['qwen3:0.6b','qwen3:1.7b','qwen3:4b','qwen3:8b','gsp-qwen3:1.7b','bge-m3']
def validate(model, result):
    if model == 'bge-m3':
        a,b,c = result['embeddings']
        def cosine(x,y):
            assert len(x)==len(y)>0
            return sum(i*j for i,j in zip(x,y))/(math.hypot(*x)*math.hypot(*y))
        near, far = cosine(a,b), cosine(a,c)
        return {'pass': near > far, 'dimensions':len(a),'near':near,'far':far}
    return {'pass':result['done'] and result['response'].strip()=='42',
            'tokens_s':result['eval_count']*1e9/result['eval_duration']}

if sys.argv[1:]==['--self-test']:
    if not __debug__: sys.exit(1)
    assert validate('bge-m3',{'embeddings':[[1,0],[1,0],[0,1]]})['pass']
    assert not validate('bge-m3',{'embeddings':[[1,0],[0,1],[1,0]]})['pass']
    for answer in ['42','41']:
        assert validate(models[0],dict(response=answer,done=True,eval_count=1,
                                       eval_duration=100))['pass']==(answer=='42')
    sys.exit(0)
if sys.argv[1:] or not __debug__: sys.exit(2)

def run(*args,timeout=30):
    return subprocess.check_output(args,timeout=timeout,text=True,stderr=subprocess.DEVNULL).strip()

def snapshot():
    ids = run('docker','ps','-aq','--no-trunc','--filter',
              'label=com.docker.compose.project=dsig-ai-gateway').split()
    services={}
    for obj in json.loads(run('docker','inspect',*ids)):
        name=obj['Config']['Labels']['com.docker.compose.service']
        state=obj['State']
        if name in services or not state['Running'] or state.get('Health',{}).get('Status','healthy')!='healthy':
            raise RuntimeError('production state')
        services[name]=[obj['Id'],obj['Image'],state['StartedAt'],obj['RestartCount'],
                        [m['Name'] for m in obj['Mounts'] if m['Destination']=='/root/.ollama']]
    return services

client="""
import sys,json,http.client
c=http.client.HTTPConnection('127.0.0.1',11434,timeout=160)
c.request('POST' if sys.argv[2] else 'GET','/api/'+sys.argv[1],sys.argv[2])
r=c.getresponse()
if r.status!=200: sys.exit(1)
print(r.read().decode())
"""
def api(path,data=None):
    return json.loads(run('docker','run','--rm','--pull=never','--network=container:'+candidate,
        '--memory=256m','--cpus=0.5','--read-only','--cap-drop=ALL','--entrypoint=python',
        before['gateway'][1],'-I','-c',client,path,json.dumps(data) if data else '',timeout=180))

out=pathlib.Path.home()/'.dsig-v76'
out.mkdir(mode=0o700,exist_ok=True)
lock=(out/'lock').open('w')
fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
report={'verdict':'NO-GO','scope':'Ollama smoke only, Enterprise gates pending','results':{}}
def save():
    for suffix,data in [('md','# V7.6 '+report['verdict']+'\n\n'+report['scope']+'\n\n'+
                         '\n'.join('- '+k+' '+json.dumps(v) for k,v in report.items())),
                        ('json',json.dumps(report,indent=2,allow_nan=False))]:
        temp=out/('tmp.'+suffix)
        temp.write_text(data+'\n')
        temp.replace(out/('report.'+suffix))

candidate=before=None
try:
    stage='github'
    sha=run('git','rev-parse','HEAD')
    remote=run('git','ls-remote','https://github.com/skaba89/dsig-ai-gateway.git','refs/heads/main').split()[0]
    if remote!=sha or run('git','status','--porcelain'): raise RuntimeError()
    stage='capacity'
    mem=int(next(l.split()[1] for l in open('/proc/meminfo') if l.startswith('MemAvailable:')))
    cpu=len(os.sched_getaffinity(0))
    disk=shutil.disk_usage(out).free
    report.update(commit=sha,cpu=cpu,available_kib=mem,free_bytes=disk)
    if cpu<8 or mem<12*1024**2 or disk<2**30 or os.getloadavg()[0]>4: raise RuntimeError()
    stage='production baseline'
    before=snapshot()
    volume,=before['ollama'][4]
    run('docker','volume','inspect',volume)
    stage='candidate'
    candidate=run('docker','run','--pull=never','--rm','-d','--network=none',
        '--memory=10g','--memory-swap=10g','--cpus=2','--cap-drop=ALL',
        '--mount','type=volume,source='+volume+',target=/store,readonly,volume-nocopy',
        '-e','OLLAMA_MODELS=/store/models','-e','OLLAMA_NOPRUNE=1','-e','OLLAMA_NO_CLOUD=1',
        '-e','OLLAMA_MAX_LOADED_MODELS=1',before['ollama'][1])
    for attempt in range(10):
        try:
            tags={m['name']:m['digest'] for m in api('tags')['models']}
            break
        except subprocess.CalledProcessError:
            if attempt==9: raise
            time.sleep(1)
    fingerprint=hashlib.sha256(json.dumps([sha,before,tags],sort_keys=True).encode()).hexdigest()
    checkpoint=out/fingerprint
    if checkpoint.exists() and time.time()-checkpoint.stat().st_mtime<3600:
        report['results']=json.loads(checkpoint.read_text())
    for model in models:
        stage=model
        if report['results'].get(model,{}).get('pass'): continue
        key=model if model in tags else model+':latest'
        if key not in tags:
            report['results'][model]={'pass':False,'error':'absent'}
            continue
        try:
            start=time.monotonic()
            data=dict(model=key,keep_alive=0,options=dict(num_thread=2,num_ctx=2048))
            if model=='bge-m3':
                raw=api('embed',dict(data,input=['école','school','volcan']))
            else:
                data['options'].update(temperature=0,num_predict=32)
                raw=api('generate',dict(data,prompt='6 × 7 ? Réponds uniquement en chiffres.',think=False,stream=False))
            result=validate(model,raw)
            result.update(seconds=time.monotonic()-start,digest=tags[key],timestamp=time.time())
            json.dumps(result,allow_nan=False)
        except Exception as exc:
            result={'pass':False,'error':type(exc).__name__}
        report['results'][model]=result
        temp=out/'progress'
        temp.write_text(json.dumps(report['results']))
        temp.replace(checkpoint)
        save()
    report['model_smoke']='GO' if all(report['results'][m]['pass'] for m in models) else 'NO-GO'
except Exception as exc:
    report['failure']=[stage,type(exc).__name__]
finally:
    if candidate:
        try: run('docker','stop',candidate)
        except Exception: report['cleanup']='check candidate '+candidate
    try: report['production_unchanged']=before is not None and snapshot()==before
    except Exception: report['production_unchanged']=False
    save()
    print(out/'report.md')
sys.exit(1)
PY
