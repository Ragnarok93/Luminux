# Luminux
Luminux turns ARM64 Android phones into Linux workstations. Pick a Linux distribution, choose a runtime and manage sessions in one Android app.

## Android session alpha

Install a Linux base filesystem from the **Catalog** on an ARM64 Android device.
The terminal and desktop viewer are built in. Choose a desktop after
installing a system. Graphical sessions are experimental.

| ARM64 catalog system | LXQt | Xfce | KDE Plasma | Free space for desktop setup |
| --- | --- | --- | --- | --- |
| Alpine 3.24 | X11 or Wayland | Unavailable | Unavailable | 1 GiB |
| Debian 13 slim | X11 or Wayland | X11 | X11 | 2 GiB, 4 GiB for Plasma |
| Ubuntu 24.04 LTS | X11 | X11 | X11 | 2 GiB, 4 GiB for Plasma |

Both PRoot and native chroot can run these desktops. GPU acceleration is
optional. For Vulkan composition on Wayland, choose Alpine and LXQt.
Alpine Xfce is unavailable because the panel and terminal stalled during
image loading in the ARM64 PRoot test. The app leaves the image decoder's
sandbox settings intact.

The **CutefishOS compatibility preview** uses Debian 13 on Wayland and
requires Android 11 or later and 3 GiB free. The [nightly archive](https://download.cutefish.org/)
is experimental. The default uses Cutefish apps with an LXQt panel.
The optional native shell runs a [Cutefish compositor](https://github.com/cutefishos/cutefish-compositor/tree/1140e1204f21f9ba75d1221a5c87db1da2d8cf66)
built for ARM64 with a private Wayland output inside labwc.

1. Download the signed APK from the latest successful main build under
   [Actions](https://github.com/Ragnarok93/Luminux/actions/workflows/android.yml).
   Extract the APK from the alpha ZIP. Install it over your existing copy to keep your systems.
2. Choose **Add desktop**. Start with Alpine Linux for the smallest download,
   or choose Debian 13 slim or Ubuntu 24.04.5 LTS. These are separate base
   systems. The CutefishOS preview preset creates its own Debian 13 installation.
3. Select **PRoot** to run under the app identity without root. Choose **chroot**
   only if a root manager is already available. Choose a **Graphics driver**
   or keep **Android default**. Choose **Home** and the persistent cache
   limit for this system. Confirm the installation and
   keep the app open. chroot requests root for the preflight and filesystem
   entry, then drops privileges before running the guest shell.
4. Luminux checks the SHA-256 digest before extraction and tests the guest shell
   before committing a new installation. Select any installed system and tap
   **Run check** to repeat the test. To retry after a failure, dismiss the
   message and start the installation again.

### Try the CutefishOS compatibility preview

**Files and Favorites** are included in the APK. End your desktop session,
update Luminux in place and start Cutefish again. Files shows Home, Desktop,
Photos, Videos, Documents and Android above Trash. Photos opens your existing Pictures
folder. To pin another folder, open it and click **+** beside **Favorites**
or press **Ctrl+D**. You can also right-click a folder and choose **Add to
Favorites**. Right-click a shortcut and choose **Remove from Favorites**,
or press **Ctrl+Shift+D** in that folder. Removing a shortcut keeps the
folder and its files. Each installation saves its own list in Home.

**Android** opens the phone's shared **Internal storage** in Files. This is
a live folder. When enabled, all apps on that desktop can read, change and
delete shared files. Android's restrictions on private app data still apply.
To connect a Debian 13 Cutefish desktop in PRoot or chroot, do the following.

1. End the desktop session. In Luminux open the system's **Storage settings
   → Android files → Open All files access**. Grant Luminux access in Android.
2. Return to Luminux and turn on **Share with this desktop**. The Android
   permission applies to Luminux, while this switch belongs to one installation.
3. Launch with **Trust this Cutefish desktop** enabled. Choose
   **Files → Favorites → Android**. The desktop path is `/mnt/Android`.

To disconnect, end the session and turn off sharing. You can also revoke
the Android grant under **Review All files access**. The share is off by
default and is separate from the `~/Android` inbox for individual transfers.
Removing a pin only changes the sidebar. Use **Ctrl+D** in `/mnt/Android`
to pin it again. Package setup and terminal-only sessions do not get this bind.

**Upgrading from 0.7.107?** End the desktop session, install the APK over
Luminux, then start Cutefish. For an existing Windows Apps installation,
open **App Store → Updates → Check for updates → Update all** to add the
new desktop libraries and Wine Mono. There is no need to recreate drive C.

**Upgrading from 0.7.106?** Back up important files and end the session
before installing over the existing app. Leave the original drive connected.
The first native chroot launch converts an existing encrypted Home on the
drive. See [Home and storage settings](#home-and-storage-settings) for
space requirements and PRoot migration.

**Upgrading from 0.7.99 through 0.7.105?** Save your work, end the session, install the APK
over Luminux and restart the native Cutefish shell. The session loads its
compositor, Settings, Store and the browser, Reef and Windows launchers from the APK. Your installed Debian
packages and browser profile stay in place.

**Upgrading from 0.7.98 or earlier?** Save your work, end the session and
install the new APK over Luminux. On your existing Debian system, repeat
**Install Cutefish preview** once to rebuild the ARM64 catalog and update the
browser launcher. **Refresh packages** alone cannot update the launcher.
You can keep your Debian installation, home directory and installed ARM64
Chromium package.

1. For an isolated test, choose **Catalog → Desktop previews → CutefishOS**.
   Select PRoot or chroot and install the Debian base. An existing Debian 13
   installation can also use the preview, but installing it adds dependencies
   to that system.
2. On **Desktops**, select the system, then **Cutefish preview → Install
   Cutefish preview**. Luminux downloads the nightly apps from
   **download.cutefish.org** and the libraries and offline apps from Debian.
   Both **Include Reef for Mac apps** and **Include Windows Apps** start
   selected. Turn either off independently. Allow 6 GiB free with Windows
   Apps selected or 3 GiB without it, plus room for your programs and files.
   Setup builds a local catalog from the guest's APT package lists.
   Keep Luminux open and online. Setup runs under PRoot in both modes.
   It checks the signing key, repository metadata, architecture, package
   hashes and required libraries before switching the active bundle.
   Debian keeps its APT sources, login manager, OS identity and PulseAudio.
3. Choose **Start Cutefish preview**. Leave the LXQt panel selected for the
   compatibility session, or enable **Native Cutefish shell and dock**.
   Luminux remembers the choice for this system at launch. To recover from
   a failed shell launch, turn off the native shell switch and start again.
4. With the current Store on a catalog Debian installation, review **Trust
   this Cutefish desktop** before starting. **Trust and start** lets apps
   in this desktop request package changes including local `.deb` installs,
   downloads, media volume and
   window adjustments. Native chroot also allows KVM workers with access
   to your Linux Home, including credentials. Only grant this to software
   you trust. Any app running as your desktop user can make these requests.
   Turn the switch off to start without those services. The choice is saved
   separately for each installation and runtime. After updating, launch
   manually once to set up services for monitor auto-start.

#### Reef for Mac applications

New Cutefish setups select **Include Reef for Mac apps** by default. Setup
downloads the closed-source ARM64 runtime directly from Cutefish, together
with WebKit, Toolkit and Debian dependencies. Clear that option to skip it.
Existing Debian catalog installations can open **App Store → Cutefish →
Reef → Install** or search for Reef. Confirm once in Cutefish. The desktop
stays open. If the ARM64 Store is missing, rerun **Install Cutefish preview**.
Imported images can install Reef during setup. The live package worker and
automatic updates are restricted to catalog Debian systems.

Open a local **.dmg** in Files, or choose **Reef → Import ZIP or DMG**.
Reef imports one Apple silicon or Universal app into `~/Applications`
without mounting the image. Wait for the progress indicator to finish,
then review the selected app and click **Open**. Reopening the image
keeps your installed copy. Move it aside in Files to import a replacement.
You can also open an extracted `.app` in Files or use **Choose .app**.

Images must be readable by the guest's 7-Zip. The compressed archive and
expanded app are each limited to 2 GiB, with at most 50,000 files and
512 MiB of free space left after import. Internal framework links are
supported. Links outside the app and circular links are rejected.
Package installers, encrypted volumes and images with multiple top-level
apps require another distribution format. Session details records the
import or launch result without including filenames.
If Reef asks whether to open an unverified developer's app, choose
**Open** only if you trust its source. Mac apps can access your Linux
files. Intel-only apps cannot run in this
ARM64 guest. Consult [Cutefish compatibility](https://cutefish.org/reef/apps/)
for individual apps. Compatibility with specific frameworks can vary.

**Open** always tries the Mac app in Reef, even if you have a Linux
version installed. If a required macOS framework prevents LibreOffice
from starting, the compatibility dialog offers **Find Linux LibreOffice**.
The Apple silicon build of LibreOffice 26.8.4, for example, needs Kerberos,
which the tested Reef version could not load. The shortcut lists matching
Debian ARM64 apps in the App Store. You choose whether to install or open
one. Reef keeps the Mac app and never forwards your documents to Linux.
Closing the dialog or updating Reef leaves the next Mac launch unchanged.

The Store installs Debian’s ARM64 GTK 3 integration with LibreOffice so
it can open windows in the native Wayland shell. For older installations
that only have the X11 backend, choose **Add Wayland** next to Writer in
the App Store and confirm the plugin installation. On systems with a
process-only `/proc`, Cutefish launches Debian’s installed Office binary
directly and honors its first-run profile restart. No extra Android
processes or system files need to be exposed.

For **Audacity** on native Cutefish, save your work and end the desktop
session once after updating Luminux. Start it again and open the installed
editor from Launchpad or the Store. The session redirects Debian's X11
launcher to Wayland. For Debian 13's Audacity 3.7.3 it also keeps the
single-instance lock and port in the private session directory, so kernels
without System V IPC can open a project and forward subsequent file opens.
This leaves Debian's package and your preferences intact. Audio input and
playback depend on the device and the session audio service.

Cutefish [translates Metal to OpenGL](https://cutefish.org/blog/mac-apps-first-milestone/).
With **Try GPU acceleration** and **Use Zink for Cutefish and OpenGL**
enabled, Reef requests Zink over the verified Adreno or Xclipse Vulkan driver.
The chooser also offers software rendering, which is the fallback when
hardware Zink is unavailable. If a GPU launch fails you can retry in software.
**Session details** shows the requested route. An individual app still
needs testing, particularly for Metal or WebKit rendering.

On catalog installations, **Update Reef automatically** is on by default.
The active desktop checks managed Reef, WebKit and Toolkit at most daily,
including after a relaunch. This may use mobile data. Change the switch
in the system settings or Session details. **App Store → Updates → Check
for updates** checks Debian, Reef and Windows Apps. **Update all**
also updates Reef when automatic updates are off. Restart an updated
application to pick up the change.

#### Experimental Darling device test

Start a **Cutefish preview** desktop installed from Luminux’s Debian 13
catalog. End an older session first so the guest gets the new tools.
Use **chroot** first if available. For rootless testing, turn on
**Experimental PRoot for Darling** in the desktop launch settings. This
uses a separate PRoot build. Linux browsers may fail to start in this
mode. Turn the switch off and restart the desktop for ordinary PRoot.
The default PRoot, terminal and package installer stay on the established
build.

In **Reef**, select an installed app and choose **Frameworks** to read its
direct ARM64 dependencies without executing it. The report distinguishes
required and weak imports. Indirect and dynamically loaded dependencies
can still keep an app from working.

1. Open **Reef → Set up Darling**. Confirm the download in Cutefish.
   The two [upstream archives](https://downloads.darlinghq.org/#/nightly/)
   total 355 MB. Keep 6 GiB free on internal storage for staging, setup and
   first launch. Use internal Home for the first test. If setup is interrupted,
   reopen the same installation and retry. Imported root filesystems do not
   receive this download option.
2. Select **Test Darling** before opening an application. The test runs a
   small Luminux ARM64 Mach-O program twice. Both launches must return 37
   and the test session must stop cleanly. A first launch creates a writable
   copy of the image and can take several minutes. Check **Session details**
   for the test result. If a session is already running, close your work,
   end the desktop and restart it before retesting.
3. After a pass, select **Darling (experimental)** in the runtime menu.
   Import a trusted ZIP or DMG, select its app and choose **Open**. The
   existing Reef installation remains the default when both are present.
   Files uses Reef when installed. With only Darling installed, Files asks
   for confirmation before opening an app. No automatic retry with another
   runtime occurs. Reef graphics options only affect Reef.
4. For a useful comparison, open the same app in both runtimes, edit a throwaway
   document, save, close and reopen it. Report the Android build, runtime,
   Home location, Mac app version, failing step and exact message. A successful
   test program does not establish GUI, Metal or application compatibility.

The experimental Cutefish PRoot session uses the Android app’s own
unprivileged UID for local Darling messages. The session overlays a temporary
account file. The original Linux accounts and package installation identity
remain unchanged. If the UID is already in use, the desktop keeps its
usual simulated account and Darling explains the mismatch before download.
PRoot does not request root. Chroot uses its existing Android root grant.

Each installation has its own runtime at `~/.local/opt/luminux-darling` and
writable state in `~/.luminux-darwin`. The Android download cache can reuse
verified archives between installations. Clearing the cache keeps installed
runtimes intact. No extra root grant, system-wide install or kernel module
is required. Darling and Mac apps run as the desktop user and can read and
change that user’s Linux files.

The first test build pins the December 29, 2026 nightly. [Upstream retains
nightlies for seven days](https://docs.darlinghq.org/build-instructions.html#install-a-nightly-build).
Once it expires, a fresh install without a verified cached copy requires a
Luminux update. This is a limited test distribution. It does not switch to
an unverified nightly. The APK includes the Luminux test program and helper
scripts. It does not include Darling.

#### Desktop and device settings

After updating from 0.7.112, end the old desktop session and launch it
again. The APK supplies the current Files, Settings and native shell.
If an older installation reports a missing file operations service, run
**Install Cutefish preview** once on that installation to refresh the bundle.

In **Settings → Wallpaper**, click **Add wallpaper → Choose file** to open
the Linux Photos folder, or **Choose folder** to add an album. Pick a
thumbnail to apply it. Cutefish keeps its own wallpaper library in the
guest Home. In Files, right-click a supported picture and select **Set as
Wallpaper** to switch back from a solid color. Both the native shell and
the LXQt panel use this installation's appearance preferences. To use a
photo from Android, transfer it to the guest first.

On the native desktop, right-click the background for the Files menu.
**Ctrl+Alt+D** shows the desktop and restores the windows when pressed
again. **Ctrl+Alt+E** opens Files and **Ctrl+Alt+T** opens Terminal.
These shortcuts apply when Android passes the keys through to Linux.
If the kernel cannot pass the private Wayland connection, Files still
serves file dialogs and the dock, but the desktop icon layer is unavailable.

Drag a resizable window to a corner to fill that quarter of the workspace.
Use the middle of a side for a half, or pause at the top center to maximize.
The menu bar keeps its space. If a window is too tall for a quarter,
Cutefish offers the corresponding half when it fits.

In **Settings → Dock**, **Smart Hide** gives maximized windows and
windows snapped along the dock's edge the space occupied by the dock.
A bottom dock yields to either half or either bottom corner. A side
dock yields to the half and corners on its side. Visible tiles resize
together when the dock's space is reclaimed or reserved again.
**Always Hide** keeps that space available even with no snapped windows.
Move the pointer to the edge to reveal the dock over the windows without
resizing them.

The default corner shortcuts use **Super+Alt** with the top-row number keys.
Use **7** and **9** for top left and top right, or **1** and **3** for
bottom left and bottom right. Repeat the same shortcut to restore the
window. Change these bindings under **Settings → Shortcuts**.

**Window controls.** After upgrading, end the old desktop session and
start native Cutefish again. Supported apps get Cutefish’s Close, Minimize
and Maximize buttons automatically. This works for existing and newly
installed apps, including local Debian packages. Reinstalling the app is
unnecessary. The controls switch to Restore when maximized.

Apps with tools built into the title bar can keep that row. For standard
GTK headers, Luminux uses the same button artwork as Cutefish. Reopen
these apps after changing the desktop’s appearance. Explicit app settings,
custom GTK 4 stylesheets and apps that draw their own controls can keep a
different design. See [window controls and exceptions](MENUS.md#window-controls).

**Settings → Sound** controls desktop mute, output volume and balance.
Android chooses the output device and sets the overall media volume.
**Settings → Display** reports the Linux workspace and, in the native
shell, its renderer and refresh target. Change the workspace in Luminux.

In the native shell, the top-left Luminux menu opens **About**, **Settings**,
**App Store** and **Default Apps**. About describes the Linux guest.
Settings opens to **Appearance**. With the LXQt panel, search for
**App Store** or **Settings** under **Applications**.

#### System Monitor

End the old Cutefish session and start a new one after updating Luminux.
The native shell and compatibility panel use the System Monitor in the
APK, including on existing Debian installations. No reinstall is needed.

- **Network** shows the Android device's download and upload rates. If
  Android restricts device counters, the chart identifies the Luminux UID
  (all sessions under this app) or the readable network interfaces. The
  totals use one source at a time. The first reading sets the baseline.
- **Disk** uses whole-device I/O, excluding partitions, encryption layers
  and RAM disks. When the kernel hides block counters, the chart identifies
  I/O from visible processes instead. Storage reads can stay at zero for
  cached files. The Processes tab keeps each app's own storage accounting.
- **GPU** shows the Android GPU model and any readable utilization, clock,
  temperature and shared memory counters. Luminux looks for available counters
  across Adreno, Mali, Immortalis, Xclipse, PowerVR and other GPU drivers.
  The Linux Vulkan driver selection does not control this search. Use graphics
  diagnostics to check which renderer a Linux application actually uses.
- On the GPU page, **Android device** means device-wide counters. If Android
  hides utilization, **Visible GPU clients** shows the busiest engine measured
  for accessible Linux clients on the session's DRM render node. Other Android
  apps may be outside this view. Clock, temperature and shared memory remain
  device measurements. If neither source can measure load, the monitor shows
  other available readings and leaves usage unavailable. Idle can read 0%.

Android reads traffic and GPU counters on demand. PRoot uses the app's existing
permissions. Chroot can also read a small set of read-only counters through its
private device directory. Neither mode needs a host sysfs tree. Availability
depends on the kernel and Android permissions. To check a phone, start a
download, write a file and run **Show Vulkan cube** while watching the three
pages. Compare idle and active readings separately in chroot and PRoot.

#### Default apps and file types

After updating Luminux, end the previous session and start Cutefish again.
Open **Settings → General → Default Apps** or choose **Default Apps** in
the native shell menu. Set a web browser, email client or terminal and
choose preferred apps for individual document, image, music and video
formats. **Choose by file type…** lets you search for additional formats
by extension, name or application. Select **Ask first** to clear a choice.
The native **Ctrl+Alt+T** shortcut follows your terminal preference.

The first time you open an unassigned document from Files, the desktop
or the session’s `xdg-open`, choose a compatible installed application.
**Open once** leaves your settings alone. **Always open** saves the choice
for that file type. If you remove that application, the chooser returns.
A selection of several files asks once for each unassigned type. Right-click
a file and choose **Open With → Other** to try another app. Files also
offers **Extract Here** for supported archives. Launch confirmations and
special handling for programs, Windows installers and Mac apps still apply.

The browser setting covers HTTP, HTTPS and HTML and is shared with the AI
page of the App Store. Luminux uses the explicit desktop choices saved in
`~/.config/mimeapps.list`. Each installation keeps its own Linux preferences.
Apps using embedded viewers or their own opening rules can behave differently.

Open **Settings → Dock & Desktop** in the native shell. Its position, size, visibility,
magnification and appearance controls talk to the running compositor over the
private session bus. The LXQt panel has its own controls. The native shell
also exposes the menu bar, Launchpad, notifications, keyboard and on-screen
indicators. Cutefish Settings also shows phone controls and status. Use the
Store's Updates page for installed Linux software.

The native Cutefish menu bar shows the **phone battery** beside Control
Center. Click it for the charge and charging state, or right-click to toggle
the percentage. To restore a hidden indicator, use **Settings → Menu Bar →
Battery**. End a previous session and restart Cutefish after updating the APK.

On Android 12 or later, open **Session details → Device controls →
More device options → Lapdock battery** in Luminux. **Automatic**
shows a second labeled reading for a recognized lapdock when Android reports
its charge. For a generic USB name, compare the level against the lapdock's
own display, select that source and save. **Phone only** hides the second
reading. The choice is stored per installation. Disconnecting the source
removes its reading.

A USB-C connection can provide video, power, keyboard and trackpad input
without a battery report. If Android shows no level for the lapdock, use
its built-in indicator. Luminux never estimates its level from phone charging.
Only percentages and charging states go into the session. This feature
requires no root access or USB permission.

**Lock desktop** in Luminux Session details asks for
confirmation. It hides the desktop on the phone and the connected display.
Choose **Unlock desktop** and enter your Android PIN, pattern or password in
the system prompt. Canceling keeps the desktop locked. Set up a secure Android
screen lock first. The passwordless guest cannot authenticate a Linux lock
screen, so the nested shell no longer starts one on idle. Android's own
screen lock and timeout still apply. The desktop lock protects only the
Luminux view. It does not encrypt the running guest or lock other apps.

#### Device settings

Cutefish Settings and Control Center stay inside the desktop. Network,
Bluetooth and power pages show phone status while the desktop is visible.
On a trusted desktop, **Display** and **Sound** also adjust the session
brightness, screen wake and media volume. Revoke access to those controls
in Session details. A monitor may have independent brightness controls.

To change phone settings, tap **Quick settings** on the phone or use
**Back** or **Ctrl+M**, then choose **GPU → Device controls**. Wi-Fi and Bluetooth
pairing are available here. **More device options** includes VPN, desktop
audio and display, input and phone settings. Device names and passwords
stay on the phone. Permission prompts only appear when you choose these
actions yourself from Luminux.

* Wi-Fi scanning requires precise location and Location enabled. Bluetooth
  discovery may require Nearby devices or location permission. Connecting
  an IKEv2 VPN can replace an active VPN.
* Phone-wide rotation, brightness, timeout, touch feedback, sounds and
  clock format require **Modify system settings** access. Changes persist
  after exit.
* Direct radio and Battery Saver switches need chroot and a separate root
  approval. Disabling a radio can disconnect your keyboard or network.
  Pointer controls depend on Android version, permissions and device.

Clock alarms and Calendar reminders run only while this desktop is active.
Alarm audio still needs a device check. Save your work before confirming
**Log Out**, which closes the apps in this desktop and ends the Linux session.

#### App Store

The Store lists Debian packages built for ARM64. APT can also install
architecture-independent dependencies such as fonts and shared data.
The main Debian catalog excludes x86-only packages. For x86-64 Linux apps,
see [Linux workspace](#linux-workspace). Windows Apps has its own FEX
integration for x86 and x64 Windows programs.

- **Discover** shows popular Debian apps such as Firefox ESR, LibreOffice
  Writer, Krita and VLC when available. Browse by category or type at least
  two characters into **Apps or packages** to search the wider catalog by
  package name or description. Select a result to see its source, package
  name, version and download size before dependencies.
- **Cutefish** includes Windows Apps, Reef, Files, Terminal, Text Editor,
  Calculator, Clock, Calendar, System Monitor, Preview and Video Player.
- **ArtCraft** offers ten native Linux ARM64 apps. Search for an app or
  its Adobe counterpart, such as Photoshop, Illustrator or Premiere Pro.
- **Offline** lets you install and open FeatherPad, Qalculate!, Qps and
  puzzle games without a connection or a desktop restart. **Remove** asks
  for confirmation and keeps documents and preferences.
- **Installed** shows bundled apps, installed offline apps and installed
  Debian picks, plus other installed Debian apps with desktop launchers.
  Search for installed command-line packages by name.

**Install while you work.** In a Debian 13 installation from the Luminux
catalog, start with **Trust this Cutefish desktop** enabled. Choose **Install**
and confirm the package in the Store window on the active display.
Cutefish stays open while Luminux refreshes Debian's package lists, installs
the ARM64 version and its dependencies, and updates the catalog. Choose
**Open** when the app is ready. Some packages require a terminal, X11 or
additional services. Use APT for removal or for imported systems.

**Local Debian packages.** After installing this APK, restart the Cutefish
session. Open a local `.deb` in Files or choose **App Store → Open .deb…**.
The Store is the default in Cutefish on Debian 13 and respects an existing
file association. Use **Open With** for a one-time choice. Enable **Trust
this Cutefish desktop** only on a guest you trust. Review the package name,
version, architecture and file size before choosing **Install** or **Update**.
The SHA-256 under **Show Details** identifies the file. It cannot authenticate
the publisher. Package scripts can change your guest, repositories and files.

The installer accepts regular ARM64 and architecture-independent (`all`)
packages up to 2 GiB. Leave room for two temporary copies and unpacked files.
Self-contained packages can install offline. Dependencies may require a
network connection. APT preserves holds and refuses downgrades and removals.
**Installed** tracks the package through dpkg. To update a standalone package,
open a newer file or use an enabled repository that provides the package.
The Store does not infer a repository from a local file.

**App Store → Updates** shows available updates from the last package lists.
Choose **Check for updates** to refresh them online, then **Update all** to
review and confirm the available upgrades. Held packages and local configuration
files are preserved. Upgrades that need package removals are skipped. Reopen
an updated app to use its new version. The private Cutefish preview bundle
and offline apps are separate from Debian updates.

**Automatic Debian updates** is off by default for each installation. Turn it on and
confirm once to update immediately and then daily while Cutefish runs.
If the desktop is closed when a check is due, Luminux checks on the next
launch. Updates can use mobile data. You can turn them off in **Updates**.

Store requests run in the background under PRoot, including on a native
chroot desktop. Your desktop keeps its selected runtime. Let the current
package operation finish before closing Luminux. Browsing and search still
work offline after setup.

Offline apps stay in `~/.local/share/luminux-store` with launchers in
`~/.local/share/applications`
by default. The store checks both against the installation receipt before
opening or removing a local copy. To update an offline app, repeat
**Install Cutefish preview**, then remove and reinstall the app in the store.

The Cutefish terminal runs as the desktop user. The managed image does
not require `sudo`. Native chroot also sets `no_new_privs`, so installing a
setuid program cannot elevate this session. Use the Store for packages.
Even a successful Debian install can leave an app unable to start. Both
desktop runtimes share Android's kernel. A package may need systemd as
PID 1, a kernel module, unprivileged user namespaces or a working device
driver. Check the app's error before choosing a different runtime.

#### REAPER for Linux ARM64

After updating Luminux, end the desktop session and reopen your trusted
Debian 13 Cutefish desktop. In **App Store**, search for **REAPER**, select
**Install**, then **Open**. The Store downloads the official ARM64 archive
from [Cockos](https://www.reaper.fm/download.php?hashes=1) and compares it
with the publisher’s SHA-256. REAPER is proprietary. Cockos offers a
60-day evaluation and sells licenses separately.

New profiles open with the **ReaPertino Dark 13 workspace**. The Store
downloads the [full Linux release](https://github.com/mtunix/reapertino/releases/tag/v1.0.7)
(32 MiB) and verifies its pinned SHA-256 before running the Python installer
as your desktop user. It adds the top transport, inspector, track icons,
toolbars, context menus, Linux window colors and Lua panels. Keyboard and
mouse bindings and the audio device stay yours. The inspector can be
toggled with its button in the top bar. Maximize REAPER for the most room.
The colored tracks, regions and meters in example screenshots belong to
the open project. Your first project starts empty.

If you already have a REAPER profile, close REAPER and open its installed
details in **App Store**. Choose **Apply ReaPertino Dark 13** and confirm.
To undo the workspace changes, close REAPER and choose **Restore previous
layout** in the same place. Both actions download the verified installer.
Keep the `ReaPertino-Backups` folder in your REAPER profile for undo.
Changing only the color theme leaves the panels and toolbars installed.
REAPER updates and reinstalls preserve existing profiles.

On **Updates**, choose **Check** to look for a release or **Update** to
install one. **Automatic updates** is on by default. At desktop startup
Luminux checks installed copies at most once per day after a successful check.
It stages each release privately and switches the active version only when
REAPER is closed. If an update fails, keep using the installed copy and
retry after closing the app. Removing REAPER leaves your projects, license,
preferences and third-party extensions in place.

New profiles use PulseAudio with two outputs at 48 kHz. If you configured
REAPER previously, select **PulseAudio** in **Preferences → Audio → Device**
to play through Luminux. Desktop audio supports playback only. For a USB-C
headset, DAC or dock, open **Session details → More device options →
Desktop audio output** while playing a project.
Select the connected audio device or leave **Android default** selected.
The route message shows whether playback advances on USB audio, HDMI or
another output. Check left and right on the physical device and again after
reconnecting. Android may override the selected device.

The [menu extension](ci/cutefish-reaper.cpp) loads through REAPER’s
UserPlugins mechanism. If you disable menu integration in Settings,
restart REAPER to use the original menu bar. For details see
[application menus](MENUS.md) and [licensing](THIRD_PARTY.md).

#### ArtCraft creative apps

After updating the APK, end the current desktop session and reopen Cutefish.
Use a catalog Debian 13 installation with **Trust this Cutefish desktop** enabled.
In **App Store → ArtCraft**, choose an app, review its version and download
size, then select **Install**. Allow 2 GiB of free storage for each install.
The apps are downloaded individually. You can use either chroot or PRoot
without setting up KVM, Wine or a web browser.

| Task | Apps |
| --- | --- |
| Photos and illustration | PhotoCraft, LightCraft, VectorCraft |
| Video, effects and animation | FilmCraft, EffectCraft, AniCraft |
| Publishing and PDFs | DesignCraft, PdfCraft |
| 3D textures and materials | TextureCraft, MaterialCraft |

Luminux uses the APK's verified release as a baseline. A newer stable
ARM64 package can come from the signed ArtCraft index. Luminux verifies
the version, architecture, size and SHA-256 before installation. APT
installs the publisher's package and Debian dependencies.
Choose **Open** or use the app's own launcher. APT can remove the package
by its lowercase name. **Check for updates** and **Update all** use
[ArtCraft's signed ARM64 APT repository](https://getartcraft.com/linux)
for installed apps. The Store checks this source separately and limits
it to the ten suite members. If a package or user has already registered
the source, ordinary APT handles it and any disabled entry stays disabled.
Local imports rely on configured repositories or a newer file. If the
initial download fails verification, check for a newer Luminux build and retry.

After updating Luminux, end the old session and start Cutefish again. The
session adapts installed desktop commands at startup and after package
changes. Keep your current ArtCraft installations. New Store installs include
Zenity. For older installations, open an installed app's details under
**App Store → ArtCraft** and choose **Install GTK dialogs for all ArtCraft apps**
once if offered.

### Application menus in native Cutefish

Start a new desktop session after installing a Luminux update. **Settings →
Menu Bar → App Integration** lets you search installed apps, inspect menu
compatibility, turn automatic integration off for an app or reapply it to
the installed set. You can also open an installed app’s details in the Store.
Reopen the app after changing a setting. **Restore original menus** clears
per-app choices and switches automatic adaptation off. It leaves native
Cutefish menus, package files, documents and app preferences alone.

A GTK 3 app can move a standard menu bar into the desktop after Cutefish
checks its menu tree and actions. Qt 5 and Qt 6 applications can use a
window-specific DBusMenu. TEA, FeatherPad, Geany and LibreOffice Writer
and Calc have passed desktop menu command tests in both Debian ARM64
runtimes. Toolbars, document tabs and custom controls
stay in the app. Menus drawn inside a canvas require app-specific support.
The official ArtCraft packages draw their menus in Rust. In a trusted
Debian 13 desktop, Luminux looks for an unofficial editor with Cutefish
menus that matches the installed executable. It downloads only the
editors you have installed and allowed. This may take some time and extra
storage on the first session after an upgrade.

1. Save work, end the old desktop session and start native Cutefish.
2. Check **App Store → ArtCraft → [app] → Global menus** for the
   transfer status. You can keep using the original app during a download.
3. Once ready, close the app and open it again from the Store or desktop.
   A file already open in another process stays in that process.

An unavailable or unverified build leaves the publisher interface intact.
After reconnecting, use **Settings → Menu Bar → App Integration → Reapply**
to refresh immediately. Disable integration for an app and reopen it to
go back to the publisher build. No reinstall, data reset or new Android
privileges are required. See the [compatibility matrix](MENUS.md) and
[editor build and update policy](ci/artcraft-menus.md).

#### ArtCraft graphics and dialogs

File requests using the desktop portal open Cutefish Files. GTK helpers
handle supported fallback dialogs.

The launcher uses the guest's verified graphics path. An early graphics failure
before the window appears can trigger one retry on the same GPU when launching
without a document. This releases the launcher's backend preference and
uses stricter synchronization for Zink. If you chose **Keep Using CPU** in PhotoCraft, turn on **Use Graphics
Processor** under **Edit → Preferences → Performance**. Restart PhotoCraft and
check **Image compositor** in **Help → System Info**.
The launch route in Luminux session details describes the requested
backend. Only the editor can confirm which renderer it actually used. For
startup failures, copy the test results before launching another editor.

In **FilmCraft**, the window and video preview can use different renderers.
The launcher can request Vulkan for ordinary starts using the default profile.
An explicit graphics selection is preserved. If the editor offers a reset
after a failed start, save your work and use that control to retry the default
on the next launch. A preview fallback during editing leaves the project open.
For recognized FilmCraft 0.21.1 warnings, **Session details** shows the last
CPU preview fallback in this session. Luminux records a reason code without
copying the editor log or document names.

These independent apps are still in development. Test a copy of your files
before relying on format compatibility. GPU performance and Wayland startup
on Android require device testing.

#### AI apps and coding tools

Update Luminux in place, end the previous desktop session and start Cutefish
again. On a Debian 13 system with the ARM64 Store, open **App Store → AI**.
The standard desktop shortcut and the `luminux-store` command use the Store
from the current APK. Custom shortcuts are preserved. If an old shortcut
opens a Store without **AI**, use the standard launcher. If Luminux
reports an outdated catalog at startup, run **Install Cutefish preview**
again on the same installation to refresh it.

After an APK update, end the current Cutefish session and reopen it to load
the new launchers. **App Store → AI** brings web apps, coding workspaces and
terminal tools together. Existing packages and update preferences carry over.

Choose **Open** to launch a web app in a dedicated Firefox ESR window.
**Add shortcut** adds its own icon to the Cutefish launcher. If Firefox ESR
is missing, choose **Install Firefox ESR** in AI. An existing Debian
installation works directly. These apps require no compatibility image.

#### Sign in from Cutefish

Each web app and T3 Code has a separate persistent Firefox ESR profile under
`~/.local/share/luminux-webapps/`. Sign in once in each app. Firefox keeps
cookies and site storage across launches and desktop restarts, subject to
the provider’s expiration and sign-out rules. No credentials are copied
from Android, another browser or a desktop client. Removing a shortcut or
updating a package preserves the profile. Use the app’s sign-out control
before removing a shortcut if you want to end that session.

**Settings → General → Default Apps** and **AI → Browser…** still control
ordinary links and external sign-ins in Cutefish. If the kernel blocks a
Chromium default, the launcher uses an installed Firefox ESR for these
links. Phone browser preferences are ignored. In OpenCode, choose a
provider, click **Open browser**, finish signing in and return to the app.

Codex opens locally by default. Commands in that chat depend on host
sandbox support. If isolation requires a different kernel, use **Open with
compatibility** in the installed app’s details. Browser sign-in for that
instance runs inside the optional guest.

In Codex, select **Sign in** and choose a browser or a device code. For a
device code, choose **Open device page** and enter the code shown in Codex.
Your account or workspace must allow device-code sign-in. The browser opens
the device page without receiving your code automatically. Keep the code private.

Keep Codex open while you sign in. Its
[app server](https://developers.openai.com/codex/app-server/) owns the
credentials and reports the result to the chat window. **Signed in to Codex**
appears when the server confirms that specific attempt. **Stop** cancels it.
If the attempt expires or your provider rejects the request, start a new
attempt using the other sign-in method. Web chat and CLI accounts can
require separate sign-ins.

The compatibility browser can return a supported OpenAI, Claude, Google or
GitHub authorization response once to the original local listener. It checks
the provider, state, PKCE challenge and callback address. For Codex it can
also signal completion at the same local listener’s fixed `/success` path.
Other providers may require a native Linux browser or a device code. Keep
login links and callback addresses out of chat, screenshots and issue reports.

#### Direct FEX in Cutefish (experimental)

For a trusted standalone x86-64 Linux executable, first try **App Store →
AI → App compatibility… → Advanced Linux workspace… → Set up direct FEX**
on a 4 KiB-page ARM64 Debian chroot. The Cutefish terminal downloads and verifies the pinned FEX build,
extracts a private set of signed Debian amd64 libraries and runs Debian's
`hello`. Allow at least 256 MiB for setup. Choose **Run x86-64 file…** for
an executable with the execute permission. No guest image is needed.
The program runs with your desktop account's full file and network access.

This path translates the program in the chroot. It leaves Android's binary
handlers and the desktop's package database unchanged. Programs that start
other x86 binaries or need additional libraries, kernel features or a package
manager should use the full workspace. ARM64 programs still run directly.

#### App compatibility and shared Home (experimental)

On the catalog Debian 13 ARM64 chroot, restart Cutefish after updating
the APK. Use **App Store → AI → App compatibility… → Install** or
**Rebuild** for an older image. Keep 5 GiB of internal space free. This
replaces the boot image and preserves Home and the workspace disk. An APK
update alone cannot update the Linux kernel or tools inside an older image.

For installed ARM64 desktop packages or Codex that cannot use the phone’s
kernel namespaces, open the app’s details and choose **Open with compatibility**.
Only this explicit choice starts the guest for these apps. The first launch
asks in Cutefish for permission
to share Home with that image. Only approve trusted software. **Apps can
read and change all of Home**, including private keys, startup files and
credentials. Avoid opening one database in both systems at the same time.

The chroot helper opens the KVM device before dropping privileges.
QEMU runs as the installation user. Its ARM CPU probe uses a duplicate
of the approved descriptor. The desktop never receives a device node.
The device must support KVM API 12 and allow the worker to use it.
Luminux leaves Android permissions and SELinux unchanged.

CPU count follows the worker's allowed CPUs and KVM limits. Memory starts
within a budget based on available physical RAM, with headroom for other
apps. Guest memory can shrink and recover within this ceiling using the
virtio balloon. Where permitted, sustained CPU contention narrows the
vCPU scheduling set until the pressure subsides. Resource monitoring uses
a private descriptor pair. No management socket is published.

##### Advanced Linux workspace

1. In **App compatibility…**, choose **Advanced Linux workspace…** only
   for a full Debian system, disk backups or x86 support. Keep another
   4 GiB free for first boot. Choose **Apps dashboard only** or add an
   installed ARM64 tool. Select **Start**.
2. Wait for Debian to install the staged packages on a private 12 GiB ext4
   disk. It allocates blocks on demand and can return discarded blocks.
   Low space slows writes to the disk. Its logical capacity stays fixed.
   Leave Luminux open through first boot.
   Use **Apps** to reopen the dashboard and **Terminal** for a guest shell.
3. Select a source and choose **Set up**. This downloads extra software
   on demand. Choose **Install** or **Pull image**, then **List installed**,
   **Run** or **Remove**. Use **Update guest** for Debian packages on the disk.
   Manage Flathub, Snap and container content separately.

| Source | Example | Scope and requirements |
| --- | --- | --- |
| Flatpak | `org.gnome.Calculator` | Sets up Flathub for the guest user. Requires working Bubblewrap and desktop portals, and an ARM64 build. |
| Snap | `hello-world` | Stable applications only. Setup checks snapd and strict confinement. Classic and developer mode are excluded. |
| Podman | `docker.io/library/debian:trixie-slim` | Rootless containers with subordinate UID and GID mappings. |
| Docker | `docker.io/library/alpine:latest` | Enables the daemon and adds the guest user to the docker group. **Any program running as that user can then gain guest root.** Restart the workspace after setup. |
| FEX | `hello` | Select a Debian amd64 package. Enter its executable name for **Run** if different. Libraries have no launcher. |

Only trust sources, images and programs you have reviewed. The dashboard
uses a restricted passwordless sudo command inside the guest. Other code
running as the same user can request those operations too. Container **Run**
uses a previously pulled image, omits Home mounts and removes the container
on exit. Save important data before closing it. Private network destinations
are restricted in the guest. Check container networking separately.

**FEX** registers an x86-64 ELF interpreter with the 4 KiB-page ARM64 guest
kernel through `binfmt_misc`. Debian multiarch supplies amd64 libraries in
the same filesystem as ARM64 packages. Setup tests the amd64 loader as an
unprivileged user. Compatible programs can then launch directly in the
guest. Android and the outer desktop keep their own executable handling.
Translation adds overhead. Package conflicts, unsupported instructions,
drivers and kernel requirements can still prevent launch. The dashboard
accepts individual Debian package names and excludes i386 and local .deb files.

**Graphics.** Luminux checks the selected DRM render node, the GL
renderer and QEMU's VirGL device before enabling acceleration. Check the
renderer at the bottom of **Apps** for the advanced workspace. Software
rendering remains available. Waypipe opens individual app windows after a
successful Wayland compositor check. These windows may use the Cutefish
clipboard. X11 apps use a private 1280 × 720 display. The advanced workspace
retains a viewer with terminal and benchmark controls.

**Transfer.** Save work and choose **Stop session** before **Export** or
**Restore**. Export writes a verified `.ext4.gz` disk archive in Home.
It may contain credentials. Keep it private and back up Home separately.
Restore only your own trusted archive. The old disk stays in internal
storage, so allow room for both copies. Verification checks the copy and
cannot establish who created it.

##### Opening apps and signing in

The temporary guest can run Chromium, Codex and installed desktop packages
for ChatGPT, Claude, Freebuff and Antigravity. It can load one managed
application snapshot at a time alongside browser windows. Close those windows
before opening a different snapshot. Closing the last app releases the
temporary guest after a short delay. Files in Home persist. Cookies and guest
files outside Home are temporary. Sign-in returns have a short lifetime and
must match the request. Web shortcuts and T3 stay entirely in Cutefish.
For X11 fallback, the app occupies one Cutefish window without workspace
controls. **Open Chromium** is available for a standalone browser.

##### Shared storage and device checks

The guest gets a virtio-9p share of the open Home directory. Both sides use
the same numeric user and the same files. If the share fails, the guest
stops. There is no fallback to an empty Home. To move your files, save work,
choose **Stop session**, end Cutefish and use **Storage settings → Move Home**.
An external Home uses one encrypted `.lxhdb` volume mounted once by Cutefish.
The VM follows the active volume on the next launch. The read-only Debian
guest image and the download cache remain internal. Neither system opens
the encrypted backing document as a second writable disk.

Keep external storage connected until shutdown finishes. The
[ARM64 workflow](.github/workflows/kvm.yml) uses software emulation for
CI. Verify the following on a rooted phone before relying on the workspace.

- Record phone, Android and app versions, KVM access, CPU and RAM budget,
  renderer and Home location. Test denial, startup, input, sign-in, clean
  shutdown and relaunch. Check a disposable Home file in both directions.
- Try **Benchmark** after first boot and again after restart. It reports
  startup time and compares median compression and small-file times in
  Cutefish and the VM. Higher times mean slower completion. Home uses 9p
  in the guest and `/tmp` uses separate filesystems. Measure graphics,
  translated apps, heat and memory pressure separately.
- Check each enabled service with a real app, including after restart.
  Test Wayland and X11, software fallback, disk export and restore, and
  recovery with low storage. Keep credentials and login links out of logs.

If KVM is unavailable, select a compatible Linux browser in
**Browser…**. The phone has no software CPU emulation fallback for this VM.

#### Install a desktop package

For a desktop package, choose **Install** and review the publisher and
dependencies in Cutefish. The first installation may also install Git,
ripgrep, Bubblewrap and desktop libraries from Debian. Keep the Store open
through that step. For an imported system, install the dependencies with
its package manager.

| Tool | How it opens |
| --- | --- |
| ChatGPT, Claude, Antigravity and Freebuff | **Open** uses Firefox ESR. App details also offer optional ARM64 desktop packages and separate package controls. |
| DeepSeek, Gemini, Grok and Perplexity | Each opens in its own Firefox ESR window. Shortcuts have no Linux package to update. |
| T3 Code | The standalone ARM64 server supplies the workspace. A previously installed desktop package can supply the bundled server when the standalone server is absent. Both use the same Firefox profile and icon. |
| OpenAI Codex | The Cutefish chat window uses the installed Codex CLI. **Sign in** offers browser and device-code options. Choose a Git project and press Ctrl+Enter to send a message. Edit permission applies to one message. |
| OpenCode Desktop | Graphical OpenCode client. The terminal package has its own installation and updates. |
| Antigravity CLI, Claude Code and OpenCode | **Open** uses an installed companion or T3 workspace when available. **Terminal** runs the selected agent directly. |
| Freebuff CLI | Opens in Terminal. It has its own installation and updates. |

The native Cutefish menu uses the white Luminux L and star with the original
rounded highlight. The desktop clients and terminal tools have independent
receipts. Installing the APK alone does not download third-party clients.
If an Electron app cannot start, its recovery dialog offers the web
destination or an installed agent in T3 or Terminal when available.
The Antigravity web option opens [Google’s cloud workspace](https://antigravity.google.com/).

For T3, install at least one coding agent from **AI**, then open T3 and
select it under **Settings → Providers**. Check that new threads use
**Supervised** permissions before opening a project. Agents can read and
change Linux files and use external services. Account requirements, data
handling and charges depend on the provider. Luminux never asks for an
API key or stores the provider’s password.

Open an installed tool from the Store or its desktop shortcut. In a Cutefish
terminal you can also enter a project directory and run `codex`, `claude`,
`freebuff`, `opencode`, `agy` or `t3`. If both T3 packages are installed, the
`t3` command uses the standalone server. The T3 launcher starts a loopback server
and passes Firefox a private local redirect page. The pairing token stays
out of command arguments. Closing the last T3 Firefox window stops that
server. Only a delayed startup or failure shows server controls. Keep
pairing links private. If the older bundled server fails, open T3 Code’s details in AI and
choose **Install standalone server**.

**Compatibility.** Try native chroot first on a rooted phone. PRoot uses the
same ARM64 executables. Linux namespace support depends on the Android kernel
and runtime. Opening Codex in Terminal tests a restricted command before
the interactive session. Sign-in alone does not establish that commands can
run. If a sandbox check fails, keep the protections enabled and try a supported
runtime. On the ARM64 test runner the PRoot command probe timed out with
both the system and the bundled Bubblewrap. Use chroot for local Codex
commands when that happens. Avoid temporary unsandboxed browser profiles
for sign-in.

When Linux cannot read the host boot identifier, the T3 launchers use
a private UUID for the lifetime of the desktop to distinguish old process
IDs from current ones. The private chroot also selects a non-setuid
[Bubblewrap build](THIRD_PARTY.md#private-chroot-command-helper) for Codex.
These measures leave Android's procfs and security settings unchanged.

**Updates and removal.** The Store checks each installed tool daily while
Cutefish is running. Turn off **Automatic updates** independently in **AI**
or **Updates**. Use **Check AI apps** and **Update** for manual control.
Downloads use the current network and can be hundreds of MiB. Allow space in
Home for the download, extracted files and the existing release. The installer
checks the publisher’s hash and ARM64 binary before switching versions. Cancel
a transfer in the Store or retry a failed operation. Reopen the tool for a new
version. Removing the tool keeps projects and provider settings, including
account sessions. Sign out in the provider before removal if needed. Replaced
and removed binaries are reclaimed on the next Cutefish session.

#### Windows Apps

**Include Windows Apps** is on by default during **Install Cutefish preview**.
Existing catalog Debian 13 systems can open **App Store → Cutefish → Windows
Apps → Install** in the native shell. Confirm in Cutefish. The desktop stays
open. Allow 3 GiB free for this step plus space for your programs. The two
verified downloads from GitHub total 335 MB before Debian dependencies.
On an imported Debian 13 image, use desktop setup to install or update the
runtime. The live package worker is limited to catalog systems.

1. Open **Windows Apps** from the desktop or the Store. Choose a local
   `.exe` program or `.msi` installer. Review the selection and choose **Open**
   or **Install**. Only use software you trust. Windows programs run as
   your Linux desktop account and can change your files and shared data.
2. First launch prepares drive C under `~/.local/share/luminux-windows/prefix`.
   Each Linux installation has its own prefix. Applications within it share
   Windows settings. Updating the runtime and clearing downloads preserve it.
   In native Cutefish, Alt+Tab switches windows and Alt+F4 requests that
   the active window close, including with Command-style shortcuts.
3. Use **Installed programs** to find executables in Program Files, Program
   Files (x86) and each user's AppData/Local/Programs. **Browse drive C**
   lets you locate other programs. **Open with a document** passes one
   local file to a selected executable. The app must accept file arguments.
4. Choose **Tools → Windows settings** for DPI and Windows version, **Manage
   programs** to change or remove software, or **File explorer** to browse
   Windows folders. If graphics fail, choose software rendering or try the
   X11 preference in sessions with an X display. The default hardware
   route requires successful guest Vulkan and Mesa Zink probes.

Hangover uses Wine on ARM64 and FEX for x86 and x64. Wine Mono provides a
shared runtime for compatible .NET Framework applications. Some applications
require Microsoft's runtime, modern .NET, WebView2, kernel drivers or Windows
services. These components are not bundled. Test the specific program and
file formats you need. Session details show the selected graphics route
and launch status without logging document paths.

On catalog systems, **Update Windows Apps automatically** starts enabled.
The active desktop checks managed components daily, independently of Reef
and Debian preferences. Only releases pinned by the installed Luminux APK
are eligible. Check **App Store → Updates** after upgrading Luminux.
Close running Windows programs before updating. Windows applications you
install have their own update policies.

#### App Store icons

App rows and details share the same rounded Cutefish-style icons across
categories, search and Installed. The Store prefers matching theme artwork
and bundled logos, including Brave’s lion before installation. Where only
an application symbol is available the Store places it on a rounded tile.
Packages with no usable artwork get their own initials and color.

Native Cutefish uses the same artwork in Launchpad and the dock, including
pinned and running apps with a matching launcher. The desktop refreshes
icons in the background on startup and as apps change. End the desktop
session and start it again after updating Luminux to refresh existing apps.
Personal launchers and pin order are preserved. Web shortcuts that open in
a shared browser window keep the browser’s icon on that window.

#### Chromium, Brave and Vivaldi

On a managed Debian 13 desktop choose **App Store → Internet → Brave** and
review the installation in Cutefish. Keep 2 GiB free. The package worker
uses Brave’s signed ARM64 stable index without requiring sudo, run0 or
a running systemd. It installs the browser and icons without adding a
permanent repository, scheduled jobs or a setuid helper. **Updates** checks
managed Brave alongside Debian packages and respects holds. An unavailable
Brave repository can delay its updates. Existing independent installations
remain under their original package manager.

After updating Luminux, end and restart Cutefish to load the new Store.
If an earlier Brave install failed, choose **Install** again. The status
line identifies repository, download, package preparation, installation
and verification problems. If only catalog refresh failed, use **Updates →
Check for updates**. There is no need to reinstall Linux.

Use **Open** in the Store, the dock or Launchpad. The launcher also supports
Debian Chromium and recognizes separately installed ARM64 Brave (stable,
beta, nightly) and Vivaldi (stable, snapshot). It checks the executable
and runs it as the desktop user on Wayland.

**Browser sandbox.** Each launch starts with the browser’s own protections.
On supported native chroot systems, Luminux prepares a private filesystem
root, detaches the old root and exposes only processes in the session’s
private PID namespace through procfs. This lets the browser create its own
user, network and PID namespaces. The helper drops privileges before
probing namespace support or starting Linux software. If preparation fails
before startup, the usual chroot rules apply. Android’s security settings
stay unchanged. Shared Android process IDs and PRoot can prevent the browser
from starting its Linux sandbox. PID namespaces are a built-in kernel
option (`CONFIG_PID_NS`). If omitted, a loadable module cannot add them.
Root access alone does not supply the missing isolation.

**Graphics.** Enable **Try GPU acceleration** and choose a compatible Linux
driver. When the guest verifies hardware Vulkan on Xclipse or Adreno,
the launcher requests ANGLE Vulkan for WebGL. This is independent of the
Cutefish Zink switch. Browser windows use shared memory. If the driver is
unavailable or the GPU process fails at startup, the normal launcher can
use software rendering while keeping sandbox checks enabled. On supported
browser versions, the launcher asks Chromium to reject GPU processes that
cannot enable seccomp after driver initialization. If that happens, check
**Last browser launch** and the browser’s own GPU diagnostics.

**Verification.** In **Session details**, see **Last browser launch** for
the requested mode. In Chromium, open `chrome://sandbox` to check namespace
and seccomp protection. In `chrome://gpu`, check WebGL and the GL renderer.
Brave also accepts `brave://sandbox` and `brave://gpu`. A successful desktop
GPU test alone cannot verify browser acceleration. SwiftShader and llvmpipe
are software renderers.

**If a normal browser launch fails**, use **Set up compatibility…** on a
supported chroot, or install **Firefox ESR** from the App Store and select it
in **Default Apps**. Browser choices stay inside Cutefish.

**Security warning.** On systems without App compatibility, an explicit
browser launch that fails its sandbox check can offer **Open once without
sandbox**. This creates a fresh temporary profile. Its start page tests
WebGL 1 and 2 automatically. Each test draws a triangle and checks pixels inside and
outside it. **Draw passed** confirms rendering. Look for **Xclipse reported**
or **Adreno reported** to identify the GPU. A hidden or unrecognized renderer
leaves hardware acceleration unconfirmed. **Copy results** copies the two
results and browser information to the Linux clipboard, excluding anything
you type in the keyboard test field.

Even with this profile, malicious pages could access Linux
files, Luminux data and any exposed GPU device. Avoid signing in, entering
private information or visiting untrusted sites. Use a sandboxed Cutefish browser for
everyday browsing. Close all browser windows to let the launcher delete the
temporary profile. The next launch tries the sandbox again.

#### Native shell graphics

1. Enable **Try GPU acceleration** and **Use Zink for Cutefish and OpenGL** to try GPU
   composition. Luminux checks hardware Vulkan, the shell's own EGL renderer
   and first frame. **Session
   details** shows the result separately from outer labwc and Xwayland.
   **App graphics check** tests a Vulkan presentation on the inner Wayland
   display. With Zink enabled, Cutefish checks the colors and alpha of two
   successive frames received from a hidden 760×450 EGL client. The shell
   checks opaque and transparent window textures and partial updates before
   the desktop appears. If frames fail, Luminux retries with cached shaders
   disabled and stricter Zink synchronization. On Xclipse it can also try
   RADV's built-in Wayland presentation and linear GPU images. Each new
   path must pass both the Vulkan and received-frame checks. Files, Terminal,
   Calculator and other launchers share the selected client settings.
   If the app frame check still fails, the desktop stays on the original GPU
   settings. **App frames unverified** in Session details means windows may
   still be blank. Hardware Vulkan, the compositor's first frame and rejection
   of a detected software renderer remain independent startup checks.
   These checks run only at startup and do not capture user windows.
   Without a supported GPU the software desktop remains available.
   Shared memory transports pixels between processes even with GPU rendering.
   If you still see blank windows, save your work, end the session and
   turn off **Use Zink for Cutefish and OpenGL** for a comparison. Leave
   **Try GPU acceleration** on to keep the independent Vulkan checks.
   The shell follows the session refresh target, including display changes.
   The target alone cannot tell you how many frames reached the screen.
2. **Direct Cutefish frames** is on by default for the native shell.
   Cutefish writes changed regions into the two shared buffers supplied
   by Android. labwc still routes input and manages the parent window.
   Its Pixman status describes that parent. If the connection fails or
   you change resolution or scale while running, the session returns to
   labwc capture until restart. Changing just the refresh rate keeps the
   direct connection. If startup or input produces no direct frame for two
   seconds, the bridge asks for a redraw. After three more seconds it asks
   the shell to resume labwc capture without closing apps. An idle desktop
   can stay still indefinitely. If the shell holds the buffer for another
   five seconds, Luminux shows the session controls. Wait for recovery or
   choose **Stop** to end the session. Stopping can lose unsaved work.
   To use labwc from startup, disable **Direct Cutefish frames** before
   the next launch. **Direct presentation** separately controls Android's
   use of hardware buffers.
3. To compare runs, keep the same resolution and refresh target. Move a
   window for ten seconds, then copy **Session details**. Check the
   **Display statistics** source before comparing active intervals.
   With hardware Zink and an OpenGL ES 3 context, look for **GLES PBO**.
   The shell queues changed regions into up to two private pixel buffers
   (about 16 MiB total at 1080p). It checks the oldest GPU fence on each
   desktop tick, including the first idle tick. It only maps and converts
   the pixels once the fence signals and Android releases the matching
   slot. A failed allocation, copy, fence or mapping triggers a full
   refresh and synchronous readback for the rest of the session.

   **Draw** measures time issuing scene work. **Enqueue** is the cost of
   scheduling a GPU copy. **Fence detection** includes the time until the
   next poll, possibly behind an earlier frame. It overlaps other work, so
   adding these numbers together would overstate the cost. **Map and
   convert** measures CPU access and conversion to Android’s pixel format.
   **Coalesced** counts redraws combined while the queue was busy. **Deferred**
   counts redraws held for an Android slot. The counts may overlap. Android
   pixel copy measures a separate transfer. Apps can select their own renderer.
   Cutefish can start an authenticated nested XWayland server on demand for
   REAPER. Other applications keep the native Wayland environment. The cube
   and gears demos, a display manager and system power controls are unavailable
   in this mode.

### Use an installed system

Tap an installed system on **Desktops**. Select **Open terminal** for an
interactive shell in its original runtime. Tap the terminal to show the
on-screen keyboard when no physical keyboard is connected. Back minimizes the session. Select it again to resume, or type
`exit` and tap **Done** to finish. Each system can run one session at a time.
When a native chroot terminal exits, Luminux waits for background jobs
before closing Home. Stop long-running jobs first. A forced exit can
interrupt a pending location change. Once all jobs have stopped, use
**Storage settings → Retry saving Home** to finish the move.
Android may end the process in the background. Save your work regularly.

Use **Refresh packages** before **Install packages** and enter names separated
by spaces, such as `nano git`. Luminux uses apk on Alpine and apt-get on
Debian and Ubuntu. For the stock Alpine 3.24 repositories, Luminux fetches
indexes and packages over Android HTTPS from Alpine’s CDN or the kernel.org
mirror. Alpine verifies the signed indexes, resolves dependencies and installs
from temporary local files. This also applies to desktop setup in both
runtimes. If a download fails, retry the same action. No reinstall is needed.
Custom repositories and other distributions use guest networking. Chroot
desktops, terminals and native APT run as the app user with Android's
Internet group where permitted. A denied socket is reported in the log
and offline sessions can still start. When the root manager combines both
desktop log streams in a pipe and stops reading, Luminux drops excess
output to keep the desktop responsive.

Luminux uses the active network's DNS servers at launch and follows
network changes during chroot desktop and terminal sessions. This also
replaces the untouched public DNS defaults in catalog Debian and Cutefish
chroot installations. Custom resolver files and symlinks are preserved.
If Android supplies no usable servers, the current file is left in place.
Linux DNS requests still use the guest resolver. Network policy and
resolver reachability can differ from Android apps.

On Debian and Ubuntu catalog chroot installations, **Refresh packages**
offers **Refresh in native chroot**. This requests root for mount setup
and refreshes signed indexes as the app UID. Turn it off to retry under
PRoot. **Install packages** still uses PRoot for maintenance.

If **Install LXQt** stopped with exit 100 and an expired Debian release,
update Luminux in place, tap **Done** and run **Install LXQt** again on
the same installation. The same recovery applies to Xfce and Plasma.
**Refresh packages** and desktop setup ask APT to fetch current release
files, even if an older installation gave archived metadata the date
of extraction. They keep the signed metadata for rollback checks and reject
expired releases. If the mirror still returns expired data, check Android's
automatic date and time and retry on a working network.

On Debian or Ubuntu, if Android denies hard links, Luminux asks the
guest package manager to copy regular files for package aliases and
database backups. This covers dpkg, dpkg-divert and dpkg-statoverride.
Copies use extra space and edits to one copy do not propagate to another.
Account creation uses an atomic rename that cannot replace a busy lock.
This applies to **Install packages** and desktop setup. The terminal and
desktop run without this helper.

If an earlier installation stopped at `diversions-old: Permission denied`
while unpacking libreadline8t64, install the app update over your current
version. Open the same Debian system and repeat **Install LXQt**. Luminux
checks for missing dependencies and asks APT to repair them before
continuing. It stops if the proposed fix would remove packages.

Under **Desktop environment**, choose **LXQt** or, on Debian and Ubuntu,
**Xfce** or **KDE Plasma**. For example, select **Install Xfce** and keep Luminux open and online.
Wait for exit code 0, tap **Done**, then select **Start Xfce**.
Install each desktop once. You can keep multiple desktops in one installation. They
share your home directory. End the current session before switching.
The X11 sessions use Openbox to manage windows. Luminux starts the panel,
desktop and terminal without a system login manager.

**KDE Plasma** starts Plasma 6 on Debian or Plasma 5 on Ubuntu, with
Konsole and the Dolphin file manager installed. The shell uses Qt Quick
software rendering for compatibility. Linux apps can use the selected GPU.
The installer requires 4 GiB of free space for packages, installation and
temporary files. The display manager, system login and host power controls
are unavailable in this session.

Select 720p, 900p or 1080p and tap **Continue**. The resolution is saved per
installation. All three choices use 16:9, including installations that used
to match the phone. Start a fresh session to apply this setting. On a 2340 ×
1080 screen the centered desktop leaves 210 pixels on either side. The
phone keeps this aspect ratio in portrait too. See **Docking, files and
clipboard** for external display sizing.

Cutefish starts in full screen. Tap **Quick settings** on the phone to
show the session toolbar. The floating button stays off external displays.
**Back** and **Ctrl+M** also reveal the toolbar. Choose **GPU** for session details.
Use **Log Out** in Cutefish to end the desktop.

For other desktops on wide phones, tap **GPU** in the right margin for
session details and the Vulkan test. The arrow above **GPU** reveals the toolbar. Tap **Full screen**
to hide it again. The power button below **GPU** ends the session after
confirmation. Narrower windows keep the toolbar visible. Use the toolbar's
back arrow to minimize without stopping Linux.

### End a Linux session

Save your work, then tap the power button, **Stop** in the toolbar, or
**End session** under the installed system. Minimized sessions also have a
power button under **Desktops → Sessions**. Outside Cutefish, LXQt's **Shut Down** and
**Log Out** menu entries request the same confirmation. In Xfce or Plasma, look
under **Applications → System** for **End Luminux session**. Choose **Cancel**
to keep working or **End session** to close that session and all its apps.
This does not shut down Android or uninstall Linux. Wait for the session
to finish before starting a new one.

### Desktop runtimes

- **PRoot installations** always launch without Android root. Desktops run with
  simulated guest UID 1000.
- **chroot installations** default to **Native chroot**. The installed root
  manager must allow private mount namespaces, proc, tmpfs and devpts.
  Luminux requests a private PID namespace first. When the kernel reports
  `EINVAL` for that request, native chroot uses Android's process IDs with
  a read-only view of proc. Guest processes may see other processes that
  Android permits the app UID to see. **Session details** shows the mode.
  A permission denial still stops startup.
  The helper supports primary-user storage at `/data/user/0` and its Android
  alias to `/data/data`. If an earlier build stopped at `/data/user/0: Not a
  directory`, update the app and start the same installation again.
  A fixed helper prepares these resources and drops to the app UID before
  running Linux desktop code. A temporary passwd mapping gives that UID a
  name for D-Bus. The base account file stays unchanged.
- If native startup fails, check **Log**, tap **Done** after exit, then choose
  **PRoot compatibility mode** when starting the desktop. This uses the same files without
  root. Luminux does not switch runtimes after an error.
- Desktop setup and package scripts use PRoot's simulated root. Eligible
  [Store downloads](#app-store) and catalog APT refreshes can run in
  native chroot. The normal chroot terminal does not create
  mounts, so some shell tools require a graphical session or PRoot.

### Display server

**Start LXQt** remembers the display server separately for each Alpine or Debian installation.
Debian and Ubuntu use their distribution's Xtigervnc server for X11 sessions.
Debian LXQt uses Pixman and wlr-screencopy on Wayland. Applications can
request GPU rendering independently of the CPU compositor. Only Alpine
offers the experimental Vulkan compositor. Ubuntu, KDE Plasma and Xfce
currently use X11.

- **Wayland** (experimental, Android 11 and later). On existing installs,
  run **Install LXQt** again once to add the packages. Select **Wayland** at
  launch. The session runs labwc with a headless output, native Qt Wayland
  clients and Xwayland for X11 apps. Luminux shares two image slots in a
  sealed memory region between Android and the Linux bridge. Android can process one image
  while Wayland captures the other. Linux requests the next capture as
  soon as a slot is free. It waits if Android still holds both images.
  Android releases each slot in order after reading it. The socket
  carries input, slot releases, timings and readiness
  notifications. This path runs without Xvnc or a separate Android viewer.
  The compositor defaults to Pixman. Android can present frames through
  hardware buffers or use the bitmap viewer. The Vulkan cube tries native
  Wayland first. The OpenGL gears use Xwayland. Use the keyboard button
  for touch typing in labwc. The virtual keyboard currently uses a US layout.
  To return to X11, end the session and choose **X11** at launch.
- **X11** (default). Both runtimes use TigerVNC through an app-private Unix socket with X11
and VNC TCP listeners disabled. Each launch creates a fresh X11 cookie in the
private session directory and waits for the server to signal readiness. If
a previous version stopped at `xauth: error in locking authority file`, tap
**Done** and **Start LXQt** after updating. Existing X11 desktops need no reinstall.

### Native Wayland Vulkan

The bundled Turnip and RADV Xclipse drivers support both Wayland and XCB.
When starting a Wayland desktop, Luminux launches a short Vulkan cube with
the X display unset. The startup probe and **Show Vulkan cube** use the
same window size, driver and presentation settings. Each runs separately
from the desktop's Zink overrides. If a native attempt fails, Luminux tries
Xwayland with the same driver. Check **GPU → Copy test results** after the
test finishes. The startup probe, compositor check and actual cube attempts
are reported separately. A failed attempt includes its Linux exit status.
An existing Alpine desktop with the Wayland packages can use the new drivers
after updating the app and starting a fresh session.

With verified Xclipse Vulkan composition, use **GPU → Compare cube pacing**
to run three ten-second native Wayland tests in sequence. Keep the display,
resolution and refresh settings fixed until all three finish. Luminux requests
FIFO for the first cube and Mailbox for the second using the Vulkan Tools
`--present_mode` option. The cube checks that the surface offers the requested
mode. The third keeps Mailbox and requests CPU-visible
images with `MESA_VK_WSI_DEBUG=sw,noshm` between the cube and compositor.
All three runs use the same selected Vulkan driver. The report shows the
observed desktop capture path separately. The requests apply only to the
test clients. There is no Xwayland retry in the comparison. Running
**Show Vulkan cube** preserves the comparison until you start another one.

On Alpine LXQt with Xclipse, enable **Try GPU acceleration → Try Vulkan compositor** to
test Vulkan composition. This option starts off and is saved per installation.
Luminux requests Vulkan from labwc on the accessible DRM render node.
The compositor gets a private libdrm build which resolves the selected
render device even when the guest has no Android sysfs. This does not expose
a new device or make Vulkan composition mandatory. Before opening a desktop it checks for a hardware Vulkan device, native Wayland
presentation, creation of DMA-BUF buffers by the test client, and a successful
frame capture at the selected resolution. A failed startup check falls back
to Pixman. A running session is never restarted automatically. Adreno KGSL
uses Pixman and can still render Vulkan apps with Turnip.

Read **GPU → Wayland compositor** separately from the Vulkan and OpenGL
results. The startup DMA-BUF check covers the cube-to-compositor connection.
**Capture path** describes how the Linux bridge receives desktop updates.

- **ext image copy · DMA-BUF to shared memory · Damage tiles** uses a persistent
  GPU target when the compositor advertises compatible capture and import
  formats on the selected render device. The bridge checks the linear layout,
  plane count, offset, pitch, allocation size and asynchronous import result.
  It waits for the writer fence and synchronizes CPU access. The first frame
  fills the image. Later captures let the compositor update changed areas.
  The bridge copies the changed tiles and the previous frame's changes
  into the next free Android slot. GPU handles stay inside Linux.
- **ext image copy · Shared memory** reuses a capture session and requests
  full images. An allocation or import rejection is reported separately.
  If capture fails or the new protocol is unavailable, the bridge uses
  **wlr screencopy**. A path change refreshes the whole image.

Compare **Show desktop FPS** and
**Android transfer** at the same resolution and refresh target. If startup
stalls or a session becomes unstable, stop the session and turn off
**Try Vulkan compositor** before retrying.

### X11 direct presentation

On Android 13 or later, open the installation's settings and choose **System
Vulkan** or a compatible imported driver under **Graphics driver**. Enable
**X11 direct presentation** below the driver, or use **Direct presentation**
when starting Xfce or another X11 desktop. The X11 switch defaults off.
Each installation remembers separate X11 and Wayland settings, including
when starting on a dock. **Android default** keeps Canvas for X11.
Resume keeps the current mode. End the session and start a new one to
change it.

The guest still runs TigerVNC. Android reads raw rectangles in stripes
of at most 128 KiB. In direct mode it writes the incoming BGRX pixels to
one persistent image. The hardware buffer writer supplies opaque alpha
and updates the union of 32×32 tiles touched since that buffer was last
used. Separate rectangles can leave unchanged tiles between them.
This avoids building a second full image as Android color integers.
New buffers start with a complete picture. If the hardware path fails,
Luminux can rebuild a bitmap from the current image. If artifacts persist,
end the session and turn the switch off on the next launch.

In **GPU → Android display**, check whether Vulkan is using hardware
buffers, bitmap mode or a fallback. Check **Phone** in **Copy test results**
for hardware buffer import or staging. **Android pixel copy** counts writes to hardware
buffers. It excludes RFB decoding, staging the source pixels and the final
GPU copy. Compare the same demo with the switch off and on, keeping the
runtime, driver, desktop, resolution and refresh target fixed.

### Wayland direct presentation

On Android 13 and later choose **Start LXQt → Wayland → Direct presentation**.
This works with Android default, System Vulkan and imported drivers. The switch starts on
and is saved per installation. **Try GPU acceleration** controls a separate
Linux setting. The direct path works with either setting and both runtimes.
With Android default, the phone and monitor share hardware buffers through
SurfaceControl. With a Vulkan presenter, the graphics service imports each
buffer as a Vulkan image when the driver supports the format and required
extensions. It copies the image on the GPU into each screen's swapchain. A
driver without import support can use CPU staging from the hardware buffer.
The service acknowledges a frame after its GPU fence signals. A timeout
does not release a buffer that may still be in use.

A worker converts the compositor's shared pixels directly into one of up to
three Android hardware buffers. The worker waits for both outputs to release
a buffer before reusing it. Each buffer tracks the union of changed 32×32
tiles since its last update. New buffers, flipped frames, format changes,
unusable damage reports and write-only buffers use a full copy. All capture
paths still deliver pixels through shared memory to Android.
Allocation, write, layer or release failures can switch the session back
to the bitmap viewer. If the image is
blank, stop and restart with **Direct presentation** off.

To compare the paths, keep the resolution, FPS limit, Linux GPU settings and
connected displays the same. Run the same graphics demo in each session.
In **GPU → Android display**, check the presenter and copy the results after
each run. SurfaceControl submissions count transactions carrying frames,
including when a display attaches. This does not measure physical scanout.
**Android transfer** summarizes the latest 120 transfers from frame notification
to submission or bitmap update, including buffer waits. It excludes guest
rendering, idle time and display scanout. Read **Desktop updates** alongside
the actual presenter. Interval statistics use the latest 120 active intervals,
ignore gaps over 100 ms and flag intervals exceeding 1.5 frame periods.
Vulkan completions measure submit-to-reply time, including the GPU wait.
Skipped frames count intermediate updates superseded before that viewer
could submit them. SurfaceControl tracks transaction commits. Neither metric
identifies physical display drops. **Android pixel copy** excludes any later
driver staging. Full end-to-end DMA-BUF presentation is still unverified.
The capture path uses a sealed shared memory region. A temporary exported
compositor image cannot safely be held for two asynchronous display consumers
without an ownership and release protocol.

**Android pixel copy** reports the fraction of pixels written over that same
window compared with copying every frame in full. Move the pointer over an
idle desktop, then drag a window and run the cube. A low percentage means
less CPU copying at this step. Full-screen changes or a compositor that
reports the entire screen can still show 100%. The bitmap viewer always
copies the whole frame. Use **Show desktop FPS** to check
the flow of guest updates. After rotating, minimizing or unplugging the
monitor, check the desktop image and pointer alignment again.

### Docking, files and clipboard

To update an existing Alpine desktop, end the current session and run
**Install LXQt** once to add wl-clipboard, xclip and xrandr. This keeps
the installation and home directory in place.

- **Start on monitor connection** saves one dock default including the desktop environment.
  With Luminux open on Desktops, connecting a supported monitor launches
  that desktop or resumes its active session. Native chroot asks before
  requesting root. Auto-start doesn't bring a background app to the front.
- **GPU → Desktop screens** routes the single Linux workspace to Phone,
  Both or Monitor. Unplugging a monitor returns the desktop to the phone.
  Reconnecting restores the selected route while the session is active.
  Set each screen's preferred refresh rate independently when connected.
- **External display scaling** defaults to **Fill display**. Luminux scales
  the whole desktop to the external window, including on a lapdock. For
  displays wider or taller than 16:9, this can change the shape of objects.
  Choose **Fit 16:9** to keep the original proportions with margins. Switch
  at any time without changing the guest resolution or the phone view.
- In Samsung DeX, maximize the Luminux window. The toolbar hides when the
  desktop is ready. Press **Ctrl+M** or use **Back** to reveal the controls.
  **Ctrl+M** hides them again. Moving the pointer over the Cutefish panel
  leaves the toolbar hidden. Android can still reserve space for window controls.
- **GPU → Live resolution** switches the running Wayland output among 720p,
  900p and 1080p. **Desktop scale** adjusts logical size separately.
  X11 keeps its launch resolution and supports live DPI changes. Some X11
  apps read DPI at startup. Live changes are scoped to the current session.
- **GPU → Clipboard and files** copies text in either direction only when
  you tap a transfer button (up to 256 KiB). Choose Android documents to
  send to `~/Android` or browse that folder and pick an Android destination.
  File transfers are limited to 256 MiB each. Existing filenames are preserved,
  imports sanitize unsupported characters, and the browser lists up to 256
  regular files with simple ASCII names.
- Minimize a desktop to leave its foreground service running. Tap the session
  notification to return. If notifications are off, open GPU and use
  **Enable resume notification** or reopen the desktop from the installation.
  Process termination and reboot end the session.

### Keyboard and displays

Two-finger tap or long-press for right-click, slide two fingers to scroll,
and pinch to send Ctrl+wheel. Enable **Capture mouse on click** to use a
relative pointer. On DeX a click can arrive just before the desktop gets
focus. Luminux waits briefly for focus and discards stale capture grants.
Esc, touch, opening controls and focus loss release capture. Android's
cursor is hidden over Linux when the desktop supplies its own pointer.
It remains available over the surrounding Android controls. Losing focus
also releases held keys. A physical typing keyboard suppresses the software keyboard.

Luminux hides the on-screen keyboard and its toolbar button when Android detects
an active physical typing keyboard, including USB and Bluetooth keyboards.
Connect or disconnect one during a session. After disconnecting the last one,
tap a text field to type on screen again. A mouse alone keeps touch typing available.
This applies only inside Luminux and leaves Android's keyboard preferences unchanged.

In the native Cutefish shell, tap a field or click it with the primary
mouse button. Luminux checks for a text cursor or a focused Wayland text
input at the tapped line. On X11 it checks the text cursor sent by Xvnc.
Some apps use custom cursors or respond slowly. If the keyboard stays
closed, reveal the toolbar and choose **Show keyboard**. This button
also works in the LXQt Wayland session.
Android's Back gesture dismisses the keyboard. The desktop fits above it.
Linux owns the selection and cursor. Suggestions and fullscreen text editing
are disabled and some input methods or complex scripts may have limitations.
The monitor button appears when Android offers a presentation display.

**GPU → Android display → Desktop FPS limit** defaults to **Auto** each session.
Luminux asks Android for the highest refresh rate available at the current
physical resolution of each active display. When using **Both**,
the shared stream targets the faster display. The phone and presentation
window each request their own rate. Switching displays or choosing a
60, 90 or 120 FPS ceiling updates the running session. The fallback is
60 FPS if Android supplies no valid rate. Window preferences are restored
when the desktop closes. Android can reduce the active refresh rate.

The bundled Xvnc advertises a virtual mode based on the launch rate. Live
changes adjust the Xvnc update timer without resizing the guest. Software
that reads the virtual mode may still use the launch rate. The stock Xvnc
fallback can report 60 Hz in RandR. Session details report the Android
rates, stream target and guest setting separately. Wayland changes the virtual
output mode through wlr-randr. **Show desktop FPS** measures
delivered updates. **Sparse updates** means more than 100 ms passed between
frames or since the last one. **Idle** appears after a second without a
frame. Recent active intervals can remain visible when the desktop is idle.
Large redraws, battery saver, thermals and bandwidth
can lower throughput. The 16∶9 guest resolution stays independent of refresh.

Use **Log** for startup output. Stopping a native desktop or terminating the app releases
the session lock. With private process IDs the kernel ends the namespace.
With shared process IDs an unprivileged supervisor adopts orphaned descendants
and stops only its own children. A forced kill of the supervisor itself can
prevent this cleanup.

### Pick a graphics driver

Choose **Graphics driver** during setup or open **Desktops → your installation
→ Graphics driver** later. Selections apply on the next desktop start. Stop a
running desktop after saving your work. Minimizing and resuming keeps its
original driver. Existing installations retain **Android default**. Settings are
independent even for two installations of the same distro.

- **Android default** uses SurfaceControl on supported Wayland sessions and Canvas otherwise.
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
is requested on the external monitor. This changes how Android displays guest
frames. Only Android loads the imported package. Linux uses a separate
Turnip or RADV driver selected for the accessible device and guest C library.
Alpine uses musl builds. Debian and Ubuntu use glibc builds.

### Audio and graphics

After upgrading from 0.6 or earlier, save your work, stop the old desktop
and run **Install LXQt** once on each existing Alpine system. Wait for
**Exit 0**, then tap **Done**. This adds the Vulkan loader, tools and
Lavapipe to that system. Keep the app installed to preserve your files.

**Desktop audio** defaults to on and is saved per installation. A private
PulseAudio server sends 48 kHz signed 16-bit stereo PCM over a session-private Unix socket
to Android AudioTrack. There is no network audio listener or microphone input.
Tap **GPU** in the side margin or toolbar to open **Session details**.
**Play test sound** sends a two-note WAV through the guest and the same
playback route used by Linux applications. The status separates a Linux playback
failure from a missing audio stream, lost focus or zero Android volume. The
test checks whether Android's playback position passed a non-silent block and
shows the output category and volume step. Other Linux audio shares this
stream, so pause media before testing. Confirm audibility by listening.
Mute is immediate for that session.
If Android takes audio focus, unmute when ready to resume.

### Vulkan inside Linux applications

For an existing Debian or Ubuntu desktop, run its **Install** action again
once to add the driver dependencies. Keep the same Linux installation.
Linux GPU rendering on these profiles is experimental. X11 can require an
extra copy for presentation even when the app renders on the GPU.

1. In your desktop's **Start** dialog, turn on **Try GPU acceleration**. This is off until
   enabled. Luminux saves both GPU and Zink preferences per installation
   when you launch the desktop. The Android display driver can stay on **Android default**.
2. Luminux checks for one device already accessible to the Android app.
   Turnip uses the Adreno KGSL device. RADV Xclipse uses a DRM render node
   (renderD128 or renderD129). PRoot binds just that device. Native chroot
   uses a private mount and runs applications under the app UID. Neither
   path changes permissions or exposes the host device tree.
3. A private Vulkan driver manifest selects the matching Linux build.
   A short vkcube run must present frames through the selected backend
   before desktop apps inherit this driver. Missing hardware, a failed probe or an unchecked
   GPU switch selects Mesa Lavapipe for CPU rendering when available.
   For this fallback, a data-only library sets a 2 MiB default thread stack
   for musl desktop processes so that LLVM has space to compile shaders.
4. Tap **GPU**, check the Vulkan renderer, then tap **Show Vulkan cube**
   to see a ten-second demo. Once Linux reports a running process, Luminux
   waits for three substantial desktop changes before closing the dialog.
   If the display stays still, the result remains visible. Movement in other
   windows can also trigger this check. Confirm that the cube itself rotates. Both tests use numbered requests in the private session
   directory, so an old result cannot complete a retry.
   Read the device name and status. A moving
   cube alone can also mean software rendering. Applications launched
   inside LXQt inherit the session's Vulkan driver settings. A standalone
   shell outside this desktop has no display or GPU mount.
5. Check **GPU verified** under each Linux API you use. Vulkan requires a
   hardware device and a successful presentation test. OpenGL requires a
   direct, accelerated GLX renderer. **CPU rendering** indicates a software
   renderer such as llvmpipe. **Unverified** means the check could not
   confirm a renderer. For comparison, stop the session, leave acceleration
   off and run again at the same resolution. You should see CPU rendering
   when software drivers are installed. A specific app can choose its own
   renderer, so also check its graphics diagnostics.

Android presentation, Linux Vulkan and Linux OpenGL are reported separately.
Direct GLX takes priority. With **Use Zink for OpenGL** enabled, Luminux
tries Mesa Zink when direct GPU rendering fails and Linux Vulkan has verified
a hardware device. Only a successful, direct, accelerated GLX probe reporting
Zink on that Vulkan driver enables it for desktop applications. Otherwise
OpenGL stays on the CPU. Disable Zink at launch to retain hardware Vulkan
without the translation layer. Vulkan
can still use GPU rendering with CPU copies to the X11 display. RFB transport
still uses the CPU. Device policy and kernel support vary. If startup fails,
try again with the GPU switch off.

In **GPU**, scroll to **Linux OpenGL** or **Xwayland OpenGL** and tap
**Show OpenGL gears** for a ten-second test on the selected GLX renderer.
With verified Xclipse Vulkan composition and Mesa Zink, gears starts on
the Xwayland copy path. This requests CPU-visible XCB images for gears
only and leaves the Vulkan driver, compositor and other apps unchanged.
If launch fails or motion is insufficient, Luminux tries the default
Xwayland path once. Run one graphics demo at a
time. The overlay shows desktop updates received on Android and the mean
interval between them over the latest second. X11 cursor-only updates are excluded. Wayland includes the cursor in the frame.
The client budgets decoding and bitmap updates within each frame interval.
It measures desktop delivery independently of application rendering speed. Use **Show desktop FPS**
to keep the overlay visible outside tests for the current session.

To share results, open **GPU** and tap **Copy test results** beside the title.
The report saves separate measurements for the cube, gears and any gears
retry. They start when Linux acknowledges the running demo and end when
Android receives its result. The FPS calculation includes stalls and idle
time inside the test. **Test boundaries** shows the delay to the first
update and the time from the last update to the end of the test.

**X11 avg/p95** splits each measured interval after the first pixel update.
**Before request** includes bookkeeping and any cursor-only replies since
the previous pixel update. **Request to first byte** includes waiting for
guest changes and socket delivery. **Read/decode** includes reading the
remaining bytes. **Pacing** measures the time an early decoded image waits
for its publication deadline. It includes zeroes for images ready at or
after their deadline. **Android publish** ends at the bitmap update or
hardware buffer publication. It excludes downstream presentation and
physical scanout.

Through 0.7.89 the X11 client waited before asking for the next update.
It now sends one incremental request after publication and lets Xvnc
render while the reader waits for data. The Android limit still applies
when the server runs ahead. Cursor-only replies do not use a frame slot.
Wayland continues to pace shared-memory slot releases separately.

**Within X11 read/decode** breaks out raw pixel reads (including waiting
for data) and unpacking into the chosen viewer's image. The remaining time
includes headers and cursor processing. The byte and rectangle averages
exclude cursor data. Direct mode now updates its image during unpacking,
so compare total update intervals across versions as well as stage times.

**Update intervals** measures the gaps between consecutive updates within
each test, including stalls. Compare p95 and p99 alongside average FPS.
At a fixed 120 FPS target the late count includes intervals over 12.5 ms.
This count is omitted if the target or resolution changes during the test.
Phone and monitor completions count presenter replies during that time.
**Superseded before submit** counts pending updates replaced by a newer
one while the presenter was busy. A reply can cross a test boundary.
The Vulkan viewer schedules delivery as soon as a hardware buffer is
published. Each output keeps one submission in flight and sends the newest
frame on completion. **Ready to send** measures the average time from
buffer publication to submission for buffers that output actually sent.
These rates describe desktop delivery. They do not measure application FPS
or physical scanout.

Wayland averages exclude the first frame, which may have been requested
before the test began. **Ready to next request** measures the time between
a completed Linux capture and starting the next one. It includes time spent
waiting for Android to release a slot. Setup measures the time from starting
a capture to asking the compositor to copy. The wait for a frame includes
waiting for damage, rendering and readback. **Frame wait averages** splits
that interval at the headless output commit. The second part includes
delivery and any GPU synchronization and tile copy. The sample count
excludes timestamps outside the measured wait. Android transfer measures the
work to publish the received image. Capture and transfer may overlap, so
adding these times together can overstate the cost per frame.

Only app-generated test information is copied. Raw guest renderer strings,
device names, screen contents and session logs are excluded.

For device testing, record the phone model, Android version, runtime, resolution,
all three renderer results and audio test result. Check the phone and dock
separately. On 0.7.47, a Galaxy S25 FE user confirmed a visible cube and audible sound
under native chroot with shared process IDs, Android API 37, 1920×1080 and
Xclipse renderD128. The guest reported RADV hardware Vulkan and software GLX.
On 0.7.49 the same setup reported verified hardware OpenGL through Zink,
motion during the gears test, a completed Vulkan test and working audio.
On 0.7.68 the same setup confirmed native Wayland Vulkan and Xwayland
OpenGL with a moving cube and gears. The compositor fell back to Pixman.
Custom Vulkan presentation still used full-frame bitmaps at that point.
On 0.7.71 the S25 FE reported Vulkan composition, a native DMA-BUF probe
and custom Vulkan hardware-buffer import. The cube passed. The gears
test did not detect sustained motion. The last 120 active intervals had
a 17.96 ms median. The transfer averaged 2.39 ms with 7.8% of pixels copied.
On 0.7.72 at 1080p and 120 Hz, native Wayland cube delivery averaged
64.9 updates/s, including a 13.68 ms average frame wait. Default Xwayland
gears produced only 12 updates in 9.50 seconds. The Xwayland copy retry
delivered 118.3 updates/s and 114.0 phone completions/s with 40 skipped
updates. On 0.7.75 the same phone averaged 69.6 updates/s with FIFO
requested and 85.6 with Mailbox requested. The longest gaps were 66.6 ms
and 82.7 ms respectively. On 0.7.76 the ordinary native cube averaged
67.5 updates/s with a 13.63 ms frame wait and 0.20 ms to request the next
capture. Xwayland copy gears averaged 117.7 updates/s and 117.0 phone
completions/s.

On 0.7.77 the same phone used Vulkan composition, the ext image copy
protocol, DMA-BUF capture into shared memory and Android hardware buffers.
All four runs used 1920×1080 at a 120 Hz target. The shared-memory variant
changes the cube's client buffers. It does not select the capture protocol.

| Demo | Updates/s | Phone completions/s | p95 update interval | Intervals over 12.5 ms |
| --- | ---: | ---: | ---: | ---: |
| Native cube, FIFO requested | 113.8 | 107.7 | 11.24 ms | 19/1068 |
| Native cube, Mailbox requested | 119.1 | 119.1 | 9.32 ms | 1/1119 |
| Native cube, Mailbox with shared memory requested | 113.2 | 104.4 | 12.52 ms | 56/1061 |
| Xwayland gears, copy | 118.6 | 117.5 | 10.27 ms | 4/1115 |

On 0.7.84 the S25 FE ran Alpine 3.24 LXQt on Android API 37 using native
chroot with shared process IDs, Xclipse renderD128, RADV, Zink, Vulkan
composition and Android Vulkan hardware buffer import. At 1080p and 120 Hz
the four tests reported zero updates superseded before submission.

| Demo | Updates/s | Phone completions/s | p95 update interval | Intervals over 12.5 ms |
| --- | ---: | ---: | ---: | ---: |
| Native cube, FIFO requested | 119.5 | 119.6 | 8.98 ms | 2/1120 |
| Native cube, Mailbox requested | 120.0 | 120.1 | 8.92 ms | 0/1122 |
| Native cube, Mailbox with shared memory requested | 115.5 | 115.5 | 11.08 ms | 4/1083 |
| Xwayland gears, copy | 119.7 | 119.8 | 9.01 ms | 2/1118 |

Audio was ready but the sound test was not run on 0.7.84.

On 0.7.87, Debian 13 Xfce (glibc) ran on the S25 FE with Android API 37,
native chroot, shared process IDs and a 1920×1080 desktop at 120 Hz.
The guest verified RADV Xclipse on renderD128 with X11 presentation and
Mesa Zink over hardware Vulkan. The Xvnc viewer used bitmap staging.

| Demo | Updates/s | Phone completions/s | p95 update interval | Intervals over 12.5 ms | Superseded before submit |
| --- | ---: | ---: | ---: | ---: | ---: |
| X11 Vulkan cube | 117.7 | 117.8 | 13.47 ms | 63/1111 | 0 |
| X11 OpenGL gears | 98.6 | 98.6 | 16.15 ms | 249/930 | 1 |

On 0.7.88 the same Debian 13 Xfce configuration verified Linux RADV Xclipse
and Zink in both runs. Android used a custom Vulkan driver with bitmap
staging in the first run and Vulkan hardware buffer import in the second.

| X11 demo | Android path | Updates/s | Phone completions/s | p95 interval | Intervals over 12.5 ms | Mean read/decode | Mean publish |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Cube | Bitmap | 119.5 | 119.6 | 9.86 ms | 51/1127 | 3.87 ms | 0.44 ms |
| Cube | Hardware buffers | 119.3 | 119.3 | 11.45 ms | 48/1116 | 3.78 ms | 0.43 ms |
| Gears | Bitmap | 107.0 | 106.9 | 15.70 ms | 181/998 | 6.51 ms | 0.50 ms |
| Gears | Hardware buffers | 118.3 | 118.1 | 12.60 ms | 57/1116 | 5.27 ms | 0.39 ms |

Gears delivered more updates and fewer late intervals with hardware buffers
in this pair of runs. Cube throughput was similar and its p95 interval
increased. Both runs preceded the striped X11 reader. Audio was ready,
with no sound test in these Debian sessions.

On 0.7.89 the striped X11 reader ran on the same Debian 13 Xfce setup
with Vulkan hardware buffer import, RADV Xclipse and Mesa Zink.

| Demo | Updates/s | Phone completions/s | p95 interval | Intervals over 12.5 ms | Mean before request | Mean read/decode |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Cube | 119.1 | 118.4 | 12.80 ms | 56/1111 | 2.49 ms | 0.96 ms |
| Gears | 116.9 | 116.4 | 13.82 ms | 71/1102 | 2.12 ms | 1.18 ms |

Both read/decode averages fell from the 0.7.88 hardware buffer results.
Both p95 update intervals rose.

#### Debian 13 X11 pacing on 0.7.90

The Galaxy S25 FE (Android API 37) ran Debian 13 (glibc) using Xvnc at
1920×1080 with a 120 FPS target on the phone's 120 Hz display. Native
chroot used shared Android process IDs. Plasma also ran under PRoot,
which requires no root access. All three session reports verified RADV Xclipse
on renderD128, X11 Vulkan presentation and OpenGL via Mesa Zink. Android
reported Vulkan hardware buffer import with the custom driver.

| Desktop | Runtime | Demo | Updates/s | Phone completions/s | p95 interval | p99 interval | Intervals over 12.5 ms |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| Xfce | chroot | Cube | 119.3 | 119.2 | 8.75 ms | 9.88 ms | 4/1130 |
| Xfce | chroot | Gears | 119.1 | 119.2 | 8.86 ms | 10.00 ms | 6/1126 |
| KDE Plasma | chroot | Cube | 118.9 | 119.0 | 9.00 ms | 9.90 ms | 3/1126 |
| KDE Plasma | PRoot | Cube | 118.9 | 118.9 | 8.54 ms | 9.13 ms | 1/1122 |
| KDE Plasma | chroot | Gears | 119.1 | 119.2 | 8.80 ms | 9.62 ms | 2/1127 |
| KDE Plasma | PRoot | Gears | 119.7 | 119.7 | 8.52 ms | 9.10 ms | 0/1117 |

Across both Xfce demos, the share of intervals over 12.5 ms fell from
5.74% (127/2213) on 0.7.89 to 0.44% (10/2256) on 0.7.90. The mean delay
before the next request fell to 0.03 ms in each demo. The intervals
include the wait for the publication deadline.

On Plasma, both runtimes delivered a median update interval of 8.33 ms
in each demo. Only 1 of 2,239 intervals exceeded 12.5 ms under PRoot,
compared with 5 of 2,253 under chroot. Neither runtime superseded any
Plasma updates before submission. These short, capped runs show comparable
delivery and cannot establish which runtime is faster under heavier loads.

Each demo lasted about 9.5 seconds. These results measure desktop updates
and presenter replies. Physical scanout, sustained performance and Adreno
need separate checks. Plasma's shell still uses Qt Quick software
rendering. The GPU checks cover the Linux graphics APIs used by applications.
All three sessions reported 48 kHz stereo ready. The device tester also
confirmed audible playback in Debian 13 Plasma under PRoot on the S25 FE
after the 0.7.90 report. This confirmation covers that session only.

#### Next device checks

For the remaining Xfce comparison, save your work, end the
session and choose **Start Xfce → PRoot compatibility mode** in Debian.
Keep the driver, direct presentation, 1080p resolution and 120 Hz display
unchanged. Run both demos and copy the results. A fresh installation on
an unrooted device needs a separate test.

For display comparisons, change only one setting at a time. Check for an
actual Vulkan compositor separately from Vulkan hardware buffer import.
At 120 Hz the frame budget is 8.33 ms, at 60 Hz it is 16.67 ms. Check the
update intervals and skipped submissions alongside transfer time. Repeat on
a dock, switch outputs and resolutions, then disconnect the monitor during
an animation. Check for stale frames, misplaced clicks or a second session.

### Custom images and storage

Choose **Import root filesystem** to open Android's document picker. Use a
trusted ARM64 tar or gzip-compressed tar with `bin/sh` and `etc/os-release`
at the filesystem root. No enclosing folder, live ISO, disk image or multi-layer
OCI archive. Provide a SHA-256 digest from a trusted source when available.
Importing executes the guest shell. Neither runtime is a security sandbox.

For a compatible Debian 13 or Ubuntu 24.04 ARM64 import, select its matching
**Desktop profile** before installing a desktop. The image needs APT and
working repositories. Setup and launch check the release in `/etc/os-release`.
Choosing a profile does not verify the image's origin. Other imports can
still use the terminal. The catalog tests do not certify third-party images.

The installer supports up to 512 MiB for imported archives and 2 GiB of file
content. It leaves space for Android. Each attempt uses a separate staging
directory and moves into place after the shell check. Interrupted stages are
removed when the manager next starts. Files belong to the Android app UID,
with no attempt to reproduce original guest owners. The installer skips device
nodes. Native desktops use a private device directory for the session.

### Home and storage settings

Choose **Home** and a persistent download cache limit during each catalog
install or custom import. Change them in **Storage settings** for that system
or in **Session details**. A folder selected for manual transfers by an older
version stays a transfer folder until you select **Use previous file transfer
folder for Home** and confirm. Back up important files first.

**Native chroot** can use one live encrypted Home. Choose a local writable
folder on an SD card or USB drive and confirm **Move Home**. If a session
is open, the move waits until it ends. Luminux moves `/home/luminux`,
including hidden settings, browser profiles, documents, user-installed
apps, Reef apps and Windows drive C. The Linux paths stay the same.
The root filesystem, packages under `/usr` and the download cache stay
internal. Reconnect the original drive and select **Use internal storage**
to move Home back. Moving back needs enough free phone storage for Home.

The root helper mounts a private FUSE filesystem. A process running as the
app serves files from one encrypted `.lxhdb` document in
`Luminux-<id>/Home`. Android passes the open document to the process.
The drive must support random writes, locking, memory mapping and sync.
Use a filesystem that supports large files. FAT32 caps a single volume
at just under 4 GiB. Free pages are reused inside the volume, so deleting
a file may leave its size on the drive unchanged.

**Moving an existing Home.** Use **Storage settings** to choose a new
location. If the system is running, the move waits until the session ends.
Luminux counts files and folders and shows each step, including root
authorization, mounting, copying, syncing and verification. For an existing
internal chroot Home, Luminux can prepare the encrypted volume in a
temporary file on the phone, then write it sequentially to the drive.
The transfer shows encrypted bytes written separately from file contents.
The temporary file has no persistent name and closes before verification.
When space is tight, Luminux writes directly to the selected drive.
Both paths close and reopen the external volume and verify the files before
switching Home.

**Cancel move** keeps the original location until Luminux starts switching
to the verified copy. Leave the drive connected until cleanup finishes.
After 90 seconds without progress, Luminux requests cancellation and
reports the step that stalled. A pending write may take longer to finish.
A timeout alone cannot tell whether a drive disconnected.
Waiting for another transfer to release Home does not use this timer.

Return to **Desktops** to check a running move. If Android stops the app,
open it again. The saved location determines which copy is active. Before
the switch, use **Retry move** in Storage settings to start over, or cancel
the pending move. After the switch Luminux finishes cleanup from its private
record. Reconnect the same drive if prompted. Keep the app installed and
preserve its data and Home key.

**If desktop setup shows Exit 0**, the installer has finished. When Home
is external, package setup uses a temporary directory. **Done** closes the
log. There is no need to start a desktop to release Home. Close any other
sessions or transfers using the drive and eject it in Android before
unplugging. The first launch verifies the original Home even if the drive
was disconnected between setup and launch.

**Before unplugging a lapdock or drive during a session**, save open documents. Use the
session power button or **Storage settings → End session and release Home**.
Wait for **Home released** or for any pending move to finish. Close every
other session or transfer using that drive, then eject it in Android and
wait for Android to finish before disconnecting it. For a live chroot Home,
Luminux waits for the private mount to drain and the encrypted document to
sync and close. Android handles the final filesystem eject for both modes.

On reconnect, start the same desktop or terminal. Luminux waits briefly
for Android to expose the original drive. A live Home is probed only after
the encrypted document is verified and the kernel has initialized the private
filesystem. A busy or stale file handle may
be retried once before the guest starts. The Home ID and key stay unchanged.
PRoot resolves its six folders again and checks the installation marker.
No new Home, internal mirror or automatic switch of runtime is used.

If the storage disappears during use, Luminux stops the affected session
and skips pending moves. Reconnect the original drive and choose **Retry**
or **Retry chroot**. Applications need to be opened again. Abrupt removal
during a write can still lose data or damage the drive. If Android needs
to repair it, keep the original Home file and Luminux app data. A monitor
disconnect alone does not stop a session whose storage remains available.

Only a move or the initial conversion needs space for both old and new data.
The destination is reopened and checked before switching. Normal launches
and exits do not unpack or rebuild Home. During an upgrade, a retained
working directory from an interrupted 0.7.106 save takes precedence. Otherwise
the archive streams directly into the new volume. Allow room for the new
volume on the drive and keep Luminux open until the conversion finishes.

**PRoot** offers direct storage for Documents, Downloads, Music, Pictures,
Movies and Videos on removable drives Android exposes as writable app
directories. These files are unencrypted and Android can remove them on
uninstall. Each installation gets separate folders. Links and special files
must be moved out of those folders first. Profiles, apps and settings stay
internal to retain Linux permissions and links. For a 0.7.106 PRoot archive,
restore it once with **Use internal storage** before moving personal folders.
PRoot needs neither Android root nor Shizuku.

**Uninstalling Luminux or clearing its data destroys the private key needed
to read external Home.** Keep separate backups of important files. To share
individual files outside the encrypted folder, open **Session details →
Clipboard and files → File transfer**. Save files from
`~/Android` or Android's file picker, and copy them back to `~/Android`.
Existing manual exports remain in their original folder.

### Persistent download cache

Choose **Storage settings** for usage, free space, cache hits and bytes
restored since the last clear. **Settings → Storage cache** controls the
default for future installations and lets you clear the old shared cache.
Existing systems keep their old limit on upgrade. A matching verified base
image can seed a new cache. Older shared package archives stay separate.
Restoring the same file twice counts
twice. Clearing the cache resets both activity counters. The limit
defaults to 8 GB. Choose 2, 4, 6, 8, 10, 12 or 16 GB. Space is used on demand,
with oldest downloads evicted first. **Clear cache** removes reusable
downloads. Installed systems, driver packages and home directories stay
in place. The limit excludes active
installation staging, installed files, RAM and swap.

Luminux checks the pinned SHA-256 on every catalog image reuse. Standard
Alpine mirrors refresh their signed indexes and scope packages to the
specific index. Debian and Ubuntu reuse only matching SHA-256 archives
from a current APT plan. Ineligible, missing or damaged entries fall back
to the normal download path. Package setup still needs network access.
Cutefish setup uses separate APT plans for 16 nightly archives and four
Debian catalog packages. Reef downloads use additional signed plans. Setup refreshes the key and
repository metadata online before reusing matching archives. Hangover and Wine Mono
use the APK's pinned sizes and SHA-256 digests for cache lookup and verification.
The installed
offline catalog stays in the guest when you clear the cache. Imported rootfs
archives stay outside this cache. New cache writes leave at least 512 MiB free.

### Testing

All builds and tests run in GitHub Actions. The Android workflow downloads
pinned archives for extraction and metadata tests, builds the native executables
with the NDK, runs Robolectric and lint, and checks the packaged executables.
The [coding tools workflow](.github/workflows/coding.yml) runs lifecycle and
offscreen Qt tests and installs upstream ARM64 packages in disposable Debian
13 guests. It checks simulated Codex sign-in completion, cancellation,
T3 loopback pairing, actual Firefox ESR window identities and cookie persistence,
icon migration, the optional native Wayland
windows of T3 Code, Codex, ChatGPT, Claude Desktop, Freebuff Desktop, OpenCode Desktop and Antigravity, the
restricted command probe and a disposable Codex workspace write in chroot.
The PRoot run hides the host boot ID, tests both T3 servers and reports
window and sandbox availability separately. It uses no provider credentials. Sign-in,
agent responses, actual phone GPU acceleration and Android namespace behavior
still require device tests.
The [driver compatibility job](.github/workflows/drivers.yml) tests published
Android ZIPs as data without executing their libraries or using signing secrets.
The [Debian refresh check](tools/check-apt-refresh.py) uses a disposable
copy of the pinned Debian image. A local mirror reproduces conditional
cache hits for two expired release files. The test checks that APT still
rejects those signed files after a full download, then requires a successful
refresh from the live repositories in the same copy.
The [desktop profile matrix](.github/workflows/desktops.yml) installs LXQt,
Xfce and KDE Plasma on Debian and Ubuntu. The [package recovery test](tools/check-apt-links.py)
denies hard links to the PRoot installer. In the Debian LXQt case it first
reproduces the previous dpkg-divert failure, then retries in the same guest.
It verifies the repaired dependencies, the independent diversion backup
and that a second account writer cannot take over a live group lock.
The matrix also checks service accounts and the contents and permissions
of an installed package alias. It checks for the panel,
window manager and visible launcher area in a 720p frame in PRoot and
native chroot, then checks cleanup and preservation of a saved file. It also
checks mismatched release rejection, software rendering when GPU access is
off or unavailable, refresh and scale changes, clipboard text, visible motion
in both graphics tests and stereo PCM. The [glibc driver check](.github/workflows/glibc-vulkan.yml)
loads each driver and checks XCB and Wayland Vulkan instance extensions
inside both ARM64 images. Hardware rendering requires a separate device check.
The [Windows verification run](https://github.com/Ragnarok93/Luminux/actions/runs/52568997653)
passed in PRoot and chroot on a Debian 13 ARM64 guest using software rendering.
The `cutefish-windows` job checks an in-session Hangover install,
the launcher and three PE console programs on Debian ARM64. It creates a
Wayland window from an x64 program, dispatches its messages and checks
the exit status. Additional checks build a small editor, package it as
an x64 MSI, install it, find the program, edit a document and uninstall
without removing the document. An x86 C# utility exercises managed file I/O.
The workflow also tests archiving and restoring a document with the
upstream x86 7-Zip console program. It passes a file to portable x64
Notepad++, enters text through the desktop keyboard, saves with Ctrl+S
and checks that Alt+F4 closes the editor while Cutefish stays running.
The chroot pass reuses the PRoot test's installed prefix
in an isolated copy. Store and desktop captures are in the
`desktop-debian-cutefish-windows` workflow artifact.
The [0.7.91 desktop matrix](https://github.com/Ragnarok93/Luminux/actions/runs/52186442478)
passed all twelve X11 launches and all four Debian Wayland launches on
ARM64 Linux runners using software Mesa. The Debian and Ubuntu LXQt jobs
each resolved an APT SHA-256 plan and reused the matching package with
downloads blocked. The tests simulate Android's cache handoff. FileObserver
delivery and cache eviction under Android storage pressure need phone tests.

The [live Store check](https://github.com/Ragnarok93/Luminux/actions/runs/52460031668)
installed Galculator 2.1.4-2 for ARM64 and refreshed the Debian catalog while
the same Store process stayed open in PRoot and native chroot. It exercised
the automatic update controls in each runtime. A separate package test
verified lock contention, a held version and an upgrade to the signed Debian
package after removing the hold. The runner simulated Android's approval
and status messages. Real phone approvals, lapdock sizing and input after
reconnection still need device checks.

The [Cutefish package check](https://github.com/Ragnarok93/Luminux/actions/runs/52186442513)
verified the signed archive. The [nightly cache check](https://github.com/Ragnarok93/Luminux/actions/runs/52188548016)
reused all nine archives with the HTTPS proxy blocked and rejected a
same-size corrupt payload. The desktop matrix installed the preview
on a clean Debian 13 catalog image under PRoot with hard links denied.
Both PRoot and native chroot showed the Wayland desktop, accepted terminal
input and launched Calculator. The test checked session cleanup, account
isolation and a saved file.

The [native shell run](https://github.com/Ragnarok93/Luminux/actions/runs/52188672935)
drove the nested Cutefish compositor at 1280 × 720 through the same
Wayland bridge in PRoot and chroot. The runner used llvmpipe. It checked
menu and dock regions, typed a command into Terminal, confirmed the inner
Wayland display, moved the pointer, opened Calculator and verified cleanup.
A [refresh and damage check](https://github.com/Ragnarok93/Luminux/actions/runs/52194968935)
switched from 120 to 90 to 60 Hz and back to 120 in each running shell.
During startup, typing, launching Calculator and pointer motion, chroot
read back 41,985,471 of 93,081,600 equivalent full-frame pixels. PRoot read
back 40,065,055 of 82,022,400. These counts describe one software-rendered
720p workload. A [separate fallback run](https://github.com/Ragnarok93/Luminux/actions/runs/52196181711)
offered only a CPU Vulkan driver to the Zink startup path in chroot. It
rejected the candidate and started the software shell on the same socket
without a startup timeout.

A 0.7.93-alpha device report on Android API 37 confirmed the native
Cutefish shell using Mesa Zink over RADV Xclipse in Debian 13 chroot
with shared process IDs. At 1920 × 1080 and a 120 Hz target, 1,087 of
1,095 submissions used partial readback (27.4% of the full pixel count).
With labwc capture, the recent active window measured 82.1 updates/s,
20.26 ms p95 and 44 of 120 intervals over 12.5 ms. The short sample does
not establish a sustained rate. Recheck the two paths on hardware under
the same motion, including input and audio.

The [direct frame test](https://github.com/Ragnarok93/Luminux/actions/runs/52200175698)
ran the native shell with llvmpipe in PRoot and chroot. It held both frame
buffers, checked that neither changed before release and reconstructed
the image from damage tiles. The shell kept the direct path through 90,
60 and 120 Hz changes. Calculator opened from Launchpad and stayed visible.
Resizing to 900p restored the current desktop and pointer via labwc while
respecting the two outstanding buffers. This test covers the transfer
protocol with a simulated Android reader. It cannot measure phone FPS.

The next S25 FE report (0.7.94-alpha, API 37, Debian 13 chroot,
1920 × 1080 at 120 Hz) confirmed direct Cutefish frames on Zink and
Xclipse. Across 979 timed submissions, drawing averaged 0.98 ms and
synchronous readback averaged 8.83 ms. The recent active window recorded
72.0 updates/s and 20.15 ms p95, with 66 of 120 intervals over 12.5 ms.
These short samples cover different workloads. The direct path still
transfers pixels through shared memory.

The [ARM64 PBO check](https://github.com/Ragnarok93/Luminux/actions/runs/52215901519)
exercised asynchronous readback on software GLES in both runtimes,
verified the final pointer update after a burst of input and checked
the return to labwc on resize. A [separate test](https://github.com/Ragnarok93/Luminux/actions/runs/52216125820)
simulated an unmap error after five direct submissions in each runtime.
Both desktops recovered with synchronous readback, opened Calculator
and retained pointer input through resize. A [delayed fence trial](https://github.com/Ragnarok93/Luminux/actions/runs/52216321466)
postponed the first check on every GPU copy by one tick. Both runtimes
reconstructed 32 consecutive updates and delivered the last pointer move
after input stopped. The injected error and delay are confined to the
test revisions.

On 0.7.95-alpha the S25 FE (API 37, Debian 13 chroot, 1920 × 1080,
120 Hz) reported Zink on Xclipse with direct frames and GLES PBO.
Across 955 timed submissions, drawing averaged 0.70 ms and mapping and
conversion averaged 1.16 ms. The recent active sample measured 98.7
updates/s, 11.03 ms p95 and 6 of 120 intervals over 12.5 ms. This
sample predates the expanded app bundle.

The [ARM64 app checks](https://github.com/Ragnarok93/Luminux/actions/runs/52219629353)
opened About, switched to Appearance, selected dark and light themes, and
installed and launched FeatherPad through the Store in both PRoot and
chroot. The checks exercised all nine offline installs and removals, kept
a user-edited launcher and verified archive reuse with the network proxy
blocked. The [bundled app check](https://github.com/Ragnarok93/Luminux/actions/runs/52219983565)
opened Clock, Calendar, System Monitor, Text Editor, Preview and Video Player
in both compatibility sessions. The [panel search check](https://github.com/Ragnarok93/Luminux/actions/runs/52220547640)
launched the store from the LXQt menu under both runtimes.
The [Log Out check](https://github.com/Ragnarok93/Luminux/actions/runs/52220354252)
kept open apps running on cancellation and stopped the native shell on
confirmation under both runtimes. These checks use software rendering
and a simulated display reader.

Debian's LXQt Wayland tests also
checked wlr-screencopy, input, application motion, clipboard, file exchange
and live resizing from 720p to 1080p and back in both runtimes.
The matrix uses a fresh root filesystem for each desktop, the runner's
DNS configuration and a disposable copy for the chroot launch. A separate
[ARM64 check](https://github.com/Ragnarok93/Luminux/actions/runs/51807589674)
used one installation per distribution. It installed LXQt, Plasma and Xfce,
then reopened LXQt on Debian. Ubuntu followed the reverse order and reopened
Xfce. Both retained saved files.
The Debian device results above cover X11 graphics in Xfce under native
chroot and KDE Plasma under both runtimes. The tester confirmed audio in
Plasma under PRoot. Xfce under PRoot, desktop networking and other audio
configurations still need device checks.

The [0.7.91 Android build](https://github.com/Ragnarok93/Luminux/actions/runs/52186442477)
passed 134 tests and verified the package name, version code and signing
certificate. Lint finished with 53 warnings and no errors. A separate [presentation test](https://github.com/Ragnarok93/Luminux/actions/runs/51809091505)
used [mock Vulkan calls](https://github.com/Ragnarok93/Luminux/tree/01e9cf173a042ca6cb678a2f43d69108174528e2/ci/present-probe)
to exercise ten startup failures and eleven frame scenarios, including
outdated surfaces, a half-turn and failed replacement swapchains.
On hardware, turn the phone 180 degrees while a window is visible. Check
pointer alignment and verify that a display reconnection keeps one desktop
and one presenter per output. Repeat while the cube is moving.

The [0.7.91 ARM64 Linux job](https://github.com/Ragnarok93/Luminux/actions/runs/52186442523)
exercises interactive shells on all catalog images,
checks the chroot UID and installs Alpine desktop packages. It sends keyboard
input, checks file writes and guest identity, captures RFB frames at 720p in
PRoot and 1080p in chroot, checks for stereo audio on the private socket, checks the GLX renderer,
Vulkan driver selection, the cube command and shutdown. It also simulates
a kernel without PID namespaces and checks that a detached child stops while
an unrelated process under the same UID survives. The Wayland checks capture the LXQt wallpaper,
panel and terminal in PRoot and shared-PID chroot, type into the terminal and
change scale and step through 720p, 900p, 1080p and back to 720p. Each change
checks input and full updates after a resize. The tests round-trip clipboard
text on both X11 and Wayland, exchange a file, check duplicate and invalid
paths, exercise capture preflight and check for
an animated Vulkan cube with the X display unset and Lavapipe selected.
The streaming checks exercise ext shared-memory capture on Pixman, hold both
images, verify that capture pauses, release them across a resize and check
for missing damage during 1080p animation. ARM64 tests also check synthetic
linear images with padded rows and alternating changes. Actual DMA-BUF import,
fences, color correctness and performance need a physical GPU.
The ARM64 pixel test checks orientation, channel
order and stride at all desktop sizes. The runner has no phone GPU or speakers.
The native Cutefish checks drive the Files desktop menu, Show Desktop,
copy and undo, and Settings through the real Wayland session. The wallpaper
test imports a PNG with a space in its name through the guest picker, then
checks its pixels in the next session. The panel test changes the same
appearance service between a solid color and a photo. The sound test reads
mute state back from PulseAudio. It cannot verify audible playback.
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
