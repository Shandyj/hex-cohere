"""Rebuild the tested corpus from locally downloaded public corpora.

No network is used. The shipped index contains identifiers and reference
checksums. Read transcripts from the licensed copies of the source datasets.
"""
import csv,io,json,hashlib
from pathlib import Path
import numpy as np,soundfile as sf,soxr,pyarrow.parquet as pq
from collections import defaultdict
ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'data'
def decode(data):
 x,s=sf.read(io.BytesIO(data),dtype='float32')
 if x.ndim==2:x=x.mean(axis=1)
 if s!=16000:x=soxr.resample(x,s,16000)
 return x.astype('<f4')
def record(row,identity,label):
 assert row['id']==identity,(row['dataset'],row['source_index'])
 expected=row.pop('sha256_reference')
 assert hashlib.sha256(label.encode()).hexdigest()==expected,(row['dataset'],row['source_index'])
 row['reference']=label
 row['key']=int(row['key'])
def prepare():
 rows=list(csv.DictReader((ROOT/'public-index.csv').open()))
 targets=defaultdict(dict)
 for row in rows:targets[row['dataset']][int(row['source_index'])]=row
 for group in ['dev-clean','test-clean','test-other']:
  root=DATA/'LibriSpeech'/group
  labels={}
  for p in root.rglob('*.trans.txt'):
   for line in p.read_text().splitlines():
    uid,text=line.split(' ',1);labels[uid]=text
  for row in targets['LS '+group].values():
   uid=row['id'];record(row,uid,labels[uid])
  if group=='test-other':
   for row in targets['LS other concat'].values():record(row,row['id'],' '.join(labels[uid] for uid in row['id'].split('+')))
 for split,name in [('ami','AMI-IHM'),('gigaspeech','GigaSpeech'),('en_us','FLEURS en_us'),('voxpopuli','VoxPopuli en'),('earnings22','Earnings-22')]:
  group=targets[name];offset=0;used=0
  for path in sorted((DATA/split).glob('test-*.parquet')):
   f=pq.ParquetFile(path)
   for i in range(f.num_row_groups):
    end=offset+f.metadata.row_group(i).num_rows
    need=[r for r in group if offset<=r<end]
    if need:
     table=f.read_row_group(i,use_threads=False)
     for j in need:
      source={field:table[field][j-offset].as_py() for field in table.column_names}
      row=group[j]
      uid=Path(source['path']).name if 'raw_transcription' in source else source['id']
      record(row,uid,source.get('raw_transcription',source.get('text')))
      pcm=decode(source['audio']['bytes'])
      assert len(pcm)==round(float(row['seconds'])*16000) and np.isfinite(pcm).all()
      pcm.tofile(DATA/(str(row['key'])+'.pcm'));used+=1
     del table
    offset=end
  assert used==len(group),(name,used,len(group))
  print(name,used)
 assert len(rows)==17692 and all('reference' in r for r in rows)
 (ROOT/'refs.json').write_text(json.dumps(rows))
if __name__=='__main__':prepare()
