"""Aggregate-only paired comparisons. No transcript or audio paths in outputs."""
from summary import *
import csv,os
def deltas(rows,m,base='proof',seed=141216):
 a=[r['rows'][base] for r in rows]; b=[r['rows'][m] for r in rows]
 p=np.array([o['wait_ms'] for o in a]); q=np.array([o['wait_ms'] for o in b])
 g=p-q
 hits=np.array([o['overlap'] for o in b])
 tried=np.array([o['launched'] for o in b])
 failed=tried & ~hits
 def conditional(mask,op=np.mean):
  return float(op(g[mask])) if mask.any() else None
 ret=dict(n=len(rows),faster50=int(sum(g>=50)),slower50=int(sum(g<=-50)),mean=float(np.mean(g)),p50=float(np.median(p)-np.median(q)),p90=float(np.quantile(p,.9)-np.quantile(q,.9)),median_paired_saving=float(np.median(g)),median_hit_saving=conditional(hits,np.median),mean_hit_saving=conditional(hits),mean_miss_saving=conditional(failed),misses=int(failed.sum()),no_try_mean=conditional(~tried),tail_changes=sum(x['tail_ms']!=y['tail_ms'] for x,y in zip(a,b)),shorter_tail=sum(x['tail_ms']>y['tail_ms'] for x,y in zip(a,b)),longer_tail=sum(x['tail_ms']<y['tail_ms'] for x,y in zip(a,b)),cpu_admission_ms=float(np.mean([o['key_work'] for o in b])),cpu_admission_p95_ms=float(np.quantile([o['key_work'] for o in b],.95)))
 rng=np.random.default_rng(seed)
 indices=rng.integers(0,len(p),(10000,len(p)))
 def ci(vec):return list(map(float,np.quantile(vec,[.025,.975])))
 ret['avg_ci']=ci(np.mean(g[indices],axis=1))
 for quant,strkey in ((.5,'p50_ci'),(.9,'p90_ci')):
  ret[strkey]=ci(np.quantile(p[indices],quant,axis=1)-np.quantile(q[indices],quant,axis=1))
 return ret
def human(rows,m,base='proof',seed=304534):
 a=[r['rows'][base]['truth'] for r in rows]
 b=[r['rows'][m]['truth'] for r in rows]
 changes=np.array([sum(y[1:4])-sum(x[1:4]) for x,y in zip(a,b)])
 n=np.array([v[0]for v in a])
 ret=dict(n=len(rows),words=int(n.sum()),delta=int(changes.sum()),delta_pp=float(100*changes.sum()/max(n.sum(),1)),fixed_end=sum(x[4]>y[4]for x,y in zip(a,b)),lost_end=sum(x[4]<y[4]for x,y in zip(a,b)),improved=int(sum(changes<0)),worse=int(sum(changes>0)),changed=sum(sum(r['rows'][m][base][1:4])>0 for r in rows))
 if rows[0]['group'] in ('LS dev-clean','LS test-other'):
  split=rows[0]['group'][3:]
  ids=[f.stem.split('-')[0] for f in sorted((D/'data/LibriSpeech'/split).glob('*/*/*.trans.txt')) for _ in f.read_text().splitlines()]
  assert len(ids)>max(r['k'] for r in rows)
  speaker=np.array([int(ids[r['k']]) for r in rows])
  changes,n=[np.array([values[speaker==s].sum()for s in np.unique(speaker)]) for values in (changes,n)]
  ret['clusters']=len(n)
 rng=np.random.default_rng(seed)
 vals=[]
 for _ in range(20):
  indices=rng.integers(0,len(n),(500,len(n)))
  vals.extend(list(100*changes[indices].sum(1)/np.maximum(1,n[indices].sum(1))))
 ret['delta_pp_ci']=list(map(float,np.quantile(vals,[.025,.975])))
 return ret
def gather(label,printout=False):
 rows=load(label)
 config=json.loads((D/'results'/(label+'.json')).read_text())
 result=dict(config=config,statistics=summary(label,rows))
 if rows[0]['group']=='local':
  result['seconds']=sum(r['rows']['raw']['kept_ms'] for r in rows)/1000 if 'raw' in rows[0]['rows'] else None
  if config['pace']!='bulk':
   result['effects']={m:deltas(rows,m)for m in result['statistics'] if m.startswith('key') or m=='full'}
   if 'full' in result['statistics']:
    result['against_full']={m:deltas(rows,m,'full')for m in result['statistics']if m.startswith('key') or m=='proof'}
   if 'raw' in rows[0]['rows']:result['direct_median']=float(np.median([r['rows']['raw']['model_ms']for r in rows]))
   if len(rows)>80:
    recent=sorted(rows,key=lambda r:r['k'])[-40:]
    result['recent']=summary(label,recent)
  for m in result['statistics']:
   result['statistics'][m]['tail_changed']=sum(r['rows'][m]['tail_ms']!=r['rows']['proof']['tail_ms'] for r in rows)
   result['statistics'][m]['throughput_ms']=sum(o['rows'][m]['model_ms'] for o in rows)
 else:
  result['human']={m:human(rows,m)for m in result['statistics']if m!='proof'}
  groups=sorted({r['group'] for r in rows})
  if len(groups)>1:result['groups']={g:summary(label,[r for r in rows if r['group']==g])for g in groups}
 if printout:
  print(label)
  for m,v in result['statistics'].items():
   printrow(m,v)
   if m.startswith('key'): print('  ',result.get('effects',result.get('human',{})).get(m,''))
 return result
if __name__=='__main__':
 for a in sys.argv[1:]:
  res=gather(a,True)
  (D/'analysis'/(a+'.json')).write_text(json.dumps(res,indent=2))
