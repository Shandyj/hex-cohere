from pathlib import Path
import numpy as np, json,sys,collections
D=Path(__file__).resolve().parents[1]
def load(label):return [json.loads(s) for s in (D/'results'/(label+'.ndjson')).read_text().splitlines() if s.endswith('}')]
def sumarize(rows,m):
 a=[r['rows'][m] for r in rows]
 times=np.array([o['wait_ms'] for o in a])
 ref=np.array([r['rows']['proof']['wait_ms'] for r in rows]) if 'proof' in rows[0]['rows'] else times
 gain=ref-times
 ret=dict(n=len(rows),p50=float(np.median(times)),p90=float(np.quantile(times,.9)),p95=float(np.quantile(times,.95)),mean=float(times.mean()),avg_gain=float(gain.mean()),under100=int(sum(times<100)),under150=int(sum(times<150)),under200=int(sum(times<200)),tail=collections.Counter(o['tail_ms'] for o in a),src=collections.Counter(o['source'] for o in a),calls=sum(o['asr_calls'] for o in a),launched=sum(o['launched'] for o in a),hit=sum(o['overlap'] for o in a),model_ms=float(np.mean([o['model_ms'] for o in a])),gate_ms=float(np.mean([o['gate_ms'] for o in a])),blank=sum(o['blank'] for o in a),loops=sum(o['loops'] for o in a))
 for ref in ('raw','proof','truth','full'):
  if ref not in a[0]: continue
  metric=np.array([r[ref] for r in a])
  n,s,d,i,end,start=map(int,metric.sum(0))
  ret[ref]=dict(words=n,edits=s+d+i,sub=s,dele=d,ins=i,wer=(s+d+i)*100/max(1,n),end=end,start=start,change=int(np.sum(metric[:,1:4].sum(1)>0)),crit=sum(o[ref+'_critical'] for o in a),literal=sum(o.get(ref+'_literal',0) for o in a),punct=sum(o.get(ref+'_punct',0) for o in a))
 return ret
def summary(label,ls=None):
 rows=load(label) if ls is None else ls
 return {m:sumarize(rows,m) for m in sorted(rows[0]['rows'])}
def printrow(m,v):
 print(f"{m:11} {v['n']:4} median {v['p50']:5.1f} p90 {v['p90']:5.1f} mean {v['mean']:5.1f}  <100 {v['under100']:3}  {v['hit']:3}/{v['launched']:3} calls {v['calls']:3} model {v['model_ms']:5.1f} "+" ".join(f"{z}: Δ{v[z]['change']} e{v[z]['edits']} end{v[z]['end']} c{v[z]['crit']}" for z in ('raw','proof','truth') if z in v))
if __name__=='__main__':
 for label in sys.argv[1:]:
  print(label)
  for m,v in summary(label).items():printrow(m,v)
