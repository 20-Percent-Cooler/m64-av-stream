"""Sound rate of the stream, and playback at a steady 48 kHz (used by avview4.py).

The console sends sound at whatever rate the game set (47,962 a second with our test program, about 32,000 with a game we
tried). SpacingRate works it out from the stream itself: picture samples come at a fixed pace, so the picture samples from one
sound to the next give the rate, and data lost in the capture (which takes both along) doesn't bend it as a wall clock would.
(RateMeter, used before, counts sounds: too few, because a sound equal to the one before isn't sent.)
Resampler turns that rate into 48 kHz and trims its speed by up to 0.5 % to keep the queue at its target length. With auto=True it
works the target out: what the queue came to lack at its emptiest in the last minute, and 8 ms more. The stream itself delivers sound
within 1 ms of its even place (the rows at the top of an HDMI frame that are nearly full, catching up on the blank ones); the rest
is whole HDMI frames arriving at once (17 ms) and the computer's own unevenness."""
import time,numpy as np
PCLK=48681812/3094*773               # picture samples a second, NTSC, blanking included: a line is 3,094 video clocks and 773 samples (docs/stream-format.md)

class RateMeter:
    """add() the picture and sound samples of each piece; .rate is None until known. The first rate needs two
    windows in a row that agree, a change six (3 s), so patchy sound in a scene change doesn't pass for a new rate."""
    def __init__(self,window=0.5): self.win=window*PCLK; self.p=self.s=0; self.rate=None; self.good=[]; self.new=[]
    def add(self,npic,nsnd):
        self.p+=npic; self.s+=nsnd
        if self.p<self.win: return False
        r=self.s/self.p*PCLK; self.p=self.s=0
        if r<3000: return False                                            # no sound in this window
        if self.rate and abs(r/self.rate-1)<0.015:
            self.good=(self.good+[r])[-40:]; self.rate=sum(self.good)/len(self.good); self.new=[]; return False
        self.new=self.new+[r] if self.new and abs(r/self.new[0]-1)<0.015 else [r]
        if len(self.new)>=(6 if self.rate else 2): self.good=self.new; self.new=[]; self.rate=sum(self.good)/len(self.good); return True   # a new rate
        return False

class Resampler:
    """Queue of 16-bit stereo at the stream's rate -> 48 kHz (4-point cubic). pull(n) always returns n samples."""
    OUT=48000; TARGET=0.15; LIMIT=0.40                                     # queue length in seconds: aim, most
    MARGIN,LEAST,LOOK=0.008,0.02,5.0                                        # auto: seconds to spare, shortest target, how often it looks
    def __init__(self,auto=False):
        self.auto=auto; self.need=[]; self.low=9.0; self.lookat=0.0; self.ranout=0.0; self.dry=0; self.calm=0.0; self.late=None      # calm: from when on hiccups count; those of a program starting up don't
        if auto: self.TARGET,self.LIMIT=0.06,0.25
        self.q=np.zeros((0,2),np.float32); self.pos=1.0; self.on=False; self.err=0.0; self.filled=0; self.dropped=0
    def settle(self):
        """The source starts anew (console reset): its first 8 s of sound don't count as hiccups, as at the program's start. The target stays."""
        self.calm=0.0; self.ranout=0.0; self.late=None; self.low=9.0
    def push(self,pcm,rate):
        if self.auto and self.ranout:                                      # it ran dry and here is more: how much was missing? A long wait is a source that was silent
            miss=time.monotonic()-self.ranout; self.ranout=0.0
            if miss<0.1 and time.monotonic()>self.calm: self.late=(self.TARGET+miss,time.monotonic()+1)      # counts if the sound then goes on for a second: the last bits of a sound that stops look the same
        self.q=np.concatenate((self.q,pcm.astype(np.float32)))
        if rate and len(self.q)>self.LIMIT*rate:                           # too far behind: back to the target
            k=len(self.q)-int(self.TARGET*rate); self.q=self.q[k:]; self.dropped+=k
        elif not rate: self.q=self.q[-24000:]
    def pull(self,n,rate):
        out=np.zeros((n,2),np.float32)
        if not rate or (not self.on and len(self.q)<self.TARGET*rate): self.filled+=n; return out.astype('<i2')
        if self.auto and not self.calm: self.calm=time.monotonic()+8
        if not self.on: self.on=True; self.err=0.0
        self.err+=0.02*(len(self.q)/rate-self.TARGET-self.err)             # smoothed: pieces arrive a frame at a time
        step=rate/self.OUT*(1+min(max(0.05*self.err,-0.005),0.005))
        x=self.pos+step*np.arange(n); i=x.astype(np.int64); k=int(np.searchsorted(i,len(self.q)-2))    # k samples can be made
        i=i[:k]; f=(x[:k]-i)[:,None].astype(np.float32)
        if k:
            a,b,c,d=self.q[i-1],self.q[i],self.q[i+1],self.q[i+2]
            out[:k]=b+0.5*f*(c-a+f*(2*a-5*b+4*c-d+f*(3*(b-c)+d-a)))
        nx=self.pos+step*k; cut=min(int(nx)-1,len(self.q)); self.q=self.q[cut:]; self.pos=nx-cut
        if k<n: self.filled+=n-k; self.on=False                            # ran dry: refill before playing on
        if self.auto:
            now=time.monotonic()
            if self.late and now>=self.late[1]: self.dry+=1; self.need.append(self.late[0]); self.TARGET=min(max(self.TARGET,self.late[0]+self.MARGIN),0.1); self.late=None
            if k<n: self.ranout=now; self.late=None; self.low=9.0; self.lookat=now+self.LOOK
            else: self.low=min(self.low,len(self.q)/rate)
            if now>=self.lookat:
                if self.low<9 and self.lookat and now>self.calm+self.LOOK: self.need=(self.need+[self.TARGET-self.low])[-12:]; self.TARGET=min(max(max(self.need)+self.MARGIN,self.TARGET-0.01,self.LEAST),0.1)
                self.low=9.0; self.lookat=now+self.LOOK
        return np.clip(np.rint(out),-32768,32767).astype('<i2')

class SpacingRate:
    """The rate from the places of the sounds: sound k comes after floor(k x R + phase) picture samples, so neighbours are R apart, or 2R, 3R .. where the
    console left some out. Unlike a count (RateMeter) this isn't bent by the ones left out: quiet music lacks up to a quarter of them.
    add() the picture-sample number of each sound; .rate is None until known. The first rate needs two windows that agree, a change three."""
    def __init__(self,window=400): self.win=window; self.d=[]; self.n=0; self.last=None; self.rate=None; self.R=None; self.new=[]; self.avg=[0.0,0]
    def add(self,at):
        if not len(at): return False
        d=np.diff(at) if self.last is None else np.diff(np.r_[self.last,at]); self.last=float(at[-1]); d=d[(d>30)&(d<20000)]
        self.d.append(d); self.n+=len(d)
        if self.n<self.win: return False
        d=np.concatenate(self.d); self.d=[]; self.n=0
        if self.R:
            k=np.maximum(np.rint(d/self.R),1); ok=np.abs(d-k*self.R)<=2.5            # however many are left out: nearly silent sound can lack 59 of 60, always at the same place, which is no new rate
            if ok.sum()>.8*len(d) and ok.sum()>50:
                self.new=[]; s,c=self.avg; f=.98; self.avg=[s*f+d[ok].sum(),c*f+k[ok].sum()]; self.R=self.avg[0]/self.avg[1]; self.rate=PCLK/self.R; return False
        r=np.percentile(d,15)
        if r>PCLK/3000: self.new=[]; return False                          # no game's rate: nearly silent sound, most of it left out
        near=d[np.abs(d-r)<=3]; r=near.mean(); k=np.maximum(np.rint(d/r),1); ok=(k<=8)&(np.abs(d-k*r)<=2.5+.004*r*k)
        if ok.sum()<.7*(d<8*r).sum(): self.new=[]; return False
        self.new=self.new+[r] if self.new and abs(r/self.new[-1]-1)<.004 else [r]
        if len(self.new)<(3 if self.rate else 2): return False
        self.new=[]; self.R=float(d[ok].sum()/k[ok].sum()); self.avg=[float(d[ok].sum()),float(k[ok].sum())]; self.rate=PCLK/self.R; return True

MOST=64                                                                    # a longer hole can be lost signal: not bridged
def bridge(y,miss,before=None,most=MOST):
    """y: samples (n x channels), miss[i]: how many are missing before y[i]. Those of the short holes are put in: the console doesn't send a sample equal
    to the one before, so each is the last one repeated. before: the last two samples of the piece before."""
    miss=np.where((miss>0)&(miss<=most),miss,0); y=np.asarray(y,np.float32); b=2 if before is not None and len(before)==2 else 0
    if b: y=np.r_[np.asarray(before,np.float32),y]; miss=np.r_[0,0,miss]
    else: miss=miss.copy(); miss[:1]=0
    return np.repeat(y,1+np.r_[miss[1:],0],axis=0)[b:] if len(y) else y
