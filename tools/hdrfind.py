"""Where the frame header's six entries are, however many controllers are plugged in: header() for the converting mode, exact() for the exact ones.

header() goes by pixel B's level alone.

The last one (A8) has level 50, which nothing else has. The five before it (A0 to A4) read more than 110 with a controller, else 47 48 48 48 49,
and so look like sync marks. Mostly the six are one block, but in the full rows at the top of an HDMI frame they come apart. They can only
sit where a run ends, and a run is 128 units: a picture sample is 1, a sound sample 2, a header entry 0 (docs/stream-format.md, "The rule behind
the runs"). So they are looked for from A8 back in steps of 128.      SPDX-License-Identifier: GPL-3.0-or-later"""
from bisect import bisect_left
import numpy as np
NEED=(49,48,48,48,47)                                                      # A4, A3, A2, A1, A0 with nothing plugged in
TOP=16*960                                                                 # slots: above, what piled up in the blank rows of HDMI is sent in one go
BACK=96*128+6                                                              # as much as piles up in the blank rows and goes out at the top: one header was seen spread over 3,461 entries
NEAR=100000; MANY=4                                                        # more 50s than this within so many entries on either side: not the stream
def fits(y,t): return y==NEED[t] or (t>0 and y>110)                        # A4 has no controller
def _apart(v,h):
    """the places of A4 .. A0 for the A8 at h, or None if they are not all there. v: the levels, a list"""
    w=np.asarray(v); z=np.nonzero(w==50)[0]; a=int(z[-1])+1 if len(z) else 0
    best=[None,99]; lit=(np.nonzero(w[a:]>110)[0]+a).tolist()                  # with a controller: sure to be part of this header
    if len(lit)>20: return None                                                # each one left out costs 6: no way to stay below 99. An ordinary picture
    units=np.r_[0,np.cumsum(np.where((w>=54)&(w<=110),2,1))].tolist()      # before each entry
    seen={}                                                                    # the way on from (place, how many found) is the same however it was reached: only the best goes on
    def go(p,t,run,cost,got):
        if cost>=best[1]: return
        c=cost+6*sum(k>p and k not in got for k in lit)
        if c>=seen.get((p,t),999): return
        seen[p,t]=c
        if t==5:
            cost+=6*sum(k not in got for k in lit)
            if cost<best[1]: best[:]=[got,cost]
            return
        if run>96: return
        q=p; more=[]; c=cost                                                   # how many of the wanted ones end this run: any number that fits
        opts=[(p,t,cost,got)]
        while t+len(more)<5 and q>=0 and fits(v[q],t+len(more)): more.append(q); q-=1; opts.append((q,t+len(more),None,got+more[:]))
        for q,u,_,g in reversed(opts):
            c=cost
            if u>t:                                                            # one that looks like the samples around it is taken only if nothing else fits
                near={v[q] if q>=0 else 0,v[p+1] if run else 0}; c+=.1+sum(v[k] in near for k in g[t:])      # .1: and of two such places, the one that keeps them together
            if u==5: go(q,5,run,c,g); continue
            k=bisect_left(units,units[q+1]-128)                                # one run back
            if units[k]==units[q+1]-128: go(k-1,u,run+1,c,g)
    go(h-1,0,0,0,[]); return best[0]
def header(y,top=None):
    """y: pixel B's level of the entries in use (30 and more), in order -> True where an entry belongs to a header. top: look for the leftovers of
    cut headers in the first so many entries only (a live viewer has no time for more)"""
    y=np.asarray(y); m=(y>110)|(y==50); H=np.nonzero(y==50)[0]
    c=H[H>=5]; c=c[y[c-1]==49]                                                 # whole ones
    for t in range(1,5): x=y[c-1-t]; c=c[(x==NEED[t])|(x>110)]
    # port 1 looks empty, but an entry with a controller is left over before it: that one can be the real A0, and what stands here a sync mark's sample
    L=np.nonzero(y>110)[0]; n=np.searchsorted(L,c-5); p=np.searchsorted(H,c)
    if len(L): c=c[(y[c-5]>110)|(n==0)|(L[n-1]<np.maximum(c-BACK,np.where(p>0,H[p-1],-1)))]
    for t in range(5): m[c-1-t]=True
    # the others are looked for one by one, unless there are too many: the stream has one header in about 200,000 entries, an ordinary picture (the card
    # not set up, after a restart of the console) has thousands of 50s, and each search takes about a millisecond
    few=np.searchsorted(H,H+NEAR)-np.searchsorted(H,H-NEAR)<=MANY
    H=H[few]
    for h in H[~np.isin(H,c)].tolist():
        a=max(h-BACK-64,0); g=_apart(y[a:h].tolist(),h-a)
        if g: m[np.array(g)+a]=True
        else:                                                                  # cut off by the start of y, or by a lost frame: what stands right before the 50
            t=0
            while t<5 and h>t and fits(int(y[h-1-t]),t): t+=1
            if t==h: m[:h]=True
    # what is left of a header that was cut (a lost frame, the ends of a grab): real sync marks last 29 samples and more
    for k in range(max(len(y)-5,0),len(y)):                                    # cut off by the end
        if y[k]>110 and all(x>110 or x in (48,49) for x in y[k+1:].tolist()): m[k:]=True; break
    q=np.nonzero(~m[:top]&(y[:top]<54))[0]; w=y[q]; w=np.diff(np.r_[False,w>=47,False].astype(np.int8)); a_,b_=np.nonzero(w==1)[0],np.nonzero(w==-1)[0]
    i=(b_-a_<=5)&(a_>0)&(b_<len(q)); d=np.zeros(len(q)+1,np.int8); d[a_[i]]=1; d[b_[i]]=-1; m[q[np.cumsum(d[:-1])>0]]=True
    return m
def exact(g,f030):
    """g: every slot of one HDMI frame (n x 4 bytes) in the card's exact mode f030 (2, 4 or 6) -> the slots where a header in one piece begins (A0).
    Found by the last entry: A green 0C, A blue 16 (PAL 6A), A red 04. Not in the top rows, where the six come apart and black samples between them
    would pass for empty ports; and only at the end of a run, with empty slots after it, so that a picture sample of that colour is not taken for it."""
    e=g[5:]; blue=(e[:,1]==0x16)|(e[:,1]==0x6A)
    k=(e[:,0]==0x0C)&(e[:,2]==0)&(((e[:,1]==4)&(e[:,3]==0xA8)) if f030==2 else blue&(e[:,3]==(4 if f030==4 else 0)))
    o=[]
    for i in np.nonzero(k)[0].tolist():
        h=g[i:i+5]
        if i<TOP or i+136>len(g) or g[i+6:i+136].any() or h[:,0].any() or (h[:4,2]&0x7F).any() or h[4,2]: continue
        if f030==2 and h[:,3].tolist()!=[0xA0,0xA1,0xA2,0xA3,0xA4]: continue
        if f030!=2 and (h[:4,1].any() or h[4,1]>1 or h[4,3]): continue
        o.append(i)
    return o
