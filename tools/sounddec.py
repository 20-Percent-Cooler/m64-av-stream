"""Sound entries in the capture card's converting mode (0xF030=00, 0xF039=04) -> 16-bit stereo.
The card gives Y,Cb,Cr of (A red, A green, A blue) = (left low byte, right high byte, right low byte), rounded, and the Y of
pixel B, which holds the left high byte only coarsely (about 9 values per level).
Right: of the byte triples around the real-valued inverse, those that the card's integer conversion maps exactly onto the
observed Y,Cb,Cr are kept, and the one nearest the real-valued inverse is used (measured on a 400 Hz tone: error 49 dB down
with a slower sample-by-sample variant; this vectorised form is scored in the worklog).
Left: low byte from the same triple; high byte = the value in the range pixel B's level allows that continues the waveform
most smoothly (prediction: last left sample plus the right channel's step, or a straight line, whichever has been
working better). Approximate: wrong guesses are steps of 256."""
import itertools,numpy as np
class SoundDecoder:
    def __init__(self,m):
        self.m=[int(v) for v in m]; A=np.array(self.m[:9],float).reshape(3,3)/4096; self.Ai=np.linalg.inv(A).astype(np.float32)
        self.c=np.array([self.m[9]/4096,128+self.m[10]/4096,128+self.m[11]/4096],np.float32)
        self.off=np.array(list(itertools.product(range(-1,2),repeat=3)),np.int32)             # 27 neighbours (125 was too slow live)
        h=np.arange(256); lev=(1225*192+467*h+256)>>12; self.lo=np.zeros(256,np.int32); self.hi=np.full(256,255,np.int32)
        for L in range(int(lev.min()),int(lev.max())+1):
            w=h[lev==L]
            if len(w): self.lo[L]=max(0,int(w.min())-2); self.hi[L]=min(255,int(w.max())+2)
        self.L=[0,0]; self.R1=0; self.e=[200.0,200.0]
    def decode(self,ya,cb,cr,y1):
        m=self.m; n=len(ya); obs=np.c_[ya,cb,cr].astype(np.int32)
        xr=(obs.astype(np.float32)+0.5-self.c)@self.Ai.T; x=np.rint(xr).astype(np.int32)
        cand=np.clip(x[:,None,:]+self.off[None,:,:],0,255); r,g,b=cand[...,0],cand[...,1],cand[...,2]
        err=np.abs(((m[0]*r+m[1]*g+m[2]*b+m[9])>>12)-obs[:,None,0])+np.abs(((m[3]*r+m[4]*g+m[5]*b+m[10])>>12)+128-obs[:,None,1])+np.abs(((m[6]*r+m[7]*g+m[8]*b+m[11])>>12)+128-obs[:,None,2])
        dist=((cand-xr[:,None,:])**2).sum(2)+1e6*(err-err.min(1,keepdims=True))                # exact matches first, then nearest the inverse
        k=np.argmin(dist,1); pick=cand[np.arange(n),k]
        Rs=((pick[:,1]<<8|pick[:,2])^0x8000)-0x8000
        lows=pick[:,0].tolist(); lo=self.lo[y1].tolist(); hi=self.hi[y1].tolist(); rs=Rs.tolist()
        outL=np.empty(n,np.int32); L1,L2=self.L; R1=self.R1; e0,e1=self.e
        for i in range(n):
            p_lin=2*L1-L2; p_st=L1+rs[i]-R1; pl=p_st if e1<e0 else p_lin; low=lows[i]
            u=((pl-low+128)>>8)&255                                                            # high byte nearest the prediction...
            a,b_=lo[i],hi[i]
            if not a<=u<=b_:                                                                   # ...kept inside what pixel B allows (circular distance)
                u=a if ((a-u)&255)<((u-b_)&255) else b_
            v=((u<<8|low)^0x8000)-0x8000
            d0=abs(v-p_lin); d1=abs(v-p_st); e0+=0.02*((d0 if d0<2000 else 2000)-e0); e1+=0.02*((d1 if d1<2000 else 2000)-e1)
            outL[i]=v; L2=L1; L1=v; R1=rs[i]
        self.L=[L1,L2]; self.R1=R1; self.e=[e0,e1]
        return outL,Rs.astype(np.int32)
