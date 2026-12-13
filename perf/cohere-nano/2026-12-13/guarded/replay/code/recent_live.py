"""Confirm the new timing idea at real speed on the 40 most recent personal dictations."""
from overlap import *
from analytics import timing_draws
def run(build):
 group=private_cases()[-40:]
 assert len(group)==40
 rng=random.Random(71219);rng.shuffle(group)
 events=D/'results/overlap-recent.jsonl'
 done={v['key'] for v in rows('overlap-recent')} if events.exists() else set()
 print(utc(),'double real-time seconds',round(2*sum(c['seconds'] for c in group if c['key'] not in done)),flush=True)
 b=Bench(build)
 try:
  with events.open('a') as f:
   for j,c in enumerate(group):
    modes=['proof','proofKey'];rng.shuffle(modes)
    if c['key'] in done:continue
    assert c['private'];x,at=prepare(c,200,'actual48')
    assert at+3200==round(c['seconds']*16000)
    began=time.time()
    # Raw reference as in the main comparison. The same-rate full pass is for
    # agreement alone and runs after the two timed trials to save wall time.
    raw=b.run(x[:at+3200],at,'bulk','fixed',['full'])[0];raw['mode']='raw'
    tested=b.run(x,at,'live','actual48',modes)
    full=b.run(x,at,'bulk','actual48',['full'])[0]
    vs=paired(c,tested+[full,raw])
    event=dict(key=c['key'],dataset='local',sec=c['seconds'],at=at,pace='live-pair',policy='actual48',build=build,ut=began,wall=time.time()-began,rows=vs)
    checks([event],True)
    print(json.dumps(event,separators=(',',':')),file=f,flush=True)
    if j%4==0 or j==len(group)-1: print(utc(),j+1,'of',len(group),'complete',flush=True)
 finally:b.close()
def analyze():
 cs=list(rows('overlap-recent'));checks(cs,True);assert len(cs)==40
 baseline={c['key']:variants(c) for c in rows('local-live')}
 scored=[variants(c) for c in cs];p=[v['proof'] for v in scored];u=[v['proofKey'] for v in scored]
 assert all(z['tail_ms']==x['tail_ms'] and z['early']==x['early'] and (not z['overlap'] or z['early']) for x,z in zip(p,u))
 a=[x['wait_ms'] for x in p];b=[x['wait_ms'] for x in u]
 words=ed(u,'guard');m=stats(cs,['proof','proofKey'])['modes']
 data=dict(n=len(a),modes=m,wait_saved=pair(a,b),quantile_effect=timing_draws(a,b),changed=words,starts=sum(int(z['launched']) for z in u),accepted=sum(int(z['overlap']) for z in u),number_or_negation=sum(z['guard_critical'] for z in u),mismatched_guard_against_main=sum(baseline[c['key']]['proof']['raw']!=variants(c)['proof']['raw'] for c in cs))
 save('recent-timing',data)
 print(utc(),len(a),[(j,round(v['wait_ms']['p50']),round(v['wait_ms']['p90']),v['n150'],v['n200'],v['raw']['same']) for j,v in m.items()],data['wait_saved'],data['quantile_effect'],data['changed'],data['mismatched_guard_against_main'])
if __name__=='__main__':
 run(sys.argv[1]);analyze()
