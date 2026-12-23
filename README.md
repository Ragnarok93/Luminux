# Luminux
Luminux is a Linux distribution that transforms Android smartphones into fully functional desktop PCs, optimized for ARM hardware, productivity, and desktop peripherals.

## Android design preview

This phase covers the manager UI. Desktops, catalog entries and storage choices
are examples. No Linux image is installed, no storage is allocated and no Android
root access is requested. Selections are temporary. Backend work awaits design
approval.

### Review on your phone

1. Open [Luminux Android in GitHub Actions](https://github.com/Ragnarok93/Luminux/actions/workflows/android.yml)
   and select the latest successful **main** run. Use **Run workflow** on main
   to request a fresh build. No computer or development tools are required.
2. Under **Artifacts**, download the preview ZIP and extract the signed APK.
   Install over an earlier Luminux preview to keep the same app identity.
   The separate review ZIP contains rendered screenshots and test reports.
3. Check **Desktops** in portrait and landscape. Try **Add desktop**, pick a
   distro, and switch between PRoot and chroot. Review the settings in both
   themes. Report the build number, device, display size and any layout issues.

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
