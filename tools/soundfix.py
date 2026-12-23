"""Sound of a whole recording, better than sounddec.py can do live: it looks at the samples on both sides.
In the card's converting mode a sound entry's three bytes (left low, right high, right low) come back only to about one step, because several byte
triples give the same Y Cb Cr. One step in the right high byte is 256 in the sample: a click. The left high byte is known only to a range (pixel B's
level). So for each sample all triples that fit are kept, and the one is used that lies nearest the smooth curve through its neighbours."""
import itertools,numpy as np
def interp(x):      # each sample from the two on either side (cubic)
    y=np.empty_like(x); y[2:-2]=(4*(x[1:-3]+x[3:-1])-(x[:-4]+x[4:]))/6; y[:2]=x[:2]; y[-2:]=x[-2:]; return y
def signed(v): return ((v+32768)%65536)-32768
def candidates(m,ya,cb,cr):
    """for right-high steps -1, 0, 1 around the inverse: right sample, left low byte, how far the card's own formula is off"""
    A=np.array(m[:9],float).reshape(3,3)/4096; Ai=np.linalg.inv(A).astype(np.float32); c=np.array([m[9]/4096,128+m[10]/4096,128+m[11]/4096],np.float32)
    obs=np.c_[ya,cb,cr].astype(np.int32); xr=(obs.astype(np.float32)+0.5-c)@Ai.T; x=np.rint(xr).astype(np.int32); n=len(x)
    R=np.zeros((n,3),np.int32); LO=np.zeros((n,3),np.int32); E=np.zeros((n,3),np.float32)
    for k,dg in enumerate((-1,0,1)):
        best=np.full(n,1e9,np.float32)
        for dr,db in itertools.product((-1,0,1),repeat=2):
            r=x[:,0]+dr; g=x[:,1]+dg; b=x[:,2]+db; bad=(r<0)|(r>255)|(g<0)|(g>255)|(b<0)|(b>255)
            e=np.abs(((m[0]*r+m[1]*g+m[2]*b+m[9])>>12)-obs[:,0])+np.abs(((m[3]*r+m[4]*g+m[5]*b+m[10])>>12)+128-obs[:,1])+np.abs(((m[6]*r+m[7]*g+m[8]*b+m[11])>>12)+128-obs[:,2])
            q=e+0.02*((r-xr[:,0])**2+(b-xr[:,2])**2)+1e6*bad; w=q<best
            best[w]=q[w]; R[w,k]=signed((g[w]<<8)|(b[w]&255)); LO[w,k]=r[w]; E[w,k]=e[w]
        E[best>=1e6,k]=1e6
    return R,LO,E
def path(C,cost,block=1000,lap=40,batch=400):
    """one candidate per sample (C: n x K) so that the whole curve is smoothest: least sum of squared second differences plus cost (Viterbi).
    Cut into blocks that overlap, many worked on at once."""
    n,K=C.shape; nb=max(1,-(-n//block)); T=block+2*lap; out=np.zeros((nb,block),np.int64)
    for b0 in range(0,nb,batch):
        ix=np.clip(np.arange(b0,min(nb,b0+batch))[:,None]*block-lap+np.arange(T)[None],0,n-1); c=C[ix].astype(np.float32); w=cost[ix].astype(np.float32); N=len(ix)
        best=w[:,0,:,None]+w[:,1,None,:]; back=np.zeros((T,N,K,K),np.int8)                       # best[b, i, j]: choices i, j for the last two samples
        for t in range(2,T):
            d=c[:,t-2,:,None,None]-2*c[:,t-1,None,:,None]+c[:,t,None,None,:]; d*=d; d+=best[...,None]; k=d.argmin(1); back[t]=k
            best=np.take_along_axis(d,k[:,None],1)[:,0]+w[:,t,None,:]; best-=best.min((1,2),keepdims=True)
        o=best.reshape(N,-1).argmin(1); b=np.arange(N); r=np.zeros((N,T),np.int64); r[:,T-2],r[:,T-1]=o//K,o%K
        for t in range(T-1,1,-1): r[:,t-2]=back[t,b,r[:,t-1],r[:,t]]
        out[b0:b0+N]=r[:,lap:lap+block]
    return out.ravel()[:n]
def lpc(x,p):
    """the p-th order filter that predicts x best: 1, a1 .. ap"""
    x=x*np.hanning(len(x)); n=1<<int(np.ceil(np.log2(2*len(x)))); r=np.fft.irfft(np.abs(np.fft.rfft(x,n))**2)[:p+1]; r[0]=r[0]*(1+1e-6)+1
    R=r[np.abs(np.arange(p)[:,None]-np.arange(p)[None])]; return np.r_[1.0,-np.linalg.solve(R,r[1:p+1])]
def refine(C,W,k,order=24,block=2048,lap=128,rounds=6):
    """C: candidates (n x K), W: their cost, k: the choice so far. Block by block: predict the sound from its own past (linear prediction) and change the
    samples whose change makes what is left over smaller, the most useful one in each neighbourhood first; then fit the prediction again."""
    n=len(C); k=k.copy(); x=C[np.arange(n),k].astype(np.float64)
    for s0 in range(0,n,block):
        a0=max(0,s0-lap); b0=min(n,s0+block+lap); c=C[a0:b0].astype(np.float64); w=W[a0:b0]; y=x[a0:b0].copy(); kk=k[a0:b0].copy(); m=len(y); i=np.arange(m)
        if m<4*order or np.abs(y).max()<200: continue
        for _ in range(rounds):
            a=lpc(y,order); aa=np.correlate(a,a,'full'); mid=len(aa)//2; changed=0
            e=np.convolve(y,a)[:m+order]; g=np.correlate(e,a,'valid')[:m]                      # half the slope of the left-over energy at each sample
            s2=max(np.median(np.abs(e[order:m]))**2*2.2,25.0)
            for _ in range(60):
                D=c-y[:,None]; G=2*D*g[:,None]+D*D*aa[mid]+s2*(w-w[i,kk][:,None]); j=G.argmin(1); v=G[i,j]; ok=v<-1e-6*aa[mid]-1.0
                if not ok.any(): break
                v=np.where(ok,v,0); q=np.pad(v,order,constant_values=0); lo=np.lib.stride_tricks.sliding_window_view(q,2*order+1).min(1); sel=np.nonzero(ok&(v<=lo))[0]
                d=np.zeros(m); d[sel]=c[sel,j[sel]]-y[sel]; y[sel]=c[sel,j[sel]]; kk[sel]=j[sel]; g+=np.convolve(d,aa)[mid:mid+m]; changed+=len(sel)
            # pairs up to 3 apart that only help together
            for _ in range(20):
                D=c-y[:,None]; G=2*D*g[:,None]+D*D*aa[mid]+s2*(w-w[i,kk][:,None]); done=0
                for q in (1,2,3):
                    P=G[:-q,:,None]+G[q:,None,:]+2*aa[mid+q]*D[:-q,:,None]*D[q:,None,:]; P=P.reshape(m-q,-1); j=P.argmin(1); v=P[np.arange(m-q),j]; t=int(v.argmin())
                    order_=np.argsort(v)[:40]; used=np.zeros(m,bool); d=np.zeros(m)
                    for t in order_:
                        if v[t]>-1.0-1e-6*aa[mid]: break
                        l_,h_=max(0,t-order),min(m,t+q+order)
                        if used[l_:h_].any(): continue
                        used[t]=used[t+q]=True; ja,jb=divmod(int(j[t]),c.shape[1])
                        d[t]=c[t,ja]-y[t]; d[t+q]=c[t+q,jb]-y[t+q]; y[t]=c[t,ja]; y[t+q]=c[t+q,jb]; kk[t]=ja; kk[t+q]=jb; done+=1
                    if done: g+=np.convolve(d,aa)[mid:mid+m]; break
                if not done: break
                changed+=done
            if not changed: break
        l=s0-a0; h=l+min(block,n-s0); x[s0:s0+h-l]=y[l:h]; k[s0:s0+h-l]=kk[l:h]
    return k
def fix(m,g,mono=False,weight=3.0,order=24):
    """g: n x 4 bytes (Y0 Cb Y1 Cr) of the sound entries. Returns left, right (mono: the right one twice).
    Against a clean soundtrack put through the card's formula: samples wrong by a step or more, right 12.8 % live -> 2.5 %, left 31 % -> 6 %; what is
    left sits in loud, noise-like passages, single steps of 256 on the right, up to nine steps on the left."""
    m=[int(v) for v in m]; i=np.arange(len(g)); R,LO,E=candidates(m,g[:,0],g[:,1],g[:,3]); W=weight*np.minimum(E,1e4)
    k=refine(R,W,path(R,(60*np.minimum(E,1e3))**2),order); right=R[i,k]; lo=LO[i,k]
    if mono: return np.c_[right,right].astype(np.int32)
    h=np.arange(256); lev=(1225*192+467*h+256)>>12; a=np.zeros(256,int); z=np.full(256,255)
    for L in np.unique(lev): w=h[lev==L]; a[L]=w.min()-1; z[L]=w.max()+1                         # one more either way: the card rounds its own way
    a=a[g[:,2]]; z=z[g[:,2]]; H=a[:,None]+np.arange(int((z-a).max())+1); bad=(H>z[:,None])|(H<0)|(H>255); edge=(H==a[:,None])|(H==z[:,None])
    C=signed(((H&255)<<8)|(lo[:,None]&255)); W=np.where(bad,1e9,np.where(edge,1.0,0.0))
    left=C[i,refine(C,np.where(bad,1e9,edge*weight),path(C,W*3600),order)]
    return np.c_[left,right].astype(np.int32)
