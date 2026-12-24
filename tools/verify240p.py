"""Check the M64 AV-adapter stream timings from raw grabs of the capture card (rawgrab, 1920x1080 'yuvs', pass-through).
Give any of the three grabs; each is taken with modegrab.py in a different card mode:

  --tag FILE    card mode 0xF030=02 0xF039=00 (exact green, red and tag bytes): entry counts per HDMI frame, the frame
                header's bytes, the length of an N64 frame in picture samples, the sound rate
  --conv FILE   card mode 0xF030=00 0xF039=04 (card converts; sync flags visible as levels): samples per line, lines per
                field, 240p or 480i, the layout of a line
  --flags FILE  card mode 0xF030=06 0xF039=00 (pixel B's blue byte = the sync flags, exact; green and blue of A too, not used here): the flag values in use

Expected for a 240p NTSC picture (measured 2026-12-20, M64 firmware 1.27.4, and the same on 2026-12-23 with 1.27.5, see docs/stream-format.md):
  N64 frame 203,299 picture samples = 263 lines x 773; 6 header entries per N64 frame; ~800 sound entries per HDMI frame."""
import argparse,zlib,numpy as np
ap=argparse.ArgumentParser(); ap.add_argument('--tag'); ap.add_argument('--conv'); ap.add_argument('--flags'); A=ap.parse_args()
FP=1920*1080//2                                   # pixel pairs per HDMI frame
def frames(path):
    """the grab as (frames, pairs, 4) with repeated frames removed (the capture repeats a frame now and then)"""
    g=np.fromfile(path,np.uint8); g=g[:len(g)//(FP*4)*FP*4].reshape(-1,FP,4); keep=[]; last=None
    for i in range(len(g)):
        c=zlib.crc32(g[i].tobytes())
        if c!=last: keep.append(i)
        last=c
    print('%s: %d frames, %d repeats removed'%(path,len(g),len(g)-len(keep))); return g[keep]
def hist(x): return dict(zip(*[v.tolist() for v in np.unique(x,return_counts=True)]))
def rle(r,fmt='%d'):
    o=[]; a=0
    for i in range(1,len(r)+1):
        if i==len(r) or r[i]!=r[a]: o.append((fmt+'x%d')%(r[a],i-a)); a=i
    return ' '.join(o)

if A.tag:
    g=frames(A.tag); t=g[:,:,3]
    print(' tag bytes seen:',' '.join('%02X'%v for v in np.unique(t)))
    print(' per HDMI frame: picture entries (80)',hist((t==0x80).sum(1)),'| sound entries (C0)',hist((t==0xC0).sum(1)))
    f=g.reshape(-1,4); tt=f[:,3]; h=np.nonzero(tt==0xA0)[0]; pic=np.cumsum(tt==0x80); sp=np.diff(pic[h])
    print(' frame headers:',len(h),'| header entries: %s'%' '.join('[%02X %02X %02X %02X]'%tuple(x) for x in f[h[0]:h[0]+6]),'(A green, A red, B green, tag)')
    print(' picture samples between headers:',hist(sp))
    good=np.abs(sp-203299)<200                     # a lost capture frame shows as a gap of ~2 x 203,299 - 202,690
    if good.sum()>10:
        # the header sits at the start of the first burst after the frame start (0-127 samples late), so single gaps vary; the mean is exact
        runs=np.split(np.arange(len(sp)),np.nonzero(~good)[0]); r=max(runs,key=len); r=r[good[r]]
        print(' N64 frame length: mean of %d gaps in a row = %.2f +- %.1f picture samples (a header can sit up to 127 samples late; expected 203,299 = 263 x 773 in 240p; 202,912.5 per field in 480i)'%(len(r),sp[r].mean(),127/len(r)))
    print(' sound: %.1f entries per HDMI frame -> %.0f samples/s at 60.00 frames/s'%((t==0xC0).sum()/len(g),(t==0xC0).sum()/len(g)*60))

if A.conv:
    g=frames(A.conv).reshape(-1,4); y1=g[:,2].astype(np.int16); e=np.nonzero(y1>=30)[0]; v=y1[e]
    kind=np.where(v>110,2,np.where(v>=54,1,0)); 
    for h in np.nonzero(v==50)[0]: kind[max(h-5,0):h+1]=2       # the header: its last entry (level 50) and the five before it, however many controllers are plugged in
    lv=v[kind==0]; sm=lv>=47; sm[1:]&=lv[:-1]<45; st=np.nonzero(sm)[0]; sp=np.diff(st)
    print(' levels of pixel B (flags):',hist(lv))
    print(' samples between starts of horizontal sync:',hist(sp))
    v49=lv[st]==49; top=np.nonzero(v49[1:]&~v49[:-1])[0]+1; fl=np.diff(top); print(' lines between starts of vertical sync:',hist(fl))
    print(' mode:', '480i (fields of 263 and 262 lines)' if 262 in fl else '240p (263 lines every field)')
    if len(top)>2:
        a=top[1]; last=None; start=0; n=int(fl[1])
        print(' line layout as level x samples, from the start of horizontal sync, for one field:')
        for i in range(n+1):
            s=rle(lv[st[a+i]:st[a+i+1]]) if i<n else None
            if s!=last:
                if last is not None: print('   lines %3d-%3d: %s'%(start,i-1,last))
                last=s; start=i
    print(' level = (1225*128 + 467*flags + 256) >> 12 for a picture entry: 38 = flags 00-05, 39 = 06-0D, 42 = 20-28, 47 = 4C-54, 48 = 55-5C, 49 = 5D-65')

if A.flags:
    g=frames(A.flags)[:,:,3]; run=np.zeros(g.shape,bool); run[:,1:]=g[:,1:]==g[:,:-1]; run[:,:-1]|=g[:,:-1]==g[:,1:]      # flags come in runs;
    u,n=np.unique(g[run],return_counts=True); k=(n>=30*len(g))&(u!=0)                                                 # a sound entry's byte stands alone
    print(' flag values (in runs of 2 or more, 30+ times a frame):')
    names=('field','vertical blank','horizontal blank','vertical sync','horizontal sync','burst gate','composite sync','bit 7')
    for a,b in zip(u[k],n[k]): print('   %02X: %7.0f per frame   %s'%(a,b/len(g),', '.join(names[i] for i in range(8) if a>>i&1)))
    m=g[len(g)//2][FP//2:FP//2+6*960]; print(' a stretch from the middle of one frame (value x pairs; 00 = picture or no data):',rle(m,'%02X')[:500])
