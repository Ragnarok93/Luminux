// SPDX-License-Identifier: GPL-3.0-or-later
use lightcraft_ui_egui::{LightcraftApp as App, menubar as model, i18n};

fn build(app: &App, _: &egui::Context) -> Option<Tree> {
    fn walk(out: &mut Tree, parent: u32, app: &App, nodes: &[model::MenuNode]) -> Option<()> {
        for node in nodes {
            match node {
                model::MenuNode::Separator => {out.add(parent, "", 1, 0)?;}
                model::MenuNode::Submenu {id, label, children} => {
                    let header = out.add(parent, model::display_submenu_label(id.as_deref(), label), 2, 0)?;
                    walk(out, header, app, children)?;
                }
                model::MenuNode::Item {id, params, label, shortcut, enabled, checked} => {
                    let allowed = model::native_command_policy(app, id) != model::NativeCommand::Blocked;
                    out.command(parent, model::display_item_label(id, params, label), shortcut.as_deref(),
                        *enabled && allowed, *checked, id, params)?;
                }
            }
        }
        Some(())
    }
    let mut tree = Tree::default();
    for (title, nodes) in model::menu_bar(app) {
        let parent = tree.add(0, i18n::tr(&title), 2, 0)?;
        walk(&mut tree, parent, app, &nodes)?;
    }
    Some(tree)
}

fn invoke(app: &mut App, ctx: &egui::Context, (id, params): &Action) {
    if model::run_native_command(app, id, params.clone()) == model::NativeCommand::Quit {
        ctx.send_viewport_cmd(egui::ViewportCommand::Close);
    }
}

fn restore(app: &mut App) {app.native_menu = false;}
