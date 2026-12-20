"""MS2130 / MS2131 capture card: pass-through on / off / show. Chip memory only (a replug restores the card).
"on" = no colour conversion, input taken as YCbCr 4:2:2, sharpening / luma / chroma processing off, scalers 1:1
(the "transparent mode" of steve-m/hsdaoh). usage: rawmode.py on|off|show"""
import sys,os; sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import cardctl
ON={0xF039:0x00,0xF030:0x02,0xF6B0:0x00,0xF6BE:0x11,0xF6BF:0x11,0xF65C:0x10,0xF65E:0x10,0xF600:0x80}
OFF={0xF039:0xA4,0xF030:0x10,0xF600:0x01}          # what our card had after plugging in
c=cardctl.Card(); print('before:',' '.join('%04X=%02X'%(a,c.rd(a)) for a in ON))
want={'on':ON,'off':OFF}.get(sys.argv[1] if len(sys.argv)>1 else 'show',{})
for a,v in want.items():
    try: c.wr(a,v)
    except OSError: pass                               # reported below; 0xF600 keeps bit 0 set on our card (reads 0x81): harmless
if want:
    print('after: ',' '.join('%04X=%02X'%(a,c.rd(a)) for a in ON))
    odd=['%04X reads %02X (wrote %02X)'%(a,c.rd(a),v) for a,v in want.items() if c.rd(a)!=v]
    if odd: print('did not take the written value:',', '.join(odd),'-- on our card only F600 (81 for 80) does this, and the stream is still exact')
c.close()
