"""Runs on-device. Private content stays in memory and anonymous local pipes."""
from replay import *
import argparse
def corpus(corpus,seed):
 if corpus=='local':return private_cases()
 if corpus=='recent':
  # Hold out new recordings made since the primary snapshot, including
  # files duplicated between the two Hex profiles only once.
  cutoff=os.environ['HEX_HISTORY_CUTOFF']
  previous={hashlib.sha256(c['src'].read_bytes()).digest() for c in private_cases()}
  os.environ['HEX_HISTORY_CUTOFF']=os.environ['HEX_RECENT_CUTOFF']
  cases=[c for c in private_cases() if hashlib.sha256(c['src'].read_bytes()).digest() not in previous]
  os.environ['HEX_HISTORY_CUTOFF']=cutoff
  return cases
 if corpus=='controls':return pause_cases()
 if corpus=='weak':
  # Pre-recorded, human-labelled words with the same crops as fixtures.py.
  pairs=[('3081-166546-0073',23,60),('3081-166546-0008',28,62)]
  available=corpus_base()
  truth={c['src']:c['truth'] for c in available}
  pool=[c for c in available if 10<c['seconds']<18]
  random.Random(seed+8).shuffle(pool)
  arr=[]
  for w,lo,hi in pairs:
   for gain in (1.,.1,.025):
    for start in (-120,-60,-20,0,20,60):
     for _ in range(6):
      c=pool.pop()
      c.update(truth=c['truth']+' '+truth[w],extra=(w,lo,hi,gain,start),dataset='word_'+str(start))
      arr.append(c)
  return arr
 if corpus=='difficult':return corpus_base('test-other')
 if corpus in ('clean','room','edge'):
  return corpus_base()
 raise RuntimeError(corpus)
def corpus_base(split='dev-clean'):
  arr=[]
  for file in sorted((D/'data/LibriSpeech'/split).glob('*/*/*.trans.txt')):
   for line in file.read_text().splitlines():
    uid,ref=line.split(' ',1)
    n=sf.info(file.with_name(uid+'.flac')).frames
    arr.append(dict(key=len(arr),src=uid,truth=ref,seconds=n/16000,private=False,dataset='LS '+split))
  return arr
def data(c,a):
 if a.corpus=='weak':
  w,lo,hi,gain,offset=c['extra']
  x=ls_read('dev-clean',c['src'])
  y=ls_read('dev-clean',w)[lo*320:hi*320]*gain
  at=len(x)+16*600
  start=at+16*offset
  r=np.random.default_rng(c['key']+2000)
  x=np.pad(x,(0,max(start+len(y),at+9600)-len(x)))
  x+=r.normal(0,.0009,len(x)).astype('float32')
  x[start:start+len(y)]+=y
  return x,at
 if a.corpus not in ('room','edge'):return prepare(c,a.offset,a.policy)
 x=audio(c)
 r=np.random.default_rng(c['key']+4055)
 if a.corpus=='room':
  at=len(x)+int(r.integers(320,601))*16
  x=np.pad(x,(0,at+9600-len(x)))+r.normal(0,.0011,at+9600).astype('float32')
 elif a.corpus=='edge':
  # Simulate releasing in or just before the final weak phoneme.
  voiced=np.flatnonzero(np.abs(x)>.015)
  end=int(voiced[-1])+1 if len(voiced) else len(x)
  at=max(4800,end-int(r.integers(30,330))*16)
  x=x[:at+9600]
  x=np.pad(x,(0,at+9600-len(x)))
 return x,at
def compare(rows,c):
 texts={o['mode']:o.pop('text') for o in rows}
 words={m:norm(t) for m,t in texts.items()}
 if not c['private'] and c['truth'] is not None:
  words['truth']=norm(c['truth'])
 for row in rows:
  m=row['mode']
  row.update(words=len(words[m]),loops=loop_test(words[m]),blank=not words[m])
  for ref in ('proof','raw','full','truth'):
   if ref not in words:continue
   w,h=words[ref],words[m]
   row[ref]=metrics(w,h)
   row[ref+'_critical']=int(critical(w)!=critical(h))
   if ref!='truth':
    row[ref+'_literal']=int(texts[ref]!=texts[m])
    row[ref+'_punct']=int(punct(texts[ref])!=punct(texts[m]))
 return {'k':c['key'],'group':c['dataset'],'rows':{r.pop('mode'):r for r in rows}}
def run(a):
 cases=corpus(a.corpus,a.seed)
 rng=random.Random(a.seed)
 rng.shuffle(cases)
 if a.limit:cases=cases[:a.limit]
 modes=a.modes.split(',')
 out=D/'results'/(a.label+'.ndjson')
 done=set()
 if out.exists():
  done={json.loads(line)['k'] for line in out.read_text().splitlines()}
 a.packet_ms=int(os.environ.get('HEX_REPLAY_PACKET_MS',20));a.offgrid='HEX_REPLAY_OFFGRID' in os.environ
 args=D/'results'/(a.label+'.json')
 if args.exists():assert json.loads(args.read_text())==vars(a)
 args.write_text(json.dumps(vars(a)))
 print(utc(),len(cases),'cases,',len(done),'completed already',a.label,flush=True)
 bench=Bench(a.build)
 started=time.monotonic()
 totals=collections.Counter()
 with out.open('a') as fd:
  for i,c in enumerate(cases):
   order=rng.sample(modes,len(modes))
   if c['key'] in done:continue
   x,at=data(c,a)
   rows=[]
   if 'raw' in order:
    order.remove('raw')
    original=audio(c) if 'at' not in c and a.corpus not in ('room','weak','edge') else x
    raw=bench.run(original,len(original),'bulk','fixed',['full'])[0]
    raw['mode']='raw'
    rows.append(raw)
   rows+=bench.run(x,at,a.pace,a.policy,order)
   result=compare(rows,c)
   fd.write(json.dumps(result,separators=(',',':'))+'\n')
   fd.flush()
   for row in rows:
    if row['overlap']:totals['reused']+=1
    if row['launched']:totals['launched']+=1
   if (i+1)%a.interval==0 or i==0 or i==len(cases)-1:
    print(utc(),i+1,len(cases),round(time.monotonic()-started,1),dict(totals),flush=True)
 bench.close()
if __name__=='__main__':
 p=argparse.ArgumentParser()
 p.add_argument('label')
 p.add_argument('corpus')
 p.add_argument('--modes',default='raw,full,proof,key')
 p.add_argument('--pace',default='focused')
 p.add_argument('--seed',default=610913,type=int)
 p.add_argument('--policy',default='actual48')
 p.add_argument('--offset',default=200,type=int)
 p.add_argument('--limit',type=int)
 p.add_argument('--interval',type=int,default=10)
 p.add_argument('--build',default='key3')
 run(p.parse_args())
