"""Read all six bytes of the six frame-header entries, live, and list every value seen and when it changed.

One card mode shows only four of an entry's six bytes, so three modes are used in turn (docs/capture-card.md): 02 gives
A green, A red, B green, tag; 04 gives A green, A blue, B green, A red; 06 gives B green and B blue. A header is found by its
last entry (hdrfind.py), so any port may be empty; those that come in pieces at the top of an HDMI frame are left out. Nothing is written to disk. Leaves the card in tag mode.
Run from tools/ (uses ./rawgrab) with no viewer open. usage: hdrdump.py [FRAMES per mode, default 240]"""
import sys,os,subprocess,time,numpy as np
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__))); import cardctl
from hdrfind import exact
N=int(sys.argv[1]) if len(sys.argv)>1 else 240; FB=1920*1080*2; SKIP=6
def card(f030):
    c=cardctl.Card()
    for a,v in ((0xF6B0,0),(0xF6BE,0x11),(0xF6BF,0x11),(0xF65C,0x10),(0xF65E,0x10),(0xF600,0x80),(0xF030,f030),(0xF039,0)):
        try: c.wr(a,v)
        except OSError: pass
    c.close()
MODES={0x02:('Ag','Ar','Bg','Br'),0x04:('Ag','Ab','Bg','Ar'),0x06:('Ag',None,'Bg','Bb')}
seen={}
try:
    for m,names in MODES.items():
        card(m); time.sleep(0.3)
        p=subprocess.Popen(['./rawgrab','-',str(N+SKIP)],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=1<<24); vals={}
        for fr in range(N+SKIP):
            b=p.stdout.read(FB)
            if len(b)<FB: break
            if fr<SKIP: continue
            g=np.frombuffer(b,np.uint8).reshape(-1,4)
            for i in exact(g,m):
                k=g[i:i+6].tobytes(); v=vals.setdefault(k,[0,fr-SKIP,0]); v[0]+=1; v[2]=fr-SKIP
        p.wait(); print('mode %02X: %d headers, %d different'%(m,sum(v[0] for v in vals.values()),len(vals)))
        for k,(c,a,z) in sorted(vals.items(),key=lambda x:-x[1][0])[:12]:
            e=np.frombuffer(k,np.uint8).reshape(6,4)
            print('  %5d x (frames %d-%d)  '%(c,a,z)+' | '.join(' '.join('%s=%02X'%(names[j],e[i,j]) for j in range(4) if names[j]) for i in range(6)))
finally: card(0x02)
