// SPDX-License-Identifier: GPL-3.0-or-later
use crate::app::App;
use crate::platform::{self, Os};
use anicraft_engine::CommandSpec;

// AniCraft has no craft-menu dependency at this revision. The build instantiates
// its immediate-mode registry_items and menu_contents against this second UI.
// A selection re-enters those same guarded branches on the editor thread.
struct Layout<'a> {
    ctx: &'a egui::Context,
    tree: Tree,
    parent: u32,
    selected: Option<&'a Action>,
    blocked: bool,
    failed: bool,
}

impl Layout<'_> {
    fn ctx(&self) -> &egui::Context { self.ctx }

    fn separator(&mut self) {
        self.failed |= self.tree.add(self.parent, "", 1, 0).is_none();
    }

    fn submenu(&mut self, title: &str, draw: impl FnOnce(&mut Self)) {
        let Some(next) = self.tree.add(self.parent, title, 2, 0) else {
            self.failed = true;
            return;
        };
        let before = std::mem::replace(&mut self.parent, next);
        draw(self);
        self.parent = before;
    }

    fn choose(&mut self, id: &str, label: &str, key: &str, checked: Option<bool>, active: bool) -> bool {
        let index = Value::from(self.tree.rows.len());
        let enabled = active && !self.blocked;
        let result = self.tree.command(self.parent, label, Some(key), enabled, checked, id, &index);
        self.failed |= result.is_none();
        if !self.failed && enabled && self.selected.is_some_and(|(name, n)| name == id && *n == index) {
            self.selected = None;
            return true;
        }
        false
    }
}

fn ui_item(ui: &mut Layout, label: &str, key: &str, checked: Option<bool>) -> bool {
    ui.choose(label, label, key, checked, true)
}

fn cmd_item(app: &mut App, ui: &mut Layout, id: &str) {
    if let Some(spec) = anicraft_engine::find_command(id) {item(app, ui, &spec);}
}

fn labeled_item(app: &mut App, ui: &mut Layout, spec: &CommandSpec, label: String) {
    let key = app.keymap.primary(spec.id).unwrap_or("");
    let active = crate::menus::enabled(app, spec.id) && platform::unavailable(spec.id).is_none();
    if ui.choose(spec.id, &label, key, crate::menus::checked(app, spec.id), active) {
        app.invoke(spec.id);
    }
}

fn recent(app: &mut App, ui: &mut Layout) {
    let list = crate::recent::entries(app);
    if list.is_empty() {
        ui.choose("", tr!("No recent files yet. Documents you open or save show here."), "", None, false);
        return;
    }
    for (i, file, missing) in list {
        let name = crate::recent::display_name(&file.path);
        let path = file.path.display().to_string();
        let label = if missing {tr!("{name} (missing)", name = name)} else {name.clone()};
        ui.submenu(&label, |ui| {
            if ui.choose(&path, &name, "", Some(file.pinned), !missing) {
                crate::recent::open_or_run(app, "file.open_recent", serde_json::json!({"index":i}));
            }
            let (id, title) = if missing {("prefs.recent_remove", tr!("Remove"))}
                else {("prefs.recent_pin", if file.pinned {tr!("Unpin")} else {tr!("Pin")})};
            if ui.choose(&format!("{id}:{path}"), title, "", None, true) {
                crate::recent::open_or_run(app, id, serde_json::json!({"index":i}));
            }
        });
    }
    ui.separator();
    if ui_item(ui, tr!("Clear Recent Files"), "", None) {
        crate::recent::open_or_run(app, "prefs.recent_clear", serde_json::json!({}));
    }
}

fn plugins(app: &mut App, ui: &mut Layout, cmds: &[CommandSpec]) {
    use crate::plugins_ui as plug;
    ui.submenu(tr!("Plug-ins"), |ui| {
        let list: Vec<_> = app.s.plugins.list().filter(|p| plug::is_command(p)).cloned().collect();
        if list.is_empty() {ui.choose("", tr!("No plug-ins installed yet"), "", None, false);}
        for p in list {
            if ui.choose(p.id(), &plug::label(&p), "", None, plug::blocked(&app.s, &p).is_none()) {
                plug::run_or_ask(app, p.id());
            }
        }
    });
    ui.separator();
    for spec in cmds.iter().filter(|c| c.menu == "Commands") {item(app, ui, spec);}
    if crate::macros_ui::folder(app).is_some() && !app.macros.list.is_empty() {
        ui.separator();
        let names: Vec<_> = app.macros.list.iter().map(|c| c.name.clone()).collect();
        for name in names {
            let id = crate::keymap::macro_id(&name);
            let key = app.keymap.primary(&id).unwrap_or("");
            if ui.choose(&id, &name, key, None, true) {crate::macros_ui::run_saved(app, &name);}
        }
    }
}

fn exporters(app: &mut App, ui: &mut Layout) {
    let list = anicraft_engine::plugin_export::exporters(&app.s);
    if !list.is_empty() {ui.separator();}
    for p in list {
        let m = p.manifest();
        let name = m.format.as_ref().map_or(&m.name, |f| &f.name);
        if ui.choose(p.id(), &format!("{name}…"), "", None, true) {
            crate::plugin_export_ui::open(app, p.id());
        }
    }
}

fn render(app: &mut App, ctx: &egui::Context, selected: Option<&Action>) -> Option<Tree> {
    let mut ui = Layout {
        ctx, selected, tree: Tree::default(), parent: 0, blocked: app.modal_open(), failed: false,
    };
    let commands = anicraft_engine::commands();
    for top in crate::menus::TOP_MENUS {
        ui.submenu(crate::i18n::t(top), |ui| menu_contents(app, ui, top, &commands));
    }
    (!ui.failed).then_some(ui.tree)
}

fn build(app: &mut App, ctx: &egui::Context) -> Option<Tree> {render(app, ctx, None)}

fn invoke(app: &mut App, ctx: &egui::Context, action: &Action) {
    let _ = render(app, ctx, Some(action));
}

fn restore(_: &mut App) {}
