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
# A live output resize scales the nested desktop rather than giving the
# editor more space. Start REAPER at the native full-HD mode in check-profile.
modes=[(1280,720),(1600,900),(1920,1080)]
initial_mode=2 if native and "--reaper" in sys.argv else 0
w,h=modes[initial_mode]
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

def cutefish_frame(mode=initial_mode,first=False,path=None):
    if len(retained)==2:
        check_retained()
        release,_=retained.pop(0)
        s.sendall(bytes([10+release]))
    slot=1-retained[0][0] if retained else 0
    if path is None: path=5 if mode==initial_mode else 3
    data,rearm,masks,tag=stream_packet(slot,mode,path)
    check_retained()
    if not retained: assert rearm==0
    retained.append((slot,data))
    if path==5: assert tag==64,tag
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
    image,masks=(cutefish_frame if native else paired_frame)(initial_mode,not frames)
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
    deadline=time.monotonic()+110
    done="native-probes.done" if (tmp/"libEGL_luminux.so.0").is_file() or "--audacity" in sys.argv else "native-cutefish.ready"
    while not (tmp/done).is_file():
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

    if "--artcraft" in sys.argv:
        from check_artcraft_native import check_artcraft
        check_artcraft(tmp, runtime, point, click, frame, type_command, s, sys.argv[sys.argv.index("--artcraft")+1])
        return

    if "--menus" in sys.argv:
        from check_menu_geany import check_geany, check_l3afpad
        from check_menu_apps import check_apps
        from check_menu_terminal import check_terminal
        from check_menu_snapping import check_snapping
        errors = []
        for test in (check_terminal, check_geany, check_apps, check_l3afpad, check_snapping):
            try:
                # A click outside an editor's popup or dismissal of its last
                # dialog can leave the desktop focused. Begin each independent
                # application scenario from the original terminal shell.
                if test != check_terminal:
                    click(w//2, h//2)
                    time.sleep(.3)
                test(tmp, runtime, point, click, frame, type_command, s)
            except Exception as exc:
                import traceback
                traceback.print_exc()
                errors.append((test.__name__, str(exc)))
        assert not errors, errors
        return

    def approve_package(path):
        # A click alone cannot dispatch a package operation. Accept the
        # focused, desktop-local dialog through its explicit Yes shortcut.
        time.sleep(.6)
        assert not path.exists(), ("Package request before approval", path.name)
        for pressed in (1,0):
            s.sendall(struct.pack(">BBHI",4,pressed,0,ord("y")))
            time.sleep(.12)

    if "--audacity" in sys.argv:
        from check_audacity import check_audacity
        check_audacity(tmp, runtime, point, click, frame, type_command, s, approve_package)
        return

    if "--reaper" in sys.argv:
        from check_reaper import check_reaper
        check_reaper(tmp, runtime, point, click, frame, type_command, s)
        return

    if "--windows" in sys.argv:
        from check_live_store import live_store_test

        def snapshot_windows(name, ready=lambda im: True):
            deadline=time.monotonic()+12
            for i in range(200):
                point(65+i%7,204)
                shot,_=cutefish_frame()
                if i>=6 and ready(shot):
                    shot.save(tmp/f"wayland-windows-{name}.png")
                    return
                if time.monotonic()>=deadline: break
                time.sleep(.06)
            shot.save(tmp/f"wayland-windows-{name}.png")
            raise AssertionError(("Store page not ready", name, runtime))

        def discover_visible(im):
            r,g,b=im.getpixel((525,214))[:3]
            return b>r+65 and r<155 and min(im.getpixel((1010,302))[:3])>220

        state=tmp/"luminux-store.status"
        state.write_text("1 none idle off\n")
        click(26,16)
        click(85,108)
        # A cold Store can still be resolving desktop icons at three
        # seconds. Wait for the actual banner and then the Cutefish page.
        snapshot_windows("discover",discover_visible)
        click(225,247)
        snapshot_windows("store",lambda im: min(im.getpixel((525,214))[:3])>230
                         and sum(b>r+65 for r,g,b in im.crop((380,212,415,219)).convert("RGB").getdata())>60)
        if runtime=="proot":
            click(1055,231)
            prompt=tmp/"luminux-install-hangover-wine.request"
            approve_package(prompt)
            for _ in range(60):
                if prompt.is_file(): break
                time.sleep(.1)
            assert not prompt.is_symlink() and prompt.read_bytes()==b""
            prompt.unlink()
            live_store_test(tmp,runtime,"install-hangover-wine")
            snapshot_windows("installed")
        # Exercise the launcher's actual prefix, driver selection and PE parser
        # with the test programs and pinned third-party binaries.
        (tmp/"windows-test").touch()
        end=time.monotonic()+435
        iteration=0
        gui_start=None
        saved=0
        # Reproduce a real app workflow. Closing the editor with Alt+F4 must
        # leave the outer Wayland client and desktop connection alive.
        npp_time=None
        typed=False
        closed=False
        def chord(mod,code):
            for keycode,pressed in [(mod,1),(code,1),(code,0),(mod,0)]:
                s.sendall(struct.pack(">BBHI",4,pressed,0,keycode))
                time.sleep(.13)
        while not (tmp/"windows-result").is_file():
            assert time.monotonic()<end,"Windows apps timed out"
            point(58+(iteration%20),180)
            image,_=cutefish_frame()
            if (tmp/"test-npp").exists():
                if npp_time is None: npp_time=time.monotonic()
                age=time.monotonic()-npp_time
                if age>10 and not typed:
                    image.save(tmp/"wayland-npp-open.png")
                    type_command("hello luminux")
                    time.sleep(.4)
                    chord(0xffe3,ord("s"))
                    typed=True
                elif age>15 and not closed:
                    image.save(tmp/"wayland-npp-typed.png")
                    chord(0xffe9,0xffc1)
                    closed=True
                elif age>45:
                    image.save(tmp/"wayland-npp-end.png")
                    raise AssertionError("The editor did not close after Alt+F4")
            if (tmp/"windows-gui").exists():
                if gui_start is None: gui_start=time.monotonic()
                if saved<10 and time.monotonic()-gui_start >= .45*(saved+1):
                    image.save(tmp/f"wayland-windows-app-{saved}.png")
                    saved+=1
            if iteration in (3,15,55,100,200,400):
                image.save(tmp/f"wayland-windows-{iteration}.png")
            iteration+=1
        assert typed and closed, "Missing Notepad++ keyboard test"
        assert (tmp/"windows-result").read_text().strip()=="0", "Windows test failed"
        check_retained()
        s.sendall(bytes(10+slot for slot,_ in retained))
        print("Verified Windows launcher, ARM64, x86, x64 and window creation on",runtime,flush=True)
        return

    if "--chromium" in sys.argv:
        # Exercise the installed Debian package through Cutefish itself.
        def wait_for(label,ready):
            for i in range(100):
                point(82+i%8,282)
                shot=frame()
                if i>=4 and ready(shot):
                    # Let the window animation settle and the confirmation
                    # timer finish, then drain both pending frame slots.
                    time.sleep(1.5 if label.endswith("warning") else .45)
                    for x in (86,85,84):
                        point(x,282)
                        shot=frame()
                    assert ready(shot),(label,runtime)
                    shot.save(tmp/f"wayland-{label}.png")
                    return
            shot.save(tmp/f"wayland-{label}.png")
            raise AssertionError(("Missing browser surface",label,runtime))

        def has_color(shot,rgb,minimum):
            return sum(pixel==rgb for pixel in shot.convert("RGB").resize((320,180),getattr(Image,"Resampling",Image).NEAREST).getdata())>=minimum

        def key(code,down):
            s.sendall(struct.pack(">BBHI",4,down,0,code))
            time.sleep(.15)

        def profiles():
            return list(tmp.glob("luminux-once-*"))

        private=(tmp/"ns-state").read_text().strip()=="ready"
        print("Browser user namespace support",runtime,private,flush=True)
        def status():
            report_file=tmp/"browser.status"
            return report_file.read_text().split() if report_file.exists() else []
        # Verify a real renderer in a nested PID namespace with seccomp
        # rather than trusting the command line or the startup probe.
        import re, subprocess
        def renderer(binary):
            for pid in subprocess.run(["pgrep","-u",str(os.getuid()),"-f","--","^"+re.escape(binary)+" .*--type=renderer"],
                                       capture_output=True,text=True).stdout.split():
                try:
                    details=dict(line.split(":",1) for line in Path("/proc",pid,"status").read_text().splitlines())
                    if (len(details["NSpid"].split())>=3 and details["Seccomp"].strip()=="2"
                            and details["NoNewPrivs"].strip()=="1"):
                        return True
                except (KeyError,OSError):
                    pass
            return False

        def check_text_click(family,surface):
            marker=tmp/"cutefish-ime.request"
            if not private:
                shot=Image.open(tmp/f"wayland-{surface}.png").convert("RGB")
                assert has_color(shot,(242,246,252),500), "Missing WebGL result"
                # The local test page has a distinct input fill. Avoid hardcoding
                # the position relative to the browser's toolbar and warning.
                points=[(x,y) for y in range(0,h,4) for x in range(0,w,4)
                        if shot.getpixel((x,y))==(230,244,241)]
                assert len(points)>500,("Missing keyboard field",family,len(points))
                x,y=[(min(v)+max(v))//2 for v in zip(*points)]
                marker.unlink(missing_ok=True)
                click(x,y)
                time.sleep(.8)
                print("Text field hint",family,runtime,x,y,marker.exists(),flush=True)
                assert marker.is_file() and marker.stat().st_size==0
                key(ord("t"),1)
                key(ord("t"),0)
                for dx in (20,21,22):
                    point(x+dx,y)
                    after=frame()
                after.save(tmp/f"wayland-{surface}-typing.png")
                # The placeholder disappears when the guest receives the key.
                region=(x-300,y-12,x-65,y+12)
                delta=ImageChops.difference(shot.crop(region),after.convert("RGB").crop(region))
                assert sum(delta.convert("L").histogram()[24:])>100, "Field did not receive input"
                marker.unlink(missing_ok=True)
                click(x,y-55)
                time.sleep(.8)
                assert not marker.exists(), "Non-editable page text requested the keyboard"
            marker.unlink(missing_ok=True)
            click(500,130)  # Omnibox below the 36px native Cutefish frame.
            time.sleep(.8)
            print("Address bar hint",family,runtime,marker.exists(),flush=True)
            assert marker.is_file() and marker.stat().st_size==0
            print("Verified keyboard hints",family,runtime,flush=True)

        def check_launch(family,binary,surface,callback=None):
            if private:
                wait_for(surface+"-sandbox",lambda im: renderer(binary) and
                         (callback is None or callback.is_set()))
                assert status()==[family,"normal","software","private"],status()
                assert not profiles()
                print("Verified",family,"renderer with seccomp and nested private PIDs",runtime,flush=True)
            else:
                wait_for(surface+"-warning",lambda im: has_color(im,(255,237,227),800))
                assert status()[:2]==[family,"blocked"],status()
                assert not profiles() and not (tmp/"luminux-browser.request").exists()
                assert not (tmp/"luminux-brave.request").exists()
                print("Verified",family,"sandbox warning before consent",runtime,flush=True)
                for code in (0xff09,0x20):  # Tab from Close, then explicitly activate Open once.
                    key(code,1)
                    key(code,0)
                wait_for(surface,lambda im: has_color(im,(237,243,255),3000) and has_color(im,(155,53,26),1))
                assert status()[:2]==[family,"temporary"],status()
                assert len(profiles())==1 and (profiles()[0]/"profile/Default").is_dir()
                print("Verified",family,"temporary profile and local warning page",runtime,flush=True)
            check_text_click(family,surface)
            key(0xffe3,1)
            key(ord("w"),1)
            key(ord("w"),0)
            key(0xffe3,0)
            for i in range(100):
                if not profiles(): break
                time.sleep(.15)
            assert not profiles(),"Temporary profile survived browser close"

        brave=("brave","/opt/brave.com/brave/brave","brave")
        from contextlib import contextmanager

        @contextmanager
        def callback_server():
            # Require the real navigation, including escaped and repeated parameters.
            import threading
            from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
            path="/callback?code=synthetic%2Btest&state=x%26y&item=one&item=two"
            received=threading.Event()
            class Login(BaseHTTPRequestHandler):
                def log_message(self,*args):
                    pass
                def do_GET(self):
                    if self.path==path:
                        received.set()
                    self.send_response(200 if self.path==path else 404)
                    self.send_header("Content-Type","text/plain")
                    self.end_headers()
                    self.wfile.write(b"Local login check")
            with ThreadingHTTPServer(("127.0.0.1",0),Login) as server:
                threading.Thread(target=server.serve_forever,daemon=True).start()
                try:
                    yield f"http://127.0.0.1:{server.server_port}{path}", received
                finally:
                    server.shutdown()

        def login_script(browser_id,url):
            # Drive the real provider opener in a disposable user configuration.
            # The browser must resolve the desktop default after leaving that environment.
            (tmp/"test-config").mkdir(mode=0o700)
            return (f"""import os, subprocess
import coding_tools
os.environ["XDG_CONFIG_HOME"] = "/tmp/test-config"
for scheme in ("http", "https"):
    subprocess.run(["gio", "mime", "x-scheme-handler/"+scheme, "{browser_id}.desktop"], check=True)
env = coding_tools.environment("opencode-desktop")
subprocess.run(["xdg-open", "{url}"], env=env, timeout=8, check=True)
open("/tmp/login-returned", "w").close()
""")

        shared_chroot=not private and runtime=="chroot"
        if private:
            with callback_server() as (url,received):
                (tmp/"login.py").write_text(login_script("brave-browser",url))
                type_command("python3 /tmp/login.py")
                check_launch(*brave,callback=received)
                assert (tmp/"login-returned").exists()
                print("Verified local AI login in default Brave",runtime,flush=True)
        else:
            script="/tmp/luminux-browser --browser=brave-browser about:blank >/dev/null 2>&1\n"
            if shared_chroot:
                # Wait in this terminal until the Store finishes testing Chromium.
                script+=("while [ ! -f /tmp/login.py ]; do sleep .2; done\n"
                         "exec python3 /tmp/login.py\n")
            (tmp/"brave").write_text(script)
            type_command("sh /tmp/brave")
            check_launch(*brave)
        time.sleep(1.5)
        click(26,16)
        click(85,108)
        wait_for("store",lambda im: im.getpixel((525,214))[2]>im.getpixel((525,214))[0]+65)
        click(1052,494)  # Open Chromium on Discover.
        check_launch("chromium","/usr/lib/chromium/chromium","browser")
        if shared_chroot:
            with callback_server() as (url,received):
                pending=tmp/"login.tmp"
                pending.write_text(login_script("firefox-esr",url))
                pending.rename(tmp/"login.py")
                wait_for("firefox-login",lambda im: received.is_set() and (tmp/"login-returned").exists())
                assert not profiles() and not (tmp/"luminux-browser.request").exists()
                print("Verified local AI login in default Firefox ESR under shared-PID chroot",flush=True)
        time.sleep(1.5)
        # This profile actually has browsers installed. Exercise the same
        # native settings shortcut from the shell, then inspect its choices.
        click(26,16)
        click(85,134)
        wait_for("default-browser",lambda im: subprocess.run(
            ["pgrep","-u",str(os.getuid()),"-f",r"(^|/)cutefish-settings( |$)"],
            stdout=subprocess.DEVNULL).returncode==0)
        page=Image.open(tmp/"wayland-default-browser.png").convert("RGB")
        click(1035,133)
        wait_for("default-browser-list",lambda im:
                 sum(ImageChops.difference(page,im).crop((720,98,1100,305)).convert("L").histogram()[25:])>500)
        print("Verified native browser list with Debian browsers",runtime,flush=True)
        return

    def final_pointer(previous,x,y):
        # At most two GPU readbacks can precede the final movement.
        # After draining those, it must reach the viewer without another
        # pointer event. Check a wallpaper area outside the clock and apps.
        point(x,y)
        box=(x-5,y-5,x+35,y+35)
        for _ in range(3):
            current=frame()
            diff=ImageChops.difference(previous.crop(box),current.crop(box))
            if sum(diff.convert("L").histogram()[30:])>20:
                return current
        raise AssertionError(("Last pointer update missing after idle",x,y))

    left=final_pointer(after,92,121)
    right=final_pointer(left,w-94,121)
    right.save(tmp/"wayland-pointer.png")
    # PRoot exits with a personal image selected. Check its actual pixels in
    # a new session on the same Home, before launching Files or Settings.
    personal=(26,183,88)
    def personal_wall(im):
        return all(max(abs(a-b) for a,b in zip(im.getpixel(xy),personal))<15
                   for xy in ((135,220),(1190,440)))
    if runtime=="chroot":
        assert personal_wall(right),"Wallpaper lost on restart"
        print("Verified wallpaper persisted from PRoot to chroot",flush=True)
    movement=ImageChops.difference(left,right).crop((45,75,145,180)).getbbox()
    assert movement,"No pointer movement in the native shell capture"

    # Verify that a live output change reaches the inner timer and wl_output.
    status=(tmp/"cutefish.status").read_text().splitlines()
    assert status[0]=="software" and status[1]=="failed",status
    assert "llvmpipe" in status[2].lower() and status[3]=="120",status
    for rate in (90,60,120):
        request=tmp/f"test-refresh-{rate}-{rate}"
        request.with_suffix(".request").touch()
        for attempt in range(100):
            values=list(map(int,(tmp/"cutefish.stats").read_text().splitlines()))
            if request.with_suffix(".done").exists() and values[0]==rate: break
            time.sleep(.15)
        assert values[0]==rate and request.with_suffix(".done").exists(),(rate,values)
        point(150+rate,115)
        frame()  # Clock changes alone must stay on the direct path.
        print("Applied nested refresh",runtime,values,flush=True)

    # A transparent terminal can still accept input and write /tmp/wlcheck.
    # Hold each ANSI row until its pixels reach the Android-facing stream.
    # Repaint the same cells so a stale first frame cannot pass both checks.
    (tmp/"paint").write_text(r"""
for color in 41 44; do
    printf '\033[2J\033[H\033[30;%sm%-48s\033[0m\n' "$color" '  Cutefish Terminal'
    read -r line || exit 1
done
printf '\033[2J\033[H'
""")
    type_command("sh /tmp/paint")
    for name,channel in (("red",0),("blue",2)):
        deadline=time.monotonic()+10
        tick=0
        while True:
            point(80+tick%8,115)
            shot=frame()
            # First text row of the centered 760×450 Terminal at 720p.
            row=shot.crop((270,145,640,172))
            colored=sum(rgb[channel]>rgb[2-channel]+45 and rgb[channel]>rgb[1]+20
                        for rgb in row.getdata())
            edges=sharp_edges(row)
            visible=colored>1800 and edges>90
            if visible or time.monotonic()>=deadline:
                shot.save(tmp/f"wayland-terminal-{name}.png")
                assert visible,("Missing Terminal content",runtime,name,colored,edges)
                break
            tick+=1
        type_command("")
    print("Verified visible Terminal text and color repaint",runtime,flush=True)

    # Start the staged binary from the live terminal. Clip off the menu,
    # title bar, dock and pointer. A black window or just compositor blur
    # cannot supply the process list and the changing charts.
    if (tmp/"libEGL_luminux.so.0").is_file():
        (tmp/"monitor").write_text("""
LD_DEBUG=libs /tmp/cutefish-system-monitor 2>/tmp/monitor.libs &
pid=$!
while kill -0 "$pid" && [ ! -e /tmp/monitor-close ]; do sleep .2; done
kill "$pid" 2>/dev/null || :
wait "$pid" || :
touch /tmp/monitor-done
""")
        type_command("sh /tmp/monitor")
        previous=None
        deadline=time.monotonic()+35
        tick=0
        while time.monotonic()<deadline:
            point(70+tick%12,112)
            tick+=1
            monitor=frame()
            content=monitor.crop((215,156,1005,554))
            libs=tmp/"monitor.libs"
            if libs.is_file() and "calling init: /tmp/libEGL_luminux.so.0" in libs.read_text(errors="replace"):
                if sharp_edges(content)>1600 and sharp_edges(content.crop((0,0,155,300)))>150:
                    if previous is not None:
                        delta=ImageChops.difference(previous,content).convert("L")
                        if sum(delta.histogram()[20:])>100:
                            monitor.save(tmp/"wayland-system-monitor.png")
                            break
                    else:
                        previous=content
                        monitor.save(tmp/"wayland-system-monitor-first.png")
                time.sleep(.3)
        else:
            monitor.save(tmp/"wayland-monitor-failed.png")
            raise AssertionError(("No live System Monitor with private EGL",runtime,sharp_edges(content)))
        (tmp/"monitor-close").touch()
        for tick in range(50):
            if (tmp/"monitor-done").is_file(): break
            point(90+tick,115)
            frame()
        assert (tmp/"monitor-done").is_file()
        time.sleep(.6)
        print("Verified loaded private EGL and live System Monitor content",runtime,flush=True)

    # Open a folder with a space in its name using the running terminal.
    # The chroot session starts from the home saved by the PRoot session.
    from configparser import ConfigParser
    home=Path(os.environ["TEST_ROOT"])/"home/luminux"
    config=home/".config/cutefish/filemanager.conf"
    def favorites():
        prefs=ConfigParser(interpolation=None,strict=False)
        prefs.read(config)
        return [entry.strip() for entry in prefs.get("Sidebar","favorites",fallback="").split(",")]

    folders=("Desktop","Pictures","Videos","Documents","Projects")
    defaults=["file:///home/luminux"]+[f"file:///home/luminux/{folder}" for folder in folders]
    # The phone shortcut is added after legacy favorites, even when the
    # existing list already includes user pins. A restart must not duplicate it.
    defaults.append("file:///mnt/Android")
    studio=defaults[0]+"/Studio%20Files"
    if runtime=="chroot":
        assert favorites()==defaults+[studio], ("Missing saved favorites",favorites())
    (tmp/"openfiles").write_text(
        'cutefish-filemanager "$HOME/Studio Files"\n'
        'echo $? >/tmp/files-exit\n')
    type_command("sh /tmp/openfiles")

    def capture_files(label):
        time.sleep(.6)
        for step in range(6):
            point(70+step,235)
            shot=frame()
        shot.save(tmp/f"wayland-files-{label}.png")
        return shot

    def control(letter,shift=False):
        keys=[0xffe3]+([0xffe1] if shift else [])+[ord(letter)]
        for pressed,codes in ((1,keys),(0,reversed(keys))):
            for key in codes:
                s.sendall(struct.pack(">BBHI",4,pressed,0,key))
                time.sleep(.1)

    def pin(remove=False,button=False):
        if button:
            # Center of the Favorites + in the 1280 x 720 fixture.
            point(392,145)
            point(392,145,1)
            point(392,145)
        else:
            control("d",shift=remove)
        expected=defaults if remove else defaults+[studio]
        for _ in range(50):
            if favorites()==expected: break
            time.sleep(.1)
        image=capture_files("removed" if remove else "pinned")
        assert favorites()==expected, ("Files favorites",runtime,expected,favorites())
        assert (home/"Studio Files/Notes.txt").read_text()=="Keep my notes.\n"
        return image

    time.sleep(1.3)
    capture_files("restored" if runtime=="chroot" else "defaults")
    # The session daemon owns the window. The command returns once it has
    # forwarded the open request. An old executable returns 42 instead.
    if (tmp/"files-exit").exists():
        assert (tmp/"files-exit").read_text().strip()=="0"
    for folder in folders:
        assert (home/folder).is_dir(), ("Missing sidebar directory",folder)
    if runtime=="proot":
        pin()
        control("d")  # Re-adding the current folder must not duplicate it.
        time.sleep(.4)
        assert favorites()==defaults+[studio]
    removed=pin(remove=True)
    added=pin(button=True)
    sidebar=(180,130,460,580)
    changed=ImageChops.difference(removed,added).crop(sidebar).convert("L")
    assert sum(changed.histogram()[25:])>200, "Favorites changed on disk but not in the sidebar"
    # Exercise file operations across the session bus, then restore the test folder.
    click(484,170)
    control("c")
    click(286,352)
    time.sleep(.7)
    control("v")
    copied_note=home/"Projects/Notes.txt"
    for _ in range(60):
        if copied_note.exists() and copied_note.read_text()=="Keep my notes.\n": break
        time.sleep(.1)
    capture_files("copied")
    assert copied_note.read_text()=="Keep my notes.\n"
    control("z")
    for _ in range(60):
        if not copied_note.exists(): break
        time.sleep(.1)
    capture_files("undo")
    assert not copied_note.exists() and (home/"Studio Files/Notes.txt").is_file()
    print("Verified Files copy and undo",runtime,flush=True)

    # Use actual sidebar and file-grid clicks. Read the host source from
    # outside the guest, so an empty mount point or ~/Android cannot pass.
    phone=Path("/storage/emulated/0")
    def copy_across(source_y,dest_y,source,target,label):
        assert source.is_file() and not target.exists()
        content=source.read_bytes()
        click(286,source_y)
        time.sleep(.8)
        if label=="android-read":
            capture_files("android")
        click(484,170)
        control("c")
        click(286,dest_y)
        time.sleep(.8)
        control("v")
        for _ in range(80):
            if target.is_file() and target.read_bytes()==content: break
            time.sleep(.1)
        capture_files(label)
        assert target.is_file() and target.read_bytes()==content, (runtime,label)
        control("z")
        for _ in range(80):
            if not target.exists(): break
            time.sleep(.1)
        assert not target.exists() and source.read_bytes()==content, (runtime,label,"undo")

    # At 720p, the Projects, Android and Studio Files rows are 35 px apart.
    copy_across(387,352,phone/"Phone note.txt",home/"Projects/Phone note.txt","android-read")
    copy_across(422,387,home/"Studio Files/Notes.txt",phone/"Notes.txt","android-write")
    assert (home/"Android/Transfer.txt").read_text()=="Keep the file exchange separate.\n"
    print("Verified Android favorite, read/write, undo and separate ~/Android",runtime,flush=True)
    control("w")
    for _ in range(60):
        if (tmp/"files-exit").is_file(): break
        time.sleep(.1)
    assert (tmp/"files-exit").read_text().strip()=="0" and favorites()==defaults+[studio]
    print("Verified Files defaults, legacy pin, Favorites +, shortcuts, persistence and saved document",runtime,flush=True)
    from check_defaults_live import check as check_defaults
    check_defaults(tmp, home, runtime, type_command, point, frame, s)

    # Check rendered shell pixels against the Store tile, allowing for
    # different resampling filters and excluding transparent corners.
    icons=tmp/"luminux-icons"
    def shell_tile(stem):
        files=list(icons.glob("*-"+stem+".png"))
        assert len(files)==1, ("Missing or duplicate shell icon",stem,files)
        return tile_art(files[0])

    def tile_art(path):
        with Image.open(path) as image:
            assert image.size==(128,128)
            thumb=image.convert("RGBA").resize((12,12))
        mask=thumb.getchannel("A").point(lambda a: 255 if a>230 else 0)
        assert mask.histogram()[255]>100, ("Empty shell icon",path)
        return thumb.convert("RGB"),mask

    def matches_tile(im,tile,centers,size):
        expected,mask=tile
        radius=size//2
        for x,y in centers:
            patch=im.resize(expected.size,box=(x-radius,y-radius,x+radius,y+radius))
            delta=ImageChops.difference(expected,patch).convert("L")
            if sum(delta.histogram(mask)[30:])<=15:
                return True
        return False

    # Exercise the visible launcher instead of starting a background job
    # through the terminal. Its focused user session must start Calculator.
    # Open the Apps tile and drain any queued frames before checking the
    # labels. Both runtimes start with the same 1280 x 720 fixture. The
    # desktop includes Reef and Windows Apps, with no host transfer tile.
    # Check the blue equals key as well as the native Calculator background.
    # Replacing both shell icons with the same monogram must fail the test.
    def calculator_keys(im,x,y,side):
        r,g,b=im.getpixel((x+side//4,y+side//8))
        return im.getpixel((x-3,y))[2]>200 and r<145 and g>90 and b>220
    assert not any(icons.glob("*-cutefish-calculator.png"))
    reef_tile=shell_tile("cutefish-reef")
    windows_tile=shell_tile("luminux-windows")
    launcher_rows=(
        ("App Store","Calculator","Calendar","Clock","Files","Preview"),
        ("Reef","Settings","System Monitor","Terminal","Text Editor","Video Player"),
        ("Windows Apps",),
    )
    point(348,h-48)
    point(348,h-48,1)
    point(348,h-48)
    time.sleep(1)
    for attempt in range(20):
        point(100+attempt,300)
        grid=frame()
        grid.save(tmp/"wayland-launchpad.png")
        labels={}
        for row,names in enumerate(launcher_rows):
            for column,name in enumerate(names):
                x,y=215+170*column,195+169*row
                labels[name]=sharp_edges(grid.crop((x-65,y,x+65,y+25)))
        artwork={
            "Calculator": calculator_keys(grid,385,152,82),
            "Reef": matches_tile(grid,reef_tile,((215,y) for y in range(310,332,2)),82),
            "Windows Apps": matches_tile(grid,windows_tile,((215,y) for y in range(480,502,2)),82),
        }
        if min(labels.values())>32 and all(artwork.values()):
            print("Verified Cutefish Launchpad entries",labels,flush=True)
            break
        time.sleep(.35)
    else:
        raise AssertionError(("Missing Cutefish Launchpad entries",labels,artwork))

    # The faded white Search label should blend with the pill by the same
    # amount in all three channels. The pill itself is tinted by the wallpaper
    # (green in the restored chroot session), so sample its blank right side.
    # Drain both frame credits before measuring the settled 1280x720 launcher.
    for x in (123,127):
        point(x,300)
        grid=frame()
    grid.save(tmp/"wayland-launchpad.png")
    glyphs=fringes=0
    for y in range(37,58):
        background=grid.getpixel((w//2+46,y))
        for x in range(w//2-8,w//2+36):
            pixel=grid.getpixel((x,y))
            gain=sum(pixel)-sum(background)
            if gain<75:
                continue
            glyphs+=1
            alpha=gain/(3*255-sum(background))
            error=max(abs(c-b-alpha*(255-b)) for c,b in zip(pixel,background))
            if error>12:
                fringes+=1
    assert glyphs>=24 and fringes<=glyphs//20,("Missing or discolored Search label",glyphs,fringes)
    print("Verified Launchpad Search text coverage",runtime,glyphs,fringes,flush=True)

    import subprocess
    point(385,150)
    point(385,150,1)
    point(385,150)
    def alive():
        return subprocess.run(["pgrep","-u",str(os.getuid()),"-f",r"(^|/)cutefish-calculator( |$)"],
                              stdout=subprocess.DEVNULL).returncode==0
    # A process and a changing launch animation can precede the app's
    # first surface. Keep returning credits until the keypad itself paints.
    deadline=time.monotonic()+40
    visible_since=None
    while time.monotonic()<deadline:
        point(105+(frames%4),120)
        calculator=frame()
        pad=calculator.crop((510,245,770,574))
        bright=sum(pad.convert("L").histogram()[180:])
        edges=sharp_edges(pad)
        if alive() and bright>45000 and edges>150:
            if visible_since is None: visible_since=time.monotonic()
            if time.monotonic()-visible_since>=3:
                print("Verified stable Calculator keypad",runtime,bright,edges,flush=True)
                calculator.save(tmp/"wayland-calculator.png")
                break
        else:
            visible_since=None
    else:
        calculator.save(tmp/"wayland-calculator.png")
        raise AssertionError(("Missing stable Calculator keypad",bright,edges,alive()))
    # A series of small cursor movements must not require full readbacks.
    for i in range(12):
        point(107+3*i,122)
        last=frame()
    # Return credits promptly for a sustained sequence. Every frame must
    # reconstruct correctly, including when an earlier fence needed a retry.
    for x in range(62,190,4):
        s.sendall(struct.pack(">BBHH",5,0,x,160))
        last=frame()
    print("Verified 32 successive Cutefish updates",runtime,flush=True)
    # Queue motion while neither shared slot may be written. Verify that
    # the final move survives coalescing and a subsequent idle period.
    for x in range(60,200,10):
        s.sendall(struct.pack(">BBHH",5,0,x,190))
        time.sleep(.025)
    check_retained()
    last=final_pointer(last,165,245)
    print("Verified final pointer after backpressure with no further input",runtime,flush=True)
    stats=list(map(int,(tmp/"cutefish.stats").read_text().splitlines()))
    assert len(stats)==14,stats
    rate,sent,dirty,read,maximum=stats[:5]
    samples,draw_us,read_us,deferred=stats[5:9]
    mode,submitted,enqueue_us,fence_us,coalesced=stats[9:]
    assert 0<samples<=sent and draw_us>0 and read_us>0 and deferred>=0,stats
    assert mode==1 and submitted>0 and enqueue_us>0 and fence_us>0 and coalesced>=0,stats
    print("Direct Cutefish samples, draw us, readback us, deferred",runtime,*stats[5:9],flush=True)
    print("Verified PBO readback, submissions, enqueue us, fence us, coalesced",runtime,*stats[10:],flush=True)
    print("Cutefish readback",runtime,rate,sent,dirty,read,maximum,
          "Wayland capture",frames,partial,copied,flush=True)
    assert rate==120 and 0<dirty<=sent and 0<read<maximum and maximum==sent*w*h
    assert partial>0 and copied<frames*w*h
    print("Verified Cutefish shell, pointer and second application",runtime,frames,flush=True)

    # Trigger actual shell actions and inspect their surfaces, including
    # switching pages while the same Settings instance already owns its bus.
    def snapshot(label,ready,attempts=40):
        time.sleep(.85)
        for i in range(attempts):
            point(78+(i%6),295)
            shot=frame()
            if i>=3 and ready(shot):
                shot.save(tmp/f"wayland-{label}.png")
                return shot
        shot.save(tmp/f"wayland-{label}.png")
        raise AssertionError(("Cutefish action failed",label,runtime))

    def running(pattern):
        return subprocess.run(["pgrep","-u",str(os.getuid()),"-f",pattern],
                              stdout=subprocess.DEVNULL).returncode==0

    # A real Files desktop accepts a right click even without a browser
    # window. A normal application window cannot substitute for this role.
    assert running(r"cutefish-filemanager --daemon --desktop-socket [0-9]+")
    point(72,120)
    point(72,120,4)
    point(72,120)
    snapshot("desktop-menu",lambda im: sharp_edges(im.crop((75,125,280,380)))>
             sharp_edges(calculator.crop((75,125,280,380)))+500)
    for pressed in (1,0):
        s.sendall(struct.pack(">BBHI",4,pressed,0,0xff1b))
        time.sleep(.14)
    print("Verified native Files desktop and context menu",runtime,flush=True)
    def show_desktop():
        for pressed,codes in ((1,(0xffe3,0xffe9,ord("d"))),(0,(ord("d"),0xffe9,0xffe3))):
            for code in codes:
                s.sendall(struct.pack(">BBHI",4,pressed,0,code))
                time.sleep(.08)
    def bright_pad(im):
        return sum(im.crop((510,245,770,574)).convert("L").histogram()[180:])
    show_desktop()
    snapshot("show-desktop",lambda im: bright_pad(im)<30000)
    show_desktop()
    restored=snapshot("restore-windows",lambda im: bright_pad(im)>45000)
    print("Verified Show Desktop and Restore",runtime,flush=True)

    # Simulate Android's atomic status publication in the running session.
    # Compare the actual bar left of Control Center. Exclude the date and
    # clock, which can change independently during the test.
    battery=tmp/"luminux-battery"
    assert not battery.exists()

    def publish(record):
        pending=tmp/"battery-new"
        pending.write_text(record+"\n",encoding="ascii")
        pending.replace(battery)

    def difference(before,after,region=(820,4,1074,29)):
        delta=ImageChops.difference(before.crop(region),after.crop(region))
        return sum(delta.convert("L").histogram()[28:])

    def battery_pixels(im):
        return difference(restored,im)

    try:
        publish("v1 68 1 -1 0")
        phone=snapshot("battery-phone",lambda im: battery_pixels(im)>110)
        # Keep the percentage fixed so a redraw must show the charging state.
        publish("v1 68 2 -1 0")
        charging=snapshot("battery-charging",lambda im: battery_pixels(im)>110 and difference(phone,im)>12)
        publish("v1 68 2 87 1")
        both=snapshot("battery-dock",lambda im: battery_pixels(im)>battery_pixels(charging)+95)
        click(1035,16)
        panel_area=(855,42,1268,210)
        details=snapshot("battery-panel",lambda im: difference(both,im,panel_area)>2000)
        # A dock update should refresh the open panel as well as the bar.
        publish("v1 68 2 15 1")
        snapshot("battery-update",lambda im: difference(details,im,panel_area)>20 and difference(details,im)>25)
        for pressed in (1,0):
            s.sendall(struct.pack(">BBHI",4,pressed,0,0xff1b))
            time.sleep(.15)
        publish("v1 68 2 -1 0")
        snapshot("battery-undocked",lambda im: abs(battery_pixels(im)-battery_pixels(charging))<65 and
                 difference(both,im,panel_area)<500)
        publish("v1 101 1 87 1")
        snapshot("battery-invalid",lambda im: battery_pixels(im)<25)
        publish("v1 100 3 -1 0")
        snapshot("battery-full",lambda im: battery_pixels(im)>110)
    finally:
        battery.unlink(missing_ok=True)
    snapshot("battery-missing",lambda im: battery_pixels(im)<25)
    print("Verified phone battery, charging, dock, panel updates, detach, invalid and missing data",runtime,flush=True)

    def menu(y):
        click(26,16)
        click(85,y)

    def marker(name):
        return tmp/("luminux-"+name+".request")

    def confirm(name):
        path=marker(name)
        if name.startswith(("install-","store-auto-")):
            approve_package(path)
        for _ in range(40):
            if path.is_file() and not path.is_symlink() and path.read_bytes()==b"":
                path.unlink()
                return
            time.sleep(.1)
        raise AssertionError(("Missing background operation",name,runtime))

    for name in ("lock","bulk"):
        assert not (tmp/"luminux-share/applications"/f"luminux-{name}.desktop").exists()
    assert not (tmp/"lock-desktop.request").exists()
    menu(56)
    about=snapshot("about",lambda im: running(r"(^|/)cutefish-settings( |$)") and
                   sum(b>r+90 for r,g,b in im.crop((680,105,815,212)).convert("RGB").getdata())>500)
    click(630,310)
    assert not marker("device").exists()
    menu(134)
    defaults_page=snapshot("default-apps",lambda im: running(r"(^|/)cutefish-settings( |$)") and
                           ImageChops.difference(about,im).crop((460,110,995,595)).convert("L").getbbox())
    click(608,275)
    snapshot("default-types",lambda im: running(r"/tmp/luminux-defaults --settings") and
             sum(ImageChops.difference(defaults_page,im).crop((460,110,915,590)).convert("L").histogram()[30:])>1500)
    for pressed in (1,0):
        s.sendall(struct.pack(">BBHI",4,pressed,0,0xff1b))
        time.sleep(.15)
    menu(82)
    settings=snapshot("settings",lambda im: im.getpixel((530,313))[0]>210 and
                      im.getpixel((530,313))[1]<150 and im.getpixel((584,313))[1]>150)
    assert ImageChops.difference(defaults_page,settings).crop((460,110,995,595)).convert("L").getbbox()
    print("Verified Default Apps menu and Settings navigation",runtime,flush=True)
    assert ImageChops.difference(about,settings).crop((440,75,1030,420)).getbbox()
    click(640,150)
    check_menu_mark(snapshot("dark",lambda im: max(im.getpixel((915,155))[:3])<110))
    click(510,150)
    check_menu_mark(snapshot("light",lambda im: min(im.getpixel((915,155))[:3])>215))
    print("Verified About, Appearance and live dark/light changes",runtime,flush=True)

    # Check the dock itself and its stored preferences. A change to the
    # Settings page's own selection alone must not satisfy either check.
    shell_conf=Path(os.environ["TEST_ROOT"])/"home/luminux/.config/cutefish/shell.conf"
    def dock_values():
        config=ConfigParser(interpolation=None,strict=False)
        config.read(shell_conf)
        return config["Dock"]
    dock=dock_values()
    assert dock.getint("IconSize")==50 and dock.getint("MagnifiedIconSize")==72,dict(dock)
    assert dock.getfloat("GlassTint")==.75 and not dock.getboolean("MinimizedArea"),dict(dock)
    assert dock.getint("MinimizeEffect")==1 and dock.getint("Direction")==1,dict(dock)
    # The dock recenters as running apps appear and disappear.
    def in_dock(im,tile):
        return matches_tile(im,tile,((x,y) for y in range(h-49,h-40,2) for x in range(50,w-50,2)),
                            dock.getint("IconSize"))
    assert any(calculator_keys(calculator,x,h-45,50) for x in range(790,930)), "Missing Calculator dock keys"
    click(282,333)
    initial=snapshot("dock-settings",lambda im: True)
    side=(0,80,72,h-80)
    def new_edges(im):
        return sharp_edges(im.crop(side))-sharp_edges(initial.crop(side))
    # 80 px previews with 24 px spacing, starting at the card inset.
    click(495,155)
    snapshot("dock-left",lambda im: dock_values().getint("Direction")==0 and new_edges(im)>100)
    click(599,155)
    snapshot("dock-bottom",lambda im: dock_values().getint("Direction")==1 and new_edges(im)<100)
    print("Verified Cutefish settings services, live dock movement and saved preferences",runtime,flush=True)

    # Find the native colour grid independently of the number of bundled
    # wallpaper thumbnails, then verify the actual desktop on both sides.
    click(282,441)
    def near(im,x,y,color):
        return max(abs(a-b) for a,b in zip(im.getpixel((x,y)),color))<15
    pink=(238,114,235)
    def swatches(im):
        return [y for y in range(335,595)
                if near(im,477,y,(43,138,218)) and near(im,677,y,pink)]
    choices=snapshot("wallpaper",swatches)
    rows=swatches(choices)
    click(677,rows[len(rows)//2])
    def pink_wall(im):
        return near(im,135,220,pink) and near(im,1190,440,pink)
    snapshot("wallpaper-color",pink_wall)
    # Select the first system image below the user's Add wallpaper tile.
    click(510,312)
    snapshot("wallpaper-image",lambda im: not pink_wall(im) and
             sharp_edges(im.crop((0,45,175,600)))>50)
    print("Verified live Cutefish wallpaper colour and image selection",runtime,flush=True)

    # Use the actual picker to select a personal photo with an escaped
    # filename. Verify the shell behind Settings separately from the thumbnail.
    def tap(code):
        for pressed in (1,0):
            s.sendall(struct.pack(">BBHI",4,pressed,0,code))
            time.sleep(.1)
    click(512,173)
    snapshot("add-menu",lambda im: True)
    click(560,191)
    snapshot("picker",lambda im: True)
    tap(0xff54)  # First photo
    tap(0xff0d)
    snapshot("personal",personal_wall)
    assert (home/"Pictures/Lake view.png").is_file()
    print("Verified wallpaper through the Files chooser",runtime,flush=True)
    if runtime=="chroot":
        click(510,312)
        snapshot("restored-image",lambda im: not personal_wall(im))

    for panel,y in (("wifi",137),("bluetooth",173),("network",209),("display",369),("sound",529),
                    ("privacy",581),("power",612)):
        click(282,y)
        snapshot(panel,lambda im: True)
        if panel=="sound":
            events=tmp/"test-mute"
            for state in ("yes","no"):
                click(1022,246)
                for i in range(50):
                    latest=events.read_text().splitlines() if events.exists() else []
                    if latest and latest[-1]=="Mute: "+state:
                        break
                    time.sleep(.1)
                else:
                    snapshot("mute-failed",lambda im: True)
                    raise AssertionError(("Desktop sink mute",state,latest[-3:]))
            print("Verified desktop mute and unmute on the PulseAudio sink",runtime,flush=True)
        click(630,128)
        assert not marker(panel).exists()
        if panel=="power":
            click(630,177)
            assert not marker("lapdock").exists()
    print("Verified device pages stay in Cutefish with no host settings feed",runtime,flush=True)

    # Stand in for the foreground Android publisher. Each navigation creates
    # a fresh page in the same Settings process. This fixture has no Android
    # request consumer, so the clicks below cannot change a real device.
    device=tmp/"luminux-device"
    assert not device.exists()
    readings=dict(mode=runtime,controls="on",wifi="On",network="Wi-Fi",internet="Validated",metered="No",
                  speed="866 Mbps",dns="Active",proxy="No",
                  vpn="Not on this route",datasaver="Off",bluetooth="On",input="Keyboard, Mouse",
                  output="HDMI",volume="55%",haptics="On",touchsound="Off",write="Ask",
                  display="1920x1080 120 Hz",brightness="Android default",awake="On",
                  adaptive="On",rotation="Off",timeout="2 min")
    def publish_device(**changes):
        readings.update(changes)
        temp=tmp/"device-new"
        temp.write_text("".join(f"{key}={value}\n" for key,value in readings.items()),encoding="ascii")
        temp.replace(device)

    try:
        publish_device()
        click(282,137)
        wireless=snapshot("device-wifi",lambda im: True)
        click(1022,128)
        click(630,177)
        assert not marker("wifi").exists()
        assert not list(tmp.glob("luminux-control-wifi-*.request"))
        # Observe the live connection rows independently of the clock.
        publish_device(wifi="Off",speed="Unavailable",network="Mobile data",internet="Not validated",metered="Yes",
                       result="Connection updated.",seq=1)
        snapshot("device-network-changed",lambda im: difference(wireless,im,(755,201,1040,310))>80)
        click(282,173)
        snapshot("device-bluetooth",lambda im: True)
        click(630,177)
        assert not marker("control-bluetooth-devices").exists()
        click(282,369)
        snapshot("device-display",lambda im: True)
        click(282,529)
        sound_page=snapshot("device-sound",lambda im: True)
        click(1022,169)
        confirm("control-volume-up")
        assert not marker("bluetooth").exists() and not marker("sound").exists()
    finally:
        device.unlink(missing_ok=True)
    print("Verified live radio status and background media controls",runtime,flush=True)

    # The date and hour shift Control Center along the bar. In this 720p
    # fixture its two slider lines contrast with the gap between them on
    # both the light and dark wallpapers. Click inside the actual glyph.
    bar=sound_page.convert("L")
    def slider_contrast(x):
        return min(abs(bar.getpixel((u,y))-bar.getpixel((u,15)))
                   for u in range(x-5,x+6) for y in (12,18))
    control_x=max(range(1040,1140),key=slider_contrast)
    assert slider_contrast(control_x)>24,("Missing Control Center icon",runtime)
    for panel,x,y in (("wifi",982,75),("bluetooth",1045,142),("privacy",980,272)):
        click(control_x,15)
        # Translucent panel gaps change colour with the wallpaper. Look
        # for the Wi-Fi tile's icon and label above the Settings card.
        snapshot("controls",lambda im: sharp_edges(im.crop((964,55,1068,95)))>100)
        click(x,y)
        time.sleep(.45)
        assert not marker(panel).exists() and not list(tmp.glob("luminux-control-*.request"))
        assert running(r"(^|/)cutefish-settings( |$)")
        click(104,188)
    print("Verified Control Center stays inside Cutefish",runtime,flush=True)

    from check_live_store import live_store_test
    state=tmp/"luminux-store.status"
    state.write_text("1 none idle off\n")
    menu(108)
    def discover(im):
        r,g,b=im.getpixel((525,214))[:3]
        return b>r+65 and r<155 and running(r"/luminux-store( |$)")
    store=snapshot("store",discover)
    click(680,355)
    confirm("install-firefox-esr")
    state.write_text("10 install-firefox-esr cancelled off\n")
    time.sleep(.85)
    click(230,98)
    type_command("galculator")
    snapshot("search",lambda im: not discover(im))
    click(1055,161)
    confirm("install-galculator")
    live_store_test(tmp,runtime,"install-galculator")
    snapshot("live-install",lambda im:True)
    click(225,282)
    snapshot("updates",lambda im:True)
    click(450,212)
    confirm("store-check")
    live_store_test(tmp,runtime,"check")
    snapshot("checked",lambda im:True)
    click(1040,295)
    confirm("store-auto-on")
    state.write_text("40 auto-on done on\n")
    snapshot("automatic",lambda im:True)
    click(1040,295)
    confirm("store-auto-off")
    state.write_text("50 auto-off done off\n")
    time.sleep(.8)
    print("Verified automatic update controls",runtime,flush=True)
    print("Verified featured and searched Debian install requests",runtime,flush=True)
    feather="luminux-store-featherpad"
    assert not any(icons.glob("*-"+feather+".png")), "Uninstalled FeatherPad has a shell icon"
    click(225,212)
    snapshot("offline",lambda im:True)
    click(1055,161)
    installed=snapshot("installed",lambda im:
                       sharp_edges(im.crop((928,145,1010,179)))>45)
    click(1055,161)
    def launched(im):
        delta=ImageChops.difference(installed,im).convert("L")
        return (running(r"luminux-store/featherpad/app( |$)") and
                sum(delta.histogram()[30:])>18000)
    last=snapshot("featherpad",launched)
    print("Verified installation and launch of FeatherPad from App Store",runtime,flush=True)

    # No explicit refresh here. Wait for the live registry change and
    # compare both surfaces, including the unpinned running application.
    snapshot("featherpad-icon",lambda im: any(icons.glob("*-"+feather+".png")),attempts=100)
    tile=shell_tile(feather)
    def in_grid(im,expected):
        # Same 6-column fixture as the launch and label check above.
        return matches_tile(im,expected,((x,y+row*167) for row in range(3) for x in range(215,w-100,170)
                                      for y in range(140,161,2)),82)
    assert not in_dock(installed,tile) and not in_grid(grid,tile), "Matched an unrelated icon before launch"
    snapshot("featherpad-dock",lambda im: in_dock(im,tile))

    # An app opened without adding a shortcut gets its own icon while
    # running. The session-only entry must never appear in Launchpad.
    web=tmp/"luminux-web"
    keys=("chatgpt","claude-desktop","antigravity","freebuff-desktop","deepseek","gemini","grok","perplexity")
    assert {file.stem for file in (web/"applications").glob("*.desktop")}=={"luminux-coding-"+key for key in keys}
    for key in keys:
        desktop="luminux-coding-"+key
        config=ConfigParser(interpolation=None)
        config.read(web/"applications"/(desktop+".desktop"))
        entry=config["Desktop Entry"]
        assert entry.getboolean("NoDisplay") and entry["StartupWMClass"]==desktop
        assert entry["Exec"]=="/tmp/coding_tools.py web "+key and (web/(key+".png")).is_file()
    web_tile=tile_art(web/"freebuff-desktop.png")
    assert not in_dock(last,web_tile) and not in_grid(grid,web_tile), "Unexpected uninstalled web app"
    (tmp/"show-web-tile").touch()
    snapshot("web-dock",lambda im: in_dock(im,web_tile))
    (tmp/"close-web-tile").touch()
    snapshot("web-closed",lambda im: not in_dock(im,web_tile) and launched(im))
    print("Verified Store-only app identity, dock icon and dismissal",runtime,flush=True)
    (tmp/"show-launchpad").touch()
    debian=shell_tile("galculator")
    snapshot("featherpad-launchpad",lambda im: in_grid(im,tile) and in_grid(im,debian))
    tap(0xff1b)
    print("Verified the installed FeatherPad tile in Launchpad and the running dock",runtime,flush=True)

    # Exercise Files' open request in the running desktop. The chooser must
    # import a disk image with spaces and mixed case without starting the app.
    time.sleep(1.6)
    for offset in range(5):
        point(132+offset,155)
        # snapshot() validates cumulative damage. Keep every intervening
        # frame in the same history, including cursor-only frames.
        foreground=frame()
    fixture=home/"Applications/CotEditor.app"
    status_file=tmp/"reef.status"
    assert not fixture.exists()
    (tmp/"reef-import").touch()
    def imported(im):
        if not status_file.is_file() or status_file.read_text().strip()!="imported none":
            return False
        delta=ImageChops.difference(foreground,im).crop((335,145,945,575)).convert("L")
        return sum(delta.histogram()[24:])>4000
    # Extracting a real APFS volume under PRoot can take longer than
    # opening an ordinary window on a busy ARM64 worker.
    snapshot("reef-import",imported,attempts=260)
    info=fixture/"Contents/Info.plist"
    framework=fixture/"Contents/Frameworks/Sparkle.framework"
    link=framework/"Resources"
    assert info.is_file() and link.is_symlink() and link.samefile(framework/"Versions/B/Resources")
    assert os.access(fixture/"Contents/MacOS/CotEditor",os.X_OK)
    assert not (fixture.parent/"Applications").is_symlink()
    assert (home/"Mac Downloads/Reef fixture.DmG").is_file()
    tap(0xff1b)
    snapshot("reef-dismissed",lambda im: not running(r"/tmp/luminux-reef( |$)") and launched(im))
    print("Verified Files DMG import, chooser and dismissal",runtime,flush=True)

    # Do not launch the downloaded app. Exercise Reef with our own
    # small ARM64 fixture and leave the normal trust prompt intact.
    (tmp/"reef-test").touch()
    accepted=False
    for i in range(100):
        if (tmp/"reef-result").is_file():
            break
        time.sleep(.16)
        point(72+i,156)
        current,_=cutefish_frame()
        if i in (9,28,50):
            current.save(tmp/f"wayland-reef-fixture-{i}.png")
        if not accepted:
            region=current.crop((718,314,895,468))
            pts=[(x,y) for y in range(0,region.height,2) for x in range(0,region.width,2)
                 if (lambda r,g,b: r<66 and 65<g<160 and b>205)(*region.getpixel((x,y))[:3])]
            if len(pts)>260 and i>=4:
                current.save(tmp/"wayland-reef-open.png")
                click(718+sum(x for x,y in pts)//len(pts),314+sum(y for x,y in pts)//len(pts))
                accepted=True
    result=(tmp/"reef-result").read_text().strip()
    assert result=="37", ("Reef ARM64 app failed",runtime,result,accepted)
    print("Verified ARM64 Mach-O app execution under Reef",runtime,flush=True)
    time.sleep(.5)
    for offset in range(5):
        point(180+offset,145)
        last,_=cutefish_frame()
    assert launched(last)

    # Change geometry with both 720p slots still owned by the viewer.
    # The first parent capture must refresh every tile of the new mode.
    change_output("mode-900",52)
    time.sleep(1)
    check_retained()
    point(240,150)
    resized,_=cutefish_frame(1,True)
    reference=last.resize((320,180))
    for tick in range(15):
        resized.save(tmp/"wayland-cutefish-resized.png")
        diff=ImageChops.difference(reference,resized.resize(reference.size)).convert("L")
        if sum(diff.histogram()[30:])<320*180//50: break
        point(235+tick,150)
        resized,_=cutefish_frame(1)
    else:
        raise AssertionError("Missing current Cutefish desktop after 900p recovery")
    point(100,150)
    left,_=cutefish_frame(1)
    point(1440,150)
    right,_=cutefish_frame(1)
    assert ImageChops.difference(left,right).crop((50,90,170,220)).getbbox(),"No pointer after resize"
    assert alive(),"Calculator exited during display recovery"
    print("Verified direct Cutefish to 900p parent capture with held frames and live input",runtime,flush=True)
    # At the original size, one complete parent frame establishes the
    # current dimensions before the next credit can be given to Cutefish.
    change_output("mode-720",53)
    time.sleep(1)
    check_retained()
    point(180,150)
    cutefish_frame(0,True,path=3)
    point(240,150)
    restored,_=cutefish_frame(0,True,path=5)
    assert launched(restored) and alive(),"Cutefish failed to resume direct output"
    restored.save(tmp/"wayland-cutefish-restored.png")
    point(1020,150)
    cutefish_frame(0,path=5)
    check_retained()
    s.sendall(bytes(10+slot for slot,_ in retained))
    print("Verified 720p direct Cutefish recovery with held credits",runtime,flush=True)

if native:
    native_preview()
    sys.exit(0)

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
    if (cutefish or sky[2]>100 and sky[2]>sky[0]+30) and launcher[1]-launcher[0]>60:
        print("Verified Wayland background and panel",sky,launcher,tick,flush=True)
        break
    time.sleep(.9)
else:
    raise AssertionError(("Missing Wayland desktop surfaces",sky,launcher))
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
for x in (120,165,245,330,285,210,140,95):
    s.sendall(struct.pack(">BBHH",5,0,x,80))
    time.sleep(.09)
    frame()
print("Verified tile reconstruction",frames,"frames,",partial,"partial,",copied,"of",frames*w*h,"pixels",flush=True)
assert partial>0
if cutefish:
    # labwc has no Cutefish wallpaper renderer. Drive its background via the
    # real Settings service and observe both changes behind the terminal.
    (tmp/"background").write_text("""set -eu
        send() {
            dbus-send --session --print-reply --reply-timeout=4000 --dest=org.cutefish.Services \\
              /org/cutefish/Services/Appearance org.cutefish.Services.Appearance."$1" "$2"
        }
        rm -f /tmp/restore-wall /tmp/background-done
        send setBackgroundColor 'string:#19b758'
        send setBackgroundType int32:1
        while [ ! -f /tmp/restore-wall ]; do sleep .1; done
        send setBackgroundType int32:0
        touch /tmp/background-done
    """)
    type_command("sh /tmp/background")
    for solid in (True,False):
        if not solid:
            (tmp/"restore-wall").touch()
        for i in range(60):
            s.sendall(struct.pack(">BBHH",5,0,98+i,90))
            time.sleep(.18)
            picture=frame()
            rgb=picture.getpixel((45,410))[:3]
            green=max(abs(a-b) for a,b in zip(rgb,(25,183,88)))<8
            restored=max(abs(a-b) for a,b in zip(rgb,after.getpixel((45,410))))<8
            matched=green if solid else restored and (tmp/"background-done").is_file()
            if matched:
                break
        picture.save(tmp/("wayland-panel-color.png" if solid else "wayland-panel-image.png"))
        assert matched,("panel wallpaper",solid,rgb)
    print("Verified live wallpaper and color on the compatibility panel",flush=True)
    # Use the real desktop user and bus. Check the entry point used by the
    # Bundled tab, including the dynamically loaded libraries after startup.
    (tmp/"checkapps").write_text("""set -eu
        store="$XDG_DATA_HOME/applications/luminux-store.desktop"
        test -x "$(sed -n 's/^Exec=//p' "$store")"
        test -s "$(sed -n 's/^Icon=//p' "$store")"
        for app in clock calendar system-monitor text-editor preview video-player; do
            luminux-store --open "$app" &
            pid=$!
            sleep 2
            kill -0 "$pid"
            : > "/tmp/show-$app"
            while [ ! -f "/tmp/close-$app" ]; do sleep .1; done
            kill "$pid"
            wait "$pid" || true
        done
        exec cutefish-calculator
    """)
    type_command("sh /tmp/checkapps")
    for app in ("clock","calendar","system-monitor","text-editor","preview","video-player"):
        for _ in range(90):
            if (tmp/f"show-{app}").is_file(): break
            time.sleep(.12)
        assert (tmp/f"show-{app}").is_file(),("Bundled app failed to start",app)
        if app=="system-monitor":
            # The nightly executable can draw a window, too. Only the APK
            # client asks Android for counters in this display directory.
            request=tmp/"luminux-monitor.request"
            for _ in range(40):
                if request.is_file(): break
                time.sleep(.1)
            assert request.is_file() and not request.is_symlink() and request.stat().st_size==0,request
            print("Verified System Monitor's session request",flush=True)
        for i in range(3):
            s.sendall(struct.pack(">BBHH",5,0,90+i,80))
            time.sleep(.12)
            shot=frame()
        shot.save(tmp/f"wayland-{app}.png")
        (tmp/f"close-{app}").touch()
        print("Verified bundled app launch",app,flush=True)
    # Closing the player and launching Calculator produce separate frames.
    # Wait for a mapped application, not a single queued terminal repaint.
    time.sleep(2)
    for tick in range(45):
        s.sendall(struct.pack(">BBHH",5,0,90+tick,80))
        time.sleep(.16)
        calculator=frame()
        if sum(ImageChops.difference(after,calculator).convert("L").histogram()[20:])>25000:
            break
    else:
        calculator.save(tmp/"wayland-calculator.png")
        raise AssertionError("Calculator window did not appear")
    calculator.save(tmp/"wayland-calculator.png")
    print("Verified Cutefish terminal and graphical application launch",flush=True)
    # LXQt can hide desktop entries even when the native shell lists them.
    # Exercise the actual Applications search in the compatibility session.
    import subprocess
    for state in (0,1,0):
        s.sendall(struct.pack(">BBHH",5,state,60,704))
        time.sleep(.15)
    time.sleep(.6)
    for char in "app store":
        for state in (1,0):
            s.sendall(struct.pack(">BBHI",4,state,0,ord(char)))
        time.sleep(.08)
    time.sleep(.7)
    frame().save(tmp/"wayland-panel-search.png")
    type_command("")
    for attempt in range(30):
        time.sleep(.25)
        if subprocess.run(["pgrep","-u",str(os.getuid()),"-f",r"/luminux-store( |$)"],
                          stdout=subprocess.DEVNULL).returncode==0: break
    else:
        raise AssertionError("App Store unavailable from the LXQt panel")
    time.sleep(1)
    for tick in range(50):
        s.sendall(struct.pack(">BBHH",5,0,90+tick,80))
        time.sleep(.2)
        panel_store=frame()
        small=panel_store.resize((160,90)).convert("RGB")
        if (sum(b>r+75 and b>180 for r,g,b in small.getdata())>380 and
                sum(ImageChops.difference(calculator,panel_store).convert("L").histogram()[30:])>40000):
            break
    else:
        panel_store.save(tmp/"wayland-panel-store.png")
        raise AssertionError("App Store did not show Discover")
    panel_store.save(tmp/"wayland-panel-store.png")
    print("Verified App Store launch from LXQt panel search",flush=True)
    sys.exit(0)
(tmp/"test-refresh-90-1.request").touch()
for i in range(70):
    if (tmp/"test-refresh-90-1.done").exists(): break
    time.sleep(.1)
assert (tmp/"test-refresh-90-1.done").is_file()
print("Verified Wayland live refresh change",flush=True)

# A scale change must preserve the existing capture buffer, pixel mapping
# and terminal. Read back the actual scale through the same guest session.
for percent in (125,100):
    prefix=tmp/f"test-scale-{percent}-9"
    prefix.with_suffix(".request").touch()
    for _ in range(75):
        if prefix.with_suffix(".done").exists() or prefix.with_suffix(".failed").exists(): break
        time.sleep(.1)
    assert prefix.with_suffix(".done").is_file(),percent
    type_command(f"wlr-randr > /tmp/scale{percent}")
    result=tmp/f"scale{percent}"
    for _ in range(60):
        if result.exists() and result.stat().st_size: break
        time.sleep(.1)
    scales=[line.split()[-1] for line in result.read_text().splitlines() if line.strip().startswith("Scale:")]
    assert len(scales)==1 and abs(float(scales[0])-percent/100)<.01,scales
    s.sendall(struct.pack(">BBHH",5,0,percent,80))
    time.sleep(.1)
    assert frame().size==(w,h)
print("Verified live Wayland scale, fixed capture and reset",flush=True)

type_command("/tmp/luminux-wl 1280x720 --probe > /tmp/capturecheck")
for _ in range(60):
    if (tmp/"capturecheck").exists() and (tmp/"capturecheck").stat().st_size: break
    time.sleep(.1)
assert (tmp/"capturecheck").read_text().strip()=="shm"
print("Verified compositor capture preflight on Pixman",flush=True)
# Read back actual compositor state later, independent of which window
# receives keyboard focus after a Vulkan or Xwayland window closes.
(tmp/"watchmode.sh").write_text("""set -e
for i in $(seq 1 1200); do
    if [ -f /tmp/query-mode ]; then
        rm /tmp/query-mode
        wlr-randr > /tmp/current-mode.tmp
        mv /tmp/current-mode.tmp /tmp/current-mode
    fi
    if [ -f /tmp/query-end ]; then exit 0; fi
    sleep .1
done
""")
type_command("sh /tmp/watchmode.sh &")
demo=tmp/"test-vulkan-2"
demo.with_suffix(".request").touch()
for _ in range(70):
    if demo.with_suffix(".running").is_file(): break
    time.sleep(.1)
assert demo.with_suffix(".running").is_file()
animated_demo(demo,"cube")
for _ in range(130):
    if demo.with_suffix(".done").is_file(): break
    time.sleep(.1)
assert demo.with_suffix(".done").is_file()
print("Verified animated native Wayland Vulkan cube without DISPLAY",flush=True)

# Exercise the actual Xwayland GLX client after the native demo. Context
# creation alone cannot show that the compositor saw animated frames.
assert report[6]=="gears"
gears=tmp/"test-opengl-4"
gears.with_suffix(".request").touch()
for _ in range(70):
    if gears.with_suffix(".running").exists() or gears.with_suffix(".failed").exists(): break
    time.sleep(.1)
assert gears.with_suffix(".running").is_file(),list(tmp.glob("test-opengl-4.*"))
animated_demo(gears,"gears")
for _ in range(130):
    if gears.with_suffix(".done").exists() or gears.with_suffix(".failed").exists(): break
    time.sleep(.1)
assert gears.with_suffix(".done").is_file()
# A Pixman session must reject the Vulkan compositor's Xclipse-only retry.
copy=tmp/"test-opengl-copy-5"
copy.with_suffix(".request").touch()
for _ in range(40):
    if copy.with_suffix(".failed").exists(): break
    time.sleep(.1)
assert copy.with_suffix(".failed").is_file()
print("Verified animated Xwayland gears after native cube and rejected an ineligible copy retry",flush=True)

# Test requests after preflight, with an actual compositor and Linux home.
import uuid
def exchange(action,data=None,name=None,expected="done"):
    base=tmp/("share-"+action+"-"+uuid.uuid4().hex)
    if data is not None: base.with_suffix(".data").write_bytes(data)
    if name is not None: base.with_suffix(".name").write_text(name)
    base.with_suffix(".request").touch()
    for tick in range(100):
        if any(base.with_suffix("."+ext).exists() for ext in ("done","failed","exists","missing","empty")): break
        time.sleep(.1)
    assert base.with_suffix("."+expected).is_file(), (action,list(tmp.glob(base.name+".*")))
    if base.with_suffix(".result").is_file(): return base.with_suffix(".result").read_bytes()

text="line one\nλ & $HOME\n".encode()
exchange("copy",text)
assert exchange("paste")==text
payload=bytes(range(256))*307
filename="Linux transfer (1) "+report[5]+".bin"
exchange("import",payload,filename)
exchange("import",b"replacement",filename,"exists")
assert filename in exchange("list").decode().splitlines()
assert exchange("export",name=filename)==payload
exchange("export",name="../passwd",expected="failed")
print("Verified Wayland text clipboard, persistent file exchange and invalid paths",flush=True)

assert demo.with_suffix(".wayland-ok").exists()
assert not demo.with_suffix(".xcb-ok").exists()
if report[5]=="shared":
    for number,mode in enumerate(("fifo","mailbox","mailbox-copy"),6):
        test=tmp/f"test-vulkan-{mode}-{number}"
        test.with_suffix(".request").touch()
        for _ in range(70):
            if test.with_suffix(".running").exists() or test.with_suffix(".failed").exists(): break
            time.sleep(.1)
        assert test.with_suffix(".running").exists(),list(tmp.glob(test.name+".*"))
        animated_demo(test,mode)
        for _ in range(135):
            if test.with_suffix(".done").exists(): break
            time.sleep(.1)
        assert test.with_suffix(".done").exists() and test.with_suffix(".wayland-ok").exists()
        assert not test.with_suffix(".xcb-ok").exists()
        print("Verified animated native Wayland cube with isolated pacing request",mode,flush=True)
    retry=tmp/"test-vulkan-3"
    retry.with_suffix(".request").touch()
    for _ in range(80):
        if retry.with_suffix(".running").exists() or retry.with_suffix(".failed").exists(): break
        time.sleep(.1)
    assert retry.with_suffix(".wayland-41").exists(),list(tmp.glob("test-vulkan-3.*"))
    assert retry.with_suffix(".running").exists()
    animated_demo(retry,"retry")
    for _ in range(130):
        if retry.with_suffix(".done").is_file(): break
        time.sleep(.1)
    assert retry.with_suffix(".done").is_file() and retry.with_suffix(".xcb-ok").is_file()
    assert (tmp/"w"/check[0]).is_socket()
    print("Verified animated Xwayland retry after native exit 41 in the same session",flush=True)

# Mode-aware transport. Every change uses the same socket and sealed memfd.
import re

def capture_mode(expected,full_frame,x):
    s.sendall(struct.pack(">BBHH",5,0,x,70))
    time.sleep(.15)
    return paired_frame(expected,full_frame)[0]

def check_mode(index,hz,scale,resized):
    current=tmp/"current-mode"
    (tmp/"query-mode").touch(exist_ok=False)
    for _ in range(70):
        if current.is_file(): break
        time.sleep(.1)
    state=current.read_text()
    current.unlink()
    active=[line for line in state.splitlines() if "current" in line and "Hz" in line]
    assert len(active)==1,state
    rate=re.search(r"([0-9.]+)\s*Hz",active[0])
    assert rate and abs(float(rate[1])-hz)<.1,state
    actual=[line.split()[-1] for line in state.splitlines() if line.strip().startswith("Scale:")]
    assert len(actual)==1 and abs(float(actual[0])-scale)<.01,state
    # First frame must refresh the complete surface. Then ensure the
    # desktop repaints at that geometry and pointer input still works.
    before=capture_mode(index,resized,45)
    for tick in range(20):
        after=capture_mode(index,False,150+tick*8)
        sky=after.getpixel((24,24))
        if sky[2]>100 and sky[2]>sky[0]+30 and ImageChops.difference(before,after).getbbox():
            break
        before=after
        time.sleep(.1)
    else:
        raise AssertionError(("Missing wallpaper or pointer after mode switch",index,sky))
    if index==2: after.save(tmp/"wayland-full-hd.png")

change_output("scale-125",51)
change_output("mode-900",52)
check_mode(1,90,1.25,True)
change_output("refresh-120",53)
check_mode(1,120,1.25,False)
change_output("mode-1080",54)
check_mode(2,120,1.25,True)
change_output("mode-1440",55,"failed")
change_output("scale-100",56)
check_mode(2,120,1,False)
change_output("mode-720",57)
check_mode(0,120,1,True)
(tmp/"query-end").touch()
print("Verified live 720p → 900p → 1080p → 720p, retained scale and refresh, full updates and live input",flush=True)

# Move without a credit. The bridge must not capture into either slot.
before=pixels[:]
s.sendall(struct.pack(">BBHH",5,0,480,80))
time.sleep(.15)
assert pixels[:]==before
print("Verified timed alternating Wayland slots, retained frames across resize and explicit credits",flush=True)

# Preserve the layouts of the older one-slot protocols.
for request in (7,6,3):
    s.sendall(struct.pack(">BBHH",5,0,500+request*15,80))
    time.sleep(.15)
    s.sendall(bytes([request]))
    assert 64<=packet_bytes(1)[0]<=67
    if request==7: assert packet_bytes(1)[0]==0
    if request!=3:
        masks=struct.unpack("<"+"Q"*rows,packet_bytes(8*rows))
        assert any(masks) and max(masks)<=full
    assert pixels[slot_bytes:]==before[slot_bytes:]

# The phone starts two credits, then returns a slot only after consumption.
# Exercise the same connection after legacy requests to catch stale state.
def read_stream(slot,mode):
    # Debian 13 uses wlr-screencopy and Alpine uses ext-image-copy.
    data,rearm,masks,_=stream_packet(slot,mode,0 if debian else 1)
    return data,rearm,masks

def move_pointer(x):
    s.sendall(struct.pack(">BBHH",5,0,x,90))

s.sendall(b"\x0c")
a,initial_delay,initial_damage=read_stream(0,0)
assert initial_delay==0 and min(initial_damage)==full
move_pointer(720)
b,delay_us,_=read_stream(1,0)
assert pixels[:len(a)]==a
# Both writes have completed. Further damage must leave both images alone.
move_pointer(940)
assert not select.select([s],[],[],.2)[0]
assert pixels[:len(a)]==a and pixels[slot_bytes:slot_bytes+len(b)]==b
s.sendall(b"\x0a")
move_pointer(1100)
c,blocked_us,_=read_stream(0,0)
assert blocked_us>=150000 and pixels[slot_bytes:slot_bytes+len(b)]==b
assert a!=c
# A resize invalidates wl_buffers but cannot release either held slot.
change_output("mode-1080",61)
s.sendall(b"\x0b")
move_pointer(550)
d,_,resized=read_stream(1,2)
assert min(resized)==(1<<60)-1 and pixels[:len(c)]==c
# Return two credits back to back. Once pending, no second capture may
# race the first, even when the second credit arrives before frame ready.
s.sendall(b"\x0a\x0b")
move_pointer(730)
e,_,_=read_stream(0,2)
move_pointer(830)
f,_,_=read_stream(1,2)
assert pixels[:len(e)]==e and len(f)==len(d)
print("Verified pipelined Wayland capture, SHM and commit timing, two-slot backpressure, ordered release and live resize",delay_us,blocked_us,flush=True)

# Verify the actual Android stream format under sustained animation.
# Hold the other slot through each update and compare every unchanged tile
# with the preceding frame so lost damage cannot pass a motion-only check.
stream_demo=tmp/"test-vulkan-62"
stream_demo.with_suffix(".request").touch()
for _ in range(80):
    if stream_demo.with_suffix(".running").exists(): break
    time.sleep(.1)
assert stream_demo.with_suffix(".running").exists()
prior=f
seen=0
for i in range(20):
    index=i%2
    s.sendall(bytes([10+index]))
    data,_,damage=read_stream(index,2)
    other=slot_bytes*(1-index)
    assert pixels[other:other+slot_bytes]==prior
    old=Image.frombytes("RGB",modes[2],prior,"raw","RGBX")
    new=Image.frombytes("RGB",modes[2],data,"raw","RGBX")
    diff=ImageChops.difference(old,new)
    if sum(diff.convert("L").histogram()[15:])>1000: seen+=1
    for y,bits in enumerate(damage):
        while bits:
            x=(bits&-bits).bit_length()-1
            diff.paste((0,0,0),(32*x,32*y,32*x+32,min(1080,32*y+32)))
            bits&=bits-1
    assert diff.getbbox() is None,("Missing streamed damage",i,diff.getbbox())
    prior=data
    if i>=9 and seen>=3: break
    time.sleep(.05)
assert seen>=3,seen
for _ in range(135):
    if stream_demo.with_suffix(".done").exists(): break
    time.sleep(.1)
assert stream_demo.with_suffix(".done").is_file() and stream_demo.with_suffix(".wayland-ok").is_file()
print("Verified pipelined 1080p native Wayland animation, stable slots and complete damage",seen,flush=True)
