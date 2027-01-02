# Cutefish application menus

## Scope

The feature branch targets native Cutefish in Debian 13 ARM64. Settings and
Store choices are per guest desktop account. Reopen affected applications
after changing these options. An existing installation needs a fresh session
so that Android stages the new compositor, clients and policy helper. No
reset, package rewrite or separate session daemon is involved.

## Why the previous setup failed

The pinned [shell](https://github.com/cutefishos/cutefish-compositor/tree/1140e1204f21f9ba75d1221a5c87db1da2d8cf66/src/shell/menubar)
served the module name `appmenu-gtk-module` through `org.gtk.Settings`.
Provisioning installed GTK 3 itself but no module by that name. The native
importer already understood application and window action paths. The Vala
Panel parser exports `unity.*` actions on another path. Installing GTK or
making its dialogs available could not supply an egui menu tree either.
The prior ArtCraft adapter synthesized a small set of default shortcuts
without access to document state, menu contents or user bindings.

## Lifecycle and rollback

1. Android stages the native shell and read-only adapters in the session's
   private temporary directory. The unprivileged helper publishes saved
   preferences before ordinary clients start.
2. The existing launcher refresh worker reads desktop entries in XDG
   precedence order, the dpkg owner, version and dependency information,
   and bounded ELF dependency tables. It never executes a discovered
   command to identify it. It caches results under
   `$XDG_CACHE_HOME/luminux/menus.json`. Increment the profile version when
   changing matching rules. The preference file under
   `$XDG_CONFIG_HOME/luminux/menu-preferences.json` has a separate schema.
3. Store and local Debian installs use the existing package worker. A scoped
   APT post-invoke stamp, the dpkg status watcher and launcher change events
   trigger reevaluation. External APT transactions are visible through
   dpkg and launchers. A changed desktop entry, binary or owning package
   invalidates cached capabilities. Missing launchers disappear from the
   list, preserving opt-outs for a later reinstall.
4. GTK and Qt inspect the actual window at launch, including apps the
   inventory has never seen. An executable with no desktop entry has no
   independent Store row. Launchers sharing one binary can share its
   opt-out. Ambiguous runtime reports cannot certify an individual launcher.
5. Settings exposes reapply, individual opt-outs and restore. Restore
   disables menu adaptation and clears opt-outs. Apps with a native
   export can still use the desktop.

## Window controls

The native Wayland session supplies Cutefish controls independently of
global menu export. The compositor negotiates individual surfaces at
runtime. There is no package patch, extra service, permission or per-app
binary rebuild for window controls.

| Client | Behavior and boundaries |
| --- | --- |
| Standard Wayland windows, including Qt | Keep Cutefish’s existing xdg-decoration handling. |
| GTK 3 and GTK 4 | The [server-decoration adapter](ci/cutefish-decoration-kde.cpp) tracks each surface, applies changes on commit and respects requests for client controls. The GTK 3 module also protects explicitly undecorated windows. |
| GTK header bars | Preserve the app’s widget and click handler. [Cutefish’s renderer](ci/cutefish-controls.h) supplies close, minimize, maximize and restore faces at twice logical resolution, including colored, light, dark, pressed, hover, inactive and disabled states. Open header bars can retain their starting theme until relaunched. |
| Firefox ESR | Request a separate title bar for the session, including web app profiles. No browser profile file is changed. |
| Chromium and Brave | On launch from the managed browser entry, request the system title bar in idle standard profiles that have no explicit choice. The browser’s **Use system title bar and borders** option controls subsequent launches. |
| Packaged Code and VSCodium | On inventory refresh, check the executable and product manifest. Insert only an absent `window.titleBarStyle` default. Close the editor and disable its integration to remove a still-marked default. An explicit setting or profile currently in use takes priority. |
| Other custom interfaces | App-drawn buttons without a standard widget, decoration request or supported profile setting remain app-controlled. Forcing a second frame would duplicate controls. |

The desktop supplies session-local GTK defaults. GTK 3 uses a provider
below the priority of user styles. GTK 4 reads a temporary link to the
session stylesheet only when its usual user stylesheet is absent. Normal
teardown removes that exact link. The CSS targets title buttons only.
No application package, global GTK theme or system browser policy changes.
Existing browser and editor profiles are checked before a write. Invalid,
linked or busy preferences are left alone. If the app was open during an
update, close it and restart the session to retry.

The [interaction workflow](.github/workflows/global-menus.yml) runs on
Debian ARM64 with nested Wayland in PRoot and chroot. It checks real
window geometry, rendered glyphs, application actions and state changes.
The GTK probe adds a frameless window beside a regular window and an
embedded header in one process. The guest uses software rendering.
Physical-device behavior requires a separate check.

## Protocol selection

Use the compositor’s native main menu first, then compatible surface-bound
DBusMenu or GTK models. Importers follow actual focus, including dialogs,
and invalidate commands after model replacement, owner loss or a focus
change. Never use PID alone to identify a window. X11 needs a matching
XID and owner. Cutefish publishes its private XWayland display and
authority in the session runtime directory. Only REAPER's launcher reads
them. The compositor starts XWayland on first use and can stop it on idle.
The rest of the desktop continues to run without a DISPLAY variable.

The GTK 3 client attaches only to a mapped, non-transient GtkMenuBar
without an existing application export. A private object identifies the
bar, associated surface and action group. The shell acknowledges a valid
menu and withdraws it if required actions are lost. Only the acknowledged
bar is hidden. The parser's deferred activation checks the item is still
attached, enabled and usable before calling the GTK command.

Qt’s registrar window number can be a process-local counter on Wayland.
The two ABI-specific plugins query the caller's registration and bind the
export to its actual surface using KDE's appmenu protocol. A missing import
acknowledgement causes a local fallback. Qt itself can hide a native menu
before the acknowledgement. Bundled Qt versions, toolkits overriding
plugin lookup and custom platform themes need independent checks.

### Cockos REAPER

The publisher's Linux SWELL library uses GDK on X11 and draws its own menu.
The Luminux extension reads the main window's attached menu, prepares
submenus through WM_INITMENUPOPUP and exports them through DBusMenu.
It checks the registrar's unique bus owner, the window's XID and the live
menu path before dispatching WM_COMMAND. It removes the non-client menu
height only after Cutefish acknowledges the import. Losing the registrar
restores the original menu. An unknown plugin ABI or incompatible frame
keeps the local interface. The extension is independent of the publisher's
binary and is refreshed when you open the app after a Luminux update.

The [REAPER workflow](.github/workflows/reaper.yml) uses the actual Store
and the Cockos evaluation build on ARM64. Launch it manually with a valid
evaluation or license, or include `[reaper-live]` in a relevant feature
branch commit to opt in. Ordinary changes run the offline Store tests.
The live job exercises File, a nested template and Project Settings,
then opens a temporary project. A playback check looks for distinct
640 Hz left and 1030 Hz right signals in the 48 kHz stereo PCM stream
and silence after stopping. This check ends at the guest audio socket.
Android routing, physical output fidelity and latency need device tests.

## Toolkit matrix

| Family | Route and limit |
|---|---|
| REAPER / SWELL | XWayland, the AppMenu registrar and a per-window DBusMenu extension. Separate plug-in windows retain their own controls. |
| Native Cutefish | Existing main-menu protocol. The application owns commands, labels and state. |
| GTK 3, wxGTK 3 | Per-window GtkMenuBar conversion, or an existing GMenuModel. No toolbar removal. |
| GTK 2 | No GTK 3 module injection. Requires a separate X11 exporter and XWayland session. |
| GTK 4, libadwaita | Only application-provided menu models can be imported. Header bars and popovers remain local. |
| Qt 5, Qt 6, KDE | Native QMenuBar and DBusMenu with a verified surface. QML or client-drawn controls may remain local. |
| LibreOffice Writer and Calc | GTK 3 VCL and any menu the document exports. A shared soffice process does not identify a document. |
| Electron | An existing window-specific export may work. A hidden, web-rendered or absent application menu cannot be inferred. |
| Firefox ESR, Firefox derivatives | XUL and web content stay local. A GTK file chooser supplies no browser commands. |
| Chromium, Brave | Some builds expose desktop menus. Preserve custom browser controls and renderer isolation. |
| Java Swing, JavaFX | A compatible application-side exporter is required. Styling with GTK is insufficient. |
| egui and other custom UIs | Source integration needs explicit command and state access. See the editor matrix below. |
| AppImage, Flatpak | Respect the bundled toolkit and existing sandbox bus permissions. No overrides to confinement. |
| Windows through Hangover | No verified mapping from a Win32 menu to the nested Wayland surface. Preserve local behavior. |

The Settings labels reflect the evidence available to this session.
**Native** identifies a Cutefish client. **Partially integrated** includes
candidate routes pending import or command verification, with the reason
shown beside the status. **Fully integrated** requires the GTK client to
report command dispatch after tree validation and local bar removal. This
is evidence for the last observed window, not an audit of every plugin.
**Integration failed** describes a missing module, timeout, failed export
or withdrawal. **Unsupported** includes disabled adaptations with an
explicit reason. A fresh session discards runtime evidence.

## ArtCraft editor matrix

| Editor | Pinned release | Source adaptation |
|---|---|---|
| PhotoCraft | 0.25.0 | NativeMenu and command model |
| VectorCraft | 0.27.0 | NativeMenu and command model |
| TextureCraft | 0.7.4 | NativeMenu and command model |
| MaterialCraft | 0.5.0 | NativeMenu and command model |
| PdfCraft | 0.23.2 | NativeMenu and command model |
| DesignCraft | 0.23.0 | Editor-specific command tree |
| LightCraft | 0.24.0 | Editor-specific command tree |
| EffectCraft | 0.27.0 | Editor-specific command tree |
| FilmCraft | 0.21.1 | Editor-specific command tree |
| AniCraft | 0.4.0 | Immediate-mode menu branches |

These are the baseline versions. The Store installs the official Debian
package and checks a signed catalog for a separately reviewed ARM64 editor.
The publisher's binary stays intact. New package versions can reuse the
same editor when the executable digest is identical. A new executable
requires a new build and verification. Unsupported releases open with the
publisher interface. The live status remains conservative even after
the editor acknowledges a command. See
[editor-specific behavior](ci/artcraft-menus.md), [source pins](ci/artcraft-pins.json) and
[license details](THIRD_PARTY.md#cutefishos-compatibility-preview).

## Upstream choices

The [26.12 GTK module](https://github.com/rilian-la-te/vala-panel-appmenu/tree/34d3989de4ea9f24624d5f7634693f1d80da3ba1/subprojects/appmenu-gtk-module)
contains Wayland platform backends. Debian 13's packaged 25.04 module
also has Wayland code. Neither version number proves compatibility.
The upstream module can suppress a local bar on seeing a registrar.
Luminux uses its parser and defers suppression until the native importer
acknowledges a usable tree. The upstream glib translator is built in the
comparison workflow. A separate [GMenu proxy](https://invent.kde.org/plasma/plasma-workspace/-/tree/master/gmenu-dbusmenu-proxy)
would duplicate Cutefish’s GTK importer. Its existing DBusMenu consumer
also avoids adding a second libdbusmenu client or registrar.

[Plasma Integration](https://invent.kde.org/plasma/plasma-integration)
supplies many platform theme features beyond menu association. The
[Cutefish Qt theme](https://github.com/cutefishos/qt-plugins/tree/cd204c6691456d5badbf57ffe03d4f03e7f368cd/platformtheme)
alone does not resolve Qt's per-process window numbers. The plugins
preserve the existing theme. [Electron menus](https://www.electronjs.org/docs/latest/api/menu)
are application-controlled. AT-SPI can inspect accessible controls, but
cannot generally reconstruct opaque commands, current targets or complete
shortcut semantics. No permanent accessibility monitor is installed.

## Verification

Use [AppMenu upstream](.github/workflows/menu-upstream.yml) for backend
comparison and [the X11 importer test](.github/workflows/menu-x11.yml)
for L3afpad. [Desktop interactions](.github/workflows/global-menus.yml)
use the real display bridge and a disposable Debian install in each runtime.
Inspect the screenshots alongside action logs. A mapped window, import
request, keyboard shortcut or changed pixels alone cannot prove integration.
The [editor job](.github/workflows/artcraft-source.yml) selects one source
revision per run and compares against the publisher package.
The [Store delivery job](.github/workflows/editor-store.yml) starts separate
Debian 13 installations, clicks the real Store's Install and Open controls
and tests policy rollback and migration through the desktop account.
A host test driver relays the request to the same package worker Android
uses. The production [release job](.github/workflows/editor-release.yml)
repeats those interactions against the public catalog. Neither runs Android
or emulates an Exynos GPU.

For a release, repeat with a clean and an upgraded S25 FE guest, record
the app and package versions, resolution, refresh rate, renderer and
PRoot or chroot mode. Compare frame times with automatic integration on
and off. Switch two documents from one process rapidly, open nested menus,
toggle checked items, edit shortcuts, change the active document, close an
unsaved file, cancel its dialog, and restart the exporter and session.
Record both the desktop and any local menu. Hardware measurements and
application command evidence remain separate from Android package tests.

### ARM64 measurements

[Debian 13 upstream comparison](https://github.com/Ragnarok93/Luminux/actions/runs/53098673818)
ran 28 upstream tests each on Wayland and X11. The additional 16 runs
used Geany 2.0-2 with and without a test registrar. AT-SPI queried the
height of the local bar once per case. The action probe bound the
advertised object to its owner and sent Quit to a disposable editor.

| Environment | Debian 25.04 | Upstream 26.12 |
|---|---|---|
| Wayland on labwc | No export. The registrar hid the 26 px local bar. | No export. The local bar remained 26 px. |
| Wayland on Mutter with gtk_shell1 | No export. The registrar hid the 26 px local bar. | 38 actions and successful Quit. The registrar reduced the local bar from 26 to 0 px. |
| XWayland on labwc | 38 actions and successful Quit. The registrar reduced the local bar from 25 to 0 px. | Same outcome. |
| Xvfb | 38 actions and successful Quit. The registrar reduced the local bar from 25 to 0 px. | Same outcome. |

The older module logged a failed GDK Wayland window assertion in both
Wayland environments. In the 26.12 Mutter run, the working Quit action
was on the menu object path. Looking it up only on the window action
path would miss it. These are exporter tests outside Cutefish.

[Cutefish importer and L3afpad](https://github.com/Ragnarok93/Luminux/actions/runs/53102499481)
ran in Xvfb on ARM64. The tree was observed at the first 25 ms poll on
both initial import and recovery. The test changed Word Wrap, opened a
real file chooser, and verified restored bar pixels after importer exit.
The original and restored frames were byte-identical. Ctrl+O opened the
dialog again after reconnection. In the same test, Geany's Tools → Reload
Configuration command replaced two Python templates in succession.
The old menu group subscriptions ended while the importer was running.
This exercises the importer in isolation from the desktop.

A separate x86-64 development host had 57 graphical launchers and no
guest dpkg database. Seven forced inventory rebuilds had median 90.86 ms.
Thirty incremental scans had median 5.75 ms. Thirty session policy
preparations had median 0.44 ms. Timings use the in-process monotonic
clock and exclude interpreter startup. These measurements do not estimate
Android frame time, power, or presentation overhead.

The [two-surface test](ci/artcraft-protocol/README.md) uses the real
Cutefish main-menu server and the ArtCraft transport. With a 4 KiB socket send buffer
request the ARM64 run measured 0.068 ms for four rows and 24.121 ms
for 4,096. On Debian 13 x86-64, 21 runs with libwayland 1.23.1 gave
medians of 0.140 ms and 25.557 ms respectively. These include no rendering, editor
commands or Android transport. They measure the cost of building the
initial tree, not steady-state frame time.

### Nested Cutefish interaction results

[The first GTK interaction pass](https://github.com/Ragnarok93/Luminux/actions/runs/53102135440)
used 1280 × 720 Debian 13 ARM64 desktops on a software renderer. Both
PRoot and chroot ran Geany 2.0-2 from an actual locally reviewed Debian
package. The GTK startup module and the importer removed 24 pixels of
menu space, opened File → New (with Template), and dispatched File → Open
to a new dialog. The desktop menu returned to Terminal after the editor
closed. L3afpad opened its own file chooser. Cutefish Terminal created
and closed tabs in the second of two windows, and returned to the first
shell. The Settings test searched for FeatherPad and verified global and
individual policy changes in the persisted and live profiles.

Writer and Calc opened their File menus in the desktop bar. GTK 4 Text
Editor and VSCodium retained their own controls. Document markers were
saved and read back. Firefox ESR opened its local application menu.
Chromium opened its desktop File menu in chroot. The protected Chromium
and VSCodium tests require browser namespaces and were skipped in PRoot.
The full job failed on the Qt editors. TEA's second process exited and
FeatherPad's Qt 6 acknowledgement failed. The Qt clients and tests were
changed subsequently. Check later runs separately.

After the session, the test removed Geany, repeated local package review
and installation, and checked the opt-out, restore and original launcher
bytes. In that disposable PRoot guest with 29 launchers, the first sync
took 246.71 ms. Seven warm scans had median 69.15 ms and seven prepare
calls had median 63.0 ms. Each invocation includes starting PRoot and
Python. Inventory runs in a worker. Prepare runs once before desktop
clients start. These times do not measure chroot or Android rendering.

[PhotoCraft 0.25.0 in both runtimes](https://github.com/Ragnarok93/Luminux/actions/runs/53101927226)
showed the publisher's menu in the window and the separately compiled
editor's menu in Cutefish. The toolbar and document tab moved up 32 px.
The File and Open Recent popups rendered while a CPU-rendering notice was
open. New was disabled and the attempted click produced no activation.
The relaunch through first buffer took 3.759 s in PRoot and 3.509 s in
chroot, including previous process exit and a policy change. The runner
had no Xclipse hardware. This initial run did not verify command execution.

[The ARM64 desktop rerun](https://github.com/Ragnarok93/Luminux/actions/runs/53103656811)
passed in PRoot and chroot. With integration off, the Qt editors used
their own File popups. With integration on, the toolbars in TEA (Qt 5)
and FeatherPad (Qt 6) moved up 20 and 19 px respectively. Both clients
logged the actual DBusMenu Open click. The file dialogs appeared, closed
and returned to editable documents. The tests also read back Writer and
Calc documents after selecting the desktop File → Save command. Chromium
in chroot opened a tab from the desktop File menu and returned to the
test page. Both VSCodium profiles used local controls and saved edits.
No renderer sandbox was disabled. In the PRoot inventory run with 29
launchers the first sync took 252.02 ms. Warm sync and prepare medians
were 71.35 and 64.88 ms including interpreter and PRoot startup.

[The first complete editor build matrix](https://github.com/Ragnarok93/Luminux/actions/runs/53102499479)
compiled all ten editors and tested them against their publisher versions
in nested Cutefish. Eight editors received a selected command and changed
the application window in both runtimes. These included New Document in
DesignCraft and VectorCraft, Open Project in FilmCraft and EffectCraft,
New Library in LightCraft, a new animation in AniCraft, a blank document
in PdfCraft and New Project in TextureCraft. TextureCraft retained a
mode label in the former menu strip. PhotoCraft and MaterialCraft showed
disabled actions on startup. The initial matrix failed. Subsequent changes
test the actual startup sheets and the amount of room regained in
TextureCraft. Editor events in Settings record a server round trip and a
current selection separately. Neither event alone proves a command had
its intended effect.

The Firefox ESR 153.9.0esr-1~deb13u1 toolbar and popup were visible in
both runtimes. The local test document rendered in chroot. Inspection
of the PRoot screenshot revealed a crashed tab, even though the
application-menu check passed. The regression test now opens the same
local document in two clean profiles with menu adaptation disabled and
enabled. Chromium and Electron tests require the existing protected
browser session. The test suite never relaxes browser isolation to
obtain an interaction.

### ARM64 App Store verification for the first approved catalog

The candidate runs used a local, signed test feed with a disposable key
and the real Cutefish Store on Debian 13 ARM64. Each test started with
a clean guest, clicked Install and Open, disabled integration, removed
only the separate editor, and re-enabled integration on the existing
publisher installation. Both PRoot and chroot preserved the publisher
executable and reopened the adapted editor. The tests required a native
File popup, an activation on the selected item and a changed application
window. The captured results were reviewed alongside the activation logs.

| Editor | Command and result in both guests | Compressed download | Executable |
|---|---|---:|---:|
| [PhotoCraft](https://github.com/Ragnarok93/Luminux/actions/runs/53184758782) | New opened the document dialog | 141.4 MiB | 351.5 MiB |
| [VectorCraft](https://github.com/Ragnarok93/Luminux/actions/runs/53185341082) | New opened the document dialog | 116.1 MiB | 306.8 MiB |
| [FilmCraft](https://github.com/Ragnarok93/Luminux/actions/runs/53183740184) | Open Project opened the picker | 64.1 MiB | 133.7 MiB |
| [LightCraft](https://github.com/Ragnarok93/Luminux/actions/runs/53183740184) | New Library opened the naming dialog | 80.0 MiB | 178.7 MiB |
| [EffectCraft](https://github.com/Ragnarok93/Luminux/actions/runs/53183740184) | Open Project opened the picker | 54.9 MiB | 146.6 MiB |
| [DesignCraft](https://github.com/Ragnarok93/Luminux/actions/runs/53183740184) | New Document opened the preset dialog | 99.7 MiB | 216.4 MiB |
| [PdfCraft](https://github.com/Ragnarok93/Luminux/actions/runs/53183740184) | New blank PDF created a document | 85.9 MiB | 214.6 MiB |
| [AniCraft](https://github.com/Ragnarok93/Luminux/actions/runs/53183740184) | New opened a canvas and timeline | 27.3 MiB | 70.1 MiB |
| [TextureCraft](https://github.com/Ragnarok93/Luminux/actions/runs/53183740184) | New Project opened project settings | 52.2 MiB | 114.6 MiB |
| [MaterialCraft](https://github.com/Ragnarok93/Luminux/actions/runs/53183740184) | Open opened the picker | 52.2 MiB | 114.2 MiB |

PhotoCraft also opened the nested Open Recent menu. Its run included a
separate VectorCraft job that stopped for license review. The linked
VectorCraft rerun passed after choosing the pinned dependency's MIT option.
The [publisher lifecycle run](https://github.com/Ragnarok93/Luminux/actions/runs/53182578217)
exercised a stale baseline, an AniCraft upgrade, removal and reinstallation,
repository opt-out, holds and local imports. Once the publisher repository
was enrolled, reusing the verified download avoided a second 40 MB transfer
for AniCraft. The sizes above exclude the original package, small metadata
files, transient staging space and any user data.

The CI desktops used software graphics at 1280 × 720. The command tests
cover specific interactions. They do not establish full plugin coverage,
on-device frame pacing or performance on Xclipse.
