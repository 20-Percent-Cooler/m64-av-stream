"""soundlive.c for Python: LiveFix(conversion).push(bytes n x 4) -> repaired samples n x 2 (left, right), a little later than they came in.
None from load() if the library isn't built (first lines of soundlive.c).      SPDX-License-Identifier: GPL-3.0-or-later"""
import ctypes,os,numpy as np
AHEAD=448                                                                  # samples it may hold back (HOP + LOOK)
def load():
    p=os.path.join(os.path.dirname(os.path.abspath(__file__)),'soundlive.dylib')
    if not os.path.exists(p): return None
    d=ctypes.CDLL(p); d.sl_new.restype=ctypes.c_void_p; d.sl_new.argtypes=[ctypes.c_void_p]; d.sl_free.argtypes=[ctypes.c_void_p]
    d.sl_push.argtypes=[ctypes.c_void_p,ctypes.c_void_p,ctypes.c_int,ctypes.c_int,ctypes.c_void_p]; return d
class LiveFix:
    def __init__(self,lib,m):
        m=np.array(np.ravel(m),np.int32); assert len(m)==12; self.d=lib; self.h=lib.sl_new(m.ctypes.data)
        if not self.h: raise ValueError('conversion without an inverse')
    def push(self,g,end=False):
        g=np.ascontiguousarray(g,np.uint8).reshape(-1,4); o=np.empty((len(g)+AHEAD,2),np.int16)
        return o[:self.d.sl_push(self.h,g.ctypes.data,len(g),int(end),o.ctypes.data)]
    def __del__(self):
        if getattr(self,'h',None): self.d.sl_free(self.h); self.h=None
