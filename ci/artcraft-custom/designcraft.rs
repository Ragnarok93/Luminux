// SPDX-License-Identifier: GPL-3.0-or-later
use designcraft_ui_egui::{DesignApp as App, i18n, menus as model};

fn build(app: &App, ctx: &egui::Context) -> Option<Tree> {
    fn walk(out: &mut Tree, parent: u32, path: &str, app: &App, ctx: &egui::Context,
            entries: &[model::Item]) -> Option<()> {
        for entry in entries {
            match entry {
                model::Item::Sep => {out.add(parent, "", 1, 0)?;}
                model::Item::Sub(label, children) => {
                    let header = out.add(parent, i18n::tr(&app.ui.language, label), 2, 0)?;
                    let path = format!("{path}/{label}");
                    if path == model::OPEN_RECENT {
                        walk(out, header, &path, app, ctx, &model::recent_items(app))?;
                    }
                    walk(out, header, &path, app, ctx, children)?;
                }
                model::Item::Cmd {id, label, params, ..} => {
                    if !model::shown(app, id) {continue;}
                    let text = if id == "app.openRecent" {label.as_str()} else {i18n::tr(&app.ui.language, label)};
                    let keys = model::shortcut_label(app, id, params);
                    out.command(parent, text, keys.as_deref(), model::native_menu_enabled(app, ctx, id),
                        model::checked(app, id, params), id, params)?;
                    if id == "app.openRecent"
                        && let Some(index) = params["index"].as_u64()
                        && let Some(path) = app.session.prefs.recent_files.get(index as usize)
                    {
                        out.rows.last_mut()?.identity.push_str(path);
                    }
                }
            }
        }
        Some(())
    }
    let mut tree = Tree::default();
    for (title, nodes) in model::menu_tree() {
        let parent = tree.add(0, i18n::tr(&app.ui.language, title), 2, 0)?;
        walk(&mut tree, parent, title, app, ctx, &nodes)?;
    }
    Some(tree)
}

fn invoke(app: &mut App, ctx: &egui::Context, (id, params): &Action) {
    model::activate_native(app, ctx, id, params);
}

fn restore(app: &mut App) {app.cutefish_menu = false;}
