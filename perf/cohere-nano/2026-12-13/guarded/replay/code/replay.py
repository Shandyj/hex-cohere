"""Offline input only. Suppress native diagnostics for private audio. Never serialize a private string."""
import os
os.umask(0o077)
os.environ.update(TRANSFORMERS_VERBOSITY='error',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',TOKENIZERS_PARALLELISM='false')
import json,subprocess,random,sys,time,hashlib,collections,math,datetime as dt,resource,unicodedata,re
from pathlib import Path
import numpy as np,soundfile as sf
from transformers.models.whisper.english_normalizer import EnglishTextNormalizer
from rapidfuzz.distance import Levenshtein as LEV
from functools import lru_cache
D=Path(__file__).resolve().parents[1]
PAUSE=D/'controls'
VAD=Path(os.environ.get("HEX_VAD_MODEL",Path.home()/'Library/Application Support/hex/models/silero-vad-v6.2-F32.gguf'))
NORM=EnglishTextNormalizer({})
MODES=['full','off','now','A','B','C','Cpad']
RANDOM=230327
def utc():return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
def norm(t):
 try:return NORM(t).split()
 except Exception:return t.lower().split()
def metrics(ref,hyp):
 ops=LEV.editops(ref,hyp);c=collections.Counter(o.tag for o in ops)
 return [len(ref),c["replace"],c["delete"],c["insert"],int(ref[-1:]!=hyp[-1:]),int(ref[:1]!=hyp[:1])]
def loop_test(w):
 return any(w[i:i+n]==w[i+n:i+2*n]==w[i+2*n:i+3*n] for n in range(3,9) for i in range(len(w)-3*n+1))
def punct(t):return ''.join(ch for ch in t if unicodedata.category(ch)[0]=='P')
def case_change(a,b):
 aw=re.findall(r"[A-Za-z]+",a);bw=re.findall(r"[A-Za-z]+",b)
 diffs=0;matches=0
 for tag,i0,i1,j0,j1 in LEV.opcodes([w.lower() for w in aw],[w.lower() for w in bw]):
  if tag=='equal':
   matches+=i1-i0
   diffs+=sum(a!=b for a,b in zip(aw[i0:i1],bw[j0:j1]))
 return [matches,diffs]
def critical(w):
 return [x for x in w if any(y.isdigit() for y in x) or x in {'no','never','not','none','nothing','nobody','neither','nor','without'}]
def read_local():
 groups={}
 for p in ['hex','hex-test']:
  base=Path.home()/'Library/Application Support'/p
  if not (base/'history-audio').exists():continue
  hist=json.loads((base/'history.json').read_text())
  lookup={str(e['id']):e for e in hist["entries"]}
  for file in (base/'history-audio').glob('*.wav'):
   digest=hashlib.sha256(file.read_bytes()).digest()
   item=lookup.get(file.stem,{})
   groups[digest]=(file,item)
 return sorted(groups.values(),key=lambda g:g[1].get('timestamp_ms',0))
def private_cases():
 out=[]
 for i,(file,h) in enumerate(read_local()):
  out.append(dict(key=i,src=file,truth=h.get("raw_text"),post=h.get("final_text"),dataset='local',seconds=sf.info(file).duration,private=True))
 return out
def public_cases():
 return [dict(key=r['key'],src=r['id'],truth=r['reference'],dataset=r['dataset'],seconds=float(r['seconds']),private=False) for r in json.load((D/'refs.json').open())]
def pause_cases():
 return [dict(key=k,src=PAUSE/'audio'/(k+'.pcm'),truth=r['ref'],dataset=r['group'],seconds=r['at']/16000,at=r['at'],private=False) for k,r in json.load((PAUSE/'manifest.json').open()).items()]
def ls_read(split,uid):
 base=D/'data/LibriSpeech'
 x,s=sf.read(base/split/Path(*uid.split('-')[:2])/(uid+'.flac'),dtype='float32')
 assert s==16000 and x.ndim==1
 return x
def audio(case):
 d=case['dataset']
 if 'mem' in case:return case['mem']
 if case['private']:
  x,s=sf.read(case['src'],dtype='float32')
  assert s==16000 and x.ndim==1
 elif 'at' in case:x=np.fromfile(case['src'],'<f4')
 elif d.startswith('LS '):
  if d=='LS other concat':x=np.concatenate([v for k in case['src'].split('+') for v in [np.zeros(4000,'<f4'),ls_read('test-other',k)]][1:])
  else:x=ls_read(d[3:],case['src'])
 else:x=np.fromfile(D/'data'/(str(case['key'])+'.pcm'),'<f4')
 if 'at' not in case:assert len(x)==round(16000*case['seconds']),(len(x),case['seconds'])
 return x
class Bench:
 def __init__(self,build='bench9',debug=False):
  env=dict(os.environ,GGML_METAL_TENSOR_DISABLE="1",HEX_NO_AUDIO="1",HEX_LOCAL_REPLAY="pipe",HEX_PAUSE_STUDY=str(D),HEX_APPLICATION_SUPPORT_DIR=str(D/'support'),HEX_VAD_MODEL=str(VAD),RUSTUP_TOOLCHAIN='1.100.1',RUST_BACKTRACE='0')
  self.p=subprocess.Popen([str(D/'bin'/build),'dictation::pause_study::compare','--ignored','--exact','--nocapture','--test-threads=1'],env=env,cwd=D,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=None if debug else subprocess.DEVNULL)
  try: x=ls_read('dev-clean','2803-154328-0013')
  except (OSError,sf.LibsndfileError):
   x=(np.sin(2*np.pi*220*np.arange(64000)/16000)*.025).astype('<f4')
  self.run(x,len(x)-3200,'bulk','fixed',['full','off','A','B','C','full','full'])
 def run(self,x,at,pace,policy,modes):
  assert at>=4800 and at<=len(x) and len(x)<=1920000
  b=f"{len(x)} {at} {pace} {policy} {','.join(modes)}\n".encode()
  self.p.stdin.write(b+np.asarray(x,dtype='<f4').tobytes())
  if policy in ('actual48','actual24','bt24'):
   import soxr
   rate=48000 if policy=='actual48' else 24000
   expected=len(x)*rate//16000
   hi=soxr.resample(np.asarray(x,dtype='<f4'),16000,rate)[:expected]
   assert len(hi)==expected
   self.p.stdin.write(hi.astype('<f4').tobytes())
  self.p.stdin.flush()
  rows=[]
  for m in modes:
   while True:
    s=self.p.stdout.readline()
    if not s:raise RuntimeError('test process exited '+str(self.p.wait()))
    if b'@@{' in s:break
   row=json.loads(s[s.index(b'@@{')+2:])
   assert row['mode']==m
   rows.append(row)
  return rows
 def close(self):
  self.p.stdin.close();self.p.stdout.read()
  if self.p.wait()!=0:raise RuntimeError('native test process exited')
def prepare(c,offset,policy):
 x=audio(c)
 if 'at' in c:at=c['at']
 else:
  if len(x)<4800:x=np.pad(x,(0,4800-len(x)))
  at=max(4800,len(x)-offset*16)
 if policy in ('adaptive','actual','actual48','actual24','bt24') and len(x)<at+9600:x=np.pad(x,(0,at+9600-len(x)))
 return x,at
def score(case,rows):
 truth=norm(case['truth']) if case.get('truth') is not None else None
 post=norm(case['post']) if case.get('post') is not None else None
 data={r['mode']:r.pop("text") for r in rows}
 words={k:norm(v) for k,v in data.items()}
 ref=words['full']
 for r in rows:
  m=r['mode'];w=words[m]
  r.update(n=len(w),vs=metrics(ref,w),verbatim=int(data[m]==data['full']),critical=int(critical(ref)!=critical(w)),loop=loop_test(w))
  r['punct']=int(punct(data[m])!=punct(data['full']))
  r['caps']=case_change(data[m],data['full'])
  if truth is not None:r['ref']=metrics(truth,w)
  if post is not None:r['post']=metrics(post,w)
  if 'raw' in words:
   r['raw']=metrics(words['raw'],w)
   r.update(verbatim_raw=int(data[m]==data['raw']),critical_raw=int(critical(words['raw'])!=critical(w)),punct_raw=int(punct(data[m])!=punct(data['raw'])),caps_raw=case_change(data['raw'],data[m]))
  if 'off' in words:
   r.update(verbatim_current=int(data[m]==data['off']),critical_current=int(critical(words['off'])!=critical(w)),punct_current=int(punct(data[m])!=punct(data['off'])),caps_current=case_change(data['off'],data[m]))
  if 'off' in words:r['off']=metrics(words['off'],w)
  if 'now' in words:r['now']=metrics(words['now'],w)
  if 'target' in case:r['hit']=int(bool(w) and w[-1]==case['target'])
  if not case['private']:r['hyp']=data[m]
 return rows
def process(label,cases,modes,pace='bulk',policy='fixed',offset=200,seed=RANDOM,build='bench9',debug=False):
 assert 'full' in modes and len(set(modes))==len(modes)
 assert not debug or not any(c['private'] for c in cases)
 log=D/'results'/(label+'.jsonl')
 done={json.loads(l)['key'] for l in log.open()} if log.exists() else set()
 rng=random.Random(seed);cases=list(cases);rng.shuffle(cases)
 queue=[]
 for c in cases:
  order=modes.copy();rng.shuffle(order)
  if c['key'] not in done:queue.append((c,order))
 print(utc(),label,len(done),'complete,',len(queue),'left',flush=True)
 if not queue:return
 b=Bench(build,debug);started=time.time();stamp=started
 print(utc(),'ready',flush=True)
 try:
  with log.open('a') as f:
   for i,(c,order) in enumerate(queue):
    x,at=prepare(c,offset,policy)
    t=time.time()
    if policy in ('adaptive','actual','actual48','actual24','bt24'):
     end=at+offset*16 if c['private'] else at+9600
     raw=b.run(x[:end],at,'bulk','fixed',['full'])[0];raw['mode']='raw'
     rows=score(c,b.run(x,at,pace,policy,order)+[raw])
    else:rows=score(c,b.run(x,at,pace,policy,order))
    group=dict(key=c['key'],dataset=c['dataset'],sec=c['seconds'],at=at,pace=pace,policy=policy,build=build,ut=t,wall=time.time()-t,rows=rows)
    if 'features' in c:group['features']=c['features']
    print(json.dumps(group,ensure_ascii=True,separators=(',',':')),file=f,flush=True)
    if i==0 or i==len(queue)-1 or time.time()-stamp>=60:
     stamp=time.time()
     print(utc(),label,i+1,'/',len(queue),'elapsed',round(stamp-started),'s',flush=True)
 finally:b.close()
 print(utc(),'complete',label,'rss',resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,flush=True)
if __name__=='__main__':
 import argparse
 ap=argparse.ArgumentParser()
 ap.add_argument('label');ap.add_argument('dataset',choices=['local','public','controlled','smoke'])
 ap.add_argument('--modes',default=','.join(MODES));ap.add_argument('--offset',type=int,default=200)
 ap.add_argument('--pace',default='bulk');ap.add_argument('--policy',default='fixed')
 ap.add_argument('--seed',type=int,default=RANDOM);ap.add_argument('--build',default='bench9');ap.add_argument('--subset',default='');ap.add_argument('--max',type=int,default=0)
 args=ap.parse_args()
 if args.dataset=='smoke':
  c=public_cases()
  cases=[next(k for k in c if k['dataset']==t and a<=k['seconds']<b) for t,a,b in [('LS dev-clean',3,7),('Earnings-22',10,14),('AMI-IHM',0.15,0.29),('GigaSpeech',4,9),('FLEURS en_us',3,9),('VoxPopuli en',12,18)]]+pause_cases()[0:2]
 else:cases={'local':private_cases,'public':public_cases,'controlled':pause_cases}[args.dataset]()
 if args.subset:cases=[c for c in cases if c['dataset'] in args.subset.split(',')]
 if args.max:random.Random(args.seed).shuffle(cases);cases=cases[:args.max]
 process(args.label,cases,args.modes.split(','),args.pace,args.policy,args.offset,args.seed,args.build,debug=args.dataset=='smoke')
