"""Isolate the effect of a conservative, time-stamped gap. No change to Hex."""
from checks import byspeaker
from live import *
def boundary(x,model,gap):
    width=667*480; held=len(x)-3200
    start=0;cost=0;delay=0;text=[];probes=0;seams=0;alignment=0
    while start+width<=held:
        r=model.run(x[start:start+width],True)
        probes+=1
        cost+=r['ms'];delay=max(0,r['ms']-(held-start-width)/16.)
        words=r['words'];alignment+=int(r['alignErr'])
        if gap:
            # Pick the latest sizeable pause near the rollover. Keep >= 2 s open.
            choices=[]
            for i,(u,v) in enumerate(zip(words,words[1:])):
                m=.5*(u['end']+v['start'])
                if 12<=m<=width/16000-2 and round(v['start']-u['end'],3)>=.300:
                    choices.append((i+1,int(m*16000)))
            if not choices or r['alignErr']:break
            upto,cut=choices[-1]
        else:
            upto=sum(w['end']<=width/16000.-2 for w in words)
            if not upto:break
            cut=int(words[upto-1]['end']*16000)
        assert 0<cut<width
        text.extend(w['text'] for w in words[:upto])
        start+=cut;seams+=1
    tail=model.run(x[start:])
    text.append(tail['text'])
    return norm(' '.join(text)),dict(used=int(seams>0),splits=seams,attempts=probes,warning=alignment,
               compute=cost+tail['ms'],remaining=delay+tail['ms'],blocked=delay)
def case(x,truth,model,rng):
    actions=['full','roll','gap'];rng.shuffle(actions)
    out={}
    for arm in actions:
        if arm=='full':
            r=model.run(x)
            out[arm]=(norm(r['text']),dict(compute=r['ms'],remaining=r['ms']))
        else:out[arm]=boundary(x,model,arm=='gap')
    ref=out['full'][0]
    t=norm(truth) if truth is not None else ref
    d={}
    for arm,(words,m) in out.items():
        d[arm]={**m,'words':len(t),'edits':Levenshtein.distance(t,words),
          'diff':int(words!=ref),'same':int(words==ref),'last_diff':int(words[-1:]!=ref[-1:]),
          'distance':Levenshtein.distance(ref,words),'faster50':int(m['remaining']<=out['full'][1]['remaining']-50),
          'slower50':int(m['remaining']>=out['full'][1]['remaining']+50),
          'saved':out['full'][1]['remaining']-m['remaining'],
          'better':int(Levenshtein.distance(t,words)<Levenshtein.distance(t,ref)),
          'worse':int(Levenshtein.distance(t,words)>Levenshtein.distance(t,ref))}
    return d
def joined():
    rng=random.Random(7773);groups=byspeaker()
    for speaker in sorted(groups):
        a=groups[speaker][:]
        rng.shuffle(a)
        xs=[];captions=[];n=0
        for path,txt in a[5:]:
            x=read(path)
            if n+len(x)+4000>34*16000:continue
            if xs:xs.append(np.zeros(4000,'<f4'));n+=4000
            xs.append(x);captions.append(txt);n+=len(x)
            if n>=23*16000:break
        yield np.concatenate(xs),' '.join(captions)
def run():
    model=Model();rng=random.Random(9019)
    ps=[p for p in private() if sf.info(p).frames>=3200+667*480]
    data=collections.defaultdict(list)
    for _ in range(3):
        rng.shuffle(ps)
        for p in ps:data[p].append(case(read(p),None,model,rng))
    med=[]
    for trials in data.values():
        for arm in trials[0]:
            for k in ['edits','same','words','diff']:
                assert len({trial[arm][k] for trial in trials})==1
        med.append({arm:{k:statistics.median(trial[arm][k] for trial in trials) for k in v} for arm,v in trials[0].items()})
    ans={'personal':summary(med)}
    print('Gap study',len(med),ans['personal']['gap']['used'][1],ans['personal']['gap']['diff'][1],flush=True)
    (D/'boundary.json').write_text(json.dumps(ans,indent=2))
    ans['public']=summary([case(x,truth,model,rng) for x,truth in joined()])
    print('Gap public',ans['public']['n'],ans['public']['gap']['used'][1],ans['public']['gap']['edits'][1],flush=True)
    (D/'boundary.json').write_text(json.dumps(ans,indent=2))
    model.close()
if __name__=='__main__':run()
