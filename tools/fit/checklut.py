"""Score the colour table (tools/convlut.npy) without aligning samples: on a still picture, the colours decoded from a
converting-mode grab (card mode 00 04) must be the same set, with the same counts, as an exact full-colour grab (mode 00 00).
Sound entries are counted as colours here (about 800 per frame), so the true picture score is a little higher than shown.
Our result on a 30-frame grab of a colour test picture: 98.3 % of decoded non-black samples had an exact partner; of the
37,205 without one about 24,000 were sound entries.
usage: checklut.py exact.raw conv.raw"""
import sys,os,numpy as np
HERE=os.path.dirname(os.path.abspath(__file__)); lut=np.load(os.path.join(HERE,'..','convlut.npy'))
ex=np.fromfile(sys.argv[1],np.uint8).reshape(-1,4); cv=np.fromfile(sys.argv[2],np.uint8).reshape(-1,4)
n=min(len(ex),len(cv))//1036800; ex=ex[:n*1036800].astype(np.int64); cv=cv[:n*1036800].astype(np.int64)
ke=(ex[:,3]<<16)|(ex[:,0]<<8)|ex[:,1]; ke=ke[ke!=0]
y1=cv[:,2]; pm=(y1>=30)&(y1<=110); d=lut[(cv[pm,0]<<16)|(cv[pm,1]<<8)|cv[pm,3]].astype(np.int64); kc=(d[:,0]<<16)|(d[:,1]<<8)|d[:,2]; kc=kc[kc!=0]
print('frames',n,'| non-black samples: exact grab',len(ke),', decoded',len(kc))
he=np.bincount(ke,minlength=1<<24); hc=np.bincount(kc,minlength=1<<24)
print('decoded samples with an exact partner: %.3f %%'%(100*np.minimum(he,hc).sum()/len(kc)))
miss=np.nonzero(hc>he)[0]; w=(hc-he)[miss]; print('without one:',int(w.sum()))
def near(dr,dg,db):
    k=miss+(dr<<16)+(dg<<8)+db; ok=(k>=0)&(k<1<<24); return int(np.minimum(w[ok],np.maximum(he[k[ok]]-hc[k[ok]],0)).sum())
for name,dd in (('blue one step off',((0,0,2),(0,0,-2))),('red one step off',((2,0,0),(-2,0,0))),('green one step off',((0,2,0),(0,-2,0)))):
    print('  of those, explained by %s: %d'%(name,sum(near(*x) for x in dd)))
