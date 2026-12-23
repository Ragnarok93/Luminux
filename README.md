# Luminux
Luminux turns ARM64 Android phones into Linux workstations. Pick a Linux distribution, choose a runtime and manage sessions in one Android app.

## Android session alpha

Install a Linux base filesystem from the **Catalog** on an ARM64 Android device.
The terminal is built in. An experimental LXQt desktop is available for the
catalog version of Alpine Linux. No companion application is required.

1. Download the signed APK from the latest successful main build under
   [Actions](https://github.com/Ragnarok93/Luminux/actions/workflows/android.yml).
   Extract the APK from the alpha ZIP. Install it over your existing copy to keep your systems.
2. Choose **Add desktop**. Start with Alpine Linux for the smallest download,
   or choose Debian 13 slim or Ubuntu 24.04.5 LTS. These are separate base
   systems. CutefishOS is pending a verified standalone ARM64 root filesystem.
3. Select **PRoot** to run under the app identity without root. Choose **chroot**
   only if a root manager is already available. Choose a **Graphics driver**
   or keep **Android default**. Confirm the installation and
   keep the app open. chroot requests root for the preflight and filesystem
   entry, then drops privileges before running the guest shell.
4. Luminux checks the SHA-256 digest before extraction and tests the guest shell
   before committing a new installation. Select any installed system and tap
   **Run check** to repeat the test. To retry after a failure, dismiss the
   message and start the installation again.

### Use an installed system

Tap an installed system on **Desktops**. Select **Open terminal** for an
interactive shell in its original runtime. Tap the terminal to show the
keyboard. Back minimizes the session. Select it again to resume, or type
`exit` and tap **Done** to finish. Each system can run one session at a time.
Android may end the process in the background. Save your work regularly.

Use **Refresh packages** before **Install packages** and enter names separated
by spaces, such as `nano git`. Luminux uses apk on Alpine and apt-get on
Debian and Ubuntu. It reads active network DNS at launch and preserves
explicit guest nameservers. Network access depends on device policy and
resolver availability.

On Alpine, select **Install LXQt** with at least 1 GiB free and a working
connection. Wait for exit code 0, tap **Done**, then select **Start LXQt**.
Select 720p, 900p or 1080p and tap **Continue**. The app remembers the choice
for that installation. A new session is required to change it. Software rendering
uses more memory at higher resolutions, so start at 720p on a phone.

- **PRoot installations** always launch without Android root. LXQt runs with
  simulated guest UID 1000.
- **chroot installations** default to **Native chroot**. The installed root
  manager must allow private PID and mount namespaces, proc, tmpfs and devpts.
  A fixed helper prepares these resources and drops to the app UID before
  running Linux desktop code. A temporary passwd mapping gives that UID a
  name for D-Bus. The base account file stays unchanged.
- If native startup fails, check **Log**, tap **Done** after exit, then choose
  **Start LXQt → PRoot compatibility mode**. This uses the same files without
  root. Luminux does not switch runtimes after an error.
- **Install LXQt** and package operations still use PRoot's simulated root
  with explicit confirmation. The normal chroot terminal does not create
  mounts, so some shell tools require a graphical session or PRoot.

Both desktop modes use TigerVNC through an app-private Unix socket with X11
and VNC TCP listeners disabled. Use a physical keyboard, touch or a mouse.
The monitor button appears when Android offers a presentation display.
Use **Log** for startup output, or Back to minimize. Save your work before
using **Stop**. Stopping a native desktop or terminating the app releases
the session lock and ends the private process namespace.

### Pick a graphics driver

Choose **Graphics driver** during setup or open **Desktops → your installation
→ Graphics driver** later. Selections apply on the next desktop start. Stop a
running desktop after saving your work. Minimizing and resuming keeps its
original driver. Existing installations retain **Android default**. Settings are
independent even for two installations of the same distro.

- **Android default** uses the original Android Canvas viewer.
- **System Vulkan** presents frames through the phone's built-in Vulkan driver.
- **Import ZIP** adds an ARM64 Android driver package to app-private storage.
  Supported packages include Adreno Turnip and Samsung Xclipse RADV. Choose the
  Android ZIP containing `meta.json`, the named library and any required
  dependencies. Linux glibc and Wayland-only builds are incompatible. The
  package limit is 128 MiB compressed and 256 MiB of extracted driver files.
  Compatible imports are selected immediately. Other installations can select
  the same copy. Reimporting an identical package reuses it.

Import only trusted code. A separate graphics process helps contain crashes
but runs with Luminux's permissions. Hashing detects changes to stored files,
and cannot establish who built a driver. Vulkan presentation needs API 27+
and a compatible GPU, OS and package. No root access is needed for the picker.

**Session details → Android display** shows the presenter after a frame is
submitted or the reason for reverting to Android default. The same presenter
is requested on the external monitor. This changes how Android displays RFB
frames. It does not install a Vulkan ICD inside Linux or accelerate Linux
applications by itself. **Try GPU acceleration** separately controls the
Linux OpenGL probe. Graphical sessions currently use Alpine LXQt. Other
systems save the choice for future graphical support.

### Audio and graphics

After upgrading from 0.4, stop the old desktop and run **Install LXQt** once
on each existing Alpine system. This adds PulseAudio, Mesa and the renderer
probe to that system. Keep the app installed to preserve your files.

**Desktop audio** defaults to on and is saved per installation. A private
PulseAudio server sends 48 kHz signed 16-bit stereo PCM through a session FIFO
to Android AudioTrack. There is no network audio listener or microphone input.
Use the sliders icon in the desktop toolbar to open **Session details**.
**Play test sound** sends a two-note WAV through the guest and the same
playback route used by Linux applications. Mute is immediate for that session.
If Android takes audio focus, unmute when ready to resume.

**Try GPU acceleration** is opt-in per launch. Luminux checks whether the
Android app can already open renderD128 or renderD129. Only the first usable
render node is shared. The helper does not change device permissions or mount
the whole host device tree. An ARM64 build of TigerVNC with DRI3 enabled
attempts direct rendering. **Session details** reports the guest OpenGL
renderer and the fallback reason. Acceleration requires direct rendering,
an affirmative acceleration report from glxinfo and a non-software renderer.
A compatible device driver and Android policy are required. A failed probe
keeps the desktop on software rendering. If startup itself fails, try again
with the GPU switch off. RFB frame transport still uses the CPU.

For device testing, record the phone model, Android version, runtime, resolution,
renderer and audio test result. Check the phone speaker and the dock separately.
Avoid inferring Linux acceleration from the Android driver name.

### Custom images and storage

Choose **Import root filesystem** to open Android's document picker. Use a
trusted ARM64 tar or gzip-compressed tar with `bin/sh` and `etc/os-release`
at the filesystem root. No enclosing folder, live ISO, disk image or multi-layer
OCI archive. Provide a SHA-256 digest from a trusted source when available.
Importing executes the guest shell. Neither runtime is a security sandbox.

The installer supports up to 512 MiB for imported archives and 2 GiB of file
content. It leaves space for Android. Each attempt uses a separate staging
directory and moves into place after the shell check. Interrupted stages are
removed when the manager next starts. Files belong to the Android app UID,
with no attempt to reproduce original guest owners. The installer skips device
nodes. Native desktops use a private device directory for the session.

Systems live in app-private internal storage. Uninstalling the app or clearing
its data removes all installations. External storage, cache allocation, backup,
and migration remain future work. See
[third-party sources](THIRD_PARTY.md) for download and build provenance.

### Testing

All builds and tests run in GitHub Actions. The Android workflow downloads
pinned archives for extraction and metadata tests, builds the native executables
with the NDK, runs Robolectric and lint, and checks the packaged executables.
The [driver compatibility job](.github/workflows/drivers.yml) tests published
Android ZIPs as data without executing their libraries or using signing secrets.
The separate ARM64 Linux job exercises interactive shells on all catalog images,
checks the chroot UID and installs Alpine desktop packages. It sends keyboard
input, checks file writes and guest identity, captures RFB frames at 720p in
PRoot and 1080p in chroot, checks for stereo audio at the FIFO, inspects
the GLX renderer and checks shutdown. The runner has no phone GPU or speakers.
These tests run on a Linux runner without
Android's kernel, SELinux policy, root manager or Bionic loader. It is not a
device test. For phone reports include device, Android version, build number,
image, selected runtime, failing stage and exact error text.

### Signing and updates

[The Android workflow](.github/workflows/android.yml) builds, tests and checks
lint on GitHub-hosted runners. Only trusted main runs sign and upload APKs.
The workflow reads the encrypted PKCS12 keystore and password from
`LUMINUX_KEYSTORE_B64` and `LUMINUX_SIGNING_PASSWORD`. Keep a secure backup
outside Git. The [verification workflow](.github/workflows/verify-signing.yml)
can check the secrets without generating a key or producing a build.

The Android package is `app.luminux.android`. The version code follows the
Android workflow's increasing run number. A retry of a run keeps its number.
Use a new run for an update. Preserve this counter if migrating workflows.
Certificate SHA-256 is `1f543e778022697014f2fcb9400f9d24c32af4bf46b489b071a817fa4ce12478`.

See [AGENTS.md](AGENTS.md) for design requirements, device targets and runtime plans.
