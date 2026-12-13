"""Public clipped speech has no key-up marker. Is the 200 ms estimate consequential?"""
from replay import *
from stats import rows,variants,ed,save,checks,total
def tiny():
 return [r for r in public_cases() if r['dataset']!='LS other concat' and r['seconds']<2.]
def analysis(pick):
 d=list(rows('short-at-end'));q={c['key'] for c in d}
 assert len(q)==len(d)==2126;checks(d)
 paired={c['key']:c for c in rows('public') if c['key'] in q}
 assert paired.keys()==q
 out={}
 for key,lo,hi in [('all',0,2),('tiny',0,.3),('short',.3,1),('second',1,2)]:
  matches=[c for c in d if lo<=c['sec']<hi]
  old=[variants(paired[c['key']]) for c in matches];new=[variants(c) for c in matches]
  assert all(a['full']['kept_ms']==b['full']['kept_ms'] for a,b in zip(old,new))
  v=dict(n=len(matches),changed_full=sum(a['full']['hyp']!=b['full']['hyp'] for a,b in zip(old,new)))
  for mode in ['full','off',pick]:
   x=[g[mode] for g in old];y=[g[mode] for g in new]
   v[mode]=dict(before=ed(x,'ref'),after=ed(y,'ref'),old_gated=sum(t['source']=='silent' for t in x),new_gated=sum(t['source']=='silent' for t in y),new_false=sum(a['source']!='silent' and b['source']=='silent' for a,b in zip(x,y)),now_heard=sum(a['source']=='silent' and b['source']!='silent' for a,b in zip(x,y)))
  print(key,len(matches),v['changed_full'],[(m,v[m]['old_gated'],v[m]['new_gated'],v[m]['before']['errors'],v[m]['after']['errors']) for m in ['full','off',pick]])
  out[key]=v
 save('release-offset-short',out)
if __name__=='__main__':
 build=sys.argv[1];pick=sys.argv[2]
 process('short-at-end',tiny(),['full','off',pick],pace='bulk',policy='fixed',offset=0,seed=11881,build=build)
 analysis(pick)
