"""The frame header's first entry carries a constant byte in pixel B green (seen as 186; if the card applies x186/128 to Y, the
true value is 128). Try register values and report that byte. usage: gainprobe.py ADDR=VAL ...  (each restored after)"""
import sys,subprocess,numpy as np; sys.path.insert(0,__import__('os').path.dirname(__import__('os').path.abspath(__file__))); import cardctl
c=cardctl.Card()
def wr(a,v):
    try: c.wr(a,v)
    except OSError: pass
def hb():
    subprocess.run(['./rawgrab','probe.raw','8','yuvs'],stderr=subprocess.DEVNULL)
    try: g=np.fromfile('probe.raw',np.uint8).reshape(-1,4)[-1036800:]
    except Exception: return None
    h=np.nonzero(g[:,3]==160)[0]
    return (int(g[h[0],2]) if len(h) else None, int(g[:,0].max()), int((g[:,3]==192).sum()))
print('now: header byte, max Y, audio entries =',hb(),flush=True)
for t in sys.argv[1:]:
    a,v=t.split('='); a=int(a,16); v=int(v,16); old=c.rd(a); wr(a,v); r=hb(); print('%04X %02X->%02X (reads %02X): %s'%(a,old,v,c.rd(a),r),flush=True); wr(a,old)
print('restored:',hb()); c.close()
