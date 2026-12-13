# Pessimistic, intentionally releasing during the pause preceding another word.
# Recovery for sound that begins after the release is not a product guarantee.
from scenarios import *
if __name__=='__main__':
 a=cases('late');origin=[c for c in a if c['features']['delay']==0]
 g=[]
 for i,c in enumerate(origin):
  old=c['key']
  for t in (40,100,150):
   # Same samples and human reference. Simulate an earlier release.
   g.append(dict(c,key='post-'+old+'-'+str(t),at=c['at']-16*t,seconds=c['seconds']-t/1000.,dataset='post',features=dict(c['features'],delay=-t)))
 assert len(g)==504
 process(sys.argv[1],g,sys.argv[3].split(','),'bulk','actual',build=sys.argv[2])
