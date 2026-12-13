"""Deterministic, public-only challenge sets. No personal recording or transcript is a fixture."""
from replay import *
def silent(n):return np.zeros(n*16,'<f4')
def trim(x,block=160):
 x=np.pad(x,(0,-len(x)%block))
 level=np.std(x.reshape(-1,block),axis=1)
 gate=max(min(np.percentile(level,12)*2.4,0.01),np.max(level)*0.039,0.0004)
 idx=np.flatnonzero(level>=gate)
 if not len(idx):return x
 return x[max(0,idx[0]-1)*block:(idx[-1]+2)*block]
def level(x,db):
 return x*(min(10**(db/20)/max(np.std(x),1e-9),.9/max(abs(x).max(),1e-9)))
def scenario(key,scope,x,at,truth,**kw):
 assert at+9600<=len(x) and np.all(np.isfinite(x))
 file=D/'data'/'derived'/(key+'.pcm')
 np.asarray(x,dtype='<f4').tofile(file)
 v=dict(key=key,dataset=scope,seconds=at/16000,at=int(at),truth=truth,private=False,features=kw)
 if 'target' in kw:v['target']=kw['target']
 return v
def words(choices):
 r=random.Random(7941)
 items=[c for c in choices if c['dataset'] in ['AMI-IHM','GigaSpeech','Earnings-22'] and .25<=c['seconds']<=.59 and len(norm(c['truth']))==1]
 r.shuffle(items);pool=collections.defaultdict(list)
 for c in items:
  if np.std(audio(c))<.0001: continue
  pool[norm(c['truth'])[0]].append(c)
 picked=[]
 while len(picked)<180:
  n=len(picked)
  for k in sorted(pool):
   if pool[k]:picked.append(pool[k].pop())
  if len(picked)==n:break
 r.shuffle(picked)
 return picked[:168]
def onset(choices):
 r=random.Random(53291);nr=np.random.default_rng(3752)
 anchors=[c for c in choices if c['dataset']=='LS dev-clean' and 2<c['seconds']<5.2]
 r.shuffle(anchors)
 endings=words(choices)
 assert len(endings)==168
 onset_delays=[0,20,60,100,150,200,300]
 for i,e in enumerate(endings):
  c=anchors[i];prefix=trim(audio(c));y=trim(audio(e))
  target=norm(e['truth'])[0]
  for j,delay in enumerate(onset_delays):
   db=[-23,-37,-49,-55][(i+j)%4];bg=[None,-67,-60][(i//4+j)%3]
   gap=[480,700,900][(i//12+j)%3]
   z=np.concatenate([silent(140),level(prefix,-22),silent(gap)])
   at=len(z)+16*delay
   x=np.concatenate([z,level(y,db),silent(950)])
   if bg is not None:x+=nr.normal(0,10**(bg/20),len(x))
   yield scenario(f'word-{i}-{delay}', 'late',x,at,c['truth']+' '+e['truth'],target=target,delay=delay,db=db,bg=bg,gap=gap,prefix=c['key'],word=e['key'])
def noisy():
 import soxr
 nr=np.random.default_rng(3232)
 for i in range(96):
  ms=[1200,2700,6100,8500][i%4];n=ms*16;at=n-9600
  x=np.zeros(n,'<f4');kind=['silent','white','rumble','clicks','tone','tone-white'][i//16]
  db=[-58,-48,-37,-25][i//4%4]
  if kind in ['white','tone-white']:x+=nr.normal(0,10**(db/20),n)
  if kind=='rumble':
   t=np.arange(n)/16000;x+=10**(db/20)*(np.sin(2*np.pi*60*t)+.17*np.sin(2*np.pi*180*t)+nr.normal(0,.2,n))
  if kind=='clicks':
   for a in [320,4800,at-800,at+400]:
    x[a:a+320]+=nr.normal(0,10**((db+8)/20),320)*np.exp(-np.arange(320)/36)
  if kind.startswith('tone'):
   for a,part in [(0,'start'),(at+500,'stop')]:
    y,s=sf.read(D/'study/resources/audio/sounds/classic'/(part+'.wav'),dtype='float32',always_2d=True)
    y=soxr.resample(y.mean(axis=1),s,16000);z=level(y,db)
    x[a:a+len(z)]+=z[:n-a]
  yield scenario(f'noise-{i}','nonspeech',x,at,'',kind=kind,db=db)
def concat(choices):
 r=random.Random(6775)
 for group in ['LS test-clean','LS test-other','AMI-IHM']:
  pool=collections.defaultdict(list)
  for c in choices:
   if c['dataset']!=group or not 1<c['seconds']<14:continue
   speaker=c['src'].split('-')[0] if group.startswith('LS') else c['src'].split('_')[3]
   pool[speaker].append(c)
  combos=[]
  for s in sorted(pool):
   group_cases=list(sorted(pool[s],key=lambda c:c['src']));used=[]
   for c in group_cases:
    if sum(v['seconds']+0.85 for v in used)+c['seconds']>32:
     if len(used)>=2:combos.append(used)
     used=[]
    used.append(c)
    if sum(v['seconds'] for v in used)>=r.uniform(13,24) and len(used)>=2:
     combos.append(used);used=[]
  r.shuffle(combos)
  assert len(combos)>=40,(group,len(combos))
  for i,items in enumerate(combos[:40]):
   gap=[280,520,720,1000][i%4];final=[80,260,340,420,620,920][i//4%6]
   y=np.concatenate([z for c in items for z in [silent(gap),trim(audio(c))]][1:]);at=len(y)+final*16
   x=np.concatenate([y,silent(final+600)])
   assert len(x)<560000
   yield scenario('multi-'+group.replace(' ','-')+'-'+str(i),'multi',x,at,' '.join(c['truth'] for c in items),group=group,parts=[c['key'] for c in items],gap=gap,final=final)
def cases(name):
 result=json.loads((D/'data/derived'/(name+'.json')).read_text())
 for c in result:c['src']=D/'data/derived'/(c['key']+'.pcm')
 return result
def build():
 (D/'data/derived').mkdir(exist_ok=True)
 choices=public_cases()
 for name,src in [('noise',noisy()),('multi',concat(choices)),('late',onset(choices))]:
  recs=list(src)
  print(name,len(recs),round(sum(c['seconds'] for c in recs)/60,2),min(c['seconds'] for c in recs),max(c['seconds'] for c in recs),flush=True)
  (D/'data/derived'/(name+'.json')).write_text(json.dumps(recs))
if __name__=='__main__':
 if len(sys.argv)==1:build()
 else:
  name,label,build,pace,modes=sys.argv[1:6];args=sys.argv[6:];all_cases=cases(name)
  if 'sample' in args:all_cases=[c for c in all_cases if c['dataset']!='late' or c['features']['delay'] in (0,150)]
  process(label,all_cases,modes.split(','),pace,'actual' if 'tone' in args else 'adaptive',seed=62342,build=build)
