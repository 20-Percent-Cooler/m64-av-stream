"""Per line of one field (lines counted from the first vertical-sync line), from a converting-mode grab:
is the vertical blanking flag set (porch level 39 = flags 06, 38 = 04), is there a burst gate, is there picture."""
import sys,numpy as np
FB=1920*1080*2; g=np.fromfile(sys.argv[1],np.uint8,count=FB*6,offset=FB*4).reshape(-1,4); y1=g[:,2]
e=np.nonzero(y1>=30)[0]; v=y1[e].astype(int); keep=(v<=53)
for h in np.nonzero(v==50)[0]: keep[max(h-5,0):h+1]=False      # the header: its last entry (level 50) and the five before it
lv=v[keep]; ya=g[e,0][keep].astype(int)
st=np.nonzero((lv[1:]>=47)&(lv[:-1]<45))[0]+1
v9=[s for s in st if lv[s]==49]; v0=v9[0]; nx=[s for s in v9 if s>v0+20*773]; N=int(sys.argv[2]) if len(sys.argv)>2 else 263; print("lines from this vertical sync to the next: %.2f"%((nx[0]-v0)/773) if nx else "next vertical sync not in the grab")
L=lv[v0:v0+N*773].reshape(N,773); Y=ya[v0:v0+N*773].reshape(N,773)
def runs(x):
    o=[]; a=0
    for i in range(1,len(x)+1):
        if i==len(x) or x[i]!=x[a]: o.append((a,i-1) if x[a] else None); a=i
    return ' '.join('%d-%d'%r for r in o if r)
vb=[L[i,760]==38 for i in range(N)]; bu=[(L[i,62:96]==42).sum()>20 for i in range(N)]; pic=[Y[i,114:754].max()>24 for i in range(N)]
print('vertical blanking flag CLEAR on lines:',runs(vb)); print('burst gate on lines:               ',runs(bu)); print('picture (non-black) on lines:      ',runs(pic))
