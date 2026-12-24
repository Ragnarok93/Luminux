"""Android peer for the private Wayland buffer on an ARM64 runner."""
import array, fcntl, mmap, os, socket, struct, sys, time
from pathlib import Path
from PIL import Image, ImageChops

tmp=Path(sys.argv[1])
for tick in range(300):
    if (tmp/"graphics").is_file() and (tmp/"screen").is_socket(): break
    time.sleep(.2)
report=(tmp/"graphics").read_text().splitlines()
print("Wayland report",report,flush=True)
assert report[2]=="labwc" and report[3].startswith("software-"), report
assert report[7:]==["no-drm" if report[5]=="proot" else "pixman","wayland","shm"], report
assert not (tmp/"wsi.trace").exists() and not (tmp/"wl-accepted").exists()
s=socket.socket(socket.AF_UNIX)
s.settimeout(8)
s.connect(str(tmp/"screen"))
w,h=1280,720
fd=os.memfd_create("luminux",os.MFD_ALLOW_SEALING)
os.ftruncate(fd,w*h*4)
fcntl.fcntl(fd,fcntl.F_ADD_SEALS,fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_GROW|fcntl.F_SEAL_SEAL)
pixels=mmap.mmap(fd,w*h*4,access=mmap.ACCESS_READ)
s.sendmsg([b"W"],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array("i",[fd]))])
def frame():
    s.sendall(b"\x03")
    tag=s.recv(1)
    assert tag and 64<=tag[0]<=67, tag
    return Image.frombytes("RGB",(w,h),pixels[:],"raw","RGBX" if tag[0]&2 else "BGRX",0,-1 if tag[0]&1 else 1)
# A working terminal alone can mask missing layer-shell surfaces.
# Wait for the bundled wallpaper and LXQt launcher outside the terminal.
time.sleep(4)
for tick in range(35):
    s.sendall(struct.pack(">BBHH",5,0,160+tick*2,80))
    time.sleep(.12)
    before=frame()
    before.save(tmp/"wayland.png")
    sky=before.getpixel((24,24))
    launcher=before.crop((0,h-30,32,h)).convert("L").getextrema()
    if sky[2]>100 and sky[2]>sky[0]+30 and launcher[1]-launcher[0]>60:
        print("Verified Wayland wallpaper and LXQt launcher",sky,launcher,tick,flush=True)
        break
    time.sleep(.9)
else:
    raise AssertionError(("Missing Wayland desktop surfaces",sky,launcher))
def type_command(command):
    for char in command+"\n":
        for pressed in (1,0):
            s.sendall(struct.pack(">BBHI",4,pressed,0,0xff0d if char=="\n" else ord(char)))
        time.sleep(.015)
type_command("printenv WAYLAND_DISPLAY QT_QPA_PLATFORM > /tmp/wlcheck")
for tick in range(60):
    if (tmp/"wlcheck").exists(): break
    time.sleep(.1)
after=frame()
after.save(tmp/"wayland-after.png")
assert sum(ImageChops.difference(before,after).convert("L").histogram()[15:])>100
check=(tmp/"wlcheck").read_text().splitlines()
assert check[0].startswith("wayland-") and check[1]=="wayland",check
assert (tmp/"w"/check[0]).is_socket()
s.sendall(struct.pack(">BBHH",5,0,80,80))
time.sleep(.25)
moved=frame()
assert ImageChops.difference(after,moved).getbbox()
print("Verified native Wayland terminal, input and shared-memory updates",check,flush=True)
(tmp/"test-refresh-90-1.request").touch()
for i in range(70):
    if (tmp/"test-refresh-90-1.done").exists(): break
    time.sleep(.1)
assert (tmp/"test-refresh-90-1.done").is_file()
print("Verified Wayland live refresh change",flush=True)

type_command("/tmp/luminux-wl 1280x720 --probe > /tmp/capturecheck")
for _ in range(60):
    if (tmp/"capturecheck").exists() and (tmp/"capturecheck").stat().st_size: break
    time.sleep(.1)
assert (tmp/"capturecheck").read_text().strip()=="shm"
print("Verified compositor capture preflight on Pixman",flush=True)
demo=tmp/"test-vulkan-2"
demo.with_suffix(".request").touch()
for _ in range(70):
    if demo.with_suffix(".running").is_file(): break
    time.sleep(.1)
assert demo.with_suffix(".running").is_file()
time.sleep(.35)
cube=frame()
cube.save(tmp/"wayland-cube.png")
time.sleep(.28)
animated=frame()
assert sum(ImageChops.difference(cube,animated).convert("L").histogram()[15:])>1000, "Static Wayland cube"
for _ in range(130):
    if demo.with_suffix(".done").is_file(): break
    time.sleep(.1)
assert demo.with_suffix(".done").is_file()
print("Verified animated native Wayland Vulkan cube without DISPLAY",flush=True)
