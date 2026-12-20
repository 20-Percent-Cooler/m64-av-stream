"""Grab N frames with the card in a given mode, then put the card back in tag mode (0xF030=02, 0xF039=00).
The first frames after a mode change can still be in the old mode (seen up to 4, 2026-12-20), so six extra frames are grabbed and dropped.
Run from tools/ (uses ./rawgrab). usage: modegrab.py OUT N F030 F039     (register values in hex, e.g. 02 00)"""
import sys,os,subprocess,time; sys.path.insert(0,os.path.dirname(os.path.abspath(__file__))); import cardctl
out,n=sys.argv[1],int(sys.argv[2]); SKIP=6; FB=1920*1080*2
c=cardctl.Card()
def wr(a,v):
    try: c.wr(a,v)
    except OSError: pass
wr(0xF6B0,0x00)   # 'sharpening' off: the card sets it again by itself (seen 2026-12-20), and then Y bytes are stretched
wr(0xF030,int(sys.argv[3],16)); wr(0xF039,int(sys.argv[4],16)); time.sleep(0.3)
try: subprocess.run(['./rawgrab',out+'.part',str(n+SKIP),'yuvs'],check=True)
finally: wr(0xF039,0x00); wr(0xF030,0x02); print('card back to F030=%02X F039=%02X'%(c.rd(0xF030),c.rd(0xF039))); c.close()
with open(out+'.part','rb') as f, open(out,'wb') as g:
    f.seek(SKIP*FB)
    while True:
        b=f.read(FB)
        if not b: break
        g.write(b)
os.remove(out+'.part'); print('%s: %d frames'%(out,os.path.getsize(out)//FB))
