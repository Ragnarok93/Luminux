"""Check the same local-only, raw RFB 3.8 connection used on Android."""
import socket, struct, sys
from PIL import Image
from pathlib import Path
import time

def check_x11(directory):
    assert all((directory/name).is_dir() for name in ("auth-c","auth-l"))
    assert (directory/".X81-lock").read_text().strip() == "1"
    assert (directory/"display-ready").read_text().strip() == "81"
    auth = directory/"auth"
    assert auth.stat().st_mode & 0o777 == 0o600
    raw = auth.read_bytes()
    assert raw[:2] == b"\x01\x00"  # FamilyLocal
    host_len = int.from_bytes(raw[2:4],"big")
    assert raw[4:4+host_len] == socket.gethostname().encode()
    protocol = b"MIT-MAGIC-COOKIE-1"
    assert raw[4+host_len:-16] == b"\x00\x0281\x00\x12" + protocol + b"\x00\x10"
    cookie = raw[-16:]
    assert len(cookie)==16 and any(cookie)
    def setup(name, data, screen=False):
        with socket.socket(socket.AF_UNIX) as x:
            x.settimeout(5)
            x.connect(str(directory/".X11-unix"/"X81"))
            x.sendall(struct.pack("<BBHHHHH",ord("l"),0,11,0,len(name),len(data),0)
                      + name + bytes(-len(name)%4) + data + bytes(-len(data)%4))
            if not screen: return x.recv(1)
            # The X11 setup reply describes the current root screen as
            # pixels and millimetres after the vendor and pixmap formats.
            def exact(length):
                data=bytearray()
                while len(data)<length:
                    chunk=x.recv(length-len(data))
                    assert chunk
                    data.extend(chunk)
                return data
            header=exact(8)
            assert header[0]==1
            length=struct.unpack_from("<H",header,6)[0]*4
            reply=exact(length)
            assert reply[20]>0
            vendor=struct.unpack_from("<H",reply,16)[0]
            offset=32+((vendor+3)//4)*4+reply[21]*8
            return struct.unpack_from("<4H",reply,offset+20)
    assert setup(b"",b"")==b"\x00", "missing cookie was accepted"
    assert setup(protocol,bytes(16))==b"\x00", "invalid cookie was accepted"
    assert setup(protocol,cookie)==b"\x01", "session cookie was rejected"
    print("Verified private X11 authentication with blocked lock paths")
    return lambda: setup(protocol,cookie,screen=True)

screen_geometry=check_x11(Path(sys.argv[1]).parent)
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
assert (w,h) == ((1920,1080) if sys.argv[3] == "11001" else (1280,720))
read(16)
read(int.from_bytes(read(4),"big"))
s.sendall(bytes([0,0,0,0,32,24,0,1,0,255,0,255,0,255,16,8,0,0,0,0]))
s.sendall(struct.pack(">BBHii",2,0,2,0,-239))
def move(x,y):
    s.sendall(struct.pack(">BBHH",5,0,x,y))
    time.sleep(.25)
move(40,40)
# Send real key events to the focused guest terminal and verify persistent guest writes.
root = Path(sys.argv[2])
for char in "echo luminux > inputcheck\ncat inputcheck\nuname -m\nid -u > runuid\ncat runuid\nprintenv VK_DRIVER_FILES > /tmp/chosen-vk\n":
    for pressed in (1,0):
        s.sendall(struct.pack(">BBHI",4,pressed,0,0xff0d if char=="\n" else ord(char)))
time.sleep(3)
cursors=[]
def read_update(incremental):
    s.sendall(struct.pack(">BBHHHH",3,int(incremental),0,0,w,h))
    assert read(2) == bytes(2)
    frame=None if incremental else Image.new("RGB",(w,h))
    pixels = bytearray()
    for i in range(int.from_bytes(read(2),"big")):
        x,y,rw,rh,encoding = struct.unpack(">HHHHi",read(12))
        if encoding == -239:
            assert rw<=256 and rh<=256
            read(rw*rh*4)
            stride=(rw+7)//8
            mask=read(stride*rh)
            spans=[]
            for row in range(rh):
                xs=[col for col in range(rw) if mask[row*stride+col//8] & (128>>(col%8))]
                if xs: spans.append((min(xs),max(xs)))
            print("Cursor mask",rw,rh,x,y,spans)
            if spans: cursors.append((x,y,spans))
            continue
        assert encoding == 0 and x+rw <= w and y+rh <= h
        rect=read(rw*rh*4)
        pixels += rect
        if frame is not None: frame.paste(Image.frombytes("RGB",(rw,rh),bytes(rect),"raw","BGRX"),(x,y))
    return frame,pixels

def capture(incremental=False):
    # TigerVNC can answer a full request with a cursor change alone.
    # Preserve the cursor event, then explicitly request the screen again.
    for _ in range(8):
        frame,pixels=read_update(incremental)
        if incremental or len(pixels)==w*h*4:
            return frame,pixels
    raise AssertionError("Did not receive a complete raw framebuffer")

frame,pixels=capture()
frame.save(sys.argv[4])
# A pointer transition into QTerminal must reach the in-app keyboard detector.
move(w//2,h//2)
for _ in range(6):
    capture()
    if len(cursors)>=2 and cursors[-1]!=cursors[0]: break
    time.sleep(.1)
assert len(cursors)>=2 and cursors[-1]!=cursors[0], "No terminal cursor transition"
assert len(pixels) and len(set(pixels)) > 4
assert (root/"home/luminux/inputcheck").read_text().strip() == "luminux"
assert (root/"home/luminux/runuid").read_text().strip() == sys.argv[3]
print("Verified graphical terminal UID",sys.argv[3])
print("ARM64 desktop frame received",w,h,len(pixels))

# Execute the actual menu entries inside the focused guest terminal.
# A cancelled request should leave the desktop running for another attempt.
tmp=Path(sys.argv[1]).parent
request=tmp/"end-session.request"
for action in ("shutdown","logout","leave"):
    entry=tmp/"luminux-share"/"applications"/f"lxqt-{action}.desktop"
    command=next(line[5:] for line in entry.read_text().splitlines() if line.startswith("Exec="))
    expected="/bin/sh /tmp/luminux-bin/lxqt-leave"
    if action!="leave": expected+=" --"+action
    assert command==expected, command
    assert not request.exists()
    for char in command+"\n":
        for pressed in (1,0):
            s.sendall(struct.pack(">BBHI",4,pressed,0,0xff0d if char=="\n" else ord(char)))
    for _ in range(60):
        if request.is_file(): break
        time.sleep(.05)
    assert request.is_file() and request.stat().st_size==0, action
    request.unlink()
    print("Verified session-only confirmation request from LXQt",action)

# Exercise the same private request files and audio socket as DesktopMedia.
import os, select, stat, wave, math
tmp = Path(sys.argv[1]).parent
print("Graphics probe:", (tmp/"graphics").read_text())
reason, renderer = (tmp/"graphics").read_text().splitlines()[:2]
assert reason in ("disabled", "no-node")
if sys.argv[3]=="1000":
    assert (tmp/"graphics").read_text().splitlines()[2]=="/tmp/Xvnc", "bundled server did not run"
assert "llvmpipe" in renderer.lower() or "softpipe" in renderer.lower()
vk_status, vk_name = (tmp/"graphics").read_text().splitlines()[3:5]
assert vk_status == ("software-driver" if sys.argv[3]=="1000" else "software-disabled"), vk_status
assert "llvmpipe" in vk_name.lower(), vk_name
icd=(tmp/"chosen-vk").read_text().strip()
assert icd.startswith("/usr/share/vulkan/icd.d/lvp") and icd.endswith(".json"), icd
print("Verified Vulkan X11 presentation with",vk_name,icd)
assert (tmp/"graphics").read_text().splitlines()[6]=="gears"
if sys.argv[3]=="1000":
    # Use the actual launcher helpers on the CPU-only runner. Zink over
    # Lavapipe must be rejected unless software is explicitly requested.
    launcher=Path("tools/desktop.sh").read_text()
    helpers=launcher[launcher.index("enable_zink()"):launcher.index("# End Zink helpers")]
    (tmp/"test-zink.sh").write_text(helpers+"""
if probe_zink; then exit 1; fi
test "$LIBGL_ALWAYS_SOFTWARE" = 1 || exit 1
test -z "$MESA_LOADER_DRIVER_OVERRIDE" || exit 1
touch /tmp/zink-rejected
enable_zink
export LIBGL_ALWAYS_SOFTWARE=1
timeout -k 2 10 glxinfo -B >/tmp/zink-software.txt 2>&1 || exit 1
touch /tmp/zink-software-ready
""")
    for char in "sh /tmp/test-zink.sh\n":
        for pressed in (1,0):
            s.sendall(struct.pack(">BBHI",4,pressed,0,0xff0d if char=="\n" else ord(char)))
    for _ in range(260):
        if (tmp/"zink-software-ready").exists(): break
        time.sleep(.1)
    output=(tmp/"zink.txt").read_text()
    print("Zink probe on CPU:",output[:1400])
    assert (tmp/"zink-rejected").exists()
    assert "ZINK: failed to choose pdev" in output or "llvmpipe" in output.lower()
    output=(tmp/"zink-software.txt").read_text()
    print("Explicit software Zink:",output[:1400])
    assert (tmp/"zink-software-ready").exists()
    assert any("zink" in line.lower() and "llvmpipe" in line.lower()
               for line in output.splitlines() if line.startswith("OpenGL renderer string:"))
    print("Verified Zink on Lavapipe rejected as hardware, GL settings retained")
def request_test(action, number):
    base=tmp/f"test-{action}-{number}"
    base.with_suffix(".request").touch(exist_ok=False)
    return base

def await_status(base, states, timeout):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        for state in (*states,"failed"):
            if base.with_suffix("."+state).is_file():
                assert state in states,(base.name,state)
                return state
        time.sleep(.05)
    raise AssertionError(("missing acknowledgment",base,states))

# Use the same private control files as a live Android display change.
for serial,hz in enumerate((90,120,60,144,120),10):
    await_status(request_test(f"refresh-{hz}",serial),("done",),8)
for serial,hz in enumerate(("0","501","bad"),20):
    await_status(request_test(f"refresh-{hz}",serial),("failed",),5)
print("Verified live Xvnc rates 90/120/60/144/120 and invalid rate rejection")
for serial,percent in enumerate((125,100),40):
    await_status(request_test(f"scale-{percent}",serial),("done",),8)
    px,py,mm_x,mm_y=screen_geometry()
    assert (px,py)==(w,h)
    assert abs(px*25.4/mm_x-96*percent/100)<2, (percent,px,mm_x)
    assert abs(py*25.4/mm_y-96*percent/100)<2, (percent,py,mm_y)
await_status(request_test("scale-999",42),("failed",),5)
assert capture()[0].size==(w,h)
print("Verified live X11 DPI, reset, invalid scale rejection and unchanged framebuffer dimensions")
assert stat.S_ISSOCK((tmp/"audio.pcm").stat().st_mode)
samples = [round(12000*math.sin(2*math.pi*i/48)) for i in range(24000)]
with wave.open(str(tmp/"test.wav"),"wb") as wav:
    wav.setparams((2,2,48000,0,"NONE","NONE"))
    wav.writeframes(b"".join(struct.pack("<hh",a,-a) for a in samples))
pcm=socket.socket(socket.AF_UNIX)
pcm.settimeout(12)
pcm.connect(str(tmp/"audio.pcm"))
def check_sound(number):
    sound=request_test("audio",number)
    await_status(sound,("running","done"),4)
    deadline=time.monotonic()+12
    active=0
    pending=b""
    while time.monotonic()<deadline and active<12000:
        data=pcm.recv(8192)
        assert data, "PulseAudio disconnected"
        pending+=data
        n=len(pending)//4*4
        active+=sum(1 for a,b in struct.iter_unpack("<hh",pending[:n]) if abs(a)>2500 and abs(a+b)<12)
        pending=pending[n:]
    assert active>=12000, f"Insufficient stereo audio: {active}"
    await_status(sound,("done",),8)
    print("Verified 48 kHz stereo PCM frames:",active)

# Check a failure and a retry. Do not let a stale result satisfy a new request.
(tmp/"test.wav").rename(tmp/"saved.wav")
await_status(request_test("audio",1),("failed",),5)
(tmp/"saved.wav").rename(tmp/"test.wav")
check_sound(2)
import subprocess
from PIL import ImageChops
before,_=capture()
demo=request_test("vulkan",3)
await_status(demo,("running",),5)
time.sleep(1)
assert subprocess.run(["pgrep","-x","vkcube"]).returncode==0
cube,_=capture()
delta=ImageChops.difference(before,cube).convert("L")
assert sum(delta.histogram()[15:])>10000, "Vulkan window did not change desktop pixels"
cube.save(Path(sys.argv[4]).with_suffix(".cube.png"))
time.sleep(.4)
animated,_=capture()
assert sum(ImageChops.difference(cube,animated).convert("L").histogram()[15:])>1000, "Cube was static"
check_sound(4)
pcm.close()
await_status(demo,("done",),14)
print("Verified animated Vulkan frames, concurrent sound and demo completion")

time.sleep(.5)
before,_=capture()
gears=request_test("opengl",5)
await_status(gears,("running",),5)
time.sleep(1)
assert subprocess.run(["pgrep","-x","glxgears"]).returncode==0
first,_=capture()
assert sum(ImageChops.difference(before,first).convert("L").histogram()[15:])>10000
first.save(Path(sys.argv[4]).with_suffix(".gears.png"))
time.sleep(.4)
second,_=capture()
assert sum(ImageChops.difference(first,second).convert("L").histogram()[15:])>1000, "Gears were static"
# Count the server's raw incremental updates during the same 400x400
# animation. Exclude pointer-only notifications. This samples the guest
# transport, not Android display performance. Runner speed varies.
for number,hz in enumerate((60,120),30):
    await_status(request_test(f"refresh-{hz}",number),("done",),6)
    timestamps=[]
    start=time.monotonic()
    while time.monotonic()-start<1.25:
        _,payload=capture(incremental=True)
        if payload: timestamps.append(time.monotonic())
    assert len(timestamps)>2, "No sustained RFB updates"
    measured=(len(timestamps)-1)/(timestamps[-1]-timestamps[0])
    print(f"Incremental Xvnc {w}x{h}, gears, target {hz}: {measured:.1f} updates/s")
await_status(gears,("done",),14)
print("Verified animated OpenGL gears and demo completion")

import uuid
selection="Desktop clipboard\nλ\n".encode()
for action in ("copy","paste"):
    base=tmp/("share-"+action+"-"+uuid.uuid4().hex)
    if action=="copy": base.with_suffix(".data").write_bytes(selection)
    base.with_suffix(".request").touch()
    await_status(base,("done",),9)
assert base.with_suffix(".result").read_bytes()==selection
print("Verified X11 text clipboard round trip")
