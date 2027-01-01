"""Android peer for the private Wayland buffer on an ARM64 runner."""
import array, fcntl, mmap, os, select, socket, struct, sys, time
from pathlib import Path
from PIL import Image, ImageChops

tmp=Path(sys.argv[1])
for tick in range(300):
    if (tmp/"graphics").is_file() and (tmp/"screen").is_socket(): break
    time.sleep(.2)
report=(tmp/"graphics").read_text().splitlines()
print("Wayland report",report,flush=True)
assert report[2]=="labwc" and report[3].startswith("software-"), report
debian="--debian" in sys.argv[2:]
cutefish="--cutefish" in sys.argv[2:]
native="--cutefish-native" in sys.argv[2:]
expected="no-drm" if report[5]=="proot" and not debian else "pixman"
assert report[7:]==[expected,"wayland","shm"], report
assert not (tmp/"wsi.trace").exists() and not (tmp/"wl-accepted").exists()
s=socket.socket(socket.AF_UNIX)
s.settimeout(25 if native else 8)
s.connect(str(tmp/"screen"))
w,h=1280,720
fd=os.memfd_create("luminux",os.MFD_ALLOW_SEALING)
slot_bytes=1920*1080*4
capacity=2*slot_bytes
os.ftruncate(fd,capacity)
fcntl.fcntl(fd,fcntl.F_ADD_SEALS,fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_GROW|fcntl.F_SEAL_SEAL)
pixels=mmap.mmap(fd,capacity,access=mmap.ACCESS_READ)
s.sendmsg([b"W"],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array("i",[fd]))])
# Like Android, negotiate while the final EGL candidate may still be starting.
if native: s.sendall(b"\x0c")
rows=(h+31)//32
full=(1<<((w+31)//32))-1
slots=[None]*3
pending=[[full]*rows for _ in slots]
order=[0,1,2,1,0,2]
frames=partial=copied=0
modes=[(1280,720),(1600,900),(1920,1080)]
def packet_bytes(n):
    packet=bytearray()
    while len(packet)<n:
        piece=s.recv(n-len(packet))
        assert piece,"Wayland bridge disconnected"
        packet.extend(piece)
    return packet

def change_output(token,serial,expected="done"):
    base=tmp/f"test-{token}-{serial}"
    base.with_suffix(".request").touch(exist_ok=False)
    for _ in range(75):
        if any(base.with_suffix("."+state).is_file() for state in ("done","failed")): break
        time.sleep(.1)
    assert base.with_suffix("."+expected).is_file(),base

def stream_packet(slot,mode,expected_path):
    tag,idx,which,setup,wait,rearm,path,delivery=struct.unpack("<BBBIIIBi",packet_bytes(20))
    assert path==expected_path,("unexpected capture path",path,expected_path)
    assert 0<=delivery<=wait or (native and delivery==-1),(delivery,wait)
    assert 64<=tag<=67 and idx==mode and which==slot,(tag,idx,which,mode,slot)
    assert setup+wait>0 and max(setup,wait,rearm)<2**31
    width,height=modes[mode]
    n=(height+31)//32
    masks=struct.unpack("<"+"Q"*n,packet_bytes(n*8))
    assert any(masks) and max(masks)<(1<<(width//32))
    data=pixels[slot*slot_bytes:slot*slot_bytes+width*height*4]
    return data,rearm,masks,tag

# Retain both credits until we want the next frame. This tests queue
# pressure while allowing the shell to coalesce motion from a slow reader.
retained=[]
def check_retained():
    for slot,data in retained:
        start=slot*slot_bytes
        assert pixels[start:start+len(data)]==data,("Overwrote an unreleased image",slot)

def cutefish_frame(mode=0,first=False):
    if len(retained)==2:
        check_retained()
        release,_=retained.pop(0)
        s.sendall(bytes([10+release]))
    slot=1-retained[0][0] if retained else 0
    data,rearm,masks,tag=stream_packet(slot,mode,5 if mode==0 else 3)
    check_retained()
    if not retained: assert rearm==0
    retained.append((slot,data))
    if mode==0: assert tag==64,tag
    if first: assert min(masks)==(1<<(modes[mode][0]//32))-1,masks
    image=Image.frombytes("RGB",modes[mode],data,"raw","RGBX" if tag&2 else "BGRX",0,-1 if tag&1 else 1)
    return image,masks

# A request grants exactly one write to the alternate slot. Keep reading
# the previous image even after the new frame arrives, including at resize.
next_slot=0
held=None
def paired_frame(expected,full_frame):
    global next_slot,held
    start=time.monotonic_ns()
    s.sendall(b"\x08")
    tag,idx,which,setup,wait=struct.unpack("<BBBII",packet_bytes(11))
    elapsed=(time.monotonic_ns()-start)//1000
    assert 0<setup+wait<=elapsed+1000,(setup,wait,elapsed)
    assert 64<=tag<=67 and idx==expected and which==next_slot,(tag,idx,expected,which,next_slot)
    width,height=modes[idx]
    count=(height+31)//32
    masks=struct.unpack("<"+"Q"*count,packet_bytes(8*count))
    bits=(1<<((width+31)//32))-1
    assert any(masks) and max(masks)<=bits
    if full_frame: assert min(masks)==bits,(idx,masks)
    if held is not None:
        previous,snapshot=held
        assert pixels[previous:previous+len(snapshot)]==snapshot,"Overwrote an unreleased image"
    offset=which*slot_bytes
    data=pixels[offset:offset+width*height*4]
    held=(offset,data)
    next_slot^=1
    image=Image.frombytes("RGB",(width,height),data,"raw","RGBX" if tag&2 else "BGRX",0,-1 if tag&1 else 1)
    return image,masks

def frame():
    global frames,partial,copied
    image,masks=(cutefish_frame if native else paired_frame)(0,not frames)
    # Different release times on two screens make reuse order unpredictable.
    for history in pending:
        for y,bits in enumerate(masks): history[y]|=bits
    slot=order[frames%len(order)]
    if slots[slot] is None: slots[slot]=Image.new("RGB",(w,h))
    if min(pending[slot])!=full: partial+=1
    for y,bits in enumerate(pending[slot]):
        while bits:
            x=(bits&-bits).bit_length()-1
            box=(32*x,32*y,min(w,32*x+32),min(h,32*y+32))
            slots[slot].paste(image.crop(box),box)
            copied+=(box[2]-box[0])*(box[3]-box[1])
            bits&=bits-1
        pending[slot][y]=0
    error=ImageChops.difference(image,slots[slot]).getbbox()
    assert error is None,(frames,slot,error,masks)
    frames+=1
    return image
# Wait for three substantial changes while the demo is running. The first
# Xwayland client may still be initializing when Linux acknowledges it.
def animated_demo(base,label):
    time.sleep(.4)
    end=time.monotonic()+6
    previous=frame()
    previous.save(tmp/f"wayland-{label}.png")
    changes=[]
    # Fixed sample spacing can land on the next identical gear tooth.
    # Vary the phase without reducing the changed area or motion count.
    for delay in (.11,.32,.41,.17,.29,.37)*3:
        if time.monotonic()>=end or not base.with_suffix(".running").exists(): break
        time.sleep(delay)
        current=frame()
        if not base.with_suffix(".running").exists(): break
        diff=sum(ImageChops.difference(previous,current).convert("L").histogram()[15:])
        changes.append(diff)
        if diff>1000:
            previous=current
            if sum(n>1000 for n in changes)>=3:
                current.save(tmp/f"wayland-{label}.png")
                print("Observed motion",label,changes,flush=True)
                return
    raise AssertionError(("Insufficient motion",label,changes))

def type_command(command):
    for char in command+"\n":
        for pressed in (1,0):
            s.sendall(struct.pack(">BBHI",4,pressed,0,0xff0d if char=="\n" else ord(char)))
        time.sleep(.055 if native else .015)

def native_preview():
    # This reader runs under the session UID, including in chroot. A ready
    # outer labwc bridge alone does not imply the nested shell has started.
    runtime="proot" if report[5]=="proot" else "chroot"
    print("Waiting for native Cutefish",runtime,flush=True)
    deadline=time.monotonic()+70
    while not (tmp/"native-cutefish.ready").is_file():
        assert time.monotonic()<deadline,"Native Cutefish did not signal readiness"
        time.sleep(.25)
    assert (tmp/"w"/"cutefish-0").is_socket(),"Missing nested Cutefish socket"

    def point(x,y,buttons=0):
        s.sendall(struct.pack(">BBHH",5,buttons,x,y))
        time.sleep(.15)

    def sharp_edges(image):
        # Distinguish glyphs and dock icons from the smooth background.
        gray=image.convert("L")
        return sum(ImageChops.difference(gray,ImageChops.offset(gray,1,0)).histogram()[24:])

    # Use Android's continuous stream from the first frame. Drain both
    # initial slots, then move without releasing either one.
    frame()
    point(242,100)
    frame()
    point(342,100)
    assert not select.select([s],[],[],.2)[0],"Third frame sent without a credit"
    check_retained()
    print("Verified direct Cutefish frame credits",runtime,flush=True)

    deadline=time.monotonic()+45
    tick=0
    while True:
        point(140+tick,100)
        before=frame()
        top=before.crop((0,0,w,40))
        dock=before.crop((0,h-76,w,h))
        edges=sharp_edges(top),sharp_edges(dock)
        visible=edges[0]>20 and edges[1]>60
        if visible or time.monotonic()>=deadline:
            before.save(tmp/"wayland.png")
            top.save(tmp/"wayland-top-bar.png")
            dock.save(tmp/"wayland-dock.png")
            print("Native shell edge counts (menu, dock)",edges,flush=True)
            assert visible,"Missing Cutefish menu or dock"
            break
        tick+=1
        time.sleep(.75)

    # Exercise two levels of input forwarding. Use a small script to avoid
    # depending on the runner's layout for punctuation and shifted symbols.
    (tmp/"cfcheck").write_text(
        "set -eu\n"
        "if [ \"${LUMINUX_BROWSER_NS:-}\" = ready ]; then\n"
        "  test ! -e /proc/sys && test ! -e /proc/cpuinfo && test -f /proc/self/uid_map || exit 1\n"
        "fi\n"
        "echo ${LUMINUX_BROWSER_NS:-unavailable} >/tmp/ns-state\n"
        f'printenv WAYLAND_DISPLAY > "$HOME/saved-{runtime}"\n'
        "printenv WAYLAND_DISPLAY QT_QPA_PLATFORM > /tmp/nested.tmp\n"
        "mv /tmp/nested.tmp /tmp/wlcheck\n")
    time.sleep(3)
    for attempt in range(3):
        # A fresh terminal normally gets keyboard focus. Click the center
        # of its content if window mapping raced the first command.
        if attempt:
            point(w//2,h//2)
            point(w//2,h//2,1)
            point(w//2,h//2)
        type_command("sh /tmp/cfcheck")
        deadline=time.monotonic()+10
        while not (tmp/"wlcheck").is_file() and time.monotonic()<deadline:
            time.sleep(.15)
        point(156+attempt,95)
        after=frame()
        after.save(tmp/"wayland-after.png")
        if (tmp/"wlcheck").is_file(): break
        print("No terminal acknowledgement, retrying focus",attempt+1,flush=True)
    assert (tmp/"wlcheck").is_file(),"No keyboard input in Cutefish terminal"
    check=(tmp/"wlcheck").read_text().splitlines()
    assert check==["cutefish-0","wayland"],check
    print("Verified nested keyboard and file write",runtime,check,flush=True)

    def check_menu_mark(image):
        # The first menu entry centres its 16 px glyph at (26,16) on the
        # 1280 x 720 fixture. Sample the two white shapes separately. The
        # gap above the foot distinguishes the mark from a white disc.
        def white(box):
            return sum(min(rgb)>=230 for rgb in image.crop(box).getdata())
        stem=white((20,12,24,18))
        foot=white((20,20,31,23))
        star=white((27,11,32,16))
        gap=white((25,18,30,20))
        assert stem>=5 and foot>=14 and star>=3 and gap<9, (
            "Missing white Luminux L and star",runtime,stem,foot,star,gap)

    check_menu_mark(after)
    print("Verified white Luminux L and star in the desktop menu",runtime,flush=True)

    def click(x,y):
        point(x,y)
        point(x,y,1)
        point(x,y)


    (tmp/"testcraft").write_text("""#!/bin/sh
set -eu
stdbuf -oL dbus-monitor --session "type='method_call',interface='org.freedesktop.portal.FileChooser',member='OpenFile'" > /tmp/requests &
sleep .25
gio launch /usr/share/applications/ai.storyteller.anicraft.desktop
""")
    type_command("sh /tmp/testcraft")
    record=tmp/"artcraft.status"
    for _ in range(100):
        if record.exists() and " mapped " in record.read_text(): break
        time.sleep(.2)
    print("ArtCraft window state",runtime,record.read_text() if record.exists() else "missing",flush=True)
    def shot(label, y=330):
        time.sleep(1.0)
        for i in range(6):
            point(205+i,y)
            result=frame()
        result.save(tmp/("wayland-artcraft-"+label+".png"))
        return result
    im=shot("opened")
    mapped = record.is_file() and "anicraft software mapped 0 none" in record.read_text()
    # Identify the three labels by their rendered foreground pixels, excluding
    # the logo and clock. Click File after the AniCraft title.
    spans=[]
    for x in range(44,350):
        if any(min(im.getpixel((x,y))[:3])>185 for y in range(8,25)):
            if not spans or x>spans[-1][-1]+10: spans.append([])
            spans[-1].append(x)
    print("Left panel text spans",[(r[0],r[-1]) for r in spans],flush=True)
    assert len(spans)>=3
    center=(spans[-2][0]+spans[-2][-1])//2
    click(center,16)
    shot("file",82)
    click(207,82)
    dialog=shot("chooser")
    matches=tmp/"requests"
    for i in range(50):
        if matches.exists() and "member=OpenFile" in matches.read_text(): break
        time.sleep(.1)
    if not matches.exists() or "member=OpenFile" not in matches.read_text():
        print("PICKER Testing a physical Ctrl+O")
        def press(keys):
            for pressed,codes in ((1,keys),(0,reversed(keys))):
                for key in codes:
                    s.sendall(struct.pack(">BBHI",4,pressed,0,key))
                    time.sleep(.16)
        press([0xffe3,ord('o')])
        shot("ctrl")
        time.sleep(.9)
        print("PICKER Ctrl+O portal",matches.exists() and "member=OpenFile" in matches.read_text())
        if not matches.exists() or "member=OpenFile" not in matches.read_text():
            press([0xff1b])
            time.sleep(.5)
            click(640,237)
            shot("direct")
            print("PICKER direct click portal",matches.exists() and "member=OpenFile" in matches.read_text())
        raise AssertionError("No portal OpenFile call from status bar")
    assert matches.is_file() and "member=OpenFile" in matches.read_text(), "No portal OpenFile call from status bar"
    print("Verified native Cutefish File > Open dispatch from AniCraft to Files portal",runtime,flush=True)
    shot("dialog")
    assert mapped, "Missing mapped window event"
    return

if native:
    native_preview()
