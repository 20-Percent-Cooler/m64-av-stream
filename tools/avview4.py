"""Live viewer for the ModRetro M64 AV-adapter HDMI stream, locked on the stream's own sync flags (240p and 480i).

Capture card MS2131 through rawgrab (uncompressed 4:2:2). Card setup, set here and restored on exit: pass-through, input
select 0xF030=0x00 with the card's colour conversion 0xF039=0x04. Per HDMI pixel pair that gives Y,Cb,Cr of pixel A (the
three data bytes, converted) and Y of pixel B = (1225*tag + 467*flags + 256) >> 12:
    0 no data | 38..49 picture sample (tag 0x80; the level tells the sync flags) | 54..110 sound sample | >110 frame header
Picture: convlut.npy turns Y,Cb,Cr back into the N64's 7-bit R,G,B.
Lock: a line starts where the flag level rises from < 45 to >= 47 (horizontal sync begins; 773 samples a line); a field starts
at the first line whose sync start has level 49 (vertical sync). Fields of 263 and 262 lines in turn = 480i (woven into 526
rows); always 263 = 240p (each line shown twice). Nothing depends on the frame header or on a fixed frame length, so a lost
or repeated capture frame disturbs at most the field it falls in.
Sound: the four sound bytes come through the conversion only approximately; each sample is rebuilt from a coarse value and
a low byte with a continuity rule. Fine for listening, not bit exact (avview2.py in tag mode gives exact bytes).
usage: avview4.py [--file conv-grab.raw] [--png out.png] [--snap live.png] [--wav out.wav] [--mute] [--swap] [--full]"""
import sys,os,subprocess,argparse,time,zlib,atexit,signal,numpy as np
ap=argparse.ArgumentParser()
ap.add_argument('--file'); ap.add_argument('--png'); ap.add_argument('--snap'); ap.add_argument('--wav'); ap.add_argument('--mute',action='store_true')
ap.add_argument('--mono',action='store_true',help='play the right channel in both ears (the left is approximate in this card mode and crackles)')
ap.add_argument('--swap',action='store_true',help='480i: swap which field goes on the upper rows')
ap.add_argument('--full',action='store_true',help='show the whole 773-sample line (sync and blanking included)')
ap.add_argument('--flags',action='store_true',help='with the whole line: colour everything outside the picture by its sync flags (see FLAGCOL)')
ap.add_argument('--apipe',metavar='PATH',help='write the decoded sound (s16le stereo, at the stream\'s own rate) to PATH, e.g. a FIFO a streamer reads; opened and written from its own thread, dropped if nobody reads it')
ap.add_argument('--pipe',metavar='PATH',help='240p: also write each decoded picture (640x240 rgb24: samples 112-751 of field lines 18-257) to PATH, e.g. a FIFO read by a streamer; --mute and no window if PATH is given with --nowin')
ap.add_argument('--raw',type=int,default=0,metavar='K',help='read the card straight from USB (./uvcraw, not the camera framework) and decode in pieces of 1/K of an HDMI frame: with --pipe a picture goes out after every piece (rows as they arrive)')
ap.add_argument('--nowin',action='store_true',help='no viewer window (with --pipe)')
A=ap.parse_args()
ap2=None
if A.flags: A.full=True
# --flags colours. In the converting mode the flags byte arrives only as pixel B's level, which separates these groups:
FLAGCOL={'hblank':(70,70,70),      # level 38 outside the 640 visible samples: flags 04 (horizontal blanking)
         'vblank':(0,70,70),       # level 38 inside them, on a line whose porches read level 39: flags 02 (vertical blanking)
                                   # (black samples only: in 480i our test ROM draws picture on 12 such lines at each end of a field)
         'both':(40,110,110),      # level 39: flags 06 (both blankings); also 0A / 0E in the vertical-sync lines
         'burst':(230,200,0),      # level 42: flags 24 / 26 (burst gate)
         'eq':(120,170,255),       # levels 40, 41, 43-45: the half-line pulses of 480i (flags 16 / 17 / 42 / 43)
         'vsync':(220,0,0),        # level 46: flags 4A (vertical sync)
         'hsync':(40,80,255),      # levels 47, 48: flags 54 / 56 (horizontal sync); also 4E
         'vhsync':(255,0,255)}     # level 49: flags 5E (vertical and horizontal sync together)
HERE=os.path.dirname(os.path.abspath(__file__)); FB=1920*1080*2; LW=773; NL=263; STRIP=48; FS=47962
X0,X1=(0,LW) if A.full else (106,762)          # visible picture = samples 114..753 after the start of horizontal sync
W=X1-X0; H=2*NL
LUT=np.load(os.path.join(HERE,'convlut.npy'))                    # build once with mklut.py
_m=np.loadtxt(os.path.join(HERE,'..','data','convint.txt'))        # the card's conversion (see mklut.py), here as real numbers for the sound bytes
CM=np.c_[_m[:9].reshape(3,3)/4096.0,[(_m[9]-2048)/4096.0,128+(_m[10]-2048)/4096.0,128+(_m[11]-2048)/4096.0]]; CI=np.linalg.inv(CM[:,:3]).astype(np.float32); CC=CM[:,3].astype(np.float32)
live=not A.file
if live:
    sys.path.insert(0,os.path.dirname(os.path.abspath(__file__))); import cardctl
    def setcard(f030,f039):
        c=cardctl.Card()
        for a,v in ((0xF030,f030),(0xF039,f039)):
            try: c.wr(a,v)
            except OSError: pass
        c.close()
    setcard(0x00,0x04); atexit.register(setcard,0x02,0x00); signal.signal(signal.SIGTERM,lambda *a: sys.exit(0))
    grab=subprocess.Popen([HERE+'/uvcraw','-f','2','-r','1'] if A.raw else [HERE+'/rawgrab','-','0'],stdout=subprocess.PIPE,bufsize=1<<20 if A.raw else 1<<24); src=grab.stdout   # buffered: read(n) waits for all n bytes
    ff=['/opt/homebrew/bin/ffplay','-hide_banner','-loglevel','error','-fflags','nobuffer','-flags','low_delay','-probesize','32','-analyzeduration','0']
    pipef=open(A.pipe,'wb',buffering=0) if A.pipe else None
    apq=None
    if A.apipe:     # its own thread: opening a FIFO waits for the reader, and the reader may open it only after it has had pictures
        import threading as _th, queue as _q
        apq=_q.Queue(maxsize=64)
        def _aw():
            f=open(A.apipe,'wb',buffering=0)
            while True:
                try: f.write(apq.get())
                except BrokenPipeError: return
        _th.Thread(target=_aw,daemon=True).start()
    vid=subprocess.Popen(['/bin/cat'],stdin=subprocess.PIPE,stdout=subprocess.DEVNULL) if A.nowin else subprocess.Popen(ff+['-f','rawvideo','-pixel_format','rgb24','-video_size','%dx%d'%(W,H+STRIP),'-framerate','60','-i','-',
        '-vf','scale=%d:%d:flags=neighbor'%(W*3//2,(H+STRIP)*3//2),'-window_title','M64 AV stream (sync-locked): picture + sound (R green, L orange)'],stdin=subprocess.PIPE,bufsize=0)
    aud=None if A.mute else subprocess.Popen(['/opt/homebrew/bin/ffmpeg','-hide_banner','-loglevel','error','-f','s16le','-ar',str(FS),'-ch_layout','stereo','-i','-','-ar','48000','-f','audiotoolbox','-'],stdin=subprocess.PIPE,bufsize=0)   # macOS sound output (ffplay went silent after a second)
    # The sound player gets a steady feed at exactly FS samples a second from its own thread (silence when the
    # stream has none ready, at most 0.4 s queued): fed straight from the frame loop it went silent after a few seconds.
    import threading,collections
    abuf=collections.deque(); alen=[0]; alock=threading.Lock(); astat=[0,0]          # padded samples, dropped samples
    def feeder():
        t0=time.time(); sent=0; started=False; cur=b''
        while aud and aud.poll() is None:
            due=int((time.time()-t0)*FS)-sent
            if due<240: time.sleep(0.004); continue
            out=b''
            with alock:
                if not started and alen[0]>=FS//8: started=True
                while alen[0]>FS*4//10: alen[0]-=len(abuf.popleft())//4; astat[1]+=1    # too far behind: drop the oldest piece
                if started:
                    while len(out)<due*4 and (cur or abuf):
                        if not cur: cur=abuf.popleft()
                        take=cur[:due*4-len(out)]; cur=cur[len(take):]; out+=take; alen[0]-=len(take)//4
                    if len(out)<due*4 and not abuf: started=False                         # ran dry: refill before playing on
            pad=due*4-len(out); astat[0]+=pad//4
            try: aud.stdin.write(out+bytes(pad))
            except (BrokenPipeError,ValueError): return
            sent+=due
    if aud: threading.Thread(target=feeder,daemon=True).start()
    atexit.register(lambda: [p.terminate() for p in (grab,vid,aud) if p])     # no helper windows left behind
else: src=open(A.file,'rb'); aud=None

def rebuild(coarse,tol,low,st):
    """16-bit samples from a coarse estimate (+-tol) and an estimate of the low byte: the value with that low byte nearest to
    the straight-line prediction from the last two samples, kept within tol of the coarse value."""
    out=np.empty(len(coarse),np.int32); p1,p2=st; co=coarse.tolist(); lo=low.tolist()
    for i in range(len(co)):
        pred=int(min(max(2*p1-p2,co[i]-tol),co[i]+tol)); v=pred-((pred-int(lo[i])+128)%256-128)
        out[i]=v; p2=p1; p1=v
    st[0],st[1]=p1,p2; return np.clip(out,-32768,32767)
from sounddec import SoundDecoder
DEC=SoundDecoder(_m)

rowend=[]
store=np.zeros((2*NL+1)*LW*3,np.uint8); flat=store.reshape(-1,3); fields=store[:2*NL*LW*3].reshape(2,NL,LW,3); out=np.zeros((H+STRIP,W,3),np.uint8)
VBL=np.zeros(2*NL+1,bool)                                                  # --flags: which lines are vertical blanking
# lock state carried from one captured frame to the next
prevL=38; col0=0; row=0; fld=0; prev49=False; lens=[]; inter=False
lastcrc=None; ndup=0; n=0; na=0; nlines=0; badlines=0; nfields=0; badfields=0; t0=time.time(); tl=t0; wavs=[]; lvn=0; lvl=lvr=0.0
R=L_=np.zeros(1,np.int16)
while True:
    RD=FB//A.raw if A.raw else FB
    b=src.read(RD)
    if len(b)<RD: break
    crc=0 if A.raw else zlib.crc32(b)
    if crc==lastcrc and not A.raw: ndup+=1; continue          # the capture repeats a frame a few times a second: skip (would double sound)
    lastcrc=crc
    g=np.frombuffer(b,np.uint8); Y1=g[2::4]
    e=np.nonzero(Y1>=30)[0]; y1=Y1[e]
    kind=np.where(y1>110,2,np.where(y1>=54,1,0)).astype(np.uint8)        # 0 picture, 1 sound, 2 header
    for h in np.nonzero(kind==2)[0]: kind[h+1:h+6]=2
    ya=g[0::4][e]; cb=g[1::4][e]; cr=g[3::4][e]
    # ---- sound
    am=kind==1
    if am.any():
        Ls,Rs=DEC.decode(ya[am],cb[am],cr[am],y1[am])      # sounddec.py: left, right as 16-bit samples
        R=(Rs>>8).astype(np.int16); L_=(Ls>>8).astype(np.int16); na+=len(R)
        pcm=np.empty((len(R),2),'<i2'); pcm[:,0]=Rs if A.mono else Ls; pcm[:,1]=Rs; lvn+=len(Rs); lvl+=float((Ls.astype(np.float64)**2).sum()); lvr+=float((Rs.astype(np.float64)**2).sum())
        if aud:
            with alock:
                abuf.append(pcm.tobytes()); alen[0]+=len(pcm)
        if A.wav: wavs.append(pcm)
        if live and apq is not None:
            try: apq.put_nowait(pcm.tobytes())
            except Exception: pass     # nobody reading (yet): drop
    # ---- picture, placed by the sync flags
    pm=kind==0; lv=y1[pm].astype(np.int16); m=len(lv)
    if m:
        rgb=LUT[(ya[pm].astype(np.int64)<<16)|(cb[pm].astype(np.int64)<<8)|cr[pm]]
        sm=lv>=47; sm[1:]&=lv[:-1]<45; sm[0]&=prevL<45                  # line starts
        st=np.nonzero(sm)[0]; ln=np.cumsum(sm)                           # ln = 0 before this frame's first line start
        col=np.arange(m)+col0
        if len(st): col=np.where(ln>0,np.arange(m)-st[np.maximum(ln-1,0)],col)
        rows=np.empty(len(st)+1,np.int32); flds=np.empty(len(st)+1,np.int8); rows[0]=row; flds[0]=fld
        v49=(lv[st]==49).tolist(); sp=np.diff(st); nlines+=len(sp); badlines+=int((sp!=LW).sum())
        for j in range(len(st)):
            if v49[j] and not prev49:                                    # first vertical-sync line: a new field starts here
                flen=row+1; nfields+=1
                if flen in (262,263):
                    lens.append(flen); del lens[:-8]
                    inter=262 in lens                                    # 240p fields are always 263 lines; 480i alternates 263 / 262
                    fld=(1 if flen==263 else 0)^(1 if A.swap else 0) if inter else 0
                else: badfields+=1
                row=0
            else: row+=1
            prev49=v49[j]; rows[j+1]=row; flds[j+1]=fld
        base=(flds.astype(np.int64)*NL+np.minimum(rows,NL))*LW                 # flat index of each line's first sample (row NL = spare row)
        ix=base[ln]+np.minimum(col,LW-1)
        if A.flags:
            slot=ix//LW; c=ix%LW; vis=(c>=114)&(c<754); porch=((c>=96)&(c<114))|(c>=754)
            VBL[slot[porch&(lv==39)]]=True; VBL[slot[porch&(lv==38)]]=False     # a blank line's porches read 06, a picture line's 04
            rgb[(lv==38)&~vis]=FLAGCOL['hblank']; rgb[(lv==38)&vis&VBL[slot]&(rgb.max(1)<8)]=FLAGCOL['vblank']; rgb[lv==39]=FLAGCOL['both']
            rgb[lv==42]=FLAGCOL['burst']; rgb[(lv==40)|(lv==41)|((lv>=43)&(lv<=45))]=FLAGCOL['eq']
            rgb[lv==46]=FLAGCOL['vsync']; rgb[(lv==47)|(lv==48)]=FLAGCOL['hsync']; rgb[lv==49]=FLAGCOL['vhsync']
        flat[ix]=rgb
        prevL=int(lv[-1]); col0=int(col[-1])+1
    if A.raw and A.nowin and pipef and not inter:      # rows as they arrive: the picture after every piece, nothing else
        try: pipef.write(np.ascontiguousarray(fields[0][18:258,112:752]).tobytes())
        except BrokenPipeError: break
        n+=1; now=time.time()
        if now-tl>=5:
            print('%.0f s: %d pieces (%.0f a second), 240p, lines %d (not 773 long: %d), fields %d (odd length: %d), sound %.0f samples/s'%(now-t0,n,n/(now-t0),nlines,badlines,nfields,badfields,na/(now-t0)),flush=True); tl=now
        continue
    # ---- compose: weave the two fields (480i) or show each line twice (240p)
    if inter: out[0:H:2]=fields[0][:,X0:X1]; out[1:H:2]=fields[1][:,X0:X1]
    else: out[0:H:2]=fields[0][:,X0:X1]; out[1:H:2]=fields[0][:,X0:X1]
    sp_=out[H:]; sp_[:]=18; sp_[STRIP//4]=40; sp_[3*STRIP//4]=40
    for ch,(c0,colr) in ((R,(STRIP//4,(90,255,90))),(L_,(3*STRIP//4,(255,170,60)))):
        xx=np.arange(W); v=ch[(xx*len(ch)//W)]; y=np.clip(c0-(v*(STRIP//4-1))//128,0,STRIP-1); sp_[y,xx]=colr
    n+=1
    if live:
        if pipef and not inter:
            rowend.append(int(rows[-1]))      # the N64 line the stream had reached when this HDMI frame ended
            try: pipef.write(np.ascontiguousarray(fields[0][18:258,112:752]).tobytes())
            except BrokenPipeError: break
        try: vid.stdin.write(out.tobytes())
        except BrokenPipeError: break
        now=time.time()
        if now-tl>=5:
            if rowend:
                re_=np.array(rowend); print('HDMI frame ended at N64 line: min %d median %d max %d; inside the picture (18-257) %d of %d'%(re_.min(),np.median(re_),re_.max(),((re_>=18)&(re_<258)).sum(),len(re_)),flush=True); rowend.clear()
            print('%.0f s: %d frames (%.1f fps), repeats skipped %d, %s, lines %d (not 773 long: %d), fields %d (odd length: %d), sound %.0f samples/s (last 5 s: %d samples, level L %.0f R %.0f; silence filled in %d, pieces dropped %d)'%(now-t0,n,n/(now-t0),ndup,'480i' if inter else '240p',nlines,badlines,nfields,badfields,na/(now-t0),lvn,(lvl/max(lvn,1))**.5,(lvr/max(lvn,1))**.5,astat[0] if aud else 0,astat[1] if aud else 0),file=sys.stderr,flush=True); tl=now; lvn=0; lvl=lvr=0.0
            if A.snap:
                from PIL import Image; Image.fromarray(out).resize((W*3//2,(H+STRIP)*3//2),Image.NEAREST).save(A.snap)
print('%d frames, repeats skipped %d, %s, lines %d (not 773 long: %d), fields %d (odd length: %d), sound samples %d'%(n,ndup,'480i' if inter else '240p',nlines,badlines,nfields,badfields,na),file=sys.stderr)
if A.png:
    from PIL import Image; Image.fromarray(out).resize((W*3//2,(H+STRIP)*3//2),Image.NEAREST).save(A.png)
if A.wav and wavs:
    import wave; w=wave.open(A.wav,'wb'); w.setnchannels(2); w.setsampwidth(2); w.setframerate(FS); w.writeframes(np.concatenate(wavs).tobytes()); w.close()
