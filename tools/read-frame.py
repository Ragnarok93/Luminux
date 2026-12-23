"""Check the same local-only, raw RFB 3.8 connection used on Android."""
import socket, struct, sys
s = socket.socket(socket.AF_UNIX)
s.settimeout(15)
s.connect(sys.argv[1])
def read(n):
    b = s.recv(n, socket.MSG_WAITALL)
    assert len(b) == n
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
s.sendall(struct.pack(">BBHHHH",3,0,0,0,w,h))
assert read(2) == bytes(2)
pixels = bytearray()
for i in range(int.from_bytes(read(2),"big")):
    x,y,rw,rh,encoding = struct.unpack(">HHHHi",read(12))
    assert encoding == 0 and rw <= w and rh <= h
    pixels += read(rw*rh*4)
assert len(pixels) and len(set(pixels)) > 4
print("ARM64 desktop frame received",w,h,len(pixels))
