// SPDX-License-Identifier: GPL-3.0-or-later
//! A private client queue on the window's own connection. Only this crate
//! crosses the C ABI. No process ID, keyboard injection or registrar.
use raw_window_handle::{HasDisplayHandle, HasWindowHandle, RawDisplayHandle, RawWindowHandle};
use std::ffi::{c_char, c_void, CString};
use std::io::{ErrorKind, Read, Write};
use std::os::fd::AsRawFd;
use std::os::unix::net::UnixStream;
use std::sync::{mpsc, Arc, Mutex};
use std::time::Duration;

#[derive(PartialEq, Clone)]
pub struct Row {
    pub parent: u32,
    pub kind: u32,
    pub role: u32,
    pub label: CString,
    pub key: CString,
    pub modifiers: u32,
    pub enabled: bool,
    pub state: u32,
    // Local only. A recent file's index can be reused after another open.
    pub identity: String,
}

#[repr(C)]
struct WireRow {
    label: *const c_char,
    key: *const c_char,
    parent: u32,
    kind: u32,
    role: u32,
    enabled: u32,
    state: u32,
    modifiers: u32,
    changed: u32,
}

unsafe extern "C" {
    fn cf_connect(display: *mut c_void, surface: *mut c_void) -> *mut c_void;
    fn cf_publish(conn: *mut c_void, rows: *const WireRow, count: u32, rebuild: i32) -> i32;
    fn cf_wait(conn: *mut c_void, fd: i32, events: *mut u32) -> i32;
    fn cf_release(conn: *mut c_void);
}

struct Client(*mut c_void);

impl Drop for Client {
    fn drop(&mut self) {
        // SAFETY: The producing thread owns the client until this drop, and
        // holds the Arc to the same winit window for the entire call.
        unsafe { cf_release(self.0) }
    }
}

fn validate(rows: &[Row]) -> bool {
    if rows.is_empty() || rows.len() > 4096 || !rows.iter().any(|r| r.kind == 0) {
        return false;
    }
    rows.iter().enumerate().all(|(i, row)| {
        let p = row.parent as usize;
        let parent_ok = if p == 0 { row.kind == 2 } else { p <= i && rows[p - 1].kind == 2 };
        parent_ok && row.kind <= 2 && row.role <= 4 && row.state <= 2 && row.modifiers <= 15
            && row.label.as_bytes().len() <= 3072 && row.key.as_bytes().len() <= 64
    })
}

impl Client {
    fn publish(&self, rows: &[Row], old: &[Row]) -> bool {
        let rebuild = old.len() != rows.len() || rows.iter().zip(old).any(|(r, o)| {
            (r.parent, r.kind, r.role, &r.identity) != (o.parent, o.kind, o.role, &o.identity)
        });
        let wire: Vec<_> = rows.iter().enumerate().map(|(i, r)| WireRow {
            label: r.label.as_ptr(), key: r.key.as_ptr(), parent: r.parent, kind: r.kind,
            role: r.role, enabled: r.enabled.into(), state: r.state, modifiers: r.modifiers,
            changed: (rebuild || old[i] != *r).into(),
        }).collect();
        // SAFETY: The slice was checked before handoff. C borrows its strings
        // only while serializing requests and copies the array length.
        unsafe { cf_publish(self.0, wire.as_ptr(), wire.len() as u32, rebuild.into()) == 0 }
    }
}

type Latest = Arc<Mutex<Option<(u64, Vec<Row>)>>>;

// A session-local observation only. Never persist menu contents, command
// names, document paths, parameters or compositor object addresses.
struct Observation {
    path: std::path::PathBuf,
    previous: std::cell::Cell<Option<&'static str>>,
}

impl Observation {
    fn new(key: &str, runtime: std::path::PathBuf) -> Option<Self> {
        use std::sync::atomic::{AtomicU64, Ordering};
        static WINDOW: AtomicU64 = AtomicU64::new(1);
        if !runtime.is_absolute() || key.len() != 64 || !key.bytes().all(|b| b.is_ascii_hexdigit()) {
            return None;
        }
        let seq = WINDOW.fetch_add(1, Ordering::Relaxed);
        let file = format!("{key}-{}-{seq}.event", std::process::id());
        Some(Self { path: runtime.join("luminux-menus").join(file), previous: Default::default() })
    }

    fn report(&self, state: &'static str) {
        use std::os::unix::fs::OpenOptionsExt;
        if self.previous.replace(Some(state)) == Some(state) {return;}
        let tmp = self.path.with_extension("tmp");
        let Ok(mut out) = std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600).open(&tmp)
            else {return;};
        if out.write_all(state.as_bytes()).is_err() || std::fs::rename(&tmp, &self.path).is_err() {
            let _ = std::fs::remove_file(tmp);
        }
    }
}

pub struct Bridge {
    observation: Option<Observation>,
    latest: Latest,
    events: mpsc::Receiver<(u64, u32)>,
    wake: UnixStream,
    revision: u64,
}

impl Bridge {
    pub fn install<W>(window: Arc<W>, rows: Vec<Row>, repaint: impl Fn() + Send + 'static) -> Option<Self>
    where W: HasWindowHandle + HasDisplayHandle + Send + Sync + 'static {
        if std::env::var_os("LUMINUX_ARTCRAFT_MENU").as_deref() != Some(std::ffi::OsStr::new("1"))
            { return None; }
        let observation = std::env::var("LUMINUX_ARTCRAFT_KEY").ok().and_then(|key|
            Observation::new(&key, std::env::var_os("XDG_RUNTIME_DIR")?.into()));
        let result = Self::start(window, rows, repaint);
        if let Some(obs) = &observation {
            obs.report(if result.is_some() { "craft-exported" } else { "craft-failed" });
        }
        let mut bridge = result?;
        bridge.observation = observation;
        Some(bridge)
    }

    fn start<W>(window: Arc<W>, rows: Vec<Row>, repaint: impl Fn() + Send + 'static) -> Option<Self>
    where W: HasWindowHandle + HasDisplayHandle + Send + Sync + 'static {
        if !validate(&rows) { return None; }
        let (tx, events) = mpsc::sync_channel(64);
        let (ack, wait) = mpsc::sync_channel(1);
        let (wake, mut rx) = UnixStream::pair().ok()?;
        wake.set_nonblocking(true).ok()?;
        let latest: Latest = Arc::default();
        let pending = latest.clone();
        // An idle editor has no egui frames. Wake its existing event loop on
        // real menu input instead of requesting perpetual repaint timers.
        std::thread::Builder::new().name("cutefish-menu".into()).spawn(move || {
            let (Ok(d), Ok(w)) = (window.display_handle(), window.window_handle()) else {return};
            let (RawDisplayHandle::Wayland(d), RawWindowHandle::Wayland(w)) =
                (d.as_raw(), w.as_raw()) else {return};
            // SAFETY: The two borrowed handles belong to the same live winit
            // top-level. The worker retains its window until after cf_release.
            let ptr = unsafe { cf_connect(d.display.as_ptr(), w.surface.as_ptr()) };
            if ptr.is_null() { return; }
            let client = Client(ptr);
            if !client.publish(&rows, &[]) || ack.send(()).is_err() {return;}
            let (mut revision, mut previous) = (1, rows);
            let mut input = [0u32; 64];
            loop {
                // SAFETY: cf_wait writes at most 64 indices to this buffer.
                let n = unsafe { cf_wait(ptr, rx.as_raw_fd(), input.as_mut_ptr()) };
                if n < 0 {break;}
                if n == 0 {
                    if !matches!(rx.read(&mut [0; 128]), Ok(1..)) {return;}
                    let Some((rev, next)) = pending.lock().ok().and_then(|mut p| p.take()) else {continue};
                    if !client.publish(&next, &previous) {break;}
                    previous = next;
                    revision = rev;
                } else {
                    for &id in &input[..n as usize] {
                        if tx.try_send((revision, id)).is_err() {break;}
                    }
                    repaint();
                }
            }
            drop(tx);
            repaint();
        }).ok()?;
        // Never hide the UI merely because a registry global was advertised.
        wait.recv_timeout(Duration::from_secs(2)).ok()?;
        Some(Self {observation: None, latest, events, wake, revision: 1})
    }

    pub fn sync(&mut self, rows: Vec<Row>) -> bool {
        let sent = self.enqueue(rows);
        if !sent && let Some(obs) = &self.observation {obs.report("craft-failed");}
        sent
    }

    fn enqueue(&mut self, rows: Vec<Row>) -> bool {
        // A modal sheet can temporarily disable the entire tree.
        if !validate(&rows) { return false; }
        self.revision += 1;
        let Ok(mut next) = self.latest.lock() else {return false};
        *next = Some((self.revision, rows));
        match self.wake.write(&[1]) {
            Ok(1) => true,
            Err(e) if e.kind() == ErrorKind::WouldBlock => true,
            _ => false,
        }
    }

    pub fn drain(&self) -> Option<Vec<u32>> {
        let result = drain_events(&self.events, self.revision);
        if let Some(obs) = &self.observation {
            match &result {
                None => obs.report("craft-failed"),
                Some(events) if events.iter().any(|&id| id != 0) => obs.report("craft-activated"),
                _ => {}
            }
        }
        result
    }
}

fn drain_events(events: &mpsc::Receiver<(u64, u32)>, revision: u64) -> Option<Vec<u32>> {
    let mut result = Vec::new();
    loop {
        match events.try_recv() {
            Ok((rev, id)) if rev == revision => result.push(id),
            Ok(_) => continue,
            Err(mpsc::TryRecvError::Empty) => return Some(result),
            // No queued command is valid once its exporter has failed.
            Err(mpsc::TryRecvError::Disconnected) => return None,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn observations_are_private_and_window_specific() {
        use std::os::unix::fs::PermissionsExt;
        let root = std::env::temp_dir().join(format!("craft-report-{}", std::process::id()));
        std::fs::create_dir(&root).unwrap();
        std::fs::create_dir(root.join("luminux-menus")).unwrap();
        assert!(Observation::new("../invalid", root.clone()).is_none());
        let key = "a".repeat(64);
        let first = Observation::new(&key, root.clone()).unwrap();
        let second = Observation::new(&key, root.clone()).unwrap();
        assert_ne!(first.path, second.path);
        first.report("craft-exported");
        second.report("craft-failed");
        first.report("craft-activated");
        assert_eq!(std::fs::read(&first.path).unwrap(), b"craft-activated");
        assert_eq!(std::fs::read(&second.path).unwrap(), b"craft-failed");
        assert_eq!(first.path.metadata().unwrap().permissions().mode() & 0o777, 0o600);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn discard_reused_indices_and_pending_commands_after_exit() {
        let (send, events) = mpsc::sync_channel(8);
        send.send((1, 17)).unwrap();
        send.send((2, 0)).unwrap();
        send.send((2, 17)).unwrap();
        assert_eq!(drain_events(&events, 2), Some(vec![0, 17]));
        send.send((2, 17)).unwrap();
        drop(send);
        assert_eq!(drain_events(&events, 2), None);
    }

    #[test]
    fn reject_unusable_protocol_data() {
        let make = |kind, parent| Row { kind, parent, role: 0, identity: String::new(),
            label: CString::default(), key: CString::default(), state: 0, enabled: false, modifiers: 0 };
        assert!(!validate(&[]));
        let mut rows = vec![make(2, 0), make(0, 1)];
        assert!(validate(&rows)); // disabled during modal input
        rows[1].state = 3;
        assert!(!validate(&rows));
        rows[1].state = 0;
        rows[1].parent = 2;
        assert!(!validate(&rows));
    }
}
