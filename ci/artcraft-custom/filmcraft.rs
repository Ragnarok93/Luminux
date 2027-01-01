// SPDX-License-Identifier: GPL-3.0-or-later
use crate::{FilmcraftApp as App, menus as model};

fn build(app: &App, ctx: &egui::Context) -> Option<Tree> {
    let mut tree = Tree::default();
    let mut paths = std::collections::BTreeMap::<Vec<String>, u32>::new();
    for title in model::MENUS {
        let parent = tree.add(0, &app.ui.language.tr(title), 2, 0)?;
        paths.insert(vec![title.to_owned()], parent);
    }
    for item in model::menu_items_with_focus(app, ctx) {
        let mut parent = *paths.get(item.path.get(..1)?)?;
        for level in 1..item.path.len() {
            let path = &item.path[..=level];
            parent = if let Some(id) = paths.get(path) {*id} else {
                let id = tree.add(parent, &app.ui.language.tr(&item.path[level]), 2, 0)?;
                paths.insert(path.to_vec(), id);
                id
            };
        }
        let enabled = item.enabled && (!app.control_input_only || item.id == "app.quit");
        tree.command(parent, &item.label, item.shortcut.as_deref(), enabled,
                     item.checked, &item.id, &Value::Null)?;
        if let Some(index) = item.id.strip_prefix("file.openRecent.").and_then(|s| s.parse::<usize>().ok())
            && let Some(path) = app.session.prefs.general.recent_projects.get(index)
        {
            tree.rows.last_mut()?.identity.push_str(path);
        }
    }
    Some(tree)
}

fn invoke(app: &mut App, ctx: &egui::Context, (id, _): &Action) {
    if let Err(error) = model::activate_native(app, ctx, id) {app.ui.status = error;}
}

fn restore(app: &mut App) {app.ui.show_menu_bar = true;}
