"""Sound from the capture card's exact modes (0xF039=00; docs/capture-card.md), without the entries' tags.

0xF030=06 gives A green, A blue, B green, B blue: the right channel complete and the left channel's high byte.
0xF030=04 gives A green, A blue, B green, A red: the right channel complete (left's low byte alone is no use).
Picture bytes and sync flags are always even, so an entry with an odd byte is a sound entry: about 7 of 8 are found that
way. The others sit at known times (sound entries go out as their samples arrive, one every 74.25 MHz / rate slot-times);
each gap is filled with the even-valued entry there that fits its neighbours best, or, if none does, from the neighbours.
Tested with known sound put into the console's own frame layout: 97.5 % of the right samples exact, noise 33 dB down."""
import numpy as np
SLOTHZ=74.25e6
R9=8
s16=lambda v:((v.astype(np.int32))^0x8000)-0x8000

class ExactSound:
    """left=True: mode 06, frame() gives (samples, 2) left, right; else mode 04 or 06, right only"""
    LATE=0.19                                                              # a sound entry waits 0-0.38 periods for its run to fill
    def __init__(self,rate,left=False):
        self.left=left; self.lh=0; self.per=SLOTHZ/rate; self.base=None; self.fr=0; self.kend=None; self.kn=None; self.hist=[0,0]
        self.stats=dict(sure=0,placed=0,guessed=0,odd_count=0)
    def frame(self,b):
        """one captured frame (bytes, 1920x1080 yuvs) -> right-channel samples (int16)"""
        g=np.frombuffer(b,np.uint8).reshape(-1,4); w=np.ascontiguousarray(g).view('<u4').ravel(); per=self.per; T0=self.fr*1237500; self.fr+=1
        s=np.nonzero(w&0x01000101)[0]                                      # an odd byte: sound for certain
        t=T0+(s//960)*1100+s%960; on=s>=16*960; none=np.zeros((0,2) if self.left else 0,np.int16)
        if on.sum()<8: self.kend=self.kn=None; return none
        # below the top rows sounds are on time: number = time / period. The clock's phase is followed from frame to frame.
        x=t[on]/per
        if self.base is None: self.base=np.angle(np.exp(2j*np.pi*x).mean())/(2*np.pi)
        else: self.base+=np.angle(np.exp(2j*np.pi*(x-self.base)).mean())/(2*np.pi)
        kon=np.rint(x-self.base).astype(np.int64)
        # the top rows: the console catches up after vertical blanking, sounds follow each other ~383 slots apart until they
        # are on time again. Walk down from the top, then number that stretch from its end, which is on time.
        top=s[~on].tolist(); son=int(s[on][0]); kr=[0]; arr=lambda k:(k+self.base)*per-T0
        def walk(k0):
            k=k0; r=[k0]; q=top+[son]; cost=max(0,arr(k0)-(top[0]//960*1100+top[0]%960)-0.2*per)      # never sent before it exists
            for a,z in zip(q,q[1:]):
                best=None; p=a; kk=k
                while True:
                    kk+=1; ta=arr(kk); sa=int(ta//1100)*960+min(int(ta%1100),959) if ta>0 else 0; p=max(p+383,sa); d=abs(p-z) if p>sa else max(0,abs(p-z)-0.2*960*per/1100)
                    if best is None or d<best[0]: best=(d,kk)
                    if p>z: break
                k=best[1]; r.append(k); cost+=best[0]
            return r,cost
        if top:
            t0=top[0]//960*1100+top[0]%960; kmax=int(np.floor((T0+t0)/per-self.base+0.25)); best=None      # every start that can be
            for k0 in range(kmax,kmax-26,-1):
                r,c=walk(k0)
                if self.kn is not None and k0-top[0]//382!=self.kn: c+=150      # must follow on from the last frame's end
                if r[-1]==kon[0] and (best is None or c<best[1]): best=(r,c)
            if best is None: self.stats['odd_count']+=1; r=walk(kmax)[0]; r=[k+int(kon[0])-r[-1] for k in r]
            else: r=best[0]
            ks=np.r_[np.array(r[:-1],np.int64),kon]
        else: ks=kon
        keep=np.r_[True,np.diff(ks)>0]; ks=ks[keep]; ss=s[keep]; vs=s16(g[ss,0].astype(np.int32)<<8|g[ss,1])
        endk=int(np.floor((T0+1079*1100+900)/per-self.base-0.25)); endk=max(endk,int(ks[-1]))      # last one due in this frame
        k1=self.kend+1 if self.kend is not None else int(ks[0])
        if not -3<=int(ks[0])-k1<60: k1=int(ks[0])                         # frames were lost: carry on from here
        self.kn=int(ks[-1])+(1036799-int(ss[-1]))//2050+1;  self.kend=endk; N=endk-k1+1; out=np.zeros(N,np.int32); have=np.zeros(N,bool); i=ks-k1; ok=i>=0; i=i[ok]; ss=ss[ok]
        out[i]=vs[ok]; have[i]=True; self.stats['sure']+=len(i); miss=np.nonzero(~have)[0]; self._at=[]
        if len(miss):
            h1,h2=self.hist; f=out.astype(float); f[miss]=np.interp(miss,np.r_[-1,i],np.r_[h2,out[i]].astype(float))
            p=np.r_[h1,h2,f,f[-1],f[-1]]; est=(4*(p[miss+1]+p[miss+3])-p[miss]-p[miss+4])/6           # two neighbours on each side
            tq=np.interp(miss,i,ss); W=g.astype(np.int32)
            for m,e,q in zip(miss.tolist(),est.tolist(),tq.tolist()):
                if i[0]<=m<=i[-1]:
                    z=int(np.searchsorted(i,m)); sa,na,sb,nb=int(ss[z-1]),m-int(i[z-1]),int(ss[z]),int(i[z])-m; st=2050 if sa>15*960 else 384
                    w=np.unique(np.concatenate([np.arange(x-R9,x+R9+1) for x in (int(round(q)),sa+na*st,sb-nb*st)]))     # 2045-2055 slots after one neighbour or before the other
                    w=w[(w>sa)&(w<sb)&(w<1036799)]
                    if not len(w): out[m]=e; self.stats['guessed']+=1; continue
                    c=W[w]; pv=W[w-1]; nx=W[w+1]
                    cv=((c[:,0]<<8|c[:,1])^0x8000)-0x8000
                    odd1=np.abs(c-pv).max(1); odd2=np.abs(c-nx).max(1)
                    sc=np.abs(cv-e)+np.where(np.minimum(odd1,odd2)<=4,2000,0)+np.where(c[:,2]!=0,9999,0)     # looks like its neighbours: picture
                    j=int(sc.argmin())
                    if sc[j]<300: out[m]=cv[j]; self._at.append((m,int(w[j]))); self.stats['placed']+=1; continue
                out[m]=e; self.stats['guessed']+=1
        self.hist=[int(out[-2]),int(out[-1])] if N>1 else self.hist
        if self.left:                                                      # high byte known, low byte not: the smoothest curve inside the known steps
            lb=np.zeros(N,np.int32); hv=np.zeros(N,bool); lb[i]=((g[ss,3].astype(np.int32)^0x80)-0x80)*256; hv[i]=True
            for m,z in self._at: lb[m]=((int(g[z,3])^0x80)-0x80)*256; hv[m]=True
            x=np.nonzero(hv)[0]; full=np.interp(np.arange(N),np.r_[-1,x],np.r_[self.lh,lb[x]+128.0]); lo=np.where(hv,lb,full-300); hi=np.where(hv,lb+255,full+300); y=full
            for _ in range(6): y=np.clip(np.convolve(np.r_[self.lh,self.lh,y,y[-1],y[-1]],(.0625,.25,.375,.25,.0625),'valid'),lo,hi)
            self.lh=float(y[-1]); return np.clip(np.c_[np.rint(y),out],-32768,32767).astype(np.int16)
        return np.clip(out,-32768,32767).astype(np.int16)
