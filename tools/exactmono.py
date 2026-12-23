"""Exact sound of a game set to mono, from the capture card's mode 0xF030=06 0xF039=00 (docs/capture-card.md): A green, A blue, B green, B blue.
A sound entry there is right high, right low, 0, left high. With the same sound on both sides the first and last byte are equal, and a picture entry's
last byte is one of the few sync flag values: so every sound entry is known for certain but the even ones whose high byte is 0 or a flag
value: they can look like a picture sample. Those are looked for where a sound is due (one every 74.25 MHz / rate slot-times). Where nothing is found
the console sent nothing: it doesn't send a sample equal to the one before (no two neighbours the same among 44,000 pairs, where chance gives
250). So those are the sample before, repeated.      SPDX-License-Identifier: GPL-3.0-or-later"""
import numpy as np
FT=1237500; VCLK=48681812
FLAG=np.zeros(256,bool); FLAG[[f|x for f in (0,2,4,6,0xA,0xE,0x24,0x26,0x4A,0x4E,0x54,0x56,0x5E,0x16,0x12,0x42) for x in (0,1)]]=True
s16=lambda h,l:((h.astype(np.int32)<<8|l)^0x8000)-0x8000
slott=lambda s:(s//960)*1100+s%960
class ExactMono:
    TOP=16*960                                                             # above: what piled up in the blank rows follows without its timing
    def __init__(self): self.N=None; self.buf=[]; self.fr=0; self.base=None; self.next=None; self.tail=np.zeros(2,np.int32); self.st=dict(sure=0,placed=0,unsent=0,frames=0,twins=1.0,lost=0)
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
    def frame(self,g):
        """one new HDMI frame (slots x 4 bytes) -> samples (int16), the slots they were in"""
        s=self.sure(g); t=slott(s); none=np.zeros(0,np.int16),s; self.st['frames']+=1
        if self.N is None:
            self.buf.append((t+self.fr*FT)[s>=self.TOP]); self.fr+=1
            if len(self.buf)<8: return none
            x=np.concatenate(self.buf); self.buf=[]; self.fr=0; self.N=self.find(x) if len(x)>400 else None; self.base=None; return none
        per=74.25e6*self.N/VCLK; on=s>=self.TOP
        if on.sum()<8: self.base=None if self.base is None else (self.base-FT/per)%1; self.next=None; return none
        ph=np.angle(np.exp(2j*np.pi*t[on]/per).mean())/(2*np.pi)%1                                    # sound k of this frame is due at (k + ph) periods
        k=np.rint(t[on]/per-ph).astype(np.int64)
        if (np.abs(t[on]/per-ph-k)>.3).mean()>.1: self.N=None; self.next=None; return none            # another rate
        # numbers go on from the last frame: next = the number, in this frame's counting, of the first one not given out yet
        if self.next is not None:
            n0=self.next-FT/per+(self.ph-ph); self.lost=0; first=int(np.rint(n0))
        else: first=int(k[0])
        self.ph=ph; top=s[~on]; sk=s[on]; kt=np.zeros(0,np.int64)
        if len(top):                                                      # the piled-up ones: about 383 slots each, up to the first on time
            step=self.N*773/3094+2.5; kt=np.zeros(len(top),np.int64); q=float(sk[0]); kq=int(k[0])
            tt=t[~on]/per-ph; tq=float(t[on][0]/per-ph)                    # when each came, in sounds; never sent before it exists
            for i in range(len(top)-1,-1,-1):                              # from the first one on time upwards
                late=int(np.floor(tt[i]+.3))
                if tq-kq>.45: kk=kq-max(1,int(np.rint((q-top[i])/step)))   # the one below it was still waiting in the queue: the distance in slots counts
                elif abs(tt[i]-np.rint(tt[i]))<.3 and q-top[i]>1500: kk=int(np.rint(tt[i]))      # both on time: the clock counts
                else: kk=kq-1
                kk=min(kk,late,kq-1); kt[i]=kk; q=float(top[i]); kq=kk; tq=float(tt[i])
        ks=np.r_[kt,k]; ss=np.r_[top,sk]; keep=np.r_[True,np.diff(ks)>0]&(ks>=first); ks,ss=ks[keep],ss[keep]
        end=int(ks[-1]) if len(ks) else first-1; n=end-first+1                      # up to the last certain one; what comes after it goes with the next frame
        self.next=end+1
        if n<=0 or n>5000: return none
        out=np.zeros(n,np.int32); have=np.zeros(n,bool); out[ks-first]=s16(g[ss,0],g[ss,1]); have[ks-first]=True; self.st['sure']+=len(ks); add=[]
        miss=np.nonzero(~have)[0]
        if len(miss):
            i=ks-first; gone=[]; est=np.interp(miss,i,out[i]); at=np.interp(miss+first,ks,ss)
            for m,e,q in zip(miss.tolist(),est.tolist(),at.tolist()):
                if m<i[0]: self.st['unsent']+=1; gone.append(m); continue
                z=int(np.searchsorted(i,m)); a,b=int(ss[z-1])+300,int(ss[z])-300; r=900 if q>self.TOP else 200
                w=np.arange(max(a,int(q)-r),min(b,int(q)+r+1)); c=g[w].astype(np.int32)
                ok=(c[:,0]==c[:,3])&(c[:,2]==0)&((c[:,1]>0)|(c[:,0]>0)); w=w[ok]; c=c[ok]
                if len(w):
                    p,nx=g[w-1].astype(np.int32),g[w+1].astype(np.int32); alike=np.minimum(np.abs(c-p).max(1),np.abs(c-nx).max(1)); odd=np.where((p[:,3]!=0)&(nx[:,3]!=0),0,np.where(alike<=6,500,0))
                    v=s16(c[:,0],c[:,1]); odd[c[:,0]>0]=0; sc=np.abs(v-e)+odd; j=int(sc.argmin())
                    if sc[j]<300+.5*abs(e): out[m]=v[j]; add.append(int(w[j])); self.st['placed']+=1; continue
                self.st['unsent']+=1; gone.append(m)
            if gone:                                                      # not sent: the same as the one before
                v=np.ones(n+2,bool); v[np.array(gone)+2]=False; x=np.r_[self.tail,out]; out=x[np.maximum.accumulate(np.where(v,np.arange(n+2),0))][2:]      # with the last two of the frame before
        self.tail=np.r_[self.tail,out][-2:]
        return np.clip(out,-32768,32767).astype(np.int16),np.r_[ss,np.array(add,np.int64)]
def picture(g,snd,s):
    """the picture entries of a frame in this mode, without the sounds (slots snd) and the header: their slots, the level sounddec / avview4 know the
    sync flags by, and colours (R G B 0; red does not come in this mode: green stands in). s: the slots that are not empty.
    A black sample looks like an empty slot: filled in inside a run."""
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
