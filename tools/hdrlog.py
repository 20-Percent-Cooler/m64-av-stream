"""Log, for N captured frames, the picture-sample count at each N64 frame header, per-frame totals and whether the frame is
byte-identical to the one before. usage: hdrlog.py N OUT.npz"""
import sys,subprocess,zlib,numpy as np
N=int(sys.argv[1]); p=subprocess.Popen(['./rawgrab','-',str(N)],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL); FB=1920*1080*2; T=0; H=[]; per=[]; last=None
for fr in range(N):
    b=p.stdout.read(FB)
    while len(b)<FB:
        x=p.stdout.read(FB-len(b))
        if not x: break
        b+=x
    if len(b)<FB: break
    c=zlib.crc32(b); dup=int(c==last); last=c
    Br=np.frombuffer(b,np.uint8)[3::4]; e=np.nonzero(Br>=128)[0]; tag=Br[e]; pm=tag==128
    for h in np.nonzero(tag==160)[0]: H.append((fr,T+int(pm[:h].sum()),int(e[h])))
    per.append((int(pm.sum()),int((tag==192).sum()),dup)); T+=int(pm.sum())
np.savez(sys.argv[2],H=np.array(H),per=np.array(per)); print('frames',len(per),'headers',len(H))
