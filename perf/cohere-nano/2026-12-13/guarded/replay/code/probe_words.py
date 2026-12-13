"""Analog of the Suniye short-onset detector test on public words and synthetic non-speech."""
from gate import *
def counts(z):
 z=np.asarray(z)
 return dict(n=len(z),ordinary=int((z[:,2]>0).sum()),frames=int((z[:,1]>=.4).sum()),sensitive=int((z[:,4]>=.4).sum()),single=int((z[:,3]>=.4).sum()))
def evaluate():
 b=Gate()
 try:
  onsets=words(public_cases());quiet=cases('noise')
  assert len(onsets)==168 and len(quiet)==96
  pos=[np.concatenate([silent(400),trim(audio(c)),silent(400)]) for c in onsets]
  neg=[audio(c)[c['at']-400*16:c['at']+300*16] for c in quiet]
  assert all(len(t)>=700*16 for t in pos+neg)
  out={}
  for label,pool in [('words',pos),('noise',neg)]:
   out[label]={str(ms):counts([b.run(x[:(400+ms)*16]) for x in pool]) for ms in [80,100,120,150,180,200,250,300]}
   print(label,out[label]['150'])
  cached=D/'results/vad-word.json'
  if cached.exists():assert out['words']==json.loads(cached.read_text())
  (D/'analysis/words-vs-noise.json').write_text(json.dumps(out,indent=2))
 finally:b.close()
if __name__=='__main__':evaluate()
