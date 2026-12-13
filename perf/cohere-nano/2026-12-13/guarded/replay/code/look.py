import sys,json,collections
from pathlib import Path
import numpy as np
D=Path(__file__).resolve().parents[1]
def rows(label):
 for l in (D/'results'/(label+'.jsonl')).open():
  if l.endswith('\n'):yield json.loads(l)
def total(a):return sum(a[1:4])
def describe(cases):
 stats=collections.defaultdict(list)
 for c in cases:
  for r in c['rows']:stats[r['mode']].append(r)
 print('n',len(cases),'s',round(sum(c['sec'] for c in cases),1),'run',round(sum(c['wall'] for c in cases),1))
 print('mode  wait med p90 model p95 avgcalls drafts hits d+seal chunks  gate  diffs #ops Nword histCER% veto checks ext 240+')
 for k in ['full','off','now','A','B','C','Cpad']+sorted(set(stats)-{'full','off','now','A','B','C','Cpad'}):
  rs=stats.get(k)
  if not rs:continue
  def vals(n):return np.array([r[n] for r in rs])
  def v(n):return vals(n).sum()
  def cnt(n):return sum(r['source']==n for r in rs)
  t=[r['ref'] for r in rs if 'ref'in r]
  print(k,*[round(a,2) for a in [np.mean(vals('wait_ms')),*np.percentile(vals('wait_ms'),[50,90]),np.mean(vals('model_ms')),np.percentile(vals('model_ms'),95),np.mean(vals('asr_calls'))]],v('drafts'),cnt('draft'),sum(bool(r['seals'] and r['drafts']) for r in rs),cnt('chunk'),cnt('silent'),sum(total(r['vs'])>0 for r in rs),sum(total(r['vs']) for r in rs),sum(r['vs'][0] for r in rs),round(100*sum(map(total,t))/max(1,sum(x[0] for x in t)),2),v('vetoes'),v('checked'),v('quiet_extend'),sum(vals('tail_ms')>=240))
if __name__=='__main__':
 for k in sys.argv[1:]:
  a=k.split(':')
  cs=list(rows(a[0]))
  if len(a)>1:cs=[c for c in cs if c['dataset'] in a[1].split(',')]
  else:print(k)
  if cs:describe(cs)
