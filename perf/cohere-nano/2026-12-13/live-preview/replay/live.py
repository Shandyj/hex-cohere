"""Local replay of the live-transcription policy using Hex Nano. Reports only aggregates."""
import os
os.umask(0o077)
os.environ.update(TRANSFORMERS_VERBOSITY='error',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',TOKENIZERS_PARALLELISM='false')
from pathlib import Path
import struct, subprocess, json, sys, hashlib, random, collections, statistics
import numpy as np
import soundfile as sf
from transformers.models.whisper.english_normalizer import EnglishTextNormalizer
from rapidfuzz.distance import Levenshtein, LCSseq
D=Path(__file__).resolve().parent
ROOT=Path.home()/'Library/Application Support'
MODEL=Path(os.environ.get('HEX_NANO_DIR',ROOT/'hex-test/models/cohere-metal-nano-q8q4'))
LS=Path(os.environ.get('LS_DIR',Path.home()/'.cache/librispeech/LibriSpeech/dev-clean'))
N=EnglishTextNormalizer({})
def norm(text):
    try: return N(text).split()
    except Exception: return text.lower().split()
def read(path):
    data,sr=sf.read(path,dtype='float32')
    assert sr==16000 and data.ndim==1 and np.isfinite(data).all()
    return data
def private():
    g={}
    for base in ('hex','hex-test'):
        for path in (ROOT/base/'history-audio').glob('*.wav'):
            g[hashlib.sha256(path.read_bytes()).digest()]=path
    return [g[k] for k in sorted(g)]
def libri():
    labels={}
    for p in sorted(LS.rglob('*.trans.txt')):
        for line in p.read_text().splitlines():
            uid,label=line.split(' ',1)
            labels[uid]=(p.parent/(uid+'.flac'),label)
    return labels
class Model:
    def __init__(self):
        self.proc=subprocess.Popen([str(D/'nano'),str(MODEL)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        a=read(next(LS.rglob('*.flac')))
        for ts in [False,True,False]: self.run(a,ts)
    def run(self,x,stamp=False):
        assert 0<len(x)<=16000*65
        self.proc.stdin.write(struct.pack('<i',-len(x) if stamp else len(x))+np.asarray(x,dtype='<f4').tobytes())
        self.proc.stdin.flush()
        while True:
            line=self.proc.stdout.readline()
            if not line: raise ValueError('native process ended')
            if line.startswith(b'{'):break
        return json.loads(line)
    def close(self):
        self.proc.stdin.close()
        assert self.proc.wait()==0

def speech_flags(audio):
    # Same frame energy and 3s rolling 10th percentile as the live server.
    y=audio[:len(audio)//480*480].reshape(-1,480)
    levels=np.sqrt(np.mean(y*y,axis=1))
    return [float(v)>max(.006,3*float(np.percentile(levels[max(i-99,0):i+1],10))) for i,v in enumerate(levels)]
def sim(x,model,previews=True,gain=1):
    flags=speech_flags(x if gain==1 else x*gain)
    results=[]; done=[]; start=None; pre=0; speech=0; quiet=0; last=0; attempted=0
    # Exact frame scheduling isolates the policy from batching and server overhead.
    for i,talk in enumerate(flags):
        end=(i+1)*480
        if start is None:
            if not talk:
                pre=min(pre+1,17)
                continue
            start=(i-pre)*480; pre=0; quiet=0; speech=1; last=0; attempted=0
        else:
            speech+=int(talk)
            quiet=0 if talk else quiet+1
        seg_frames=(end-start+479)//480
        stop=(i==len(flags)-1)
        if quiet>=34 or stop:
            if speech>=9:
                r=model.run(x[start:end],True)
                final=norm(r['text'])
                done+=final
                results.append((end,r['ms'],done.copy(),'stop' if stop else 'silence',0,r['alignErr']))
            else:
                results.append((end,0.,done.copy(),'skip',0,False))
            start=None
        elif seg_frames*480>=320000:
            r=model.run(x[start:end],True)
            keep=[w for w in r['words'] if w['end']<=(end-start)/16000-2]
            cut=int(keep[-1]['end']*16000) if keep else end-start-32000
            assert 0<cut<end-start
            done+=norm(' '.join(w['text'] for w in keep))
            results.append((end,r['ms'],done.copy(),'split',0,r['alignErr']))
            start+=cut;last=0;attempted=0
        elif previews and speech>=9 and seg_frames-last>=10:
            r=model.run(x[start:end],False)
            results.append((end,r['ms'],done+norm(r['text']),'draft',attempted,False))
            last=seg_frames
            attempted+=1
    return done,results

def common(a,b):
    for n,(x,y) in enumerate(zip(a,b)):
        if x!=y:return n
    return min(len(a),len(b))
def check(text,ref):
    return dict(match=int(text==ref),edits=Levenshtein.distance(ref,text),enddiff=int(text[-1:]!=ref[-1:]),firstdiff=int(text[:1]!=ref[:1]),empty=int(not text))
def show(events,ref,key,stride=1,view='all'):
    prev=[];shown=[];times=[];cost=0;calls=0;overrun=0
    updates=rev=lost=0; ahead=[];inflight=0
    last_done=0
    for tick,ms,words,kind,i,err in events:
        t=tick/16.
        if t>=key or kind=='skip':continue
        if kind=='draft' and (i%stride or (stride==999 and i>0)): continue
        cost+=ms;calls+=1
        finish=max(last_done,t)+ms
        last_done=finish
        if finish>key:
            inflight+=1;overrun=max(overrun,finish-key)
            continue
        if kind=='draft':
            if view=='two': disp=words[:common(prev,words)]
            elif view=='trim':disp=words[:-1]
            else:disp=words
        else:disp=words
        prev=words
        if disp==shown:continue
        if disp:times.append(finish)
        updates+=1
        removed=len(shown)-LCSseq.similarity(shown,disp)
        rev+=int(removed>0)
        lost+=removed
        shown=disp
        if common(shown,ref)>0:ahead.append(finish)
    # Count revisions once more when the unchanged full-pass answer replaces the preview.
    lastlost=len(shown)-LCSseq.similarity(shown,ref)
    return dict(first=times[0] if times else None,correct_first=ahead[0] if ahead else None,
                any=int(bool(times)),before1s=int(bool(times) and times[0]<=key-1000),
                calls=calls,cost=cost,revised=int(rev>0),revised_any=int(rev+lastlost>0),
                lost=lost+lastlost,rev_steps=rev,events=updates,at_key=len(shown),
                matched=LCSseq.similarity(shown,ref),prefix=common(shown,ref),
                exact=int(bool(shown) and shown==ref),inflight=inflight,blocked80=int(overrun>80),
                overrun=overrun,final_lost=lastlost,changed_on_finish=int(lastlost>0))
def full_previews(x,model):
    # Clock-only preview on prior audio. Each draft is separate from the final output.
    # Limit to one intact model window. Read only while the key is held.
    frames=[]
    for cut in range(9600,min(len(x)-640,35*16000+1),4800):
        r=model.run(x[:cut])
        frames.append((cut,r['ms'],norm(r['text']),'draft',len(frames),False))
    return frames

def assess(x,model,truth=None):
    result=model.run(x)
    ref=norm(result['text'])
    final,events=sim(x,model,truth is None)
    base=dict(audio_s=len(x)/16000,full_ms=result['ms'],words=len(ref),
              split=sum(k[3]=='split' for k in events),silence=sum(k[3]=='silence' for k in events),
              dropped=sum(k[3]=='skip' for k in events),alignerr=sum(k[5] for k in events),
              partial=sum(k[3]=='draft' for k in events),total_ms=sum(k[1] for k in events),
              end_cost=sum(k[1] for k in events if k[3]=='stop'),**check(final,ref))
    base['changed_boundary']=int(bool(base['split']+base['silence']))
    base['only_stop']=int(not base['changed_boundary'])
    if truth is not None:
        target=norm(truth)
        base['target']=len(target)
        for label,hyp in [('whole',ref),('live',final)]:
            base.update({label+'_'+k:v for k,v in check(hyp,target).items()})
        return {'overall':base}
    metrics={'overall':base}
    draft_events=full_previews(x,model)
    base['max_preview_ms']=max((ev[1] for ev in draft_events),default=0)
    base['slow_preview']=sum(ev[1]>300 for ev in draft_events)
    base['has_split']=int(base['split']>0)
    base['has_drop']=int(base['dropped']>0)
    base['has_silence']=int(base['silence']>0)
    base['silent_frames']=int(sum(speech_flags(x))<9)
    for offset in [200,40,400]:
        key=len(x)/16.-offset
        for step,style in [(1,'all'),(1,'two'),(1,'trim'),(3,'all'),(3,'two'),(3,'trim'),(999,'all')]:
            metrics[f'{offset}_{step}_{style}']=show(events,ref,key,step,style)
            metrics[f'hex_{offset}_{step}_{style}']=show(draft_events,ref,key,step,style)
    return metrics
def summary(rows):
    output={'n':len(rows)}
    for name in rows[0]:
        group={}
        for k in rows[0][name]:
            vals=[r[name][k] for r in rows if r[name][k] is not None]
            if not vals:continue
            group[k]=[len(vals),round(sum(vals),4),round(float(np.median(vals)),3),round(float(np.percentile(vals,90)),3)]
        output[name]=group
    return output
def main():
    model=Model()
    files=private()
    random.Random(2901).shuffle(files)
    n=int(sys.argv[1]) if len(sys.argv)>1 else len(files)
    rows=[]
    for j,path in enumerate(files[:n],1):
        rows.append(assess(read(path),model))
        if j%15==0 or j==n:
            print(j,'clips,',sum(r['overall']['partial'] for r in rows),'partial calls',flush=True)
            report={'all':summary(rows)}
            for label,f in [('under10',lambda m:m['audio_s']<10),('over10',lambda m:m['audio_s']>=10),
                         ('split_or_pause',lambda m:m['changed_boundary']),('unsplit',lambda m:m['only_stop'])]:
                sub=[r for r in rows if f(r['overall'])]
                if len(sub)>=8:report[label]=summary(sub)
            (D/('personal.json' if n==len(files) else 'pilot.json')).write_text(json.dumps(report,indent=1))
    model.close()
if __name__=='__main__': main()
