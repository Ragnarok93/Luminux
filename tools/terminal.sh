#!/usr/bin/env bash
set -euo pipefail
# Import only the terminal libraries, never the Termux application or bootstrap.
ref=5b657c6adf4304e5198951ce815fe0205dcac29c
src="$PWD/build/terminal"
mkdir -p "$src"
git -C "$src" init -q
git -C "$src" fetch -q --depth=1 https://github.com/termux/termux-app.git "$ref"
git -C "$src" checkout -q --detach FETCH_HEAD
test "$(git -C "$src" rev-parse HEAD)" = "$ref"
git -C "$src" archive --format=tar.gz -o "$PWD/build/sources/termux-terminal.tar.gz" HEAD terminal-emulator terminal-view LICENSE.md
cp "$src/LICENSE.md" app/src/main/assets/licenses/termux.md
cp tools/terminal.sh build/sources/
cp tools/{provision,desktop,alpine,apt}.sh app/src/main/assets/
out=app/src/main/jniLibs/arm64-v8a
ndk="${ANDROID_NDK_LATEST_HOME:-$ANDROID_NDK_HOME}"
# Pair JNI releases with the original Java string (particularly on CheckJNI builds).
sed -i 's/(env, cmd, cmd_cwd)/(env, cwd, cmd_cwd)/' "$src/terminal-emulator/src/main/jni/termux.c"
"$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android26-clang" \
  -shared -fPIC -O2 -Wl,-z,max-page-size=16384,-z,noexecstack -o "$out/libtermux.so" \
  "$src/terminal-emulator/src/main/jni/termux.c"
# Luminux modifications: use public Android APIs for descriptor ownership,
# remap the resources to our namespace and remove the process-exit shortcut.
python3 - <<'PY'
from pathlib import Path
root=Path('build/terminal')
for f in (root/'terminal-view/src/main/java').rglob('*.java'):
    s=f.read_text().replace('import com.termux.view.R;', 'import app.luminux.android.R;')
    f.write_text(s)
p=root/'terminal-emulator/src/main/java/com/termux/terminal/TerminalSession.java'
s=p.read_text()
s=s[:s.index('    private static FileDescriptor wrapFileDescriptor')] + '    private android.os.ParcelFileDescriptor master;\n\n' + s[s.index('    @SuppressLint("HandlerLeak")'):]
s=s.replace('final FileDescriptor terminalFileDescriptorWrapped = wrapFileDescriptor(mTerminalFileDescriptor, mClient);',
    'master = android.os.ParcelFileDescriptor.adoptFd(mTerminalFileDescriptor);\n        final FileDescriptor terminalFileDescriptorWrapped = master.getFileDescriptor();')
s=s.replace('JNI.close(mTerminalFileDescriptor);','try { master.close(); } catch (IOException ignored) {}')
s=s.replace('if (isRunning()) {','if (mShellPid > 0) {')
s=s.replace(' - press Enter]',']')
assert 'wrapFileDescriptor' not in s and 'adoptFd' in s
p.write_text(s)
PY
