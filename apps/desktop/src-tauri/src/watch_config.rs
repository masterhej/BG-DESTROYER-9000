use std::{
    fs,
    io::Write,
    path::{Component, Path, PathBuf},
};

use serde::{Deserialize, Serialize};
use tempfile::NamedTempFile;
use uuid::Uuid;

pub(crate) const WATCH_FILE_NAME: &str = "watch-folders-v1.json";
pub(crate) const WATCH_SCHEMA_VERSION: u8 = 1;
pub(crate) const MAX_WATCH_ROOTS: usize = 10;
pub(crate) const MAX_QUARANTINED_PATHS: usize = 500;
pub(crate) const DEFAULT_STABILITY_MS: u64 = 750;
pub(crate) const MAX_STABILITY_MS: u64 = 10_000;
pub(crate) const WATCH_FAILURE_QUARANTINE_THRESHOLD: u8 = 3;

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) enum StartupScan {
    None,
    ExistingOnly,
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct WatchRoot {
    pub(crate) id: String,
    pub(crate) path: PathBuf,
    pub(crate) enabled: bool,
    pub(crate) recursive: bool,
    pub(crate) startup_scan: StartupScan,
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct QuarantinedPath {
    pub(crate) path: PathBuf,
    pub(crate) reason: String,
    pub(crate) failure_count: u8,
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct WatchFoldersDocument {
    pub(crate) version: u8,
    pub(crate) paused: bool,
    pub(crate) auto_process: bool,
    pub(crate) stability_ms: u64,
    pub(crate) roots: Vec<WatchRoot>,
    pub(crate) quarantined: Vec<QuarantinedPath>,
}

impl Default for WatchFoldersDocument {
    fn default() -> Self {
        Self {
            version: WATCH_SCHEMA_VERSION,
            paused: true,
            auto_process: false,
            stability_ms: DEFAULT_STABILITY_MS,
            roots: Vec::new(),
            quarantined: Vec::new(),
        }
    }
}

pub(crate) fn load_watch_folders_from(directory: &Path) -> Result<WatchFoldersDocument, String> {
    let path = directory.join(WATCH_FILE_NAME);
    if !path.is_file() {
        return Ok(WatchFoldersDocument::default());
    }
    let bytes =
        fs::read(&path).map_err(|error| format!("could not read watch folders: {error}"))?;
    let document = serde_json::from_slice::<WatchFoldersDocument>(&bytes)
        .map_err(|error| format!("could not decode watch folders: {error}"))?;
    validate_watch_folders(&document)?;
    Ok(document)
}

pub(crate) fn save_watch_folders_to(
    directory: &Path,
    document: &WatchFoldersDocument,
) -> Result<(), String> {
    validate_watch_folders(document)?;
    fs::create_dir_all(directory)
        .map_err(|error| format!("could not create watch folders directory: {error}"))?;
    let bytes = serde_json::to_vec_pretty(document)
        .map_err(|error| format!("could not encode watch folders: {error}"))?;
    let mut temporary = NamedTempFile::new_in(directory)
        .map_err(|error| format!("could not create watch folders file: {error}"))?;
    temporary
        .write_all(&bytes)
        .and_then(|_| temporary.as_file().sync_all())
        .map_err(|error| format!("could not write watch folders: {error}"))?;
    temporary
        .persist(directory.join(WATCH_FILE_NAME))
        .map_err(|error| format!("could not publish watch folders: {error}"))?;
    Ok(())
}

pub(crate) fn validate_watch_root_path(path: &Path) -> Result<PathBuf, String> {
    if !path.is_absolute() {
        return Err("watch root must be an absolute path".to_owned());
    }
    for component in path.components() {
        if matches!(component, Component::ParentDir) {
            return Err("watch root must not contain parent-directory traversal".to_owned());
        }
    }
    let canonical =
        fs::canonicalize(path).map_err(|error| format!("watch root is not accessible: {error}"))?;
    if !canonical.is_dir() {
        return Err("watch root must be a directory".to_owned());
    }
    Ok(canonical)
}

pub(crate) fn validate_watch_folders(document: &WatchFoldersDocument) -> Result<(), String> {
    if document.version != WATCH_SCHEMA_VERSION {
        return Err("unsupported watch folders version".to_owned());
    }
    if document.roots.len() > MAX_WATCH_ROOTS {
        return Err(format!(
            "watch folders may contain at most {MAX_WATCH_ROOTS} roots"
        ));
    }
    if document.quarantined.len() > MAX_QUARANTINED_PATHS {
        return Err(format!(
            "watch quarantine may contain at most {MAX_QUARANTINED_PATHS} paths"
        ));
    }
    if document.stability_ms == 0 || document.stability_ms > MAX_STABILITY_MS {
        return Err(format!(
            "watch stability must be between 1 and {MAX_STABILITY_MS} milliseconds"
        ));
    }
    let mut seen_roots = std::collections::HashSet::new();
    for root in &document.roots {
        if root.id.trim().is_empty() || Uuid::parse_str(&root.id).is_err() {
            return Err("watch root id must be a UUID".to_owned());
        }
        let canonical = validate_watch_root_path(&root.path)?;
        if !seen_roots.insert(canonical) {
            return Err("duplicate watch roots are not allowed".to_owned());
        }
    }
    let mut seen_quarantine = std::collections::HashSet::new();
    for entry in &document.quarantined {
        if entry.path.as_os_str().is_empty() {
            return Err("quarantined path must not be empty".to_owned());
        }
        if entry.reason.trim().is_empty() {
            return Err("quarantine reason must not be empty".to_owned());
        }
        if !seen_quarantine.insert(entry.path.clone()) {
            return Err("duplicate quarantined paths are not allowed".to_owned());
        }
    }
    Ok(())
}

pub(crate) fn new_watch_root(path: PathBuf, recursive: bool) -> Result<WatchRoot, String> {
    let canonical = validate_watch_root_path(&path)?;
    Ok(WatchRoot {
        id: Uuid::new_v4().to_string(),
        path: canonical,
        enabled: true,
        recursive,
        startup_scan: StartupScan::ExistingOnly,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;

    #[test]
    fn default_document_is_paused_with_no_roots() {
        let document = WatchFoldersDocument::default();
        validate_watch_folders(&document).expect("default document is valid");
        assert!(document.paused);
        assert!(!document.auto_process);
    }

    #[test]
    fn rejects_parent_directory_traversal_in_roots() {
        let document = WatchFoldersDocument {
            roots: vec![WatchRoot {
                id: Uuid::new_v4().to_string(),
                path: PathBuf::from("/tmp/../etc"),
                enabled: true,
                recursive: true,
                startup_scan: StartupScan::None,
            }],
            ..WatchFoldersDocument::default()
        };
        assert!(validate_watch_folders(&document).is_err());
    }

    #[test]
    fn round_trips_through_atomic_save() {
        let directory = tempdir().unwrap();
        let root_directory = directory.path().join("incoming");
        fs::create_dir(&root_directory).unwrap();
        let mut document = WatchFoldersDocument {
            paused: false,
            auto_process: true,
            ..WatchFoldersDocument::default()
        };
        document
            .roots
            .push(new_watch_root(root_directory, true).expect("root should validate"));
        save_watch_folders_to(directory.path(), &document).expect("save");
        let loaded = load_watch_folders_from(directory.path()).expect("load");
        assert_eq!(loaded, document);
    }
}
