"""Live viewer for the ModRetro M64 AV-adapter HDMI stream (240p) with exact colours and the exact right sound channel.

Uses the capture card's input select 0xF030=04 (docs/capture-card.md): red, green and blue of every sample and the right
channel's 16 bits arrive as sent, but no tags and no sync flags. So the place of every sample is worked out from the clock
(exactlock.py). To start, the card shows a frame or more in mode 06, which has the sync flags; the lock taken there is
carried on through mode 04. If it is lost (console restarted, another sound rate) the viewer goes back to mode 06 by itself.
The left channel's high byte isn't in this mode: the right channel plays in both ears. 480i: use avview4.py.
The console doesn't send a sound sample equal to the one before; that moves everything after it, and is found by the odd bytes only sounds
have. The console's own menu uses odd bytes too, so while it is open the picture stands still (avview4.py shows the menu).
Each complete field is shown once, each line twice. Card registers are set here and restored on exit.
usage: avview5.py [--file grab.raw (mode 06 frames first, then mode 04)] [--png out.png] [--snap live.png] [--wav out.wav] [--mute] [--full] [--nowin]"""
import sys,os,subprocess,argparse,time,zlib,atexit,signal,threading,queue,collections,copy,numpy as np, multiprocessing as mp
from multiprocessing import shared_memory
HERE=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,HERE)
from exactlock import Layout,lock,LW,NL,NS,BL0,BL1
FB=1920*1080*2; NW=3; NBUF=2*NW; STRIP=48; NPIC=230000
BEHIND=15                                                                   # frames waiting before some are skipped (a quarter of a second)
LOST=1500                                                                   # visible samples a frame in blanking (always black): 0-40 with the right lock, thousands with a wrong one
BLANK=np.tile((np.arange(LW)<BL1)|(np.arange(LW)>=BL0),NPIC//LW+2)

def decode(L,g,rgb):
    """one frame in mode 04 -> (first sample, how many, first sound, sounds, info); colours go into rgb"""
    r=L.frame(g)
    if r is None: return None
    A0,sl,k0,snd,info=r; n=min(len(sl),NPIC); q=g[sl[:n]]; info.pop('ss')
    rgb[:n,0]=q[:,3]; rgb[:n,1]=q[:,0]; rgb[:n,2]=q[:,1]; info['err']=L.err; info['dph']=L.dphase; h=[z for z in L.header if z>=16*960]; x=int(np.searchsorted(sl,h[0])) if h else 0; info['head']=((A0+x+NS//2)%NS-NS//2) if h else None; o=int(np.searchsorted(sl[:n],15*960)); z=q[o:][BLANK[(A0+o)%LW:][:n-o]]; info['stray']=int(np.count_nonzero(z[:,0]|z[:,1]|z[:,3])); info['odd']=int(((snd&0x101)!=0).sum()); return A0,n,k0,snd,info
def place(L,g,rgb):
    """decode, after counting the frames lost before this one: the frame header always sits at sample 1-128 of a field"""
    r=decode(L,g,rgb); n=0
    if r and r[4]['head'] is not None:
        n=round((r[4]['head']-64)/(NS-202709.8))
        if n: L.advance(n); r=decode(L,g,rgb)
    return r,n
def worker(inq,outq,fname,rname):
    signal.signal(signal.SIGINT,signal.SIG_IGN); f=shared_memory.SharedMemory(fname); r=shared_memory.SharedMemory(rname)
    F=np.ndarray((NBUF,FB//4,4),np.uint8,f.buf); C=np.ndarray((NBUF,NPIC,3),np.uint8,r.buf)
    while True:
        m=inq.get()
        if m is None: break
        i,L=m
        try: o=decode(L,F[i],C[i])
        except Exception as e: o=None; print('worker: %r'%e,file=sys.stderr,flush=True)
        outq.put(o)

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--file'); ap.add_argument('--png'); ap.add_argument('--snap'); ap.add_argument('--wav'); ap.add_argument('--mute',action='store_true')
    ap.add_argument('--full',action='store_true',help='show the whole 773-sample line'); ap.add_argument('--nowin',action='store_true'); ap.add_argument('--usb',action='store_true',help='read the card straight from USB (uvcraw) instead of through the camera system; no root needed when macOS is not holding the card'); ap.add_argument('--crt',action='store_true',help='start with the CRT look (viewwin)'); ap.add_argument('--debug',action='store_true',help='say why a frame did not fit'); ap.add_argument('--keep',metavar='RAW',help='for tests: write the first 240 frames read to a file on exit'); ap.add_argument('--secs',type=float,default=0,help='stop after this long'); A=ap.parse_args()
    X0,X1=(0,LW) if A.full else (106,762); W=X1-X0; H=2*NL; live=not A.file; signal.signal(signal.SIGTERM,lambda *a: sys.exit(0)); say=lambda *a: print(*a,file=sys.stderr,flush=True)
    mode=[6]; procs=[]; from soundrate import Resampler; RES=Resampler(); RES.TARGET,RES.LIMIT=.22,.5; alock=threading.Lock(); rate=[None]; CH=[0,0]
    if live:
        import cardctl; clock=threading.Lock()
        def setcard(f030=None):                                            # the whole pass-through setup: a console restart or the video starting can undo it
            with clock:
                try:
                    c=cardctl.Card()
                    for a,v in ((0xF6B0,0x00),(0xF6BE,0x11),(0xF6BF,0x11),(0xF65C,0x10),(0xF65E,0x10),(0xF600,0x80),(0xF039,0x00),(0xF030,mode[0] if f030 is None else f030)):
                        try: c.wr(a,v)
                        except OSError: pass
                    c.close()
                except Exception as e: say('card: %r'%e)
        setcard(); atexit.register(setcard,0x02)
        def again():
            for w in (1.0,2.0): time.sleep(w); setcard()
        grab=subprocess.Popen([HERE+'/uvcraw','--mark','--keep','--backlog','64','-f','2','-r','1'] if A.usb else [HERE+'/rawgrab','-','0'],stdout=subprocess.PIPE,bufsize=1<<24); src=grab.stdout; procs.append(grab); threading.Thread(target=again,daemon=True).start()
    else: src=open(A.file,'rb')
    vid=None
    if live and not A.nowin:
        WIN=HERE+'/viewwin'; TAG=os.path.exists(WIN) and subprocess.run([WIN,'--tagged'],stdout=subprocess.DEVNULL).returncode==0      # own window, if built
        vid=subprocess.Popen([WIN,str(W),str(H+STRIP),'1.5','M64 AV stream: exact colours + exact right channel','tagged','area=%d,36,640,480'%(112-X0)]+(['crt'] if A.crt else []),stdin=subprocess.PIPE,bufsize=0) if TAG else subprocess.Popen(['/opt/homebrew/bin/ffplay','-hide_banner','-loglevel','error','-fflags','nobuffer','-flags','low_delay','-probesize','32','-analyzeduration','0','-f','rawvideo','-pixel_format','rgb24','-video_size','%dx%d'%(W,H+STRIP),'-framerate','60','-i','-',
            '-vf','scale=%d:%d:flags=neighbor'%(W*3//2,(H+STRIP)*3//2),'-window_title','M64 AV stream: exact colours + exact right channel'],stdin=subprocess.PIPE,bufsize=0); procs.append(vid)
    if live and not A.mute:                                                # a steady 48 kHz from its own thread, as in avview4.py
        aud=subprocess.Popen(['/opt/homebrew/bin/ffmpeg','-hide_banner','-loglevel','error','-f','s16le','-ar','48000','-ch_layout','stereo','-i','-','-f','audiotoolbox','-'],stdin=subprocess.PIPE,bufsize=0); procs.append(aud)
        def feeder():
            t0=time.time(); sent=0
            while aud.poll() is None:
                due=int((time.time()-t0)*48000)-sent
                if due<240: time.sleep(.004); continue
                if due>2400: sent+=due-2400; due=2400                      # the player stalled: let that time go. Caught up in one piece, it would block just as long again, for ever
                with alock: o=RES.pull(due,rate[0])
                CH[0]=max(CH[0],due); CH[1]+=1
                try: aud.stdin.write(o.tobytes())
                except (BrokenPipeError,ValueError): return
                sent+=due
        threading.Thread(target=feeder,daemon=True).start()
    fs=shared_memory.SharedMemory(create=True,size=NBUF*FB); rs=shared_memory.SharedMemory(create=True,size=NBUF*NPIC*3)
    F=np.ndarray((NBUF,FB//4,4),np.uint8,fs.buf); C=np.ndarray((NBUF,NPIC,3),np.uint8,rs.buf)
    ctx=mp.get_context('spawn'); wk=[]
    for _ in range(NW): a,b=ctx.Queue(),ctx.Queue(); p=ctx.Process(target=worker,args=(a,b,fs.name,rs.name),daemon=True); p.start(); wk.append((a,b,p))
    @atexit.register
    def clean():
        for p in procs: p.terminate()
        for a,b,p in wk: p.terminate()
        for m in (fs,rs):
            try: m.unlink()
            except FileNotFoundError: pass
    # frames are read by their own thread, so none is missed while the main one is busy; repeats of the capture are dropped
    rq=queue.Queue(maxsize=90 if live else 4); st=collections.Counter()
    MARK=b'UVCRAW-FRAME\0\0\0\0'
    def whole():
        """--usb: the next frame that is all there (a marker comes before each; a skipped stretch leaves a short one)"""
        b=src.read(16)
        while True:
            if len(b)<16: return b''
            if b[:16]==MARK:
                b=b[16:]+src.read(FB-len(b)+16); i=b.find(MARK)
                if len(b)<FB or i<0: return b
                b=b[i:]; b+=src.read(max(16-len(b),0))
            else: b=b[-15:]+src.read(1<<16); i=b.find(MARK); b=b[i:] if i>=0 else b
    def reader():
        last=None
        while True:
            b=whole() if live and A.usb else src.read(FB)
            if len(b)<FB: rq.put(None); return
            c=zlib.crc32(b)
            if c==last: st['repeats']+=1; continue
            last=c
            if live and rq.full(): st['dropped']+=1; rq.get()
            n=st['read']; st['read']+=1; rq.put((n,b))                      # numbered: a frame dropped here is no riddle later
    threading.Thread(target=reader,daemon=True).start()

    field=np.zeros((NL,LW,3),np.uint8); flat=field.reshape(-1,3); out=np.zeros((H+STRIP,W,3),np.uint8); wav=[]; scope=np.zeros(533,np.int16); nextk=None; lastv=0; mseen=''
    def show():
        f=field[:,X0:X1]; f=f|(f>>7); out[0:H:2]=f; out[1:H:2]=f; s=out[H:]; s[:]=18; s[STRIP//2]=40
        if len(scope): x=np.arange(W); y=np.clip(STRIP//2-(scope[x*len(scope)//W].astype(np.int32)*(STRIP//2-1)>>15),0,STRIP-1); s[y,x]=(90,255,90)
        st['fields']+=1
        if vid: vid.stdin.write(out.tobytes()+(b'\1' if TAG else b''))
    END=258*LW                                                             # after this sample the field's picture is complete
    def use(r,rgb,L):
        nonlocal nextk,lastv,scope
        A0,n,k0,snd,info=r; a=A0; i=0
        while i<n:                                                         # into the field, showing it each time it is complete
            p=a%NS; m=min(n-i,(END if p<END else NS)-p); flat[p:p+m]=rgb[i:i+m]; i+=m; a+=m
            if p<END and p+m==END: show()
        if len(snd):
            if nextk is not None and k0!=nextk:
                if 0<k0-nextk<8000: snd=np.r_[np.linspace(lastv,int(snd[0]),k0-nextk+2)[1:-1].astype(np.int16),snd]; st['snd_filled']+=k0-nextk      # a lost frame
                elif 0<nextk-k0<len(snd): snd=snd[nextk-k0:]
            nextk=k0+len(r[3]); lastv=int(snd[-1]); scope=snd; pcm=np.repeat(snd[:,None],2,1); st['sounds']+=len(snd)
            if A.wav: wav.append(snd)
            if live and not A.mute:
                with alock: RES.push(pcm,rate[0])
                st['pushed']+=len(pcm)
        if A.debug and info['deep']!=menu[0]: menu[0]=info['deep']; say('%.1f s: %s'%(time.time()-t0,'8-bit colours: the console\'s menu is in the picture' if info['deep'] else 'back to the game\'s colours'))
        st['frames']+=1; st['misfit']+=info['bad']*info['blocks']; st['blocks']+=info['blocks']; st['stray']+=info['stray']
    good=lambda r: r is not None and (r[4]['head'] is None or -250<r[4]['head']<300) and r[4]['stray']<LOST and r[4]['bad']<.05 and (r[4]['hit']>.5 or r[4]['odd']<60) and not (r[4]['mute'] and r[4]['nodd']>60)      # last: locked while there was no sound, and now there is
    L=None; state='find'; pend=collections.deque(); nbuf=0; hunt=0; t0=tl=time.time(); tmp=np.zeros((NPIC,3),np.uint8); seen=0; old=(0,0)
    bad=None; kept=[]; skip=False; menu=[False]
    def finish():
        """take the oldest worker's result; False = the lock is wrong"""
        nonlocal bad; bad=pend.popleft(); i,w,_=bad; r=wk[w][1].get()
        if good(r): L.follow(r[4]['err'],r[4]['dph']); use(r,C[i],L); return True
        if A.debug: say('   does not fit:',r and {k:(round(float(v),3) if not isinstance(v,dict) else v) for k,v in r[4].items() if v is not None},'left out lately',len(bad[2].miss))
        return False
    def drain():
        ok=True
        while pend: ok=finish() and ok
        return ok
    fno=0; seq=-1
    while True:
        b=rq.get()
        while live and b is not None and rq.qsize()>(0 if state=='find' else 2 if skip else BEHIND): skip=state!='find'; b=rq.get()      # not locked: the newest frame will do. Too far behind: skip to the newest ones, once
        skip=False
        if b is None: break
        n,b=b; gap=n-seq-1; seq=n
        if gap and state!='find': L and L.advance(gap); st['skipped']+=gap       # the clock goes on by exactly that many
        seen+=1; now=time.time()
        if A.keep and len(kept)<240: kept.append(b)
        if A.secs and now-t0>A.secs: break
        if state=='find':                                                  # mode 06: wait for a frame with everything in it
            why=[]; q=lock(np.frombuffer(b,np.uint8).reshape(-1,4),why)
            if q:
                L=q; rate[0]=48681812/q.N if q.N else None; nextk=None; state='hunt'; hunt=-25; say('%.1f s: locked: %s, clock %.1f'%(now-t0,'sound %.1f a second (video clock / %d)'%(rate[0],q.N) if q.N else 'no sound',L.base)); mode[0]=4; mseen=''
                if live: setcard()
            elif why[0]!=mseen: mseen=why[0]; say('%.1f s: no lock yet: %s'%(now-t0,mseen))
            elif live and seen%90==0: setcard()
        elif state=='hunt':                                                # which HDMI frame is this? one per captured frame, unless some were lost
            g=np.frombuffer(b,np.uint8).reshape(-1,4); L.advance(); st['gone']+=max(L.lost(g),0); L.missing(g); st['gone']+=L.extra; hunt+=1
            M=copy.copy(L); r,n=place(M,g,tmp)
            if good(r) and (r[4]['head'] is not None or r[4]['odd']>=60): L=M; L.follow(r[4]['err'],r[4]['dph']); use(r,tmp,L); state='run'; st['locks']+=1; say('%.1f s: running (after %d frames, %d lost)'%(now-t0,hunt+25 if hunt<=0 else hunt,n))
            else:
                if hunt>12: say('%.1f s: lock lost (%s): back to mode 06'%(now-t0,r and {k:r[4][k] for k in ('bad','stray','head','hit')})); state='find'; mode[0]=6; [setcard() if live else None]; mseen=''
        else:
            if len(pend)==NW and not finish():                            # the oldest didn't fit (frames lost before it?): do it and those after it again, here
                again_=[bad]+list(pend); st['lost']+=1
                while pend: wk[pend.popleft()[1]][1].get()
                g=np.frombuffer(b,np.uint8).reshape(-1,4); L.advance(); L.lost(g); L.missing(g); again_.append((None,None,copy.copy(L))); shift=0; state='hunt'; hunt=2
                for i,w,M0 in again_:
                    g=F[i] if i is not None else np.frombuffer(b,np.uint8).reshape(-1,4)
                    M=copy.copy(M0); M.base+=shift; r,n=place(M,g,tmp)
                    if good(r): M.follow(r[4]['err'],r[4]['dph']); shift=M.base-M0.base; L=M; use(r,tmp,L); state='run'; st['gone']+=max(n,0)
                    else: state='hunt'
                if state=='hunt': L=again_[-1][2]; L.base+=shift
            else:
                i=fno%NBUF; w=fno%NW; fno+=1; F[i].reshape(-1)[:]=np.frombuffer(b,np.uint8); L.advance(); st['gone']+=max(L.lost(F[i]),0); st['miss']+=L.missing(F[i]) or 0; st['gone']+=L.extra; wk[w][0].put((i,copy.copy(L))); pend.append((i,w,copy.copy(L)))
        if now-tl>=5 and live:
            say('%.0f s: %s, %.1f frames/s, %.1f fields/s, repeats %d, lost %d, waiting %d, skipped %d, strays %.1f/frame, jumps %d, sound level %.0f, sounds left out by the console %d, filled in %d, silence %.2f s, clock %+.2f/frame'%(now-t0,state,(st['frames']-old[0])/(now-tl),(st['fields']-old[1])/(now-tl),st['repeats'],st['gone'],rq.qsize(),st['skipped'],st['stray']/max(st['frames'],1),st['lost'],float((scope.astype(float)**2).mean()**.5) if len(scope) else 0,st['miss'],st['snd_filled'],RES.filled/48000,L.drift if L else 0)); tl=now; old=(st['frames'],st['fields'])
            if A.debug: say('   sound: %d samples in, %d thrown away, longest piece out %.0f ms of %d, waiting to play %.0f ms'%(st['pushed'],RES.dropped,CH[0]/48,CH[1],1000*len(RES.q)/(rate[0] or 1))); CH[:]=[0,0]; st['pushed']=0
            if A.snap:
                from PIL import Image; Image.fromarray(out).resize((W*3//2,(H+STRIP)*3//2),Image.NEAREST).save(A.snap)
        if vid and vid.poll() is not None: break
    if state=='run': drain()
    say('%d frames read, %d decoded in %.1f s, %d fields, repeats %d, lost lock %d times, blocks that don\'t fit %.3f %%, sounds %d (%d filled in)'%(seen,st['frames'],time.time()-t0,st['fields'],st['repeats'],st['lost'],100*st['misfit']/max(st['blocks'],1),st['sounds'],st['snd_filled']))
    if A.keep: open(A.keep,'wb').write(b''.join(kept))
    if A.png:
        from PIL import Image; Image.fromarray(out).resize((W*3//2,(H+STRIP)*3//2),Image.NEAREST).save(A.png)
    if A.wav and wav:
        import wave; w=wave.open(A.wav,'wb'); w.setnchannels(1); w.setsampwidth(2); w.setframerate(round(rate[0])); w.writeframes(np.concatenate(wav).tobytes()); w.close()
if __name__=='__main__':
    try: main()
    except (BrokenPipeError,KeyboardInterrupt): pass
