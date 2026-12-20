"""Find the capture card's colour conversion (0xF030=00, 0xF039=04) as integer arithmetic, without aligning samples.

Two grabs of the same STILL picture with many colours (modegrab.py):
    exact.raw   card mode 00 00: A green, A blue, -, A red of every pixel pair, exact, but no tags
    conv.raw    card mode 00 04: Y, Cb, Y of pixel B, Cr after the card's conversion
The colours of the exact grab, pushed through a candidate formula, must give the same set of (Y,Cb,Cr) values, with the
same counts, as the converting grab shows on picture entries. A coordinate search over the twelve numbers of
    Y = (a0 R + a1 G + a2 B + a9) >> 12,  Cb = ((a3 R + a4 G + a5 B + a10) >> 12) + 128,  Cr = ((a6 R + a7 G + a8 B + a11) >> 12) + 128
maximises that overlap, starting near BT.601 full range (the form was found first with coarser searches at /256 .. /16384).
Our result: 1225 2405 467 -690 -1356 2049 2048 -1713 -331 256 64 0, overlap 97.4 %; it predicts the card's bytes exactly
for 98.84 % of samples (the rest one off in one byte), so the formula is close but not proven exact.
usage: fitconv.py exact.raw conv.raw [out.txt]"""
import sys,numpy as np
ex=np.fromfile(sys.argv[1],np.uint8).reshape(-1,4).astype(np.int64); cv=np.fromfile(sys.argv[2],np.uint8).reshape(-1,4).astype(np.int64)
# exact grab: no tags, so sound entries cannot be removed; their bytes are near-random, so keep colours seen 8+ times with even values
ke=(ex[:,3]<<16)|(ex[:,0]<<8)|ex[:,1]; ke=ke[ke!=0]; u,cnt=np.unique(ke,return_counts=True); k=(cnt>=8)&((u&0x010101)==0); u=u[k]; cnt=cnt[k].astype(float)
R,G,B=u>>16,(u>>8)&255,u&255; tot=cnt.sum()
y1=cv[:,2]; pm=(y1>=30)&(y1<=53); ko=(cv[pm,0]<<16)|(cv[pm,1]<<8)|cv[pm,3]; uo,co=np.unique(ko,return_counts=True); co=co.astype(float)
print('exact colours used',len(u),'| converted values seen',len(uo)); SH=12
def predict(m): return (((m[0]*R+m[1]*G+m[2]*B+m[9])>>SH)<<16)|((((m[3]*R+m[4]*G+m[5]*B+m[10])>>SH)+128)<<8)|(((m[6]*R+m[7]*G+m[8]*B+m[11])>>SH)+128)
def score(m):
    up,inv=np.unique(predict(m),return_inverse=True); cp=np.bincount(inv,weights=cnt); j=np.searchsorted(uo,up); j[j>=len(uo)]=0; hit=uo[j]==up
    return np.minimum(cp[hit],co[j[hit]]).sum()/tot
# start: the best per-byte fit at /4096 from a coarser search. The search is local: started from plain rounded BT.601
# (1225 2404 467 -691 -1357 2048 2048 -1715 -333 0 0 0) it stops at 1226 2405 466 -690 -1356 2049 2049 -1712 -333 384 64 64
# with overlap 97.31 % instead of 97.42 %, so the last unit of each number is not pinned.
m=[1226,2406,467,-690,-1356,2049,2048,-1713,-331,0,0,0]; best=score(m); print('start: overlap %.4f'%best)
for rnd in range(8):
    imp=False
    for i in range(12):
        for d in ((-1,1,-2,2,-4,4) if i<9 else (-2048,2048,-1024,1024,-256,256,-64,64)):
            t=list(m); t[i]+=d; s=score(t)
            if s>best+1e-6: best=s; m=t; imp=True
    print('round',rnd,'overlap %.4f'%best,m,flush=True)
    if not imp: break
kp=predict(m); j=np.searchsorted(uo,kp); j[j>=len(uo)]=0; hit=uo[j]==kp
print('colours whose predicted value occurs in the converting grab: %.2f %% of samples'%(100*cnt[hit].sum()/tot))
if len(sys.argv)>3: np.savetxt(sys.argv[3],np.array(m)[None],fmt='%d'); print('saved',sys.argv[3])
