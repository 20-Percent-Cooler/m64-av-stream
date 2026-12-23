"""Record the exact bytes of the frame header while buttons are pressed: one line per header value seen, with its time.

One card mode shows four of an entry's six bytes, so the card is switched between 0xF030 = 04 (A green, A blue, B green, A red)
and 06 (A green, A blue, B green, B blue) every PERIOD seconds: hold each button for about 3 s. Which mode a header was
read in is told by its own last entry (0C 16 00 04 or 0C 16 00 00). Run with no viewer open; uses ./rawgrab.
usage: headrec.py OUT.txt SECONDS [PERIOD, default 0.8]"""
import sys,os,subprocess,time,threading,signal,numpy as np
H=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,H); import cardctl
out=open(sys.argv[1],'w',buffering=1); secs=float(sys.argv[2]); per=float(sys.argv[3]) if len(sys.argv)>3 else 0.8; FB=1920*1080*2
signal.signal(signal.SIGTERM,lambda *a: sys.exit(0))
c=cardctl.Card()
def wr(a,v):
    try: c.wr(a,v)
    except OSError: pass
for a,v in ((0xF6B0,0),(0xF6BE,0x11),(0xF6BF,0x11),(0xF65C,0x10),(0xF65E,0x10),(0xF600,0x80),(0xF030,4),(0xF039,0)): wr(a,v)
p=subprocess.Popen([H+'/rawgrab','-','0'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=1<<24); stop=False
def flip():
    m=4
    while not stop:
        time.sleep(per); m=10-m; wr(0xF6B0,0); wr(0xF030,m); wr(0xF039,0)
threading.Thread(target=flip,daemon=True).start()
t0=time.time(); last={}; n={4:0,6:0}; frames=0; bad=0; tl=t0; out.write('# start %s\n'%time.strftime('%H:%M:%S'))
try:
    while time.time()-t0<secs:
        b=p.stdout.read(FB)
        if len(b)<FB: out.write('# grabber ended\n'); break
        frames+=1; t=time.time()-t0; g=np.frombuffer(b,np.uint8).reshape(-1,4)
        for i in np.nonzero((g[:-6,2]==0x80)&(g[1:-5,2]&0x7F==0))[0]:
            k=g[i:i+6]; z=tuple(k[5])
            if z[:3]!=(0x0C,0x16,0): bad+=1; continue
            m=4 if z[3]==4 else 6; n[m]+=1; v=k[:5].tobytes().hex(' ',4)
            if last.get(m)!=v: last[m]=v; out.write('%.2f %02X %s\n'%(t,m,v))
        if time.time()-tl>5: tl=time.time(); out.write('# %.0f s: frames %d, headers in mode 04: %d, 06: %d, not usable %d\n'%(t,frames,n[4],n[6],bad))
finally:
    stop=True; p.terminate(); time.sleep(per); wr(0xF030,2); c.close(); out.write('# end: frames %d, headers %s, not usable %d\n'%(frames,n,bad))
