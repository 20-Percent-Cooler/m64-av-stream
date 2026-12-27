"""Live viewer for the ModRetro M64 AV-adapter HDMI stream, locked on the stream's own sync flags (240p and 480i).

Capture card MS2131 through rawgrab (uncompressed 4:2:2). Card setup, set here and restored on exit: pass-through, input
select 0xF030=0x00 with the card's colour conversion 0xF039=0x04. Per HDMI pixel pair that gives Y,Cb,Cr of pixel A (the
three data bytes, converted) and Y of pixel B = (1225*tag + 467*flags + 256) >> 12:
    0 no data | 38..49 picture sample (tag 0x80; the level tells the sync flags) | 54..110 sound sample | >110 frame header
Picture: convlut.npy turns Y,Cb,Cr back into the N64's 7-bit R,G,B. With 7-Bit Color off in the M64's menu the stream can carry
8-bit colour; that is seen by itself (about half of such colours give values no 7-bit colour gives) and convlut8.npy is used:
then a colour can be one step of 255 off. Both tables: mklut.py.
Lock: a line starts where the flag level rises from < 45 to >= 47 (horizontal sync begins; 773 samples a line); a field starts
at the first line whose sync start has level 49 (vertical sync). Fields of 263 and 262 lines in turn = 480i (woven into 526
rows); always 263 = 240p (each line shown twice). Nothing depends on the frame header or on a fixed frame length, so a lost
or repeated capture frame disturbs at most the field it falls in.
Sound: the four sound bytes come through the conversion only approximately. Live, soundlive.c (if built) works out most of them again
from the samples around them; without it, and with --file, sounddec.py's quicker guess is used, which has static. Not bit exact
(avview2.py in tag mode gives exact bytes).
usage: avview4.py [--file conv-grab.raw] [--png out.png] [--snap live.png] [--wav out.wav] [--mute] [--swap] [--full]"""
import sys,os,subprocess,argparse,time,zlib,atexit,signal,queue,numpy as np
ap=argparse.ArgumentParser()
ap.add_argument('--file'); ap.add_argument('--png'); ap.add_argument('--snap'); ap.add_argument('--snapevery',type=float,default=5,metavar='SEC'); ap.add_argument('--wav'); ap.add_argument('--mute',action='store_true')
ap.add_argument('--mono',action='store_true',help='play the right channel in both ears (the left is approximate in this card mode and crackles)')
ap.add_argument('--swap',action='store_true',help='480i: swap which field goes on the upper rows')
ap.add_argument('--noweave',action='store_true',help='480i: start with No Weave: only the newest field, each line twice, instead of two fields woven together: no combing on what moves. Loses nothing when the M64\'s Forced Progressive is on (both fields carry the same lines), half the lines when it is off. The window\'s menu Picture (command-5) switches it at any time; snapshots follow it, recordings don\'t')
ap.add_argument('--film',action='store_true',help='480i: start in Film Mode, for programs that draw 30 (or 24) whole pictures a second: a pair of fields is only shown when both come from the same picture, so all 480 lines without combing. A pair that combs more than the one before it is skipped. No help when every field is a new moment (60 a second): use No Weave. The window\'s menu Picture (command-6) switches it at any time')
ap.add_argument('--full',action='store_true',help='show the whole 773-sample line (sync and blanking included)')
ap.add_argument('--flags',action='store_true',help='with the whole line: colour everything outside the picture by its sync flags (see FLAGCOL)')
ap.add_argument('--apipe',metavar='PATH',help='write the decoded sound (s16le stereo, at the stream\'s own rate) to PATH, e.g. a FIFO a streamer reads; opened and written from its own thread, dropped if nobody reads it')
ap.add_argument('--pipe',metavar='PATH',help='240p: also write each decoded picture (640x240 rgb24: samples 112-751 of field lines 18-257) to PATH, e.g. a FIFO read by a streamer; --mute and no window if PATH is given with --nowin')
ap.add_argument('--raw',type=int,default=0,metavar='K',help='read the card straight from USB (uvcraw, not the camera framework: less delay) and decode in pieces of 1/K of an HDMI frame: the window (or with --pipe the picture) is brought up to date after every piece. See --usb')
ap.add_argument('--usb',metavar='DIR',help='with --raw: read from a uvcraw that is already running (as root, which macOS wants for taking the card): sudo uvcraw --serve --card conv --backlog 64 --pack -k 2 -f 2 -r 1 -o DIR/data --ctl DIR/ctl, both FIFOs. It stays up between viewers; echo quit > DIR/ctl ends it')
ap.add_argument('--recdir',metavar='DIR',help='with --usb / --raw: signal USR1 starts and stops a recording of the stream as it arrives (picture and sound, about 50 MB/s, 15 minutes at most) in DIR; m64rec.py makes a video of it. No hand-over checks meanwhile')
ap.add_argument('--crt',action='store_true',help='start with the CRT look (needs viewwin built; the window\'s menu Picture, command-1 / command-2, switches it at any time). Only the window: snapshots, --pipe and recordings stay unfiltered')
ap.add_argument('--exact',action='store_true',help='exact sound of a game set to mono, from the card\'s mode 0xF030=06 (exactmono.py): no red in the picture (green stands in), no buttons, no hand-over checks; not with --raw / --usb')
ap.add_argument('--pal',action='store_true',help='start set up for PAL: 794 samples a line, 313 lines a field, 50 fields a second. Live it changes between PAL and NTSC by itself (not with --exact, --pipe, --usb, --flags, --wav)')
ap.add_argument('--nowin',action='store_true',help='no viewer window (with --pipe)')
ap.add_argument('--data',action='store_true',help='show the raw data live below the picture: the header entries, and what changes outside the picture (blank samples, flags, empty slots)')
ap.add_argument('--nopad',action='store_true',help='no controller below the picture (the "handed over" message still shows)')
A=ap.parse_args(); noweave=[A.noweave]; film=[A.film]
if A.film and A.noweave: ap.error('--film or --noweave, not both')
if A.usb and not A.raw: A.raw=2
if A.exact and A.raw: ap.error('--exact reads the card through the camera system: not with --raw / --usb')
if A.pal and (A.exact or A.pipe or A.flags): ap.error('--pal: not with --exact, --pipe or --flags')
CARD=(0x06,0x00) if A.exact else (0x00,0x04)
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
HERE=os.path.dirname(os.path.abspath(__file__)); FB=1920*1080*2; LW,NL=(794,313) if A.pal else (773,263); STRIP=48; SND=48      # STRIP: everything below the picture; SND: the sound part of it
X0,X1=(0,LW) if A.full else (126,782) if A.pal else (106,762)          # visible picture = samples 114..753 (PAL 134..773) after the start of horizontal sync
W=X1-X0; H=2*NL
import padview,srcinfo
if not A.nopad: STRIP+=padview.PADH
DATH=84 if A.data else 0; STRIP+=DATH; hraw=None; dtxt=None; dref=None; dlast=None; empt=0; nf=0
PADS={}; BANNER=padview.banner(W); pad=None; padt=0.0
LUT=np.load(os.path.join(HERE,'convlut.npy')).reshape(-1,3); LUT=np.c_[LUT,np.zeros(len(LUT),np.uint8)].view(np.uint32).ravel()      # R G B 0 as one number: looked up and stored in one go                    # build once with mklut.py
LUT7=LUT; LUT8=SEV=None; bits=7; bitu=np.zeros(0,np.int64); bitn=bitv=0      # SEV: 1 where a 7-bit colour gives this value; bitu: the different values seen, in bitn pieces; bitv: votes for a change
if not A.exact:
    try: LUT8=np.load(os.path.join(HERE,'convlut8.npy')).reshape(-1,4); SEV=LUT8[:,3].copy(); LUT8[:,3]=0; LUT8=LUT8.view(np.uint32).ravel()
    except FileNotFoundError: print('8-bit colour is shown rounded: run tools/mklut.py 8 once (makes convlut8.npy)',file=sys.stderr,flush=True)
_m=np.loadtxt(os.path.join(HERE,'..','data','convint.txt'))        # the card's conversion (see mklut.py), here as real numbers for the sound bytes
CM=np.c_[_m[:9].reshape(3,3)/4096.0,[(_m[9]-2048)/4096.0,128+(_m[10]-2048)/4096.0,128+(_m[11]-2048)/4096.0]]; CI=np.linalg.inv(CM[:,:3]).astype(np.float32); CC=CM[:,3].astype(np.float32)
import soundrate
if A.pal: soundrate.PCLK=49656530/3178*794                                   # PAL video clock: 3,178 clocks and 794 samples a line
from soundrate import SpacingRate,Resampler,PCLK,bridge
METER=SpacingRate(); npos=0; RES=Resampler(auto=True)                                 # the game sets the sound rate: measured from the stream
live=not A.file
if live:
    sys.path.insert(0,os.path.dirname(os.path.abspath(__file__))); import cardctl
    def setcard(f030,f039):
        if A.raw: tell('setup'); return                                 # uvcraw holds the card: it writes the registers
        c=cardctl.Card()
        # the whole pass-through setup (as rawmode.py on), then the input select and conversion: a console restart undoes it
        for a,v in ((0xF6B0,0x00),(0xF6BE,0x11),(0xF6BF,0x11),(0xF65C,0x10),(0xF65E,0x10),(0xF600,0x80),(0xF030,f030),(0xF039,f039)):
            try: c.wr(a,v)
            except OSError: pass
        c.close()
    def tell(cmd):
        try: grab.stdin.write((cmd+'\n').encode()); grab.stdin.flush()
        except (OSError,ValueError): pass                                # uvcraw has gone: the frame loop says so
    import threading
    clock_=threading.Lock()
    def resetup():     # from the helper threads: one at a time, and a card that is not there is no reason to stop
        with clock_:
            try: setcard(*CARD)
            except Exception as x: print('card not set up: %s'%x,file=sys.stderr,flush=True)
    # Are the controls handed over (header entry A4, A blue = 01)? This card mode reads 01 as 00, so the card goes to the exact mode
    # (0xF030 = 04) for a moment: while left + right shoulder + Z + Start are held, at the start, and when the signal comes back.
    # The frame loop holds the last picture meanwhile. peek[0]: 0 no, 1 exact mode asked for, 2 going back; hand[0]: None = not known.
    peek=[0]; hand=[None]; seen=threading.Event(); four=[0.0,0.0,False,None];     # four: held since, last seen, checked during this hold, state before it
    due=[time.time()+4.5]; tries=[0]
    def switch(f030,f039):
        if A.raw: tell("exact" if f030 else "conv"); return
        c=cardctl.Card()
        try:
            for a,v in ((0xF039,f039),(0xF030,f030)):
                try: c.wr(a,v)
                except OSError: pass
        finally: c.close()
    def look():
        t=time.time(); old=hand[0]; seen.clear(); peek[0]=1
        with clock_:
            for f030,f039 in ((0x04,0x00),(0x00,0x04)):
                try: switch(f030,f039)
                except Exception as x: print('hand-over check: %s'%x,file=sys.stderr,flush=True)
                if f030: ok=seen.wait(0.5); peek[0]=2; tb=time.time()
        while peek[0] and time.time()-tb<0.7: time.sleep(0.01)
        peek[0]=0; print('%.2f s: hand-over: %s (picture held %.0f ms)'%(time.time()-t0,('ON' if hand[0] else 'off') if ok else 'not read',(time.time()-t)*1000),file=sys.stderr,flush=True)
        if ok: tries[0]=0
        else:                                                               # try again twice, not for ever: each try holds the picture
            hand[0]=None; tries[0]+=1
            if tries[0]<3: due[0]=time.time()+3
            else: tries[0]=0
    if not A.raw: setcard(*CARD); atexit.register(setcard,0x02,0x00)
    signal.signal(signal.SIGTERM,lambda *a: sys.exit(0))
    class Server:                                                            # --usb: the running uvcraw, used like a child process
        def __init__(s,d):
            try: s.stdin=os.fdopen(os.open(d+'/ctl',os.O_WRONLY|os.O_NONBLOCK),'wb')
            except OSError as x: sys.exit('no uvcraw is reading %s/ctl (%s): start it first, see --usb in --help'%(d,x.strerror))
            s.stdout=open(d+'/data','rb',buffering=1<<20)
        def poll(s): return None
        def terminate(s): tell('conv')
    grab=Server(A.usb) if A.usb else subprocess.Popen([HERE+'/uvcraw','--serve','--ctl','-','--card','conv','--backlog','64','--pack','-k',str(A.raw),'-f','2','-r','1'] if A.raw else [HERE+'/rawgrab','-','0'],stdin=subprocess.PIPE if A.raw else None,stdout=subprocess.PIPE,bufsize=1<<20 if A.raw else 1<<24); src=grab.stdout   # buffered: read(n) waits for all n bytes
    import threading as _t0
    def again():      # opening the card's video can switch its sharpening back on (0xF6B0; seen after a replug): set it up again once video runs
        for w in (1.0,2.0): time.sleep(w); resetup()
    _t0.Thread(target=again,daemon=True).start()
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
    WIN=HERE+'/viewwin'      # own window (viewwin.swift), if built: ffplay pauses or quits on a key press
    TITLE='M64 AV stream (sync-locked): picture + sound (R green, L orange)'
    # The window can filter the game's picture (samples 112-751 of field lines 18-257) if it knows after each picture what it is: 0 not the game, 1 240p, 2 480i.
    import soundlive; SLIB=soundlive.load(); repair=[bool(SLIB),True]       # the sound repair (soundlive.c), if built
    TAG=not A.nowin and os.path.exists(WIN) and subprocess.run([WIN,'--tagged'],stdout=subprocess.DEVNULL).returncode==0
    if A.crt and not TAG: print('no CRT look: build tools/viewwin.swift first (its first lines say how)',file=sys.stderr,flush=True)
    INFO=os.pipe(); info=threading.Event(); smode=[None]      # INFO: what the window's menu Source shows goes through here, about once a second, while that window is open
    WOPT=(['tagged',('area=6,48,640,576' if A.pal else 'area=%d,36,640,480'%(112-X0))]+(['crt'] if A.crt else [])+['weave','info=%d'%INFO[0]]+(['noweave'] if A.noweave else [])+(['film'] if A.film else [])+([] if A.mute else ['sound']+(['repair'] if SLIB and not A.exact else []))) if TAG else []
    vid=subprocess.Popen(['/bin/cat'],stdin=subprocess.PIPE,stdout=subprocess.DEVNULL) if A.nowin else subprocess.Popen([WIN,str(W),str(H+STRIP),'1.5',TITLE]+WOPT,stdin=subprocess.PIPE,stdout=subprocess.PIPE if TAG else None,bufsize=0,pass_fds=(INFO[0],)) if os.path.exists(WIN) else subprocess.Popen(ff+['-f','rawvideo','-pixel_format','rgb24','-video_size','%dx%d'%(W,H+STRIP),'-framerate','60','-i','-',
        '-vf','scale=%d:%d:flags=neighbor'%(W*3//2,(H+STRIP)*3//2),'-window_title',TITLE],stdin=subprocess.PIPE,bufsize=0)
    own=os.path.exists(HERE+'/sndplay')
    def player(): return subprocess.Popen([HERE+'/sndplay'] if own else ['/opt/homebrew/bin/ffmpeg','-hide_banner','-loglevel','error','-f','s16le','-ar','48000','-ch_layout','stereo','-i','-','-f','audiotoolbox','-'],stdin=subprocess.PIPE,bufsize=0)   # macOS sound output (ffplay went silent after a second)
    os.close(INFO[0]); aud=None if A.mute else player()
    # Never leave an old picture standing: after 0.3 s without N64 lines (signal lost, card repeating one frame, or card
    # silent) this thread shows a notice, and sets the card up again after 0.5 s and then every 1.5 s (a console restart puts
    # 0xF039 back to 0xA4). alive[0] is the time of the last captured frame that held a good number of N64 lines.
    vlock=threading.Lock(); alive=[time.time()+2.0]; lost=[False]
    def notice():
        from PIL import Image,ImageDraw,ImageFont
        im=Image.new('RGB',(W,H+STRIP),(0,0,60)); d=ImageDraw.Draw(im)
        for y,z,t in ((H//2-40,40,'NO N64 SIGNAL'),(H//2+15,20,'waiting for the console, setting the card up again')):
            f=ImageFont.load_default(size=z); d.text(((W-d.textlength(t,font=f))/2,y),t,font=f,fill=(255,255,255))
        return im.tobytes()+(b'\0' if TAG else b'')
    def watch():
        pic=notice(); again_at=0
        while vid.poll() is None:
            time.sleep(0.05); now=time.time(); gap=now-alive[0]
            if gap<0.3:
                if lost[0]:
                    lost[0]=False; due[0]=now+1.5
                    with alock: RES.settle()                                # the first moments after a reset are uneven: no reason for a longer sound delay
                    print('%.1f s: N64 lines are back'%(now-t0),file=sys.stderr,flush=True)
                continue
            if not lost[0]: lost[0]=True; again_at=alive[0]+0.5; print('%.1f s: no N64 lines: notice shown'%(now-t0),file=sys.stderr,flush=True)
            with vlock:
                try: vid.stdin.write(pic)
                except (BrokenPipeError,ValueError): return
            if now>=again_at: print('%.1f s: card set up again'%(now-t0),file=sys.stderr,flush=True); resetup(); again_at=time.time()+1.5
    # The window gets its pictures from its own thread, always the newest one: a window that is slow to take a picture must not
    # hold up the reading (the data waiting behind it would be lag).
    newest=[None]; fresh=threading.Event(); gone=[False]
    def shower():
        while True:
            fresh.wait(); fresh.clear(); p=newest[0]
            if lost[0]: continue
            with vlock:
                try: vid.stdin.write(p)
                except (BrokenPipeError,ValueError): gone[0]=True; return
    threading.Thread(target=shower,daemon=True).start()
    def snapper(a):    # its own thread: saving a picture must not hold up the next one
        from PIL import Image
        Image.fromarray(a).resize((W*3//2,(H+STRIP)*3//2),Image.NEAREST).save(A.snap+'.part','PNG',compress_level=1); os.replace(A.snap+'.part',A.snap)
    # The sound player gets a steady 48,000 samples a second from its own thread (silence when the stream has none
    # ready, at most 0.4 s queued): fed straight from the frame loop it went silent after a few seconds.
    alock=threading.Lock(); ears=np.ones(2,np.float32); gain=np.ones(2,np.float32)      # ears: left and right on (1) or off (0), from the window's menu Sound; gain: what plays now
    def listen():
        for l in vid.stdout:
            f=l.split()
            if len(f)==2 and f[0]==b'noweave': noweave[0]=f[1]==b'1'; print('%.1f s: no weave: %s'%(time.time()-t0,'on' if noweave[0] else 'off'),file=sys.stderr,flush=True); continue
            if f==[b'askcard']: asked.set(); continue
            if len(f)==2 and f[0]==b'info': info.set() if f[1]==b'1' else info.clear(); continue
            if len(f)==2 and f[0]==b'film': film[0]=f[1]==b'1'; print('%.1f s: film mode: %s'%(time.time()-t0,'on' if film[0] else 'off'),file=sys.stderr,flush=True); continue
            if len(f)<3 or f[0]!=b'sound': continue
            ears[:]=[f[1]==b'1',f[2]==b'1']; repair[:]=[x==b'1' for x in (f[3:]+[b'0',b'0'])[:2]]; print('%.1f s: sound: left %s, right %s, repair %s, mono trick %s'%(time.time()-t0,*('on' if e else 'off' for e in (*ears,*repair))),file=sys.stderr,flush=True)
    if vid.stdout: threading.Thread(target=listen,daemon=True).start()
    # Asking the card for its registers (25 questions, 0.3 s) costs picture: 23 broken fields in 20 s when it was done every 2 s, 1 without. So it is
    # asked once after the start and once when a lost signal is back, as often as it likes while there is none, and when the window's menu says so.
    asked=threading.Event(); card=[None,None,'']
    def askcard():
        u=srcinfo.usb(); k=None
        if not A.raw and u is not None:                                  # uvcraw holds the card
            with clock_:
                try:
                    c=cardctl.Card()
                    try: k=srcinfo.read(c)
                    finally: c.close()
                except Exception: pass
        card[:]=[u,k,time.strftime('%H:%M:%S')]
    def asker():
        time.sleep(3.3); askcard(); gone_=False
        while True:
            hit=asked.wait(2); asked.clear()
            if lost[0]: gone_=True; askcard()
            elif gone_: gone_=False; time.sleep(1); askcard()
            elif hit: askcard()
    def informer():      # the window about the source: what the card said last, and the stream's own numbers
        was=None
        while True:
            if not info.is_set(): was=None; info.wait()
            u,k,at=card; now=time.time(); cur=(now,n,ndup,nfields,nlines,badlines,na,badfields); d=[a-b for a,b in zip(cur,was)] if was else None; was=cur
            o=(srcinfo.rows(u,k,CARD,at) if at else [('#','Capture card','',''),('-','Card','being asked','')])+[('#','N64 stream','','')]; add=lambda *r: o.append((*r,'')[:4])
            if lost[0]: add('bad','Stream','no N64 lines','Is the name right? Then restart the M64: it only looks at the name when it starts.')
            elif d:
                s=max(d[0],.1); std,fl='PAL' if A.pal else 'NTSC','%d and %d'%(NL,NL-1) if inter else '%d'%NL
                add('ok','Stream','locked, %s %s'%(std,'480i' if inter and not A.pal else '576i' if inter else '288p' if A.pal else '240p'))
                add('-','Fields','%.1f a second, %s lines of %d samples'%(d[3]/s,fl,LW)); add('-','Picture','640 x %d samples'%((576 if A.pal else 480) if inter else (288 if A.pal else 240)))
                add('-','Colour','green stands in for red (exact sound)' if A.exact else '%d bits%s'%(bits,', so the M64\'s 7-Bit Color is off' if bits==8 else ''))
                add('-','Sound','none now' if not d[6] else '%.0f samples a second%s'%(METER.rate or 0,'' if smode[0] is None else ', mono' if smode[0] else ', stereo'))
                if RES.on and not A.mute: add('-','Sound delay','%.0f ms in this window: %.0f waiting, %s in the player'%(RES.TARGET*1000+(24 if own else 370),RES.TARGET*1000,'about 24' if own else 'up to 370 (build tools/sndplay.c)'))
                c_=[str(i+1) for i,p in enumerate((pad or ())[:4]) if p]; add('-','Controllers',', '.join(c_) if c_ and now-padt<2 else 'none seen')
                if hand[0] is not None: add('-','Controls','handed over, the game gets none (left + right shoulder + Z + Start switches this)' if hand[0] else 'with the game')
                o.append(('#','Capture','',''))
                rate=(d[1]+d[2])/s; add('ok' if rate>57 else 'bad','Pictures from the card','%.0f a second, %.0f of them repeats'%(rate,d[2]/s) if not A.raw else '%.0f pieces a second'%rate,'' if rate>57 else 'The Mac or the USB link can\'t keep up: close other programs, try another port.')
                odd=d[5]; add('ok' if odd<=2*s else 'bad','Damaged lines','%d of %d'%(odd,d[4]),'' if odd<=2*s else 'A few are normal when the picture mode changes; many mean lost data.')
                add('-','Shown as','No Weave' if inter and noweave[0] else 'Film Mode' if inter and film[0] else 'both fields woven' if inter else 'every line twice')
            try: os.write(INFO[1],srcinfo.text(o).encode())
            except OSError: return
            time.sleep(1)
    if TAG: threading.Thread(target=asker,daemon=True).start(); threading.Thread(target=informer,daemon=True).start()
    def eared(o):      # over 5 ms, so that it doesn't click
        want=ears.copy()
        if (gain==1).all() and (want==1).all(): return o
        g=gain+(want-gain)*np.minimum(np.arange(1,len(o)+1)/240,1)[:,None].astype(np.float32); gain[:]=g[-1]
        return np.rint(o*g).astype('<i2')
    def feeder():
        global aud
        t0=t00=tlate=time.time(); sent=late=0
        while aud and aud.poll() is None:
            due=int((time.time()-t0)*48000)-sent
            if due<240: time.sleep(0.004); continue
            if due>14400: late+=1                                       # the player held us up for 0.3 s
            elif time.time()-tlate>10: late=0; tlate=time.time()
            if late>=5:                                                 # and again and again: it can start in a state where it never keeps up
                print('%.1f s: sound player too slow: started again'%(time.time()-t00),file=sys.stderr,flush=True)
                aud.kill(); aud=player(); late=0; tlate=t0=time.time(); sent=0; continue
            with alock: o=RES.pull(due,METER.rate)
            o=eared(o)
            try: aud.stdin.write(o.tobytes())
            except (BrokenPipeError,ValueError): return
            sent+=due
    if aud: threading.Thread(target=feeder,daemon=True).start()
    # Sound gets its own thread: repaired (soundlive.c, about 1 ms for 8 ms of sound, up to 448 samples later) or as sounddec.py makes it.
    # In: the sound entries of a piece (None: it has none), their places in picture samples, and the place where the piece ends. While the sound stands
    # still the console sends none, but the picture samples go on: they say how long the pause is, and it is filled as it happens.
    sndq=queue.Queue(maxsize=100)
    def atrest(y,still):      # the card's conversion shows 0 and 257 (or 255, 256) alike, and the repair takes what fits the curve. Before a pause it is 0: else the whole pause would stand at 257
        return np.where((np.abs(np.abs(y)-256)<=1)&still[:,None],0,y).astype(y.dtype)
    def sounder():
        global R,L_,lvn,lvl,lvr
        F=soundlive.LiveFix(SLIB,_m) if SLIB else None; fixing=False; same=None; wait=np.zeros(0); lastat=None; tail=np.zeros((0,2)); q=None      # wait: the places of the sounds not played yet
        while True:
            q=sndq.get()
            pend=None
            if isinstance(q,tuple) and len(q)==3:
                q,sat_,pend=q
                if q is not None: wait=np.r_[wait,sat_]
            if isinstance(q,tuple): pcm=np.repeat(q[0][:,None],2,1)            # --exact: finished samples
            elif q is None:
                pcm=np.zeros((0,2),np.int16)
                if len(wait) and pend-wait[-1]>.01*PCLK:
                    if fixing: pcm=F.push(np.zeros((0,4),np.uint8),True)      # 10 ms without sound: give out what is held back
            else:
                old=np.zeros((0,2),np.int16)
                if fixing and not repair[0]: old=F.push(np.zeros((0,4),np.uint8),True)
                fixing=repair[0]
                if F: F.usemono(repair[1])
                pcm=F.push(q) if fixing else np.concatenate((old,np.stack(DEC.decode(q[:,0],q[:,1],q[:,3],q[:,2]),1).astype(np.int16)))
            if fixing and pend is not None and METER.R and len(wait)>len(pcm) and pend-wait[len(pcm)]>soundlive.AHEAD*METER.R+.015*PCLK:      # nearly silent: few sounds are sent, and those held back would wait for seconds
                pcm=np.concatenate((pcm,F.push(np.zeros((0,4),np.uint8),True)))
            if len(pcm) and not A.exact:                                                 # the ones the console left out: put in, so that they neither click nor pull the sound together
                w,wait=wait[:len(pcm)],wait[len(pcm):]
                if METER.R and len(w)==len(pcm):
                    miss=np.rint(np.diff(np.r_[w[0]-METER.R if lastat is None else lastat,w])/METER.R).astype(np.int64)-1; pcm=atrest(pcm,np.r_[miss[1:],0]>=32); raw=pcm; pcm=np.clip(np.rint(bridge(pcm,miss,tail,2000)),-32768,32767).astype(np.int16); tail=np.r_[tail,raw][-2:]
                if len(w): lastat=w[-1]
            if q is None and pend is not None and len(wait) and pend-wait[-1]>.01*PCLK: wait=wait[:0]      # nothing is held back any more
            if pend is not None and lastat is not None and METER.R and not len(wait) and len(tail):      # a pause: the last value goes on, to 2 ms before the end of the piece
                k=min(int((pend-.002*PCLK-lastat)/METER.R),48000)
                if k>0: hold=np.repeat(np.clip(np.rint(atrest(tail[-1:],np.array([k>=32]))),-32768,32767),k,0).astype(np.int16); pcm=np.concatenate((pcm,hold)); lastat+=k*METER.R; tail=hold[-2:] if k>1 else np.r_[tail,hold][-2:]
            if not len(pcm): continue
            if fixing and not A.exact and F.mono()!=same and np.abs(pcm).max()>300: same=smode[0]=F.mono(); print('%.1f s: sound: %s'%(time.time()-t0,'mono, repaired as such' if same else 'repaired as stereo'),file=sys.stderr,flush=True)
            if A.mono: pcm=pcm[:,[1,1]]
            L_=(pcm[:,0]>>8); R=(pcm[:,1]>>8); f=pcm.astype(np.float64)**2; lvn+=len(f); lvl+=float(f[:,0].sum()); lvr+=float(f[:,1].sum())
            if aud:
                with alock: RES.push(pcm,METER.rate)
            if A.wav: wavs.append(pcm)
            if apq is not None:
                try: apq.put_nowait(pcm.tobytes())
                except Exception: pass     # nobody reading (yet): drop
    threading.Thread(target=sounder,daemon=True).start()
    # --recdir: the pieces go to the file from their own thread, so a slow disk does not hold up the picture
    recq=queue.SimpleQueue(); rec=[None,0.0]                                      # rec: file name while recording, since when. SimpleQueue: the signal can come in the middle of a put(), and a Queue would then wait for itself
    def rectoggle(*a):
        if rec[0]: rec[0]=None; recq.put(None)
        elif A.recdir and A.raw: rec[1]=time.time(); rec[0]=os.path.join(A.recdir,time.strftime('m64-%Y%m%d-%H%M%S.uvpk')); recq.put(rec[0])
    def recorder():
        f=None; k=0; name=''
        while True:
            x=recq.get()
            if isinstance(x,str): name=x; f=open(x,'wb',buffering=0); k=0; print('%.1f s: recording to %s'%(time.time()-t0,x),file=sys.stderr,flush=True)
            elif x is None:
                if f: f.close(); f=None; print('%.1f s: recording ended: %d pieces, %.0f MB'%(time.time()-t0,k,os.path.getsize(name)/1e6),file=sys.stderr,flush=True)
            elif f:
                try: f.write(x[0]); f.write(x[1]); k+=1
                except OSError as e: print('%.1f s: recording failed: %s'%(time.time()-t0,e),file=sys.stderr,flush=True); rec[0]=None; f.close(); f=None
    if A.recdir: signal.signal(signal.SIGUSR1,rectoggle); threading.Thread(target=recorder,daemon=True).start()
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
if A.exact: import exactmono; EX=exactmono.ExactMono()

PY,PH=(48,576) if A.pal else (36,480); poff=pcand=pvote=0; nwas=False; TAG=live and TAG
rowend=[]; hcand=hshown=None; hcount=0
flat=np.zeros((2*NL+1)*LW,np.uint32); fields=flat[:2*NL*LW].view(np.uint8).reshape(2,NL,LW,4)[...,:3]; out=np.zeros((H+STRIP,W,3),np.uint8)
VBL=np.zeros(2*NL+1,bool)                                                  # --flags: which lines are vertical blanking
# Film Mode: fpic holds the pair of fields on show. A program that draws whole pictures at 30 or 24 a second sends each as two or three
# fields; two neighbouring fields of one picture fit together, two of different pictures comb where something moved.
fbuf=np.zeros_like(flat); fpic=fbuf[:2*NL*LW].view(np.uint8).reshape(2,NL,LW,4)[...,:3]; fok=False; fcomb=0.0; fheld=0; fshown=fskip=0
def filmstep():      # a field is complete, the one before it still whole in the other half of flat: show the two together?
    global fok,fcomb,fheld,fshown,fskip
    u=fields[0][18:258,114:752:3,1].astype(np.int16); d=fields[1][18:258,114:752:3,1].astype(np.int16)
    p=d[:-1]-u[:-1]; q=d[:-1]-u[1:]; c=float(np.where((p>0)==(q>0),np.minimum(np.abs(p),np.abs(q)),0).sum())      # by how much lines stick out from both their neighbours
    if fok and fheld<2 and c>1.02*fcomb: fheld+=1; fskip+=1      # more than the last pair: two different pictures. Never more than two skipped in a row
    else: np.copyto(fbuf,flat); fok=True; fheld=0; fshown+=1
    fcomb=c
# lock state carried from one captured frame to the next
oddf=[]; prevL=38; col0=0; row=0; fld=0; prev49=False; lens=[]; inter=False; swi=0                                  # swi: pieces in a row with lines of the other standard
lastcrc=None; ndup=0; n=0; na=0; nlines=0; badlines=0; nfields=0; badfields=0; t0=time.time(); tl=t0; wavs=[]; lvn=0; lvl=lvr=0.0
R=L_=np.zeros(1,np.int16); tw=ts=0.0; snapt=None; gapmax=workmax=idle=0.0; behind=caught=waitmax=0
if live:
    threading.Thread(target=watch,daemon=True).start()
    try:                                                                    # macOS: this thread before background work (0x21 = user interactive)
        import ctypes; ctypes.CDLL(None).pthread_set_qos_class_self_np(0x21,0)
    except (OSError,AttributeError): pass
while True:
    RD=FB//A.raw if A.raw else FB
    tq=time.time(); pack=None
    if live and A.raw:                                                      # uvcraw --pack: 24 bytes, then the slots in use (or, exact mode, all)
        b=src.read(24); RD=24
        if len(b)==24:
            pack=np.frombuffer(b,'<u4').tolist()
            if pack[0]!=0x4B505655: print('stopped: uvcraw does not send --pack pieces (an older one still running?)',file=sys.stderr,flush=True); break
            hb=b; RD=pack[3]*4; b=src.read(RD)
            if rec[0]:
                recq.put((hb,b))
                if time.time()-rec[1]>900: rectoggle()
    else: b=src.read(RD)
    idle+=time.time()-tq
    if len(b)<RD:
        if live: print('%.1f s: stopped: the grabber sent no more pictures (exit code %s)'%(time.time()-t0,grab.poll()),file=sys.stderr,flush=True)
        break
    tr=time.time(); tc=time.thread_time()
    crc=0 if A.raw else zlib.crc32(b)
    if crc==lastcrc and not A.raw: ndup+=1; continue          # the capture repeats a frame a few times a second: skip (would double sound)
    lastcrc=crc
    g=np.frombuffer(b,np.uint8); Y1=g[2::4]
    if live:
        now=time.time()
        if peek[0]:
            alive[0]=max(alive[0],now)                                  # held on purpose: not a lost signal
            if peek[0]==1 and not seen.is_set():
                x=g.reshape(-1,4)
                for i in np.nonzero((x[5:,0]==0x0C)&(x[5:,1]==0x16)&(x[5:,2]==0)&(x[5:,3]==4))[0]:      # A0 ... A8 = 0C 16 00 04; any port may be empty
                    k=x[i:i+6]
                    if not k[:4,:2].any() and not (k[:4,2]&0x7F).any() and not k[4,[0,2,3]].any() and k[4,1]<2: hand[0]=bool(k[4,1]); seen.set(); break
            if peek[0]==2 and int((Y1>=30).sum())>150000//(A.raw or 1): peek[0]=0      # converted pictures are back
            else: continue
        elif due[0] and not A.exact and now>=due[0] and not lost[0] and not rec[0]: due[0]=0; threading.Thread(target=look,daemon=True).start()
    if A.exact:
        gx=g.reshape(-1,4); had=EX.N; xs,xat=EX.frame(gx); xslot,xlv,xpx=exactmono.picture(gx,xat,EX.used); METER.rate=EX.rate() or METER.rate
        if not A.file:      # a dark scene has no lines to find in this mode, and silence isn't sent. But every line brings its sync and blanking marks in unlit entries (B blue only): about 50,000 a frame
            u=g.view('<u4'); alive[0]=time.time() if np.count_nonzero(((u&0xFFFFFF)==0)&(u!=0))>10000//(A.raw or 1) else alive[0]
        if EX.N!=had: print('sound rate: %s'%('%.0f samples/s, exact'%EX.rate() if EX.N else 'looking for it again'),file=sys.stderr,flush=True)
        if EX.st['frames']%300==0: print('exact sound: %s%s'%(', '.join('%s %d'%(k,v) for k,v in EX.st.items() if k!='twins'),'' if EX.st['twins']>.9 else '; THE TWO SIDES DIFFER: set the game to mono'),file=sys.stderr,flush=True)
        if live and len(xs):
            try: sndq.put_nowait((xs,))
            except queue.Full: pass
        elif len(xs): wavs.append(np.repeat(xs[:,None],2,1))
        na+=len(xs); y1=xlv; kind=np.zeros(len(xlv),np.uint8); h50=np.zeros(0,int); ya=cb=cr=xlv; e=None
    else: e=slice(None) if pack and not pack[1] else np.nonzero(Y1>=30)[0]; y1=Y1[e]
    if not A.exact: kind=np.where(y1>110,2,np.where(y1>=54,1,0)).astype(np.uint8)        # 0 picture, 1 sound, 2 header
    if not A.exact: h50=np.nonzero(y1==50)[0]                                           # the header's last entry (level 50) belongs to nothing else: the five before it are header too
    for h in np.nonzero(kind==2)[0]:
        if h+6>len(kind) and not ((h50>h)&(h50<=h+5)).any(): kind[h+1:h+6]=2      # a header cut off by the end of the frame
    for h in h50: kind[h if h>=2 and (y1[h-1]!=49 or y1[h-2]==49) else max(0,h-5):h+1]=2      # in one piece: 49 before the 50, and before that no 49
    if not A.exact:      # in the full rows at the top of an HDMI frame the header's six come apart, and a lone one (47 to 50) looks like a sync mark: a false line start, every 16.7 s in 480i. Real marks last 29 samples and more
        q=np.nonzero(kind[:14000]==0)[0]; w=y1[q]; w=np.diff(np.r_[False,(w>=47)&(w<=50),False].astype(np.int8)); a_,b_=np.nonzero(w==1)[0],np.nonzero(w==-1)[0]
        for i in np.nonzero(b_-a_<=5)[0]:
            if a_[i]>0 and b_[i]<len(q): kind[q[a_[i]:b_[i]]]=2
    if not A.exact: ya=g[0::4][e]; cb=g[1::4][e]; cr=g[3::4][e]
    # ---- frame header: say when it changes (only headers in one piece; the last entry's level, 50, belongs to nothing else)
    for h in h50:
        if h<5: continue
        q=padview.read(ya,cb,cr,y1,h)
        if q:
            if q!=pad: print('%.2f s: buttons: %s'%(time.time()-t0,' | '.join('%d %s'%(i+1,padview.names(p)) for i,p in enumerate(q[:4]) if p or i<2)),file=sys.stderr,flush=True)
            pad=q; padt=time.time()
            if live:
                if any(p and p[0]&0x20 and p[1]&0x30==0x30 and (p[0]&0x10 or p[1]&0x80) for p in q[:4]):      # all four held
                    if padt-four[1]>(0.4 if four[2] else 0.15): four[0]=padt; four[2]=False; four[3]=hand[0]      # (a check itself takes 0.1 s)
                    four[1]=padt
                    if not four[2] and padt-four[0]>=1.02: four[2]=True; due[0]=padt      # it flips 1.01-1.02 s into the hold, still held (measured)
                elif four[1] and padt-four[1]>0.15:                         # let go: look again if nothing was seen to change
                    if four[1]-four[0]>=0.6 and (not four[2] or hand[0]==four[3]): due[0]=padt
                    four[1]=0.0; four[2]=False
            if A.data: hraw=(np.rint((np.c_[ya[h-5:h+1],cb[h-5:h+1],cr[h-5:h+1]]-CC)@CI.T).astype(int),y1[h-5:h+1].tolist(),np.c_[ya[h-5:h+1],cb[h-5:h+1],cr[h-5:h+1]].tolist())
        lvl6=y1[h-5:h+1].tolist(); q=np.c_[ya[h-5:h+1],cb[h-5:h+1],cr[h-5:h+1]]; a=np.rint((q-CC)@CI.T).astype(int)       # A red, green, blue, to about +-2
        key=(tuple(lvl6),q.tobytes())
        hcount=hcount+1 if key==hcand else 1; hcand=key
        if hcount==3 and key!=hshown:
            hshown=key; print('%.1f s: header: A0 mark %s, A1 mark %s, last entry R %d G %d B %d, others %s, levels %s'%(time.time()-t0,'on' if lvl6[0]>110 else 'off','on' if lvl6[1]>110 else 'off',*a[5],'0' if abs(a[:5]).max()<=2 else a[:5].tolist(),lvl6),file=sys.stderr,flush=True)
    # ---- sound
    am=kind==1
    sat=npos+np.cumsum(kind==0)[am]; npos+=int((kind==0).sum())               # where each sound sits, in picture samples
    if not A.exact and METER.add(sat): print('sound rate: %.0f samples/s'%METER.rate,file=sys.stderr,flush=True)
    if A.exact: pass
    elif live:
        if am.any(): na+=int(am.sum())
        try: sndq.put_nowait((np.stack((ya[am],cb[am],y1[am],cr[am]),1).astype(np.uint8) if am.any() else None,sat,npos))
        except queue.Full: pass
    elif am.any():
        Ls,Rs=DEC.decode(ya[am],cb[am],cr[am],y1[am])      # sounddec.py: left, right as 16-bit samples
        R=(Rs>>8).astype(np.int16); L_=(Ls>>8).astype(np.int16); na+=len(R)
        pcm=np.empty((len(R),2),'<i2'); pcm[:,0]=Rs if A.mono else Ls; pcm[:,1]=Rs; lvn+=len(Rs); lvl+=float((Ls.astype(np.float64)**2).sum()); lvr+=float((Rs.astype(np.float64)**2).sum())
        if A.wav: wavs.append(pcm)
    # ---- picture, placed by the sync flags
    pm=kind==0; lv=y1[pm].astype(np.int16); m=len(lv)
    if m:
        if not A.exact:
            yc=(ya[pm].astype(np.int64)<<16)|(cb[pm].astype(np.int64)<<8)|cr[pm]
            if LUT8 is not None:      # 7-bit or 8-bit colour? Count the different values, not the samples (a menu is a few flat colours): only 8-bit colours give 4-13 % of them in 7-bit pictures, 43-45 % in 8-bit ones
                q=yc[nf*7%31::31]; bitu=np.unique(np.r_[bitu,q[(q>>16)>8]]); bitn+=1
                if len(bitu)>=400:
                    x=1-np.count_nonzero(SEV.take(bitu))/len(bitu); b=8 if x>.3 else 7 if x<.2 else bits; bitv=bitv+1 if b!=bits else 0; bitu=bitu[:0]; bitn=0
                    if bitv>=3: bits=b; bitv=0; LUT=LUT8 if b==8 else LUT7; print('%scolour: %d bits'%('%.1f s: '%(time.time()-t0) if live else '',bits),file=sys.stderr,flush=True)
                elif bitn>=60: bitu=bitu[:0]; bitn=0      # too few colours to tell: leave it as it is
        px=xpx if A.exact else LUT.take(yc); rgb=px.view(np.uint8).reshape(-1,4)[:,:3]      # rgb: the same memory
        sm=lv>=47; sm[1:]&=lv[:-1]<45; sm[0]&=prevL<45                  # line starts
        st=np.nonzero(sm)[0]; ln=np.cumsum(sm)                           # ln = 0 before this frame's first line start
        col=np.arange(m)+col0
        if len(st): col=np.where(ln>0,np.arange(m)-st[np.maximum(ln-1,0)],col)
        if A.exact and len(st)>1: col=exactmono.columns(st,m,xslot,lv,col)
        rows=np.empty(len(st)+1,np.int32); flds=np.empty(len(st)+1,np.int8); rows[0]=row; flds[0]=fld
        v49=(lv[st]==49).tolist(); sp=np.diff(st); nlines+=len(sp); ok=int((sp==LW).sum()); badlines+=len(sp)-ok
        if live and ok>=100//(A.raw or 1): alive[0]=max(alive[0],time.time())
        if live and not (A.exact or A.pipe or A.flags or A.usb or A.wav):      # the other television standard for a second: start again set up for that one
            oth=int((sp==(773 if A.pal else 794)).sum()); swi=swi+1 if oth>50//(A.raw or 1) and oth>4*ok else 0
            if swi>=60*(A.raw or 1):
                print('%.1f s: %s lines: starting again for %s'%(time.time()-t0,*(('NTSC','NTSC') if A.pal else ('PAL','PAL'))),file=sys.stderr,flush=True)
                for p in (grab,vid,aud):
                    if p:
                        p.terminate()
                        try: p.wait(3)
                        except subprocess.TimeoutExpired: p.kill()
                os.execv(sys.executable,[sys.executable,os.path.abspath(sys.argv[0])]+[a for a in sys.argv[1:] if a!='--pal']+([] if A.pal else ['--pal']))
        more=np.zeros(len(st),int)
        if A.pal and len(st): more=np.clip(np.rint(np.r_[st[0]+col0,sp]/LW).astype(int)-1,0,2)       # a line start that isn't seen (PAL: one in vertical sync) still counts
        cuts=[]; fm=film[0] and not noweave[0]
        for j in range(len(st)):
            row+=int(more[j])
            if v49[j] and not prev49:                                    # first vertical-sync line: a new field starts here
                flen=row+1; nfields+=1; was=fld
                if flen in (NL-1,NL):
                    lens.append(flen); del lens[:-8]
                    inter=NL-1 in lens                                    # 240p fields are always 263 lines; 480i alternates 263 / 262
                    fld=(1 if flen==NL else 0)^(1 if A.swap else 0) if inter else 0
                    if fm and inter and fld!=was: cuts.append(int(st[j]))
                else: badfields+=1; oddf.append('%.2f:%d'%(time.time()-t0,flen))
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
        at=0
        for c in cuts: flat[ix[at:c]]=px[at:c]; at=c; filmstep()      # before the next field's lines overwrite the pair
        flat[ix[at:]]=px[at:]
        if not (fm and inter): fok=False
        prevL=int(lv[-1]); col0=int(col[-1])+1
    if A.raw and A.nowin and pipef and not inter:      # rows as they arrive: the picture after every piece, nothing else
        try: pipef.write(np.ascontiguousarray(fields[0][18:258,112:752]).tobytes())
        except BrokenPipeError: break
        n+=1; now=time.time()
        if now-tl>=5:
            print('%.0f s: %d pieces (%.0f a second), 240p, lines %d (not 773 long: %d), fields %d (odd length: %d), sound %.0f samples/s'%(now-t0,n,n/(now-t0),nlines,badlines,nfields,badfields,na/(now-t0)),flush=True); tl=now
        continue
    # Behind (uvcraw says how much is waiting)? Then don't draw what a newer piece replaces at once:
    # catching up goes nearly twice as fast. Every fourth is drawn all the same.
    if live and A.raw:
        behind=behind+1 if pack[5]>1.5*FB//A.raw else 0; waitmax=max(waitmax,pack[5])
        if behind and behind%4: caught+=1; continue
    # ---- compose: weave the two fields (480i) or show each line twice (240p; 480i with No Weave)
    nw=inter and noweave[0]
    if nw:      # the lines of the field coming in, below them those of the field before. Line j of the long field (263 lines) sits where line j-1 of the short one does
        long=1 if A.swap else 0; at=min(max(row,0),NL)
        if fld==long: k=at; one=(fields[long][:k],fields[1-long][max(k,1)-1:NL-1])
        else: k=min(at+1,NL); one=(fields[1-long][:k-1],fields[long][k:NL])
        out[2*(NL-len(one[1])):H:2]=one[1][:,X0:X1]; j=k-len(one[0]); out[:2*j]=0; out[2*j:2*k:2]=one[0][:,X0:X1]; out[1:H:2]=out[0:H:2]
    elif inter and fok: out[0:H:2]=fpic[0][:,X0:X1]; out[1:H:2]=fpic[1][:,X0:X1]
    elif inter: out[0:H:2]=fields[0][:,X0:X1]; out[1:H:2]=fields[1][:,X0:X1]
    else: out[0:H:2]=fields[0][:,X0:X1]; out[1:H:2]=out[0:H:2]
    # Where the 480i picture sits: programs differ by a row or two from the usual place (row PY). Known when exactly a full
    # picture's rows are lit, three looks in a row; dark edges leave it as it is. The window's full screen and CRT look follow it.
    if nwas!=nw or not inter: nwas=nw; poff=pcand=pvote=0
    if inter and TAG and nf%10==0:
        lit=np.nonzero((out[:H,112-X0+16 if not A.pal else 24:-24:8].max(2)>16).mean(1)>.1)[0]
        if len(lit) and lit[-1]-lit[0]+1==PH and abs(int(lit[0])-PY)<=6:
            q=int(lit[0])-PY; pvote=pvote+1 if q==pcand else 1; pcand=q
            if pvote>=3 and q!=poff: poff=q; print('picture: %+d rows from the usual place'%q,file=sys.stderr,flush=True)
    sp_=out[H:H+SND]; sp_[:]=18; sp_[SND//4]=40; sp_[3*SND//4]=40
    for ch,(c0,colr) in ((R,(SND//4,(90,255,90))),(L_,(3*SND//4,(255,170,60)))):
        xx=np.arange(W); v=ch[(xx*len(ch)//W)]; y=np.clip(c0-(v*(SND//4-1))//128,0,SND-1); sp_[y,xx]=colr
    nf+=1
    if A.data and nf%(6*(A.raw or 1)+(1 if A.raw>1 else 0))==0:      # in pieces: every part of the HDMI frame in turn
        f0=fields[0]; blank=np.concatenate([f0[:14].ravel(),f0[260:263].ravel(),f0[14:260,:104].ravel(),f0[14:260,764:].ravel()])      # samples outside the picture
        lvh=np.bincount(lv,minlength=64)[:64] if m else np.zeros(64,int)
        emp=pack[4] if pack and not pack[1] else int(((Y1<30)&((Y1!=0)|(g[0::4]!=0)|(g[1::4]!=128)|(g[3::4]!=128))).sum())                  # empty slots that are not empty
        if dref is None or nf<(300*A.raw if A.raw else 120): lvset=set(np.nonzero(lvh)[0].tolist())|(lvset if dref is not None else set()); dref=blank.copy()
        nb=int((np.abs(blank.astype(np.int16)-dref)>1).sum()); newl=sorted(set(np.nonzero(lvh)[0].tolist())-lvset)
        dtxt=padview.data(W,DATH,hraw,nb,newl,emp)
        k=(None if hraw is None else (hraw[0].tolist(),hraw[1]),nb,newl,emp)
        if k!=dlast: dlast=k; print('%.1f s: data: header A %s, levels %s; blank samples changed %d, new flag levels %s, empty slots in use %d'%(time.time()-t0,*(k[0] or ('-','-')),nb,newl,emp),file=sys.stderr,flush=True)
    if dtxt is not None: out[H+STRIP-DATH:]=dtxt
    ps=pad if pad and time.time()-padt<1 else None                          # the buttons of the newest header
    if not A.nopad:
        if ps not in PADS: PADS[ps]=padview.panel(W,ps)                     # each state is drawn once
        out[H+SND:H+SND+padview.PADH]=PADS[ps]
    if live and hand[0]: out[4:4+len(BANNER)]=BANNER
    if live and rec[0]: out[H+6:H+16,W-16:W-6]=(255,0,0)                      # recording: a red square in the sound strip, not in the picture
    n+=1
    if live:
        if pipef and not inter:
            rowend.append(row)      # the N64 line the stream had reached when this HDMI frame ended
            try: pipef.write(np.ascontiguousarray(fields[0][18:258,112:752]).tobytes())
            except BrokenPipeError: break
        if not lost[0]:
            newest[0]=out.tobytes()+(bytes([(2 if inter and not nw else 1)+(poff+8<<4 if poff else 0)]) if TAG else b''); fresh.set()
            if gone[0]: print('%.1f s: stopped: the window was closed (exit code %s)'%(time.time()-t0,vid.poll()),file=sys.stderr,flush=True); break
        now=time.time()
        if tw: gapmax=max(gapmax,now-tw)
        tw=now; workmax=max(workmax,now-tr)
        if now-tr>0.03: print('%.2f s: slow: %.0f ms on one piece, %.0f ms of it computing'%(now-t0,(now-tr)*1000,(time.thread_time()-tc)*1000),file=sys.stderr,flush=True)
        if A.snap and now-ts>=A.snapevery and not (snapt and snapt.is_alive()): ts=now; snapt=threading.Thread(target=snapper,args=(out.copy(),),daemon=True); snapt.start()
        if now-tl>=5:
            if rowend:
                re_=np.array(rowend); print('HDMI frame ended at N64 line: min %d median %d max %d; inside the picture (18-257) %d of %d'%(re_.min(),np.median(re_),re_.max(),((re_>=18)&(re_<258)).sum(),len(re_)),flush=True); rowend.clear()
            if fok: print('%.0f s: film mode: %d pairs of fields shown, %d skipped'%(now-t0,fshown,fskip),file=sys.stderr,flush=True); fshown=fskip=0
            if oddf: print('%.0f s: fields of another length (time:lines): %s'%(now-t0,' '.join(oddf[:400])),file=sys.stderr,flush=True); oddf.clear()
            print('%.0f s: %d frames (%.1f fps), repeats skipped %d, %s, lines %d (not 773 long: %d), fields %d (odd length: %d), sound rate %.0f (last 5 s: %d samples, level L %.0f R %.0f; since the start: silence %.2f s, dropped %.2f s; kept waiting %.0f ms, ran dry %d times; longest wait between pictures %.0f ms, longest work on one %.0f ms, waiting for data %.0f %% of the time, pieces not drawn to catch up %d, most waiting %.0f ms)'%(now-t0,n,n/(now-t0),ndup,'480i' if inter else '240p',nlines,badlines,nfields,badfields,METER.rate or 0,lvn,(lvl/max(lvn,1))**.5,(lvr/max(lvn,1))**.5,RES.filled/48000,RES.dropped/(METER.rate or 48000),RES.TARGET*1000,RES.dry,gapmax*1000,workmax*1000,idle/(now-tl)*100,caught,waitmax/FB/60*1000),file=sys.stderr,flush=True); tl=now; gapmax=workmax=idle=0.0; waitmax=0; lvn=0; lvl=lvr=0.0
print('%d frames, repeats skipped %d, %s, lines %d (not 773 long: %d), fields %d (odd length: %d), sound samples %d'%(n,ndup,'480i' if inter else '240p',nlines,badlines,nfields,badfields,na),file=sys.stderr)
if A.png:
    from PIL import Image; Image.fromarray(out).resize((W*3//2,(H+STRIP)*3//2),Image.NEAREST).save(A.png)
if A.wav and wavs:
    import wave; w=wave.open(A.wav,'wb'); w.setnchannels(2); w.setsampwidth(2); w.setframerate(round(METER.rate or 47962)); w.writeframes(np.concatenate(wavs).tobytes()); w.close()
