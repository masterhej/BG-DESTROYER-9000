use std::{
    collections::{BTreeMap, HashSet},
    fs,
    io::Cursor,
    io::Write,
    path::{Path, PathBuf},
    sync::{
        Arc, Mutex,
        atomic::{AtomicBool, AtomicU64, Ordering},
    },
};

use base64::{Engine, engine::general_purpose::STANDARD};
use bg_core::{
    BackgroundRemovalStage, BatchConcurrencyPolicy, BatchPerformanceMode, CollisionPolicy,
    CompositeStage, DEFAULT_ENGINE_ID, GRAPHICS_ENGINE_ID, GraphicsBackgroundPolicy,
    GraphicsMatteMode, ImageCandidate, ImagePipeline, JobProgress, JobState, OutputLocation,
    ProcessRequest,
};
use bg_inference::{
    BackgroundPrediction, GraphicsBackgroundRemover, GraphicsMatteRefinement,
    GraphicsRemovalOptions, InferenceCancellation, InferenceError, InferenceStage, ModelCatalog,
    ModelSpec, ModelState, ModelStore, OnnxBackgroundRemover,
};
use bg_pipeline::{
    BackgroundRemovalProcessor, OutputReservationRegistry, PipelineError, PipelineOutput,
    PlannedOutput, PlannedOutputDisposition, execute_image_pipeline_to,
    execute_image_pipeline_to_with_cancellation, plan_batch_outputs,
};
use image::ImageFormat;
use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, Manager, State};
use tempfile::NamedTempFile;

mod batch_executor;
mod context_actions;
mod history;
mod image_work;
mod packaged_smoke;
mod update;
mod watch;
mod watch_config;

use batch_executor::{BatchRunContext, batch_parallelism_class, run_batch};

use context_actions::{ContextActionStatus, parse_launch_paths};

use history::{
    HistoryEngineKind, HistoryEngineSnapshot, HistoryFileResult, HistoryRerunBlocker,
    HistoryRerunBlockerKind, HistoryRerunPreparation, HistoryRun, HistorySnapshot,
    append_history_run, clear_history_from, delete_history_run_from, export_history_from,
    find_history_run, load_history_from, unix_time_ms,
};
use image_work::ImageWorkCoordinator;
use watch::{WatchOutputGuard, WatchService};

use watch_config::{WatchFoldersDocument, new_watch_root};

const CONCURRENCY_POLICY_RELATIVE_PATH: &str = "models/benchmarks/concurrency-policy-v1.json";
const EMBEDDED_CONCURRENCY_POLICY: &str =
    include_str!("../../../../models/benchmarks/concurrency-policy-v1.json");
const MODEL_PROGRESS_EVENT: &str = "model-download-progress";
const LAUNCH_PATHS_EVENT: &str = "launch-paths-ready";
const THUMBNAIL_MAX_WIDTH: u32 = 160;
const THUMBNAIL_MAX_HEIGHT: u32 = 120;
const COMPARISON_PREVIEW_MAX_WIDTH: u32 = 1_400;
const COMPARISON_PREVIEW_MAX_HEIGHT: u32 = 1_000;
const PREFERENCES_FILE_NAME: &str = "preferences-v2.json";
const LEGACY_PREFERENCES_FILE_NAME: &str = "preferences-v1.json";
const PRESETS_FILE_NAME: &str = "presets-v1.json";
const JOB_PROGRESS_EVENT: &str = "job-progress";
const MAX_USER_PRESETS: usize = 50;
const MAX_PRESET_NAME_CHARS: usize = 48;

/// Deliberately excludes input/output paths, queue history, image metadata, and
/// any identifier. It is a small local processing-defaults document only.
#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Preferences {
    version: u8,
    history_enabled: bool,
    #[serde(default = "default_true")]
    removal_enabled: bool,
    engine_id: String,
    strength: u8,
    #[serde(default = "default_user_graphics_background_policy")]
    graphics_background_policy: String,
    prefix: String,
    suffix: String,
    numbering_enabled: bool,
    sequence_start: String,
    sequence_padding: String,
    collision_policy: String,
    resize_enabled: bool,
    resize_width: String,
    resize_height: String,
    resize_aspect: String,
    output_format: String,
    png_compression: String,
    jpeg_quality: u8,
    jpeg_background: String,
    #[serde(default = "default_saved_background_mode")]
    saved_background_mode: String,
    #[serde(default = "default_saved_background_color")]
    saved_background_color: String,
    #[serde(default = "default_blur_radius")]
    blur_radius: u8,
    #[serde(default = "default_batch_performance_mode")]
    batch_performance_mode: String,
}

/// Exact path-free schema used before workflow history existed. It is read
/// only when no current preferences file exists and migrates with history off.
#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct LegacyPreferences {
    version: u8,
    engine_id: String,
    strength: u8,
    #[serde(default = "default_user_graphics_background_policy")]
    graphics_background_policy: String,
    prefix: String,
    suffix: String,
    numbering_enabled: bool,
    sequence_start: String,
    sequence_padding: String,
    collision_policy: String,
    resize_enabled: bool,
    resize_width: String,
    resize_height: String,
    resize_aspect: String,
    output_format: String,
    png_compression: String,
    jpeg_quality: u8,
    jpeg_background: String,
}

impl From<LegacyPreferences> for Preferences {
    fn from(legacy: LegacyPreferences) -> Self {
        Self {
            version: 2,
            history_enabled: false,
            removal_enabled: true,
            engine_id: legacy.engine_id,
            strength: legacy.strength,
            graphics_background_policy: legacy.graphics_background_policy,
            prefix: legacy.prefix,
            suffix: legacy.suffix,
            numbering_enabled: legacy.numbering_enabled,
            sequence_start: legacy.sequence_start,
            sequence_padding: legacy.sequence_padding,
            collision_policy: legacy.collision_policy,
            resize_enabled: legacy.resize_enabled,
            resize_width: legacy.resize_width,
            resize_height: legacy.resize_height,
            resize_aspect: legacy.resize_aspect,
            output_format: legacy.output_format,
            png_compression: legacy.png_compression,
            jpeg_quality: legacy.jpeg_quality,
            jpeg_background: legacy.jpeg_background,
            saved_background_mode: default_saved_background_mode(),
            saved_background_color: default_saved_background_color(),
            blur_radius: default_blur_radius(),
            batch_performance_mode: default_batch_performance_mode(),
        }
    }
}

/// A path-free, versioned settings bundle. It is deliberately distinct from
/// preferences: saving a preset is an explicit action, and a preset must never
/// retain an output directory or custom-background image path.
#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct UserPreset {
    version: u8,
    id: String,
    name: String,
    settings: PresetSettings,
}

#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct PresetSettings {
    #[serde(default = "default_true")]
    removal_enabled: bool,
    engine_id: String,
    strength: u8,
    #[serde(default = "default_user_graphics_background_policy")]
    graphics_background_policy: String,
    prefix: String,
    suffix: String,
    numbering_enabled: bool,
    sequence_start: String,
    sequence_padding: String,
    collision_policy: String,
    resize_enabled: bool,
    resize_width: String,
    resize_height: String,
    resize_aspect: String,
    output_format: String,
    png_compression: String,
    jpeg_quality: u8,
    jpeg_background: String,
    saved_background_mode: String,
    saved_background_color: String,
    blur_radius: u8,
}

#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct PresetDocument {
    version: u8,
    presets: Vec<UserPreset>,
}

fn preferences_path(directory: &Path) -> PathBuf {
    directory.join(PREFERENCES_FILE_NAME)
}

fn legacy_preferences_path(directory: &Path) -> PathBuf {
    directory.join(LEGACY_PREFERENCES_FILE_NAME)
}

fn presets_path(directory: &Path) -> PathBuf {
    directory.join(PRESETS_FILE_NAME)
}

fn default_batch_performance_mode() -> String {
    BatchPerformanceMode::Standard.as_str().to_owned()
}

const fn default_true() -> bool {
    true
}

fn default_saved_background_mode() -> String {
    "none".to_owned()
}

fn default_saved_background_color() -> String {
    "#ffffff".to_owned()
}

const fn default_blur_radius() -> u8 {
    18
}

fn default_user_graphics_background_policy() -> String {
    "edgeConnected".to_owned()
}

fn validate_preferences(preferences: &Preferences) -> Result<(), String> {
    if preferences.version != 2 {
        return Err("preferences version is unsupported".to_owned());
    }
    if preferences.engine_id != GRAPHICS_ENGINE_ID {
        model_by_id(&preferences.engine_id)?;
    }
    if preferences.prefix.len() > 128 || preferences.suffix.len() > 128 {
        return Err("saved output affixes are too long".to_owned());
    }
    if preferences.strength > 100 || !(1..=100).contains(&preferences.jpeg_quality) {
        return Err("saved numeric preference is out of range".to_owned());
    }
    if !matches!(
        preferences.graphics_background_policy.as_str(),
        "allMatching" | "edgeConnected"
    ) {
        return Err("saved graphics background policy is unsupported".to_owned());
    }
    if !matches!(
        preferences.collision_policy.as_str(),
        "rename" | "skip" | "replaceExistingOutput"
    ) || !matches!(
        preferences.resize_aspect.as_str(),
        "fit" | "fill" | "stretch"
    ) || !matches!(
        preferences.output_format.as_str(),
        "png" | "jpeg" | "webp" | "bmp" | "tiff"
    ) || !matches!(
        preferences.png_compression.as_str(),
        "fast" | "balanced" | "smallest"
    ) {
        return Err("saved preference contains an unsupported option".to_owned());
    }
    for value in [
        &preferences.sequence_start,
        &preferences.sequence_padding,
        &preferences.resize_width,
        &preferences.resize_height,
    ] {
        if value.len() > 10 || value.is_empty() || !value.bytes().all(|byte| byte.is_ascii_digit())
        {
            return Err("saved numeric text preference is invalid".to_owned());
        }
    }
    if preferences.jpeg_background.len() != 7
        || !preferences.jpeg_background.starts_with('#')
        || !preferences.jpeg_background[1..]
            .bytes()
            .all(|byte| byte.is_ascii_hexdigit())
    {
        return Err("saved JPEG background is invalid".to_owned());
    }
    if !matches!(
        preferences.saved_background_mode.as_str(),
        "none" | "solid" | "blurredSource"
    ) {
        return Err("saved background mode is unsupported".to_owned());
    }
    validate_hex_color(
        &preferences.saved_background_color,
        "saved background color",
    )?;
    if !(1..=64).contains(&preferences.blur_radius) {
        return Err("saved background blur radius is out of range".to_owned());
    }
    BatchPerformanceMode::parse(&preferences.batch_performance_mode)?;
    Ok(())
}

fn validate_hex_color(value: &str, field: &str) -> Result<(), String> {
    if value.len() != 7
        || !value.starts_with('#')
        || !value[1..].bytes().all(|byte| byte.is_ascii_hexdigit())
    {
        return Err(format!("{field} is invalid"));
    }
    Ok(())
}

fn validate_preset_settings(settings: &PresetSettings) -> Result<(), String> {
    validate_preferences(&Preferences {
        version: 2,
        history_enabled: false,
        removal_enabled: settings.removal_enabled,
        engine_id: settings.engine_id.clone(),
        strength: settings.strength,
        graphics_background_policy: settings.graphics_background_policy.clone(),
        prefix: settings.prefix.clone(),
        suffix: settings.suffix.clone(),
        numbering_enabled: settings.numbering_enabled,
        sequence_start: settings.sequence_start.clone(),
        sequence_padding: settings.sequence_padding.clone(),
        collision_policy: settings.collision_policy.clone(),
        resize_enabled: settings.resize_enabled,
        resize_width: settings.resize_width.clone(),
        resize_height: settings.resize_height.clone(),
        resize_aspect: settings.resize_aspect.clone(),
        output_format: settings.output_format.clone(),
        png_compression: settings.png_compression.clone(),
        jpeg_quality: settings.jpeg_quality,
        jpeg_background: settings.jpeg_background.clone(),
        saved_background_mode: settings.saved_background_mode.clone(),
        saved_background_color: settings.saved_background_color.clone(),
        blur_radius: settings.blur_radius,
        batch_performance_mode: default_batch_performance_mode(),
    })?;
    Ok(())
}

fn validate_preset(preset: &UserPreset) -> Result<(), String> {
    if preset.version != 1 {
        return Err("preset version is unsupported".to_owned());
    }
    let id = uuid::Uuid::parse_str(&preset.id).map_err(|_| "preset ID is invalid".to_owned())?;
    if id.to_string() != preset.id {
        return Err("preset ID must use canonical lowercase UUID text".to_owned());
    }
    let name = preset.name.trim();
    if name.is_empty()
        || name.chars().count() > MAX_PRESET_NAME_CHARS
        || name.chars().any(char::is_control)
    {
        return Err(format!(
            "preset name must contain 1 through {MAX_PRESET_NAME_CHARS} non-control characters"
        ));
    }
    validate_preset_settings(&preset.settings)
}

fn validate_preset_document(document: &PresetDocument) -> Result<(), String> {
    if document.version != 1 || document.presets.len() > MAX_USER_PRESETS {
        return Err("preset document is unsupported or exceeds its item limit".to_owned());
    }
    let mut ids = HashSet::new();
    let mut names = HashSet::new();
    for preset in &document.presets {
        validate_preset(preset)?;
        if !ids.insert(preset.id.as_str()) {
            return Err("preset document has duplicate IDs".to_owned());
        }
        if !names.insert(preset.name.trim().to_lowercase()) {
            return Err("preset document has duplicate names".to_owned());
        }
    }
    Ok(())
}

fn load_preferences_from(directory: &Path) -> Result<Option<Preferences>, String> {
    let path = preferences_path(directory);
    let bytes = match fs::read(&path) {
        Ok(bytes) => bytes,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            let legacy_path = legacy_preferences_path(directory);
            let legacy_bytes = match fs::read(&legacy_path) {
                Ok(bytes) => bytes,
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
                Err(error) => {
                    return Err(format!("could not read legacy local preferences: {error}"));
                }
            };
            let legacy = serde_json::from_slice::<LegacyPreferences>(&legacy_bytes)
                .map_err(|error| format!("legacy local preferences are invalid: {error}"))?;
            if legacy.version != 1 {
                return Err("legacy preferences version is unsupported".to_owned());
            }
            let preferences = Preferences::from(legacy);
            validate_preferences(&preferences)?;
            return Ok(Some(preferences));
        }
        Err(error) => return Err(format!("could not read local preferences: {error}")),
    };
    let preferences = serde_json::from_slice::<Preferences>(&bytes)
        .map_err(|error| format!("local preferences are invalid: {error}"))?;
    validate_preferences(&preferences)?;
    Ok(Some(preferences))
}

fn save_preferences_to(directory: &Path, preferences: &Preferences) -> Result<(), String> {
    validate_preferences(preferences)?;
    fs::create_dir_all(directory)
        .map_err(|error| format!("could not create local preferences directory: {error}"))?;
    let bytes = serde_json::to_vec_pretty(preferences)
        .map_err(|error| format!("could not encode local preferences: {error}"))?;
    let mut temporary = NamedTempFile::new_in(directory)
        .map_err(|error| format!("could not create local preferences file: {error}"))?;
    temporary
        .write_all(&bytes)
        .and_then(|_| temporary.as_file().sync_all())
        .map_err(|error| format!("could not write local preferences: {error}"))?;
    temporary
        .persist(preferences_path(directory))
        .map_err(|error| format!("could not publish local preferences: {error}"))?;
    Ok(())
}

fn load_presets_from(directory: &Path) -> Result<Vec<UserPreset>, String> {
    let path = presets_path(directory);
    let bytes = match fs::read(&path) {
        Ok(bytes) => bytes,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(error) => return Err(format!("could not read local presets: {error}")),
    };
    let document = serde_json::from_slice::<PresetDocument>(&bytes)
        .map_err(|error| format!("local presets are invalid: {error}"))?;
    validate_preset_document(&document)?;
    Ok(document.presets)
}

fn save_presets_to(directory: &Path, presets: &[UserPreset]) -> Result<(), String> {
    let document = PresetDocument {
        version: 1,
        presets: presets.to_vec(),
    };
    validate_preset_document(&document)?;
    fs::create_dir_all(directory)
        .map_err(|error| format!("could not create local preset directory: {error}"))?;
    let bytes = serde_json::to_vec_pretty(&document)
        .map_err(|error| format!("could not encode local presets: {error}"))?;
    let mut temporary = NamedTempFile::new_in(directory)
        .map_err(|error| format!("could not create local preset file: {error}"))?;
    temporary
        .write_all(&bytes)
        .and_then(|_| temporary.as_file().sync_all())
        .map_err(|error| format!("could not write local presets: {error}"))?;
    temporary
        .persist(presets_path(directory))
        .map_err(|error| format!("could not publish local presets: {error}"))?;
    Ok(())
}

fn output_guard_from_preferences(preferences: &Preferences) -> WatchOutputGuard {
    WatchOutputGuard {
        prefix: preferences.prefix.clone(),
        suffix: preferences.suffix.clone(),
        encode_extension: preferences.output_format.clone(),
    }
}

fn sync_watch_output_guard(
    state: &State<'_, AppState>,
    preferences: &Preferences,
) -> Result<(), String> {
    let guard = output_guard_from_preferences(preferences);
    if let Ok(service) = state.watch_service.lock()
        && let Some(service) = service.as_ref()
    {
        service.update_output_guard(guard)?;
    }
    Ok(())
}

fn enqueue_launch_paths(app: &AppHandle, state: &AppState, paths: Vec<PathBuf>) {
    if paths.is_empty() {
        return;
    }
    let payload: Vec<String> = paths
        .iter()
        .map(|path| path.display().to_string())
        .collect();
    if let Ok(mut pending) = state.pending_launch_paths.lock() {
        for path in paths {
            if !pending.iter().any(|existing| existing == &path) {
                pending.push(path);
            }
        }
    }
    let _ = app.emit(LAUNCH_PATHS_EVENT, payload);
}

fn bootstrap_launch_paths(app: &AppHandle, state: &AppState) {
    let paths = parse_launch_paths(std::env::args().skip(1));
    enqueue_launch_paths(app, state, paths);
}

fn watch_service(state: &State<'_, AppState>) -> Result<Arc<WatchService>, String> {
    state
        .watch_service
        .lock()
        .map_err(|_| "watch folders service is unavailable".to_owned())?
        .clone()
        .ok_or_else(|| "watch folders service is not initialized".to_owned())
}

struct AppState {
    batch_control: Arc<BatchControl>,
    image_work: Arc<ImageWorkCoordinator>,
    latest_comparison_request: Arc<AtomicU64>,
    output_reservations: OutputReservationRegistry,
    watch_service: Arc<Mutex<Option<Arc<WatchService>>>>,
    pending_launch_paths: Arc<Mutex<Vec<PathBuf>>>,
}

impl Clone for AppState {
    fn clone(&self) -> Self {
        Self {
            batch_control: Arc::clone(&self.batch_control),
            image_work: Arc::clone(&self.image_work),
            latest_comparison_request: Arc::clone(&self.latest_comparison_request),
            output_reservations: self.output_reservations.clone(),
            watch_service: Arc::clone(&self.watch_service),
            pending_launch_paths: Arc::clone(&self.pending_launch_paths),
        }
    }
}

impl Default for AppState {
    fn default() -> Self {
        Self {
            batch_control: Arc::new(BatchControl::default()),
            image_work: Arc::new(ImageWorkCoordinator::with_io_concurrency(1)),
            latest_comparison_request: Arc::new(AtomicU64::new(0)),
            output_reservations: OutputReservationRegistry::default(),
            watch_service: Arc::new(Mutex::new(None)),
            pending_launch_paths: Arc::new(Mutex::new(Vec::new())),
        }
    }
}

/// Owns exactly one batch's one-shot cancellation and pause tokens.
#[derive(Default)]
struct BatchControl {
    active: Mutex<Option<Arc<ActiveBatchState>>>,
}

struct ActiveBatchState {
    cancellation: Arc<InferenceCancellation>,
    pause_requested: Arc<AtomicBool>,
}

struct ActiveBatch {
    control: Arc<BatchControl>,
    state: Arc<ActiveBatchState>,
}

impl BatchControl {
    fn begin(self: &Arc<Self>) -> Result<ActiveBatch, String> {
        let mut active = self
            .active
            .lock()
            .map_err(|_| "batch cancellation controller is unavailable".to_owned())?;
        if active.is_some() {
            return Err("a batch is already running".to_owned());
        }
        let state = Arc::new(ActiveBatchState {
            cancellation: Arc::new(InferenceCancellation::default()),
            pause_requested: Arc::new(AtomicBool::new(false)),
        });
        *active = Some(Arc::clone(&state));
        Ok(ActiveBatch {
            control: Arc::clone(self),
            state,
        })
    }

    fn active_state(&self) -> Result<Arc<ActiveBatchState>, String> {
        self.active
            .lock()
            .map_err(|_| "batch cancellation controller is unavailable".to_owned())?
            .as_ref()
            .map(Arc::clone)
            .ok_or_else(|| "no batch is running".to_owned())
    }

    fn request_cancel(&self) -> Result<(), String> {
        let state = self.active_state()?;
        state
            .cancellation
            .request_cancel()
            .map_err(|error| format!("could not request inference cancellation: {error}"))
    }

    fn request_pause(&self) -> Result<(), String> {
        let state = self.active_state()?;
        state.pause_requested.store(true, Ordering::Release);
        Ok(())
    }
}

impl ActiveBatch {
    #[cfg(test)]
    fn cancellation(&self) -> &InferenceCancellation {
        &self.state.cancellation
    }

    #[cfg(test)]
    fn pause_requested(&self) -> &AtomicBool {
        &self.state.pause_requested
    }
}

impl Drop for ActiveBatch {
    fn drop(&mut self) {
        let Ok(mut active) = self.control.active.lock() else {
            return;
        };
        if active
            .as_ref()
            .is_some_and(|current| Arc::ptr_eq(current, &self.state))
        {
            *active = None;
        }
    }
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct BatchSummary {
    completed: usize,
    skipped: usize,
    failed: usize,
    cancelled: usize,
    paused: bool,
    completed_input_bytes: u64,
    completed_output_bytes: u64,
    outputs_by_format: BTreeMap<String, usize>,
    history_recorded_id: Option<uuid::Uuid>,
    history_warning: Option<String>,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct OutputSizeEstimate {
    input_bytes: u64,
    output_bytes: u64,
    width: u32,
    height: u32,
    format: String,
}

pub(crate) enum ProcessOneError {
    Gate(String),
    Pipeline(PipelineError),
}

impl std::fmt::Display for ProcessOneError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Gate(error) => formatter.write_str(error),
            Self::Pipeline(error) => error.fmt(formatter),
        }
    }
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct RemovalEngineCatalog {
    default_engine: String,
    engines: Vec<RemovalEngineStatus>,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct RemovalEngineStatus {
    id: String,
    display_name: String,
    description: String,
    best_for: String,
    kind: String,
    state: ModelState,
    requires_download: bool,
    size_bytes: u64,
    license: String,
    source_url: Option<String>,
}

fn model_engine_status(model: &ModelSpec, state: ModelState) -> RemovalEngineStatus {
    RemovalEngineStatus {
        id: model.id.clone(),
        display_name: model.display_name.clone(),
        description: model.description.clone(),
        best_for:
            "Fast first passes on photos with one distinct person, vehicle, product, or animal."
                .to_owned(),
        kind: "aiModel".to_owned(),
        state,
        requires_download: true,
        size_bytes: model.size_bytes,
        license: model.license.clone(),
        source_url: Some(model.source_url.clone()),
    }
}

fn graphics_engine_status() -> RemovalEngineStatus {
    RemovalEngineStatus {
        id: GRAPHICS_ENGINE_ID.to_owned(),
        display_name: "Graphics & Text".to_owned(),
        description:
            "Estimates a smooth flat or gradient background from the outer border and can protect enclosed matching-color details."
                .to_owned(),
        best_for: "High-contrast logos, lettering, banners, and rules on smooth backgrounds. Avoid artwork that touches the frame."
            .to_owned(),
        kind: "graphicsMethod".to_owned(),
        state: ModelState::Ready,
        requires_download: false,
        size_bytes: 0,
        license: "Built-in MIT".to_owned(),
        source_url: None,
    }
}

pub(crate) enum BatchRemover {
    Onnx(Box<OnnxBackgroundRemover>),
    Graphics(GraphicsBackgroundRemover),
}

impl BackgroundRemovalProcessor for BatchRemover {
    fn predict_background(
        &self,
        path: &std::path::Path,
        removal: &BackgroundRemovalStage,
        preserve_original_source: bool,
        cancellation: Option<&InferenceCancellation>,
        on_stage: &mut dyn FnMut(InferenceStage),
    ) -> Result<BackgroundPrediction, InferenceError> {
        match self {
            Self::Onnx(remover) => remover.predict_background_with_progress_and_cancellation(
                path,
                removal.strength,
                cancellation,
                on_stage,
            ),
            Self::Graphics(remover) => remover.predict_background_with_options(
                path,
                removal.strength,
                GraphicsRemovalOptions {
                    preserve_enclosed_details: removal.graphics_background_policy
                        == GraphicsBackgroundPolicy::EdgeConnected,
                    matte_refinement: match removal.graphics_matte_mode {
                        GraphicsMatteMode::LegacyDistance => {
                            GraphicsMatteRefinement::LegacyDistance
                        }
                        GraphicsMatteMode::BackgroundUnmixV1 => {
                            GraphicsMatteRefinement::BackgroundUnmixV1
                        }
                        GraphicsMatteMode::BackgroundUnmixV2 => {
                            GraphicsMatteRefinement::BackgroundUnmixV2
                        }
                        GraphicsMatteMode::BackgroundUnmixV3 => {
                            GraphicsMatteRefinement::BackgroundUnmixV3
                        }
                    },
                    preserve_original_source,
                },
                cancellation,
                on_stage,
            ),
        }
    }
}

fn load_prepared_remover(
    engine_id: Option<&str>,
    store: Option<&ModelStore>,
) -> Result<Option<BatchRemover>, String> {
    let Some(engine_id) = engine_id else {
        return Ok(None);
    };
    if engine_id == GRAPHICS_ENGINE_ID {
        return Ok(Some(BatchRemover::Graphics(GraphicsBackgroundRemover)));
    }
    let model = model_by_id(engine_id)?;
    let store = store.ok_or_else(|| "the model store was not prepared".to_owned())?;
    let status = store.status(&model);
    if status.state != ModelState::Ready {
        return Err(format!(
            "{} is not installed and checksum-verified; use Download and verify before processing",
            model.display_name
        ));
    }
    Ok(Some(BatchRemover::Onnx(Box::new(
        OnnxBackgroundRemover::load(&status.path, model).map_err(|error| error.to_string())?,
    ))))
}

fn model_store(app: &AppHandle) -> Result<ModelStore, String> {
    let data_directory = app
        .path()
        .app_data_dir()
        .map_err(|error| format!("could not resolve application data directory: {error}"))?;
    Ok(ModelStore::new(data_directory.join("models")))
}

fn preferences_directory(app: &AppHandle) -> Result<PathBuf, String> {
    app.path()
        .app_config_dir()
        .map_err(|error| format!("could not resolve application config directory: {error}"))
}

#[tauri::command]
fn load_preferences(app: AppHandle) -> Result<Option<Preferences>, String> {
    load_preferences_from(&preferences_directory(&app)?)
}

#[tauri::command]
fn save_preferences(
    app: AppHandle,
    state: State<'_, AppState>,
    preferences: Preferences,
) -> Result<(), String> {
    save_preferences_to(&preferences_directory(&app)?, &preferences)?;
    sync_watch_output_guard(&state, &preferences)
}

#[tauri::command]
fn load_watch_folders(state: State<'_, AppState>) -> Result<WatchFoldersDocument, String> {
    watch_service(&state)?.load_document()
}

#[tauri::command]
fn save_watch_folders(
    state: State<'_, AppState>,
    document: WatchFoldersDocument,
) -> Result<WatchFoldersDocument, String> {
    let service = watch_service(&state)?;
    service.save_document(document)?;
    service.load_document()
}

#[tauri::command]
fn set_watch_paused(
    state: State<'_, AppState>,
    paused: bool,
) -> Result<WatchFoldersDocument, String> {
    watch_service(&state)?.set_paused(paused)
}

#[tauri::command]
fn add_watch_folder_root(
    state: State<'_, AppState>,
    path: PathBuf,
    recursive: bool,
) -> Result<WatchFoldersDocument, String> {
    let service = watch_service(&state)?;
    let mut document = service.load_document()?;
    document.roots.push(new_watch_root(path, recursive)?);
    service.save_document(document)?;
    service.load_document()
}

#[tauri::command]
fn remove_watch_folder_root(
    state: State<'_, AppState>,
    root_id: String,
) -> Result<WatchFoldersDocument, String> {
    let service = watch_service(&state)?;
    let mut document = service.load_document()?;
    document.roots.retain(|root| root.id != root_id);
    service.save_document(document)?;
    service.load_document()
}

#[tauri::command]
fn report_watch_failure(
    state: State<'_, AppState>,
    path: String,
    reason: String,
) -> Result<(), String> {
    watch_service(&state)?.report_failure(PathBuf::from(path), reason)
}

#[tauri::command]
fn clear_watch_quarantine(state: State<'_, AppState>) -> Result<WatchFoldersDocument, String> {
    watch_service(&state)?.clear_quarantine()
}

#[tauri::command]
fn rescan_watch_folders(state: State<'_, AppState>) -> Result<(), String> {
    watch_service(&state)?.rescan()
}

#[tauri::command]
fn take_pending_launch_paths(state: State<'_, AppState>) -> Result<Vec<String>, String> {
    let mut pending = state
        .pending_launch_paths
        .lock()
        .map_err(|_| "launch path queue is unavailable".to_owned())?;
    Ok(pending
        .drain(..)
        .map(|path| path.display().to_string())
        .collect())
}

fn current_executable_path() -> Result<PathBuf, String> {
    #[cfg(target_os = "linux")]
    if let Some(appimage) = std::env::var_os("APPIMAGE")
        && !appimage.is_empty()
    {
        let path = PathBuf::from(appimage);
        if path.is_file() {
            return Ok(path);
        }
    }
    std::env::current_exe()
        .map_err(|error| format!("could not resolve application executable: {error}"))
}

#[tauri::command]
fn context_action_status(app: AppHandle) -> Result<ContextActionStatus, String> {
    let executable = current_executable_path()?;
    context_actions::status(&executable, &preferences_directory(&app)?)
}

#[tauri::command]
fn install_context_actions(app: AppHandle) -> Result<ContextActionStatus, String> {
    let executable = current_executable_path()?;
    context_actions::install(&executable, &preferences_directory(&app)?)
}

#[tauri::command]
fn remove_context_actions(app: AppHandle) -> Result<ContextActionStatus, String> {
    context_actions::remove(&preferences_directory(&app)?)
}

#[tauri::command]
fn load_user_presets(app: AppHandle) -> Result<Vec<UserPreset>, String> {
    load_presets_from(&preferences_directory(&app)?)
}

#[tauri::command]
fn save_user_preset(app: AppHandle, preset: UserPreset) -> Result<Vec<UserPreset>, String> {
    validate_preset(&preset)?;
    let directory = preferences_directory(&app)?;
    let mut presets = load_presets_from(&directory)?;
    if let Some(existing) = presets
        .iter_mut()
        .find(|candidate| candidate.id == preset.id)
    {
        *existing = preset;
    } else {
        if presets.len() >= MAX_USER_PRESETS {
            return Err(format!(
                "at most {MAX_USER_PRESETS} local presets are allowed"
            ));
        }
        if presets.iter().any(|candidate| {
            candidate
                .name
                .trim()
                .eq_ignore_ascii_case(preset.name.trim())
        }) {
            return Err("a preset with that name already exists".to_owned());
        }
        presets.push(preset);
    }
    save_presets_to(&directory, &presets)?;
    Ok(presets)
}

#[tauri::command]
fn delete_user_preset(app: AppHandle, id: String) -> Result<Vec<UserPreset>, String> {
    let id = uuid::Uuid::parse_str(&id).map_err(|_| "preset ID is invalid".to_owned())?;
    let id = id.to_string();
    let directory = preferences_directory(&app)?;
    let mut presets = load_presets_from(&directory)?;
    let previous = presets.len();
    presets.retain(|preset| preset.id != id);
    if presets.len() == previous {
        return Err("preset no longer exists".to_owned());
    }
    save_presets_to(&directory, &presets)?;
    Ok(presets)
}

#[tauri::command]
fn load_workflow_history(app: AppHandle) -> Result<HistorySnapshot, String> {
    load_history_from(&preferences_directory(&app)?)
}

#[tauri::command]
fn delete_workflow_history_run(app: AppHandle, id: String) -> Result<HistorySnapshot, String> {
    let id = uuid::Uuid::parse_str(&id).map_err(|_| "history run ID is invalid".to_owned())?;
    delete_history_run_from(&preferences_directory(&app)?, id)
}

#[tauri::command]
fn clear_workflow_history(app: AppHandle) -> Result<HistorySnapshot, String> {
    clear_history_from(&preferences_directory(&app)?)
}

#[tauri::command]
fn export_workflow_history(app: AppHandle, destination: PathBuf) -> Result<(), String> {
    export_history_from(&preferences_directory(&app)?, &destination)
}

#[tauri::command]
fn prepare_workflow_history_rerun(
    app: AppHandle,
    id: String,
) -> Result<HistoryRerunPreparation, String> {
    let id = uuid::Uuid::parse_str(&id).map_err(|_| "history run ID is invalid".to_owned())?;
    let run = find_history_run(&preferences_directory(&app)?, id)?;
    prepare_history_rerun(&app, run)
}

fn prepare_history_rerun(
    app: &AppHandle,
    run: HistoryRun,
) -> Result<HistoryRerunPreparation, String> {
    let mut blockers = Vec::new();
    if let Err(error) = run.pipeline.validate_current_capabilities() {
        blockers.push(HistoryRerunBlocker {
            kind: HistoryRerunBlockerKind::UnsupportedSettings,
            path: None,
            message: format!("saved settings are no longer executable: {error}"),
        });
    }

    let mut candidates = Vec::new();
    for result in &run.results {
        let path = &result.input_path;
        if !path.exists() {
            blockers.push(HistoryRerunBlocker {
                kind: HistoryRerunBlockerKind::MissingInput,
                path: Some(path.clone()),
                message: format!("input is missing: {}", path.display()),
            });
        } else if !bg_io::is_supported_image(path) {
            blockers.push(HistoryRerunBlocker {
                kind: HistoryRerunBlockerKind::UnsupportedInput,
                path: Some(path.clone()),
                message: format!("input is no longer a supported image: {}", path.display()),
            });
        } else {
            match ImageCandidate::from_path(path.clone()) {
                Ok(candidate) => candidates.push(candidate),
                Err(error) => blockers.push(HistoryRerunBlocker {
                    kind: HistoryRerunBlockerKind::UnsupportedInput,
                    path: Some(path.clone()),
                    message: format!("input cannot be inspected: {}: {error}", path.display()),
                }),
            }
        }
    }

    if let Some(CompositeStage::Image(options)) = &run.pipeline.operations.composite
        && !bg_io::is_supported_image(&options.path)
    {
        blockers.push(HistoryRerunBlocker {
            kind: HistoryRerunBlockerKind::MissingBackground,
            path: Some(options.path.clone()),
            message: format!(
                "saved background image is missing or unsupported: {}",
                options.path.display()
            ),
        });
    }

    if let OutputLocation::Directory { path } = &run.pipeline.persistence.location
        && !path.is_dir()
    {
        blockers.push(HistoryRerunBlocker {
            kind: HistoryRerunBlockerKind::MissingOutputDirectory,
            path: Some(path.clone()),
            message: format!("saved output directory is unavailable: {}", path.display()),
        });
    }

    if let Some(removal) = &run.pipeline.operations.background_removal
        && removal.engine_id != GRAPHICS_ENGINE_ID
    {
        match model_by_id(&removal.engine_id) {
            Ok(model) => {
                if !history_engine_matches_model(&run.engine, &model) {
                    blockers.push(HistoryRerunBlocker {
                        kind: HistoryRerunBlockerKind::ChangedModel,
                        path: None,
                        message: format!(
                            "{} no longer matches the version, SHA-256, and size saved with this run",
                            model.display_name
                        ),
                    });
                    return Ok(HistoryRerunPreparation {
                        run_id: run.id,
                        ready: false,
                        pipeline: run.pipeline,
                        candidates,
                        blockers,
                    });
                }
                let state = model_store(app)?.status(&model).state;
                if state == ModelState::Missing {
                    blockers.push(HistoryRerunBlocker {
                        kind: HistoryRerunBlockerKind::MissingModel,
                        path: None,
                        message: format!(
                            "{} must be downloaded and checksum-verified before this run can be repeated",
                            model.display_name
                        ),
                    });
                } else if state == ModelState::Corrupt {
                    blockers.push(HistoryRerunBlocker {
                        kind: HistoryRerunBlockerKind::CorruptModel,
                        path: None,
                        message: format!(
                            "{} is corrupt and must be downloaded and verified again",
                            model.display_name
                        ),
                    });
                }
            }
            Err(_) => blockers.push(HistoryRerunBlocker {
                kind: HistoryRerunBlockerKind::UnavailableEngine,
                path: None,
                message: format!(
                    "saved removal engine '{}' is not in the current release catalog",
                    removal.engine_id
                ),
            }),
        }
    }

    Ok(HistoryRerunPreparation {
        run_id: run.id,
        ready: blockers.is_empty() && candidates.len() == run.results.len(),
        pipeline: run.pipeline,
        candidates,
        blockers,
    })
}

fn history_engine_matches_model(engine: &HistoryEngineSnapshot, model: &ModelSpec) -> bool {
    engine.kind == HistoryEngineKind::AiModel
        && engine.id.as_deref() == Some(model.id.as_str())
        && engine.model_version.as_deref() == Some(model.version.as_str())
        && engine.model_sha256.as_deref() == Some(model.sha256.as_str())
        && engine.model_size_bytes == Some(model.size_bytes)
}

fn history_engine_snapshot(pipeline: &ImagePipeline) -> Result<HistoryEngineSnapshot, String> {
    let Some(removal) = &pipeline.operations.background_removal else {
        return Ok(HistoryEngineSnapshot {
            kind: HistoryEngineKind::ConversionOnly,
            id: None,
            display_name: "Conversion only".to_owned(),
            model_version: None,
            model_sha256: None,
            model_size_bytes: None,
        });
    };
    if removal.engine_id == GRAPHICS_ENGINE_ID {
        return Ok(HistoryEngineSnapshot {
            kind: HistoryEngineKind::GraphicsMethod,
            id: Some(GRAPHICS_ENGINE_ID.to_owned()),
            display_name: "Graphics & Text".to_owned(),
            model_version: None,
            model_sha256: None,
            model_size_bytes: None,
        });
    }
    let model = model_by_id(&removal.engine_id)?;
    Ok(HistoryEngineSnapshot {
        kind: HistoryEngineKind::AiModel,
        id: Some(model.id),
        display_name: model.display_name,
        model_version: Some(model.version),
        model_sha256: Some(model.sha256),
        model_size_bytes: Some(model.size_bytes),
    })
}

fn model_catalog() -> Result<ModelCatalog, String> {
    let catalog = ModelCatalog::embedded().map_err(|error| error.to_string())?;
    if catalog.default_model != DEFAULT_ENGINE_ID {
        return Err(format!(
            "manifest default model {} does not match the IPC default {DEFAULT_ENGINE_ID}",
            catalog.default_model
        ));
    }
    Ok(catalog)
}

fn model_by_id(id: &str) -> Result<ModelSpec, String> {
    let catalog = model_catalog()?;
    catalog.find(id).cloned().map_err(|error| error.to_string())
}

#[tauri::command]
fn removal_engines(app: AppHandle) -> Result<RemovalEngineCatalog, String> {
    let catalog = model_catalog()?;
    let store = model_store(&app)?;
    let mut engines = catalog
        .models
        .iter()
        .map(|model| {
            let status = store.status(model);
            model_engine_status(model, status.state)
        })
        .collect::<Vec<_>>();
    engines.push(graphics_engine_status());
    Ok(RemovalEngineCatalog {
        default_engine: catalog.default_model,
        engines,
    })
}

#[tauri::command]
async fn prepare_engine(app: AppHandle, engine_id: String) -> Result<RemovalEngineStatus, String> {
    if engine_id == GRAPHICS_ENGINE_ID {
        return Ok(graphics_engine_status());
    }
    let task_app = app.clone();
    let model = model_by_id(&engine_id)?;
    let store = model_store(&app)?;
    tauri::async_runtime::spawn_blocking(move || {
        store
            .ensure_model(&model, |progress| {
                let _ = task_app.emit(MODEL_PROGRESS_EVENT, progress);
            })
            .map_err(|error| error.to_string())?;
        let status = store.status(&model);
        Ok::<_, String>(model_engine_status(&model, status.state))
    })
    .await
    .map_err(|error| format!("model preparation task failed: {error}"))?
}

#[tauri::command]
async fn discover_paths(paths: Vec<PathBuf>, recursive: bool) -> Vec<ImageCandidate> {
    tauri::async_runtime::spawn_blocking(move || bg_io::discover_images(&paths, recursive))
        .await
        .unwrap_or_default()
}

#[tauri::command]
async fn preview_outputs(
    requests: Vec<ProcessRequest>,
    pipeline: ImagePipeline,
) -> Result<Vec<PlannedOutput>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        plan_batch_outputs(&requests, &pipeline).map_err(|error| error.to_string())
    })
    .await
    .map_err(|error| format!("output preview task failed: {error}"))?
}

#[tauri::command]
async fn estimate_output_size(
    app: AppHandle,
    state: State<'_, AppState>,
    request: ProcessRequest,
    pipeline: ImagePipeline,
) -> Result<OutputSizeEstimate, String> {
    pipeline
        .validate_current_capabilities()
        .map_err(|error| error.to_string())?;
    let engine_id = pipeline
        .operations
        .background_removal
        .as_ref()
        .map(|removal| removal.engine_id.clone());
    let store = match engine_id.as_deref() {
        Some(id) if id != GRAPHICS_ENGINE_ID => Some(model_store(&app)?),
        _ => None,
    };
    let image_work = current_image_work(&state)?;
    tauri::async_runtime::spawn_blocking(move || {
        estimate_output_size_locally(&request, pipeline, store.as_ref(), image_work.as_ref())
    })
    .await
    .map_err(|error| format!("size estimate task failed: {error}"))?
}

fn estimate_output_size_locally(
    request: &ProcessRequest,
    mut pipeline: ImagePipeline,
    store: Option<&ModelStore>,
    image_work: &ImageWorkCoordinator,
) -> Result<OutputSizeEstimate, String> {
    let engine_id = pipeline
        .operations
        .background_removal
        .as_ref()
        .map(|removal| removal.engine_id.clone());
    let temporary = tempfile::tempdir()
        .map_err(|error| format!("could not create size-estimate workspace: {error}"))?;
    pipeline.persistence.location = OutputLocation::Directory {
        path: temporary.path().to_path_buf(),
    };
    pipeline.persistence.collision = CollisionPolicy::ReplaceExistingOutput;
    let planned = plan_batch_outputs(std::slice::from_ref(request), &pipeline)
        .map_err(|error| error.to_string())?
        .pop()
        .ok_or_else(|| "size estimate did not produce an output plan".to_owned())?;

    let _guard = lock_image_work(image_work)?;
    let remover = load_prepared_remover(engine_id.as_deref(), store)?;
    let prepared_removal = remover.as_ref().and_then(|remover| {
        engine_id
            .as_deref()
            .map(|id| (id, remover as &dyn BackgroundRemovalProcessor))
    });
    let output = execute_image_pipeline_to(request, &pipeline, &planned, prepared_removal, |_| {})
        .map_err(|error| error.to_string())?;
    Ok(OutputSizeEstimate {
        input_bytes: output.input_bytes,
        output_bytes: output.output_bytes,
        width: output.width,
        height: output.height,
        format: pipeline.encode.extension().to_owned(),
    })
}

#[tauri::command]
async fn image_thumbnail(path: PathBuf, state: State<'_, AppState>) -> Result<String, String> {
    let image_work = current_image_work(&state)?;
    tauri::async_runtime::spawn_blocking(move || {
        let _guard = lock_image_work(image_work.as_ref())?;
        render_preview(&path, THUMBNAIL_MAX_WIDTH, THUMBNAIL_MAX_HEIGHT)
    })
    .await
    .map_err(|error| format!("thumbnail task failed: {error}"))?
}

#[tauri::command]
async fn comparison_preview(
    path: PathBuf,
    request_id: u64,
    state: State<'_, AppState>,
) -> Result<String, String> {
    state
        .latest_comparison_request
        .fetch_max(request_id, Ordering::AcqRel);
    let image_work = current_image_work(&state)?;
    let latest_request = Arc::clone(&state.latest_comparison_request);
    tauri::async_runtime::spawn_blocking(move || {
        let _guard = lock_image_work(image_work.as_ref())?;
        if latest_request.load(Ordering::Acquire) != request_id {
            return Err("comparison preview was superseded".to_owned());
        }
        render_preview(
            &path,
            COMPARISON_PREVIEW_MAX_WIDTH,
            COMPARISON_PREVIEW_MAX_HEIGHT,
        )
    })
    .await
    .map_err(|error| format!("comparison preview task failed: {error}"))?
}

#[tauri::command]
fn cancel_comparison_preview(request_id: u64, state: State<'_, AppState>) {
    state
        .latest_comparison_request
        .fetch_max(request_id, Ordering::AcqRel);
}

fn repository_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../..")
        .canonicalize()
        .unwrap_or_else(|_| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../.."))
}

fn load_concurrency_policy() -> Result<BatchConcurrencyPolicy, String> {
    #[derive(Deserialize)]
    #[serde(rename_all = "camelCase", deny_unknown_fields)]
    struct ConcurrencyPolicyFile {
        schema_version: u8,
        policy_id: String,
        #[serde(default)]
        defined_host: Option<serde_json::Value>,
        #[serde(default)]
        scenarios: Option<serde_json::Value>,
        recommended: BatchConcurrencyPolicy,
    }

    let parse_policy = |raw: &str| -> Result<BatchConcurrencyPolicy, String> {
        let file: ConcurrencyPolicyFile = serde_json::from_str(raw)
            .map_err(|error| format!("batch concurrency policy is invalid: {error}"))?;
        let _ = (&file.defined_host, &file.scenarios);
        if file.schema_version != 1 {
            return Err("batch concurrency policy version is unsupported".to_owned());
        }
        let mut policy = file.recommended;
        policy.schema_version = file.schema_version;
        policy.policy_id = file.policy_id;
        policy.validate()?;
        Ok(policy)
    };

    let external_path = std::env::var("BG_DESTROYER_CONCURRENCY_POLICY")
        .map(PathBuf::from)
        .ok()
        .or_else(|| {
            let candidate = repository_root().join(CONCURRENCY_POLICY_RELATIVE_PATH);
            candidate.is_file().then_some(candidate)
        });
    if let Some(path) = external_path
        && let Ok(raw) = fs::read_to_string(&path)
    {
        return parse_policy(&raw);
    }
    parse_policy(EMBEDDED_CONCURRENCY_POLICY)
}

fn current_image_work(state: &AppState) -> Result<Arc<ImageWorkCoordinator>, String> {
    Ok(Arc::clone(&state.image_work))
}

fn lock_image_work(
    coordinator: &ImageWorkCoordinator,
) -> Result<image_work::PreviewWorkGuard<'_>, String> {
    coordinator.lock_for_preview()
}

fn lock_image_work_for_batch<'a>(
    coordinator: &'a ImageWorkCoordinator,
    cancellation: &InferenceCancellation,
) -> Result<Option<image_work::BatchWorkGuard<'a>>, String> {
    coordinator.acquire_batch_slot(cancellation)
}

fn render_preview(path: &Path, max_width: u32, max_height: u32) -> Result<String, String> {
    let decoded = bg_inference::decode_image(path).map_err(|error| error.to_string())?;
    let image = if decoded.width() > max_width || decoded.height() > max_height {
        decoded.thumbnail(max_width, max_height)
    } else {
        decoded
    };
    let mut encoded = Cursor::new(Vec::new());
    image
        .write_to(&mut encoded, ImageFormat::Png)
        .map_err(|error| format!("could not create preview: {error}"))?;
    Ok(format!(
        "data:image/png;base64,{}",
        STANDARD.encode(encoded.into_inner())
    ))
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct AppVersionInfo {
    version: String,
    channel: String,
    update_policy: String,
    manifest_url: String,
}

#[tauri::command]
fn app_version() -> AppVersionInfo {
    AppVersionInfo {
        version: env!("CARGO_PKG_VERSION").to_owned(),
        channel: "stable".to_owned(),
        update_policy: "manual-opt-in".to_owned(),
        manifest_url: update::UPDATE_MANIFEST_URL.to_owned(),
    }
}

#[tauri::command]
async fn check_for_updates() -> update::UpdateCheckResult {
    tauri::async_runtime::spawn_blocking(|| {
        update::evaluate_update_check(env!("CARGO_PKG_VERSION"))
    })
    .await
    .unwrap_or_else(|error| update::UpdateCheckResult {
        status: update::UpdateCheckStatus::Error,
        installed_version: env!("CARGO_PKG_VERSION").to_owned(),
        offered_version: None,
        channel: None,
        release_notes: None,
        rollback_guidance: None,
        artifact_url: None,
        artifact_sha256: None,
        artifact_size_bytes: None,
        manifest_url: update::UPDATE_MANIFEST_URL.to_owned(),
        error: Some(format!("update check task failed: {error}")),
    })
}

#[tauri::command]
fn cancel_batch(state: State<'_, AppState>) -> Result<(), String> {
    state.batch_control.request_cancel()
}

#[tauri::command]
fn pause_batch(state: State<'_, AppState>) -> Result<(), String> {
    state.batch_control.request_pause()
}

#[tauri::command]
async fn process_batch(
    app: AppHandle,
    state: State<'_, AppState>,
    requests: Vec<ProcessRequest>,
    pipeline: ImagePipeline,
    record_history: bool,
    performance_mode: Option<String>,
) -> Result<BatchSummary, String> {
    pipeline
        .validate_current_capabilities()
        .map_err(|error| error.to_string())?;
    let planned_outputs = state
        .output_reservations
        .reserve_batch_outputs(&requests, &pipeline)
        .map_err(|error| error.to_string())?;
    let engine_id = pipeline
        .operations
        .background_removal
        .as_ref()
        .map(|removal| removal.engine_id.clone());
    let performance_mode = match performance_mode {
        Some(mode) => BatchPerformanceMode::parse(&mode)?,
        None => load_preferences_from(&preferences_directory(&app)?)?
            .map(|preferences| BatchPerformanceMode::parse(&preferences.batch_performance_mode))
            .transpose()?
            .unwrap_or(BatchPerformanceMode::Standard),
    };
    let concurrency_policy =
        load_concurrency_policy().unwrap_or_else(|_| BatchConcurrencyPolicy::standard());
    let io_concurrency = concurrency_policy
        .effective_io_concurrency(performance_mode, batch_parallelism_class(&pipeline));
    let active_batch = state.batch_control.begin()?;
    let cancellation = Arc::clone(&active_batch.state.cancellation);
    let pause_requested = Arc::clone(&active_batch.state.pause_requested);
    let watch_service = watch_service(&state).ok();
    let task_app = app.clone();
    let image_work = current_image_work(&state)?;
    let history_directory = record_history
        .then(|| preferences_directory(&app))
        .transpose()?;
    let history_run_id = record_history.then(uuid::Uuid::new_v4);
    let history_started_at = unix_time_ms();
    let history_engine = record_history
        .then(|| history_engine_snapshot(&pipeline))
        .transpose()?;
    let store = match engine_id.as_deref() {
        Some(id) if id != GRAPHICS_ENGINE_ID => Some(model_store(&app)?),
        _ => None,
    };

    tauri::async_runtime::spawn_blocking(move || {
        let _active_batch = active_batch;
        let _concurrency_guard = image_work.set_batch_io_concurrency(io_concurrency)?;
        let remover = if planned_outputs
            .outputs()
            .iter()
            .any(|planned| planned.disposition != PlannedOutputDisposition::Skipped)
        {
            let Some(_guard) =
                lock_image_work_for_batch(image_work.as_ref(), cancellation.as_ref())?
            else {
                for request in &requests {
                    let event = JobProgress::cancelled(request.id, pipeline.clone());
                    let _ = task_app.emit(JOB_PROGRESS_EVENT, event);
                }
                let mut summary = cancelled_whole_batch_summary(&requests);
                let mut history_results = record_history.then(Vec::new);
                for request in &requests {
                    if let Some(results) = &mut history_results {
                        results.push(HistoryFileResult::terminal(
                            request.id,
                            request.input_path.clone(),
                            JobState::Cancelled,
                            None,
                        ));
                    }
                }
                finalize_batch_history(
                    &mut summary,
                    history_directory.as_deref(),
                    history_run_id,
                    history_started_at,
                    history_engine.clone(),
                    pipeline.clone(),
                    history_results.take(),
                );
                return Ok(summary);
            };
            match load_prepared_remover(engine_id.as_deref(), store.as_ref()) {
                Ok(remover) => remover,
                Err(error) => {
                    return fail_whole_batch_preflight(
                        &task_app,
                        &requests,
                        planned_outputs.outputs(),
                        &pipeline,
                        record_history,
                        history_directory.as_deref(),
                        history_run_id,
                        history_started_at,
                        history_engine.clone(),
                        error,
                    );
                }
            }
        } else {
            None
        };
        let prepared_removal = engine_id.as_deref().zip(remover.as_ref());
        run_batch(BatchRunContext {
            app: &task_app,
            pipeline: &pipeline,
            requests: &requests,
            planned_outputs: planned_outputs.outputs(),
            image_work: Arc::clone(&image_work),
            cancellation,
            pause_requested,
            prepared_removal,
            watch_service: watch_service.as_ref(),
            record_history,
            history_directory: history_directory.as_deref(),
            history_run_id,
            history_started_at,
            history_engine,
            io_concurrency,
        })
    })
    .await
    .map_err(|error| format!("batch task failed: {error}"))?
}

fn cancelled_whole_batch_summary(requests: &[ProcessRequest]) -> BatchSummary {
    BatchSummary {
        completed: 0,
        skipped: 0,
        failed: 0,
        cancelled: requests.len(),
        paused: false,
        completed_input_bytes: 0,
        completed_output_bytes: 0,
        outputs_by_format: BTreeMap::new(),
        history_recorded_id: None,
        history_warning: None,
    }
}

#[allow(clippy::too_many_arguments)]
fn fail_whole_batch_preflight(
    app: &AppHandle,
    requests: &[ProcessRequest],
    planned_outputs: &[PlannedOutput],
    pipeline: &ImagePipeline,
    record_history: bool,
    history_directory: Option<&Path>,
    history_run_id: Option<uuid::Uuid>,
    history_started_at: u64,
    history_engine: Option<HistoryEngineSnapshot>,
    error: String,
) -> Result<BatchSummary, String> {
    let mut summary = BatchSummary {
        completed: 0,
        skipped: 0,
        failed: 0,
        cancelled: 0,
        paused: false,
        completed_input_bytes: 0,
        completed_output_bytes: 0,
        outputs_by_format: BTreeMap::new(),
        history_recorded_id: None,
        history_warning: None,
    };
    let mut history_results = record_history.then(Vec::new);
    for (request, planned) in requests.iter().zip(planned_outputs) {
        if planned.disposition == PlannedOutputDisposition::Skipped {
            summary.skipped += 1;
            let _ = app.emit(
                JOB_PROGRESS_EVENT,
                JobProgress::skipped(request.id, pipeline.clone()),
            );
            if let Some(results) = &mut history_results {
                results.push(HistoryFileResult::terminal(
                    request.id,
                    request.input_path.clone(),
                    JobState::Skipped,
                    None,
                ));
            }
        } else {
            summary.failed += 1;
            let _ = app.emit(
                JOB_PROGRESS_EVENT,
                JobProgress::failed_with_pipeline(request.id, error.clone(), pipeline.clone()),
            );
            if let Some(results) = &mut history_results {
                results.push(HistoryFileResult::terminal(
                    request.id,
                    request.input_path.clone(),
                    JobState::Failed,
                    Some(error.clone()),
                ));
            }
        }
    }
    finalize_batch_history(
        &mut summary,
        history_directory,
        history_run_id,
        history_started_at,
        history_engine,
        pipeline.clone(),
        history_results,
    );
    Ok(summary)
}

pub(crate) fn finalize_batch_history(
    summary: &mut BatchSummary,
    directory: Option<&Path>,
    run_id: Option<uuid::Uuid>,
    started_at_unix_ms: u64,
    engine: Option<HistoryEngineSnapshot>,
    pipeline: ImagePipeline,
    results: Option<Vec<HistoryFileResult>>,
) {
    let (Some(directory), Some(run_id), Some(engine), Some(results)) =
        (directory, run_id, engine, results)
    else {
        return;
    };
    let run = HistoryRun::new(run_id, started_at_unix_ms, engine, pipeline, results);
    if run.completed != summary.completed
        || run.skipped != summary.skipped
        || run.failed != summary.failed
        || run.cancelled != summary.cancelled
        || run.completed_input_bytes != summary.completed_input_bytes
        || run.completed_output_bytes != summary.completed_output_bytes
    {
        summary.history_warning = Some(
            "outputs finished, but their history summary did not match the terminal batch facts"
                .to_owned(),
        );
        return;
    }
    match append_history_run(directory, run) {
        Ok(_) => summary.history_recorded_id = Some(run_id),
        Err(error) => {
            summary.history_warning = Some(format!(
                "outputs finished, but local history could not be updated: {error}"
            ));
        }
    }
}

pub(crate) fn process_one(
    app: &AppHandle,
    prepared_removal: Option<(&str, &BatchRemover)>,
    request: &ProcessRequest,
    pipeline: &ImagePipeline,
    planned: &PlannedOutput,
    image_work: &ImageWorkCoordinator,
    cancellation: &InferenceCancellation,
) -> Result<Option<PipelineOutput>, ProcessOneError> {
    let Some(_guard) =
        lock_image_work_for_batch(image_work, cancellation).map_err(ProcessOneError::Gate)?
    else {
        return Ok(None);
    };
    let prepared =
        prepared_removal.map(|(id, remover)| (id, remover as &dyn BackgroundRemovalProcessor));
    execute_image_pipeline_to_with_cancellation(
        request,
        pipeline,
        planned,
        prepared,
        Some(cancellation),
        |progress| {
            let _ = app.emit(
                JOB_PROGRESS_EVENT,
                JobProgress::stage_started(
                    request.id,
                    progress.state,
                    progress.stage,
                    progress.elapsed_ms,
                ),
            );
        },
    )
    .map(Some)
    .map_err(ProcessOneError::Pipeline)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run_packaged_smoke() -> i32 {
    packaged_smoke::run_packaged_smoke()
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .manage(AppState::default())
        .setup(|app| {
            let handle = app.handle().clone();
            let directory = preferences_directory(&handle)?;
            let service = Arc::new(WatchService::start(handle.clone(), directory)?);
            if let Ok(preferences) = load_preferences_from(&preferences_directory(&handle)?)
                && let Some(preferences) = preferences
            {
                service.update_output_guard(output_guard_from_preferences(&preferences))?;
            }
            if let Some(state) = app.try_state::<AppState>() {
                let mut slot = state
                    .watch_service
                    .lock()
                    .map_err(|_| "watch folders service is unavailable".to_owned())?;
                *slot = Some(Arc::clone(&service));
                bootstrap_launch_paths(&handle, &state);
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            add_watch_folder_root,
            app_version,
            cancel_batch,
            check_for_updates,
            pause_batch,
            cancel_comparison_preview,
            comparison_preview,
            context_action_status,
            discover_paths,
            estimate_output_size,
            image_thumbnail,
            install_context_actions,
            load_watch_folders,
            prepare_engine,
            preview_outputs,
            process_batch,
            clear_watch_quarantine,
            clear_workflow_history,
            delete_workflow_history_run,
            export_workflow_history,
            load_workflow_history,
            prepare_workflow_history_rerun,
            load_preferences,
            load_user_presets,
            removal_engines,
            remove_watch_folder_root,
            remove_context_actions,
            report_watch_failure,
            rescan_watch_folders,
            save_preferences,
            save_user_preset,
            save_watch_folders,
            delete_user_preset,
            set_watch_paused,
            take_pending_launch_paths,
        ])
        .build(tauri::generate_context!())
        .expect("error while running BG Destroyer 9000")
        .run(|app_handle, event| {
            if let tauri::RunEvent::Resumed = event
                && let Some(state) = app_handle.try_state::<AppState>()
                && let Ok(slot) = state.watch_service.lock()
                && let Some(service) = slot.as_ref()
            {
                let _ = service.rescan();
            }
        });
}

#[cfg(test)]
mod tests {
    use super::*;
    use bg_core::{
        CollisionPolicy, CompositeStage, JobState, OutputLocation, OutputNaming,
        ResizeAspectPolicy, ResizeStage, RgbColor, SizeStage, UpscaleFactor, UpscaleStage,
    };
    use image::{Rgba, RgbaImage};
    use std::sync::mpsc;
    use tempfile::tempdir;

    fn saved_preferences() -> Preferences {
        Preferences {
            version: 2,
            history_enabled: false,
            removal_enabled: true,
            engine_id: DEFAULT_ENGINE_ID.to_owned(),
            strength: 50,
            graphics_background_policy: "edgeConnected".to_owned(),
            prefix: "ready_".to_owned(),
            suffix: "_no_bg".to_owned(),
            numbering_enabled: true,
            sequence_start: "1".to_owned(),
            sequence_padding: "3".to_owned(),
            collision_policy: "rename".to_owned(),
            resize_enabled: false,
            resize_width: "1920".to_owned(),
            resize_height: "1080".to_owned(),
            resize_aspect: "fit".to_owned(),
            output_format: "png".to_owned(),
            png_compression: "balanced".to_owned(),
            jpeg_quality: 90,
            jpeg_background: "#ffffff".to_owned(),
            saved_background_mode: "none".to_owned(),
            saved_background_color: "#ffffff".to_owned(),
            blur_radius: 18,
            batch_performance_mode: default_batch_performance_mode(),
        }
    }

    #[test]
    fn preferences_round_trip_without_paths_or_queue_history() {
        let directory = tempdir().expect("create preferences directory");
        let preferences = saved_preferences();
        save_preferences_to(directory.path(), &preferences).expect("save preferences");
        assert_eq!(
            load_preferences_from(directory.path())
                .expect("load preferences")
                .expect("saved preferences"),
            preferences
        );
        let document = fs::read_to_string(preferences_path(directory.path()))
            .expect("read preferences document");
        assert!(!document.contains("/inputs/"));
        assert!(!document.contains("outputDirectory"));
        assert!(document.contains("\"historyEnabled\": false"));
    }

    #[test]
    fn history_engine_snapshot_binds_the_exact_release_artifact() {
        let pipeline = ImagePipeline::default();
        let snapshot = history_engine_snapshot(&pipeline).expect("snapshot release engine");
        let model = model_by_id(DEFAULT_ENGINE_ID).expect("load release model");
        assert!(history_engine_matches_model(&snapshot, &model));
        assert_eq!(
            snapshot.model_version.as_deref(),
            Some(model.version.as_str())
        );
        assert_eq!(
            snapshot.model_sha256.as_deref(),
            Some(model.sha256.as_str())
        );
        assert_eq!(snapshot.model_size_bytes, Some(model.size_bytes));

        let mut changed = model;
        changed.sha256 = "0".repeat(64);
        assert!(!history_engine_matches_model(&snapshot, &changed));
    }

    #[test]
    fn legacy_preferences_migrate_with_history_disabled() {
        let directory = tempdir().expect("create preferences directory");
        let mut legacy = serde_json::to_value(saved_preferences()).unwrap();
        legacy["version"] = serde_json::json!(1);
        legacy.as_object_mut().unwrap().remove("historyEnabled");
        legacy
            .as_object_mut()
            .unwrap()
            .remove("batchPerformanceMode");
        legacy.as_object_mut().unwrap().remove("removalEnabled");
        legacy
            .as_object_mut()
            .unwrap()
            .remove("savedBackgroundMode");
        legacy
            .as_object_mut()
            .unwrap()
            .remove("savedBackgroundColor");
        legacy.as_object_mut().unwrap().remove("blurRadius");
        fs::write(
            legacy_preferences_path(directory.path()),
            serde_json::to_vec_pretty(&legacy).unwrap(),
        )
        .expect("write legacy preferences");

        let migrated = load_preferences_from(directory.path())
            .expect("migrate preferences")
            .expect("legacy preferences exist");
        assert_eq!(migrated.version, 2);
        assert!(!migrated.history_enabled);
        assert!(!preferences_path(directory.path()).exists());
        save_preferences_to(directory.path(), &migrated).expect("publish migrated preferences");
        assert!(preferences_path(directory.path()).is_file());
    }

    #[test]
    fn older_local_settings_migrate_to_protected_graphics_details() {
        let mut preferences = serde_json::to_value(saved_preferences()).unwrap();
        preferences
            .as_object_mut()
            .unwrap()
            .remove("graphicsBackgroundPolicy");
        let migrated: Preferences = serde_json::from_value(preferences).unwrap();
        assert_eq!(migrated.graphics_background_policy, "edgeConnected");

        let mut preset = serde_json::to_value(saved_preset()).unwrap();
        preset["settings"]
            .as_object_mut()
            .unwrap()
            .remove("graphicsBackgroundPolicy");
        let migrated: UserPreset = serde_json::from_value(preset).unwrap();
        assert_eq!(
            migrated.settings.graphics_background_policy,
            "edgeConnected"
        );

        let mut invalid = saved_preferences();
        invalid.graphics_background_policy = "automatic".to_owned();
        assert!(validate_preferences(&invalid).is_err());
    }

    fn saved_preset() -> UserPreset {
        UserPreset {
            version: 1,
            id: "123e4567-e89b-12d3-a456-426614174000".to_owned(),
            name: "Transparent 1080".to_owned(),
            settings: PresetSettings {
                removal_enabled: true,
                engine_id: DEFAULT_ENGINE_ID.to_owned(),
                strength: 50,
                graphics_background_policy: "edgeConnected".to_owned(),
                prefix: "".to_owned(),
                suffix: "_no_bg".to_owned(),
                numbering_enabled: false,
                sequence_start: "1".to_owned(),
                sequence_padding: "3".to_owned(),
                collision_policy: "rename".to_owned(),
                resize_enabled: true,
                resize_width: "1080".to_owned(),
                resize_height: "1080".to_owned(),
                resize_aspect: "fill".to_owned(),
                output_format: "png".to_owned(),
                png_compression: "balanced".to_owned(),
                jpeg_quality: 90,
                jpeg_background: "#ffffff".to_owned(),
                saved_background_mode: "none".to_owned(),
                saved_background_color: "#ffffff".to_owned(),
                blur_radius: 18,
            },
        }
    }

    #[test]
    fn presets_are_versioned_path_free_and_reject_duplicate_names() {
        let directory = tempdir().expect("create preset directory");
        let preset = saved_preset();
        save_presets_to(directory.path(), std::slice::from_ref(&preset))
            .expect("save local preset");
        assert_eq!(
            load_presets_from(directory.path()).expect("load presets"),
            vec![preset]
        );
        let document =
            fs::read_to_string(presets_path(directory.path())).expect("read preset document");
        assert!(!document.contains("outputDirectory"));
        assert!(!document.contains("backgroundImage"));

        let duplicate = PresetDocument {
            version: 1,
            presets: vec![
                saved_preset(),
                UserPreset {
                    id: "123e4567-e89b-12d3-a456-426614174001".to_owned(),
                    name: "transparent 1080".to_owned(),
                    ..saved_preset()
                },
            ],
        };
        assert!(validate_preset_document(&duplicate).is_err());
    }

    fn decode_data_url(preview: &str) -> RgbaImage {
        let payload = preview
            .strip_prefix("data:image/png;base64,")
            .expect("PNG data URL prefix");
        let bytes = STANDARD.decode(payload).expect("decode base64");
        image::load_from_memory_with_format(&bytes, ImageFormat::Png)
            .expect("decode preview")
            .to_rgba8()
    }

    #[test]
    fn comparison_preview_is_png_and_stays_within_fixed_bounds() {
        let directory = tempdir().expect("create test directory");
        let input_path = directory.path().join("wide-alpha.png");
        let source = RgbaImage::from_pixel(2_800, 1_400, Rgba([20, 40, 60, 123]));
        source.save(&input_path).expect("save test image");

        let preview = render_preview(
            &input_path,
            COMPARISON_PREVIEW_MAX_WIDTH,
            COMPARISON_PREVIEW_MAX_HEIGHT,
        )
        .expect("render preview");
        let decoded = decode_data_url(&preview);

        assert_eq!(decoded.dimensions(), (1_400, 700));
        assert_eq!(decoded.get_pixel(0, 0).0, [20, 40, 60, 123]);
    }

    #[test]
    fn comparison_preview_bounds_portraits_without_upscaling_small_images() {
        let directory = tempdir().expect("create test directory");
        let portrait_path = directory.path().join("portrait.png");
        RgbaImage::from_pixel(1_400, 2_800, Rgba([70, 80, 90, 255]))
            .save(&portrait_path)
            .expect("save portrait");
        let portrait = render_preview(
            &portrait_path,
            COMPARISON_PREVIEW_MAX_WIDTH,
            COMPARISON_PREVIEW_MAX_HEIGHT,
        )
        .expect("render portrait preview");
        assert_eq!(decode_data_url(&portrait).dimensions(), (500, 1_000));

        let small_path = directory.path().join("small.png");
        RgbaImage::from_pixel(40, 20, Rgba([1, 2, 3, 4]))
            .save(&small_path)
            .expect("save small image");
        let small = render_preview(
            &small_path,
            COMPARISON_PREVIEW_MAX_WIDTH,
            COMPARISON_PREVIEW_MAX_HEIGHT,
        )
        .expect("render small preview");
        assert_eq!(decode_data_url(&small).dimensions(), (40, 20));
    }

    #[test]
    fn inspector_preview_matches_the_saved_composite_pixels_when_unscaled() {
        let directory = tempdir().expect("create test directory");
        let input_path = directory.path().join("subject.png");
        RgbaImage::from_fn(2, 1, |x, _| {
            if x == 0 {
                Rgba([255, 0, 0, 128])
            } else {
                Rgba([0, 0, 0, 0])
            }
        })
        .save(&input_path)
        .expect("save source");
        let request = ProcessRequest {
            id: uuid::Uuid::new_v4(),
            input_path,
        };
        let mut pipeline = ImagePipeline::default();
        pipeline.operations.background_removal = None;
        pipeline.operations.composite = Some(CompositeStage::Solid {
            color: RgbColor {
                red: 0,
                green: 0,
                blue: 255,
            },
        });
        pipeline.persistence.location = OutputLocation::Directory {
            path: directory.path().join("output"),
        };
        let output = bg_pipeline::execute_image_pipeline(&request, &pipeline, None, |_| {})
            .expect("save composite");
        let saved = image::open(&output.path)
            .expect("decode saved composite")
            .to_rgba8();
        let preview = render_preview(
            &output.path,
            COMPARISON_PREVIEW_MAX_WIDTH,
            COMPARISON_PREVIEW_MAX_HEIGHT,
        )
        .expect("render result inspector preview");
        assert_eq!(decode_data_url(&preview), saved);
    }

    #[test]
    fn corrupt_preview_input_returns_an_actionable_error() {
        let directory = tempdir().expect("create test directory");
        let missing = directory.path().join("missing.png");
        let error = render_preview(
            &missing,
            COMPARISON_PREVIEW_MAX_WIDTH,
            COMPARISON_PREVIEW_MAX_HEIGHT,
        )
        .expect_err("missing input must fail");
        assert!(error.contains("file I/O failed"));
        assert!(error.contains("missing.png"));
    }

    #[test]
    fn cancellation_while_waiting_for_the_image_gate_prevents_batch_work() {
        let coordinator = Arc::new(ImageWorkCoordinator::with_io_concurrency(1));
        let cancellation = Arc::new(InferenceCancellation::default());
        let held = coordinator.lock_for_preview().expect("hold preview gate");
        let (started_tx, started_rx) = mpsc::channel();
        let worker_coordinator = Arc::clone(&coordinator);
        let worker_cancellation = Arc::clone(&cancellation);
        let worker = std::thread::spawn(move || {
            started_tx.send(()).expect("announce gate wait");
            lock_image_work_for_batch(worker_coordinator.as_ref(), worker_cancellation.as_ref())
                .expect("acquire image gate")
                .is_none()
        });

        started_rx.recv().expect("worker reached gate");
        cancellation.request_cancel().expect("request cancellation");
        drop(held);

        assert!(worker.join().expect("join gate waiter"));
    }

    #[test]
    fn batch_cancellation_token_cannot_reach_a_later_batch() {
        let control = Arc::new(BatchControl::default());
        let first = control.begin().expect("start first batch");
        control.request_cancel().expect("cancel first batch");
        assert!(first.cancellation().is_cancelled());
        assert!(control.begin().is_err(), "do not reset an active batch");
        drop(first);

        let second = control.begin().expect("start fresh batch");
        assert!(
            !second.cancellation().is_cancelled(),
            "a stop request must not poison a later batch"
        );
    }

    #[test]
    fn batch_pause_request_does_not_cancel_inference_and_clears_on_the_next_batch() {
        let control = Arc::new(BatchControl::default());
        let first = control.begin().expect("start first batch");
        control.request_pause().expect("pause first batch");
        assert!(first.pause_requested().load(Ordering::Acquire));
        assert!(!first.cancellation().is_cancelled());
        drop(first);

        let second = control.begin().expect("start fresh batch");
        assert!(
            !second.pause_requested().load(Ordering::Acquire),
            "a pause request must not carry into a later batch"
        );
    }

    #[test]
    fn batch_stop_overrides_a_pause_request_on_the_same_batch() {
        let control = Arc::new(BatchControl::default());
        let active = control.begin().expect("start batch");
        control.request_pause().expect("request pause");
        control.request_cancel().expect("request stop");
        assert!(active.pause_requested().load(Ordering::Acquire));
        assert!(active.cancellation().is_cancelled());
    }

    #[test]
    fn pause_batch_fails_when_no_batch_is_running() {
        let control = BatchControl::default();
        assert_eq!(
            control.request_pause(),
            Err("no batch is running".to_owned())
        );
    }

    #[test]
    fn batch_preflight_never_allows_one_output_to_replace_another_input() {
        let directory = tempdir().expect("create test directory");
        let source = directory.path().join("source.png");
        let queued_output_name = directory.path().join("source_converted.png");
        RgbaImage::from_pixel(2, 2, Rgba([1, 2, 3, 255]))
            .save(&source)
            .unwrap();
        RgbaImage::from_pixel(2, 2, Rgba([4, 5, 6, 255]))
            .save(&queued_output_name)
            .unwrap();
        let mut pipeline = ImagePipeline::default();
        pipeline.operations.background_removal = None;
        pipeline.persistence.naming = OutputNaming::SourceStemWithSuffix {
            suffix: "_converted".to_owned(),
        };
        pipeline.persistence.collision = CollisionPolicy::ReplaceExistingOutput;
        let requests = [
            ProcessRequest {
                id: uuid::Uuid::nil(),
                input_path: source,
            },
            ProcessRequest {
                id: uuid::Uuid::new_v4(),
                input_path: queued_output_name,
            },
        ];

        let error = plan_batch_outputs(&requests, &pipeline)
            .unwrap_err()
            .to_string();
        assert!(error.contains("inputs are never overwritten"));
        assert!(error.contains("source_converted.png"));
    }

    #[test]
    fn current_pipeline_accepts_resize_but_rejects_reserved_upscale() {
        let mut pipeline = ImagePipeline::default();
        pipeline.operations.size = Some(SizeStage::Resize(ResizeStage {
            width: 640,
            height: 480,
            aspect_policy: ResizeAspectPolicy::Fit,
        }));

        assert!(pipeline.validate_current_capabilities().is_ok());
        pipeline.operations.size = Some(SizeStage::Upscale(UpscaleStage {
            engine_id: "future-upscaler".to_owned(),
            factor: UpscaleFactor::X2,
        }));
        let error = pipeline
            .validate_current_capabilities()
            .expect_err("upscale is not executable yet")
            .to_string();
        assert!(error.contains("not available"));
        assert!(error.contains("upscale"));
    }

    #[test]
    fn graphics_pipeline_executes_and_atomically_writes_a_decodable_png() {
        let directory = tempdir().expect("create test directory");
        let input_path = directory.path().join("mark.png");
        let mut source = RgbaImage::from_pixel(64, 48, Rgba([245, 245, 245, 200]));
        for y in 16..32 {
            for x in 20..44 {
                source.put_pixel(x, y, Rgba([15, 20, 25, 180]));
            }
        }
        for y in 21..27 {
            for x in 27..37 {
                source.put_pixel(x, y, Rgba([245, 245, 245, 170]));
            }
        }
        source.put_pixel(19, 24, Rgba([130, 130, 130, 255]));
        source.save(&input_path).expect("save pipeline input");

        let mut pipeline = ImagePipeline::default();
        pipeline.operations.background_removal = Some(bg_core::BackgroundRemovalStage {
            engine_id: GRAPHICS_ENGINE_ID.to_owned(),
            strength: 50,
            graphics_background_policy: GraphicsBackgroundPolicy::EdgeConnected,
            graphics_matte_mode: GraphicsMatteMode::BackgroundUnmixV3,
        });
        pipeline.persistence.location = OutputLocation::Directory {
            path: directory.path().join("outputs"),
        };
        pipeline.persistence.naming = OutputNaming::SourceStemWithSuffix {
            suffix: "_cutout".to_owned(),
        };
        let request = ProcessRequest {
            id: uuid::Uuid::nil(),
            input_path: input_path.clone(),
        };
        let mut progress = Vec::new();
        let remover = BatchRemover::Graphics(GraphicsBackgroundRemover);
        let output = bg_pipeline::execute_image_pipeline(
            &request,
            &pipeline,
            Some((GRAPHICS_ENGINE_ID, &remover)),
            |event| progress.push(event),
        )
        .expect("execute graphics pipeline");

        assert_eq!(output.path.file_name().unwrap(), "mark_cutout.png");
        let result = image::open(&output.path)
            .expect("decode persisted output")
            .to_rgba8();
        assert_eq!(result.dimensions(), source.dimensions());
        assert_eq!(result.get_pixel(0, 0)[3], 0);
        assert_eq!(result.get_pixel(30, 23)[3], 170);
        let cleaned_edge = result.get_pixel(19, 24);
        assert!(cleaned_edge[3] > 0 && cleaned_edge[3] < 255);
        assert_eq!(&cleaned_edge.0[..3], &[0, 0, 0]);
        for channel in 0..3 {
            let alpha = f32::from(cleaned_edge[3]) / 255.0;
            let recomposed = f32::from(cleaned_edge[channel]) * alpha + 255.0 * (1.0 - alpha);
            assert!((recomposed.round() - 130.0).abs() <= 1.0);
        }
        assert_eq!(progress.len(), 5);
        assert_eq!(progress[0].state, JobState::Loading);
        assert_eq!(progress[0].stage, bg_core::JobStage::Decoding);
        assert_eq!(progress[1].stage, bg_core::JobStage::Postprocessing);
        assert_eq!(progress[2].stage, bg_core::JobStage::Postprocessing);
        assert_eq!(progress[3].stage, bg_core::JobStage::Encoding);
        assert_eq!(progress[4].stage, bg_core::JobStage::Persisting);
        assert!(
            progress
                .windows(2)
                .all(|pair| pair[0].elapsed_ms <= pair[1].elapsed_ms)
        );
        for (source_pixel, result_pixel) in source.pixels().zip(result.pixels()) {
            assert!(result_pixel.0[3] <= source_pixel.0[3]);
            if result_pixel[3] == 0 {
                assert_eq!(&result_pixel.0[..3], &[0, 0, 0]);
            }
        }
        assert_eq!(result.get_pixel(22, 18).0, [0, 0, 0, 180]);
        assert_eq!(result.get_pixel(32, 24).0, [245, 245, 245, 170]);
    }

    #[test]
    fn size_estimate_is_an_exact_production_encode_without_destination_side_effects() {
        let directory = tempdir().expect("create test directory");
        let input_path = directory.path().join("sample.png");
        RgbaImage::from_pixel(17, 11, Rgba([80, 120, 160, 190]))
            .save(&input_path)
            .expect("save estimate input");
        let request = ProcessRequest {
            id: uuid::Uuid::nil(),
            input_path: input_path.clone(),
        };
        let mut pipeline = ImagePipeline::default();
        pipeline.operations.background_removal = None;

        let coordinator = ImageWorkCoordinator::with_io_concurrency(1);
        let estimate = estimate_output_size_locally(&request, pipeline.clone(), None, &coordinator)
            .expect("calculate exact sample size");
        assert_eq!((estimate.width, estimate.height), (17, 11));
        assert_eq!(estimate.format, "png");
        assert!(!directory.path().join("sample_no_bg.png").exists());

        pipeline.persistence.location = OutputLocation::Directory {
            path: directory.path().join("actual"),
        };
        let actual = bg_pipeline::execute_image_pipeline(&request, &pipeline, None, |_| {})
            .expect("write actual output");
        assert_eq!(estimate.input_bytes, actual.input_bytes);
        assert_eq!(estimate.output_bytes, actual.output_bytes);
    }

    #[test]
    fn embedded_concurrency_policy_loads_with_expected_io_concurrency() {
        let policy = load_concurrency_policy().expect("load embedded concurrency policy");
        assert_eq!(policy.io_concurrency, 2);
        assert_eq!(policy.inference_concurrency, 1);
        assert!(!policy.inference_bound_parallelism);
    }
}
