"""Build convlut.npy: the table that turns the capture card's converted bytes (Y,Cb,Cr with 0xF030=0x00, 0xF039=0x04) back into
the N64's 7-bit R,G,B. The card's conversion, as found by fitting (data/convint.txt; exact for 98.8 % of measured samples):
    Y  = (1225 R + 2405 G + 467 B + 256) >> 12
    Cb = ((-690 R - 1356 G + 2049 B + 64) >> 12) + 128
    Cr = ((2048 R - 1713 G - 331 B) >> 12) + 128
Every 7-bit colour (even values 0..254) is converted forward and stored under its (Y,Cb,Cr). Values the formula never
produces take the colour of a produced neighbour (+-1 in up to two bytes); the rest take a rounded real-valued inverse.
Where two colours share one value (1.9 % of colours) the darker one is kept. 48 MB, takes about a minute.
usage: mklut.py     (writes convlut.npy beside this script)"""
import os,itertools,numpy as np
HERE=os.path.dirname(os.path.abspath(__file__)); m=np.loadtxt(os.path.join(HERE,'..','data','convint.txt'),dtype=np.int64); SH=12
A=m[:9].reshape(3,3)/4096.0; c=np.array([m[9]/4096.0,128+m[10]/4096.0,128+m[11]/4096.0]); Ai=np.linalg.inv(A)
lut=np.zeros((1<<24,3),np.uint8); CH=1<<20
for s in range(0,1<<24,CH):                      # fallback: real-valued inverse, rounded to even
    i=np.arange(s,s+CH); v=np.c_[i>>16,(i>>8)&255,i&255].astype(np.float32)
    lut[s:s+CH]=np.clip(2*np.round(((v+0.5-c)@Ai.T)/2),0,254).astype(np.uint8)
i=np.arange(1<<21,dtype=np.int64); R,G,B=(i>>14)<<1,((i>>7)&127)<<1,(i&127)<<1
Y=(m[0]*R+m[1]*G+m[2]*B+m[9])>>SH; Cb=((m[3]*R+m[4]*G+m[5]*B+m[10])>>SH)+128; Cr=((m[6]*R+m[7]*G+m[8]*B+m[11])>>SH)+128
k=(np.clip(Y,0,255)<<16)|(np.clip(Cb,0,255)<<8)|np.clip(Cr,0,255); done=np.zeros(1<<24,bool)
lut[k[::-1]]=np.c_[R,G,B].astype(np.uint8)[::-1]; done[k]=True; print('values the formula produces:',int(done.sum()))
base=done.copy(); src=lut.copy(); a=np.arange(1<<24,dtype=np.int64); y,cb,cr=a>>16,(a>>8)&255,a&255
for d in sorted(itertools.product((-1,0,1),repeat=3),key=lambda d:sum(map(abs,d)))[1:19]:
    yy,bb,rr=y+d[0],cb+d[1],cr+d[2]; ok=(~done)&(yy>=0)&(yy<256)&(bb>=0)&(bb<256)&(rr>=0)&(rr<256); n=(yy[ok]<<16)|(bb[ok]<<8)|rr[ok]; h=base[n]; t=a[ok][h]; lut[t]=src[n[h]]; done[t]=True
np.save(os.path.join(HERE,'convlut.npy'),lut); print('filled from neighbours:',int(done.sum()-base.sum()),'-> convlut.npy')
