"""From a converting-mode grab: which samples of a line (counted from the start of horizontal sync) carry picture,
and the level runs of a picture line (level 47/48 = horizontal sync, 42 = burst gate, 38 = flags 00 or 04)."""
import sys,numpy as np
FB=1920*1080*2; g=np.fromfile(sys.argv[1],np.uint8,count=FB*6,offset=FB*4).reshape(-1,4); y1=g[:,2]
e=np.nonzero(y1>=30)[0]; v=y1[e].astype(int); keep=(v<=53)
for h in np.nonzero(v==50)[0]: keep[max(h-5,0):h+1]=False      # the header: its last entry (level 50) and the five before it
lv=v[keep]; ya=g[e,0][keep].astype(int); cb=g[e,1][keep].astype(int)
st=np.nonzero((lv[1:]>=47)&(lv[:-1]<45))[0]+1; d=np.diff(st); print('line lengths:',dict(zip(*[x.tolist() for x in np.unique(d,return_counts=True)])))
v0=[s for s in st if lv[s]==49][0]; LW=int(np.median(d)); N=263
L=lv[v0:v0+N*LW].reshape(N,LW); Y=ya[v0:v0+N*LW].reshape(N,LW)
lit=np.nonzero((Y[30:246]>24).any(0))[0]; print('picture on samples %d-%d of the line'%(lit.min(),lit.max()) if len(lit) else 'no picture')
r=L[120]; o=[]; a=0
for i in range(1,len(r)+1):
    if i==len(r) or r[i]!=r[a]: o.append('%dx%d'%(r[a],i-a)); a=i
print('line 120 levels:',' '.join(o))
