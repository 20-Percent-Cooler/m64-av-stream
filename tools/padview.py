"""The controller in the stream: read the buttons from the frame header (docs/stream-format.md, "Frame header") as the
card's colour conversion shows it (avview4's mode), and draw them.

Exact in this mode: A, B, Z, Start, L, R, C-up, C-down, C-left and the L+R+Start bit. Whether the controls are handed over
CANNOT be seen: the card gives A blue 01 and 00 the same reading (measured 2026-12-22), so avview4 switches to an exact mode for a moment to read it. C-right is lost while some other buttons are held. The D-pad is worth less than one step of brightness, so it is not readable alone
(only seen as "something on the D-pad" with some buttons). The stick is not in the header."""
import os,numpy as np
from PIL import Image,ImageDraw,ImageFont
_m=np.loadtxt(os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','data','convint.txt')).astype(np.int64); _M=_m[:9].reshape(3,3)
def conv(r,g,b): return tuple(int((_M[i]@(r,g,b)+_m[9+i])>>12)+(128 if i else 0) for i in range(3))     # Y, Cb, Cr
SECOND={}                                                    # reading of A red -> second button byte (the one with fewer buttons)
for v in sorted(range(256),key=lambda v:(bin(v).count('1'),v)): SECOND.setdefault(conv(v,0,0),v)
# Readings the card gives one step off the formula: all 64 L / R / C combinations measured on the live stream, 2026-12-22.
for _v,_c in ((0x03,(1,127,129)),(0x0C,(3,126,134)),(0x0D,(4,125,134)),(0x12,(5,125,137)),(0x17,(7,124,139)),(0x18,(7,124,140)),
              (0x1E,(9,123,143)),(0x24,(10,122,146)),(0x2A,(12,121,149)),(0x30,(14,120,152))): SECOND[_c]=_v
def second(a):
    """A red's button byte from its reading: exact, else (reset bit with others: not all measured) the nearest within one step."""
    if a in SECOND: return SECOND[a]
    c=[(sum(abs(x-y) for x,y in zip(a,k)),bin(v).count('1'),v) for k,v in SECOND.items() if max(abs(x-y) for x,y in zip(a,k))<=1]
    if c: SECOND[a]=min(c)[2]; return SECOND[a]
def _first(tag):                                             # brightness of B -> (first button byte without D-pad, D-pad seen)
    f={}
    for d in (0,8,4,2,1,10,9,6,5):
        for k in range(0,256,16): f.setdefault(conv(tag,0x80,k|d)[0],(k,d>0))
    return f
TAGS=(0xA0,0xA1,0xA2,0xA3); FIRST=[_first(t) for t in TAGS]; GONE=[conv(t,0,0)[0] for t in TAGS]      # ports 1 to 4; GONE: B green = 0, no controller
LAST=conv(4,0x0C,0x16); FREE=conv(0,0,0); HANDED=conv(0,0,1)
def read(y,cb,cr,y1,i):
    """Header whose last entry (A8) is entry i: (port 1, port 2, port 3, port 4, handed over), or None if it is not whole. A port is
    (first byte, second byte, D-pad seen), or None with no controller."""
    e=lambda k:(int(y[k]),int(cb[k]),int(cr[k]))
    if i<5 or e(i)!=LAST or e(i-1) not in (FREE,HANDED): return None
    ports=[]
    for n in range(4):
        a,l=e(i-5+n),int(y1[i-5+n])
        if l==GONE[n]: ports.append(None); continue
        f=FIRST[n].get(l)
        b=second(a)
        if f is None or b is None: return None
        ports.append((f[0],b,f[1]))
    return (*ports,e(i-1)==HANDED)
N1=((0x80,'A'),(0x40,'B'),(0x20,'Z'),(0x10,'Start')); N2=((0x80,'reset'),(0x20,'L'),(0x10,'R'),(8,'C-up'),(4,'C-down'),(2,'C-left'),(1,'C-right'))
def names(p):
    if p is None: return 'none connected'
    return '+'.join([n for m,n in N1 if p[0]&m]+[n for m,n in N2 if p[1]&m]+(['D-pad'] if p[2] else [])) or '-'

ROW=72; PADH=2*ROW; _PW,_PH=536,112; OFF=(62,62,66); INK=(150,150,155)
def _font(z): return ImageFont.load_default(size=z)
def panel(w,st):
    """The strip with the four controllers (1 2 above 3 4), w x PADH, for a state from read() (None: no header seen)."""
    q=[_pad(w//2 if n%2==0 else w-w//2,n+1,st[n] if st else None,st is not None) for n in range(4)]
    return np.concatenate([np.concatenate(q[:2],1),np.concatenate(q[2:],1)],0)
def _pad(w,num,p,seen):
    k=3; im=Image.new('RGB',(_PW*k,_PH*k),(18,18,18)); d=ImageDraw.Draw(im); b1,b2,dp=p or (0,0,False)
    def label(x,y,t,z,on,ink=None): d.text((x*k,y*k),t,font=_font(z*k),fill=ink or ((0,0,0) if on else INK),anchor='mm')
    def disc(x,y,r,t,on,col,z=13): d.ellipse([(x-r)*k,(y-r)*k,(x+r)*k,(y+r)*k],fill=col if on else OFF); label(x,y,t,z,on)
    def bar(x,y,bw,bh,t,on,col=(240,240,240)): d.rounded_rectangle([(x-bw/2)*k,(y-bh/2)*k,(x+bw/2)*k,(y+bh/2)*k],6*k,fill=col if on else OFF); label(x,y,t,13,on)
    c=_PW//2; label(c-90,18,str(num),20,False,(255,255,255) if p else (90,90,94)); start=b1&0x10 or b2&0x80      # L+R+Start: the controller sends its reset bit in place of Start
    bar(c-190,18,90,20,'L',b2&0x20); bar(c+190,18,90,20,'R',b2&0x10); bar(c,92,70,22,'Z',b1&0x20)
    disc(c,42,15,'S',start,(255,70,70))
    x,y=c-190,72
    for q in ((x-9,y-28,x+9,y+28),(x-28,y-9,x+28,y+9)): d.rounded_rectangle([v*k for v in q],3*k,fill=(200,200,200) if dp else (40,40,43))
    label(x,y,'?',14,dp)
    disc(c+82,78,15,'B',b1&0x40,(60,220,90)); disc(c+112,98,13,'A',b1&0x80,(90,150,255))
    for dx,dy,t,m in ((0,-20,'\u25b2',8),(0,20,'\u25bc',4),(-20,0,'\u25c0',2),(20,0,'\u25b6',1)):
        X,Y=x+380+dx,y+dy; on=b2&m; d.ellipse([(X-11)*k,(Y-11)*k,(X+11)*k,(Y+11)*k],fill=(255,215,50) if on else OFF)
        s=5; tri={8:((0,-s),(-s,s-1),(s,s-1)),4:((0,s),(-s,1-s),(s,1-s)),2:((-s,0),(s-1,-s),(s-1,s)),1:((s,0),(1-s,-s),(1-s,s))}[m]
        d.polygon([((X+a)*k,(Y+b)*k) for a,b in tri],fill=(0,0,0) if on else INK)
    if p is None: label(c,66,'not connected' if seen else 'no button data',15,False,(255,170,60))
    out=np.full((ROW,w,3),18,np.uint8); h=min(w*_PH//_PW,ROW); b=w if h<ROW else h*_PW//_PH      # a wide window (--full): as high as the row, in the middle
    y,x=(ROW-h)//2,(w-b)//2; out[y:y+h,x:x+b]=np.asarray(im.resize((b,h),Image.LANCZOS)); return out
def banner(w):
    im=Image.new('RGB',(w,46),(190,20,20)); d=ImageDraw.Draw(im)
    d.text((w//2,14),'CONTROLS HANDED OVER TO THE AV ADAPTER',font=_font(19),fill=(255,255,255),anchor='mm')
    d.text((w//2,34),'hold left + right shoulder + Z + Start for 1 second to get them back',font=_font(15),fill=(255,255,255),anchor='mm')
    return np.asarray(im)
def data(w,h,hraw,blank,levels,empty):
    """The raw data as text: the six header entries (A red, green, blue and B's level), and what moved elsewhere."""
    im=Image.new('RGB',(w,h),(8,8,24)); d=ImageDraw.Draw(im); f=_font(13); g=(150,220,255)
    d.text((8,3),'HEADER (live)',font=f,fill=(255,255,255))
    for i,t in enumerate(('A0','A1','A2','A3','A4','A8')):
        x=8+i*108; d.text((x,20),t,font=f,fill=INK)
        if not hraw: continue
        r=tuple(hraw[2][i]); known='%02X 00 00'%SECOND[r] if r in SECOND and not (i==4 and r==HANDED) else '00 00 01' if r==HANDED else '04 0C 16' if r==LAST else '~%d %d %d'%tuple(hraw[0][i])      # exact where the reading has one meaning
        b=FIRST[i].get(hraw[1][i]) if i<4 else None; low='B: %02X%s'%(b[0],' +D-pad' if b[1] else '') if b else 'level %d'%hraw[1][i]
        busy=(i<4 and (known!='00 00 00' or b and any(b))) or r==HANDED
        d.text((x+22,20),known,font=f,fill=(255,215,50) if busy else g); d.text((x+22,36),low,font=f,fill=(255,215,50) if busy else g)
    hot=(255,120,90); d.text((8,58),'ELSEWHERE',font=f,fill=(255,255,255))
    d.text((100,58),'blank samples changed: %d'%blank,font=f,fill=hot if blank else g); d.text((310,58),'new flag levels: %s'%(levels or 'none'),font=f,fill=hot if levels else g)
    d.text((490,58),'empty slots in use: %d'%empty,font=f,fill=hot if empty else g)
    return np.asarray(im)
