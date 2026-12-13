"""Aggregated speed, agreement and accuracy. Only public sources have human references."""
import collections,statistics,sys,csv,json,math
from pathlib import Path
import numpy as np
from look import rows,total,D
M=['full','off','now','A','B','C','Cpad']
def variants(c):return {r['mode']:r for r in c['rows']}
def roundf(x):return round(float(x),5)
def quant(v,a):return roundf(np.percentile(v,a))
def q(v):
 return dict(mean=roundf(np.mean(v)),p10=quant(v,10),p25=quant(v,25),p50=quant(v,50),p75=quant(v,75),p90=quant(v,90),p95=quant(v,95),p99=quant(v,99),maximum=roundf(max(v)),total=roundf(np.sum(v)))
def pair(base,faster,N=10000):
 x=np.array(base)-np.array(faster);g=np.random.default_rng(18202)
 if len(x)>1000 or (x==0).all():v=[0.,0.]
 else:
  draws=x[g.integers(0,len(x),size=(N,len(x)))].mean(1);v=[quant(draws,a) for a in [2.5,97.5]]
 return dict(mean=roundf(x.mean()),median=quant(x,50),faster_20=int((x>=20).sum()),faster_50=int((x>=50).sum()),faster_100=int((x>=100).sum()),slower_20=int((x<=-20).sum()),slower_50=int((x<=-50).sum()),ci=v)
def ed(obj,ref='vs'):
 d=np.array([r[ref] for r in obj],dtype=int)
 e=d[:,1:4].sum(axis=1);n,s,delete,insert,last,first=map(int,d.sum(axis=0))
 return dict(n=len(d),words=n,errors=int(e.sum()),replacements=s,deletions=delete,insertions=insert,rate=roundf(100*e.sum()/n) if n else None,changed=int((e>0).sum()),same=int((e==0).sum()),last=last,first=first)
def change(obj,base,ref):
 a=np.array([r[ref] for r in obj]);b=np.array([r[ref] for r in base]);assert (a[:,0]==b[:,0]).all()
 e=(a[:,1:4]-b[:,1:4]).sum(axis=1);d=a[:,4:6]-b[:,4:6]
 return dict(new_end=int((d[:,0]>0).sum()),saved_end=int((d[:,0]<0).sum()),new_first=int((d[:,1]>0).sum()),saved_first=int((d[:,1]<0).sum()),improved=int((e<0).sum()),worse=int((e>0).sum()),more_errors=int(e.sum()),net_pp=roundf(100*e.sum()/a[:,0].sum()) if a[:,0].sum() else None)
def stats(cases,modes=None):
 if not cases:return {}
 groups=[variants(c) for c in cases]
 if modes is None:
  union=set.intersection(*[set(g) for g in groups]);modes=[m for m in M if m in union]+sorted(union-set(M))
 data={'n':len(cases),'seconds':roundf(sum(c['sec'] for c in cases)),'modes':{}}
 for mode in modes:
  obj=[g[mode] for g in groups]
  fields=['wait_ms','model_ms','tail_ms','tail_wait','decode_wait','gate_ms','scan_ms','asr_calls','decoded_ms']
  v={k:q([r[k] for r in obj]) for k in fields}
  v['audio_wait']=q([r['wait_ms']-r['tail_wait']+r['tail_ms'] for r in obj])
  v.update({k:int(sum(r.get(k,0) for r in obj)) for k in ['early','overlap','quiet_extend','drafts','vetoes','checked','cut','rejected','silent_gate','verbatim','critical','punct','verbatim_raw','critical_raw','punct_raw','verbatim_current','critical_current','punct_current','loop','seals','hit']})
  v.update(double=sum(r['drafts']>0 and r['seals']>0 for r in obj),edited_caps=sum(r['caps'][1]>0 for r in obj if 'caps' in r),empty=sum(r['n']==0 for r in obj),paths=dict(collections.Counter(r['source'] for r in obj)),n150=sum(r['wait_ms']<150 for r in obj),n200=sum(r['wait_ms']<200 for r in obj),n250=sum(r['wait_ms']<250 for r in obj))
  for base in ['off','full','now']:
   if base not in groups[0]:continue
   b=[g[base] for g in groups]
   if len(obj)<=1000:
    v[base+'_paired']=pair([r['wait_ms'] for r in b],[r['wait_ms'] for r in obj])
    v[base+'_paid']=pair([r['model_ms'] for r in b],[r['model_ms'] for r in obj])
   if 'ref' in obj[0]:
    v[base+'_accuracy']=change(obj,b,'ref')
  for k in ('ref','vs','post','raw','off','now'):
   if all(k in r for r in obj):v[k]=ed(obj,k)
  data['modes'][mode]=v
 return data
def group_id(item,ref):
 k=item['dataset'];a=ref.get(item['key'],{})
 s=a.get('id','')
 if k.startswith('LS ') and s:g=s.split('-')[0]
 elif k=='AMI-IHM':g=s.split('_')[3]
 elif k=='GigaSpeech':g=s.partition('_S')[0]
 elif k=='Earnings-22':g=s.partition('/')[0]
 elif k=='VoxPopuli en':g=s[:8]
 elif k in ['natural','late','post','tap']:g=item['features']['word']
 else:g=item['key']
 return k,g
def bootstrap(cases,ref,modes,field='ref',cluster=True,N=5000):
 """Paired, stratified ratio of sums. Each sampled group carries all modes."""
 strata=collections.defaultdict(dict)
 for c in cases:
  vals=variants(c);which,label=group_id(c,ref) if cluster else (c['dataset'],c['key'])
  n=vals['full'][field][0]
  z=[n]+[total(vals[m][field]) for m in modes]
  if label in strata[which]:strata[which][label]+=z
  else:strata[which][label]=np.array(z,dtype=np.int64)
 v=np.zeros((N,1+len(modes)),dtype=np.float64);rng=np.random.default_rng(841193)
 for k,groups in sorted(strata.items()):
  a=np.array(list(groups.values()),dtype=np.int64)
  if ((a[:,1:]==a[:,1:2]).all() and not np.any(a[:,0])):continue
  for offset in range(0,N,160):
   size=min(160,N-offset)
   ids=rng.integers(0,len(groups),(size,len(groups)))
   v[offset:offset+size]+=a[ids].sum(axis=1)
 f=v[:,0]>0;z=v[f,1:]/v[f,0,None]*100
 if not len(z):return {}
 out=dict(clusters=sum(map(len,strata.values())),n=N)
 for i,m in enumerate(modes):
  out[m]={}
  for b in ('off','full','now'):
   if b in modes:
    ds=z[:,i]-z[:,modes.index(b)]
    out[m][b]=[quant(ds,2.5),quant(ds,97.5)]
  out[m]['rate']=[quant(z[:,i],2.5),quant(z[:,i],97.5)]
 return out
def checks(cases,private=False):
 assert len(cases)==len(set(c['key'] for c in cases))
 for c in cases:
  z=variants(c);assert len(z)==len(c['rows'])
  assert all(r['asr_calls']>=0 and r['wait_ms']>=0 and r['model_ms']>=0 and r['tail_ms']<=600 for r in c['rows'])
  if private:
   assert all('hyp' not in r and 'text' not in r for r in c['rows'])
   assert all(not isinstance(v,str) or k in ('mode','source') for r in c['rows'] for k,v in r.items())
  assert z['full']['asr_calls']==1 and z['full']['source']=='offline'
  if c['policy']=='fixed':
   for k in M:
    if k in z:assert abs(z[k]['kept_ms']-c['sec']*1000)<0.11 or c['sec']<0.3
def save(label,s):
 location=D/'analysis';location.mkdir(exist_ok=True)
 (location/(label+'.json')).write_text(json.dumps(s,indent=2))
def main(label):
 cases=list(rows(label));checks(cases,cases[0]['dataset']=='local');s=stats(cases);save(label,s)
 print(label,s['n'],round(s['seconds'],2),'median / p90 / mean wait | work / calls | hits | errors, changes from full | reference errors | lost / gain, crit, punct, exact')
 for k,t in s['modes'].items():
  print(k,*[round(t['wait_ms'][q],1) for q in ['p50','p90','mean']],round(t['model_ms']['mean'],1),int(t['asr_calls']['total']),t['paths'].get('draft',0),t['vs']['errors'],t['vs']['changed'],t.get('ref',{}).get('errors'),t['off_accuracy']['new_end'],t['off_accuracy']['saved_end'],t['critical'],t['punct'],t['verbatim'])
if __name__=='__main__':
 for label in sys.argv[1:]:main(label)
