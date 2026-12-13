from replay import *
import re,math,threading
# Collect OS accounting only, keep benchmark stdout in a pipe and consume only numbers.
# One new engine per mode to ensure high-water marks are meaningful.
class Meter(Bench):
 def __init__(self,build):
  env=dict(os.environ,GGML_METAL_TENSOR_DISABLE="1",HEX_NO_AUDIO="1",HEX_LOCAL_REPLAY="pipe",HEX_PAUSE_STUDY=str(D),HEX_APPLICATION_SUPPORT_DIR=str(D/'support'),HEX_VAD_MODEL=str(VAD),RUSTUP_TOOLCHAIN='1.100.1',RUST_BACKTRACE='0')
  self.p=subprocess.Popen(['/usr/bin/time','-l',str(D/'bin'/build),'dictation::pause_study::compare','--ignored','--exact','--nocapture','--test-threads=1'],env=env,cwd=D,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
  self.acc={}
  def consume():
   for l in self.p.stderr:
    match=re.fullmatch(rb"\s*(\d+)\s+(peak memory footprint|maximum resident set size|instructions retired|cycles elapsed)\s*",l)
    if match:self.acc[match[2].decode()]=int(match[1])
  self.drain=threading.Thread(target=consume);self.drain.start()
  try: x=ls_read('dev-clean','2803-154328-0013')
  except (OSError,sf.LibsndfileError):
   x=(np.sin(2*np.pi*220*np.arange(64000)/16000)*.025).astype('<f4')
  self.run(x,len(x)-3200,'bulk','fixed',['full','full','full'])
 def close(self):
  self.p.stdin.close();self.p.stdout.read()
  self.drain.join()
  if self.p.wait()!=0:raise RuntimeError('native test process exited')
  assert 'peak memory footprint' in self.acc
  return self.acc
if __name__=='__main__':
 v=sys.argv[1];reps=int(sys.argv[2]);modes=sys.argv[3].split(',');tag=sys.argv[4]
 policy=sys.argv[5] if len(sys.argv)>5 else 'fixed'
 assert policy in ('fixed','actual48')
 cases=private_cases()
 where=D/'results'/('memory-'+tag+'.jsonl')
 done={(c['rep'],c['mode']) for c in map(json.loads,where.open())} if where.exists() else set()
 with where.open('a') as f:
  for rep in range(reps):
   rg=random.Random(1080+rep);rg.shuffle(cases);rg.shuffle(modes)
   for mode in modes:
    if (rep,mode) in done:continue
    began=time.time();calls=ms=0
    b=Meter(v)
    for c in cases:
     x,at=prepare(c,200,policy)
     r=b.run(x,at,'bulk',policy,[mode])[0];ms+=r['model_ms'];calls+=r['asr_calls']
    info=b.close()
    print(json.dumps(dict(policy=policy,ut=began,wall=time.time()-began,rep=rep,mode=mode,n=len(cases),build=v,model_ms=ms,calls=calls,**info)),file=f,flush=True)
    print(utc(),rep,mode,round(info['peak memory footprint']/2**20,2),'MiB',flush=True)
