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
   only if a root manager is already available. Confirm the installation and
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
A software-rendered 1280×720 desktop opens inside the app. A physical keyboard
is recommended for desktop input. Use touch or a mouse for the pointer. A
monitor button appears when Android provides a presentation display. Use
**Log** for startup output. Save first and use **Stop** to end a desktop.
Audio, GPU acceleration and dynamic resolution are pending.

Package operations use PRoot's simulated root. The graphical session uses
PRoot with guest UID 1000 and TigerVNC through a private Unix socket. No
X11 or VNC TCP listener is enabled. On chroot installations the app asks
before using PRoot for these actions on the same filesystem. This keeps
package scripts and desktop processes away from Android root. The normal
terminal still uses chroot. No guest /proc or /dev mounts are made in chroot,
so some shell tools require PRoot.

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
not the original guest owners. No host device nodes, elevated guest permissions,
shared directories or system mounts are created.

Systems live in app-private internal storage. Uninstalling the app or clearing
its data removes all installations. External storage, cache allocation, backup,
and migration remain future work. See
[third-party sources](THIRD_PARTY.md) for download and build provenance.

### Testing

All builds and tests run in GitHub Actions. The Android workflow downloads
pinned archives for extraction and metadata tests, builds the native executables
with the NDK, runs Robolectric and lint, and checks the packaged executables.
The separate ARM64 Linux job exercises interactive shells on all catalog images,
checks the chroot UID, installs Alpine desktop packages, and captures an RFB
frame from the guest. These tests run on a Linux runner without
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
