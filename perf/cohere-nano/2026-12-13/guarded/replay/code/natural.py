from scenarios import *
def natural(choices):
 r=random.Random(915613);nr=np.random.default_rng(5712)
 from collections import defaultdict
 speakers=defaultdict(list)
 for c in choices:
  if c['dataset']=='LS test-clean' and 2.0<c['seconds']<6.5 and len(norm(c['truth']))>=4:speakers[c['src'].split('-')[0]].append(c)
 picked=[]
 for sp,pool in sorted(speakers.items()):
  r.shuffle(pool)
  picked+=pool[:6]
  del pool[:6]
 for pool in speakers.values():
  if len(picked)>=240:break
  k=min(240-len(picked),len(pool));picked+=pool[:k]
 assert len(picked)==240
 r.shuffle(picked)
 for i,c in enumerate(picked):
  a=level(trim(audio(c)),-27.)
  # Last active speech boundary, indexed at 10ms using independent RMS.
  end=len(a)-160
  for j,soft in enumerate([0,18,28]):
   remaining=[0,60,120,180,240,300][i%6]
   y=a.copy()
   if soft:
    y[-9600:-7680]*=np.linspace(1,10**(-soft/20),1920,dtype='float32')
    y[-7680:]*=10**(-soft/20)
   at=1600+end-remaining*16
   x=np.concatenate([silent(100),y,silent(620)])
   bg=[None,-63][i//6%2]
   if bg:x+=nr.normal(0,10**(bg/20),len(x))
   target=norm(c['truth'])[-1]
   yield scenario(f'natural-{i}-{soft}','natural',x,at,c['truth'],target=target,remaining=remaining,soft=soft,bg=bg,word=c['key'])
def taps(choices):
 import soxr
 nr=np.random.default_rng(991)
 for kind in ['classic','click','soft','noise']:
  if kind!='noise':
   y,s=sf.read(D/'study/resources/audio/sounds'/kind/'stop.wav',always_2d=True,dtype='float32');y=soxr.resample(y.mean(axis=1),s,16000)[:16*350]
  else:y=(nr.normal(0,.2,16*100)*np.exp(-np.arange(16*100)/80)).astype('<f4')
  for i,c in enumerate([c for c in choices if c['dataset']=='LS dev-clean' and 2.2<c['seconds']<5.5][:48]):
   z=level(trim(audio(c)),-29)
   x=np.concatenate([silent(100),z,silent(1150)])
   at=len(z)+16*550;delay=[15,40,75,120][i%4]
   t=at+delay*16; db=[-58,-53,-48,-40][i//4%4]
   x[t:t+len(y)]+=level(y,db)
   x+=nr.normal(0,10**(-63/20),len(x))
   yield scenario(f'tap-{i}-{kind}','tap',x,at,c['truth'],kind=kind,delay=delay,db=db,word=c['key'])
if __name__=='__main__':
 for k,f in [('natural',natural),('tap',taps)]:
  result=list(f(public_cases()));print(k,len(result))
  (D/'data/derived'/(k+'.json')).write_text(json.dumps(result))
