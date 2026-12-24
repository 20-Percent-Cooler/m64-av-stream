"""Sync-flag map of one N64 frame from a converting-mode grab: pixel B's Y = (1225*tag + 467*Bblue + 256)>>12, so for picture
entries (tag 128) it gives B blue coarsely: 38 -> 00..06, 39 -> 08..0E, 42 -> 20..26 ... Prints run lengths per line."""
import sys,numpy as np
g=np.fromfile(sys.argv[1],np.uint8).reshape(-1,4); y1=g[:,2].astype(int); P=203299; LW=773
e=np.nonzero(y1>=30)[0]; v=y1[e]; hd=np.nonzero(v==50)[0]; keep=np.ones(len(v),bool)
for h in hd: keep[max(h-5,0):h+1]=False                          # the header: its last entry (level 50) and the five before it
pic=keep&(v<=53); cnt=np.cumsum(pic); h=hd[3]; s=np.nonzero(pic)[0]; NLN=int(sys.argv[2]) if len(sys.argv)>2 else 263; s=s[s>h][:NLN*LW]; f=v[s].reshape(NLN,LW)
print('levels seen:',dict(zip(*[x.tolist() for x in np.unique(f,return_counts=True)])))
def rle(r):
    o=[]; a=0
    for i in range(1,len(r)+1):
        if i==len(r) or r[i]!=r[a]: o.append('%dx%d'%(r[a],i-a)); a=i
    return ' '.join(o)
last=None; start=0
for i in range(NLN+1):
    t=rle(f[i]) if i<NLN else None
    if t!=last:
        if last is not None: print('lines %3d-%3d: %s'%(start,i-1,last[:230]))
        last=t; start=i
