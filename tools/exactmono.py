"""Exact sound of a game set to mono, from the capture card's mode 0xF030=06 0xF039=00 (docs/capture-card.md): A green, A blue, B green, B blue.
A sound entry there is right high, right low, 0, left high. With the same sound on both sides the first and last byte are equal, and a picture entry's
last byte is one of the few sync flag values: so every sound entry is known for certain but the even ones whose high byte is 0 or a flag
value: they can look like a picture sample. Those are looked for where a sound is due (one every 74.25 MHz / rate slot-times). Where nothing is found
the console sent nothing: it doesn't send a sample equal to the one before (no two neighbours the same among 44,000 pairs, where chance gives
250). So those are the sample before, repeated; or a 0, which looks like an empty slot here: whichever fits the samples around it.      SPDX-License-Identifier: GPL-3.0-or-later"""
import numpy as np
FT=1237500; BLANK=45*1100; LAG=54813                                      # slot-times: a frame, its blank rows, how far behind the queue after them starts (measured)
VCLK=48681812
FLAG=np.zeros(256,bool); FLAG[[f|x for f in (0,2,4,6,0xA,0xE,0x24,0x26,0x4A,0x4E,0x54,0x56,0x5E,0x16,0x12,0x42) for x in (0,1)]]=True
s16=lambda h,l:((h.astype(np.int32)<<8|l)^0x8000)-0x8000
slott=lambda s:(s//960)*1100+s%960
class ExactMono:
    TOP=16*960                                                             # above: what piled up in the blank rows follows without its timing
    def __init__(self): self.N=None; self.buf=[]; self.fr=0; self.next=None; self.tail=np.zeros(2,np.int32); self.st=dict(sure=0,placed=0,unsent=0,frames=0,twins=1.0,lost=0)
    def sure(self,g):
        w=g.view('<u4').ravel() if g.flags.c_contiguous else np.ascontiguousarray(g).view('<u4').ravel()
        self.used=s=np.flatnonzero(w); v=w[s]; same=(v&255)==(v>>24); z=(v&0xFF0000)==0; odd=(v&0x01000101)!=0; n=int(np.count_nonzero(odd&z))
        if n>20: self.st['twins']+=.05*(np.count_nonzero(odd&z&same)/n-self.st['twins'])
        c=np.flatnonzero(z&same&(v!=0)); h=v[c]>>24; return s[c[odd[c]|((h!=0)&~FLAG[h])]]
    def rate(self): return VCLK/self.N if self.N else None
    def find(self,t):
        """the game's divider of the video clock, from the times of the sounds in some frames in a row"""
        n=np.arange(1000,6200); best=[abs(np.exp(2j*np.pi*t[:4000]*(VCLK/x/74.25e6)).mean()) for x in n]; m=max(best)
        if m<.5: return None
        return int(n[np.nonzero(np.array(best)>.93*m)[0][-1]])
    def number(self,s,per,ph):
        """the numbers of the sounds in slots s. On time: one a period. What came in during the 45 blank rows follows at the top without a gap, one sound
        every st slots, until it has caught up; the first 600 or so slots still belong to the frame before. Off by 0.16 at most in a recording."""
        st=self.N*773/3094+1; t=slott(s); q=np.minimum(s*per/st-LAG,t)/per-ph; e=(t-BLANK)/per-ph
        return np.rint(np.where((s<600)|((s<950)&(np.abs(e-np.rint(e))<np.abs(q-np.rint(q)))),e,q)).astype(np.int64)
    def place(self,k,per,ph):
        """the other way: about where sound k is"""
        st=self.N*773/3094+1; d=(k+ph)*per; t=np.maximum(d,0); on=(t//1100)*960+np.minimum(t%1100,959); q=(d+LAG)*st/per; e=d+BLANK
        return np.where(d<0,np.where(e<600,np.maximum(e,0),q),np.maximum(on,q))
    def frame(self,g):
        """one new HDMI frame (slots x 4 bytes) -> samples (int16), the slots they were in"""
        s=self.sure(g); t=slott(s); none=np.zeros(0,np.int16),s; self.st['frames']+=1
        if self.N is None:
            self.buf.append((t+self.fr*FT)[s>=self.TOP]); self.fr+=1
            if len(self.buf)<8: return none
            x=np.concatenate(self.buf); self.buf=[]; self.fr=0; self.N=self.find(x) if len(x)>400 else None; self.next=None; return none
        per=74.25e6*self.N/VCLK; on=s>=self.TOP
        if on.sum()<8: self.next=None; return none
        ph=np.angle(np.exp(2j*np.pi*t[on]/per).mean())/(2*np.pi)%1                                    # sound k of this frame is due at (k + ph) periods
        if (np.abs(t[on]/per-ph-np.rint(t[on]/per-ph))>.3).mean()>.1: self.N=None; self.next=None; return none      # another rate
        # numbers go on from the last frame: next = the number, in this frame's counting, of the first one not given out yet
        end=int(np.floor((FT-BLANK)/per-ph-.15)); first=int(np.rint(self.next-FT/per+(self.ph-ph))) if self.next is not None else int(self.number(s[:1],per,ph)[0]); self.ph=ph
        ks=self.number(s,per,ph); keep=np.r_[True,np.diff(ks)>0]&(ks>=first); ks,ss=ks[keep],s[keep]
        end=max(end,int(ks[-1])) if len(ks) else end; n=end-first+1; self.next=end+1
        if n<=0 or n>5000 or not len(ks): return none
        out=np.zeros(n,np.int32); have=np.zeros(n,bool); out[ks-first]=s16(g[ss,0],g[ss,1]); have[ks-first]=True; self.st['sure']+=len(ks); add=[]
        miss=np.nonzero(~have)[0]
        if len(miss):
            x=np.r_[self.tail,out]; hv=np.r_[True,True,have]; i=np.nonzero(hv)[0]; m2=miss+2; at=self.place(miss+first,per,ph)      # x: with the last two of the frame before
            z=np.searchsorted(i,m2); c0=np.clip(z-2,0,max(len(i)-4,0)); near=np.abs(np.diff(x[i])); est=np.interp(m2,i,x[i])
            if len(i)>=4:                                                 # what the curve through the two known ones on each side says
                q=i[c0[:,None]+np.arange(4)]; val=x[q].astype(float); u=m2[:,None]-q; w=np.ones(q.shape)
                for j in range(4):
                    for l in range(4):
                        if l!=j: w[:,j]*=u[:,l]/(q[:,j]-q[:,l])
                cub=(w*val).sum(1); ok=(q[:,3]-q[:,0]<=8)&(z>=2)&(z<=len(i)-2); est=np.where(ok,np.clip(cub,val.min(1)-np.ptp(val,1)/2,val.max(1)+np.ptp(val,1)/2),est)
            step=np.array([near[max(k-4,0):k+4].max(initial=0) for k in z.tolist()])                 # how fast the sound moves here
            for m,e,q,d in zip(miss.tolist(),est.tolist(),at.tolist(),step.tolist()):
                z=int(np.searchsorted(ks-first,m)); a=int(ss[z-1])+300 if z else 1; b=int(ss[z])-300 if z<len(ss) else len(g)-1; r=450 if q>20*960 else 1500 if q>10*960 or q<950 else 120
                w=np.arange(max(a,int(q)-r),min(b,int(q)+r+1)); c=g[w].astype(np.int32)
                ok=(c[:,0]==c[:,3])&(c[:,2]==0)&((c[:,1]>0)|(c[:,0]>0)); w=w[ok]; c=c[ok]; p=int(x[m+1])
                # not sent, so the same as the one before, or 0 (that looks like an empty slot): whichever is nearer to the curve
                v0,cost=(0,abs(e)+4) if abs(e)+4<abs(p-e) else (p,abs(p-e)); at0=-1
                if len(w):
                    pv,nx=g[w-1].astype(np.int32),g[w+1].astype(np.int32); alike=np.minimum(np.abs(c-pv).max(1),np.abs(c-nx).max(1)); like=(c[:,0]==0)&((pv[:,3]==0)|(nx[:,3]==0))&(alike<=6)
                    v=s16(c[:,0],c[:,1]); sc=np.abs(v-e)+np.where(like,30+.25*d,0); j=int(sc.argmin())      # like: may be a dark picture sample
                    if sc[j]<(cost if like[j] else 40+1.5*d if r==1500 else max(300+.5*abs(e),1.5*d)): v0=int(v[j]); at0=int(w[j])
                x[m+2]=v0
                if at0>=0: add.append(at0); self.st['placed']+=1
                else: self.st['unsent']+=1
            out=x[2:]
        self.tail=np.r_[self.tail,out][-2:]
        return np.clip(out,-32768,32767).astype(np.int16),np.r_[ss,np.array(add,np.int64)]
def picture(g,snd,s):
    """the picture entries of a frame in this mode, without the sounds (slots snd) and the header: their slots, the level sounddec / avview4 know the
    sync flags by, and colours (R G B 0; red does not come in this mode: green stands in). s: the slots that are not empty.
    A black sample looks like an empty slot: filled in inside a run."""
    if not len(s): return s,np.zeros(0,np.uint8),np.zeros(0,np.uint32)      # a frame with nothing in it
    w=g.view('<u4').ravel(); v=w[s]; ok=((v&0xFF0000)==0)&((v&0xFFFFFF)!=0x160C); d=np.diff(s); k=np.flatnonzero((d>1)&(d<128)&(s[:-1]>=ExactMono.TOP)&ok[:-1]&ok[1:])      # not inside the header
    ok[np.searchsorted(s,snd[snd<=s[-1]])]=False if len(s) else ok[:0]
    s0=s[ok]; v=v[ok]
    if len(k):                                                             # the empty slots inside runs, put in their places
        n=d[k]-1; f=np.repeat(s[k]+1-np.r_[0,np.cumsum(n)[:-1]],n)+np.arange(n.sum()); at=np.searchsorted(s0,f); s0=np.insert(s0,at,f); v=np.insert(v,at,0)
    a=v&0xFE; return s0,LEVEL[v>>24],a|(a<<8)|((v&0xFE00)<<8)
LEVEL=((1225*128+467*np.arange(256)+256)>>12).astype(np.uint8)
def columns(st,m,slots,lv,col):
    """lines that came out short (black at the edge of a run is missing): the end of the line is where it should be, the hole goes to the widest gap"""
    for a,b in zip(st[:-1].tolist(),st[1:].tolist()):
        d=773-(b-a)
        if not 0<d<641: continue
        q=slots[a:b]; vis=np.nonzero((lv[a:b]==38))[0]
        if not len(vis): continue
        j=int(np.diff(q[100:]).argmax())+101 if b-a>140 else b-a-1; col[a+j:b]+=d
    return col
