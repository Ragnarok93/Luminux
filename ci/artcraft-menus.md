# ArtCraft menus on Cutefish

The existing ARM64 publisher packages render Linux menus in egui. A GTK module cannot inspect those widgets. The Luminux source adapters use Cutefish's existing `cutefish_main_menu_manager_v1` on each editor's own Wayland connection. They do not simulate keyboard shortcuts or register menus by PID.

The Store keeps the publisher package. The Android app supplies the launcher,
per-user installer and verification key. A compatible editor is delivered as a
separate, unofficial ARM64 build after review. No installer compiles Rust or
changes installed executables on the phone.

## Existing installations and updates

1. Start a new native Cutefish session. The Store icon and package watcher
   refreshes the launcher aliases and menu inventory. The user can force a
   refresh in App Integration. Disabled apps and untrusted desktops do not
   fetch editors.
2. The [delivery worker](../app/src/main/assets/artcraft_delivery.py) checks the
   installed ARM64 packages for the ten known IDs. It coalesces package
   notifications, caches a verified index for up to six hours and can work
   from a signed index offline. It checks scalar and SIMD half-precision CPU
   support for LightCraft and EffectCraft. Unsupported hardware keeps the
   publisher executable.
3. The worker verifies the catalog signature with the Luminux public key
   and matches the publisher executable by SHA-256. It prefers the exact
   version. An identical executable repackaged with a new version may reuse
   the same build. Neither the version nor a receipt alone grants trust.
4. Only the matching archive is fetched. A size check and checksum precede
   extraction of three regular files into a per-user staging directory. The
   worker checks the ELF, byte count, SHA-256, installed package and current
   preference before committing the active receipt. Interrupted transfers
   leave the original in place. A later refresh removes obsolete editor
   directories after activation or package removal.
5. On launch, the [supervisor](../app/src/main/assets/artcraft_launch.py)
   checks the publisher and adapted bytes again and applies the existing
   graphics, font and model settings to this process. The foreground launcher
   never waits for a download. Close and reopen the editor once it is ready.
   The original remains available under `/usr/bin` and owns all APT updates.
   Local package imports keep their package-management choices. Their executable
   must pass the same digest check to use a reviewed build.

## Review and publication

[Store CI](../.github/workflows/editor-store.yml) runs a daily changed-release
check. The tracker verifies the publisher's signed ARM64 Packages index,
GitHub release and tag, exact Debian package, license, toolchain, Cargo lock,
framework revision, resource pins and patch compatibility. Only data for changed
editors passes to isolated build jobs. A moving tag, changed asset at the same
version or unsupported source change requires review. Unchanged executables
need no editor rebuild. Runtime launcher changes apply independently of these
builds.

Use **Run workflow** with `changed`, `suite` or a single editor ID. The first
suite run uses the committed pins. Scheduled jobs compare with an existing
authenticated catalog and fail closed when it cannot be verified. A matching
cache restores only a compiled candidate and its build record. The source job
reconstructs and checks the exact inputs and notices.

The candidate test uses an ephemeral signing key and local transport in a
disposable guest. It installs the upstream release through the real Store,
opens the publisher build, enables migration on an existing installation,
reopens from the Store, and checks menu events and actual application frames.
Both Debian ARM64 PRoot and chroot must pass. In either case the installer
uses the app-UID PRoot worker. A host driver relays the request and status
files in place of the Android service.

Review the associated `AppStore-captures-<editor>` frames, action logs,
notices, corresponding source and the immutable `Reviewed-input-<editor>`
artifact. Record the approved artifact in `ci/editor-approvals.json`, keyed by
editor. Each object contains the integer workflow `run` and artifact `id`,
the 40-character Git revision `revision` and the artifact ZIP digest
`sha256` without a prefix. Keep approvals for other editors. Never record a
failed or unreviewed candidate. Approvals alone do not trigger an APK build.

The [main release workflow](../.github/workflows/editor-release.yml) verifies
the exact reviewed ZIP, job results, source archive, editor archive and test
receipt. A trusted runner signs only the domain-separated index. The build and
test jobs receive no signing credentials. The release publishes source and
editor archives together, verifies the uploaded digests, then changes the
catalog and tests the public download in both desktops. The catalog preserves
earlier approved versions. To replace a faulty build, approve a corrected
artifact for the same version. Per-app disable takes effect on the next launch.

## Pinned editors

[Source pins](artcraft-pins.json) include the full Storytold editor and craft-libs commits and a SHA-256 of every upstream Cargo.lock. [Store releases](../app/src/main/assets/artcraft.py) pin the matching Debian packages. The table describes the code path selected by source inspection, without making a runtime compatibility claim.

| Editor | Store version | craft-libs revision | Linux menu input and command path |
| --- | --- | --- | --- |
| PhotoCraft | 0.25.0 | a7a019e1 | PhotoCraft menu model, desktop layout, NativeMenu and FireSource::Menu |
| VectorCraft | 0.27.0 | 98f178f2 | craft-menu layout and NativeMenu |
| PdfCraft | 0.23.2 | 9888a585 | Older craft-menu driver without Opened, Heading and Mixed |
| TextureCraft | 0.7.4 | 6086036b | NativeMenu with the editor's keymap and click handling |
| MaterialCraft | 0.5.0 | b8c29958 | NativeMenu before Mixed was available |
| DesignCraft | 0.23.0 | 4b2db883 | Editor menu_tree, recent_items and activate_native |
| LightCraft | 0.24.0 | ef61dfcc | Editor menu_bar, native_command_policy and run_native_command |
| FilmCraft | 0.21.1 | a4db7995 | menu_items_with_focus and activate_native |
| EffectCraft | 0.27.0 | a754ce61 | NativeNode, build_now and activate |
| AniCraft | 0.4.0 | ab3f6a76 | Engine registry and the editor's immediate-mode menu branches |

AniCraft also locks craft-xfl and craft-xml to ac3014720fcd6be775fcb45f18463cc8ef5657cf. It has no craft-menu dependency at this version. Its adapter instantiates the original menu functions against a second renderer so that workspace, document, plug-in and other view commands re-enter editor code. Onion Skin Options opens the original controls in an editor window. Recent-file actions occupy a submenu for each entry. DesignCraft and LightCraft depend on craft-menu but expose their own menu models, which the adapters use directly.

## Build and guest test

[The ARM64 workflow](../.github/workflows/artcraft-source.yml) checks the pinned source, patch application and locked workspace metadata for all ten editors on relevant pushes. Only PhotoCraft proceeds to a full diagnostic build and GUI probe by default. The dispatch input selects any single editor or `suite` for all ten, with a separate runner for each editor. On the feature branch a source change with `[artcraft-suite]` in the commit message also requests this full matrix. To run a smaller group on that branch, specify the pinned editor IDs in the commit message, for example `[artcraft:vectorcraft,pdfcraft]`. The job checks out the exact [Storytold](https://github.com/storytold) source and [Cutefish protocol](https://github.com/cutefishos/cutefish-compositor/blob/1140e1204f21f9ba75d1221a5c87db1da2d8cf66/protocols/cutefish-main-menu-v1.xml), rejects a dirty checkout, verifies pins and checks patch applicability before changing the disposable copy. Cargo retains the publisher's locked third-party dependencies. Only the local path crate and the direct dependencies used by adapters are added.

For a self-built test on an ARM64 build machine with the workflow dependencies, run the following from a clean Luminux checkout. Use fresh destinations for each build.

```sh
name=photocraft
git clone --no-checkout https://github.com/storytold/"$name".git editor
git -C editor checkout --detach "$(jq -r --arg name "$name" '.[$name].source' ci/artcraft-pins.json)"
git clone --no-checkout https://github.com/cutefishos/cutefish-compositor.git compositor
git -C compositor checkout --detach 1140e1204f21f9ba75d1221a5c87db1da2d8cf66
if [ "$name" = vectorcraft ]; then
    git clone --no-checkout https://github.com/storytold/craft-fonts.git craft-fonts
    git -C craft-fonts checkout --detach "$(jq -r .vectorcraft.fonts ci/artcraft-pins.json)"
    python3 ci/artcraft-source.py vectorcraft editor --fonts craft-fonts
    export CRAFT_FONTS_DIR="$PWD/craft-fonts" CRAFT_FONTS_REQUIRED=1 VECTORCRAFT_PACKAGED=1
fi
python3 ci/artcraft-source.py "$name" editor --protocol compositor/protocols/cutefish-main-menu-v1.xml
(cd editor && cargo +1.100.0 test --locked -p luminux-artcraft-wayland)
(cd editor && cargo +1.100.0 build --locked -p "$name" --bin "$name")
python3 ci/artcraft-bundle.py "$name" editor "editor/target/debug/$name" overlay
```

LightCraft and EffectCraft use gemm-f16. Their ARM64 diagnostic jobs verify scalar and SIMD half-precision CPU support before enabling FP16 instructions. The runtime checks both capabilities before selecting those two editors.

The overlay is for the disposable test guest. Its receipt pairs a locally built ELF with a package digest and protocol. It does not certify functional correctness or authenticate a downloaded build. The test harness stages the overlay alongside the real Store install and pins that local build in its temporary launcher. It uses the existing chroot and PRoot fixtures, the nested compositor, real pointer input, Wayland activation events and actual display frames. It captures a publisher launch with integration disabled, then a source editor with integration enabled. The PhotoCraft probe also targets File → Open Recent and File → New. Inspect the captures for the disappearance of the original menu strip, preservation of controls and the command result. Timing in the log includes the previous process exiting, policy change and startup. It is not a frame-rate measurement.

## Trust and rollback

VectorCraft 0.27.0 and PdfCraft 0.23.2 find runtime assets relative to their executable. The approved overlay retains the package's fonts and OCR models through the upstream `VECTORCRAFT_FONTS_DIR` and `PDFCRAFT_MODELS` variables. Explicit user settings take priority. The build pins the [VectorCraft release font manifest](https://github.com/storytold/craft-fonts/blob/16bbfc3d451fad51971ca3f2a28c1e69e279b67c/fonts/manifest.txt), verifies its font digests and checks for license files. Retain OFL-1.1 notices for embedded fonts and the [upstream attribution](https://github.com/storytold/craft-fonts/blob/16bbfc3d451fad51971ca3f2a28c1e69e279b67c/ATTRIBUTION.md) with any redistribution. The test guest checks the packaged font folder fingerprint or both upstream OCR model hashes. These checks cover resource selection only.

The diagnostic overlay uses a test-only launcher pin. A production session
always uses the signed catalog and per-user installer described above.
The APK does not contain the ten editor binaries.

At runtime the editor checks the real winit handles, protocol advertisement, supported menu data, an initial enabled action and a server round trip before replacing local menus. A private event queue services the editor's own surface. The worker waits for Wayland input or a local state change. It retains no global registrar or process lookup. Command objects and parameters stay in process. Revision checks discard queued selections after menu replacement. Failure to install preserves the regular UI. Loss of the private exporter restores it on a subsequent UI pass when the connection itself survives. A dead compositor connection can terminate the application and requires relaunch.

## Remaining validation and licensing

- Validate each editor's entire menu, shortcut bindings, dynamic rows, custom plug-ins, document switching, unsaved prompts and modal state on an actual ARM64 session before enabling a build. The initial protocol round trip confirms server processing only. Recheck keyboard navigation, accessibility and behavior after focus changes. The wire protocol exposes off, checked and mixed, without a distinct radio glyph or modifiers on activation. Desktop shortcut handling stays in the editor.
- The adapters cover the editor's main winit surface. Additional independently created top-level surfaces need separate installations. X11, XWayland, unsupported shells and publisher-only installations keep their own menus. Editors with bespoke toolbars may retain a title or control strip. Performance on Exynos and Xclipse has not been measured. Verification reads both executable files once per adapted launch. The older editor models refresh on menu activity and at most once per 150 ms of active UI frames otherwise.
- Storytold editor and [craft-libs](https://github.com/storytold/craft-libs) source use MIT or Apache-2.0. The patches retain the MIT notices. The Cutefish protocol is from a BSD-3-Clause project. See [the notices](artcraft-upstream-notices.txt). The local bridge uses libwayland-client and wayland-scanner (MIT), raw-window-handle 0.6.2 (MIT, Apache-2.0 or Zlib) and Luminux code under GPL-3.0-or-later.
- Before redistribution audit the exact build's transitive dependencies, codecs, fonts, artwork, names and corresponding-source obligations. Keep all required licenses and source with any approved distribution. Never apply these source patches to installed binaries.
