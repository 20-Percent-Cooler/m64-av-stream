"""Build convlut.npy: the table that turns the capture card's converted bytes (Y,Cb,Cr with 0xF030=0x00, 0xF039=0x04) back into
the N64's 7-bit R,G,B. The card's conversion, as found by fitting (data/convint.txt; exact for 98.8 % of measured samples):
    Y  = (1225 R + 2405 G + 467 B + 256) >> 12
    Cb = ((-690 R - 1356 G + 2049 B + 64) >> 12) + 128
    Cr = ((2048 R - 1713 G - 331 B) >> 12) + 128
Every 7-bit colour (even values 0..254) is converted forward and stored under its (Y,Cb,Cr). Values the formula never
produces take the colour of a produced neighbour (+-1 in up to two bytes); the rest take a rounded real-valued inverse.
Where two colours share one value (1.9 % of colours) the darker one is kept. 48 MB, takes about a minute.

Also writes convlut8.npy (64 MB) for a console that sends 8-bit colour (M64 menu: 7-Bit Color off, with a filter that makes
in-between shades). About four 8-bit colours share each value, so it holds their mean: by the formula never more than one off
in a colour. Its fourth byte is 1 where a 7-bit colour gives the value too: avview4.py tells the two cases apart with it.
usage: mklut.py [8]     (writes both beside this script; 8 = only convlut8.npy, a few seconds)"""
import os,sys,itertools,numpy as np
HERE=os.path.dirname(os.path.abspath(__file__)); m=np.loadtxt(os.path.join(HERE,'..','data','convint.txt'),dtype=np.int64); SH=12
A=m[:9].reshape(3,3)/4096.0; c=np.array([m[9]/4096.0,128+m[10]/4096.0,128+m[11]/4096.0]); Ai=np.linalg.inv(A)
lut=np.zeros((1<<24,3),np.uint8); CH=1<<20
def code(R,G,B):                                 # the card's conversion: Y, Cb, Cr as one number
    Y=(m[0]*R+m[1]*G+m[2]*B+m[9])>>SH; Cb=((m[3]*R+m[4]*G+m[5]*B+m[10])>>SH)+128; Cr=((m[6]*R+m[7]*G+m[8]*B+m[11])>>SH)+128
    return (np.clip(Y,0,255)<<16)|(np.clip(Cb,0,255)<<8)|np.clip(Cr,0,255)
def table8():
    N=1<<24; G=np.repeat(np.arange(256),256); B=np.tile(np.arange(256),256); out=np.zeros((N,4),np.uint8); cnt=np.zeros(N,np.int32); s=np.zeros((3,N),np.int32)
    for R in range(256):
        k=code(R,G,B); np.add.at(cnt,k,1)
        for i,v in enumerate((np.full(65536,R),G,B)): np.add.at(s[i],k,v)
        if R%2==0: out[k[(G%2==0)&(B%2==0)],3]=1
    for a in range(0,N,CH):                      # values no colour gives (the formula is one off now and then): the real-valued inverse
        i=np.arange(a,a+CH); v=np.c_[i>>16,(i>>8)&255,i&255].astype(np.float32); inv=np.clip(np.round((v+0.5-c)@Ai.T),0,255); n=cnt[a:a+CH]
        for j in range(3): out[a:a+CH,j]=np.where(n>0,np.round(s[j,a:a+CH]/np.maximum(n,1)),inv[:,j])
    np.save(os.path.join(HERE,'convlut8.npy'),out); print('8-bit colours: values used',int((cnt>0).sum()),'-> convlut8.npy')
table8()
if '8' in sys.argv[1:]: sys.exit()
for s in range(0,1<<24,CH):                      # fallback: real-valued inverse, rounded to even
    i=np.arange(s,s+CH); v=np.c_[i>>16,(i>>8)&255,i&255].astype(np.float32)
    lut[s:s+CH]=np.clip(2*np.round(((v+0.5-c)@Ai.T)/2),0,254).astype(np.uint8)
i=np.arange(1<<21,dtype=np.int64); R,G,B=(i>>14)<<1,((i>>7)&127)<<1,(i&127)<<1
k=code(R,G,B); done=np.zeros(1<<24,bool)
lut[k[::-1]]=np.c_[R,G,B].astype(np.uint8)[::-1]; done[k]=True; print('values the formula produces:',int(done.sum()))
base=done.copy(); src=lut.copy(); a=np.arange(1<<24,dtype=np.int64); y,cb,cr=a>>16,(a>>8)&255,a&255
for d in sorted(itertools.product((-1,0,1),repeat=3),key=lambda d:sum(map(abs,d)))[1:19]:
    yy,bb,rr=y+d[0],cb+d[1],cr+d[2]; ok=(~done)&(yy>=0)&(yy<256)&(bb>=0)&(bb<256)&(rr>=0)&(rr<256); n=(yy[ok]<<16)|(bb[ok]<<8)|rr[ok]; h=base[n]; t=a[ok][h]; lut[t]=src[n[h]]; done[t]=True
np.save(os.path.join(HERE,'convlut.npy'),lut); print('filled from neighbours:',int(done.sum()-base.sum()),'-> convlut.npy')
