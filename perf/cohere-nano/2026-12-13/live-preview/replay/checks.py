from live import *
def byspeaker():
    groups=collections.defaultdict(list)
    for uid,(path,truth) in sorted(libri().items()):
        groups[uid.split('-')[0]].append((path,truth))
    return groups

def verify_levels():
    # Independently check the live detector gate and minimum qualifying frame counts.
    ctr=collections.Counter()
    for f in private():
        x=read(f)
        chunks=x[:len(x)//480*480].reshape(-1,480)
        hist=collections.deque(maxlen=100)
        per=[]
        for block in chunks:
            level=float(np.sqrt(np.mean(block*block)))
            hist.append(level)
            per.append(level>max(.006,float(np.percentile(hist,10))*3))
        assert per==speech_flags(x)
        ctr['clips']+=1
        ctr['frames']+=len(per)
        ctr['voiced']+=sum(per)
        ctr['below_250ms_in_total']+=int(sum(per)<9)
        ctr['no_frames_above_threshold']+=int(sum(per)==0)
        for k in (2,4,8,16):
            ctr['below_250ms_gain_'+str(k)]+=int(sum(speech_flags(x*k))<9)
    print('detector',dict(ctr),flush=True)
    (D/'detector.json').write_text(json.dumps(ctr,indent=2))
def fixture_score(x,model,label,variants):
    truth=norm(label) if label is not None else None
    complete=model.run(x)
    ref=norm(complete['text'])
    out={'full':{'words':len(ref),'length':len(x)/16000,'empty':int(not ref),'cost':complete['ms']}}
    if truth is not None:out['full'].update(check(ref,truth),truth=len(truth))
    for name,gain in variants:
        alt,events=sim(x,model,False,gain)
        facts=check(alt,ref if truth is None else truth)
        out[name]=dict(**facts,same=int(alt==ref),cost=sum(k[1] for k in events),split=sum(k[3]=='split' for k in events),pause=sum(k[3]=='silence' for k in events),skip=sum(k[3]=='skip' for k in events),align=sum(k[5] for k in events),forced=int(any(k[3]=='split' for k in events)))
        if truth is not None:
            delta=facts['edits']-out['full']['edits']
            out[name].update(better=int(delta<0),worse=int(delta>0),delta=delta)
    return out
def check_gain(model):
    rows=[]
    for p in private():
        rows.append(fixture_score(read(p),model,None,[('web',1),('sense8',8),('sense16',16)]))
    (D/'gain.json').write_text(json.dumps(summary(rows),indent=2))
    print('Detector study finished',len(rows),flush=True)
def holdback(x,model,truth=None):
    # Isolate a word-boundary rollover with no VAD and no interim captions.
    # Match the live app's frame-rounded 20 s cap, and use a 2 s holdback.
    limit=667*480
    held=len(x)-3200
    assert held>=limit
    baseline=model.run(x)
    ref=norm(baseline['text'])
    sealed=[]; cut=0; elapsed=0.; blocked=0.; splits=0; alignment=0; unavailable=0
    while cut+limit<=held:
        start=cut
        r=model.run(x[start:start+limit],True)
        passed=[w for w in r['words'] if w['end']<=limit/16000.-2]
        if not passed:
            unavailable=1
            break
        alignment+=int(r['alignErr'])
        elapsed+=r['ms']
        blocked=max(0.,r['ms']-(held-start-limit)/16.)
        sealed+=norm(' '.join(w['text'] for w in passed))
        advance=int(passed[-1]['end']*16000)
        assert 0<advance<limit
        cut+=advance
        splits+=1
    final=model.run(x[cut:])
    candidate=sealed+norm(final['text'])
    target=ref if truth is None else norm(truth)
    plain=check(ref,target)
    alt=check(candidate,target)
    return {'timing':dict(full=baseline['ms'],suffix=final['ms'],total=elapsed+final['ms'],
                    extra_work=elapsed+final['ms']-baseline['ms'],blocked=blocked,
                    post=blocked+final['ms'],saved=baseline['ms']-(blocked+final['ms']),
                    alignment=alignment,abstained=unavailable,splits=splits,
                    shorter=int(baseline['ms']>blocked+final['ms']),seconds=len(x)/16000),
            'score':dict(words=len(target),base=plain['edits'],alt=alt['edits'],
                    different=int(ref!=candidate),same=int(ref==candidate),
                    delta=alt['edits']-plain['edits'],worse=int(alt['edits']>plain['edits']),
                    better=int(alt['edits']<plain['edits']),last_change=int(candidate[-1:]!=ref[-1:]))}

def long_personal(model):
    files=[p for p in private() if sf.info(p).frames>=667*480+3200]
    rng=random.Random(2902)
    rounds=collections.defaultdict(list)
    for _ in range(3):
        rng.shuffle(files)
        for p in files:
            rounds[p].append(holdback(read(p),model))
    rows=[]
    for trial in rounds.values():
        assert trial[0]['score']==trial[1]['score']==trial[2]['score']
        timed={k:statistics.median([row['timing'][k] for row in trial]) for k in trial[0]['timing']}
        rows.append(dict(score=trial[0]['score'],timing=timed))
    print('Long personal',len(rows),flush=True)
    (D/'personal-long.json').write_text(json.dumps(summary(rows),indent=2))

def check_public(model):
    rng=random.Random(7773)
    groups=byspeaker()
    source=[]; long=[]
    for speaker in sorted(groups):
        clips=groups[speaker][:]
        rng.shuffle(clips)
        source.extend(clips[:5])
        xs=[]; captions=[]; length=0
        for path,txt in clips[5:]:
            x=read(path)
            if len(x)+length+4000>34*16000:continue
            if xs:xs.append(np.zeros(4000,'<f4'));length+=4000
            xs.append(x);captions.append(txt);length+=len(x)
            if length>=23*16000:break
        assert 23*16000<=length<=34*16000
        long.append((np.concatenate(xs),' '.join(captions)))
    boundary=summary([holdback(x,model,truth) for x,truth in long])
    (D/'public-long.json').write_text(json.dumps(boundary,indent=2))
    print('Long labelled',boundary['n'],flush=True)
    out={}
    for label,dataset in [('normal',source),('quiet',source),('joined',long)]:
        rows=[]
        for path,truth in dataset:
            x=read(path) if isinstance(path,Path) else path
            if label=='quiet':x=x/16
            variants=[('web',1),('sense16',16)] if label=='quiet' else [('web',1)]
            rows.append(fixture_score(x,model,truth,variants))
        report=summary(rows)
        print(label,report['n'],report['full']['truth'][1],report['full']['edits'][1],report['web']['edits'][1],flush=True)
        out[label]=report
        (D/'public.json').write_text(json.dumps(out,indent=2))
if __name__=='__main__':
    if 'flags' in sys.argv:verify_levels()
    if 'personal' in sys.argv or 'public' in sys.argv:
        model=Model()
        if 'personal' in sys.argv:long_personal(model);check_gain(model)
        if 'public' in sys.argv:check_public(model)
        model.close()
