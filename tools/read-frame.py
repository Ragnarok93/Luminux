"""Check the same local-only, raw RFB 3.8 connection used on Android."""
import socket, struct, sys
from PIL import Image
from pathlib import Path
import time
s = socket.socket(socket.AF_UNIX)
s.settimeout(15)
s.connect(sys.argv[1])
def read(n):
    b = bytearray()
    while len(b) < n:
        data = s.recv(n-len(b))
        if not data: raise EOFError("truncated frame")
        b += data
    return b
assert read(12) == b"RFB 003.008\n"
s.sendall(b"RFB 003.008\n")
assert 1 in read(read(1)[0])
s.sendall(b"\1")
assert read(4) == bytes(4)
s.sendall(b"\1")
w,h = struct.unpack(">HH",read(4))
assert (w,h) == (1280,720)
read(16)
read(int.from_bytes(read(4),"big"))
s.sendall(bytes([0,0,0,0,32,24,0,1,0,255,0,255,0,255,16,8,0,0,0,0]))
s.sendall(struct.pack(">BBHi",2,0,1,0))
# Send real key events to the focused guest terminal and verify persistent guest writes.
for char in "echo luminux > inputcheck\ncat inputcheck\nuname -m\nid -u\n":
    for pressed in (1,0):
        s.sendall(struct.pack(">BBHI",4,pressed,0,0xff0d if char=="\n" else ord(char)))
time.sleep(3)
s.sendall(struct.pack(">BBHHHH",3,0,0,0,w,h))
assert read(2) == bytes(2)
frame=Image.new("RGB",(w,h))
pixels = bytearray()
for i in range(int.from_bytes(read(2),"big")):
    x,y,rw,rh,encoding = struct.unpack(">HHHHi",read(12))
    assert encoding == 0 and rw <= w and rh <= h
    rect=read(rw*rh*4)
    pixels += rect
    frame.paste(Image.frombytes("RGB",(rw,rh),bytes(rect),"raw","BGRX"),(x,y))
frame.save("desktop.png")
assert len(pixels) and len(set(pixels)) > 4
assert Path("/tmp/lx/home/luminux/inputcheck").read_text().strip() == "luminux"
print("ARM64 desktop frame received",w,h,len(pixels))
