from probabilities import *
from stats import *
# Public-only replay. Limit intervention to a guard-triggered final full decode.
def examine(engine,probe,label,items):
 input={t['key']:t for t in items};cs=list(rows(label));out=[]
 for c in cs:
  v=variants(c);pick=v['proof']
  if not pick['quiet_extend'] or pick['source']!='offline' or pick['seals']:continue
  k=c['key'];f=input[k];x,at=prepare(f,200,'actual')
  t=norm(f['truth']);r=norm(v['off']['hyp'])
  data={'key':k,'group':c['dataset'],'current':metrics(t,r),'max':metrics(t,norm(pick['hyp'])),'paths':{}}
  for ms in [360,400,500]:
   end=at+ms*16
   p=probe.run(x[at-1536:end])
   q=probe.run(x[end-16*240:end])
   measured=engine.run(x[:end],at,'bulk','fixed',['full'])[0]
   z=norm(measured['text'])
   data['paths'][str(ms)]=dict(p=p,q=q,err=metrics(t,z))
  out.append(data)
  if len(out)%100==0:print(utc(),label,len(out),flush=True)
 (D/'analysis'/('sweep-'+label+'.json')).write_text(json.dumps(out))
 print(utc(),label,len(cs),len(out),flush=True)
def evaluate(name):
 a=json.load(open('analysis/sweep-'+name+'.json'))
 if not a:return
 def value(r):return (sum(total(x) for x in r),sum(x[4] for x in r))
 def decision(q,policy):
  p=q['p']
  return [True,max(p[-3:])<.4,max(p[-4:])<.4,max(q['q'][-3:])<.4,not any(min(u,v)>=.4 for u,v in list(zip(p,p[1:]))[-3:]),max(p[-3:])<.2 and max(q['q'][-3:])<.2][policy]
 print(name,len(a),'cur/max',value([c['current'] for c in a]),value([c['max'] for c in a]))
 for ms in ['360','400','500']:
  def measure(j):
   early=[decision(c['paths'][ms],j) for c in a]
   r=[c['paths'][ms]['err'] if e else c['max'] for e,c in zip(early,a)]
   return '/'.join(map(str,(sum(early),*value(r),sum(x[4]>c['max'][4] for x,c in zip(r,a)))))
  print(ms,*(measure(j) for j in range(6)))
if __name__=='__main__':
 if sys.argv[1]=='run':
  b=Bench('bench9');p=Scorer()
  try:
   examine(b,p,'recontrol',pause_cases())
   examine(b,p,'endings',cases('natural'))
   examine(b,p,'restarts',cases('late'))
  finally:b.close();p.close()
 else:
  for k in ('recontrol','endings','restarts'):evaluate(k)
