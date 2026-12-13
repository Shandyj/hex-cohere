from pathlib import Path
from collections import defaultdict,Counter
import random,json,numpy as np,soundfile as sf
rng=random.Random(380)
nr=np.random.default_rng(380)
d=Path(__file__).resolve().parents[1]/'controls'
(d/'audio').mkdir(parents=True,exist_ok=True)
root=d.parent/'data/LibriSpeech/dev-clean'
trans={}
for p in sorted(root.glob('*/*/*.txt')):
 for line in p.read_text().splitlines():
  key,ref=line.strip().split(' ',1); trans[key]=ref
paths={p.stem:p for p in sorted(root.glob('*/*/*.flac'))}
def read(name):
 x,sr=sf.read(paths[name],dtype='float32'); assert sr==16000
 x=np.pad(x,(0,-len(x)%320))
 levels=np.std(x.reshape(-1,320),axis=1)
 if name=='3081-166546-0073':return x[23*320:60*320]
 if name=='3081-166546-0008':return x[28*320:62*320]
 threshold=np.clip(np.percentile(levels,10)*2.512,10**(-57/20),10**(-40/20))
 pos=np.flatnonzero(levels>threshold)
 if not len(pos):return x
 return x[max(0,pos[0]-1)*320:(pos[-1]+2)*320]
cases={}
def make(name,group,ids,signal,at,pause,noise=None,**kw):
 x=np.pad(signal,(0,max(0,at+9600-len(signal))))
 if noise:x=x+nr.normal(0,10**(noise/20),len(x))
 x.astype('<f4').tofile(d/'audio'/(name+'.pcm'))
 cases[name]=dict(group=group,ids=ids,ref=' '.join(trans[i] for i in ids),at=int(at),pause=pause,noise=noise,**kw)
def zero(ms):return np.zeros(16*ms,dtype='float32')
words=['3081-166546-0073','3081-166546-0008']
for w in words: print(w,trans[w],len(read(w))/16)
pools=defaultdict(list)
for k in paths:
 if k in words:continue
 dur=sf.info(paths[k]).duration
 if 2<dur<4.8 or 5.8<dur<9:
  pools[k.split('-')[0]].append(k)
for p in pools.values():rng.shuffle(p)
speakers=sorted(pools);rng.shuffle(speakers);idx=0
def select(kind):
 global idx
 for _ in speakers:
  s=speakers[idx%len(speakers)];idx+=1
  for name in pools[s]:
   x=read(name)
   if (kind=='short' and 1.4<len(x)/16000<3.6) or (kind=='long' and 5.1<len(x)/16000<8.5):
    pools[s].remove(name);return name,x
 raise ValueError(kind)
def prefix(kind):
 name,x=select(kind)
 return name,np.hstack((zero(rng.choice([100,120,140,160,180])),x))
for i in range(12):
 for pause in [120,260,300,360,380,400,460,560,740,1000]:
  kind='short' if i<8 else 'long'
  k,x=prefix(kind)
  make(f'{kind}{pause}_{i}',kind,[k],x,len(x)+16*pause,pause)
for i in range(24):
 k,x=prefix('short' if i%2==0 else 'long')
 k2,y=select('short')
 pause=[400,600,800,1000][i//2%4]
 final=[120,520,940][i//8]
 z=np.hstack((x,zero(pause),y))
 make(f'resume{i}','resume',[k,k2],z,len(z)+16*final,final,gap=pause)
for i in range(24):
 k,x=prefix('short')
 word=words[i%2]
 onset=[0,20,60,100][i//2%4]
 gain=[1.,0.1,0.025][i//8]
 z=np.hstack((x,zero(840),read(word)*gain))
 make(f'onset{i}','onset',[k,word],z,len(x)+(840+onset)*16,840,onset=onset,gain=gain)
for i in range(16):
 k,x=prefix('short')
 pause=[360,460,580,900][i%4]
 make(f'noise{i}','noise',[k],x,len(x)+pause*16,pause,noise=-55 if i<8 else -43)
(d/'manifest.json').write_text(json.dumps(cases,indent=2))
keys=list(cases);rng.shuffle(keys)
def emit(file,ids):
 (d/file).write_text(''.join(f"{k} {cases[k]['at']}\n" for k in ids))
emit('pilot.txt',['short560_0','long1000_10','onset0','resume0','noise2'])
emit('all.txt',keys)
emit('central.txt',[k for k in keys if cases[k]['group'] in ['short','long'] and 260<=cases[k]['pause']<=560])
print(Counter(case['group'] for case in cases.values()),len({i.split('-')[0] for case in cases.values() for i in case['ids']}))
