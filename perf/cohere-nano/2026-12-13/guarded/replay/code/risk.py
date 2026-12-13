"""Reconcile word and ending changes with the human references. Export counts only."""
from analytics import *
from collections import Counter
import re,unicodedata
from replay import norm,loop_test,critical
def count_deltas(cs,ref,modes):
 # Each element contains per-recording counts. For primary studies, normalize each public text once.
 groups=collections.defaultdict(lambda:collections.defaultdict(Counter))
 for c in cs:
  r=variants(c);a=r['off'];u=r['full'];truth=norm(ref[c['key']]['reference'])
  assert len(truth)==u['ref'][0]
  tn=critical(truth);loop=loop_test(truth)
  hist={}
  for m in modes:
   y=r[m];t=y['hyp'];w=hist.get(t)
   if w is None:w=hist[t]=norm(t)
   assert len(w)==y['n']
   y['extra_loop']=bool(y['loop'] and not loop)
   y['critical_error']=critical(w)!=tn
   y['long_insertion']=y['ref'][3]>=5
   y['extra_on_empty']=not truth and bool(w)
  for m in modes:
   y=r[m];keys=['main',c['dataset']]
   if y['early']:keys.append(m+' early')
   if y['source']=='draft':keys.append(m+' draft')
   if a['seals']:keys.append('old_chunk')
   if c['sec']>35:keys.append('over35')
   if 3<=c['sec']<=35:keys.append('3to35s')
   if c['dataset']=='LS other concat':keys=[c['dataset']]
   z=Counter(gated=int(y['source']=='silent'),gate_excess=total(y['ref'])-total(u['ref']) if y['source']=='silent' else 0,gate_under_second=int(y['source']=='silent' and c['sec']<1),gate_under_two=int(y['source']=='silent' and c['sec']<2),n=1,words=len(truth),edits=total(y['ref']),off_edits=total(a['ref']),single_edits=total(u['ref']),new_end=int(y['ref'][4]>a['ref'][4]),saved_end=int(y['ref'][4]<a['ref'][4]),new_first=int(y['ref'][5]>a['ref'][5]),saved_first=int(y['ref'][5]<a['ref'][5]),new_end_full=int(y['ref'][4]>u['ref'][4]),saved_end_full=int(y['ref'][4]<u['ref'][4]),recovered_empty=int(not a['n'] and y['n']>0 and len(truth)>0),new_empty=int(a['n']>0 and not y['n'] and len(truth)>0),worse_by_three=int(total(y['ref'])-total(a['ref'])>=3),better_by_three=int(total(a['ref'])-total(y['ref'])>=3),same_as_full=int(total(y['vs'])==0))
   for fld in ('extra_loop','critical_error','long_insertion','extra_on_empty'):
    z[fld]=int(y[fld]);z['new_'+fld]=int(y[fld] and not a[fld]);z['saved_'+fld]=int(a[fld] and not y[fld])
   for k in keys:groups[k][m].update(z)
 return groups
def compare(label='public'):
 cs=read(label);ref={c['key']:c for c in json.load((D/'refs.json').open())}
 assert set(ref)=={c['key'] for c in cs}
 modes=[m for m in ['full','off','now','A','B','C','Cpad','proof','proof18','proof380'] if m in variants(cs[0])]
 results=count_deltas(cs,ref,modes)
 save(label+'-risk',results)
 for m,o in results['main'].items():
  print(m,*(o[k] for k in ['edits','new_end','saved_end','new_first','saved_first','extra_loop','long_insertion','critical_error','new_empty']))
if __name__=='__main__': compare()
