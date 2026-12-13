"""Separate changes to numbers from changes to negatives. Never save private text."""
from key import Bench,D,json,sys,os,critical,norm,private_cases,prepare,audio,collections
def cues(w):
 a=critical(norm(w))
 return ([item for item in a if any(c.isdigit()for c in item)],
         [item for item in a if not any(c.isdigit()for c in item)])
def main():
 labels=sys.argv[1:]
 assert labels and os.environ.get('HEX_REPLAY_OFFGRID')=='1'
 groups={}
 cases=private_cases()
 bench=Bench('key3')
 try:
  for l in labels:
   conf=json.loads((D/'results'/(l+'.json')).read_text())
   assert conf['build']=='key3' and conf['corpus']=='local' and conf['pace']=='focused' and conf.get('packet_ms',20)==20
   os.environ['HEX_REPLAY_PACKET_MS']=str(conf.get('packet_ms',20))
   rows=[json.loads(z)for z in (D/'results'/(l+'.ndjson')).read_text().splitlines()]
   assert len(cases)==len(rows)
   pending=[z for z in rows if z['rows']['key']['proof_critical']]
   if not pending:continue
   totals=collections.Counter(checked=len(pending))
   for z in pending:
    c=cases[z['k']]
    assert c['private'] and c['key']==z['k']
    x,at=prepare(c,conf['offset'],conf['policy'])
    assert abs(z['rows']['raw']['kept_ms']-len(audio(c))/16)<.1
    original=audio(c)
    full=cues(bench.run(original,len(original),'bulk','fixed',['full'])[0].pop('text'))
    pair=bench.run(x,at,'focused',conf['policy'],['proof','key'])
    guard,new=[cues(item.pop('text')) for item in pair]
    totals['used']+=int(pair[1]['overlap'])
    totals['repeated']+=int(guard!=new)
    for i,kind in enumerate(['numbers','negatives']):
     if guard[i]!=new[i]:
      totals[kind]+=1
      totals[kind+'_guard_agreed']+=int(guard[i]==full[i])
      totals[kind+'_new_agreed']+=int(new[i]==full[i])
   groups[l]=dict(totals)
 finally:
  bench.close()
 print(json.dumps(groups))
if __name__=='__main__':main()
