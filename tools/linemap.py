"""Line-by-line flag-level map from a converting-mode grab (or a synthetic one): lines of 773 samples counted from a
vertical sync that starts at a line start; identical consecutive lines are grouped. Picture samples are level 38."""
import sys,numpy as np
FB=1920*1080*2; nf=int(sys.argv[3]) if len(sys.argv)>3 else 8; off=int(sys.argv[4]) if len(sys.argv)>4 else 4
g=np.fromfile(sys.argv[1],np.uint8,count=FB*nf,offset=FB*off).reshape(-1,4); y1=g[:,2]
e=np.nonzero(y1>=30)[0]; v=y1[e].astype(int); keep=(v<=53)
for h in np.nonzero(v==50)[0]: keep[max(h-5,0):h+1]=False      # the header: its last entry (level 50) and the five before it
lv=v[keep]; N=int(sys.argv[2])
st=np.nonzero((lv[1:]>=47)&(lv[:-1]<45))[0]+1
# a vertical sync that starts at a line start: level 49 at a line start whose previous line start was not 49
c=[st[i] for i in range(1,len(st)) if lv[st[i]]==49 and lv[st[i-1]]!=49 and st[i]-st[i-1]==773]
v0=c[0]; L=lv[v0:v0+N*773].reshape(N,773)
def rle(r):
    o=[]; a=0
    for i in range(1,len(r)+1):
        if i==len(r) or r[i]!=r[a]: o.append('%dx%d'%(r[a],i-a)); a=i
    return ' '.join(o)
last=None; s0=0
for i in range(N+1):
    t=rle(L[i]) if i<N else None
    if t!=last:
        if last is not None: print('%3d-%3d: %s'%(s0,i-1,last))
        last=t; s0=i
