"""Check whether word differences on labeled recordings survive real-time playback.
Only the natural LibriSpeech sets are eligible. This is a selected subset.
"""
import argparse
from key import Bench, D, corpus, data, compare, json, os, random
def edits(row,ref):
 return sum(row[ref][1:4])
def main():
 assert os.environ.get('HEX_REPLAY_OFFGRID')=='1'
 assert os.environ.get('HEX_REPLAY_PACKET_MS','20')=='20'
 inputs=[('clean3','clean'), ('other3','difficult')]
 groups={}
 bench=Bench('key3')
 try:
  for label,split in inputs:
   config=json.loads((D/'results'/(label+'.json')).read_text())
   assert config['corpus']==split and config['build']=='key3' and config['policy']=='actual48' and config['pace']=='bulk'
   cases=corpus(split,config['seed'])
   rows=[json.loads(z) for z in (D/'results'/(label+'.ndjson')).read_text().splitlines()]
   assert len(cases)==len(rows)==len({r['k'] for r in rows})
   changed=[z for z in rows if edits(z['rows']['key'],'proof')>0]
   totals=dict(examined=len(changed),still_different=0,bulk_delta=0,live_delta=0,used=0,edit_counts_repeated=0,altered_final=0)
   for j,old in enumerate(changed):
    c=cases[old['k']]
    assert c['key']==old['k'] and not c['private']
    x,at=data(c,argparse.Namespace(**config))
    modes=['proof','key'] if j%2 else ['key','proof']
    results=compare(bench.run(x,at,'live','actual48',modes),c)['rows']
    k,g=results['key'],results['proof']
    totals['still_different']+=int(edits(k,'proof')>0)
    totals['altered_final']+=k['proof'][4]
    totals['used']+=int(k['overlap'])
    totals['bulk_delta']+=edits(old['rows']['key'],'truth')-edits(old['rows']['proof'],'truth')
    totals['live_delta']+=edits(k,'truth')-edits(g,'truth')
    totals['edit_counts_repeated']+=int(all(results[m]['truth']==old['rows'][m]['truth'] for m in modes))
    print(label,j+1,'of',len(changed),flush=True)
   groups[label]=totals
 finally:
  bench.close()
 (D/'analysis/confirm.json').write_text(json.dumps(groups,indent=2))
 print(groups)
if __name__=='__main__':main()
