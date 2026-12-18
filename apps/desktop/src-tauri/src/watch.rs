use std::{
    collections::{HashMap, HashSet},
    fs,
    path::{Path, PathBuf},
    sync::{
        Arc, Mutex,
        mpsc::{self, Receiver, Sender},
    },
    thread::{self, JoinHandle},
    time::{Duration, Instant, UNIX_EPOCH},
};

use bg_io::{self, discover_images};
use notify::Watcher;
use serde::Serialize;
use tauri::{AppHandle, Emitter};

use crate::watch_config::{
    QuarantinedPath, StartupScan, WATCH_FAILURE_QUARANTINE_THRESHOLD, WatchFoldersDocument,
    load_watch_folders_from, save_watch_folders_to,
};

pub(crate) const WATCH_CANDIDATE_EVENT: &str = "watch-candidate-ready";
pub(crate) const WATCH_STATUS_EVENT: &str = "watch-folder-status";
pub(crate) const WATCH_QUARANTINED_EVENT: &str = "watch-candidate-quarantined";

const RECENT_OUTPUT_TTL: Duration = Duration::from_secs(60);
const DEBOUNCE_TICK: Duration = Duration::from_millis(100);

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct WatchCandidateReady {
    pub(crate) root_id: String,
    pub(crate) path: String,
    pub(crate) name: String,
    pub(crate) size_bytes: u64,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct WatchFolderStatus {
    pub(crate) paused: bool,
    pub(crate) auto_process: bool,
    pub(crate) active_roots: usize,
    pub(crate) quarantined_count: usize,
    pub(crate) last_error: Option<String>,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct WatchCandidateQuarantined {
    pub(crate) path: String,
    pub(crate) reason: String,
    pub(crate) failure_count: u8,
}

#[derive(Clone, Debug)]
pub(crate) struct WatchOutputGuard {
    pub(crate) prefix: String,
    pub(crate) suffix: String,
    pub(crate) encode_extension: String,
}

impl Default for WatchOutputGuard {
    fn default() -> Self {
        Self {
            prefix: String::new(),
            suffix: String::new(),
            encode_extension: "png".to_owned(),
        }
    }
}

impl WatchOutputGuard {
    pub(crate) fn looks_like_output(&self, path: &Path) -> bool {
        let Some(file_name) = path.file_name().and_then(|value| value.to_str()) else {
            return false;
        };
        let expected_suffix = format!(".{}", self.encode_extension);
        if !file_name.ends_with(&expected_suffix) {
            return false;
        }
        let stem = &file_name[..file_name.len() - expected_suffix.len()];
        if stem.is_empty() {
            return false;
        }
        if !self.prefix.is_empty() && !stem.starts_with(&self.prefix) {
            return false;
        }
        if !self.suffix.is_empty() && !stem.ends_with(&self.suffix) {
            return false;
        }
        if self.prefix.is_empty() && self.suffix.is_empty() {
            return false;
        }
        let parent = match path.parent() {
            Some(parent) => parent,
            None => return false,
        };
        let source_stem = if !self.prefix.is_empty() && !self.suffix.is_empty() {
            stem.strip_prefix(&self.prefix)
                .and_then(|value| value.strip_suffix(&self.suffix))
        } else if !self.suffix.is_empty() {
            stem.strip_suffix(&self.suffix)
        } else {
            stem.strip_prefix(&self.prefix)
        };
        let Some(source_stem) = source_stem else {
            return true;
        };
        if source_stem.is_empty() {
            return true;
        }
        for extension in ["png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff"] {
            let candidate = parent.join(format!("{source_stem}.{extension}"));
            if candidate.is_file() && bg_io::is_supported_image(&candidate) {
                return true;
            }
        }
        false
    }
}

enum WatchCommand {
    Shutdown,
    Reload { document: WatchFoldersDocument },
    Rescan,
    RegisterRecentOutput { path: PathBuf },
    ReportFailure { path: PathBuf, reason: String },
    ClearQuarantine,
    UpdateOutputGuard { guard: WatchOutputGuard },
}

struct PendingFile {
    size_bytes: u64,
    modified_ms: u128,
    last_seen: Instant,
    root_id: String,
}

struct WatchRuntime {
    config_directory: PathBuf,
    document: WatchFoldersDocument,
    output_guard: WatchOutputGuard,
    failure_counts: HashMap<PathBuf, u8>,
    recent_outputs: HashMap<PathBuf, Instant>,
    pending: HashMap<PathBuf, PendingFile>,
    emitted: HashSet<PathBuf>,
    last_error: Option<String>,
    last_emitted_status: Option<WatchFolderStatus>,
}

pub(crate) struct WatchService {
    config_directory: PathBuf,
    command_tx: Sender<WatchCommand>,
    worker: Mutex<Option<JoinHandle<()>>>,
    runtime: Arc<Mutex<WatchRuntime>>,
    _app: AppHandle,
}

impl WatchService {
    pub(crate) fn start(app: AppHandle, config_directory: PathBuf) -> Result<Self, String> {
        let document = load_watch_folders_from(&config_directory)?;
        let runtime = Arc::new(Mutex::new(WatchRuntime {
            config_directory: config_directory.clone(),
            document: document.clone(),
            output_guard: WatchOutputGuard::default(),
            failure_counts: HashMap::new(),
            recent_outputs: HashMap::new(),
            pending: HashMap::new(),
            emitted: HashSet::new(),
            last_error: None,
            last_emitted_status: None,
        }));
        let (command_tx, command_rx) = mpsc::channel();
        let worker_runtime = Arc::clone(&runtime);
        let worker_app = app.clone();
        let worker = thread::Builder::new()
            .name("watch-folders".into())
            .spawn(move || watch_worker(worker_app, worker_runtime, command_rx))
            .map_err(|error| format!("could not start watch folders worker: {error}"))?;
        let service = Self {
            config_directory,
            command_tx,
            worker: Mutex::new(Some(worker)),
            runtime,
            _app: app,
        };
        service.reload(document)?;
        Ok(service)
    }

    pub(crate) fn load_document(&self) -> Result<WatchFoldersDocument, String> {
        let runtime = self
            .runtime
            .lock()
            .map_err(|_| "watch folders runtime is unavailable".to_owned())?;
        Ok(runtime.document.clone())
    }

    pub(crate) fn save_document(&self, document: WatchFoldersDocument) -> Result<(), String> {
        save_watch_folders_to(&self.config_directory, &document)?;
        self.reload(document)
    }

    pub(crate) fn set_paused(&self, paused: bool) -> Result<WatchFoldersDocument, String> {
        let mut document = self.load_document()?;
        document.paused = paused;
        self.save_document(document.clone())?;
        Ok(document)
    }

    pub(crate) fn update_output_guard(&self, guard: WatchOutputGuard) -> Result<(), String> {
        self.command_tx
            .send(WatchCommand::UpdateOutputGuard { guard })
            .map_err(|_| "watch folders worker is unavailable".to_owned())
    }

    pub(crate) fn register_recent_output(&self, path: PathBuf) {
        let _ = self
            .command_tx
            .send(WatchCommand::RegisterRecentOutput { path });
    }

    pub(crate) fn report_failure(&self, path: PathBuf, reason: String) -> Result<(), String> {
        self.command_tx
            .send(WatchCommand::ReportFailure { path, reason })
            .map_err(|_| "watch folders worker is unavailable".to_owned())
    }

    pub(crate) fn clear_quarantine(&self) -> Result<WatchFoldersDocument, String> {
        let mut document = self.load_document()?;
        document.quarantined.clear();
        save_watch_folders_to(&self.config_directory, &document)?;
        self.command_tx
            .send(WatchCommand::ClearQuarantine)
            .map_err(|_| "watch folders worker is unavailable".to_owned())?;
        Ok(document)
    }

    pub(crate) fn rescan(&self) -> Result<(), String> {
        self.command_tx
            .send(WatchCommand::Rescan)
            .map_err(|_| "watch folders worker is unavailable".to_owned())
    }

    fn reload(&self, document: WatchFoldersDocument) -> Result<(), String> {
        self.command_tx
            .send(WatchCommand::Reload { document })
            .map_err(|_| "watch folders worker is unavailable".to_owned())
    }
}

impl Drop for WatchService {
    fn drop(&mut self) {
        let _ = self.command_tx.send(WatchCommand::Shutdown);
        if let Ok(mut worker) = self.worker.lock()
            && let Some(handle) = worker.take()
        {
            let _ = handle.join();
        }
    }
}

fn watch_worker(
    app: AppHandle,
    runtime: Arc<Mutex<WatchRuntime>>,
    command_rx: Receiver<WatchCommand>,
) {
    let mut notify_paths: Vec<(String, PathBuf, bool)> = Vec::new();
    let mut watcher: Option<notify::RecommendedWatcher> = None;

    loop {
        match command_rx.recv_timeout(DEBOUNCE_TICK) {
            Ok(WatchCommand::Shutdown) => break,
            Ok(WatchCommand::Reload { document }) => {
                if let Ok(mut runtime) = runtime.lock() {
                    runtime.document = document;
                    runtime.pending.clear();
                    runtime.emitted.clear();
                    runtime.last_error = None;
                }
                rebuild_watchers(&app, &runtime, &mut watcher, &mut notify_paths);
                emit_status_from_runtime(&app, &runtime, true);
                perform_startup_scans(&app, &runtime);
            }
            Ok(WatchCommand::Rescan) => {
                rebuild_watchers(&app, &runtime, &mut watcher, &mut notify_paths);
                perform_startup_scans(&app, &runtime);
            }
            Ok(WatchCommand::RegisterRecentOutput { path }) => {
                if let Ok(mut runtime) = runtime.lock() {
                    runtime.recent_outputs.insert(path, Instant::now());
                }
            }
            Ok(WatchCommand::ReportFailure { path, reason }) => {
                let mut quarantined_event = None;
                if let Ok(mut runtime) = runtime.lock() {
                    let count = {
                        let entry = runtime
                            .failure_counts
                            .entry(path.clone())
                            .and_modify(|value| *value = value.saturating_add(1))
                            .or_insert(1);
                        *entry
                    };
                    if count >= WATCH_FAILURE_QUARANTINE_THRESHOLD {
                        if let Some(existing) = runtime
                            .document
                            .quarantined
                            .iter_mut()
                            .find(|entry| entry.path == path)
                        {
                            existing.reason = reason.clone();
                            existing.failure_count = count;
                        } else if runtime.document.quarantined.len()
                            < crate::watch_config::MAX_QUARANTINED_PATHS
                        {
                            runtime.document.quarantined.push(QuarantinedPath {
                                path: path.clone(),
                                reason: reason.clone(),
                                failure_count: count,
                            });
                        }
                        quarantined_event = Some((
                            path.clone(),
                            reason.clone(),
                            count,
                            runtime.document.clone(),
                            runtime.config_directory.clone(),
                        ));
                    }
                }
                if let Some((path, reason, count, document, config_directory)) = quarantined_event {
                    let _ = save_watch_folders_to(&config_directory, &document);
                    let _ = app.emit(
                        WATCH_QUARANTINED_EVENT,
                        WatchCandidateQuarantined {
                            path: path.display().to_string(),
                            reason,
                            failure_count: count,
                        },
                    );
                }
                emit_status_from_runtime(&app, &runtime, true);
            }
            Ok(WatchCommand::ClearQuarantine) => {
                if let Ok(mut runtime) = runtime.lock() {
                    runtime.document.quarantined.clear();
                    runtime.failure_counts.clear();
                    runtime.emitted.clear();
                }
                emit_status_from_runtime(&app, &runtime, true);
            }
            Ok(WatchCommand::UpdateOutputGuard { guard }) => {
                if let Ok(mut runtime) = runtime.lock() {
                    runtime.output_guard = guard;
                }
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {}
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
        }
        process_pending(&app, &runtime);
        prune_recent_outputs(&runtime);
    }
}

fn rebuild_watchers(
    app: &AppHandle,
    runtime: &Arc<Mutex<WatchRuntime>>,
    watcher: &mut Option<notify::RecommendedWatcher>,
    notify_paths: &mut Vec<(String, PathBuf, bool)>,
) {
    *watcher = None;
    notify_paths.clear();
    let Ok(runtime_guard) = runtime.lock() else {
        return;
    };
    if runtime_guard.document.paused {
        return;
    }
    for root in runtime_guard
        .document
        .roots
        .iter()
        .filter(|root| root.enabled)
    {
        notify_paths.push((root.id.clone(), root.path.clone(), root.recursive));
    }
    drop(runtime_guard);

    let runtime_for_callback = Arc::clone(runtime);
    let app_for_callback = app.clone();
    let callback_paths = notify_paths.clone();
    let result = notify::RecommendedWatcher::new(
        move |event: Result<notify::Event, notify::Error>| {
            let Ok(event) = event else {
                return;
            };
            for path in event.paths {
                let root_id = callback_paths.iter().find_map(|(id, root, recursive)| {
                    if path.starts_with(root) {
                        if *recursive || path.parent() == Some(root.as_path()) {
                            Some(id.clone())
                        } else {
                            None
                        }
                    } else {
                        None
                    }
                });
                let Some(root_id) = root_id else {
                    continue;
                };
                note_path(&app_for_callback, &runtime_for_callback, root_id, path);
            }
        },
        notify::Config::default(),
    );
    let Ok(mut active_watcher) = result else {
        if let Ok(mut runtime) = runtime.lock() {
            runtime.last_error = Some("could not create filesystem watcher".to_owned());
        }
        emit_status_from_runtime(app, runtime, true);
        return;
    };
    for (_, root, recursive) in notify_paths.iter() {
        let mode = if *recursive {
            notify::RecursiveMode::Recursive
        } else {
            notify::RecursiveMode::NonRecursive
        };
        if let Err(error) = active_watcher.watch(root.as_path(), mode)
            && let Ok(mut runtime) = runtime.lock()
        {
            runtime.last_error = Some(format!("could not watch {}: {error}", root.display()));
        }
    }
    *watcher = Some(active_watcher);
}

fn perform_startup_scans(app: &AppHandle, runtime: &Arc<Mutex<WatchRuntime>>) {
    let roots: Vec<(String, PathBuf, bool, StartupScan)> = {
        let Ok(runtime_guard) = runtime.lock() else {
            return;
        };
        if runtime_guard.document.paused {
            return;
        }
        runtime_guard
            .document
            .roots
            .iter()
            .filter(|root| root.enabled && root.startup_scan == StartupScan::ExistingOnly)
            .map(|root| {
                (
                    root.id.clone(),
                    root.path.clone(),
                    root.recursive,
                    root.startup_scan,
                )
            })
            .collect()
    };
    for (root_id, root_path, recursive, _) in roots {
        let candidates = discover_images(std::slice::from_ref(&root_path), recursive);
        for candidate in candidates {
            note_path(app, runtime, root_id.clone(), candidate.path);
        }
    }
}

fn note_path(app: &AppHandle, runtime: &Arc<Mutex<WatchRuntime>>, root_id: String, path: PathBuf) {
    let metadata = match fs::metadata(&path) {
        Ok(metadata) if metadata.is_file() => metadata,
        _ => return,
    };
    let modified_ms = metadata
        .modified()
        .ok()
        .and_then(|time| time.duration_since(UNIX_EPOCH).ok())
        .map(|duration| duration.as_millis())
        .unwrap_or(0);
    if let Ok(mut runtime) = runtime.lock() {
        runtime.pending.insert(
            path,
            PendingFile {
                size_bytes: metadata.len(),
                modified_ms,
                last_seen: Instant::now(),
                root_id,
            },
        );
    }
    let _ = app;
}

fn process_pending(app: &AppHandle, runtime: &Arc<Mutex<WatchRuntime>>) {
    let ready = {
        let Ok(mut runtime) = runtime.lock() else {
            return;
        };
        if runtime.document.paused {
            return;
        }
        let stability = Duration::from_millis(runtime.document.stability_ms);
        let now = Instant::now();
        let mut ready = Vec::new();
        runtime.pending.retain(|path, pending| {
            let Ok(metadata) = fs::metadata(path) else {
                return false;
            };
            if !metadata.is_file() {
                return false;
            }
            let modified_ms = metadata
                .modified()
                .ok()
                .and_then(|time| time.duration_since(UNIX_EPOCH).ok())
                .map(|duration| duration.as_millis())
                .unwrap_or(0);
            if metadata.len() != pending.size_bytes || modified_ms != pending.modified_ms {
                pending.size_bytes = metadata.len();
                pending.modified_ms = modified_ms;
                pending.last_seen = now;
                return true;
            }
            if now.duration_since(pending.last_seen) < stability {
                return true;
            }
            ready.push((pending.root_id.clone(), path.clone()));
            false
        });
        ready
    };

    for (root_id, path) in ready {
        if let Some(candidate) = evaluate_candidate(app, runtime, &root_id, &path) {
            let _ = app.emit(WATCH_CANDIDATE_EVENT, candidate);
        }
    }
    emit_status_from_runtime(app, runtime, false);
}

fn evaluate_candidate(
    app: &AppHandle,
    runtime: &Arc<Mutex<WatchRuntime>>,
    root_id: &str,
    path: &Path,
) -> Option<WatchCandidateReady> {
    let Ok(mut runtime) = runtime.lock() else {
        return None;
    };
    if runtime.document.paused {
        return None;
    }
    if runtime.emitted.contains(path) {
        return None;
    }
    if runtime
        .document
        .quarantined
        .iter()
        .any(|entry| entry.path == path)
    {
        return None;
    }
    if runtime.recent_outputs.contains_key(path) {
        return None;
    }
    if is_temporary_write(path) {
        return None;
    }
    if !bg_io::is_supported_image(path) {
        return None;
    }
    if runtime.output_guard.looks_like_output(path) {
        return None;
    }
    let metadata = fs::metadata(path).ok()?;
    if !metadata.is_file() {
        return None;
    }
    runtime.emitted.insert(path.to_path_buf());
    let name = path
        .file_name()
        .map(|value| value.to_string_lossy().into_owned())
        .unwrap_or_else(|| "image".to_owned());
    let _ = app;
    Some(WatchCandidateReady {
        root_id: root_id.to_owned(),
        path: path.display().to_string(),
        name,
        size_bytes: metadata.len(),
    })
}

fn is_temporary_write(path: &Path) -> bool {
    let Some(file_name) = path.file_name().and_then(|value| value.to_str()) else {
        return true;
    };
    if file_name.starts_with('.') {
        return true;
    }
    if file_name.ends_with(".tmp") || file_name.contains(".tmp") {
        return true;
    }
    false
}

fn prune_recent_outputs(runtime: &Arc<Mutex<WatchRuntime>>) {
    if let Ok(mut runtime) = runtime.lock() {
        let now = Instant::now();
        runtime
            .recent_outputs
            .retain(|_, seen| now.duration_since(*seen) < RECENT_OUTPUT_TTL);
    }
}

fn emit_status_from_runtime(app: &AppHandle, runtime: &Arc<Mutex<WatchRuntime>>, force: bool) {
    let status = {
        let Ok(mut runtime) = runtime.lock() else {
            return;
        };
        let status = WatchFolderStatus {
            paused: runtime.document.paused,
            auto_process: runtime.document.auto_process,
            active_roots: runtime
                .document
                .roots
                .iter()
                .filter(|root| root.enabled)
                .count(),
            quarantined_count: runtime.document.quarantined.len(),
            last_error: runtime.last_error.clone(),
        };
        if !force && runtime.last_emitted_status.as_ref() == Some(&status) {
            return;
        }
        runtime.last_emitted_status = Some(status.clone());
        status
    };
    let _ = app.emit(WATCH_STATUS_EVENT, status);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn output_guard_detects_prefixed_and_suffixed_names() {
        let directory = tempfile::tempdir().unwrap();
        let source = directory.path().join("photo.jpg");
        fs::write(&source, b"fake-jpeg").unwrap();
        let guard = WatchOutputGuard {
            prefix: "ready_".to_owned(),
            suffix: "_no_bg".to_owned(),
            encode_extension: "png".to_owned(),
        };
        let path = directory.path().join("ready_photo_no_bg.png");
        assert!(guard.looks_like_output(&path));
    }

    #[test]
    fn temporary_writes_are_ignored() {
        assert!(is_temporary_write(Path::new("/tmp/.hidden.png")));
        assert!(is_temporary_write(Path::new("/tmp/output.tmp")));
        assert!(!is_temporary_write(Path::new("/tmp/photo.jpg")));
    }
}
