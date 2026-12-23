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
- Start with a native ARM64 Linux userspace in a chroot on the Android kernel.
  Target CutefishOS first. Verify that the ARM64 packages can be built or obtained
  and redistributed before promising an image. Keep distribution-specific package
  lists, setup and session commands separate from the Android manager.
- Use existing, user-authorized root access for the chroot. Explain this prerequisite
  before installation. If access is unavailable or revoked, preserve the installation
  and offer a useful recovery action. Never attempt to obtain root or weaken Android
  security settings.
- After setup, open the desktop directly or reconnect to the existing session.
  Keep management and recovery controls accessible even if the desktop fails.

## Desktop and runtime requirements

1. **Setup.** Check architecture, permissions, storage capacity and filesystem
   capabilities before writing. Show the download and installed sizes, progress,
   cancellation and retry. Verify image authenticity and integrity before extraction.
   Stage changes so an interrupted install or update leaves saved work intact.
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
   the Linux filesystem. Preserve Linux permissions, links and ownership. Offer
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

## Engineering rules

- Keep Android UI, session orchestration, privileged operations and distribution
  packaging separate. Perform downloads, extraction and process management off the
  UI thread. Make start, stop and cleanup safe to repeat.
- Keep privileges narrow. Run the desktop as an unprivileged Linux user. A chroot
  shares the host kernel and is not a security boundary. Validate paths and archive
  entries, avoid interpolating input into shell commands and expose only required
  host resources. Clean up only processes and mounts owned by Luminux.
- Keep user files independent of replaceable system images. Explain the scope of
  reset and removal, offer backup before deletion and test recovery. Redact secrets,
  personal paths and identifiers from diagnostics before user-initiated export.
- Keep changes focused. Record dependencies, versions, sources, licenses and build
  steps for reproducible app and image builds. Respect the repository's [license](LICENSE)
  and upstream redistribution terms. Keep generated images, keys and device logs
  out of version control.

## Verification before claiming support

Use the Galaxy S25 FE (Exynos 2400, Xclipse 940, 8 GB RAM) as the primary test
device and the Galaxy S20+ (Snapdragon 865, Adreno 650) for the docked mini PC
and microSD workflows. These are validation targets. Select features by detected
capabilities and keep device-specific workarounds isolated.

- Run the relevant build, lint and automated tests available in the checkout.
  Document actual commands as tooling lands. Add regression tests for changed
  behavior, especially failed installs, denied privileges and interrupted sessions.
- For UI changes, inspect compact and expanded layouts in light and dark themes
  with large text. Exercise touch, keyboard, mouse and accessibility navigation.
  Attach screenshots or describe what remains unverified.
- For end-to-end validation, install from a clean state, launch a graphical Linux
  application, create and save a file, undock and reconnect, stop the session and
  restart it. Verify the file survives, input and audio recover, and shutdown
  leaves no orphaned processes or mounts. Repeat after an interrupted update.
- Report the revision, device, Android version, storage location, renderer, tests
  run, results and gaps relevant to the change. Keep plans, host tests and physical
  device results distinct. Update the [README](README.md) when user-facing setup
  or demonstrated compatibility changes.
