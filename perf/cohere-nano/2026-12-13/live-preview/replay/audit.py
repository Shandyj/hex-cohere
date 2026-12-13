"""Reconcile the independent policy runs and ensure no per-record material appears in aggregates."""
import json
from pathlib import Path
D=Path(__file__).resolve().parent
def read(name):
    obj=json.loads((D/(name+'.json')).read_text())
    def numeric(d):
        if isinstance(d,dict):
            for x in d.values():numeric(x)
        elif isinstance(d,list):
            for x in d:numeric(x)
        else:assert isinstance(d,(float,int))
    numeric(obj);return obj
r=read('personal')['all']
g=read('gain')
assert r['n']==read('detector')['clips']==g['n']
assert r['overall']['words'][1]==g['full']['words'][1]
for k,j in [('match','match'),('enddiff','enddiff'),('edits','edits'),('empty','empty'),('dropped','skip')]:
    assert r['overall'][k][1]==g['web'][j][1]
for tag in ('1','3'):
    for suffix in ['all','trim','two']:
        p=r['hex_200_'+tag+'_'+suffix]
        assert p['calls'][1]==r['hex_200_'+tag+'_all']['calls'][1]
        assert p['cost'][1]==r['hex_200_'+tag+'_all']['cost'][1]
        assert 0<=p['before1s'][1]<=p['any'][1]<=r['n']
        assert p['revised'][1]<=p['revised_any'][1]<=p['any'][1]
b=read('boundary')
for k in ('personal','public'):
    a=read(k+'-long')
    assert a['n']==b[k]['n']
    assert a['score']['words'][1]==b[k]['roll']['words'][1]
    assert a['score']['alt'][1]==b[k]['roll']['edits'][1]
p=read('public')
assert p['normal']['full']['truth'][1]==p['quiet']['full']['truth'][1]
assert p['joined']['full']['truth'][1]==b['public']['gap']['words'][1]
f=read('fresh')
for arm in ('full','roll','gap'):
    for k in ('edits','words','used','faster50','same'):
        if k not in f['all'][arm]:continue
        assert f['all'][arm][k][1]==sum(f['gap'+str(d)][arm][k][1] for d in [0,100,500])
    if arm!='full':
        delta=f['all'][arm]['edits'][1]-f['all']['full']['edits'][1]
        assert abs(f[arm+'_delta_pp'][0]-100*delta/f['all'][arm]['words'][1])<=.000051
print('Aggregate results cross-checked. All numeric values, no stored transcripts.')
