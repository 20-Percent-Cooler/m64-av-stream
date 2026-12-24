"""Where every picture and sound sample of the M64 stream sits in an HDMI frame, worked out from the clock (used by avview5.py).

Needed because the capture card's exact full-colour mode (0xF030=04) has no tags and no sync flags. Measured 2026-12-22, 240p:
- entries go out in blocks of 128 units (a picture sample is 1 unit, a sound sample 2 units but one slot), in one unbroken count;
- a block goes out once 12 more blocks (1,536 units) have come in behind it, 67 active slots later. Slots carry on over the end of
  the HDMI frame, so a block can be cut in two there; what piles up in the 45 blank rows follows in the next frame's top rows,
  one block after the other with 0-21 slots between them;
- sound sample k comes after floor(k R + phase) picture samples, R = picture rate / sound rate, exactly. The console doesn't
  send a sound equal to the one before (up to 30 a frame seen, none in other scenes): missing() finds those;
- the frame header sits at sample 1-128 of a field: lost() counts lost capture frames by it.
Small leftovers (a few slots) are corrected per block by what the frame shows."""
import copy
import numpy as np
LW,NL=773,263; NS=LW*NL; NSLOT=960*1080; FT=1237500
CK=74.25e6/48681812; STEP=400                                               # slot-times per N64 video clock; line sample with the 2 extra clocks
PS=48681812/3094*773/60/FT                                                 # picture samples per slot-time (74.25 MHz)
D=67
BL0,BL1=752,112                                                           # line samples that are always black: from 752 to the next line's 112
NTOP=20000; BEAM=72; AHEAD=1536; TOL=700; BIAS=.35
DL=np.array([0]+[x for i in range(1,17) for x in (-i,i)]); DC=np.minimum(abs(DL)*1.0,3+.25*abs(DL))
def T(s): return (s//960)*1100+s%960
def start_slot(t):                                                         # ready at slot-time t -> slot of the block's first entry
    r=np.floor(t/1100); c=np.minimum(t-r*1100,960); return np.rint(r*960+c+D).astype(np.int64)
def ready(s):                                                              # the other way round (ambiguous inside the row gap: its end)
    q=s-D; return (q//960)*1100.0+q%960

class Layout:
    """base: slot-time (this HDMI frame's) at which picture sample 0 had arrived; phase: sound; u0: units before block 0.
    Sample numbers count on for ever; sample 0 = the start of horizontal sync of a field's line 0."""
    def __init__(self,R,base,phase,u0,line0=0): self.R=R; self.line0=line0; self.base=base; self.phase=phase; self.u0=u0; self.err=0.0; self.drift=0.15; self.dphase=0.0; self.field=0; self.rest=0; self.unsure=False; self.extra=0; self.miss=np.zeros(0,np.int64)      # miss: numbers of sounds the console left out lately (older ones are counted in u0)
    def advance(self,n=1): self.base-=n*(FT-self.drift)
    def follow(self,err,dphase=0.0):                                              # the two clocks aren't quite the same: keep to what the last frames showed
        self.phase+=dphase; self.base+=.5*err; self.drift=min(max(self.drift+.002*err,0.0),.3)     # 0.15 measured
    def nsound(self,A):                                                    # sounds that come before picture sample A
        return (np.ceil((np.asarray(A)+1-self.phase)/self.R-1e-9)).astype(np.int64) if self.R else np.zeros(np.shape(A),np.int64)
    def count(self,A,m=0):                                                 # sounds sent before picture sample A (m: this many more left out)
        n=self.nsound(A); return n-np.searchsorted(self.miss,n)-m
    def at(self,U,m=0):                                                    # slot-time at which the block ending at unit U goes out: when AHEAD more units have come in
        V=U+AHEAD; A=np.floor(V*self.R/(self.R+2) if self.R else V).astype(np.int64)
        for _ in range(4): A=V-2*self.count(A,m)
        for _ in range(3): A=A+(A+2*self.count(A,m)<V)
        for _ in range(3): A=A-(A-1+2*self.count(A-1,m)>=V)
        A=A+((A-self.u0)&1); a=A-self.line0-STEP; q=a//773                 # a line is 773 samples of 4 clocks, plus 2 clocks
        return (4.0*A+2*q)*CK-.9*((a-q*773)<64)-1528/PS+self.base
    def spos(self,k): return np.floor(k*self.R+self.phase).astype(np.int64)     # picture samples before sound k ( = number of the next one)
    def stream(self,A0,A1):
        """entries from picture sample A0 to A1 in order -> first sound, index of each picture sample, of each sound, block of each entry"""
        k0,k1=int(self.nsound(A0-1)),int(self.nsound(A1-1)); k=np.arange(k0,k1); sp=self.spos(k); A=np.arange(A0,A1)
        gone=np.searchsorted(self.miss,k); keep=~np.isin(k,self.miss); sp=np.minimum(sp,A1-1); u=sp+2*(k-gone)-self.u0; sp=np.minimum(sp+(u%128==127),A1-1)      # never split over two blocks: the next picture sample fills the block
        k=k[keep]; sp=sp[keep]; gone=gone[keep]; kk=k-gone; kf=k0-int(np.searchsorted(self.miss,k0))
        c=np.bincount(sp-A0,minlength=A1-A0) if len(k) else np.zeros(A1-A0,np.int64); cum=np.cumsum(c)
        ip=A-A0+cum; is_=sp-A0+np.arange(len(k)); blk=np.empty(len(A)+len(k),np.int64)
        blk[ip]=(A+2*(kf+cum)-self.u0)//128; blk[is_]=(sp+2*kk-self.u0)//128  # an entry belongs to the block its first unit is in
        self.ks=k; return k0,ip,is_,blk
    def lost(self,g):
        """before missing(): frames the capture lost before this one, from the frame header, which always sits at sample 1-128 of a field and so moves
        by 589 samples a frame. Counted and taken into account; 0 if it can't be told (header in the top rows)"""
        h=np.nonzero(g[:,2])[0]; self.unsure=not len(h) or h[0]<16*960; self.extra=0
        if self.unsure: return 0
        x=int((float(ready(int(h[0])))-self.base)*PS)+64-self.field; n=round(((x+NS//2)%NS-NS//2-64)/(NS-FT*PS))
        if n: self.advance(n)
        return n
    def missing(self,g,again=True):
        """before frame(): find the sounds the console left out of this frame. In a game only sounds have odd bytes (7 of 8 do), so a
        sound left out shows as nothing at its slot and every later one fitting only with one fewer counted -> how many, None if it can't be told"""
        lo=int(self.nsound(int(-self.base*PS)-9000)); old=self.miss<lo; self.u0+=2*int(old.sum()); self.miss=self.miss[~old]
        if not self.R: return None
        od=np.nonzero(np.ascontiguousarray(g).view('<u4').ravel()&0x01000101)[0]
        menu=len(od)>=1500
        if menu:                                                           # 8-bit colours: odd bytes say nothing, but in the black at the sides of the picture a sound stands alone
            nz=np.ascontiguousarray(g).view('<u4').ravel()!=0; od=np.nonzero(nz[1:-1]&~nz[:-2]&~nz[2:])[0]+1
        if not (40 if menu else 100)<len(od)<1500: return None
        k=np.arange(int(self.nsound(int(-self.base*PS)-700)),int(self.nsound(int((FT-self.base)*PS)-900))); sp=self.spos(k)
        if menu: c=(sp-self.line0)%LW; c=(c<BL1-4)|(c>BL0+4); k=k[c]; sp=sp[c]
        near=np.zeros(NSLOT+8,np.float32)
        for x,y in ((3,1),(-3,1),(2,2),(-2,2),(1,4),(-1,4),(0,6)): near[np.clip(od+x,0,NSLOT)]=y      # one sound more or less moves the next ones by only 2 slots: exact counts most
        def fit(m,tm):                                                     # with m more left out before each (tm: before what comes in as its block goes out): slot, and is there an odd byte?
            kk=k-np.searchsorted(self.miss,k)-m; u=sp+2*kk-self.u0; u=u+(u%128==127); b=u//128; A=sp-60
            for _ in range(4): A=self.u0+128*b-2*self.count(A,m)
            s=start_slot(np.maximum(self.at(self.u0+128*(b+1),tm),0))+u-128*b-(kk-self.count(A,m))+sh; return s,near[np.clip(s,0,NSLOT+7)]
        sh=0; s0,h=fit(0,0); n=int(np.searchsorted(s0,NSLOT-140)); k=k[:n]; sp=sp[:n]; s0=s0[:n]; h=h[:n]>1.5; top=s0<16*960      # top rows: slots not known yet
        fo=min(max(len(od)/max(n,1),.2),.9); no=max(np.log(1-fo),-2.0)       # share of odd sounds: 7 of 8, but about half when it is nearly silent (0, 1, -1); cost of one that isn't
        if h[-24:].mean()>.68*fo and h[-10:].mean()>.4*fo and h[~top].mean()>.8*fo: return 0      # all where they should be: nothing left out
        tab=[np.empty((0,n),np.int64),np.empty((0,n),np.int64)]
        def slots(M):                                                      # fit() for m = 0..M-1 in one go (rows: m), before and after one more is left out; kept, as every search needs them
            a=len(tab[0])
            if a<M:
                m=np.arange(a,M)[:,None]; gone=np.searchsorted(self.miss,k); kk=k-gone-m; u=sp+2*kk-self.u0; u=u+(u%128==127); b=u//128; A=np.broadcast_to(sp-60,u.shape)
                for _ in range(4): A=self.u0+128*b-2*self.count(A,m)
                o=u-128*b-(kk-self.count(A,m))
                for i in (0,1): tab[i]=np.concatenate((tab[i],start_slot(np.maximum(self.at(self.u0+128*(b+1),m+i),0))+o))
            return tab[0][:M],tab[1][:M]
        def path(M,lost):                                                  # best run of "m left out so far"; lost: any m (of the 64 there are) may be where it starts
            a,b=slots(M); h=np.maximum(near[np.clip(a+sh,0,NSLOT+7)],near[np.clip(b+sh,0,NSLOT+7)]-.5); E=np.where(h>0,h,no).T.astype(float)
            E[top]=0; v=np.zeros(M) if lost else np.r_[0,np.full(M-1,-1e9)]; bk=np.zeros((n,M),bool)
            for i in range(n):
                a=v+E[i]; b=np.r_[-1e9,v[:-1]]-4.0; t=b>a; bk[i]=t; v=np.where(t,b,a)
            m=int(np.argmax(v)); q=v[m]/6/max((~top).sum(),1); o=[]; e=m
            for i in range(n-1,-1,-1):
                if bk[i,m]: o.append(int(k[i])); m-=1
            return q,m,o,e
        q,m,o,e=path(12,False)
        if e>8: q,m,o,e=path(44,False)
        need=.35*(fo+(1-fo)*no/6)                                         # right answers reach about 60 % of the most there could be, wrong ones none
        if q<need:                                                          # lost count: find it again
            if self.rest>0: self.rest-=1; return None                      # this takes 40 ms: not every frame
            # the clock may be some slots off as well: try every block phase with every offset, each stretch of the frame with its own phase
            ex=np.zeros(NSLOT+48,np.float32); ex[od+20]=1; ex[od+19]+=.4; ex[od+21]+=.4; gd=np.nonzero(~top)[0]; W=np.arange(-10,11); H=np.empty((64,len(W),12),np.float32); cut=np.linspace(0,len(gd),13).astype(int)[:-1]
            s=np.clip(slots(80)[0][:64][:,gd],0,NSLOT+7)+20
            for j,d in enumerate(W): H[:,j]=np.add.reduceat(ex[s+d],cut,axis=1)
            z=H.max(0).sum(1)-.02*len(gd)*abs(W)/10; j=int(np.argmax(z)); self.zs=float(z[j]/len(gd)/fo); sh=int(W[j])
            if self.zs<.24:
                if again and self.unsure:                                  # the header can't tell in these rows: was a frame lost?
                    for x in (1,2):
                        L=copy.copy(self); L.advance(x); m=L.missing(g,False)
                        if m is not None: self.__dict__.update(L.__dict__); self.extra=x; return m
                self.rest=2; return None
            q2,m2,o2,e2=path(80,True)
            if q2<need: self.rest=2; return None
            if q2>q+.1: self.u0+=2*m2; o=o2; self.found=m2; self.base+=sh
        self.miss=np.sort(np.r_[self.miss,np.array(o,np.int64)]); return len(o)
    def frame(self,g):
        """g: (NSLOT,4) bytes of a frame in mode 04 -> first sample, slot of each sample, first sound, value of each sound (right channel), quality"""
        w=np.ascontiguousarray(g).view('<u4').ravel(); hs=np.nonzero(g[:,2])[0]; w=w.copy(); hd=hs.tolist()
        if hd:                                                             # the header's last entry (0C 16 .. 04), a little further on
            h0=hd[0]; z=g[h0:h0+4500]; m=np.nonzero((z[:,0]==0x0C)&(z[:,1]==0x16)&(z[:,3]==0x04))[0]
            if len(m): hd.append(h0+int(m[0]))
            hd=[h for h in hd if h<h0+4500]; w[hd]=0
        self.header=hd
        odd=(w&0x01000101)!=0; nodd=int(np.count_nonzero(odd)); deep=nodd>1500              # the game's picture bytes are even: an odd one is a sound
        if deep: odd[:]=False                                              # not so in the console's own menu (8-bit colours): there only sounds in blanking stand out
        vis=(w!=0)&~odd
        x=np.zeros(NSLOT+401,np.int32); x[1:NSLOT+1]=vis; x[1:NSLOT+1]+=odd.view(np.uint8)*np.int32(1<<20); np.cumsum(x,out=x,dtype=np.int32)
        def cnt(a,b): return (x[b]-x[a])&0xFFFFF                           # visible picture slots from a to b
        os=np.zeros(NSLOT+400,bool); os[:NSLOT]=odd
        if x[-1]&0xFFFFF<500 and not hd and nodd<30: return None            # nothing at all; a black picture still has its header or sound, and the clock goes on
        # blocks of this frame: from the first not sent yet to the last that fits
        A0=int(-self.base*PS)-9000; A1=A0+216000; k0,ip,is_,blk=self.stream(A0,A1)
        e0=np.nonzero(np.diff(blk))[0]+1; ispic=np.zeros(len(blk),bool); ispic[ip]=1; pc=np.r_[0,np.cumsum(ispic)]
        st=e0[:-1]; en=e0[1:]; ln=en-st; Ae=A0+pc[en]; t=self.at(self.u0+128*(blk[st]+1)); s=start_slot(np.maximum(t,0))
        # slots carry on over the end of the HDMI frame: what was ready in the last frame's rows continues there (a block can be cut in two by
        # it), what was ready in the blanking after it (rows 1080-1124) counts as ready in row 0, 1, .. here
        tp=t+FT; s=np.where(t>=0,s,np.where(tp<1080*1100,start_slot(tp)-NSLOT,start_slot(np.maximum(tp-1080*1100,0)))); i=np.nonzero((s+ln>0)&(s<NSLOT))[0]
        if not len(i): return None
        i=np.arange(i[0],i[-1]+1)                                          # no gaps: the entries in between are counted on
        s=s[i]; ln=ln[i]; st=st[i]; en=en[i]; late=t[i]<0
        nb=len(s)
        # sounds per block (at most one), and the run of blanked columns in it
        a,z=np.searchsorted(is_,[st[0],en[-1]]); sb=np.searchsorted(en,is_[a:z],'right'); so=np.full(nb,-1); so[sb]=is_[a:z]-st[sb]
        fa=(A0+pc[st]-self.line0)%LW; np_=pc[en]-pc[st]; b0_=np.where(fa<BL1,0,np.where(fa>=BL0,0,np.minimum(BL0-fa,ln))); e0_=np.where(fa<BL1,np.minimum(BL1-fa,ln),np.where(fa>=BL0,np.minimum(LW-fa+BL1,ln),ln))
        bs_=(so>=b0_)&(so<e0_)&deep; vz=np.zeros(NSLOT+400,bool); vz[:NSLOT]=vis
        def score(i,p):                                                    # cost of block(s) i starting at slot(s) p
            c=2.0*np.minimum(cnt(p+b0_[i],p+e0_[i]),6); q=so[i]; no=(x[p+ln[i]]-x[p])>>20; hit=(q>=0)&os[p+np.maximum(q,0)]
            if deep: c=c-6.0*(bs_[i]&vz[p+np.maximum(q,0)])
            return c+5.0*(no-hit)-6.0*hit
        # top rows: the best path of start slots until a block is on time
        G=np.arange(28); gc=np.where(G==0,0.0,3.0+.02*G); hdc=np.zeros(NTOP+1,np.int32)
        for h in hd:
            if h<NTOP: hdc[h+1:]+=1
        def block(i,p): return score(i,p)+8.0*(hdc[np.minimum(p+ln[i],NTOP)]-hdc[np.minimum(p,NTOP)])
        k=0; q=-10**6
        while True:                                                        # the first few: ready, one by one, while row 0 goes out; then all the others are waiting
            r=int(min(s[k],1027)); r=max(q,r)
            if r>=0:
                p=np.arange(max(q,r-3),r+15); hi=p[-1]+1; c=block(k,p)+.15*abs(p-r)+3.0*np.minimum(cnt(np.maximum(p[0]-6,0),p),3)+3.0*np.minimum(cnt(p+ln[k],hi+ln[k]),3); r=int(p[np.argmin(c)])
            s[k]=r; q=r+int(ln[k]); k+=1
            if q>1027 or k>8: break
        s[k:][late[k:]]=0                                                  # all of these are waiting by now
        O=np.arange(BEAM); at=np.zeros(200,np.int64); at[k]=q; k3=k; pos=np.where(O<41,1+.04*abs(O-13),1e9)+3.0*np.minimum(cnt(q,q+O),8); pos=pos+block(k,q+O); back=[]   # at: slot of offset 0
        while k+1<nb and k<180:
            o=int(np.argmin(pos)); nxt=int(at[k]+ln[k])
            if s[k+1]>nxt+o+3: break
            sf=max(0,o-24); pr=np.full(BEAM+27+sf,1e9); pr[27:27+BEAM]=pos; W=np.lib.stride_tricks.sliding_window_view(pr,28)[sf:sf+BEAM,::-1]      # W[o,g] = cost of coming from offset o+sf-g
            k+=1; at[k]=nxt+sf; e=at[k]+O; y=x[e]; tr=W+gc+3.0*np.minimum((y[:,None]-x[e[:,None]-G])&0xFFFFF,8)
            j=np.argmin(tr,1); back.append(O+sf-j); pos=tr[O,j]+block(k,e)
        o=int(np.argmin(pos)); K=k+1
        for i in range(k,k3-1,-1):
            s[i]=at[i]+o
            if i>k3: o=int(back[i-k3-1][o])
        # on time: the clock, moved a few slots if that explains the frame better
        j=np.arange(K,nb); sh=0.0
        if len(j):
            if hd and hd[0]>=s[K]-30:
                h=hd[0]; m=K+int(np.argmin(abs(s[K:]-h)))
                if abs(s[m]-h)<40: s[m]=h+6
            def cost(i,p): return score(i,p)+3.0*np.minimum(cnt(np.maximum(p-24,0),p),4)+3.0*np.minimum(cnt(p+ln[i],p+ln[i]+24),4)+1.3*(((x[p+1]==x[p])&(x[p+2]!=x[p+1]))+0.0+((x[p+ln[i]]==x[p+ln[i]-1])&(x[p+ln[i]-1]!=x[p+ln[i]-2])))     # last: an empty slot next to a filled one at the block's edge
            c0=cost(j,s[j]); need=(c0>0)|((so[j]>=0)&(c0>-4)); ok=j[~need]; n0=int(((vz[s[ok]]&vz[s[ok]+ln[ok]-1])|(c0[~need]<=-4)).sum()); i=j[need]; tot=0.0   # most fit as they are
            if len(i):
                p=np.clip(s[i][None]+DL[:,None],0,NSLOT+20); c=cost(i,p)+DC[:,None]; mv=DL[np.argmin(c,0)]; s[i]+=mv
                r=np.partition(c,1,0); sure=(r[1]-r[0]>2.5)&(abs(mv)<6); n0+=int(sure.sum()); tot=float(mv[sure].sum())
            self.err=tot/n0+BIAS if n0>15 else 0.0
        k=K; bad=float(np.mean(score(np.arange(1,nb-1),s[1:-1])>5))
        # every entry's slot
        slot=np.repeat(s-st,ln)+np.arange(st[0],en[-1]); q=slice(st[0],en[-1]); a,z=np.searchsorted(ip,[q.start,q.stop]); c,d=np.searchsorted(is_,[q.start,q.stop])
        lo,hi=np.searchsorted(slot,[0,NSLOT]); q=slice(q.start+int(lo),q.start+int(hi)); slot=slot[lo:hi]; a,z=np.searchsorted(ip,[q.start,q.stop]); c,d=np.searchsorted(is_,[q.start,q.stop])
        sl=slot[ip[a:z]-q.start]; ss=slot[is_[c:d]-q.start]; v=((w[ss]&0xFF)<<8|(w[ss]>>8)&0xFF).astype(np.int32); v=(v^0x8000)-0x8000; hit=os[ss]
        # sounds not on an odd byte: an odd one close by that no sound has claimed, else (both bytes even, 1 in 8) the slot near it that fits best
        if hit.any() and not hit.all():
            os[ss[hit]]=False; up=dn=0
            for m in np.nonzero(~hit)[0].tolist():
                o=np.nonzero(os[max(ss[m]-16,0):ss[m]+17])[0]
                if len(o):
                    y=int(ss[m]); n=max(y-16,0)+int(o[np.argmin(abs(o-min(y,16)))]); up+=n==y+1; dn+=n==y-1
                    if n>y: i,j=np.searchsorted(sl,[y+1,n+1]); sl[i:j]-=1          # the picture samples between move over
                    else: i,j=np.searchsorted(sl,[n,y]); sl[i:j]+=1
                    ss[m]=n; os[n]=False; hit[m]=True; x=((int(w[n])&0xFF)<<8|(int(w[n])>>8)&0xFF); v[m]=(x^0x8000)-0x8000
            self.dphase=min(max(.002*(up-dn),-.02),.02)                    # the sound's phase, finer than one frame can give it
            i=np.nonzero(hit)[0]; m=np.nonzero(~hit)[0]; e=np.interp(m,i,v[i]); far=abs(v[m]-e)>TOL
            for m,e in zip(m[far].tolist(),e[far].tolist()):
                n=np.arange(max(ss[m]-6,0),min(ss[m]+7,NSLOT)); u=((w[n]&0xFF)<<8|(w[n]>>8)&0xFF).astype(np.int32); u=(u^0x8000)-0x8000; j=int(np.argmin(abs(u-e)))
                v[m]=u[j] if abs(u[j]-e)<TOL else e
        ks=self.ks[c:d]; ka=np.arange(ks[0],ks[-1]+1) if len(ks) else ks; v=np.interp(ka,ks,v) if len(ka)!=len(ks) else v
        return A0+int(a),sl,int(ka[0]) if len(ka) else k0,v.astype(np.int16),dict(bad=bad,top=k,blocks=nb,ss=ss,deep=deep,nodd=nodd,mute=not self.R,hit=1.0 if deep or not len(hit) else float(hit.sum()/max(min(nodd,len(hit)),1)))

def lock(g,why=None):
    """g: (NSLOT,4) bytes of one frame in mode 06 (A green, A blue, B green, B blue = sync flags) -> Layout, or None (why: list for the reason)"""
    say=(why if why is not None else []).append; fl=g[:,3]; nz=g.any(1); e=np.nonzero(nz&(g[:,2]==0))[0]
    # sounds, where the picture is blank: an entry with data between two that have flags only, or (silence) an empty one between two equal ones
    F=fl.astype(np.int16); dat=(g[:,0]|g[:,1])!=0; b=~dat&(fl!=0); z=np.nonzero(b[:-2]&b[2:]&(dat[1:-1]|(~nz[1:-1]&(F[:-2]==F[2:]))))[0]+1
    sm=np.zeros(NSLOT,bool); sm[z]=True; e=e[~sm[e]]
    if len(e)<50000: say('no stream'); return None
    h=(fl[e]&0x10)!=0; c=np.r_[0,np.cumsum(h)]; j=np.arange(3,len(e)-12); j=j[h[j]&~h[j-1]&~h[j-2]&(c[j+12]-c[j]>=11)]; H=e[j]                 # line starts
    if len(H)<250: say('%d line starts'%len(H)); return None
    v=fl[H]==0x5E; f0=np.nonzero(v&~np.r_[True,v[:-1]])[0]
    if not len(f0): say('no field start'); return None
    if len(f0)>1 and f0[1]-f0[0]!=NL: say('fields of %d lines: not 240p'%(f0[1]-f0[0])); return None
    l=np.arange(len(H))-f0[0]; on=H>=20*960; H=H[on]; l=l[on]; t=(H//960)*1100.0+H%960
    d=t-l*LW/PS
    if np.ptp(d)>2200: say('line starts missing'); return None
    so=z[z>=20*960]
    if len(so)<30: R=None; phase=0.0; N=0
    else:
        w=np.nonzero(np.r_[True,np.diff(np.nonzero(nz)[0])>200])[0]; bs=np.nonzero(nz)[0][w]                                               # block starts
        bh=np.searchsorted(bs,H,'right'); bz=np.searchsorted(bs,so,'right'); i=np.clip(np.searchsorted(bh,bz),0,len(bh)-1); m=bh[i]==bz; s=so[m]; i=i[m]
        q=l[i]*LW+(s-H[i])+(s<H[i])                                        # picture samples before each sound that shares a block with a line start
        q=np.unique(q); q=q.astype(float); Ns=np.arange(900,6200); RR=Ns*LW/3094
        # the divider: the one for which all sounds have the same phase
        ang=np.exp(2j*np.pi*q[None]/RR[:,None]).mean(1); a=abs(ang); N=int(Ns[np.argmax(a)])
        if a.max()<.8: say('sound clock not clear (%.2f)'%a.max()); return None
        R=N*LW/3094; r=q/R; k=np.rint(r-np.angle(ang[N-900])/(2*np.pi)); y=q-k*R; gr=np.arange(y.min(),y.max()+1,.02); phase=float(np.mean(gr[(n:=((y[:,None]<=gr)&(gr<y[:,None]+1)).sum(0))==n.max()]))
        if n.max()<.9*len(q): say('sound phase not clear'); return None
    L=Layout(R,0.0,phase,0); L.N=N
    w=np.nonzero(np.r_[True,np.diff(np.nonzero(nz)[0])>200])[0]; bs=np.nonzero(nz)[0][w]; i=np.searchsorted(bs,H,'right')-1; B=bs[i]; AH=l*LW; AB=AH-(H-B)
    for _ in range(3): AB=AH-(H-B)+L.nsound(AH)-L.nsound(AB)
    ok=(H-B<128); ok[:np.nonzero(ok)[0][-60]]=False; U=AB+2*L.nsound(AB); cnt=np.bincount(U[ok]%128,minlength=128); L.u0=int(cnt.argmax())
    if cnt.max()<.8*ok.sum(): say('block phase not clear'); return None
    ok&=U%128==L.u0; k0,ip,is_,blk=L.stream(int(AB.min())-600,int(AB.max())+900); e0=np.nonzero(np.diff(blk))[0]+1; pc=np.zeros(len(blk)+1,np.int64); pc[ip+1]=1; pc=np.cumsum(pc)
    Ae=int(AB.min())-600+pc[e0[1:]]; ids=blk[e0[:-1]]; b=(U-L.u0)//128; x=np.searchsorted(ids,b[ok]); s=B[ok]; m=(s%960>80)&(x<len(Ae)); L.base=float(np.median(ready(s[m])-L.at(L.u0+128*(b[ok][m]+1))))
    return L
