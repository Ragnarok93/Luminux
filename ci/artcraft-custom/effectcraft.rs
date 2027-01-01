// SPDX-License-Identifier: GPL-3.0-or-later
use effectcraft_ui_egui::{EffectcraftApp as App, native_menu as model};

fn build(app: &App, ctx: &egui::Context) -> Option<Tree> {
    fn walk(out: &mut Tree, parent: u32, nodes: &[model::NativeNode]) -> Option<()> {
        for node in nodes {
            match node {
                model::NativeNode::Separator => {out.add(parent, "", 1, 0)?;}
                // Services and Hide are AppKit-only rows.
                model::NativeNode::Predefined { .. } => {}
                model::NativeNode::Submenu {label, children} => {
                    let header = out.add(parent, label, 2, 0)?;
                    walk(out, header, children)?;
                }
                model::NativeNode::Item(it) => {
                    let params = serde_json::json!([it.command, it.params]);
                    out.command(parent, &it.label, it.shortcut.as_deref(), it.enabled, it.checked, &it.id, &params)?;
                }
            }
        }
        Some(())
    }
    let mut tree = Tree::default();
    walk(&mut tree, 0, &model::build_now(app, ctx).menus)?;
    Some(tree)
}

fn invoke(app: &mut App, ctx: &egui::Context, (id, _): &Action) {
    let spec = model::build_now(app, ctx);
    if let Err(error) = model::activate(app, ctx, &spec, id) {app.ui.status = error;}
}

fn restore(app: &mut App) {app.ui.show_menu_bar = true;}
