"""Print the six header entries (A green, A red, B green, tag) of some N64 frames from a tag-mode grab, and header spacing."""
import sys,numpy as np
g=np.fromfile(sys.argv[1],np.uint8).reshape(-1,4); t=g[:,3]; h=np.nonzero(t==160)[0]; pic=np.cumsum(t==128)
sp=np.diff(pic[h]); print('headers',len(h),'picture samples between headers:',dict(zip(*[x.tolist() for x in np.unique(sp,return_counts=True)])))
seen={}
for i in h:
    k=tuple(map(tuple,g[i:i+6].tolist())); seen[k]=seen.get(k,0)+1
for k,n in seen.items(): print(n,'x',' '.join('[%02X %02X %02X %02X]'%x for x in k))
