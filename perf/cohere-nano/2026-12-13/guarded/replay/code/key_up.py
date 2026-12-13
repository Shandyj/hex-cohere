"""Test a whole-prefix decode started at release. The real decision still waits for 80 ms.
Only count substitutions we could have made after that decision. No audio or text is saved.
"""
from gate import *
from stats import rows,variants,total,save
from collections import Counter
import statistics

def qualifies(gate,x,at,t):
 w=x[at-240*16:at+t*16]
 db=20*np.log10(np.std(w.reshape(-1,320),axis=1).clip(10**(-90/20)))
 return bool(db.max()<=-50 and np.ptp(db)<=18 and gate.run(w)[6]<.2)
def run(src,items,b,g,chosen='proof'):
 keys={r['key']:r for r in rows(src)}
 out={};times=collections.defaultdict(list)
 for c in items:
  cv=keys[c['key']];v=variants(cv);p=v[chosen]
  x,at=prepare(c,200,'actual')
  assert at==cv['at'] and cv['policy'] in ('actual','fixed','adaptive')
  # No new speculation for an active or completed draft, a short tap or a multi-window recording.
  root=len(x)>=at+1280 and at>=8000 and at+1280<=35*16000 and p['drafts']==0 and p['seals']==0
  valid=p['early'] and p['source']=='offline' and abs(p['kept_ms']-(at/16+80))<0.1
  offers=[('now',0,0),('zero80',0,80),('zero200',0,200),('start40',40,0)]
  gates={t:bool(root and qualifies(g,x,at,t)) for t in (0,40)}
  if any(gates.values()) and valid:
   if c['private']:
    ref=b.run(x[:at+3200],at,'bulk','fixed',['full'])[0]['text']
    prev=b.run(x[:at+1280],at,'bulk','fixed',['full'])[0]['text']
    if metrics(norm(ref),norm(prev))!=p['raw']:raise ValueError('A controlled one-pass replay disagreed with the measured early release')
   else:
    ref=c['truth'];prev=p['hyp']
   truth=norm(ref);old=norm(prev);em=metrics(truth,old)
  for name,t,pad in offers:
   z=out.setdefault(name,Counter())
   z['all']+=1;z['starts']+=int(gates[t])
   if not gates[t] or not valid:continue
   z['used']+=1
   audio_in=np.r_[x[:at+16*t],silent(pad)] if pad else x[:at+16*t]
   r=b.run(audio_in,at,'bulk','fixed',['full'])[0]
   ww=norm(r['text']);m=metrics(truth,ww)
   z.update(words=m[0],prev_err=total(em),new_err=total(m),different=int(old!=ww),exact=int(prev==r['text']),gain=int(total(m)<total(em)),loss=int(total(m)>total(em)),last_gain=int(m[4]<em[4]),last_loss=int(m[4]>em[4]),critical=int(critical(old)!=critical(ww)),empty=int(not ww))
   times[name].append(r['model_ms'])
 for k,q in out.items():
  q['wasted_starts']=q['starts']-q['used']
  q['median_inference_ms']=round(statistics.median(times[k]),2) if times[k] else 0
 # Aggregate only, including the count of opportunities where a speculative model call wasn't usable.
 save('key-up-'+src,out)
 print(utc(),src,[(k,z['all'],z['starts'],z['used'],z['prev_err'],z['new_err'],z['critical']) for k,z in out.items()],flush=True)
def main(which):
 g=Gate();b=Bench('bench9')
 try:
  if which=='local':
   run('local-focus',private_cases(),b,g)
   run('multi',cases('multi'),b,g)
   run('endings',cases('natural'),b,g)
   run('restarts',cases('late'),b,g)
   run('tones',cases('tap'),b,g)
  if which=='public':
   p=[r for r in public_cases() if r['dataset']!='LS other concat' and r['seconds']>=.7]
   random.Random(352).shuffle(p)
   run('public',p[:4000],b,g)
 finally:
  b.close();g.close()
if __name__=='__main__':
 main(sys.argv[1])
