# Installer and session sources

## Optional KVM workspace

[The Store recipe](tools/apt.sh) installs Debian's QEMU, GtkVnc, SquashFS
and ext4 tools, Waypipe, Mesa and QEMU OpenGL modules. The
[guest builder](app/src/main/assets/kvm_image.py) uses Debian's signed
trixie and trixie-security indexes for ARM64 packages. It builds an
initramfs and read-only SquashFS with the guest kernel modules, temporary
browser and first-boot files. The system guest starts from the same
[Debian 13 slim ARM64 archive](https://github.com/debuerreotype/docker-debian-artifacts/tree/c6456e3451089a15330de6fa33c75d47fa1ef247/trixie/slim/oci/blobs)
as the catalog, SHA-256
`9ecb652be573c707bd41b8b97f2597c2edd52a5ca421b966f5c8fc8a118ba6ed`.
The [guest startup script](app/src/main/assets/kvm_system.sh) installs
the staged package set onto a separate ext4 disk and boots systemd.

Versions follow Debian security updates. Inspect `packages` and
`system-packages` under `/opt/luminux-cutefish/kvm/current` for the two
archive lists. Run `dpkg-query -W` separately in Cutefish and the system
guest for current installed versions. See the
[Actions recipe](.github/workflows/kvm.yml) for test-only software emulation.

[Asahi Linux muvm](https://github.com/AsahiLinux/muvm/tree/6b02f341345f2fd5c5d01046445c96b434b52700)
([MIT](https://github.com/AsahiLinux/muvm/blob/6b02f341345f2fd5c5d01046445c96b434b52700/crates/muvm/Cargo.toml))
informed the use of a 4 KiB-page ARM64 guest for compatible apps and a merged
root for FEX. No muvm code or assets were copied. Luminux uses QEMU/KVM,
virtio-9p for shared Home, and its own
[graphics transport](app/src/main/assets/kvm_graphics.py) around Debian's
Waypipe and optional virtio-gpu VirGL with Mesa and virglrenderer.

The [guest package helper](app/src/main/assets/kvm_services.sh) installs
optional Flatpak, snapd, Docker and Podman components from Debian.
[Flathub](https://dl.flathub.org/repo/flathub.flatpakrepo), the Snap Store
and user-selected container registries provide separate downloads. Check
the publisher, terms and license notices of each app or image.

For x86-64 Linux, [the guest installer](app/src/main/assets/kvm_fex.py)
pins [FEX 2612.1](https://github.com/FEX-Emu/FEX/tree/89de358992ff7d14a789010f320d067866d9697d)
(MIT), [Noble ARM64 package](https://launchpadlibrarian.net/888718980/fex-emu-armv8.0_2612.1-1~n_arm64.deb)
`2612.1-1~n`, SHA-256
`30c2d1e2a3e22937b7003a002761c8c786a4b0d1069f12f4b3d7af9d2292b487`.
The source of the pin is the FEX PPA's signed metadata, key fingerprint
`EDB98BFE8A2310DC9C4A376E76DBFEBEA206F5AC`. The installer checks the
archive and both executable digests, extracts FEX, FEXServer and the
copyright file under `/usr/local/lib/luminux-fex/2612.1-1~n/`, and registers
the interpreter in the guest. It leaves Ubuntu repositories disabled and
uses Debian multiarch for amd64 libraries. The optional [chroot launcher](app/src/main/assets/native_fex.py)
reuses those FEX pins and copyright notice with an isolated, signed Debian
amd64 library tree. It runs FEX explicitly as the desktop user.
The Windows Apps runtime has
separate provenance below.

The APK includes Luminux scripts. The guest image, QEMU, Linux and optional
publisher binaries are assembled or installed separately on the user's device.
See [Debian Sources](https://sources.debian.org/) and each package's
`/usr/share/doc/<package>/copyright` for corresponding source and license
terms, including GPL terms for Linux, QEMU and TigerVNC, LGPL terms for
GtkVnc and Chromium's BSD and component licenses. Before redistributing a
generated image, review each package's notices and source obligations and
any publisher restrictions on separate app disks.

[T3OS](https://github.com/pingdotgg/t3os/tree/2b17de38f45af57be3c2e8f70dbcfa25ea952628)
was a design reference. Its browser troubleshooting and
[space launcher](https://github.com/pingdotgg/t3os/blob/2b17de38f45af57be3c2e8f70dbcfa25ea952628/stick/root/usr/local/bin/t3os-space)
informed the separate browser display, terminal and resource limits.
Luminux uses a dedicated guest kernel and keeps Android root away from
agent commands. No T3OS code or assets are bundled.

## Installer and native components

The live Home server uses [go-fuse v2.8.0](https://github.com/hanwen/go-fuse/tree/v2.8.0)
(New BSD), [bbolt v1.4.0](https://github.com/etcd-io/bbolt/tree/v1.4.0)
(MIT), [x/sys v0.29.0](https://github.com/golang/sys/tree/v0.29.0)
and the Go standard library (BSD). See `tools/homefs/go.mod` and
`go.sum`. GitHub Actions builds the static ARM64 executable, packages the
licenses in `assets/licenses/homefs` and includes vendored dependencies
with the native sources artifact.

[Google Tink for Android 1.24.0](https://github.com/tink-crypto/tink-java/tree/v1.24.0)
provides streaming AES-GCM-HKDF for legacy 0.7.106 Home archives. Gradle resolves `com.google.crypto.tink:tink-android:1.24.0` from
Maven Central. Tink is distributed under the
[Apache License 2.0](https://github.com/tink-crypto/tink-java/blob/v1.24.0/LICENSE).

The APK contains independent native ARM64 executables. The [native build](tools/native.sh)
checks each upstream archive against a pinned SHA-256 digest. Each Android run
publishes a matching native source artifact with both upstream archives and the
build inputs. Preserve this artifact with any APK that is redistributed.

- [Termux PRoot](https://github.com/termux/proot/tree/4dba3afbf3a63af89b4d9c1a59bf2bda10f4d10f)
  supplies the default rootless executable and loader. The optional Darling
  desktop uses a [separate revision](https://github.com/termux/proot/tree/2977dee280e8f58643c53b3eb3d93fdf98a668e8)
  of PRoot and its matching loader. Both source archives and their
  [checksum pins](tools/proot-sources.sh) are included in the native source
  artifact. Only the experimental revision includes the
  [Unix socket translation fix](https://github.com/termux/proot/commit/b8c1f5c5c6730dc9d521d5bd5ce1cfeedecde087)
  needed by Darling’s service messages. See its COPYING file, shipped in
  APK assets as licenses/PRoot.txt, for copyright and GPL terms.
- [Samba talloc 2.4.3](https://www.samba.org/ftp/talloc/talloc-2.4.3.tar.gz)
  is linked into PRoot. See licenses/talloc.txt and upstream file headers for
  license terms and the source archive for rebuilding.
- The Android build recipe and talloc feature configuration adapt
  [DroidDeck tools/proot](https://github.com/Droid-Deck/DroidDeck/tree/3fcbe6862b6cc5c2919ee2f3b1f91ecb697163bb/tools/proot)
  under GPL-3.0. Luminux uses the upstream Termux source without the DroidDeck
  patch series. The separate chroot helper is maintained here.
- [Apache Commons Compress](https://commons.apache.org/proper/commons-compress/)
  1.28.0 is used under Apache-2.0 to read tar entries.

- [Termux terminal libraries](https://github.com/termux/termux-app/tree/5b657c6adf4304e5198951ce815fe0205dcac29c)
  supply the terminal emulator, Android view and PTY JNI. See the upstream
  LICENSE.md in assets/licenses/termux.md and individual source headers.
  [The import script](tools/terminal.sh) archives both libraries before
  applying the Android file descriptor, resource, JNI and session adaptations.
  Publish these sources, the matching Luminux revision and its build scripts
  together with the application.
- The X11 display client speaks RFB 3.8 over a private Unix socket. TigerVNC,
  Mesa, PulseAudio, LXQt, Openbox and QTerminal are installed on request from Alpine repositories
  by [the setup script](tools/provision.sh). The guest package manager verifies
  repository signatures. Installed versions depend on the repository date.

## Android Vulkan presentation

[The graphics build](ci/graphics.sh) checks out
[DroidDeck cc7a51d978](https://github.com/Droid-Deck/DroidDeck/tree/cc7a51d9788b640994cb42225d4af02f3749cba1/app/src/main/cpp)
by full commit ID. If the original remote is unavailable, the build fetches
[the same revision from a fork](https://github.com/The412Banner/DroidDeck/tree/cc7a51d9788b640994cb42225d4af02f3749cba1/app/src/main/cpp)
and verifies the commit ID before use. Luminux compiles the Wayland compositor's
`waylandcomp/src/vk_loader.c` and header under DroidDeck's GPL-3.0 terms,
together with its vendored AdrenoTools and linker library (BSD-2-Clause,
Billy Laws, see individual notices). [Adaptations](ci/graphics/adapt.py)
omit the unused BC module, adjust temporary
storage and distinguish a successful custom library load from fallback.
The pinned loader no longer requests a context priority override.
The Kotlin ZIP importer adapts DroidDeck's `TurnipDriver.java` staging,
metadata and ARM64 checks with content-addressed storage and Xclipse support.
The Vulkan swapchain, Android service and frame exchange are Luminux code.

The APK includes licenses/DroidDeck.txt, AdrenoTools.txt, Loader.txt and
Components.md. Retain these notices, the matching Luminux source revision and
the native sources artifact with its original loader code, patches and build
scripts for redistribution. No imported Android driver packages ship with the APK.

[GameNative's driver catalog](https://github.com/utkarshdalal/GameNative/blob/d063c65b1a29a79d5164ab9bb84ad588338baf83/manifest.json)
provides the sample URLs for the separate import tests. Its Vulkan JNI and
AdrenotoolsManager informed the Android loader configuration. Sample archives
are test inputs only. They are never installed on the runner or republished.
For the 0.7.80 review, [DroidDeck 80d2a44958](https://github.com/Droid-Deck/DroidDeck/commit/80d2a44958fb47db928a13ec8441fd53911a9d38)
changed tests only since the pinned loader revision. [GameNative 99fc224106](https://github.com/utkarshdalal/GameNative/blob/99fc2241066c3a7c1b15cb036ff276aaa01da702/manifest.json)
identifies the same Bionic RADV sample as Xclipse. The Android driver
compatibility workflow still checks its original URL and SHA-256.

The next review covered [DroidDeck 8327cee42c](https://github.com/Droid-Deck/DroidDeck/tree/8327cee42cb35d57457c23929feeb73480163cbc/app/src/main/cpp/waylandcomp/src)
for semaphore lifetime, surface transform changes and presentation fallback.
Luminux manages a single presenter per output and retains the active
swapchain on an idle desktop. [GameNative bc02ebd0c4](https://github.com/utkarshdalal/GameNative/tree/bc02ebd0c445cce8c9f1563de0880629c1f074af)
retains the same driver catalog.

For 0.7.94 we reviewed [DroidDeck’s compositor at bad044dd46](https://github.com/Droid-Deck/DroidDeck/blob/bad044dd4600f80d126be2d52aa2c0e79dfefa63/app/src/main/cpp/waylandcomp/src/compositor.c)
for its handling of completed commits and separate drawing and buffer
release schedules. Cutefish keeps its own scene clock and coalesces damage
until the Android reader returns a slot. The [GameNative changes through
19d80ed25d](https://github.com/utkarshdalal/GameNative/compare/bc02ebd0c445cce8c9f1563de0880629c1f074af...19d80ed25d4db6f6206d094cdb4cb3f035d37f14)
did not change the driver catalog. These were design references only.

## Linux Vulkan drivers

[The Vulkan workflow](.github/workflows/vulkan.yml) uses a pinned Alpine
3.24.4 ARM64 filesystem to compile two musl shared libraries for Linux.
[The Mesa build script](ci/mesa.sh) records the build packages. Keep both
driver source artifacts, this revision and all notices with redistributions.

The [glibc workflow](.github/workflows/glibc-vulkan.yml) reuses the same
Turnip and RADV sources, patches, compiler options and notices for Debian
13 and Ubuntu 24.04. [The glibc build](ci/glibc-mesa.sh) uses the Ubuntu
Base 24.04.5 ARM64 image, the distribution compiler and Wayland scanner,
[Meson 1.8.5](https://github.com/mesonbuild/meson/tree/bc21dd205fc930bb19c08793b253bfd5caf27af8)
(Apache-2.0) and [wayland-protocols 1.41](https://gitlab.freedesktop.org/wayland/wayland-protocols/-/releases/1.41)
(per-protocol licenses). Retain `Glibc-adreno-sources` and
`Glibc-xclipse-sources` as well. They contain the corresponding archives,
build scripts and package lists. Guest driver files and Xclipse notices for
these profiles are under `assets/guest/glibc/`.

- **Turnip** comes from [Mesa 26.1.6](https://archive.mesa3d.org/mesa-26.1.6.tar.xz)
  with the KGSL backend and X11 and Wayland support. The archive hash comes from
  [Alpine 3.24](https://github.com/alpinelinux/aports/blob/3.24-stable/main/mesa/APKBUILD).
  See the upstream Mesa copyright and license notices and the individual
  source files in `Alpine-adreno-sources`.
- **RADV Xclipse** comes from [JimVulkan's Mesa fork](https://github.com/JimVulkan/radv-xclipse/tree/1fb017bd6fd0509b82f08463b89b53d05409b35f)
  with X11 and Wayland support. The build adapts the upstream Linux recipe for musl
  and uses libdrm 2.4.133 with the fork's patches. The statically linked
  libdrm recognizes render minors 128 and 129 on DRM major 226 without a
  sysfs mount. RADV still checks the actual kernel driver. See the MIT
  and third-party notices in `assets/guest/xclipse-NOTICE.txt` and the
  `Alpine-xclipse-sources` artifact.
- Both builds use Mesa's MIT-licensed core and retain component-specific
  licenses. Alpine provides Vulkan-Loader, Khronos Vulkan Tools (including
  vkcube), libwayland-client and Lavapipe on request. Both ICDs use
  wayland-dev and wayland-protocols during compilation. See the matching
  Alpine package versions in each source artifact’s packages.txt. The
  compositor uses Alpine’s labwc and wlroots Vulkan support. No Android
  driver library is loaded into the musl guest.

## Bundled guest display server

The APK includes an independent Alpine ARM64 Xvnc executable in
`assets/guest`. [TigerVNC 1.16.2](https://github.com/TigerVNC/tigervnc/tree/v1.16.2)
uses GPL-2.0-or-later terms. The build incorporates
[Xorg server 21.1.22](https://www.x.org/releases/individual/xserver/xorg-server-21.1.22.tar.xz)
under the notices in its COPYING file. See TigerVNC-LICENSE.txt and
Xorg-COPYING.txt beside the binary. Individual file headers apply.

[The display workflow](.github/workflows/xvnc.yml) verifies the upstream
SHA-512 hashes, applies TigerVNC's Xorg patch, and runs the
[build script](ci/guest-display.sh) in Alpine 3.24.4. The recipe adapts
[Alpine's TigerVNC package](https://github.com/alpinelinux/aports/blob/c5f2929ab039cf01fdc05ca8f723f576b7086c1c/community/tigervnc/APKBUILD)
to enable DRI3. The build script also makes Xvnc generate the initial RandR
mode from the requested frame rate. Preserve and distribute the matching `Alpine-Xvnc-sources`
artifact alongside the APK and native sources. It contains both upstream
archives, the workflow, script and build package list.

## Wayland desktop

The [ARM64 client](ci/wayland.c) is Luminux code under GPL-3.0-or-later.
[The build](ci/wayland.sh) uses wayland-scanner on three protocol definitions
from [wayvnc 0.10.0](https://github.com/any1/wayvnc/tree/v0.10.0/protocols).
The display workflow checks the archive SHA-512. Keep the MIT-style notices for
wlr-screencopy, wlr-virtual-pointer and virtual-keyboard in
`assets/guest/Wayland-protocols.txt` with `luminux-wl`. No wayvnc server runs.
Alpine supplies libwayland-client and libxkbcommon (MIT-style licenses) at
runtime along with labwc, wlroots, Xwayland, wlr-randr and Qt Wayland through
its signed package repositories. Preserve the protocol archive, client and
build script with the matching guest source artifact.

The [Android hardware buffer writer](ci/graphics/wayland_output.cpp) and
[ARM64 conversion routine](ci/graphics/wayland_pixels.h) are Luminux code
under GPL-3.0-or-later. The Android workflow builds `libluminux-wayland.so`
separately from the Vulkan driver loader. It links the Android NDK platform
library and uses public hardware buffer and SurfaceControl APIs. Keep its
sources, test and CMake recipe in the matching native source artifact.

Architecture references include
[DroidDeck's Android compositor](https://github.com/Droid-Deck/DroidDeck/blob/6673d5530ae9455d793975be0f06b33b9a633944/app/src/main/cpp/waylandcomp/CMakeLists.txt)
and [GameNative's X server](https://github.com/utkarshdalal/GameNative/blob/dd22b79394f98fbf8a17b0f04b3985949c085d1f/app/src/main/java/com/winlator/xserver/XServer.java).
For the capture and pacing update, we also checked
[DroidDeck's buffer handling](https://github.com/Droid-Deck/DroidDeck/blob/cc7a51d9788b640994cb42225d4af02f3749cba1/app/src/main/cpp/waylandcomp/src/compositor.c),
[GameNative](https://github.com/utkarshdalal/GameNative/tree/99fc2241066c3a7c1b15cb036ff276aaa01da702)
and [GameNative DRM](https://github.com/GameNative/gamenative-drm/tree/99d7ec0093e15d21538b92fe5424be100384b773)
for reusable buffer lifetimes, format checks and client presentation policy.
Luminux implements its own capture and scanout. The bridge links Mesa's
libgbm and generates protocol bindings from Alpine's wayland-protocols
package (ext-image-copy-capture, ext-image-capture-source,
ext-foreign-toplevel-list and linux-dmabuf). Keep their MIT-style notices
in Wayland-protocols.txt and their XML and package list in the source artifact.

The [Debian Wayland build](.github/workflows/debian-wayland.yml) compiles
the same client for glibc in the catalog Debian 13 image. It uses Debian's
Wayland scanner, protocol XML, libxkbcommon, libgbm and libwayland, plus the
same pinned wayvnc protocols. Keep the `Debian-Wayland-sources` archive
and `assets/guest/glibc/Wayland-protocols.txt` with this build. The Debian
session uses the distribution's labwc, Pixman and Xwayland packages.

## On-demand images

Linux archives are downloaded by the device or the CI test job. They are
not part of the APK. Their packages retain their respective licenses.
See [the catalog](app/src/main/java/app/luminux/android/Rootfs.kt) and
[test fixtures](tools/fixtures.sh) for exact URLs, byte counts and hashes.

- [Alpine minirootfs](https://github.com/alpinelinux/docker-alpine/tree/0c9af76133a2dd9a31dedf3600e423087b29a879/aarch64)
- [Debian trixie slim](https://github.com/debuerreotype/docker-debian-artifacts/tree/c6456e3451089a15330de6fa33c75d47fa1ef247/trixie/slim/oci/blobs)
- [Ubuntu Base](https://cdimage.ubuntu.com/ubuntu-base/releases/24.04/release/SHA256SUMS)

Update pins only after checking upstream provenance and exercising the archive
through both runtimes. Never fetch a mutable checksum from the download server
as a substitute for the digest pinned in the signed APK.

### CutefishOS compatibility preview

The APK includes adapted Debian ARM64 builds of the
[Cutefish compositor](https://github.com/cutefishos/cutefish-compositor/tree/1140e1204f21f9ba75d1221a5c87db1da2d8cf66),
[Cutefish Settings](https://github.com/cutefishos/settings/tree/af7816e4c4ed0f44afbb34aed36d8de6eacf1cf3),
[Cutefish Files](https://github.com/cutefishos/filemanager/tree/66cca9387b6fb4054b6923ac68abddfddfd0552a)
and [Cutefish System Monitor](https://github.com/cutefishos/system-monitor/tree/30991b89ad2345632716cc5d8ff7b3cb9a1e3ad1)
(Copyright 2026 Reion Wong). The APK packages upstream notices under
`assets/licenses/cutefish/`. See `LICENSE`, `LICENSE.chromium`,
`LICENSE.sommelier` and `LICENSE.apsl` for the compositor,
`SETTINGS-LICENSE` for Settings, `FILEMANAGER-LICENSE` for Files and
`MONITOR-LICENSE` for System Monitor (all three BSD-3-Clause).
The [ARM64 workflow](.github/workflows/cutefish-native.yml)
archives all four pinned sources, toolkit and framework package hashes,
adapters and build scripts under `Cutefish/` in the Android build's native
sources artifact.

The compositor generates Wayland bindings from the unmodified [KDE
server-decoration protocol](https://github.com/KDE/plasma-wayland-protocols/blob/81f22d75443d225e50d797f3888e2a6a3c308331/src/protocols/server-decoration.xml)
by Martin Gräßlin (2015, LGPL-2.1-or-later). The build verifies the SHA-256
of [the local XML](ci/cutefish-decoration-kde.xml) and includes its notice
and license in `LICENSE.kde-decoration`. Retain the XML, compositor source,
adapter and build scripts in the matching native sources archive for
rebuilding and relinking. No Plasma process or service is required.

[REAPER](https://www.reaper.fm/) is proprietary software from Cockos.
The Store obtains the Linux aarch64 archive directly from the
[publisher's download page](https://www.reaper.fm/download.php?hashes=1).
The baseline archive `reaper786_linux_aarch64.tar.xz` has SHA-256
`5b33b51db5dac1f74172b449eb765b9778df4dbdcb164d930a947d8cb3476656`.
The APK and source artifacts contain no Cockos installer, REAPER binary,
SWELL library, license key or publisher artwork. The installed launcher
uses the icon inside the user's own download. Cockos terms apply to
evaluation and use. The checksum verifies agreement with that HTTPS
page and does not provide an independent publisher signature.

The Store downloads the full release from
[mtunix/ReaPertino v1.0.7](https://github.com/mtunix/reapertino/releases/tag/v1.0.7).
The file `reapertino-v1.0.7.zip` has SHA-256
`a5cddf58881712ce6f3a34528432c9fce1e76f4e3da3d39441142abdff1318cf`.
The [source and notices](https://github.com/mtunix/reapertino/blob/67cf90090a715aa6a309514ad0255878bdf6428e/NOTICE.md)
cover GPLv3 artwork and code, third-party data, and the SIL Open Font License
fonts used to render the artwork. The APK contains no ReaPertino assets.
After checking the archive, Luminux runs the release's portable Python setup
as the guest user with `--variant dark13 --panels --startup --menus --no-keys
--no-mouse --no-prefs`. A wrapper supplies the final theme path to the
installer while a new profile is being staged. The shipped Lua startup helper
drives the inspector and automatic track icons. The optional SWS extension
for additional actions is not installed. Recheck the installer interface,
startup code and rollback tests before changing the pin.

The [Luminux extension](ci/cutefish-reaper.cpp) uses the Linux extension
ABI from REAPER SDK revision `61cc0d4ada1e4d8438186ed8ba5e5f9d72b148b9`
and the SWELL API from WDL revision `7e63ee35806a28d44cf02e7236a5c20ab34a5b2e`.
The [zlib license and attribution](ci/cutefish-reaper-notices.txt) ship
in `assets/licenses/cutefish/LICENSE.reaper-menu`. Source and the build
script are in the Cutefish sources archive. The extension dynamically
uses Debian's GDK 3 and GIO libraries. Debian supplies XWayland and
PulseAudio in the guest.

The [Audacity launcher adapter](ci/cutefish-audacity-ipc.c),
[Wayland EGL check](ci/cutefish-client-gl.c), its
[test protocol](ci/cutefish-frame-check.xml) and
[compositor check](ci/cutefish-frame-check.h) are Luminux sources under
GPL-3.0-or-later, included in the native source archive. Audacity is
installed through Debian. Its binary is unchanged and distributed separately.
The adapter implements the lock and shared port operations used by
[Audacity 3.7.3's single-instance checker](https://github.com/audacity/audacity/blob/Audacity-3.7.3/src/AudacityApp.cpp#L2133-L2323)
with file locks and a shared mapping. Its version gate is specific to
Debian's 3.7.3+dfsg packaging. Other versions keep the Wayland launcher.

The [GTK 3 client](ci/cutefish-gtk3.c) links the GtkMenuShell parser
from [Vala Panel AppMenu 26.12](https://github.com/rilian-la-te/vala-panel-appmenu/tree/34d3989de4ea9f24624d5f7634693f1d80da3ba1/subprojects/appmenu-gtk-module).
The build checks Git tree `052386a00a2366c4054efc41ec602e94896c8f49`
and the [modified source file](ci/cutefish-gtk3.py) before applying the
deferred action check in a disposable checkout. The parser carries the
Canonical LGPL v3 notice. The APK includes `APPMENU-LICENSE`,
`APPMENU-GPL-3` and [LICENSE.appmenu](ci/cutefish-menu-notices.txt).
The native sources artifact includes the full module subproject, original
compositor protocols, adapter sources and build steps for relinking. Provide
the matching sources with any redistribution. The independent comparison
workflow builds the upstream module and translator only for tests.

The [Qt plugins](ci/cutefish-qt.cpp) link dynamically to Debian Qt 5 or 6,
QtDBus and libwayland-client. The client stubs come from the pinned
compositor's `protocols/appmenu.xml` (David Edmundson, MIT). Qt private
headers are used only at build time. Guest library notices remain in
`/usr/share/doc`. Luminux adds no second registrar, Plasma session or
background accessibility service.

The Store downloads the original ArtCraft packages from Storytold. The APK
does not contain those packages or the adapted Linux executables. See
[the editor distribution notes](#unofficial-luminux-editor-builds) for the
separate download that provides native Cutefish menus.

The [VSCodium fixture](ci/menu-electron.sh)
is a checksum-pinned upstream ARM64 package used in CI only. Its notices
remain in the extracted application directory.

The [System Monitor adapter](ci/cutefish-monitor.py) adds
[network, disk and GPU readings](ci/cutefish-monitor.h) to the native
Cutefish client. It uses the existing Cutefish toolkit and Debian ICU.

The [Android GPU reader](app/src/main/java/app/luminux/android/GpuSensors.kt)
independently implements the readable-counter discovery and sampling methods
studied in [GameNative's SystemMetricsReader](https://github.com/utkarshdalal/GameNative/blob/7d1aa3683c2f35ab7b9060b7af9a0ea972d78ddb/app/src/main/java/app/gamenative/powercontrol/metrics/SystemMetricsReader.kt)
and [PerfSampler](https://github.com/utkarshdalal/GameNative/blob/7d1aa3683c2f35ab7b9060b7af9a0ea972d78ddb/app/src/main/java/app/gamenative/utils/PerfSampler.kt),
and the [DroidDeck mirror's GPU statistics and memory readers](https://github.com/The412Banner/DroidDeck/tree/3f3b4618436bddd0bf3ef33cf50d589afea2c500/app/src/main/java/com/droiddeck/launcher/session)
(both repositories GPL-3.0). DroidDeck's [HudMetrics](https://github.com/The412Banner/DroidDeck/blob/3f3b4618436bddd0bf3ef33cf50d589afea2c500/app/src/main/java/com/droiddeck/launcher/hud/HudMetrics.java)
credits [FusionHUD by The412Banner](https://github.com/The412Banner/FusionHUD)
and xXJSONDeruloXx. These references add no runtime dependencies. For scoped
client activity, Luminux reuses Cutefish's own DRM time and cycle counters.

The [Files adapter](ci/cutefish-files.py) customizes Favorites and dispatches
documents to the [Luminux chooser](app/src/main/assets/cutefish-defaults.py)
under GPL-3.0-or-later. The [Settings adapter](ci/cutefish-settings.py) uses
the native application registry and MIME association APIs. The chooser uses
Debian’s PyQt6 and GIO and the [freedesktop.org MIME Applications format](https://specifications.freedesktop.org/mime-apps/latest/).
The [build script](ci/cutefish-build.sh) compiles the file browser client.
The guest keeps the file operations service and resources from its signed
Cutefish package. The [desktop adapter](ci/cutefish-desktop.py) gives
Files a private desktop surface without exporting a shell control socket.
The [file dialog adapter](ci/cutefish-portal.py) and [request handler](ci/cutefish-portal.h)
implement the [file chooser interface](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.FileChooser.html)
on the private session bus using the existing Cutefish chooser. They serve
unconfined local guest applications. They provide no document sandbox,
screen sharing or Android file access. Settings links to the guest's
PulseAudio client library and Files uses the guest's libsystemd D-Bus API.

The [Settings adapter](ci/cutefish-settings.py) and [shell adapter](ci/cutefish-adapter.py)
keep device status and navigation inside Cutefish. The
[shared helper](ci/cutefish-request.h) and
[Android handler](app/src/main/java/app/luminux/android/CutefishRequests.kt)
support empty, foreground-only service markers, including volume and
window controls for trusted desktops. These additions are GPL-3.0-or-later.

Luminux adds a Wayland parent surface, input forwarding, a live refresh
clock and retained EGL output with partial pixel readback to the no-DRM
backend. The adapter can also write to sealed shared memory supplied by
Android through the Luminux bridge, with the parent surface retained for
input and fallback. The compositor can use Zink or software EGL.
Luminux’s GLES 3 pixel buffer queue and sync fences use the existing
GLES library. They add no driver binaries. See `ci/cutefish-*` and the
Cutefish workflow.

The device fetches the optional [Debian 13 nightly](https://download.cutefish.org/)
directly for shell resources and desktop apps.
The isolated APT source uses `trixie-nightly main` signed by
`5F527F0CB9764BA0AF99BAE5F4A430BC9E1091A7`. See the [upstream packaging](https://github.com/cutefishos/packaging/tree/4cbd29415a72fbdfaabe0d8644bee122be845544/debian)
and [file manager desktop option](https://github.com/cutefishos/filemanager/blob/66cca9387b6fb4054b6923ac68abddfddfd0552a/src/app/main.cpp).
The [installer](tools/provision.sh) stages the toolkit, framework, icons,
wallpapers, shell data, Files, Terminal, Calculator, Text Editor, Clock,
Calendar, System Monitor, Preview and Video Player. It keeps the nightly
Settings, Files and System Monitor resources and translations and installs the adapted
clients from the APK. From `cutefish-core` it takes only the user
preference service, its resources and notices. The shell adapter adds a
store shortcut and routes confirmed
logout to the nested compositor.

The APK includes the [Luminux Reef launcher](app/src/main/assets/cutefish-reef.py)
under GPL-3.0-or-later. The device downloads the proprietary [Reef runtime](https://cutefish.org/reef/)
from the separate [signed archive](https://download.cutefish.org/reef/)
with its [public key](https://github.com/cutefishos/packaging/blob/4cbd29415a72fbdfaabe0d8644bee122be845544/debian/cutefish-desktop/debian/cutefish-reef.asc)
pinned to `2C1130F70FA55D9313D5B1FC2079923F227AD01E`. The signed Cutefish
Debian archive supplies `cutefish-toolkit` and `cutefish-webkit`. Debian
supplies 7-Zip for disk images. Luminux only requests ARM64 builds of
the three Cutefish packages. Temporary signed sources stay separate from
Debian updates. Versions track the signed nightly release. Inspect them with
`dpkg-query -W cutefish-reef cutefish-webkit cutefish-toolkit 7zip`.
The APK contains no vendor Reef runtime, Apple software or Mac applications.
The Actions test downloads the [CotEditor 7.2.1 disk image](https://github.com/coteditor/CotEditor/releases/tag/7.2.1)
from its upstream release and checks the SHA-256 in the desktop workflow.
It imports the APFS image through Files and checks framework links without
launching CotEditor. The runtime check runs a small ARM64 Mach-O fixture
built with Clang and LLD. CotEditor stays on the CI runner. The APK
includes only the independently generated Luminux test bundle from
[`stage_arm64_app`](tools/check-profile.py), built without the Apple SDK.
Its temporary link stub is discarded.

### Unofficial Luminux editor builds

The [source adapters](ci/artcraft-source.py) use the
[pinned Storytold releases](ci/artcraft-pins.json) of AniCraft, DesignCraft,
EffectCraft, FilmCraft, LightCraft, MaterialCraft, PdfCraft, PhotoCraft,
TextureCraft and VectorCraft. The pins include the editor commit, SHA-256 of
its original Cargo.lock, [craft-libs](https://github.com/storytold/craft-libs)
revision and, when used, [craft-fonts](https://github.com/storytold/craft-fonts)
revision. Editors with a `craft-i18n.rev` file also pin their
[translation catalogs](https://github.com/storytold/craft-i18n).
The [Store delivery client](app/src/main/assets/artcraft_delivery.py) chooses a
separate executable for a matching publisher package and signed catalog entry.
The publisher package remains installed and retains its own files and terms.

The upstream editor code offers MIT or Apache-2.0. Luminux retains the
[MIT attributions and Cutefish BSD-3-Clause protocol notice](ci/artcraft-upstream-notices.txt).
The [Wayland bridge](ci/artcraft-wayland) is GPL-3.0-or-later, uses
raw-window-handle 0.6.2 (MIT, Apache-2.0 or Zlib), generates client stubs
with wayland-scanner and links dynamically to libwayland-client (MIT).
The combined executable is distributed under
[GPL-3.0-or-later](LICENSE). Individual components keep their original terms.
For [self_cell 1.3.0](https://docs.rs/crate/self_cell/1.3.0/source/Cargo.toml.orig)
Luminux uses the Apache-2.0 option of the upstream dual license. For
[unescaper 0.1.10](https://crates.io/crates/unescaper/0.1.10), a VectorCraft
dependency, Luminux uses the MIT option.

The upstream [brand terms](https://github.com/storytold/photocraft/blob/ce1b4ec6683c161b9686fd20ccd735539a729eaa/docs/brand/LICENSE-brand.txt)
exclude the ArtCraft suite marks from the code license. The
[preparation step](ci/artcraft-notices.py) removes those marks from the
modified builds, including the inline DesignCraft path. The About dialogs
identify these builds as unofficial. Keep these changes when redistributing.
The ArtCraft team does not endorse these builds.

For an installed editor, read `NOTICE.txt` and `inventory.json` beside the
executable in `~/.local/share/luminux/artcraft/<editor>/<editor-sha256>/`.
The [ARM64 build job](.github/workflows/editor-store.yml) records the actual
Cargo compiler artifacts and collects component notices, asset credits,
license texts and versions. Preserve the notices with every copy, including
font licenses (SIL OFL 1.1 and Ubuntu Font License where applicable), the
Independent JPEG Group acknowledgment and any Fogra attributions. Retain
unmodified Fogra characterization data. Preserve the source for unmodified
MPL-2.0 components such as Symphonia. Review additional terms and codec
patent restrictions for each new build and distribution region. The automated
checks can flag unknown licenses but cannot establish patent clearance.

Publish the corresponding source archive alongside each executable on
[Luminux Releases](https://github.com/Ragnarok93/Luminux/releases) and
keep it available at no extra charge while offering that download.
The [source collector](ci/artcraft-sources.py) includes the prepared
editor, locked manifests, protocol and local changes, resource inputs,
compiled crates.io package sources with verified checksums, pinned Git
sources, notices and build scripts. It omits restricted brand artwork,
documentation previews, install packages and local build output. To rebuild,
extract the archive, follow `source/README.txt` on Linux ARM64 and run
`bash source/rebuild.sh`. The build uses Rust 1.100.0 and Cargo's original
locked locations, so it requires network access or a populated Cargo cache.
A source archive is separate from the Store's executable download.

### Darling for ARM64 device tests

The optional download uses [Darling](https://github.com/darlinghq/darling/tree/cca9d807b4f5b5ecf860038bd1515d0ad8d799b6)
at `cca9d807b4f5b5ecf860038bd1515d0ad8d799b6` from the
[December 29 nightly](https://downloads.darlinghq.org/#/nightly/20261229/).
The Android [download list](app/src/main/java/app/luminux/android/DarlingDownloads.kt)
and [guest installer](app/src/main/assets/darwin_install.py) pin sizes and
SHA-256 hashes for the host ARM64 and shared Mach-O archives. They come
directly from upstream after Android confirmation. Neither is included in
the Luminux APK. The guest installer strips privilege bits, validates links
and installs in the ordinary desktop account. A shared cache is used solely
for the fixed downloads.

The upstream launcher is GPL-3.0-or-later. Darling’s individual components
and submodules have their own notices and terms. Review the complete license
and source obligations before any mirroring or redistribution. The
[Darwin ARM64 workflow](.github/workflows/darwin.yml) also builds and tests
the upstream launcher at [48a64eb](https://github.com/darlinghq/darling/tree/48a64ebce53abd17f7eb32f89039c39b20c6a627)
using the [launcher checks](ci/check-darling-upstream.sh). This CI binary
is separate from the nightly installation. To refresh the test pair,
review the release and both upstream digests, update the pins in the
downloader, installer and [CI download](ci/check-darling-download.sh),
then rerun the Linux, Debian chroot and PRoot checks before publishing.

The [Windows Apps launcher](app/src/main/assets/cutefish-windows.py)
is GPL-3.0-or-later. The optional runtime downloads directly from the
[Hangover 12.0-rc3 release](https://github.com/AndreRH/hangover/releases/tag/hangover-12.0-rc3).
The APK contains no Wine, emulator DLLs or Windows software. The Debian 13
ARM64 tarball `hangover_12.0-rc3_debian13_trixie_arm64.tar` is 292311040 bytes.
Its SHA-256 is `0dd5089160a469ed511f8ba9fa73399126247be03638429df5d4009ffae14940`.
The installer checks the archive and each package's name, version and architecture.
Sources and notices are available from [Hangover](https://github.com/AndreRH/hangover/tree/hangover-12.0-rc3)
(LGPL-2.1), [Wine](https://gitlab.winehq.org/wine/wine) (LGPL-2.1 or later),
[FEX](https://github.com/FEX-Emu/FEX) (MIT) and [Box64](https://github.com/ptitSeb/box64)
(MIT). The launcher selects FEX for x86 and x64. Inspect installed components
with `dpkg-query -W hangover-wine hangover-libarm64ecfex hangover-libwow64fex hangover-wowbox64`.
The device also downloads [Wine Mono 11.3.0 for ARM64](https://github.com/wine-mono/wine-mono/releases/tag/wine-mono-11.3.0)
directly from upstream. The installer verifies the 42,809,104-byte archive
`wine-mono-11.3.0-arm64.tar.xz` against SHA-256
`227cbeef943c71d9bbcbd9d00ea026decbc4ecfb758346f13d2a34a7fd8ecfcf`
and stages the shared runtime under `/usr/share/wine/mono`. See the
[component licenses and sources](https://github.com/wine-mono/wine-mono/blob/wine-mono-11.3.0/COPYING).
The signed Debian repository provides Carlito and Caladea, cabinet and MSI
tools, and audio, media, printing and ODBC client libraries. Upstream
notices for Debian packages are in `/usr/share/doc` inside the guest.

The ARM64 Actions workflow builds PE fixtures from source using clang,
llvm-dlltool, lld, wixl and Mono's mcs. It downloads and SHA-256 verifies
[7-Zip 26.06](https://github.com/ip7z/7zip/releases/tag/26.06) (`7zr.exe`)
for a document round trip and the [Notepad++ 8.9.9.1 portable x64 archive](https://github.com/notepad-plus-plus/notepad-plus-plus/releases/tag/v8.9.9.1)
for keyboard and file tests. All test binaries stay on the runner.

The APK includes the [Luminux App Store](app/src/main/assets/cutefish-store.py)
source under GPL-3.0-or-later. Debian 13 supplies Python, PyQt6, labwc,
swaybg, LXQt panel, BusyBox and shared libraries in the guest. Setup
downloads `featherpad`, `qalculate-qt`, `qps` and `sgt-puzzles` from the
guest's signed Debian repositories. It stages selected executables, icons
and package documentation for offline use.

The Store indexes ARM64 packages from Debian's signed APT metadata in
SQLite. Debian's DEP-11 archives supply available icons. The device downloads
these icons and packages separately from the APK. After confirmation, the
[installer](tools/apt.sh) can prepare a version-pinned ARM64 install in
native chroot as the app UID. This path rechecks the downloaded archives
against the signed index and runs the install under PRoot with downloads
disabled. The full PRoot path remains available without Android root. APT can
include architecture-independent dependencies. Use `dpkg-query -W` and
`/usr/share/doc/<package>/copyright` in Debian to check versions and licenses.

The [ArtCraft catalog](app/src/main/assets/artcraft.py) pins baseline
[upstream](https://getartcraft.com/apps) Linux aarch64 Debian releases by
version, length and SHA-256. A newer signed publisher APT entry can
supply an updated pin. The device downloads the selected package from
the corresponding `storytold/<app>` GitHub release. The APK includes
the [unmodified 128 px icons and MIT notices](app/src/main/assets/artcraft-icons/LICENSE-ArtCraft.txt)
from those projects. The notice lists each source revision and file path.
The [ARM64 check](.github/workflows/artcraft.yml) installs the official
packages in a disposable Debian 13 image and checks their desktop launchers.

The Store includes the unmodified [Brave icon from WhiteSur](https://github.com/vinceliuice/WhiteSur-icon-theme/blob/73d8040da51a9ed74e47c7366e7e9ff437601a5c/src/apps/scalable/brave.svg)
by Vince Liuice and WhiteSur contributors. The APK ships the original
[SVG source](app/src/main/assets/brave.svg) and [GNU GPL v3 license](app/src/main/assets/COPYING-WhiteSur.txt)
from that revision. The icon identifies the Brave browser.

The APK includes Luminux's [Chromium launcher](app/src/main/assets/cutefish-chromium.py)
under GPL-3.0-or-later. Debian supplies the optional `chromium` browser
and its notices in `/usr/share/doc/chromium/copyright`. The compositor's
`LICENSE.chromium` covers code in that component. The optional Android
browser action opens a separate app already installed on the phone.
The launcher supports ARM64 [Brave](https://github.com/brave/brave-browser)
and [Vivaldi](https://vivaldi.com/). Neither browser is bundled in the APK.
On request the Store verifies [Brave Stable](https://brave.com/linux/)
using the vendor’s [Linux release keys](https://brave.com/signing-keys/)
and SHA-256 from the signed package index. The local package retains the
browser files, icons and notices, and uses a Luminux launcher. It omits
the vendor’s installation scripts, repository setup, cron and setuid helper.
The ARM64 browser job tests this install path. The shared-PID test uses the
[Brave 1.101.68 release](https://github.com/brave/brave-browser/releases/tag/v1.101.68)
with a pinned SHA-256 in [tools/check-brave.sh](tools/check-brave.sh).

Versions depend on the repository date. For the Cutefish nightly and
staged offline apps, find the package names and versions in
`/opt/luminux-cutefish/current/packages` and each package's copyright
and license notices under `/opt/luminux-cutefish/current/usr/share/doc`.
Check those notices and the corresponding source requirements before
redistributing a provisioned system.

### Session display and transfer tools

The desktop profiles in `tools/provision.sh` install LXQt, Xfce or KDE Plasma components,
Openbox, Mesa, PulseAudio and utilities from the guest's own package
repositories. Debian 13 and Ubuntu 24.04 use the distribution's
`tigervnc-standalone-server` package. These desktop packages are downloaded
at setup time and remain in each installation.

For those two glibc profiles, the [Android workflow](.github/workflows/android.yml)
builds `luminux-apt.so` from [Luminux source](tools/apt-links.c) on an ARM64
Ubuntu 24.04 runner. When the app storage link test fails, [the APT setup
script](tools/apt.sh) sets `LD_PRELOAD` inside a temporary dpkg wrapper in
the guest. Its children inherit the library so dpkg-divert and
dpkg-statoverride can back up their databases from package scripts.
Only these two helpers and dpkg use the regular-file copy fallback.
For account creation by package scripts and desktop setup, the helper
also handles the PID lock protocol in shadow-utils
[4.13](https://github.com/shadow-maint/shadow/blob/4.13/lib/commonio.c)
and [4.17.5](https://github.com/shadow-maint/shadow/blob/4.17.5/lib/commonio.c).
It publishes a lock with `RENAME_NOREPLACE` and checks the renamed inode
before reporting the expected link count for that PID file. Other link
requests retain standard semantics. The private directory
is removed after the package operation. The source ships in the native
sources artifact. No Debian or Ubuntu libraries are bundled with it.

The Alpine compositor helper build in `ci/wayland.sh` also builds a private
libdrm.so.2 from [libdrm 2.4.133](https://dri.freedesktop.org/libdrm/libdrm-2.4.133.tar.xz)
with SHA-256 fc68f9d0ba2ea63c9432a299e14fea09fad7a8a66e8039fcd7802ca59f77b4f5.
The source archive and build script are in Alpine-Xvnc-sources. Retain
`assets/guest/Compositor-DRM.txt` with the library. The render-node changes
match the private RADV build and verify a reopened device against its file
descriptor. The package does not replace libdrm on the installed system.
The guest installs wl-clipboard, xclip and xrandr through the same Alpine
package repositories as LXQt. They are not bundled in the APK.

### Cutefish AI applications

Web apps and T3 Code launch the system [Firefox ESR](https://packages.debian.org/trixie/firefox-esr)
from Debian 13. The APK contains only the launcher. Debian distributes the
browser and its license notices, including the Mozilla Public License 2.0.

These optional applications are downloaded directly into the user's Linux
Home. Luminux does not bundle or redistribute their executables or modify
their licenses. The Store reads stable release metadata at installation and
update time. It records the version and archive digest per installation.
The ARM64 workflow exercises current releases separately from the offline
fixtures. A version below identifies a packaging reference, not a pinned
application or a promise of account access.

| Application | Release and packaging reference | License or terms |
| --- | --- | --- |
| ChatGPT | [OpenAI ARM64 APT index](https://persistent.oaistatic.com/codex-app-prod/linux/deb/dists/stable/main/binary-arm64/Packages), stable package SHA-256 | OpenAI desktop and service terms |
| T3 Code and T3 Code Web | [v0.1.18](https://github.com/pingdotgg/t3code/releases/tag/v0.1.18), ARM64 Debian package and Linux CLI tarball, GitHub asset SHA-256 | MIT, retain bundled Electron and Chromium notices |
| Claude Desktop | [Anthropic ARM64 APT index](https://downloads.claude.ai/claude-desktop/apt/stable/dists/stable/main/binary-arm64/Packages), 20.10192.1, package SHA-256 | Anthropic's proprietary desktop and service terms |
| Antigravity | [Google ARM64 APT index](https://us-central1-apt.pkg.dev/projects/antigravity-auto-updater-dev/dists/antigravity-app-debian/main/binary-arm64/Packages), 2.43.1, package SHA-256 | Google Antigravity terms and included notices |
| Antigravity CLI | [Google ARM64 manifest](https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/linux_arm64.json), 1.6.6, archive SHA-512 | Google Antigravity terms and included notices |
| OpenCode Desktop | [OpenCode Linux ARM64 release](https://github.com/anomalyco/opencode/releases), 2.7.0, GitHub asset SHA-256 | MIT and bundled component licenses |
| Claude Code | [Anthropic native Linux ARM64](https://www.npmjs.com/package/@anthropic-ai/claude-code-linux-arm64) 2.1.358, npm SHA-512 integrity | Anthropic license in LICENSE.md and applicable service terms |
| Codex | [OpenAI release packaging](https://github.com/openai/codex/blob/cfbdbdcc4a6308425c91e70d30fca332f1bdd530/codex-cli/scripts/build_npm_package.py), @openai/codex 0.180.0 ARM64 platform alias, npm SHA-512 integrity | Apache-2.0 and bundled component licenses |
| Freebuff Desktop | [Linux ARM64 Debian update feed](https://freebuff.com/api/desktop/updates/linux-arm64-deb/latest-linux-arm64.yml), [0.0.213](https://github.com/CodebuffAI/codebuff-community/releases/tag/freebuff-desktop-v0.0.213), package SHA-512 | Freebuff desktop and service terms and bundled component notices |
| Freebuff CLI | [Codebuff launcher](https://github.com/CodebuffAI/freebuff/blob/627c6f6e6c9dad2fdc6a5f99c0fd6c41ef10f73f/cli/release-core/launcher.js), freebuff 0.2.39 binaryChecksums for the Linux ARM64 archive from codebuff.com | MIT CLI, separate service terms |
| OpenCode | [OpenCode release build](https://github.com/anomalyco/opencode/blob/610e24a56c81e1058649df8135bb16c667e12ade/packages/cli/script/build.ts), @opencode/cli-linux-arm64 2.7.0, npm SHA-512 integrity | MIT and bundled component licenses |

Web shortcuts open the providers’ own sites. DeepSeek, Gemini, Grok and
Perplexity ship no client code in Luminux. Provider terms apply.

The Store and desktop launchers use the following [offline icons](app/src/main/assets/coding-icons)
to identify the corresponding applications. Trademarks belong to their
owners. No publisher endorsement is implied.

- [T3 Code](https://t3.codes/apple-touch-icon.png) and [Freebuff](https://freebuff.com/favicon/apple-touch-icon.png) use their website icons.
- [OpenCode](https://github.com/anomalyco/opencode/blob/v2.7.0/packages/desktop/apps/desktop/assets/icon-prod/linux/128.png) uses the upstream Linux icon from v2.7.0.
- [Claude Desktop](https://claude.com/apple-touch-icon.png) uses Anthropic’s Claude icon.
- [Antigravity](https://antigravity.google/assets/image/antigravity-logo.png) is a trademark of Google LLC.
- [ChatGPT, DeepSeek, Gemini, Grok and Perplexity](https://github.com/lobehub/lobe-icons/tree/c71762f85b4eb965f369de91a1063cd5cebbd623/packages/static-png/light)
  use the OpenAI, DeepSeek Color, Gemini Color, Grok and Perplexity Color icons
  from LobeHub, © 2023 LobeHub, [MIT](app/src/main/assets/coding-icons/LICENSE-LobeHub.txt).
- [Codex](https://cdn.jsdelivr.net/npm/@lobehub/icons-static-png@latest/dark/codex-color.png)
  and [Claude Code](https://cdn.jsdelivr.net/npm/@lobehub/icons-static-png@latest/light/claudecode-color.png)
  use LobeHub’s artwork, © 2023 LobeHub, [MIT](app/src/main/assets/coding-icons/LICENSE-LobeHub.txt).

T3 opens inside the Linux desktop. The Luminux Codex window uses
Debian's PyQt6 and invokes the separately installed CLI.

[Desktop packages](app/src/main/assets/coding_desktop.py) use SHA-256 from
the publisher's HTTPS index or release API, except Freebuff Desktop which
uses SHA-512 from its Debian update feed. Luminux does not independently
verify third-party APT signatures, import keys or add package sources.
The desktop account extracts verified data without executing npm lifecycle
scripts or Debian maintainer scripts from those publishers. The separate
Debian dependency transaction uses the guest's signed APT index. See
[the release resolvers](app/src/main/assets/coding_sources.py),
[T3 package handling](app/src/main/assets/coding_t3.py) and
[the update worker](app/src/main/assets/coding_tools.py).

### Private chroot command helper

[Bubblewrap 0.13.1](https://github.com/containers/bubblewrap/releases/tag/v0.13.1)
is LGPL-2.1-or-later. The [build script](ci/coding-bwrap.sh) verifies the
upstream source tarball against SHA-256
`0e85c8702248b8dd64144f594147553650cdd0e4c951690345faace79c217c4d`
and builds it on Debian 13 ARM64 with glibc, libcap and libselinux. The patch
defers reading overflow IDs until needed for a root mapping and restricts
the device list to the four standard nodes in the private guest. The binary
has no setuid bit. Only the managed chroot Codex command selects it on PATH.
The APK includes the license, notice, upstream source archive, patch and
rebuild scripts in `assets/licenses/bubblewrap`. The native sources artifact
also includes those files. The guest's packaged Bubblewrap remains in place.
