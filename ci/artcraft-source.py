#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Prepare a disposable upstream checkout. Never runs on the user's desktop."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import tomllib

HERE = Path(__file__).resolve().parent
PINS = json.loads((HERE / "artcraft-pins.json").read_text())
RELEASES = runpy.run_path(str(HERE.parent / "app/src/main/assets/artcraft.py"))["RELEASES"]
PROTOCOL = "4ec7686fb3d0cb5d409744484589817f543f2aadbb894e8800fe1be2053970a4"


def git(source, *args):
    return subprocess.check_output(["git", "-C", str(source), *args], text=True).strip()


def validate_dependencies(packages):
    """Reject alternate registries and unpinned or foreign Git dependencies."""
    for package in packages:
        origin = package.get("source")
        if origin is None:
            continue  # Workspace or vendored dependency in the editor's Git tree.
        if origin == "registry+https://github.com/rust-lang/crates.io-index":
            if re.fullmatch("[a-f0-9]{64}", package.get("checksum", "")):
                continue
        elif re.fullmatch(r"git\+https://github\.com/storytold/[A-Za-z0-9_.-]+\?rev=([a-f0-9]{40})#\1", origin):
            continue
        raise ValueError(f"Unreviewed dependency source for {package['name']}")
    handles = [p["version"] for p in packages if p["name"] == "raw-window-handle"]
    if handles != ["0.6.2"] or any(p["name"] == "luminux-artcraft-wayland" for p in packages):
        raise ValueError("Incompatible window-handle or menu client dependency")


def check(name, source):
    pin = PINS[name]
    lock = (source / "Cargo.lock").read_bytes()
    if (git(source, "rev-parse", "HEAD") != pin["source"]
            or hashlib.sha256(lock).hexdigest() != pin["lock"]
            or git(source, "status", "--porcelain", "--untracked-files=normal")):
        raise ValueError("Use a fresh checkout of the pinned upstream source")
    packages = tomllib.loads(lock.decode())["package"]
    validate_dependencies(packages)
    menu = [p for p in packages if p["name"] == "craft-menu"]
    rev = "git+https://github.com/storytold/craft-libs?rev={0}#{0}".format(pin["framework"])
    if (not any(p["name"] == name and p["version"] == pin["version"] for p in packages)
            or pin["version"] != RELEASES[name].version
            or not any(p.get("source") == rev for p in packages)
            or bool(menu) != pin["menu"] or any(p["source"] != rev for p in menu)
            or not (source / "LICENSE-MIT").is_file()):
        raise ValueError("The editor, framework, license or Store release changed")
    print(name, pin["version"], pin["source"], "craft-menu" if menu else "custom menu", flush=True)
    workflow = (source / ".github/workflows/release.yml").read_text()
    refs = re.findall(r"^ +craft-fonts-ref: (\S+) *$", workflow, re.MULTILINE)
    if refs != ([pin["fonts"]] if "fonts" in pin else []):
        raise ValueError("The editor's packaged font revision changed")


def check_fonts(name, folder):
    if (git(folder, "rev-parse", "HEAD") != PINS[name].get("fonts")
            or git(folder, "status", "--porcelain", "--untracked-files=normal")):
        raise ValueError("Use the font revision paired with the pinned editor")
    count = 0
    for row in (folder / "fonts/manifest.txt").read_text().splitlines():
        if not row.strip() or row.startswith("#"):
            continue
        _, _, font, _, license_id, license_path, expected, _ = row.split(" | ")
        for path in (font, license_path):
            if not (folder / path).resolve().is_relative_to(folder.resolve()):
                raise ValueError("Font manifest entry outside the pinned checkout")
        if (license_id != "OFL-1.1" or not (folder / license_path).is_file()
                or hashlib.sha256((folder / font).read_bytes()).hexdigest() != expected):
            raise ValueError("Missing license or mismatched font in the pinned checkout")
        count += 1
    if not count:
        raise ValueError("Empty font manifest")


def ani_layout(ui):
    """Reuse AniCraft's guarded menu branches, including editor-only actions."""
    source = (ui / "src/menus.rs").read_text()
    functions = (source[source.index("fn item(app:"):source.index("fn labeled_item(")]
                 + source[source.index("fn registry_items("):])
    # Custom controls live in an editor sheet. Keep the command itself here.
    changes = {
        'ui.menu_button(tr!("Onion Skin Options"), |ui| crate::onion::menu(app, ui));':
            'if ui_item(ui, tr!("Onion Skin Options"), "", None) {app.cutefish_onion = true;}',
        "crate::plugins_ui::menu(app, ui, cmds, item)": "plugins(app, ui, cmds)",
        "crate::plugin_export_ui::menu_items(app, ui)": "exporters(app, ui)",
        "crate::recent::menu(app, ui)": "recent(app, ui)",
        'ui_item(ui, &t.name, "", Some(t.active))':
            'ui.choose(&format!("tab:{}", t.id), &t.name, "", Some(t.active), true)',
    }
    for pattern, replacement in changes.items():
        if functions.count(pattern) != 1:
            raise ValueError("Unexpected AniCraft menu layout")
        functions = functions.replace(pattern, replacement)
    functions = functions.replace("&mut egui::Ui", "&mut Layout").replace("ui.menu_button(", "ui.submenu(")
    return "\n".join(line for line in functions.splitlines()
                     if not line.lstrip().startswith(("ui.label(", "ui.set_min_width(")))


def prepare(name, source, xml):
    check(name, source)
    if hashlib.sha256(xml.read_bytes()).hexdigest() != PROTOCOL:
        raise ValueError("Unexpected Cutefish protocol definition")
    patch = HERE / "artcraft-patches" / (name + ".patch")
    if not patch.is_file():
        raise ValueError("No reviewed patch for this editor. Keep publisher menus.")
    git(source, "apply", "--check", str(patch))
    git(source, "apply", str(patch))
    client = source / "luminux-artcraft-wayland"
    shutil.copytree(HERE / "artcraft-wayland", client)
    shutil.copyfile(xml, client / xml.name)
    desktop = name in {"designcraft", "effectcraft", "lightcraft"}
    ui = source / ("apps/" + name if desktop else "crates/ui-egui")
    entrypoint = "main.rs" if desktop else "lib.rs"
    crate = name if desktop else name + "-ui-egui"
    if name == "anicraft":
        ui, entrypoint, crate = source, "main.rs", name
    custom = HERE / "artcraft-custom" / (name + ".rs")
    if custom.is_file():
        adapter = (custom.parent / "common.rs").read_text() + "\n" + custom.read_text()
    else:
        adapter = (HERE / "artcraft-backend.rs").read_text()
    if name == "anicraft":
        adapter = adapter.replace("app: &App", "app: &mut App") + "\n" + ani_layout(ui) + "\n"
    if name in ("materialcraft", "texturecraft"):
        adapter = adapter.replace("use craft::menu::", "use craft_menu::")
    if name in ("materialcraft", "pdfcraft"):
        adapter = adapter.replace("                ItemKind::Mixed => 2,\n", "")
    if name == "pdfcraft":
        adapter = adapter.replace("                out.push(Event::Opened);\n", "")
        adapter = adapter.replace("                Node::Heading(label) => {self.add(parent, label, 0, 0, false, None)?;}\n", "")
    (ui / "src/cutefish_menu.rs").write_text(adapter)
    with (ui / "src" / entrypoint).open("a") as f:
        f.write('\n#[cfg(target_os = "linux")]\nmod cutefish_menu;\n')
    manifest = ui / "Cargo.toml"
    deps = 'luminux-artcraft-wayland = { path = "../../luminux-artcraft-wayland" }\n'
    extra = [' "luminux-artcraft-wayland",']
    if name == "anicraft":
        deps = deps.replace("../../", "")
    if name == "vectorcraft":
        deps += "eframe = { workspace = true }\n"
        extra.append(' "eframe",')
    if name == "texturecraft":
        deps += "craft-menu = { workspace = true }\n"
    manifest.write_text(manifest.read_text().replace("[dependencies]\n", "[dependencies]\n" + deps, 1))
    # Only introduce the local crate. Retain every upstream dependency pin
    # and checksum, including the existing raw-window-handle 0.6.2.
    lock = source / "Cargo.lock"
    data = lock.read_text()
    start = data.index('dependencies = [\n', data.index(f'name = "{crate}"\n')) + len('dependencies = [\n')
    stop = data.index("]\n", start)
    updated = "\n".join(sorted(data[start:stop].splitlines() + extra)) + "\n"
    data = data[:start] + updated + data[stop:]
    lock.write_text(data + '''
[[package]]
name = "luminux-artcraft-wayland"
version = "0.1.0"
dependencies = [
 "raw-window-handle",
]
''')
    print("Prepared Cutefish source for", name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=sorted(PINS))
    parser.add_argument("checkout", type=Path)
    parser.add_argument("--fonts", type=Path, help="Verify the optional packaged font input")
    parser.add_argument("--protocol", type=Path, help="Apply the patch against this protocol after validation")
    args = parser.parse_args()
    if args.fonts:
        check_fonts(args.name, args.fonts)
    if args.protocol:
        prepare(args.name, args.checkout, args.protocol)
    else:
        check(args.name, args.checkout)
