// SPDX-License-Identifier: GPL-3.0-or-later
//! Shared source adapter for editors using craft-menu's NativeMenu driver.
//! Compiled inside each editor's UI crate against its own locked types.
use craft::menu::{Backend, Dispatch, Event, Item, ItemKind, MenuBar, MenuRole, NativeMenu, Node};
use luminux_artcraft_wayland::{Bridge, Row};
use std::ffi::CString;

#[derive(Default)]
struct Tree {
    rows: Vec<Row>,
    commands: Vec<Option<Item>>,
}

impl Tree {
    fn from_bar(bar: &MenuBar) -> Option<Self> {
        let mut tree = Self::default();
        for menu in &bar.menus {
            let role = match menu.role {
                MenuRole::App => 1,
                MenuRole::Window => 2,
                MenuRole::Help => 3,
                _ => 0,
            };
            let root = tree.add(0, &menu.title, 2, role, true, None)?;
            tree.walk(root, &menu.children, true, 1)?;
        }
        Some(tree)
    }

    fn walk(&mut self, parent: u32, nodes: &[Node], active: bool, depth: usize) -> Option<()> {
        if depth > 64 {return None;}
        for node in nodes {
            match node {
                Node::Item(item) => {
                    self.add(parent, &item.label, 0, 0, active && item.enabled, Some(item))?;
                }
                Node::Submenu { label, children, enabled, .. } => {
                    let open = active && *enabled && !children.is_empty();
                    let id = self.add(parent, label, 2, 0, open, None)?;
                    self.walk(id, children, open, depth + 1)?;
                }
                Node::Heading(label) => {self.add(parent, label, 0, 0, false, None)?;}
                Node::Separator => {self.add(parent, "", 1, 0, false, None)?;}
                // AppKit-owned rows or future semantics have no safe translation.
                _ => return None,
            }
        }
        Some(())
    }

    fn add(&mut self, parent: u32, label: &str, kind: u32, role: u32,
           enabled: bool, item: Option<&Item>) -> Option<u32> {
        if self.rows.len() >= 4096 {return None;}
        let mut row = Row {
            parent, kind, role, enabled, state: 0, modifiers: 0,
            label: CString::new(label).ok()?, key: CString::default(), identity: String::new(),
        };
        if let Some(it) = item {
            row.identity = it.command.key();
            // An indexed recent-document entry can keep its id but change its target.
            if !it.command.params.is_null() || it.command.id.ends_with(|c: char| c.is_ascii_digit()) {
                row.identity.push('\0');
                row.identity.push_str(label);
            }
            row.state = match it.kind {
                ItemKind::Mixed => 2,
                ItemKind::Check(true) | ItemKind::Radio(true) => 1,
                _ => 0,
            };
            if let Some(chord) = it.shortcut {
                let m = chord.mods;
                row.modifiers = m.shift as u32 | (((m.cmd || m.ctrl) as u32) << 1) | ((m.alt as u32) << 2);
                row.key = CString::new(match chord.key.name() {
                    "Enter" => "Return", "Space" => "space", "Backspace" => "BackSpace",
                    "PageUp" => "Page_Up", "PageDown" => "Page_Down",
                    name => name,
                }).ok()?;
            }
        }
        self.rows.push(row);
        self.commands.push(if enabled { item.cloned() } else { None });
        Some(self.rows.len() as u32)
    }
}

struct Cutefish {
    ctx: egui::Context,
    bridge: Bridge,
    commands: Vec<Option<Item>>,
    dispatch: Dispatch,
}

fn failure_id() -> egui::Id {egui::Id::unique("luminux-cutefish-menu-failed")}

pub(crate) fn failed(ctx: &egui::Context) -> bool {
    ctx.data_mut(|d| d.remove_temp::<bool>(failure_id())).unwrap_or(false)
}

impl Cutefish {
    fn fail(&mut self) {
        self.commands.clear();
        self.ctx.data_mut(|d| d.insert_temp(failure_id(), true));
        self.ctx.request_repaint();
    }
}

impl Backend for Cutefish {
    fn attach(&mut self, dispatch: Dispatch) {self.dispatch = dispatch;}

    fn sync(&mut self, bar: &MenuBar) {
        if let Some(tree) = Tree::from_bar(bar)
            && self.bridge.sync(tree.rows)
        {
            self.commands = tree.commands;
        } else {
            self.fail();
        }
    }

    fn drain(&mut self) -> Vec<Event> {
        let Some(events) = self.bridge.drain() else {
            self.fail();
            return vec![];
        };
        let mut out = Vec::new();
        for id in events {
            if id == 0 {
                out.push(Event::Opened);
                continue;
            }
            if let Some(Some(it)) = self.commands.get((id - 1) as usize) {
                // Pass the full CommandRef and parameters back to the editor.
                // Key equivalents remain in the editor's normal input processing.
                out.push(self.dispatch.chosen(&it.command, it.shortcut.as_ref(),
                    it.layout_shortcut, false, Default::default(), it.alternate.as_ref()));
            }
        }
        out
    }
}

pub(crate) fn install(cc: &eframe::CreationContext<'_>, bar: &MenuBar) -> Option<NativeMenu> {
    let tree = Tree::from_bar(bar)?;
    if tree.commands.iter().all(Option::is_none) {return None;}
    let wake = cc.egui_ctx.clone();
    let bridge = Bridge::install(cc.winit_window()?.clone(), tree.rows, move || wake.request_repaint())?;
    let backend = Cutefish {
        ctx: cc.egui_ctx.clone(), bridge, commands: tree.commands, dispatch: Dispatch::default(),
    };
    Some(NativeMenu::new(Box::new(backend)))
}
