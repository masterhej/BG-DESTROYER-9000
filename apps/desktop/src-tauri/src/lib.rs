use std::{
    collections::BTreeMap,
    fs,
    io::Cursor,
    io::Write,
    path::{Path, PathBuf},
    sync::{
        Arc, Mutex,
        atomic::{AtomicU64, Ordering},
    },
};

use base64::{Engine, engine::general_purpose::STANDARD};
use bg_core::{
    CollisionPolicy, CompletedOutput, DEFAULT_ENGINE_ID, GRAPHICS_ENGINE_ID, ImageCandidate,
    ImagePipeline, JobProgress, OutputLocation, ProcessRequest,
};
use bg_inference::{
    BackgroundPrediction, GraphicsBackgroundRemover, InferenceCancellation, InferenceError,
    InferenceStage, ModelCatalog, ModelSpec, ModelState, ModelStore, OnnxBackgroundRemover,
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

const JOB_PROGRESS_EVENT: &str = "job-progress";
const MODEL_PROGRESS_EVENT: &str = "model-download-progress";
const THUMBNAIL_MAX_WIDTH: u32 = 160;
const THUMBNAIL_MAX_HEIGHT: u32 = 120;
const COMPARISON_PREVIEW_MAX_WIDTH: u32 = 1_400;
const COMPARISON_PREVIEW_MAX_HEIGHT: u32 = 1_000;
const PREFERENCES_FILE_NAME: &str = "preferences-v1.json";

/// Deliberately excludes input/output paths, queue history, image metadata, and
/// any identifier. It is a small local processing-defaults document only.
#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Preferences {
    version: u8,
    engine_id: String,
    strength: u8,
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

fn preferences_path(directory: &Path) -> PathBuf {
    directory.join(PREFERENCES_FILE_NAME)
}

fn validate_preferences(preferences: &Preferences) -> Result<(), String> {
    if preferences.version != 1 {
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
    Ok(())
}

fn load_preferences_from(directory: &Path) -> Result<Option<Preferences>, String> {
    let path = preferences_path(directory);
    let bytes = match fs::read(&path) {
        Ok(bytes) => bytes,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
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

#[derive(Default)]
struct AppState {
    batch_control: Arc<BatchControl>,
    image_work_gate: Arc<Mutex<()>>,
    latest_comparison_request: Arc<AtomicU64>,
    output_reservations: OutputReservationRegistry,
}

/// Owns exactly one batch's one-shot cancellation token. A new request cannot
/// reset a stop signal under an existing batch, and a late stop can never reach
/// a later batch.
#[derive(Default)]
struct BatchControl {
    active: Mutex<Option<Arc<InferenceCancellation>>>,
}

struct ActiveBatch {
    control: Arc<BatchControl>,
    cancellation: Arc<InferenceCancellation>,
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
        let cancellation = Arc::new(InferenceCancellation::default());
        *active = Some(Arc::clone(&cancellation));
        Ok(ActiveBatch {
            control: Arc::clone(self),
            cancellation,
        })
    }

    fn request_cancel(&self) -> Result<(), String> {
        let cancellation = self
            .active
            .lock()
            .map_err(|_| "batch cancellation controller is unavailable".to_owned())?
            .as_ref()
            .map(Arc::clone)
            .ok_or_else(|| "no batch is running".to_owned())?;
        cancellation
            .request_cancel()
            .map_err(|error| format!("could not request inference cancellation: {error}"))
    }
}

impl ActiveBatch {
    #[cfg(test)]
    fn cancellation(&self) -> &InferenceCancellation {
        &self.cancellation
    }
}

impl Drop for ActiveBatch {
    fn drop(&mut self) {
        let Ok(mut active) = self.control.active.lock() else {
            return;
        };
        if active
            .as_ref()
            .is_some_and(|current| Arc::ptr_eq(current, &self.cancellation))
        {
            *active = None;
        }
    }
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct BatchSummary {
    completed: usize,
    skipped: usize,
    failed: usize,
    cancelled: usize,
    completed_input_bytes: u64,
    completed_output_bytes: u64,
    outputs_by_format: BTreeMap<String, usize>,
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

enum ProcessOneError {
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
            "Estimates a smooth flat or gradient background from the outer border, preserving contrasting marks."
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

enum BatchRemover {
    Onnx(Box<OnnxBackgroundRemover>),
    Graphics(GraphicsBackgroundRemover),
}

impl BackgroundRemovalProcessor for BatchRemover {
    fn predict_background(
        &self,
        path: &std::path::Path,
        strength: u8,
        cancellation: Option<&InferenceCancellation>,
        on_stage: &mut dyn FnMut(InferenceStage),
    ) -> Result<BackgroundPrediction, InferenceError> {
        match self {
            Self::Onnx(remover) => remover.predict_background_with_progress_and_cancellation(
                path,
                strength,
                cancellation,
                on_stage,
            ),
            Self::Graphics(remover) => remover.predict_background_with_progress_and_cancellation(
                path,
                strength,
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
fn save_preferences(app: AppHandle, preferences: Preferences) -> Result<(), String> {
    save_preferences_to(&preferences_directory(&app)?, &preferences)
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
    let image_work_gate = Arc::clone(&state.image_work_gate);
    tauri::async_runtime::spawn_blocking(move || {
        estimate_output_size_locally(&request, pipeline, store.as_ref(), &image_work_gate)
    })
    .await
    .map_err(|error| format!("size estimate task failed: {error}"))?
}

fn estimate_output_size_locally(
    request: &ProcessRequest,
    mut pipeline: ImagePipeline,
    store: Option<&ModelStore>,
    image_work_gate: &Mutex<()>,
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

    let _guard = lock_image_work(image_work_gate)?;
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
    let image_work_gate = Arc::clone(&state.image_work_gate);
    tauri::async_runtime::spawn_blocking(move || {
        let _guard = lock_image_work(&image_work_gate)?;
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
    let image_work_gate = Arc::clone(&state.image_work_gate);
    let latest_request = Arc::clone(&state.latest_comparison_request);
    tauri::async_runtime::spawn_blocking(move || {
        let _guard = lock_image_work(&image_work_gate)?;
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

fn lock_image_work(gate: &Mutex<()>) -> Result<std::sync::MutexGuard<'_, ()>, String> {
    gate.lock()
        .map_err(|_| "the image worker is unavailable after an internal failure".to_owned())
}

fn lock_image_work_for_batch<'a>(
    gate: &'a Mutex<()>,
    cancellation: &InferenceCancellation,
) -> Result<Option<std::sync::MutexGuard<'a, ()>>, String> {
    let guard = lock_image_work(gate)?;
    if cancellation.is_cancelled() {
        Ok(None)
    } else {
        Ok(Some(guard))
    }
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

#[tauri::command]
fn cancel_batch(state: State<'_, AppState>) -> Result<(), String> {
    state.batch_control.request_cancel()
}

#[tauri::command]
async fn process_batch(
    app: AppHandle,
    state: State<'_, AppState>,
    requests: Vec<ProcessRequest>,
    pipeline: ImagePipeline,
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
    let active_batch = state.batch_control.begin()?;
    let cancellation = Arc::clone(&active_batch.cancellation);
    let image_work_gate = Arc::clone(&state.image_work_gate);
    let task_app = app.clone();
    let store = match engine_id.as_deref() {
        Some(id) if id != GRAPHICS_ENGINE_ID => Some(model_store(&app)?),
        _ => None,
    };

    tauri::async_runtime::spawn_blocking(move || {
        let _active_batch = active_batch;
        let mut summary = BatchSummary {
            completed: 0,
            skipped: 0,
            failed: 0,
            cancelled: 0,
            completed_input_bytes: 0,
            completed_output_bytes: 0,
            outputs_by_format: BTreeMap::new(),
        };
        let remover = if planned_outputs
            .outputs()
            .iter()
            .any(|planned| planned.disposition != PlannedOutputDisposition::Skipped)
        {
            let Some(_guard) = lock_image_work_for_batch(&image_work_gate, &cancellation)? else {
                for request in &requests {
                    let event = JobProgress::cancelled(request.id, pipeline.clone());
                    let _ = task_app.emit(JOB_PROGRESS_EVENT, event);
                }
                summary.cancelled = requests.len();
                return Ok(summary);
            };
            load_prepared_remover(engine_id.as_deref(), store.as_ref())?
        } else {
            None
        };

        for (index, (request, planned)) in
            requests.iter().zip(planned_outputs.outputs()).enumerate()
        {
            if cancellation.is_cancelled() {
                for pending in &requests[index..] {
                    let event = JobProgress::cancelled(pending.id, pipeline.clone());
                    let _ = task_app.emit(JOB_PROGRESS_EVENT, event);
                    summary.cancelled += 1;
                }
                break;
            }

            if planned.disposition == PlannedOutputDisposition::Skipped {
                summary.skipped += 1;
                let _ = task_app.emit(
                    JOB_PROGRESS_EVENT,
                    JobProgress::skipped(request.id, pipeline.clone()),
                );
                continue;
            }

            let prepared_removal = remover.as_ref().and_then(|remover| {
                engine_id
                    .as_deref()
                    .map(|id| (id, remover as &dyn BackgroundRemovalProcessor))
            });
            let result = process_one(
                &task_app,
                prepared_removal,
                request,
                &pipeline,
                planned,
                &image_work_gate,
                &cancellation,
            );
            match result {
                Ok(Some(output)) => {
                    summary.completed += 1;
                    summary.completed_input_bytes = summary
                        .completed_input_bytes
                        .saturating_add(output.input_bytes);
                    summary.completed_output_bytes = summary
                        .completed_output_bytes
                        .saturating_add(output.output_bytes);
                    *summary
                        .outputs_by_format
                        .entry(pipeline.encode.extension().to_owned())
                        .or_default() += 1;
                    let _ = task_app.emit(
                        JOB_PROGRESS_EVENT,
                        JobProgress::completed(
                            request.id,
                            CompletedOutput {
                                path: output.path,
                                size_bytes: output.output_bytes,
                                width: output.width,
                                height: output.height,
                                format: pipeline.encode.extension().to_owned(),
                            },
                            pipeline.clone(),
                            output.elapsed_ms,
                        ),
                    );
                }
                Ok(None) => {
                    // Cancellation may arrive while this item is waiting for a
                    // thumbnail, preview, or estimate to release the shared
                    // full-image gate. It is still queued until it acquires
                    // that gate, so cancel it and every later item instead of
                    // beginning another non-interruptible decode/inference.
                    for pending in &requests[index..] {
                        let event = JobProgress::cancelled(pending.id, pipeline.clone());
                        let _ = task_app.emit(JOB_PROGRESS_EVENT, event);
                        summary.cancelled += 1;
                    }
                    break;
                }
                Err(ProcessOneError::Pipeline(PipelineError::Cancelled)) => {
                    let _ = task_app.emit(
                        JOB_PROGRESS_EVENT,
                        JobProgress::cancelled(request.id, pipeline.clone()),
                    );
                    summary.cancelled += 1;
                    for pending in &requests[index + 1..] {
                        let event = JobProgress::cancelled(pending.id, pipeline.clone());
                        let _ = task_app.emit(JOB_PROGRESS_EVENT, event);
                        summary.cancelled += 1;
                    }
                    break;
                }
                Err(error) => {
                    summary.failed += 1;
                    let _ = task_app.emit(
                        JOB_PROGRESS_EVENT,
                        JobProgress::failed_with_pipeline(
                            request.id,
                            error.to_string(),
                            pipeline.clone(),
                        ),
                    );
                }
            }
        }
        Ok(summary)
    })
    .await
    .map_err(|error| format!("batch task failed: {error}"))?
}

fn process_one(
    app: &AppHandle,
    prepared_removal: Option<(&str, &dyn BackgroundRemovalProcessor)>,
    request: &ProcessRequest,
    pipeline: &ImagePipeline,
    planned: &PlannedOutput,
    image_work_gate: &Mutex<()>,
    cancellation: &InferenceCancellation,
) -> Result<Option<PipelineOutput>, ProcessOneError> {
    let Some(_guard) =
        lock_image_work_for_batch(image_work_gate, cancellation).map_err(ProcessOneError::Gate)?
    else {
        return Ok(None);
    };
    execute_image_pipeline_to_with_cancellation(
        request,
        pipeline,
        planned,
        prepared_removal,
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
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .manage(AppState::default())
        .invoke_handler(tauri::generate_handler![
            cancel_batch,
            cancel_comparison_preview,
            comparison_preview,
            discover_paths,
            estimate_output_size,
            image_thumbnail,
            prepare_engine,
            preview_outputs,
            process_batch,
            load_preferences,
            removal_engines,
            save_preferences,
        ])
        .run(tauri::generate_context!())
        .expect("error while running BG Destroyer 9000");
}

#[cfg(test)]
mod tests {
    use super::*;
    use bg_core::{
        CollisionPolicy, JobState, OutputLocation, OutputNaming, ResizeAspectPolicy, ResizeStage,
        SizeStage, UpscaleFactor, UpscaleStage,
    };
    use image::{Rgba, RgbaImage};
    use std::sync::mpsc;
    use tempfile::tempdir;

    fn saved_preferences() -> Preferences {
        Preferences {
            version: 1,
            engine_id: DEFAULT_ENGINE_ID.to_owned(),
            strength: 50,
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
        let gate = Arc::new(Mutex::new(()));
        let cancellation = Arc::new(InferenceCancellation::default());
        let held = gate.lock().expect("hold image gate");
        let (started_tx, started_rx) = mpsc::channel();
        let worker_gate = Arc::clone(&gate);
        let worker_cancellation = Arc::clone(&cancellation);
        let worker = std::thread::spawn(move || {
            started_tx.send(()).expect("announce gate wait");
            lock_image_work_for_batch(&worker_gate, &worker_cancellation)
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
        source.save(&input_path).expect("save pipeline input");

        let mut pipeline = ImagePipeline::default();
        pipeline.operations.background_removal = Some(bg_core::BackgroundRemovalStage {
            engine_id: GRAPHICS_ENGINE_ID.to_owned(),
            strength: 50,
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
            assert_eq!(&result_pixel.0[..3], &source_pixel.0[..3]);
            assert!(result_pixel.0[3] <= source_pixel.0[3]);
        }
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

        let estimate =
            estimate_output_size_locally(&request, pipeline.clone(), None, &Mutex::new(()))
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
}
