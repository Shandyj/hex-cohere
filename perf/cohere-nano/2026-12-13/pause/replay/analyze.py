from pathlib import Path
from collections import Counter,defaultdict
from rapidfuzz.distance import Levenshtein
from transformers.models.whisper.english_normalizer import EnglishTextNormalizer
import numpy as np, json, csv, sys, functools
d=Path(__file__).resolve().parent
norm=EnglishTextNormalizer({})
@functools.cache
def words(t):
 return norm(t).lower().split()
manifest=json.loads((d/'manifest.json').read_text())
rows=defaultdict(dict)
prefix='recheck-' if sys.argv[1:]==['overlap.jsonl'] else ''
for path in sys.argv[1:] or ['results.jsonl']:
 for s in (d/path).read_text().splitlines():
  if not s:continue
  r=json.loads(s)
  if r['repeat']!=0: continue
  rows[r['mode']][r['id']]=r
def write(file,data):
 with (d/file).open('w') as f:
  out=csv.DictWriter(f,fieldnames=data[0].keys())
  out.writeheader();out.writerows(data)
def rnd(x):return round(float(x),3)
def summary(name,ids,method,base='h380'):
 r=rows[method]; b=rows[base]
 ids=[i for i in ids if i in b and i in r]
 if not ids:return None
 get=lambda field: np.array([r[i][field] for i in ids])
 wait=get('wait_ms')
 delta=np.array([r[i]['wait_ms']-b[i]['wait_ms'] for i in ids])
 edits=[];baseline=[];nwords=exact=same=final=lost=gain=bothmiss=0
 for i in ids:
  ref=words(manifest[i]['ref'])
  hyp=words(r[i]['text']);orig=words(b[i]['text'])
  nwords+=len(ref)
  edits.append(Levenshtein.distance(ref,hyp))
  baseline.append(Levenshtein.distance(ref,orig))
  exact+=r[i]['text']==b[i]['text'];same+=hyp==orig
  x=hyp[-1:]==ref[-1:];y=orig[-1:]==ref[-1:]
  final+=x;lost+=y and not x;gain+=x and not y;bothmiss+=not x and not y
 rng=np.random.default_rng(380)
 sel=rng.integers(0,len(ids),(3000,len(ids)))
 stats=(np.array(edits)-np.array(baseline))[sel].sum(1)
 bounds=np.percentile(delta[sel].mean(axis=1),[2.5,97.5])
 losses=np.percentile(100*stats/np.array([len(words(manifest[i]['ref'])) for i in ids])[sel].sum(1),[2.5,97.5])
 return dict(group=name,mode=method,n=len(ids),p50=rnd(np.median(wait)),p90=rnd(np.percentile(wait,90)),mean=rnd(wait.mean()),diff_ms=rnd(delta.mean()),ci_ms_low=rnd(bounds[0]),ci_ms_high=rnd(bounds[1]),draft_hit=sum(get('source')=='draft'),chunk_finish=sum(get('source')=='chunk'),offline=sum(get('source')=='offline'),silent=sum(get('source')=='silent'),tail_skipped=sum(get('tail_ms')==0),drafts=get('drafts').sum(),seals=get('seals').sum(),dupe=sum((get('seals')>0)&(get('drafts')>0)),calls=get('asr_calls').sum(),audio_s=rnd(get('decoded_ms').sum()/1000),model_ms=rnd(get('model_ms').mean()),vad_ms=rnd(get('scan_ms').mean()),words=nwords,errors=sum(edits),wer=rnd(sum(edits)*100/nwords),ci_pp_low=rnd(losses[0]),ci_pp_high=rnd(losses[1]),exact=exact,norm=same,final_word=final,lost=lost,gained=gain,both_miss=bothmiss)
modes=['off','h380','h300','h360','h260','h460','single','single300','sunKeep','sunSkip']
modes=[m for m in modes if m in rows]
groups={'clean':['short','long'],'short':['short'],'long':['long'],'resume':['resume'],'noise':['noise'],'onset':['onset'],'general':['short','long','resume','noise']}
sets={g:[k for k,v in manifest.items() if v['group'] in kinds] for g,kinds in groups.items()}
for ms in sorted({manifest[i]['pause'] for i in sets['clean']}):
 sets['pause'+str(ms)]=[i for i in sets['clean'] if manifest[i]['pause']==ms]
for ms in [0,20,60,100]:
 sets['onset'+str(ms)]=[i for i in sets['onset'] if manifest[i]['onset']==ms]
sets['long740+']=[i for i in sets['long'] if manifest[i]['pause']>=740]
sets['longresume']=[i for i in sets['resume'] if int(i[6:])%2]
sets['shortresume']=[i for i in sets['resume'] if int(i[6:])%2==0]
out=[a for name,ids in sets.items() for m in modes if (a:=summary(name,ids,m))]
write(prefix+'summary.csv',out)
for a in out:
 if a['group'] in ['clean','long740+','resume','noise','onset','general']:
  print(' '.join(str(a[k]) for k in 'group mode n p50 p90 mean diff_ms draft_hit chunk_finish offline tail_skipped dupe calls model_ms errors words wer exact norm final_word lost gained both_miss'.split()))
details=[]
for i,c in manifest.items():
 if i not in rows['h380']:continue
 for m in modes:
  if i not in rows[m]:continue
  r=rows[m][i]; hyp=words(r['text']); ref=words(c['ref']); prev=words(rows['h380'][i]['text'])
  details.append(dict(id=i,group=c['group'],pause=c['pause'],mode=m,ref=c['ref'],text=r['text'],same_words=hyp==prev,errors=Levenshtein.distance(ref,hyp),last_match=ref[-1:]==hyp[-1:],source=r['source'],tail_ms=r['tail_ms'],wait_ms=r['wait_ms'],calls=r['asr_calls'],model_ms=r['model_ms'],seals=r['seals'],drafts=r['drafts']))
write(prefix+'details.csv',details)
