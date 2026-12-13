import json
from pathlib import Path
d=Path(__file__).resolve().parent
def load(name):
    return json.loads((d/(name+'.json')).read_text())
def show():
    group=load('personal')
    r=group['all']
    print('Total',r['n'],{k:v[1] for k,v in r['overall'].items()})
    print('cost total normalized relative to full native pass',r['overall']['full_ms'])
    for key in ['200_1_all','hex_200_1_all','hex_200_1_trim','hex_200_1_two','hex_200_3_all','hex_200_3_trim','hex_200_3_two','hex_200_999_all']:
        m=r[key]
        full=r['overall']['full_ms'][1]; words=r['overall']['words'][1]
        print(key,[m.get(j,[0,0,0])[2] for j in ['first','correct_first']],round(m['cost'][1]/full+1,2),round(m['matched'][1]*100/words,2),{j:v[1] for j,v in m.items() if j not in ['first','correct_first','cost','events','overrun']})
    for k in ['under10','over10']:
        if k in group:
            print(k,group[k]['n'],'show 300ms all words vs two vs every 900ms two, early display and revisions',[[group[k][key]['before1s'][1],group[k][key]['revised_any'][1]] for key in ['hex_200_1_all','hex_200_1_two','hex_200_3_two']])
    for offset in [40,200,400]:
        print('release',offset,[(r[f'hex_{offset}_{style}']['exact'][1],r[f'hex_{offset}_{style}']['before1s'][1],r[f'hex_{offset}_{style}']['revised_any'][1]) for style in ['1_all','1_two','3_two']])
    for name in ['personal-long','public-long','gain','public']:
        if (d/(name+'.json')).exists():
            raw=load(name)
            for label,rv in (raw.items() if name=='public' else [(name,raw)]):
                print(label,rv['n'])
                for key,m in rv.items():
                    if key=='n':continue
                    print(key,{j:(v[2] if key=='timing' and j in ['full','suffix','total','extra_work','post','saved','seconds'] else v[1]) for j,v in m.items()})
if __name__=='__main__':show()
