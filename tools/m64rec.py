"""A recording of the M64 stream (avview4.py --recdir) -> a video file for YouTube or an editor, with the stream's own sound.

Only the 640 x 240 / 640 x 480 picture (samples 114-753 after horizontal sync, field lines 18-257): no controllers, no text.
Time is counted in picture samples, the console's own clock, for picture and sound alike, so they stay together even where
the capture lost something: a lost field is filled with the one before, missing sound with the last sample held.
240p: each line twice. 480i: ffmpeg's bwdif makes a full picture of every field. Then 4.5 times larger with hard pixel edges
(2880 x 2160, 4:3), because YouTube keeps far more detail in a 2160p upload. Hardware encoder (HEVC), sound AAC 48 kHz.
usage: m64rec.py IN.uvpk OUT.mp4 [--start SEC] [--end SEC] [--mono] [--no-monotrick] [--mbps 50] [--small]
SPDX-License-Identifier: GPL-3.0-or-later"""
import sys,os,argparse,subprocess,threading,wave,tempfile,time,numpy as np
ap=argparse.ArgumentParser(); ap.add_argument('src'); ap.add_argument('out')
ap.add_argument('--start',type=float,default=0,help='seconds into the recording'); ap.add_argument('--end',type=float,default=1e9)
ap.add_argument('--mono',action='store_true',help='the right channel on both sides (this card mode loses part of the sound; soundfix.py puts the right one back better than the left)')
ap.add_argument('--no-monotrick',action='store_true',help='repair the sound of a game set to mono like stereo (without this, where both sides carry the same sample that is used: far fewer errors; needs soundlive.c built)')
ap.add_argument('--picture',metavar='MP4',help='only the sound is made anew; the picture is copied from this file (an earlier one with the same --start and --end)')
ap.add_argument('--mbps',type=float,default=50); ap.add_argument('--small',action='store_true',help='a quick 640 x 480 copy, to find the cuts')
A=ap.parse_args(); HERE=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,HERE)
from soundfix import fix
from hdrfind import header,BACK
import soundlive
from soundrate import PCLK,bridge,MOST
LW,NL=773,263; FF='/opt/homebrew/bin/ffmpeg'
if not os.path.exists(FF): FF='ffmpeg'
LUT=np.load(HERE+'/convlut.npy').reshape(-1,3); LUT=np.c_[LUT,np.zeros(len(LUT),np.uint8)].view(np.uint32).ravel()
CONV=np.loadtxt(HERE+'/../data/convint.txt').ravel()

def repaired(g):
    lib=None if A.no_monotrick else soundlive.load()
    if not lib: return fix(CONV,g,A.mono)
    x,k=soundlive.LiveFix(lib,CONV).whole(g); print('sound: %.1f %% of it mono, repaired as such'%(100*k.mean()))
    if k.all(): return x.astype(np.int32)
    y=fix(CONV,g,A.mono); y[k]=x[k]; return y
def pieces():
    with open(A.src,'rb') as f:
        while True:
            h=f.read(24)
            if len(h)<24: return
            h=np.frombuffer(h,'<u4'); b=f.read(int(h[3])*4)
            if len(b)<int(h[3])*4: return
            if h[1]==0: yield np.frombuffer(b,np.uint8).reshape(-1,4)

def sorted_():
    """the entries and what each one is: 0 picture, 1 sound, 2 header. A header can be spread over many entries, so the last ones wait for the next piece"""
    def kinds(g): y=g[:,2]; k=np.where(y>=54,1,0); k[header(y)]=2; return k
    keep=np.zeros((0,4),np.uint8); old=0                                    # old: how many of keep went out already
    for p in pieces():
        g=np.concatenate((keep,p)); k=kinds(g); n=max(len(g)-BACK,old)
        if n>old: yield g[old:n],k[old:n]
        a=max(n-BACK,0); keep=g[a:]; old=n-a
    if len(keep)>old: yield keep[old:],kinds(keep)[old:]
def decode(sound,pics):
    """yields ('field', time, 480i?, which field, picture) and ('sound', the time each sample came, their bytes); without pics the pictures are None"""
    flat=np.zeros((NL+1)*LW,np.uint32); prevL=38; col0=row=0; prev49=False; pos=0; lens=[]; good=False
    for g,kind in sorted_():
        am=kind==1; pm=kind==0; q=g[pm]; lv=q[:,2].astype(np.int16); m=len(lv)
        if sound and am.any():
            yield 'sound',(pos+np.cumsum(pm)[am])/PCLK,g[am]
        if not m: continue
        if pics: px=LUT.take((q[:,0].astype(np.int64)<<16)|(q[:,1].astype(np.int64)<<8)|q[:,3])
        sm=lv>=47; sm[1:]&=lv[:-1]<45; sm[0]&=prevL<45; st=np.nonzero(sm)[0].tolist()+[m]; a=0
        for j,b in enumerate(st):                                          # line by line
            if b>a:
                k=min(b-a,LW-col0)
                if pics and k>0: o=min(row,NL)*LW+col0; flat[o:o+k]=px[a:a+k]
                col0+=b-a
            if j==len(st)-1: break
            v=lv[b]==49
            if v and not prev49:
                n=row+1
                if n in (262,263): lens=(lens+[n])[-8:]
                inter=lens.count(262)>=3
                if good: yield 'field',(pos+b)/PCLK,inter,cur,flat[18*LW:258*LW].reshape(240,LW)[:,112:752].copy() if pics else None
                cur=int(n==263) if inter else 0; good=True; row=0            # the length of the field before tells which one starts
            else: row+=1
            prev49=v; col0=0; a=b
        prevL=int(lv[-1]); pos+=m

# first pass, sound and field list; the second makes the pictures
t0=time.time(); ft=[]; snd=[]
for x in decode(True,False):
    if x[0]=='field': ft.append((x[1],x[2]))
    else: snd.append((x[1],x[2]))
if not ft: sys.exit('no pictures in '+A.src)
i480=sum(f[1] for f in ft)*2>len(ft); FPS=(48681812*2,3094*525) if i480 else (48681812,3094*263); fps=FPS[0]/FPS[1]
end=min(A.end,ft[-1][0]); start=next((t for t,_ in ft if t>=A.start),ft[-1][0]); dur=end-start
if dur<=0: sys.exit('nothing between --start and --end')
# Sound: every sample goes where its time says. The console doesn't send a sample equal to the one before (docs/stream-format.md), so in a hole the
# last one is held, however long it is (0 there would click).
rate=gaps=0; pcm=np.zeros((int(dur*48000),2),'<i2')
if snd:
    T=np.concatenate([t for t,_ in snd]); S=repaired(np.concatenate([b for _,b in snd])).astype(np.float32); d=np.diff(T)*PCLK
    if len(T)>1000:
        near=lambda w: w[np.abs(w-np.percentile(w,15))<=3].mean()          # neighbours are R picture samples apart, or 2R, 3R .. where some were left out
        R=near(d); rate=PCLK/R; loc=np.full(len(d),R)
        for i in range(0,len(d)-999,1000):                                 # the game can change the rate
            r=near(d[i:i+1000]); k=max(round(r/R),1)
            if abs(r/R/k-1)>.004: loc[i:i+1000]=r
        miss=np.r_[0,np.rint(d/loc).astype(np.int64)-1]; hole=np.where((miss>0)&(miss<=MOST),miss,0); new=np.arange(len(T))+np.cumsum(hole); S=bridge(S,hole)      # new: where each sample is in the bridged S
        at=np.interp(np.arange(len(S)),new,T*rate); e=np.nonzero(np.diff(at)>MOST)[0]; gaps=float((np.diff(at)[e]-1).sum()/rate)
        print('sound: %d short holes filled (%d samples)'%((hole>0).sum(),hole.sum()))
        X=np.r_[at,at[e+1]-1]; Y=np.r_[S,S[e]]; o=np.argsort(X,kind='stable'); X=X[o]; Y=Y[o]
        t=(start+np.arange(len(pcm))/48000)*rate; pcm=np.c_[np.interp(t,X,Y[:,0],0,0),np.interp(t,X,Y[:,1],0,0)]; pcm=np.rint(np.clip(pcm,-32768,32767)).astype('<i2')
wav=tempfile.NamedTemporaryFile(suffix='.wav',delete=False).name
w=wave.open(wav,'wb'); w.setnchannels(2); w.setsampwidth(2); w.setframerate(48000); w.writeframes(pcm.tobytes()); w.close()
if A.picture:
    rc=subprocess.call([FF,'-hide_banner','-loglevel','error','-y','-i',A.picture,'-i',wav,'-map','0:v','-map','1:a','-c:v','copy','-tag:v','hvc1','-c:a','aac','-b:a','384k','-movflags','+faststart',A.out])
    os.unlink(wav); print('%s: %.1f s, picture copied, sound %.0f/s, made in %.0f s, exit %d'%(A.out,dur,rate,time.time()-t0,rc)); sys.exit(rc)
vf='format=rgb24,'+('scale=640:480:flags=bicubic' if A.small else 'scale=2560:1920:flags=neighbor,scale=2880:2160:flags=bilinear')+':out_color_matrix=bt709:out_range=tv,format=%s,setsar=1'%('yuv420p')
enc=subprocess.Popen([FF,'-hide_banner','-loglevel','error','-y','-f','rawvideo','-pixel_format','rgb0','-video_size','640x480','-framerate','%d/%d'%FPS,'-i','-','-i',wav,'-map','0:v','-map','1:a','-vf',vf,
    '-c:v','hevc_videotoolbox','-b:v','%dk'%(3000 if A.small else A.mbps*1000),'-g','120','-tag:v','hvc1','-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709','-color_range','tv',
    '-c:a','aac','-b:a','384k','-ar','48000','-movflags','+faststart','-shortest',A.out],stdin=subprocess.PIPE)
class Deint:                                                               # 480i: woven pairs in, one full picture a field out
    def __init__(s): s.p=subprocess.Popen([FF,'-hide_banner','-loglevel','error','-f','rawvideo','-pixel_format','rgb0','-video_size','640x480','-framerate','30000/1001','-i','-',
        '-vf','format=gbrp,setfield=tff,bwdif=mode=send_field:parity=tff:deint=all,format=rgb0','-f','rawvideo','-'],stdin=subprocess.PIPE,stdout=subprocess.PIPE); s.th=threading.Thread(target=s.pump); s.th.start()
    def pump(s):
        while True:
            b=s.p.stdout.read(640*480*4)
            if len(b)<640*480*4: return
            enc.stdin.write(b)
    def put(s,up,lo): f=np.empty((480,640),np.uint32); f[0::2]=up; f[1::2]=lo; s.p.stdin.write(f.tobytes())
    def end(s): s.p.stdin.close(); s.th.join(); s.p.wait()
nout=0; last=None; filled=late=0; de=None; pair=[None,None]; half=None
def put240(p):
    global de,half
    if half is not None: put480(1,pair[1] if pair[1] is not None else pair[0])
    if de: de.end(); de=None
    enc.stdin.write(np.repeat(p,2,axis=0).tobytes())
def put480(w,p):
    global de,half
    if de is None: de=Deint(); half=None
    pair[w]=p
    if w==0: half=p
    elif half is not None: de.put(half,p); half=None
n480=0
# Which slot of the output a field goes in: the next one, as long as that is about right by the clock. 480i slots take upper and lower fields in
# turn; where the capture lost a field the order breaks: then one is filled in or left out, whichever keeps nearer the clock.
for x in decode(False,True):
    if x[0]!='field' or x[1]<start: continue
    if x[1]>=end: break
    d=(x[1]-start)*fps-nout; p=x[4]
    if not x[2]:
        n480=0
        if d<=-1: late+=1; continue
        for _ in range(int(max(d,0))): put240(last if last is not None else p); nout+=1; filled+=1
        put240(p); nout+=1
    else:
        if n480==0 and x[3]!=0: put240(p); nout+=1; last=p; continue           # begin with an upper field
        same=x[3]==n480%2
        if d<=-2 or (not same and d<0): late+=1; pair[x[3]]=p; continue
        for _ in range(int(max(d,0))//2*2 if same else int(max(d,0))//2*2+1):
            w=n480%2; put480(w,pair[w] if pair[w] is not None else p); n480+=1; nout+=1; filled+=1
        put480(x[3],p); n480+=1; nout+=1
    last=p
if half is not None: put480(1,pair[1] if pair[1] is not None else half)
if de: de.end()
enc.stdin.close(); rc=enc.wait(); os.unlink(wav)
print('%s: %.1f s, %s at %.3f/s, %d pictures (%d filled in, %d not used), sound %.0f/s, %.1f s of it longer holes: last sample held, made in %.0f s, exit %d'%(A.out,dur,'480i' if i480 else '240p',fps,nout,filled,late,rate,gaps,time.time()-t0,rc)); sys.exit(rc)
