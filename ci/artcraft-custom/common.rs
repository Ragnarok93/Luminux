// SPDX-License-Identifier: GPL-3.0-or-later
//! Older editors have their own command models. Keep each editor's typed
//! selection in process and share only the presentation and event transport.
use luminux_artcraft_wayland::{Bridge, Row};
use serde_json::Value;
use std::ffi::CString;
use std::time::{Duration, Instant};

type Action = (String, Value);
#[derive(Default, PartialEq)]
struct Tree {
    rows: Vec<Row>,
    actions: Vec<Option<Action>>,
}

impl Tree {
    fn add(&mut self, parent: u32, label: &str, kind: u32, role: u32) -> Option<u32> {
        if self.rows.len() >= 4096 {return None;}
        self.rows.push(Row {
            parent, kind, role, enabled: true, state: 0, modifiers: 0,
            label: CString::new(label).ok()?, key: CString::default(), identity: String::new(),
        });
        self.actions.push(None);
        Some(self.rows.len() as u32)
    }

    fn command(&mut self, parent: u32, label: &str, shortcut: Option<&str>, enabled: bool,
               checked: Option<bool>, id: &str, params: &Value) -> Option<()> {
        self.add(parent, label, 0, 0)?;
        let row = self.rows.last_mut()?;
        row.enabled = enabled;
        row.state = checked.unwrap_or(false) as u32;
        row.identity = format!("{id}\0{params}\0{label}");
        if enabled {
            *self.actions.last_mut()? = Some((id.to_owned(), params.clone()));
        }
        if let Some(sc) = shortcut {
            let mut rest = sc;
            while let Some((part, tail)) = rest.split_once('+') {
                row.modifiers |= match part {
                    "Shift" => 1, "Ctrl" | "Cmd" => 2, "Alt" | "Option" => 4,
                    _ => break,
                };
                rest = tail;
            }
            row.key = CString::new(match rest {
                "Space" => "space", "Enter" => "Return", "Backspace" => "BackSpace",
                "PageUp" => "Page_Up", "PageDown" => "Page_Down", name => name,
            }).ok()?;
        }
        Some(())
    }
}

pub(crate) struct Menu {
    tree: Tree,
    bridge: Bridge,
    last: Instant,
}

impl Menu {
    pub(crate) fn new(cc: &eframe::CreationContext<'_>, app: &App) -> Option<Self> {
        let tree = build(app, &cc.egui_ctx)?;
        if tree.actions.iter().all(Option::is_none) {return None;}
        let ctx = cc.egui_ctx.clone();
        let bridge = Bridge::install(cc.winit_window()?.clone(), tree.rows.clone(), move || ctx.request_repaint())?;
        Some(Self {tree, bridge, last: Instant::now()})
    }

    fn refresh(&mut self, app: &mut App, ctx: &egui::Context) -> Option<()> {
        let events = self.bridge.drain()?;
        // Refresh lazily on every open and activation. During editing, bound
        // the cost of older editors' tree builders without adding a timer.
        if events.is_empty() && self.last.elapsed() < Duration::from_millis(150) {return Some(());}
        self.last = Instant::now();
        let mut current = build(app, ctx)?;
        for id in events.into_iter().filter(|&id| id > 0) {
            let index = id as usize - 1;
            if self.tree.rows.get(index) == current.rows.get(index)
                && let Some(Some(action)) = current.actions.get(index)
                && self.tree.actions.get(index) == current.actions.get(index)
            {
                invoke(app, ctx, action);
                current = build(app, ctx)?;
            }
        }
        if current != self.tree {
            if !self.bridge.sync(current.rows.clone()) {return None;}
            self.tree = current;
        }
        Some(())
    }

    pub(crate) fn poll(slot: &mut Option<Self>, app: &mut App, ctx: &egui::Context) {
        if let Some(menu) = slot && menu.refresh(app, ctx).is_none() {
            *slot = None;
            restore(app);
            ctx.request_repaint();
        }
    }
}
