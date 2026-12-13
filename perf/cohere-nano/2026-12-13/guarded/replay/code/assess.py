from stats import *
import argparse

def marks(group,labels=None):
 if not group:return {}
 gs=[variants(c) for c in group]
 if labels is None:labels=sorted(set.intersection(*[set(g) for g in gs]))
 result={}
 for k in labels:
  x=[t[k] for t in gs];y=[t['off'] for t in gs]
  last=lambda r:int(r.get('hit',not r['ref'][4]))
  e=ed(x,'ref')
  result[k]=dict(n=len(x),ends=sum(map(last,x)),new=sum(last(u)<last(t) for u,t in zip(x,y)),gain=sum(last(u)>last(t) for u,t in zip(x,y)),missing=e['last'],errors=e['errors'],words=e['words'],rate=e['rate'],early=sum(r['early'] for r in x),gave_time=sum(r['quiet_extend'] for r in x),end_loss_fast=sum(last(u)<last(t) and u['early'] for u,t in zip(x,y)),end_gain_extended=sum(last(u)>last(t) and u['quiet_extend'] for u,t in zip(x,y)),dropped=sum(not r['n'] for r in x),singles=ed(x,'vs')['errors'],drafts=sum(r['drafts'] for r in x),used=sum(r['source']=='draft' for r in x),charged=int(round(np.mean([r['model_ms'] for r in x]))),mean_tail=int(round(np.mean([r['tail_ms'] for r in x]))),vs_ref=ed(x,'raw')['errors'] if 'raw'in x[0] else None)
 return result
def analyze(label):
 data=list(rows(label))
 if not data:return {}
 out={'all':marks(data)}
 for f in ('delay','db','soft','remaining','kind','group','final','gap'):
  if all(f in c.get('features',{}) for c in data):
   for k in sorted(set(c['features'][f] for c in data)):
    out[f+'_'+str(k)]=marks([c for c in data if c['features'][f]==k])
 for d in set(c['dataset'] for c in data):out[d]=marks([c for c in data if c['dataset']==d])
 save(label+'-detail',out)
 return out
def display(k,o,keys=None):
 print(k,len(o),next(iter(o.values()))['n'],'cases')
 if not keys:keys=list(o)
 print('mode   ends gain lost (fast lost) err  early +ext  mean tail   vs.full  vs.raw   used')
 for m in keys:
  if m in o:print(m,*(o[m][e] for e in ['ends','gain','new','end_loss_fast','errors','early','gave_time','mean_tail','singles','vs_ref','used']))
if __name__=='__main__':
 for label in sys.argv[1:]:
  k,*parts=label.split(':')
  out=analyze(k)
  if out:display(k,out[parts[0] if parts else 'all'],parts[1].split(',') if len(parts)>1 else None)
