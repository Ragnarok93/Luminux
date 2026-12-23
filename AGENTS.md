# Luminux contributor and agent guide

These instructions apply throughout this repository. Read the nearest applicable
`AGENTS.md` and the relevant code before changing a component. The requirements
below describe the intended product. Treat a feature as working only when the
implementation and test evidence support that claim.

## What we are building

Luminux repurposes Android smartphones as fully functional Linux desktop PCs.
A user should be able to connect a monitor, keyboard and mouse, open one Android
app, work in Linux applications, and return later to their files and settings.

- Deliver a standalone Android app that handles setup, display, input and session
  management. Normal use must not require Termux, Termux:X11, a separate viewer,
  ADB, a PC or pasted shell commands.
- Keep Luminux **distro-agnostic**. Users choose their Linux distribution and
  runtime independently. CutefishOS is the first reference distribution. Its
  availability must never gate setup, installation or launch of another distro.
- Support **rootless PRoot** and **rooted chroot** as first-class options for
  every supported distribution. Root is optional for Luminux. A user without
  root must be able to install, run and manage a full graphical desktop.
- After setup, launch or reconnect to the user's chosen installation directly.
  Keep the installation switcher, management and recovery controls accessible
  even if the selected desktop fails.

## Distribution and runtime choices

### Distribution support

- Offer a catalog of verified ARM64 images and a way to import a compatible
  Linux root filesystem (rootfs) archive. Do not require a catalog entry for
  custom imports. Show the source, architecture, verification status and known
  limitations before installation. Distinguish tested images from custom imports.
- Define each distribution in a profile covering image metadata, integrity
  checks, package manager, user setup, desktop packages, launch command and
  update procedure. Allow a custom desktop command for imported systems. Keep
  package names, paths and init assumptions out of shared UI and runtime code.
- Check that CutefishOS packages can be obtained or built for ARM64 and legally
  redistributed before offering an image. If unavailable, explain why and keep
  other distributions usable.
- Give each installation its own identity, rootfs, runtime choice, settings and
  session state. Allow the same distro in both modes as separate installations.
  Never silently reuse a writable rootfs across modes or change its ownership.
  Preserve the source when migrating or restoring user data.

### Runtime behavior

Use a shared interface for compatibility checks, installation, launch, status,
reconnection, shutdown, backup, restore and removal. Keep the Android manager
and distribution profiles independent of how a runtime implements each action.

- **PRoot (no root required).** Run under the Android app's identity. The entire
  workflow, including setup, updates, diagnostics and cleanup, must work without
  invoking `su`, requesting root, making privileged mounts or requiring ADB.
  Guest root inside PRoot grants no Android privileges. Check that the runtime
  works on the device before downloading a large image.
- **chroot (root required).** Request existing, user-authorized root only after
  the user selects this mode. Keep privileged operations scoped to the chosen
  installation. On denial or revocation, preserve its files, explain how to
  recover and offer a separate PRoot installation. Never attempt to acquire
  root independently or weaken Android security settings.
- **Both modes.** Share the Android kernel and target native ARM64 execution.
  Probe graphics, audio, filesystem semantics, device access and service
  requirements for the selected combination. Explain limitations before setup
  and offer working alternatives. Never change the distro or runtime silently.
  Record compatibility per image version, runtime and device. One successful
  combination does not establish support for the others.

## Desktop and runtime requirements

1. **Setup.** Check architecture, permissions, storage capacity and filesystem
   capabilities before writing. Show the download and installed sizes, progress,
   cancellation and retry. Verify catalog image authenticity and integrity before
   extraction. For imports, check any supplied trusted digest, reject mismatches
   and require explicit trust for unverified sources. Never run imported setup code
   with Android host privileges. Stage changes so interrupted operations leave saved work intact.
2. **Sessions.** Track installation, session and display state separately. Confirm
   desktop readiness through a working display connection. Reopening the app must
   not start a duplicate session. Distinguish disconnecting the display from stopping
   Linux. Reconcile actual processes and mounts after app death or reboot.
3. **Desktop use.** Support the phone screen and external monitors, resolution and
   scale changes, keyboard shortcuts, pointer capture and release, scrolling,
   right-click, touch, audio and network access. Handle docking and unplugging
   without discarding work. Make clipboard and host file sharing explicit.
4. **Graphics.** Target hardware acceleration. Detect the actual renderer in the
   Linux session and expose it in diagnostics. Report software rendering and its
   cause clearly. Android GPU availability alone does not prove acceleration in Linux.
5. **Storage.** Let users choose internal storage or compatible microSD media for
   the Linux filesystem. Verify permissions, links and guest ownership semantics
   under the selected runtime. If removable storage cannot host a working rootfs,
   offer internal storage and explain which files can still live on microSD. Offer
   2, 4, 6, 8, 10, 12 or 16 GB of internal Android storage for caching. Keep this
   separate from RAM and swap. Clearing the cache must never erase user data.
   Test low space, missing media, removal during use and safe reconnection.
6. **Memory and power.** Give Linux as much usable memory as Android can sustain.
   React to observed memory pressure, trim disposable caches and preserve headroom
   for the host. Measure startup, sustained responsiveness, memory, thermal behavior
   and Android process kills on hardware before setting defaults.

## Android UI design contract

Every Android screen, including setup, settings, errors and recovery, must follow
**Material 3 Expressive and Samsung One UI 9**. Use Material for component behavior,
theming and motion, and One UI for hierarchy, reachability and grouping. Keep a
distinct Luminux identity. These rules apply to the Android app and its overlays.
Preserve native Linux desktop conventions inside the session.

- Prefer Kotlin and Jetpack Compose Material 3 for new Android UI. Centralize color,
  shape, spacing, typography and motion in a shared theme. Support light and dark
  modes, dynamic color where available and a tested Luminux fallback palette.
- Present **Distribution** and **Runtime** as separate setup choices. Offer
  **PRoot (no root required)** by default and **chroot (root required)** by
  explicit selection. Show the selected distro and runtime in the summary. Never
  trigger a root prompt while browsing distributions or opening the manager.
- On phones, place the title and current state in a spacious upper area. Group
  related settings in rounded sections with clear labels, supporting text and
  reachable actions below. Collapse large headers on scroll. Give the next useful
  action visual priority, such as **Install**, **Resume** or **Retry**.
- Adapt to the available window. Use a rail or two-pane settings layout when it
  improves navigation. Preserve selection and focus across resizing, rotation and
  display changes. Keep manager controls out of the Linux workspace when idle.
- Use expressive type, shape and transitions to show hierarchy and changes of state.
  Respect reduced motion, system insets and font scaling. Provide 48 dp minimum
  touch targets, accessible contrast, TalkBack labels, visible keyboard focus and
  complete keyboard navigation. Never convey status through color alone.
- Show measured progress when possible. Explain what failed, what was preserved
  and how to recover. Keep raw logs in diagnostics. Do not ship placeholder actions,
  simulated success states or destructive controls without clear confirmation.

Review against [Material 3 Expressive in Compose](https://developer.android.com/develop/ui/compose/designsystems/material3)
and [Samsung One UI layout guidance](https://developer.samsung.com/one-ui/layout/basic.html).
Check version-specific behavior on One UI 9 and record any unverified details.

## Development phase and builds

- The Android design preview is approved. The current phase covers distro
  installation, interactive terminals in PRoot and chroot, rootless package
  management and experimental graphical sessions. Preserve the
  approved visual design. Distinguish an installed base system, an operational
  shell and a running desktop. Never present sample systems as real.
- Use GitHub Actions for all builds and tests. Keep the workflow usable from
  GitHub on a phone. No local machine, Android SDK or local signing step should
  be required. See [the review instructions](README.md).
- Preserve the application ID `app.luminux.android`, alias `luminux`, certificate
  pin and increasing Android version codes across previews and releases.
  Never generate a fallback key or publish an unsigned or debug APK. Do not
  expose signing secrets to pull requests. Check the verified artifact before
  reporting a build as installable.

## Engineering rules

- Keep Android UI, session orchestration, privileged operations and distribution
  packaging separate. Perform downloads, extraction and process management off the
  UI thread. Make start, stop and cleanup safe to repeat.
- Keep privileges narrow. Run the desktop as an unprivileged Linux user. Neither
  runtime is a security sandbox. Extract archives into an isolated staging
  directory, reject paths or links that escape it and bound expanded size.
  Do not interpolate user input into host shell commands. Expose only required
  host resources. Clean up only processes and mounts owned by the installation.
- Keep user files independent of replaceable system images. Explain the scope of
  reset and removal, offer backup before deletion and test recovery. Redact secrets,
  personal paths and identifiers from diagnostics before user-initiated export.
- Keep changes focused. Record dependencies, versions, sources, licenses and build
  steps for reproducible app and image builds. Respect the repository's [license](LICENSE)
  and upstream redistribution terms. Keep generated images, keys and device logs
  out of version control.

## Open-source engineering references

Use these projects to investigate specific implementation questions. Keep the
standalone app requirement and Luminux design contract intact. These references
do not require installing companion apps or adding Windows game support.

| Project | What to study for Luminux |
| --- | --- |
| [PRoot](https://github.com/proot-me/proot) and [Termux's Android fork](https://github.com/termux/proot) | Rootless path translation, guest identity, Android compatibility and limitations. |
| [PRoot-Distro](https://github.com/termux/proot-distro) | Distribution-independent installation, archive imports, named environments and backup/restore. |
| [Linux Deploy](https://github.com/meefik/linuxdeploy) | Rooted chroot setup, filesystem options and service lifecycle. Recheck assumptions on modern Android. |
| [DroidDeck](https://github.com/Droid-Deck/DroidDeck) | Standalone rootless setup, runtime provisioning and entry into a graphical Linux desktop. |
| [Termux:X11](https://github.com/termux/termux-x11) | Android X server integration, display connections and input handling. |
| [GameNative](https://github.com/utkarshdalal/GameNative) | Compatibility reporting, configuration profiles and GPU driver integration. |
| [Winlator](https://github.com/brunodev85/winlator) | Per-environment graphics options, launch shortcuts and input configuration. |

Before adapting code or shipping binaries, identify the exact upstream revision,
check the licenses of the relevant files and bundled components, and document
attribution, source and redistribution obligations. A reference is not approval
to redistribute its assets, runtimes or third-party packages.

## Verification before claiming support

Use the Galaxy S25 FE (Exynos 2400, Xclipse 940, 8 GB RAM) as the primary test
device and the Galaxy S20+ (Snapdragon 865, Adreno 650) for the docked mini PC
and microSD workflows. These are validation targets. Select features by detected
capabilities and keep device-specific workarounds isolated.

- Run the relevant build, lint and automated tests available in the checkout.
  Document actual commands as tooling lands. Add regression tests for changed
  behavior, especially failed installs, denied privileges and interrupted sessions.
- Exercise CutefishOS and at least one unrelated distribution with a different
  package manager in **both** PRoot and chroot. Record each result separately.
  If an image is unavailable, mark it blocked and use another distro to continue
  cross-distro testing. Include a custom import without a catalog profile.
- On an unrooted device, complete the full PRoot workflow with no root prompts
  or privileged helper calls. On a rooted device, verify PRoot still runs
  unprivileged, then test chroot with access granted, denied and revoked.
  Verify that updating or removing one installation leaves the others intact.
- For UI changes, inspect compact and expanded layouts in light and dark themes
  with large text. Exercise touch, keyboard, mouse and accessibility navigation.
  Attach screenshots or describe what remains unverified.
- For end-to-end validation, install from a clean state, launch a graphical Linux
  application, create and save a file, undock and reconnect, stop the session and
  restart it. Verify the file survives, input and audio recover, and shutdown
  leaves no orphaned processes or mounts. Repeat after an interrupted update.
- Report the revision, device, Android version, distro and image version, runtime,
  root availability, storage location, renderer, tests run, results and gaps.
  Keep plans, host tests and physical device results distinct. Update the
  [README](README.md) when user-facing setup or demonstrated compatibility changes.
