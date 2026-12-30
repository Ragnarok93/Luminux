# SPDX-License-Identifier: GPL-3.0-or-later
# Both the Android NDK and disposable Linux CI builds use these exact pins.
# Only the opt-in Cutefish desktop uses the second PRoot and its own loader.
fetch_proot() {
    case "$1" in
        proot)
            fetch proot de94f648547d1b62431073b82dc99d56ef0ddcef6da022e0dfffe2bf661cc34e \
                https://github.com/termux/proot/archive/4dba3afbf3a63af89b4d9c1a59bf2bda10f4d10f.tar.gz ;;
        proot-darwin)
            fetch proot-darwin d6c52a2301069ff40546ed061f55d5a8c5a434aeb92e8a11e695a2464572abc0 \
                https://github.com/termux/proot/archive/2977dee280e8f58643c53b3eb3d93fdf98a668e8.tar.gz ;;
        *) return 64 ;;
    esac
}
