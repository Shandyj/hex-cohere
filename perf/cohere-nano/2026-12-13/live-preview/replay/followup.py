"""Unseen material for the word-split follow-up. No overlap with calibration excerpts."""
from boundary import *
def fresh():
    groups=byspeaker()
    rng=random.Random(7773)
    all_cases=[]
    seen=set()
    for i,speaker in enumerate(sorted(groups)):
        a=groups[speaker][:]
        rng.shuffle(a)
        seen.update(p for p,t in a[:5])
        pool=a[5:]
        for j,interval in enumerate([250,0,100,500]):
            # Same initial selection as the earlier 40 passages. Remove it.
            out=[];captions=[];n=0
            for p,txt in pool:
                samples=sf.info(p).frames
                if n+samples+16*interval>34*16000:
                    continue
                if out:n+=16*interval
                out.append(p);captions.append(txt);n+=samples
                if n>=23*16000:break
            assert 23*16000<=n<=34*16000
            assert not seen.intersection(out)
            seen.update(out)
            pool=[pair for pair in pool if pair[0] not in seen]
            if j:all_cases.append((i,interval,out,' '.join(captions)))
    return all_cases

def run_extra():
    cases=fresh()
    print('Reserved',len(cases),'passages',flush=True)
    rng=random.Random(468);rng.shuffle(cases)
    model=Model();rows=[];speakers=[];gaps=[]
    for j,(i,interval,ps,truth) in enumerate(cases):
        bits=[]
        for p in ps:
            if bits and interval:bits.append(np.zeros(16*interval,'<f4'))
            bits.append(read(p))
        x=np.concatenate(bits)
        rows.append(case(x,truth,model,rng));speakers.append(i);gaps.append(interval)
        if (j+1)%40==0:print('Completed',j+1,flush=True)
    model.close()
    ans={'all':summary(rows)}
    for delay in [0,100,500]:
        ans['gap'+str(delay)]=summary([r for r,g in zip(rows,gaps) if g==delay])
    rng=np.random.default_rng(72139)
    draw=rng.integers(0,40,size=(10000,40))
    def totals(arm,k):
        return np.bincount(speakers,weights=[r[arm][k] for r in rows],minlength=40)
    total=totals('full','words')
    for arm in ['roll','gap']:
        delta=totals(arm,'edits')-totals('full','edits')
        pct=100*delta[draw].sum(axis=1)/total[draw].sum(axis=1)
        ans[arm+'_delta_pp']=[round(float(v),4) for v in [100*delta.sum()/total.sum(),*np.percentile(pct,[2.5,97.5])]]
    print('errors',[(arm,ans['all'][arm]['edits'][1]) for arm in ('full','roll','gap')])
    print('gap difference and speaker resample range',ans['gap_delta_pp'])
    (D/'fresh.json').write_text(json.dumps(ans,indent=2))
if __name__=='__main__':run_extra()
