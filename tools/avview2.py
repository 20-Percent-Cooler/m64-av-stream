"""Live viewer for the ModRetro M64 AV-adapter HDMI stream, from the capture card's uncompressed 4:2:2 format (rawgrab).
Card must be in pass-through (rawmode.py on). Each HDMI pixel pair is one entry: pixel A = data (green byte in Y, red byte
in the colour byte), pixel B's colour byte = tag: 0x80 picture sample, 0xC0 audio sample (A green = right high byte,
A red = left LOW byte; right low = A blue and left high = B blue do not reach the Mac in this card mode: right plays as 8 bit, left is silent), 0xA0..0xA8 six-entry header once per N64 frame; 0 = no data. A picture line is 773 picture samples.
Blue does not reach the Mac in this card mode: the picture shows red and green, blue is set equal to green.
usage: avview2.py [--file grab.raw] [--secs N] [--mute] [--png out.png]"""
import sys,subprocess,argparse,time,zlib,numpy as np
ap=argparse.ArgumentParser(); ap.add_argument('--file'); ap.add_argument('--secs',type=float,default=0); ap.add_argument('--mute',action='store_true'); ap.add_argument('--png'); ap.add_argument('--wav'); ap.add_argument('--edges',action='store_true'); A=ap.parse_args()
HERE=__import__('os').path.dirname(__import__('os').path.abspath(__file__)); FB=1920*1080*2; LW=773; NL=263; STRIP=48; FS=47962
src=open(A.file,'rb') if A.file else subprocess.Popen([HERE+'/rawgrab','-','0'],stdout=subprocess.PIPE,bufsize=1<<24).stdout
live=not A.file and not A.png
if live:
    vid=subprocess.Popen(['/opt/homebrew/bin/ffplay','-hide_banner','-loglevel','error','-fflags','nobuffer','-flags','low_delay','-probesize','32','-analyzeduration','0','-f','rawvideo','-pixel_format','rgb24','-video_size','%dx%d'%(LW,NL+STRIP),'-framerate','60',
        '-i','-','-vf','scale=%d:%d:flags=neighbor'%(LW*3//2,(NL+STRIP)*3),'-window_title','M64 AV stream: picture + sound (R green; L orange = low byte only)'],stdin=subprocess.PIPE,bufsize=0)
    aud=None if A.mute else subprocess.Popen(['/opt/homebrew/bin/ffplay','-hide_banner','-loglevel','error','-nodisp','-fflags','nobuffer','-flags','low_delay','-probesize','32','-analyzeduration','0','-f','s16le','-ar',str(FS),'-ch_layout','stereo','-i','-'],stdin=subprocess.PIPE,bufsize=0)
img=np.zeros((NL*LW,3),np.uint8); out=np.zeros((NL+STRIP,LW,3),np.uint8); pos=0; lastR=lastL=0
def s8(b,last):
    """High byte of the right sample (pixel A green of an audio entry), two's complement. Needs card register 0xF6B0 = 0:
    with 0x01 the card multiplies every Y byte by 186/128 and clamps (found 2026-12-20)."""
    return b.astype(np.int8).astype(np.int16)
T=0; P=203299.0; base=0.0; H0=None; late=0; relock=0; coll=None; locked_once=False; slid=[]; recent=[]; ibase=0.0; bias=0.0; edges=[]
lastcrc=None; ndup=0; bad=0
n=0; t0=time.time(); tl=t0; na=0; nh=0; perhdr=[]; since=0; wavs=[]
while True:
    b=src.read(FB)
    while len(b)<FB:
        c=src.read(FB-len(b))
        if not c: break
        b+=c
    if len(b)<FB: break
    # The capture hands over a byte-identical repeat of the previous frame about 3.5 times a second (measured 2026-12-20:
    # every -609-sample jump of the header was such a repeat). Skip repeats: they would double sound and shift the picture.
    crc=zlib.crc32(b)
    if crc==lastcrc: ndup+=1; continue
    lastcrc=crc
    g=np.frombuffer(b,np.uint8); Ag=g[0::4]; Ar=g[1::4]; Br=g[3::4]
    e=np.nonzero(Br>=128)[0]; tag=Br[e]
    # audio
    am=tag==192
    if am.any():
        R=s8(Ag[e[am]],lastR); L=Ar[e[am]].astype(np.int16)-128; lastR,lastL=0,0; na+=len(R)   # L: low byte only (strip only)
        pcm=np.empty((len(R),2),'<i2'); pcm[:,0]=0; pcm[:,1]=R*256   # left speaker silent: its high byte is not in this card mode
        if live and aud: 
            try: aud.stdin.write(pcm.tobytes())
            except BrokenPipeError: aud=None
        if A.wav: wavs.append(pcm)
    else: R=L=np.zeros(1,np.int16)
    # picture: samples in order; a header resets the position to the top of the N64 frame
    pm=tag==128; pe=e[pm]; hd=np.nonzero(tag==160)[0]
    # The header comes at the start of the first burst after the N64 frame start, 0..127 samples late, and the lateness
    # cycles. True frame starts are evenly spaced (P samples): take the earliest header of the last 300 as the anchor.
    # Frame start: N64 frames are exactly P picture samples apart. The header comes at the start of the first burst after the
    # frame start (0..127 samples late, in a 5-frame cycle), so the earliest of 5 headers in a row marks it. A header
    # 609*k samples off = the capture dropped k HDMI frames: collect 5 again (picture frozen meanwhile). Other late
    # headers (queued behind the top-of-frame bursts) are ignored.
    for h in hd:
        H=T+int(pm[:h].sum()); nh+=1
        if e[h]<20*960 and coll is None: continue   # header in the top rows (queued bursts): its position is erratic, not a frame mark
        if H0 is None: H0=H; coll=[]
        cur=H-round((H-H0)/P)*P
        if coll is not None:
            coll.append(cur)
            if max(coll)-min(coll)>130: coll=[cur]
            elif len(coll)>=6:
                hmin=float(min(coll)); late=0
                # The picture repeats every P samples exactly; the headers' lateness wanders over 0..25 samples, so they only give a
                # coarse start. Slide by up to 30 samples to where this frame's samples
                # best match the picture already on screen, and remember that offset (bias) for the tracker
                if locked_once and len(pe)>4000:
                    seg=pe[:120000]; t_=T+np.arange(len(seg)); gv=Ag[seg].astype(np.int16); sads=[]; b0=float(round(hmin+bias))
                    for dd in range(-30,31):
                        u=t_-(b0+dd); ix=np.floor(u-np.floor(u/P)*P).astype(np.int64); ok=ix<NL*LW
                        sads.append(float(np.abs(gv[ok]-img[ix[ok],1].astype(np.int16)).mean()))
                    bi_=int(np.argmin(sads))
                    if sads[bi_]<0.8*float(np.median(sads)): ibase=b0+bi_-30; bias=ibase-hmin; slid.append(bi_-30)
                    else: ibase=b0
                else: ibase=float(round(hmin+bias))
                base=ibase; recent=list(coll[-10:]); coll=None; locked_once=True
        else:
            dv=cur-base
            if -6<=dv<=130: bad=0
            else:
                bad+=1   # only a real loss of captured frames moves the header for good: re-lock after 4 in a row
                if bad>=2: H0=H; coll=[H]; relock+=1; bad=0
    if len(pe) and coll is None and bad==0:   # bad>0: a header was off, hold the picture until it is clear why
        u=T+np.arange(len(pe))-ibase; idx=np.floor(u-np.floor(u/P)*P).astype(np.int64); ok=(idx>=0)&(idx<NL*LW); idx=idx[ok]; seg=pe[ok]
        img[idx,0]=Ar[seg]; img[idx,1]=Ag[seg]; img[idx,2]=Ag[seg]
    T+=len(pe)
    out[:NL]=img.reshape(NL,LW,3); st=out[NL:]; st[:]=18; st[STRIP//4]=40; st[3*STRIP//4]=40
    for ch,(c0,col) in ((R,(STRIP//4,(90,255,90))),(L,(3*STRIP//4,(255,170,60)))):
        x=np.arange(LW); v=ch[(x*len(ch)//LW)]; y=np.clip(c0-(v*(STRIP//4-1))//128,0,STRIP-1); st[y,x]=col
    n+=1
    edges.append(int(np.argmax(out[130,:,1]>100)))
    if A.edges and n>20:
        l=out[130,:,1].astype(int); l2=out[100,:,1].astype(int); print('EDGE',n,int(np.argmax(l>100)),int(np.argmax(l2>100)),relock,file=sys.stderr)
    if live:
        try: vid.stdin.write(out.tobytes())
        except BrokenPipeError: break
    now=time.time()
    if now-tl>=5 or (A.file and n%60==0):
        print('%.0f s: %d frames (%.1f fps), audio %.0f samples/s, N64 frame headers %d, repeated frames skipped %d, re-locks %d, frame start %.0f (tracked %.2f), left edge of line 130 in the last frames: %s'%(now-t0,n,n/(now-t0),na/(now-t0) if live else na/n*59.94,nh,ndup,relock,ibase-H0 if H0 else 0,base-H0 if H0 else 0,dict(zip(*[x.tolist() for x in np.unique(edges[-300:],return_counts=True)]))),file=sys.stderr,flush=True); tl=now
    if A.secs and now-t0>A.secs: break
    if (A.png or A.edges) and n>=(140 if A.edges else 30): break
print('%d frames, audio %d samples, headers %d, frame length %.2f, relocks %d'%(n,na,nh,P,relock),file=sys.stderr)
if A.png:
    from PIL import Image; Image.fromarray(out).resize((LW*3//2,(NL+STRIP)*3),Image.NEAREST).save(A.png)
if A.wav and wavs:
    import wave; w=wave.open(A.wav,'wb'); w.setnchannels(2); w.setsampwidth(2); w.setframerate(FS); w.writeframes(np.concatenate(wavs).tobytes()); w.close()
