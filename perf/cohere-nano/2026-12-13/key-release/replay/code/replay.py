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
   if os.environ.get("HEX_HISTORY_CUTOFF") and file.stat().st_mtime>float(os.environ["HEX_HISTORY_CUTOFF"]):continue
   digest=hashlib.sha256(file.read_bytes()).digest()
   item=lookup.get(file.stem,{})
   groups[digest]=(file,item)
 return sorted(groups.values(),key=lambda g:g[1].get('timestamp_ms',0))
def private_cases():
 out=[]
 for i,(file,h) in enumerate(read_local()):
  out.append(dict(key=i,src=file,truth=None,dataset='local',seconds=sf.info(file).duration,private=True))
 return out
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
 def __init__(self,build='key3',debug=False):
  env=dict(os.environ,GGML_METAL_TENSOR_DISABLE="1",HEX_NO_AUDIO="1",HEX_LOCAL_REPLAY="pipe",HEX_PAUSE_STUDY=str(D),HEX_APPLICATION_SUPPORT_DIR=str(D/'support'),HEX_VAD_MODEL=str(VAD),RUSTUP_TOOLCHAIN='1.100.1',RUST_BACKTRACE='0')
  self.p=subprocess.Popen([str(D/'bin'/build),'dictation::pause_study::compare','--ignored','--exact','--nocapture','--test-threads=1'],env=env,cwd=D,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
  try: x=ls_read('dev-clean','2803-154328-0013')
  except (OSError,sf.LibsndfileError):
   x=(np.sin(2*np.pi*220*np.arange(64000)/16000)*.025).astype('<f4')
  self.run(x,len(x)-3200,'bulk','fixed',(['full','off','proof','key','proof','full','full'] if build=='key3' else ['full','off','A','B','C','full','full']))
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
