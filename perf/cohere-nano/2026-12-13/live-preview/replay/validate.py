"""Local consistency checks for the three replay policies. Uses no recorded speech."""
import live
import numpy as np

class Fake:
    def __init__(self):self.calls=[]
    def run(self,x,stamp=False):
        self.calls.append((len(x),stamp))
        return dict(text='before after',ms=50.,alignErr=False,
                    words=[{'text':'before','end':18.0},{'text':'after','end':19.0}])
def frames(bools,previews=True):
    # Hand-designed frame flags, independent of any source audio.
    saved=live.speech_flags
    try:
        live.speech_flags=lambda x:bools
        fake=Fake();done,evs=live.sim(np.ones((len(bools)*480,),np.float32),fake,previews)
        return done,fake.calls,evs
    finally:live.speech_flags=saved
def check():
    assert not frames([False]*100)[0]
    assert not frames([True]*8+[False]*34)[0]
    assert frames([True]*9+[False]*34)[0]==['before','after']
    assert frames([False]*40+[True]*9+[False]*34,False)[1]==[((17+9+34)*480,True)]
    assert frames([True]*10+[False]*33+[True]*10,False)[1]==[(53*480,True)]
    assert frames([True]*10+[False]*34+[True]*10,False)[1]==[(44*480,True),(10*480,True)]
    _,calls,evs=frames([True]*24)
    assert calls==[(4800,False),(9600,False),(11520,True)]
    done,calls,evs=frames([True]*800,False)
    assert calls==[(667*480,True),(800*480-18*16000,True)]
    assert done==['before','before','after']
    e=[(9600,50,['a','b'],'draft',0,False),(14400,50,['a','c'],'draft',1,False),(19200,50,['a','c','d'],'draft',2,False)]
    v=live.show(e,['a','c','d'],1300)
    assert v['revised']==1 and v['lost']==1 and v['exact']==1 and v['first']==650
    w=live.show(e,['a','c','d'],1300,1,'two')
    assert w['revised']==0 and w['matched']==2 and w['first']==950
    v=live.show(e,['a','c','d'],1210)
    assert v['inflight']==1 and v['overrun']==40 and v['exact']==0
    v=live.show(e,['a','c','d'],1200)
    assert v['inflight']==0 and v['overrun']==0 and v['calls']==2
    print('Synthetic frame, rollover, cutoff, revision and stabilization checks passed.')
if __name__=='__main__':check()
