# Luminux
Luminux is a Linux distribution that transforms Android smartphones into fully functional desktop PCs, optimized for ARM hardware, productivity, and desktop peripherals.

## Android installer alpha

Install a Linux base filesystem from the **Catalog** on an ARM64 Android device.
This build verifies the Linux shell in the selected runtime. It does not yet
provide a terminal, an Android display server or a graphical desktop.

1. Download the signed APK from the latest successful main build under
   [Actions](https://github.com/Ragnarok93/Luminux/actions/workflows/android.yml).
   Extract the APK from the alpha ZIP. Install it over the design preview.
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
migration and package provisioning remain future work. See
[third-party sources](THIRD_PARTY.md) for download and build provenance.

### Testing

All builds and tests run in GitHub Actions. The Android workflow downloads
pinned archives for extraction and metadata tests, builds the native executables
with the NDK, runs Robolectric and lint, and checks the packaged executables.
The separate ARM64 Linux job exercises guest shells on a Linux runner, without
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
