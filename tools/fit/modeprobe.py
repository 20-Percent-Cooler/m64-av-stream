"""Try card register values and show what the four bytes of each pixel pair become (how the 0xF030 table was found).
Each argument is one trial, e.g.  modeprobe.py F030=00 F030=06 F030=00,F039=04 ; registers are put back after each.
Run from tools/ (uses ./rawgrab). Use a still picture with a few flat colours: the most common byte quadruples tell the mapping."""
import sys,os,subprocess,collections,numpy as np
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),'..')); import cardctl
c=cardctl.Card()
def wr(a,v):
    try: c.wr(a,v)
    except OSError: pass
def look(label):
    subprocess.run(['./rawgrab','probe.raw','12','yuvs'],stderr=subprocess.DEVNULL)
    g=np.fromfile('probe.raw',np.uint8).reshape(-1,1080*960,4)[-1]; nz=g[(g!=0).any(axis=1)]
    q=collections.Counter(map(tuple,nz.tolist())).most_common(9)
    print('%s: non-zero pairs %d; most common (Y0,C0,Y1,C1): %s'%(label,len(nz),' '.join('%s x%d'%(str(k).replace(' ',''),n) for k,n in q)),flush=True)
look('now')
for trial in sys.argv[1:]:
    sets=[(int(a,16),int(v,16)) for a,v in (x.split('=') for x in trial.split(','))]; old=[(a,c.rd(a)) for a,_ in sets]
    for a,v in sets: wr(a,v)
    look(trial)
    for a,v in old: wr(a,v)
look('put back'); c.close()
