"""Separate the accuracy signal of changing chunking from shortening actual audio."""
from stats import D, rows, variants, ed, change, save, total
from collections import defaultdict
def build():
 partitions=defaultdict(list);focus=[]
 for c in rows('public'):
  if c['dataset']=='LS other concat':continue
  v=variants(c);m=v['proof'];h=v['off'];n=v['full']
  if m['source']=='silent' or h['source']=='silent':group='silence'
  elif m['early'] and h['seals']>0:group='both'
  elif h['seals']>0:group='split'
  elif m['early']:group='early'
  elif m['source']=='draft':group='draft'
  else:group='rest'
  item=(h,m,n)
  partitions[group].append(item)
  if m['early'] and m['source']=='offline' and m['seals']==0:
   focus.append(item)
 def group_table(xs):
  c,d,f=map(list,zip(*xs))
  base=ed(c,'ref');cand=ed(d,'ref');ref=ed(f,'ref')
  return {'n':len(xs),'words':base['words'],'current':base,'guard':cand,'full':ref,'vs_current':change(d,c,'ref'),'vs_full':change(d,f,'ref'),'changed_from_whole':ed(d,'vs'),'critical_changes':sum(x['critical'] for x in d),'drafts':sum(x['source']=='draft' for x in d)}
 out={k:group_table(v) for k,v in partitions.items()}
 assert sum(v['n'] for v in out.values())==17492
 assert sum(v['words'] for v in out.values())==324003
 hold=group_table(focus)
 save('locations',{'partitions':out,'strict':hold})
 for k,v in list(out.items())+[('strict',hold)]:
  print(k,v['n'],'vs Hex',v['vs_current']['more_errors'],'vs Nano',v['vs_full']['more_errors'],'lost and restored final vs Nano',v['vs_full']['new_end'],v['vs_full']['saved_end'])
if __name__=='__main__':build()
