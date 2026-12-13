from replay import *
meta=collections.defaultdict(dict)
for split in ['dev-clean','test-clean','test-other']:
 root=D/'data/LibriSpeech'
 for path in (root/split).rglob('*.trans.txt'):
  for l in path.read_text().splitlines():
   uid,t=l.split(' ',1);meta[split][uid]=t
for t in public_cases():
 x=audio(t)
 assert len(x)==round(t['seconds']*16000) and x.dtype==np.float32 and x.ndim==1 and np.isfinite(x).all()
 if t['dataset'].startswith('LS '):
  subset=t['dataset'][3:]
  if subset=='other concat': assert ' '.join(meta['test-other'][u] for u in t['src'].split('+'))==t['truth']
  else:assert meta[subset][t['src']]==t['truth']
print('ok',len(public_cases()),'public cases')
