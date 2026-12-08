import os, secrets, asyncio, time, json
from pathlib import Path
from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field
import httpx
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
MODEL = os.getenv('AI_MODEL','qwen3:1.7b')
lock = asyncio.Lock()
last = {}
class Prompt(BaseModel):
    prompt: str = Field(min_length=1,max_length=6000)
    max_tokens: int = Field(default=128,ge=1,le=256)
@app.middleware('http')
async def body_limit(request: Request, call_next):
    from starlette.responses import JSONResponse
    if request.method == 'POST':
        try: n=int(request.headers.get('content-length','-1'))
        except ValueError: n=-1
        if n<0 or n>32768: return JSONResponse({'detail':'Invalid body size'},status_code=413)
    return await call_next(request)
def authenticate(auth):
    if not auth or not auth.startswith('Bearer '): raise HTTPException(401,'Unauthorized')
    for name,key in json.loads(Path('/run/dsig/keys.json').read_text()).items():
        if secrets.compare_digest(auth[7:],key): return name
    raise HTTPException(401,'Unauthorized')
@app.get('/healthz')
async def health(): return {'status':'ok'}
@app.post('/v1/chat')
async def chat(body:Prompt, authorization:str|None=Header(default=None)):
    client=authenticate(authorization)
    now=time.monotonic()
    if now-last.get(client,-100)<5 or lock.locked(): raise HTTPException(429,'Busy; retry later')
    last[client]=now
    async with lock:
        try:
            async with httpx.AsyncClient(timeout=180,trust_env=False) as http:
                res=await http.post('http://ollama:11434/api/chat',json={'model':MODEL,'messages':[{'role':'user','content':body.prompt}],'stream':False,'think':False,'options':{'num_ctx':2048,'num_predict':body.max_tokens}})
                res.raise_for_status()
                return {'model':MODEL,'text':res.json()['message']['content']}
        except (httpx.HTTPError,KeyError,ValueError): raise HTTPException(503,'Model unavailable')
