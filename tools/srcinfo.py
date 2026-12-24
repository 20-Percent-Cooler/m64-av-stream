"""What the capture card gets and how it is set up, with a check of everything the raw stream needs. avview4.py shows it in its
window (menu Source, command-I); by itself it prints the card's part once, also while a viewer runs (whose picture stumbles for a
moment: the card doesn't like questions while it captures). It only reads.
usage: srcinfo.py

Every row is (kind, name, value, what to do): kind '#' a title, 'ok' / 'bad' a checked setting, '-' plain information."""
import os,sys,plistlib,subprocess
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__))); import cardctl
NAME='MR AV Adapter'; CHIP={0x2130:'MS2130',0x2131:'MS2131'}; EDID=0x1C3A      # EDID: the chip's own copy (see cardname.py)
MODES={(0x00,0x04):'colour, converted (for watching)',(0x06,0x00):'exact, for mono sound',(0x04,0x00):'exact, without tags',(0x02,0x00):'exact, with tags (for measuring)',(0x10,0xA4):'normal picture'}
def usb():
    """name, chip and link speed as macOS sees them; None: no card, {}: can't ask"""
    try: l=plistlib.loads(subprocess.run(['ioreg','-r','-c','IOUSBHostDevice','-a','-d1'],capture_output=True,timeout=5).stdout)
    except Exception: return {}
    for d in l:
        if d.get('idVendor')==cardctl.VID and d.get('idProduct') in cardctl.PIDS: return dict(name=d.get('USB Product Name','?'),pid=d['idProduct'],speed=d.get('UsbLinkSpeed',0))
    return None
def monitor(c):
    e=c.peek(EDID,128)
    if e[:8]!=bytes.fromhex('00ffffffffffff00'): return None
    for s in (54,72,90,108):
        if e[s:s+4]==b'\0\0\0\xfc': return e[s+5:s+18].split(b'\n')[0].decode('ascii','replace').strip()
def read(c):
    """the card's registers: about 0.2 s"""
    return dict(name=monitor(c),timing=c.timing(4),reg={a:c.rd(a) for a in (0xF030,0xF039,0xF65C,0xF65E,0xF6B0,0xF6BE,0xF6BF)})
def rows(u,k,mode=None,at=None):
    """u: usb(), k: read() or None when the card can't be asked, mode: the (0xF030, 0xF039) the viewer wants, at: when they were read"""
    o=[('#','Capture card','','')]+([('-','Asked at',at+' (again: menu Source; the picture stumbles for a moment)','')] if at else []); add=lambda good,n,v,fix='': o.append(('ok' if good else 'bad',n,v,'' if good else fix))
    if u is None: add(False,'Card','not found','Plug the MS2130 / MS2131 card into a USB 3 port.'); return o
    if u:
        add(True,'Card','%s, %s chip'%(u['name'],CHIP.get(u['pid'],'?')))
        if u['speed']: add(u['speed']>=5e9,'USB link','%g Gb/s'%(u['speed']/1e9) if u['speed']>=1e9 else '%g Mb/s'%(u['speed']/1e6),'Too slow for the uncompressed picture: use a USB 3 port and cable.')
    if k is None: o.append(('-','Settings','can\'t be read: another program holds the card','')); return o
    r=k['reg']; add(k['name']==NAME,'Name shown to the M64',k['name'] or 'not found','For the raw stream it must be exactly "%s": tools/cardname.py "%s", then restart the M64.'%(NAME,NAME))
    m=(r[0xF030],r[0xF039]); v='%s (F030 = %02X, F039 = %02X)'%(MODES.get(m,'unknown'),*m)
    if mode is None: o.append(('-','Card mode',v,''))
    else: add(m==mode,'Card mode',v,'The viewer sets it by itself in a moment; if not, replug the card.')
    fix='tools/rawmode.py on sets it; the viewer does too when it starts.'
    one=r[0xF65C]==0x10 and r[0xF65E]==0x10; add(one,'Scaling','none, 1:1' if one else 'on (F65C = %02X, F65E = %02X)'%(r[0xF65C],r[0xF65E]),fix)
    off=r[0xF6BE]==0x11 and r[0xF6BF]==0x11; add(off,'Colour processing','off' if off else 'on (F6BE = %02X, F6BF = %02X)'%(r[0xF6BE],r[0xF6BF]),fix)
    add(r[0xF6B0]==0,'Sharpening','off' if r[0xF6B0]==0 else 'on (F6B0 = %02X)'%r[0xF6B0],fix)
    o.append(('#','HDMI signal','','')); t=k['timing']
    if not t: add(False,'Signal','none','Is the M64 on, and its HDMI cable in the card\'s input?'); return o
    full=(t['width'],t['height'])==(1920,1080); add(full,'Size','%d x %d (%d x %d with blanking)'%(t['width'],t['height'],t['htotal'],t['vtotal']),'The raw stream is always 1920 x 1080: this is a normal picture.')
    o+=[('-','Rate','%.2f Hz'%t['n64_hz'],''),('-','Pixel clock','%.2f MHz, %s'%(t['clock_mhz'],'HDMI' if t['hdmi'] else 'DVI'),'')]
    return o
def text(rs): return '\n'.join('\t'.join(x.replace('\t',' ').replace('\n',' ') for x in r) for r in rs)+'\n\f'
if __name__=='__main__':
    if len(sys.argv)>1: sys.exit(__doc__)
    u=usb(); k=None
    if u is not None:
        try:
            c=cardctl.Card()
            try: k=read(c)
            finally: c.close()
        except OSError as x: print(x)
    for a,n,v,f in rows(u,k): print('\n'+n if a=='#' else '  %-4s %-22s %s%s'%({'ok':'ok','bad':'!!'}.get(a,''),n,v,'\n       -> '+f if f else ''))
