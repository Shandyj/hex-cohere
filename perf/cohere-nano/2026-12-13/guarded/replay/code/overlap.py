"""Explore starting a provisional request when the key comes up.
Private comparisons are numeric only. No text leaves the scoring function."""
from replay import *
import replay
from stats import variants,checks,save,stats,q,pair,ed,rows,total,change
from analytics import timing_draws
ARMS=['proofKey','proofKeyPad','proofKey40Pad']
original=replay.score
def paired(case,rr):
 v={r['mode']:r['text'] for r in rr};z=norm(v['proof'])
 for r in rr:
  w=norm(r['text']);r['guard']=metrics(z,w)
  r['guard_critical']=int(critical(w)!=critical(z))
  r['guard_exact']=int(r['text']==v['proof'])
  r['guard_punct']=int(punct(r['text'])!=punct(v['proof']))
 return original(case,rr)
def compare(label,private=False):
 cs=list(rows(label));checks(cs,private)
 doc=stats(cs)
 groups=[variants(c) for c in cs]
 control=[g['proof'] for g in groups]
 for k in ARMS:
  test=[g[k] for g in groups]
  selected=doc['modes'][k]
  for t,b in zip(test,control):
   assert t['kept_ms']==b['kept_ms'] and t['early']==b['early']
   if t['overlap']:
    assert t['early'] and t['launched'] and t['tail_ms']==80 and t['seals']==0 and t['drafts']==0
    assert t['prefix']>0 and t['prefix']<=t['kept_ms']*16
  selected['mismatch_wo_reuse']=sum(not t['overlap'] and total(t['guard'])>0 for t in test)
  selected['guard']=ed(test,'guard')
  selected['guard_ref']=change(test,control,'ref')
  selected['guard_critical']=sum(t['guard_critical'] for t in test)
  selected['guard_punct']=sum(t['guard_punct'] for t in test)
  selected['guard_exact']=sum(t['guard_exact'] for t in test)
  selected['starts']=sum(t['launched'] for t in test)
  selected['wasted']=selected['starts']-selected['overlap']
  v=[t['key_ms']-t['prefix']/16 for t in test if t['launched']]
  if v:selected['shortfall_ms']=q(v)
  if cs[0]['pace']!='bulk':
   a=[t['wait_ms'] for t in control];b=[t['wait_ms'] for t in test]
   selected['saved_vs_guard']=pair(a,b)
   selected['drop_vs_guard']=timing_draws(a,b)
   for group,include in [('reused',lambda t:t['overlap']),('rejected',lambda t:t['launched'] and not t['overlap']),('never',lambda t:not t['launched'])]:
    ids=[i for i,t in enumerate(test) if include(t)]
    if ids:selected[group]=dict(n=len(ids),before=q([a[i] for i in ids]),after=q([b[i] for i in ids]),diff=pair([a[i] for i in ids],[b[i] for i in ids]))
  print(label,k,'starts/reuse',selected['starts'],selected['overlap'],'changes/critical',selected['guard']['changed'],selected['guard_critical'],'unexplained',selected['mismatch_wo_reuse'],'added human or machine edits',selected['guard_ref']['more_errors'],'median',round(selected['wait_ms']['p50'],1) if cs[0]['pace']!='bulk' else 'accelerated')
 save(label,doc)
 return doc
def main(arg,build):
 replay.score=paired
 if arg=='local':
  process('overlap-focus',private_cases(),['full','off','proof5','proof18','proof','proof380',*ARMS],pace='focused',policy='actual48',seed=488591,build=build)
  compare('overlap-focus',True)
 elif arg=='public':
  # At fixed 16 kHz all other cases fail the word-independent release check
  # and cannot return a provisional result. Keep those out of the WER subset.
  chosen={c['key'] for c in rows('public') if c['dataset']!='LS other concat' and variants(c)['proof']['early']}
  sub=[c for c in public_cases() if c['key'] in chosen]
  print('Eligible cases from full run',len(sub),flush=True)
  process('overlap-public',sub,['full','proof',*ARMS],pace='bulk',policy='fixed',seed=771036,build=build)
  doc=compare('overlap-public')
  saved={c['key']:variants(c) for c in rows('public') if c['key'] in chosen}
  assert len(saved)==len(sub)==doc['n']
  for c in rows('overlap-public'):
   for name in ['full','proof']:
    t=saved[c['key']][name];new=variants(c)[name]
    assert t['hyp']==new['hyp'] and t['kept_ms']==new['kept_ms']
 elif arg=='controls':
  process('overlap-controls',pause_cases(),['full','off','proof',*ARMS],pace='bulk',policy='actual48',seed=32485,build=build)
  compare('overlap-controls')
 else:raise ValueError('Unknown scenario')
if __name__=='__main__':main(sys.argv[1],sys.argv[2])
