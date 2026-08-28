use std::{
    collections::HashSet,
    fs,
    io::Write,
    path::{Path, PathBuf},
    time::{SystemTime, UNIX_EPOCH},
};

use bg_core::{ImageCandidate, ImagePipeline, JobState};
use serde::{Deserialize, Serialize};
use tempfile::NamedTempFile;
use uuid::Uuid;

const HISTORY_FILE_NAME: &str = "workflow-history-v1.json";
const HISTORY_SCHEMA_VERSION: u8 = 1;
pub(crate) const HISTORY_RETENTION_DAYS: u16 = 30;
pub(crate) const MAX_HISTORY_RUNS: usize = 100;
pub(crate) const MAX_HISTORY_RESULTS: usize = 20_000;
const MAX_HISTORY_DOCUMENT_BYTES: u64 = 16 * 1024 * 1024;
const MAX_HISTORY_ERROR_BYTES: usize = 4_096;

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) enum ByteDeltaKind {
    Smaller,
    Larger,
    Unchanged,
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct ByteDelta {
    pub(crate) kind: ByteDeltaKind,
    pub(crate) bytes: u64,
}

impl ByteDelta {
    fn between(input: u64, output: u64) -> Self {
        match output.cmp(&input) {
            std::cmp::Ordering::Less => Self {
                kind: ByteDeltaKind::Smaller,
                bytes: input - output,
            },
            std::cmp::Ordering::Greater => Self {
                kind: ByteDeltaKind::Larger,
                bytes: output - input,
            },
            std::cmp::Ordering::Equal => Self {
                kind: ByteDeltaKind::Unchanged,
                bytes: 0,
            },
        }
    }
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct HistoryOutput {
    pub(crate) path: PathBuf,
    pub(crate) size_bytes: u64,
    pub(crate) width: u32,
    pub(crate) height: u32,
    pub(crate) format: String,
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct HistoryFileResult {
    pub(crate) request_id: Uuid,
    pub(crate) input_path: PathBuf,
    pub(crate) input_name: String,
    pub(crate) input_size_bytes: Option<u64>,
    pub(crate) state: JobState,
    pub(crate) output: Option<HistoryOutput>,
    pub(crate) output_size_delta: Option<ByteDelta>,
    pub(crate) elapsed_ms: Option<u64>,
    pub(crate) error: Option<String>,
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) enum HistoryEngineKind {
    ConversionOnly,
    GraphicsMethod,
    AiModel,
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct HistoryEngineSnapshot {
    pub(crate) kind: HistoryEngineKind,
    pub(crate) id: Option<String>,
    pub(crate) display_name: String,
    pub(crate) model_version: Option<String>,
    pub(crate) model_sha256: Option<String>,
    pub(crate) model_size_bytes: Option<u64>,
}

impl HistoryFileResult {
    pub(crate) fn completed(
        request_id: Uuid,
        input_path: PathBuf,
        input_size_bytes: u64,
        output: HistoryOutput,
        elapsed_ms: u64,
    ) -> Self {
        Self {
            request_id,
            input_name: input_name(&input_path),
            input_path,
            input_size_bytes: Some(input_size_bytes),
            state: JobState::Completed,
            output_size_delta: Some(ByteDelta::between(input_size_bytes, output.size_bytes)),
            output: Some(output),
            elapsed_ms: Some(elapsed_ms),
            error: None,
        }
    }

    pub(crate) fn terminal(
        request_id: Uuid,
        input_path: PathBuf,
        state: JobState,
        error: Option<String>,
    ) -> Self {
        Self {
            request_id,
            input_name: input_name(&input_path),
            input_size_bytes: fs::metadata(&input_path)
                .ok()
                .map(|metadata| metadata.len()),
            input_path,
            state,
            output: None,
            output_size_delta: None,
            elapsed_ms: None,
            error: error.map(|message| bounded_error(&message)),
        }
    }
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct HistoryRun {
    pub(crate) id: Uuid,
    pub(crate) started_at_unix_ms: u64,
    pub(crate) finished_at_unix_ms: u64,
    pub(crate) engine: HistoryEngineSnapshot,
    pub(crate) pipeline: ImagePipeline,
    pub(crate) results: Vec<HistoryFileResult>,
    pub(crate) completed: usize,
    pub(crate) skipped: usize,
    pub(crate) failed: usize,
    pub(crate) cancelled: usize,
    pub(crate) completed_input_bytes: u64,
    pub(crate) completed_output_bytes: u64,
    /// Actual bytes occupied by newly generated completed outputs. Inputs are
    /// retained, so an output-vs-input reduction is not described as freed disk.
    pub(crate) generated_storage_bytes: u64,
    pub(crate) output_size_delta: ByteDelta,
}

impl HistoryRun {
    pub(crate) fn new(
        id: Uuid,
        started_at_unix_ms: u64,
        engine: HistoryEngineSnapshot,
        pipeline: ImagePipeline,
        results: Vec<HistoryFileResult>,
    ) -> Self {
        let completed = results
            .iter()
            .filter(|result| result.state == JobState::Completed)
            .count();
        let skipped = results
            .iter()
            .filter(|result| result.state == JobState::Skipped)
            .count();
        let failed = results
            .iter()
            .filter(|result| result.state == JobState::Failed)
            .count();
        let cancelled = results
            .iter()
            .filter(|result| result.state == JobState::Cancelled)
            .count();
        let completed_input_bytes = results
            .iter()
            .filter(|result| result.state == JobState::Completed)
            .filter_map(|result| result.input_size_bytes)
            .fold(0_u64, u64::saturating_add);
        let completed_output_bytes = results
            .iter()
            .filter_map(|result| result.output.as_ref())
            .map(|output| output.size_bytes)
            .fold(0_u64, u64::saturating_add);
        let finished_at_unix_ms = unix_time_ms().max(started_at_unix_ms);
        Self {
            id,
            started_at_unix_ms,
            finished_at_unix_ms,
            engine,
            pipeline,
            results,
            completed,
            skipped,
            failed,
            cancelled,
            completed_input_bytes,
            completed_output_bytes,
            generated_storage_bytes: completed_output_bytes,
            output_size_delta: ByteDelta::between(completed_input_bytes, completed_output_bytes),
        }
    }
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct HistoryDocument {
    version: u8,
    runs: Vec<HistoryRun>,
}

impl Default for HistoryDocument {
    fn default() -> Self {
        Self {
            version: HISTORY_SCHEMA_VERSION,
            runs: Vec::new(),
        }
    }
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct HistorySnapshot {
    pub(crate) version: u8,
    pub(crate) retention_days: u16,
    pub(crate) maximum_runs: usize,
    pub(crate) maximum_results: usize,
    pub(crate) document_bytes: u64,
    pub(crate) runs: Vec<HistoryRun>,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) enum HistoryRerunBlockerKind {
    MissingInput,
    UnsupportedInput,
    MissingModel,
    CorruptModel,
    ChangedModel,
    UnavailableEngine,
    MissingBackground,
    MissingOutputDirectory,
    UnsupportedSettings,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct HistoryRerunBlocker {
    pub(crate) kind: HistoryRerunBlockerKind,
    pub(crate) path: Option<PathBuf>,
    pub(crate) message: String,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct HistoryRerunPreparation {
    pub(crate) run_id: Uuid,
    pub(crate) ready: bool,
    pub(crate) pipeline: ImagePipeline,
    pub(crate) candidates: Vec<ImageCandidate>,
    pub(crate) blockers: Vec<HistoryRerunBlocker>,
}

pub(crate) fn unix_time_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis()
        .try_into()
        .unwrap_or(u64::MAX)
}

pub(crate) fn load_history_from(directory: &Path) -> Result<HistorySnapshot, String> {
    let (mut document, existed) = load_document(directory)?;
    let pruned = prune_document(&mut document, unix_time_ms());
    if pruned {
        if document.runs.is_empty() {
            remove_history_file(directory)?;
        } else {
            save_document(directory, &document)?;
        }
    }
    snapshot(
        document,
        existed && !pruned || history_path(directory).exists(),
    )
}

pub(crate) fn append_history_run(
    directory: &Path,
    run: HistoryRun,
) -> Result<HistorySnapshot, String> {
    validate_run(&run)?;
    if run.results.len() > MAX_HISTORY_RESULTS {
        return Err(format!(
            "one history run cannot contain more than {MAX_HISTORY_RESULTS} file results"
        ));
    }
    let (mut document, _) = load_document(directory)?;
    if document.runs.iter().any(|candidate| candidate.id == run.id) {
        return Err("history run ID already exists".to_owned());
    }
    document.runs.push(run);
    prune_document(&mut document, unix_time_ms());
    validate_document(&document)?;
    save_document(directory, &document)?;
    snapshot(document, true)
}

pub(crate) fn delete_history_run_from(
    directory: &Path,
    id: Uuid,
) -> Result<HistorySnapshot, String> {
    let (mut document, _) = load_document(directory)?;
    let previous = document.runs.len();
    document.runs.retain(|run| run.id != id);
    if document.runs.len() == previous {
        return Err("history run no longer exists".to_owned());
    }
    if document.runs.is_empty() {
        remove_history_file(directory)?;
        return snapshot(document, false);
    }
    save_document(directory, &document)?;
    snapshot(document, true)
}

pub(crate) fn clear_history_from(directory: &Path) -> Result<HistorySnapshot, String> {
    remove_history_file(directory)?;
    snapshot(HistoryDocument::default(), false)
}

pub(crate) fn export_history_from(directory: &Path, destination: &Path) -> Result<(), String> {
    if !destination.is_absolute()
        || destination.file_name().is_none()
        || destination
            .components()
            .any(|component| matches!(component, std::path::Component::ParentDir))
    {
        return Err("choose an absolute history export filename without `..`".to_owned());
    }
    if destination == history_path(directory) {
        return Err("history cannot be exported over its live store".to_owned());
    }
    let parent = destination
        .parent()
        .ok_or_else(|| "history export has no parent directory".to_owned())?;
    if !parent.is_dir() {
        return Err("history export directory does not exist".to_owned());
    }
    let (mut document, _) = load_document(directory)?;
    prune_document(&mut document, unix_time_ms());
    validate_document(&document)?;
    let bytes = encode_document(&document)?;
    atomic_write(parent, destination, &bytes, "history export")
}

pub(crate) fn find_history_run(directory: &Path, id: Uuid) -> Result<HistoryRun, String> {
    load_history_from(directory)?
        .runs
        .into_iter()
        .find(|run| run.id == id)
        .ok_or_else(|| "history run no longer exists or has expired".to_owned())
}

fn history_path(directory: &Path) -> PathBuf {
    directory.join(HISTORY_FILE_NAME)
}

fn load_document(directory: &Path) -> Result<(HistoryDocument, bool), String> {
    let path = history_path(directory);
    let metadata = match fs::metadata(&path) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            return Ok((HistoryDocument::default(), false));
        }
        Err(error) => return Err(format!("could not inspect local history: {error}")),
    };
    if !metadata.is_file() || metadata.len() > MAX_HISTORY_DOCUMENT_BYTES {
        return Err("local history is not a bounded regular file".to_owned());
    }
    let bytes =
        fs::read(&path).map_err(|error| format!("could not read local history: {error}"))?;
    let document = serde_json::from_slice::<HistoryDocument>(&bytes)
        .map_err(|error| format!("local history is invalid: {error}"))?;
    validate_document(&document)?;
    Ok((document, true))
}

fn save_document(directory: &Path, document: &HistoryDocument) -> Result<(), String> {
    validate_document(document)?;
    fs::create_dir_all(directory)
        .map_err(|error| format!("could not create local history directory: {error}"))?;
    let bytes = encode_document(document)?;
    if bytes.len() as u64 > MAX_HISTORY_DOCUMENT_BYTES {
        return Err("local history exceeds its 16 MiB document limit".to_owned());
    }
    atomic_write(directory, &history_path(directory), &bytes, "local history")
}

fn encode_document(document: &HistoryDocument) -> Result<Vec<u8>, String> {
    serde_json::to_vec_pretty(document)
        .map_err(|error| format!("could not encode local history: {error}"))
}

fn atomic_write(
    parent: &Path,
    destination: &Path,
    bytes: &[u8],
    label: &str,
) -> Result<(), String> {
    let mut temporary = NamedTempFile::new_in(parent)
        .map_err(|error| format!("could not create {label} temporary file: {error}"))?;
    temporary
        .write_all(bytes)
        .and_then(|_| temporary.as_file().sync_all())
        .map_err(|error| format!("could not write {label}: {error}"))?;
    temporary
        .persist(destination)
        .map_err(|error| format!("could not publish {label}: {error}"))?;
    Ok(())
}

fn remove_history_file(directory: &Path) -> Result<(), String> {
    match fs::remove_file(history_path(directory)) {
        Ok(()) => Ok(()),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(format!("could not clear local history: {error}")),
    }
}

fn snapshot(document: HistoryDocument, exists: bool) -> Result<HistorySnapshot, String> {
    let document_bytes = if exists {
        encode_document(&document)?.len() as u64
    } else {
        0
    };
    Ok(HistorySnapshot {
        version: HISTORY_SCHEMA_VERSION,
        retention_days: HISTORY_RETENTION_DAYS,
        maximum_runs: MAX_HISTORY_RUNS,
        maximum_results: MAX_HISTORY_RESULTS,
        document_bytes,
        runs: document.runs,
    })
}

fn prune_document(document: &mut HistoryDocument, now_ms: u64) -> bool {
    let before = document.runs.iter().map(|run| run.id).collect::<Vec<_>>();
    let retention_ms = u64::from(HISTORY_RETENTION_DAYS) * 24 * 60 * 60 * 1_000;
    let cutoff = now_ms.saturating_sub(retention_ms);
    document
        .runs
        .retain(|run| run.finished_at_unix_ms >= cutoff);
    document.runs.sort_by(|left, right| {
        right
            .finished_at_unix_ms
            .cmp(&left.finished_at_unix_ms)
            .then_with(|| right.id.cmp(&left.id))
    });
    document.runs.truncate(MAX_HISTORY_RUNS);
    let mut result_count = document
        .runs
        .iter()
        .map(|run| run.results.len())
        .sum::<usize>();
    while result_count > MAX_HISTORY_RESULTS {
        if let Some(removed) = document.runs.pop() {
            result_count -= removed.results.len();
        } else {
            break;
        }
    }
    before != document.runs.iter().map(|run| run.id).collect::<Vec<_>>()
}

fn validate_document(document: &HistoryDocument) -> Result<(), String> {
    if document.version != HISTORY_SCHEMA_VERSION {
        return Err("local history version is unsupported".to_owned());
    }
    if document.runs.len() > MAX_HISTORY_RUNS
        || document
            .runs
            .iter()
            .map(|run| run.results.len())
            .sum::<usize>()
            > MAX_HISTORY_RESULTS
    {
        return Err("local history exceeds its retained item limits".to_owned());
    }
    let mut run_ids = HashSet::new();
    for run in &document.runs {
        if !run_ids.insert(run.id) {
            return Err("local history contains duplicate run IDs".to_owned());
        }
        validate_run(run)?;
    }
    Ok(())
}

fn validate_run(run: &HistoryRun) -> Result<(), String> {
    if run.finished_at_unix_ms < run.started_at_unix_ms {
        return Err("history run timestamps are invalid".to_owned());
    }
    run.pipeline
        .validate()
        .map_err(|error| format!("history pipeline is invalid: {error}"))?;
    validate_engine_snapshot(&run.engine, &run.pipeline)?;
    let mut request_ids = HashSet::new();
    for result in &run.results {
        if !request_ids.insert(result.request_id) {
            return Err("history run contains duplicate request IDs".to_owned());
        }
        if result.input_name.is_empty() || result.input_name.chars().any(char::is_control) {
            return Err("history input name is invalid".to_owned());
        }
        if result
            .error
            .as_ref()
            .is_some_and(|error| error.is_empty() || error.len() > MAX_HISTORY_ERROR_BYTES)
        {
            return Err("history error text is invalid".to_owned());
        }
        match result.state {
            JobState::Completed => {
                let output = result
                    .output
                    .as_ref()
                    .ok_or_else(|| "completed history result has no output".to_owned())?;
                let input_bytes = result
                    .input_size_bytes
                    .ok_or_else(|| "completed history result has no input byte count".to_owned())?;
                if output.width == 0
                    || output.height == 0
                    || output.size_bytes == 0
                    || !matches!(
                        output.format.as_str(),
                        "png" | "jpeg" | "webp" | "bmp" | "tiff"
                    )
                    || result.elapsed_ms.is_none()
                    || result.error.is_some()
                    || result.output_size_delta
                        != Some(ByteDelta::between(input_bytes, output.size_bytes))
                {
                    return Err("completed history output facts are invalid".to_owned());
                }
            }
            JobState::Failed => {
                if result.output.is_some()
                    || result.output_size_delta.is_some()
                    || result.elapsed_ms.is_some()
                    || result.error.is_none()
                {
                    return Err("failed history result facts are invalid".to_owned());
                }
            }
            JobState::Skipped | JobState::Cancelled => {
                if result.output.is_some()
                    || result.output_size_delta.is_some()
                    || result.elapsed_ms.is_some()
                    || result.error.is_some()
                {
                    return Err("non-output history result facts are invalid".to_owned());
                }
            }
            JobState::Queued | JobState::Loading | JobState::Processing | JobState::Saving => {
                return Err("history cannot contain an in-progress result".to_owned());
            }
        }
    }

    let expected = HistoryRun::new(
        run.id,
        run.started_at_unix_ms,
        run.engine.clone(),
        run.pipeline.clone(),
        run.results.clone(),
    );
    if run.completed != expected.completed
        || run.skipped != expected.skipped
        || run.failed != expected.failed
        || run.cancelled != expected.cancelled
        || run.completed_input_bytes != expected.completed_input_bytes
        || run.completed_output_bytes != expected.completed_output_bytes
        || run.generated_storage_bytes != expected.generated_storage_bytes
        || run.output_size_delta != expected.output_size_delta
    {
        return Err("history run summary does not match its file results".to_owned());
    }
    Ok(())
}

fn validate_engine_snapshot(
    engine: &HistoryEngineSnapshot,
    pipeline: &ImagePipeline,
) -> Result<(), String> {
    if engine.display_name.is_empty() || engine.display_name.chars().any(char::is_control) {
        return Err("history engine display name is invalid".to_owned());
    }
    let removal_id = pipeline
        .operations
        .background_removal
        .as_ref()
        .map(|removal| removal.engine_id.as_str());
    match engine.kind {
        HistoryEngineKind::ConversionOnly => {
            if removal_id.is_some()
                || engine.id.is_some()
                || engine.model_version.is_some()
                || engine.model_sha256.is_some()
                || engine.model_size_bytes.is_some()
            {
                return Err("conversion-only history engine facts are invalid".to_owned());
            }
        }
        HistoryEngineKind::GraphicsMethod => {
            if removal_id != engine.id.as_deref()
                || engine.id.as_deref() != Some("graphics-text")
                || engine.model_version.is_some()
                || engine.model_sha256.is_some()
                || engine.model_size_bytes.is_some()
            {
                return Err("graphics history engine facts are invalid".to_owned());
            }
        }
        HistoryEngineKind::AiModel => {
            let Some(id) = engine.id.as_deref() else {
                return Err("AI history engine ID is missing".to_owned());
            };
            let Some(version) = engine.model_version.as_deref() else {
                return Err("AI history model version is missing".to_owned());
            };
            let Some(sha256) = engine.model_sha256.as_deref() else {
                return Err("AI history model hash is missing".to_owned());
            };
            if removal_id != Some(id)
                || version.is_empty()
                || sha256.len() != 64
                || !sha256
                    .bytes()
                    .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
                || engine.model_size_bytes.is_none_or(|size| size == 0)
            {
                return Err("AI history engine facts are invalid".to_owned());
            }
        }
    }
    Ok(())
}

fn input_name(path: &Path) -> String {
    path.file_name()
        .and_then(|name| name.to_str())
        .unwrap_or("image")
        .to_owned()
}

fn bounded_error(message: &str) -> String {
    if message.len() <= MAX_HISTORY_ERROR_BYTES {
        return message.to_owned();
    }
    let mut end = MAX_HISTORY_ERROR_BYTES.saturating_sub(3);
    while !message.is_char_boundary(end) {
        end = end.saturating_sub(1);
    }
    format!("{}...", &message[..end])
}

#[cfg(test)]
mod tests {
    use super::*;
    use bg_core::ImagePipeline;
    use tempfile::tempdir;

    fn completed_run(input: &Path, started_at_unix_ms: u64) -> HistoryRun {
        let request_id = Uuid::new_v4();
        HistoryRun::new(
            Uuid::new_v4(),
            started_at_unix_ms,
            HistoryEngineSnapshot {
                kind: HistoryEngineKind::AiModel,
                id: Some("u2netp".to_owned()),
                display_name: "U2Net Portable".to_owned(),
                model_version: Some("1".to_owned()),
                model_sha256: Some("a".repeat(64)),
                model_size_bytes: Some(4_574_861),
            },
            ImagePipeline::default(),
            vec![HistoryFileResult::completed(
                request_id,
                input.to_path_buf(),
                1_000,
                HistoryOutput {
                    path: input.with_file_name("result.png"),
                    size_bytes: 400,
                    width: 20,
                    height: 10,
                    format: "png".to_owned(),
                },
                90,
            )],
        )
    }

    #[test]
    fn history_round_trip_records_exact_results_and_truthful_storage() {
        let directory = tempdir().expect("create history directory");
        let input = directory.path().join("input.png");
        fs::write(&input, b"fixture").expect("write input marker");
        let run = completed_run(&input, unix_time_ms());

        let snapshot = append_history_run(directory.path(), run.clone()).expect("append history");
        assert_eq!(snapshot.runs, vec![run]);
        assert!(snapshot.document_bytes > 0);
        assert_eq!(snapshot.runs[0].generated_storage_bytes, 400);
        assert_eq!(
            snapshot.runs[0].output_size_delta,
            ByteDelta {
                kind: ByteDeltaKind::Smaller,
                bytes: 600,
            }
        );
        assert!(history_path(directory.path()).is_file());
    }

    #[test]
    fn retention_delete_clear_and_export_are_bounded_and_explicit() {
        let directory = tempdir().expect("create history directory");
        let export_directory = tempdir().expect("create export directory");
        let input = directory.path().join("input.png");
        fs::write(&input, b"fixture").expect("write input marker");
        let expired_started = unix_time_ms()
            .saturating_sub((u64::from(HISTORY_RETENTION_DAYS) + 1) * 24 * 60 * 60 * 1_000);
        let mut expired = completed_run(&input, expired_started);
        expired.finished_at_unix_ms = expired_started;
        let current = completed_run(&input, unix_time_ms());

        let _ = append_history_run(directory.path(), expired).expect("append expired history");
        let snapshot =
            append_history_run(directory.path(), current.clone()).expect("append current");
        assert_eq!(snapshot.runs.len(), 1);
        assert_eq!(snapshot.runs[0].id, current.id);

        let export = export_directory.path().join("history.json");
        export_history_from(directory.path(), &export).expect("export history");
        let exported = fs::read_to_string(export).expect("read export");
        assert!(exported.contains(&current.id.to_string()));

        let empty = delete_history_run_from(directory.path(), current.id).expect("delete run");
        assert!(empty.runs.is_empty());
        assert_eq!(empty.document_bytes, 0);
        assert!(!history_path(directory.path()).exists());
        assert!(
            clear_history_from(directory.path())
                .unwrap()
                .runs
                .is_empty()
        );
    }

    #[test]
    fn strict_history_rejects_tampered_summary_and_in_progress_results() {
        let directory = tempdir().expect("create history directory");
        let input = directory.path().join("input.png");
        fs::write(&input, b"fixture").expect("write input marker");
        let mut run = completed_run(&input, unix_time_ms());
        run.completed_output_bytes += 1;
        assert!(append_history_run(directory.path(), run).is_err());

        let mut run = completed_run(&input, unix_time_ms());
        run.engine.model_sha256 = Some("not-a-sha256".to_owned());
        assert!(append_history_run(directory.path(), run).is_err());

        let invalid =
            HistoryFileResult::terminal(Uuid::new_v4(), input, JobState::Processing, None);
        let run = HistoryRun::new(
            Uuid::new_v4(),
            unix_time_ms(),
            HistoryEngineSnapshot {
                kind: HistoryEngineKind::AiModel,
                id: Some("u2netp".to_owned()),
                display_name: "U2Net Portable".to_owned(),
                model_version: Some("1".to_owned()),
                model_sha256: Some("a".repeat(64)),
                model_size_bytes: Some(4_574_861),
            },
            ImagePipeline::default(),
            vec![invalid],
        );
        assert!(append_history_run(directory.path(), run).is_err());
    }
}
