"""Collect every sound entry's bytes from a BLACK picture (how the sound layout was found). With card mode 00 00 every
non-zero pixel pair of a black picture is a sound entry (or the frame header): columns saved = frame, pair index, A green,
A blue, B green, A red. Play a known signal on one channel at a time (we used a 30 Hz triangle at 0.9 of full scale):
right = A green (high byte) : A blue (low byte); left low byte = A red. The left high byte is pixel B's blue, which
only card mode 06 00 delivers (grab that separately with modegrab.py and look at the isolated non-zero bytes).
Run from tools/ (uses ./rawgrab). usage: soundbytes.py FRAMES OUT.npy"""
import sys,os,subprocess,numpy as np
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),'..')); import cardctl
N=int(sys.argv[1]); c=cardctl.Card()
def wr(a,v):
    try: c.wr(a,v)
    except OSError: pass
wr(0xF039,0x00); wr(0xF030,0x00)
p=subprocess.Popen(['./rawgrab','-',str(N)],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=1<<24); FB=1920*1080*2; out=[]; fr=0
try:
    for fr in range(N):
        b=p.stdout.read(FB)
        if len(b)<FB: break
        g=np.frombuffer(b,np.uint8).reshape(-1,4); i=np.nonzero(g.any(axis=1))[0]; out.append(np.c_[np.full(len(i),fr),i,g[i]])
finally:
    wr(0xF030,0x02); c.close(); p.kill()
o=np.concatenate(out); np.save(sys.argv[2],o); print('frames',fr+1,'non-zero pairs',len(o),'= %.1f per frame'%(len(o)/(fr+1)))
right=((o[:,2].astype(int)<<8|o[:,3])^0x8000)-0x8000; print('right channel (A green : A blue) range',right.min(),right.max())
