# Cutefish main-menu transport test

Run this from the Luminux repository with local Git checkouts of [Cutefish compositor](https://github.com/cutefishos/cutefish-compositor) and [Cutefish toolkit](https://github.com/cutefishos/cutefish-toolkit). The script extracts the pinned commits from the local repositories, applies Luminux's production menu hunks in a temporary directory and compiles the client and server. It needs Git, GNU tar, C and C++20 compilers, wayland-scanner and the Wayland client and server development files.

```sh
bash ci/artcraft-protocol/test.sh ../cutefish-compositor ../cutefish-toolkit
```

The test connects a Wayland client and server over a private socket pair. Two surfaces from one client use separate event queues. It exercises nested opening and acknowledgement, a checked entry, activation, rejection of a different window's item ID, a disabled command, a live enablement update and teardown. Timing covers the initial C client publication through a Wayland round trip for small and maximum-sized test trees.

The surface and seat fixture omits rendering, input devices and xdg-shell validation. This checks the real menu protocol server and client only. The editor, compositor window roles, appearance and user interactions require the separate ARM64 workflow.
