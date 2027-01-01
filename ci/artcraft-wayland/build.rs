// SPDX-License-Identifier: GPL-3.0-or-later
use std::process::Command;

fn run(program: &str, args: &[&str]) {
    assert!(Command::new(program).args(args).status().unwrap().success());
}

fn main() {
    let out = std::env::var("OUT_DIR").unwrap();
    let src = std::env::current_dir().unwrap();
    let xml = src.join("cutefish-main-menu-v1.xml");
    let client = src.join("client.c");
    println!("cargo:rerun-if-changed=client.c");
    println!("cargo:rerun-if-changed=cutefish-main-menu-v1.xml");
    std::env::set_current_dir(&out).unwrap();
    run("wayland-scanner", &["client-header", xml.to_str().unwrap(), "protocol.h"]);
    run("wayland-scanner", &["private-code", xml.to_str().unwrap(), "protocol.c"]);
    run("cc", &["-std=c11", "-fPIC", "-O2", "-Wall", "-Wextra", "-Werror",
                "-I.", "-c", "protocol.c", client.to_str().unwrap()]);
    run("ar", &["rcs", "libcraftwayland.a", "client.o", "protocol.o"]);
    println!("cargo:rustc-link-search=native={out}");
    println!("cargo:rustc-link-lib=static=craftwayland");
    println!("cargo:rustc-link-lib=wayland-client");
}
