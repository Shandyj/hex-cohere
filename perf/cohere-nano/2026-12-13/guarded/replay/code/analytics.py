"""Compute paired latency deltas and word error rates. Report only aggregates for history."""
from stats import *
from assess import marks
from collections import Counter
import gzip
def read(label):
 cs=list(rows(label));assert cs,label
 checks(cs,cs[0]['dataset']=='local')
 return cs
def timing_draws(a,b,n=10000):
 a=np.asarray(a);b=np.asarray(b);gen=np.random.default_rng(37632)
 idx=gen.integers(0,len(a),size=(n,len(a)))
 out={}
 for p in (.5,.9):
  x=np.quantile(a[idx],p,axis=1)-np.quantile(b[idx],p,axis=1)
  out['p'+str(int(p*100))]=[roundf(np.quantile(a,p)-np.quantile(b,p)),quant(x,2.5),quant(x,97.5)]
 return out
def case_detail(group,order=None):
 s=stats(group,order)
 for mode,v in s['modes'].items():
  rs=[variants(c)[mode] for c in group]
  for f in ['raw','current']:
   if 'caps_'+f in rs[0]:v['case_'+f]=sum(r['caps_'+f][1]>0 for r in rs)
  if mode=='off' or group[0]['pace']=='bulk':continue
  v['quantile_delta']=timing_draws([variants(c)['off']['wait_ms'] for c in group],[r['wait_ms'] for r in rs])
  if 'raw' in rs[0]:
   v['model_only']=pair([variants(c)['raw']['model_ms'] for c in group],[r['model_ms'] for r in rs])
 return s
def sliced_latency(cs,mode):
 a=np.array([variants(c)['off']['wait_ms'] for c in cs]);b=np.array([variants(c)[mode]['wait_ms'] for c in cs])
 z=pair(a,b);out={'n':len(cs),'current':q(a),'selected':q(b),'difference':z,'median':timing_draws(a,b,n=5000)}
 for m,r in [('off',a),(mode,b)]:
  w=[variants(c)[m] for c in cs];out[m]={}
  for t in (100,150,200,250,300,400):out[m][f'lt{t}']=int((r<t).sum())
  for k in ['tail_wait','model_ms','tail_ms','decode_wait','gate_ms','asr_calls']:out[m][k]=q([v[k] for v in w])
  for k in ['early','quiet_extend','seals','drafts']:out[m][k]=sum(v[k] for v in w)
  for key in ['ref','vs','raw','off']:
   if key in w[0]:out[m][key]=ed(w,key)
  out[m]['path']=dict(Counter(r['source'] for r in w))
 return out
def groups(cs,mode):
 by={};series={'all':cs}
 for name,lo,hi in [('short',0,5),('medium',5,10),('regular',10,18),('long',18,35),('over',35,120),('under_cap',0,35),('under10',0,10),('over10',10,120)]:
  series[name]=[c for c in cs if lo<c['sec']<=hi]
 for k in ['quiet','normal','extended','unchanged','no_seam','seam']:
  def inc(c):
   r=variants(c)[mode];base=variants(c)['off']
   return dict(quiet=r['early'],normal=not r['early'],extended=r['quiet_extend'],unchanged=not r['early'] and not r['quiet_extend'],no_seam=base['seals']==0,seam=base['seals']>0)[k]
  series[k]=[c for c in cs if inc(c)]
 for k,group in series.items():
  if group:by[k]=sliced_latency(group,mode)
 return by
def local(label):
 cs=read(label);assert len(cs)==162
 s=case_detail(cs)
 save(label,s)
 v={}
 if cs[0]['pace']!='bulk':
  for mode in ['proof','proof18','proof380']:
   if mode in s['modes']:v[mode]=groups(cs,mode)
 save(label+'-subsets',v)
 print(label,'rows',s['n'],'mode wait_med p90 avg work calls draft_hits #early #extend #referr #rawerr rawMatch final changes from off crit. exact')
 for m,t in s['modes'].items():
  ref=t.get('raw',t['vs'])
  print(m,*[round(t['wait_ms'][f],2) for f in ['p50','p90','mean']],round(t['model_ms']['mean'],2),int(t['asr_calls']['total']),t['paths'].get('draft',0),t['early'],t['quiet_extend'],t['ref']['errors'],ref['errors'],ref['same'],ref['last'],t['off_accuracy']['new_end'],t['off_accuracy']['saved_end'],t.get('critical_raw'),t.get('verbatim_raw'))
 return s
def snapshot(label,cs,refs,bootstrap_n=5000):
 order=[k for k in ['full','off','now','A','B','C','Cpad','proof','proof18','proof380'] if k in variants(cs[0])]
 s=stats(cs,order)
 if bootstrap_n:s['boot']=bootstrap(cs,refs,order,N=bootstrap_n)
 for m,v in s['modes'].items():
  w=[variants(c)[m] for c in cs]
  v['changes_on_silence']=sum((r['source']=='silent')!=(variants(c)['off']['source']=='silent') for c,r in zip(cs,w))
  v['matching_words']=sum(r['caps'][0] for r in w) if 'caps' in w[0] else None
  v['changed_cases']=sum(r['caps'][1] for r in w) if 'caps' in w[0] else None
  v['time_proportion']=v['model_ms']['total']/1000/s['seconds']
  v['tail_shortened']=sum(r['kept_ms']+1<c['sec']*1000 for r,c in zip(w,cs))
  v['gated_errors']=sum(total(r['ref']) for r in w if r['source']=='silent')
 print(label,len(cs),' '.join(m+' '+str(round(v['ref']['rate'] or 0,3))+'/'+str(v['ref']['errors']) for m,v in s['modes'].items()),flush=True)
 return s
def public(label='public',partial=False):
 cs=read(label)
 refs={r['key']:r for r in json.load((D/'refs.json').open())}
 if not partial:assert set(c['key'] for c in cs)==set(refs)
 main=[c for c in cs if c['dataset']!='LS other concat']
 data={'main':snapshot('main',main,refs)}
 for k in sorted({c['dataset'] for c in cs}):
  d=[c for c in cs if c['dataset']==k]
  data[k]=snapshot(k,d,refs,2500 if k!='LS other concat' else 0)
 for k,cond in [('at_least_300ms',lambda c:c['sec']>=.3),('under1s',lambda c:c['sec']<1),('1to2s',lambda c:1<=c['sec']<2),('2to35s',lambda c:2<=c['sec']<=35),('3to35s',lambda c:3<=c['sec']<=35),('in_range',lambda c:.3<=c['sec']<=35),('no_discard',lambda c:all(r['source']!='silent' for r in c['rows'])),('single',lambda c:c['sec']<=35),('over_cap',lambda c:c['sec']>35),('padded',lambda c:c['sec']<.3),('under5',lambda c:c['sec']<5),('5to10',lambda c:5<=c['sec']<10),('10to18',lambda c:10<=c['sec']<18),('18to35',lambda c:18<=c['sec']<=35),('seam',lambda c:variants(c)['off']['seals']>0),('early',lambda c:variants(c)['proof']['early'])]:
  d=[c for c in main if cond(c)]
  if d:data[k]=snapshot(k,d,refs,2500 if k=='3to35s' else 0)
 save(label+('-interim' if partial else '-metrics'),data)
 if partial:return
 with gzip.open(D/'report'/'public-per-clip.csv.gz','wt',encoding='utf-8') as f:
  cw=csv.writer(f,lineterminator='\n');cw.writerow(['public_key','set','duration_s','arm','reference_words','substitutions','deletions','insertions','last_word_mismatch','first_word_mismatch','edits_to_one_pass','native_ms','model_calls','permanent_chunks','drafts_started','source','early_exit','total_ms_of_audio_retained'])
  for c in sorted(cs,key=lambda z:z['key']):
   for m,r in sorted(variants(c).items()):cw.writerow([c['key'],c['dataset'],c['sec'],m,*r['ref'],total(r['vs']),round(r['model_ms'],3),r['asr_calls'],r['seals'],r['drafts'],r['source'],int(r['early']),r['kept_ms']])
def stress(label):
 data=read(label);out={'all':marks(data)}
 for name in ['soft','remaining','delay','gap','bg','db','kind','final','group']:
  if not all(name in c.get('features',{}) for c in data):continue
  for k in sorted({c['features'][name] for c in data},key=str):
   out[f'{name}_{k}']=marks([c for c in data if c['features'][name]==k])
 for name in sorted({c['dataset'] for c in data}):out[name]=marks([c for c in data if c['dataset']==name])
 save(label+'-stress',out)
 return out
if __name__=='__main__':
 for label in sys.argv[1:]:
  if label=='public':public()
  elif label=='public-partial':public(partial=True)
  elif label.startswith('local-') or label.startswith('baseline'):local(label)
  else:stress(label)
