//! Local-only background removal using a pinned ONNX model. Model bytes are
//! acquired on first use, verified before installation, and never uploaded.

/// Qualification-only DDS decode core. It is intentionally not connected to
/// file discovery or the production image pipeline until its external fixture,
/// alpha/color, malformed-input, and package gates are complete.
pub mod dds;

use std::{
    collections::VecDeque,
    ffi::{CStr, OsStr},
    fs::{self, File, OpenOptions},
    io::{BufReader, Read, Seek},
    path::{Path, PathBuf},
    sync::atomic::{AtomicBool, Ordering},
    sync::{Arc, Mutex},
};

use exif::{In, Reader as ExifReader, Tag};
use image::{DynamicImage, GenericImageView, RgbaImage, imageops::FilterType};
use ort::{
    environment::Environment,
    memory::DeviceType,
    session::{RunOptions, Session, builder::GraphOptimizationLevel},
    value::{Tensor, TensorElementType, ValueType},
};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use tempfile::{NamedTempFile, TempPath};
use thiserror::Error;

const EMBEDDED_MANIFEST: &str = include_str!("../../../models/manifest.json");
const EMBEDDED_ORT_INTRA_THREADS_POLICY: &str =
    include_str!("../../../models/benchmarks/ort-intra-threads-policy-v1.json");
const MAX_ENCODED_BYTES: u64 = 1024 * 1024 * 1024;
const MAX_IMAGE_SIDE: u32 = 65_535;
const MAX_IMAGE_PIXELS: u64 = 150_000_000;
/// Extra scratch space available to the optional edge-connectivity pass. The
/// final alpha plane and decoded source are not counted because both are
/// required by every background-removal result.
const MAX_GRAPHICS_CONNECTIVITY_SCRATCH_BYTES: usize = 256 * 1024 * 1024;

/// Exact ONNX Runtime profile used by the production CPU path.
pub const ONNX_RUNTIME_ENGINE: &str = "onnxruntime";
pub const ONNX_RUNTIME_VERSION: &str = "1.28.0";
pub const ORT_RUST_BINDING_VERSION: &str = "2.0.0-rc.13";
pub const ORT_API_VERSION: u32 = ort::MINOR_VERSION;
pub const CPU_EXECUTION_PROVIDER: &str = "CPUExecutionProvider";
pub const CPU_INTRA_THREADS_POLICY: &str = "benchmark-policy-v1-with-fallback";
const ORT_INTRA_THREADS_POLICY_RELATIVE_PATH: &str =
    "models/benchmarks/ort-intra-threads-policy-v1.json";
pub const GRAPH_OPTIMIZATION_LEVEL: &str = "level3";
pub const DEVICE_SELECTION_POLICY: &str = "explicit-ort-cpu-ep-device";

/// Runtime facts queried from the same linked ORT instance used for inference.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct CpuRuntimeIdentity {
    pub engine: &'static str,
    pub version: String,
    pub queried_build_info: String,
    pub rust_binding_version: &'static str,
    pub api_version: u32,
    pub execution_provider: &'static str,
    pub cpu_arena: bool,
    pub graph_optimization_level: &'static str,
    pub intra_threads_policy: &'static str,
    pub intra_threads: usize,
    pub device_selection: &'static str,
}

pub fn cpu_runtime_identity() -> Result<CpuRuntimeIdentity, InferenceError> {
    // SAFETY: OrtGetApiBase and its version callback are process-lifetime C API
    // entry points from the same linked runtime used by `ort`. Pointers are checked
    // for null and copied immediately into owned UTF-8 strings.
    let api_base = unsafe { ort::sys::OrtGetApiBase() };
    if api_base.is_null() {
        return Err(InferenceError::RuntimeIdentity(
            "OrtGetApiBase returned null".to_owned(),
        ));
    }
    // SAFETY: `api_base` was checked above and ONNX Runtime owns the returned
    // process-lifetime NUL-terminated string.
    let version_pointer = unsafe { ((*api_base).GetVersionString)() };
    if version_pointer.is_null() {
        return Err(InferenceError::RuntimeIdentity(
            "GetVersionString returned null".to_owned(),
        ));
    }
    // SAFETY: the C API contract guarantees a NUL-terminated version string.
    let version = unsafe { CStr::from_ptr(version_pointer) }
        .to_str()
        .map_err(|error| InferenceError::RuntimeIdentity(error.to_string()))?
        .to_owned();
    if version != ONNX_RUNTIME_VERSION {
        return Err(InferenceError::RuntimeIdentity(format!(
            "linked ONNX Runtime version is {version}, expected {ONNX_RUNTIME_VERSION}"
        )));
    }
    // SAFETY: the base pointer is valid and `ORT_API_VERSION` is the API level
    // compiled into the Rust binding. A null result is handled as an identity
    // error rather than allowing the binding's convenience query to panic.
    let api = unsafe { ((*api_base).GetApi)(ORT_API_VERSION) };
    if api.is_null() {
        return Err(InferenceError::RuntimeIdentity(format!(
            "GetApi rejected ONNX Runtime API version {ORT_API_VERSION}"
        )));
    }
    // SAFETY: `api` was checked above and ONNX Runtime owns the returned
    // process-lifetime NUL-terminated string.
    let build_info_pointer = unsafe { ((*api).GetBuildInfoString)() };
    if build_info_pointer.is_null() {
        return Err(InferenceError::RuntimeIdentity(
            "GetBuildInfoString returned null".to_owned(),
        ));
    }
    // SAFETY: the C API contract guarantees a NUL-terminated UTF-8 build string.
    let queried_build_info = unsafe { CStr::from_ptr(build_info_pointer) }
        .to_str()
        .map_err(|error| InferenceError::RuntimeIdentity(error.to_string()))?
        .to_owned();
    Ok(CpuRuntimeIdentity {
        engine: ONNX_RUNTIME_ENGINE,
        version,
        queried_build_info,
        rust_binding_version: ORT_RUST_BINDING_VERSION,
        api_version: ORT_API_VERSION,
        execution_provider: CPU_EXECUTION_PROVIDER,
        cpu_arena: true,
        graph_optimization_level: GRAPH_OPTIMIZATION_LEVEL,
        intra_threads_policy: CPU_INTRA_THREADS_POLICY,
        intra_threads: production_cpu_intra_threads(),
        device_selection: DEVICE_SELECTION_POLICY,
    })
}

pub fn production_cpu_intra_threads() -> usize {
    load_ort_intra_threads_policy().unwrap_or_else(fallback_cpu_intra_threads)
}

fn fallback_cpu_intra_threads() -> usize {
    (num_cpus::get().saturating_sub(1)).clamp(1, 8)
}

fn load_ort_intra_threads_policy() -> Option<usize> {
    #[derive(Deserialize)]
    #[serde(rename_all = "camelCase", deny_unknown_fields)]
    struct OrtThreadPolicyFile {
        schema_version: u8,
        #[serde(default)]
        policy_id: Option<String>,
        #[serde(default)]
        defined_host: Option<serde_json::Value>,
        #[serde(default)]
        candidates: Option<serde_json::Value>,
        recommended_intra_threads: usize,
    }

    let parse_policy = |raw: &str| -> Option<usize> {
        let file: OrtThreadPolicyFile = serde_json::from_str(raw).ok()?;
        let _ = (&file.policy_id, &file.defined_host, &file.candidates);
        if file.schema_version != 1 {
            return None;
        }
        Some(file.recommended_intra_threads.clamp(1, 8))
    };

    let external_path = std::env::var("BG_DESTROYER_ORT_THREADS_POLICY")
        .map(PathBuf::from)
        .ok()
        .or_else(|| {
            std::env::var("BG_DESTROYER_REPO_ROOT")
                .ok()
                .map(PathBuf::from)
                .map(|root| root.join(ORT_INTRA_THREADS_POLICY_RELATIVE_PATH))
        })
        .or_else(|| {
            PathBuf::from(ORT_INTRA_THREADS_POLICY_RELATIVE_PATH)
                .canonicalize()
                .ok()
        });
    if let Some(path) = external_path
        && let Ok(raw) = fs::read_to_string(path)
        && let Some(threads) = parse_policy(&raw)
    {
        return Some(threads);
    }
    parse_policy(EMBEDDED_ORT_INTRA_THREADS_POLICY)
}

#[derive(Debug, Error)]
pub enum InferenceError {
    #[error("model manifest is invalid: {0}")]
    Manifest(#[from] serde_json::Error),
    #[error("model contract is invalid: {0}")]
    ModelContract(String),
    #[error("unknown model: {0}")]
    UnknownModel(String),
    #[error("model download failed: {0}")]
    Download(#[from] reqwest::Error),
    #[error("model download protocol is unsafe: {0}")]
    DownloadProtocol(String),
    #[error("file I/O failed at {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: std::io::Error,
    },
    #[error("model checksum mismatch: expected {expected}, got {actual}")]
    Checksum { expected: String, actual: String },
    #[error("model size mismatch: expected {expected} bytes, got {actual}")]
    Size { expected: u64, actual: u64 },
    #[error("could not decode {path}: {source}")]
    Decode {
        path: PathBuf,
        #[source]
        source: image::ImageError,
    },
    #[error("input exceeds safety limits at {path}: {reason}")]
    InputLimit { path: PathBuf, reason: String },
    #[error("background-removal inference was cancelled")]
    Cancelled,
    #[error("ONNX Runtime error: {0}")]
    Ort(#[from] ort::Error),
    #[error("ONNX Runtime identity is invalid: {0}")]
    RuntimeIdentity(String),
    #[error("model output is not a usable mask: {0}")]
    InvalidOutput(String),
    #[error("graphics background analysis exceeded its resource limit: {0}")]
    GraphicsResourceLimit(String),
}

/// One-shot cancellation for a single image-processing batch.
///
/// It owns the current ONNX Runtime run options only while `Session::run` is
/// executing. Calling [`Self::request_cancel`] sets the durable cancellation
/// flag first, then asks that exact ORT invocation to terminate. The token is
/// intentionally never reset: a later batch receives a fresh token, so a late
/// stop request can never poison a later run.
#[derive(Clone, Default)]
pub struct InferenceCancellation {
    inner: Arc<InferenceCancellationInner>,
}

#[derive(Default)]
struct InferenceCancellationInner {
    cancelled: AtomicBool,
    active_run: Mutex<Option<Arc<RunOptions>>>,
}

impl std::fmt::Debug for InferenceCancellation {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter
            .debug_struct("InferenceCancellation")
            .field("cancelled", &self.is_cancelled())
            .finish_non_exhaustive()
    }
}

impl InferenceCancellation {
    /// Requests cancellation and, when an ONNX call is active, immediately
    /// forwards that request to its run-specific ONNX Runtime handle.
    pub fn request_cancel(&self) -> Result<(), InferenceError> {
        self.inner.cancelled.store(true, Ordering::Release);
        let active_run = self
            .inner
            .active_run
            .lock()
            .map_err(|_| {
                InferenceError::RuntimeIdentity(
                    "inference cancellation controller is unavailable".to_owned(),
                )
            })?
            .as_ref()
            .map(Arc::clone);
        if let Some(run_options) = active_run {
            run_options.terminate()?;
        }
        Ok(())
    }

    pub fn is_cancelled(&self) -> bool {
        self.inner.cancelled.load(Ordering::Acquire)
    }

    /// Reports whether this token currently owns a live ONNX Runtime call.
    /// This is diagnostic state only; callers must still use
    /// [`Self::request_cancel`] rather than attempting to time a cancellation.
    pub fn has_active_run(&self) -> Result<bool, InferenceError> {
        self.inner
            .active_run
            .lock()
            .map(|active_run| active_run.is_some())
            .map_err(|_| {
                InferenceError::RuntimeIdentity(
                    "inference cancellation controller is unavailable".to_owned(),
                )
            })
    }

    fn begin_run(&self) -> Result<ActiveInferenceRun<'_>, InferenceError> {
        if self.is_cancelled() {
            return Err(InferenceError::Cancelled);
        }
        let run_options = Arc::new(RunOptions::new()?);
        {
            let mut active_run = self.inner.active_run.lock().map_err(|_| {
                InferenceError::RuntimeIdentity(
                    "inference cancellation controller is unavailable".to_owned(),
                )
            })?;
            if self.is_cancelled() {
                return Err(InferenceError::Cancelled);
            }
            *active_run = Some(Arc::clone(&run_options));
        }
        let active = ActiveInferenceRun {
            cancellation: self,
            run_options,
        };
        if self.is_cancelled() {
            // A cancellation can race with registration. The active run owns
            // its slot until drop, so this cannot leave a stale handle behind.
            return Err(InferenceError::Cancelled);
        }
        Ok(active)
    }
}

struct ActiveInferenceRun<'a> {
    cancellation: &'a InferenceCancellation,
    run_options: Arc<RunOptions>,
}

impl ActiveInferenceRun<'_> {
    fn run_options(&self) -> &RunOptions {
        &self.run_options
    }
}

impl Drop for ActiveInferenceRun<'_> {
    fn drop(&mut self) {
        let mut active_run = self
            .cancellation
            .inner
            .active_run
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        if active_run
            .as_ref()
            .is_some_and(|current| Arc::ptr_eq(current, &self.run_options))
        {
            *active_run = None;
        }
    }
}

fn ensure_not_cancelled(
    cancellation: Option<&InferenceCancellation>,
) -> Result<(), InferenceError> {
    if cancellation.is_some_and(InferenceCancellation::is_cancelled) {
        return Err(InferenceError::Cancelled);
    }
    Ok(())
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct ModelCatalog {
    pub schema_version: u32,
    pub default_model: String,
    pub models: Vec<ModelSpec>,
}

impl ModelCatalog {
    pub fn embedded() -> Result<Self, InferenceError> {
        let catalog: Self = serde_json::from_str(EMBEDDED_MANIFEST)?;
        catalog.validate()?;
        Ok(catalog)
    }

    pub fn default_spec(&self) -> Result<&ModelSpec, InferenceError> {
        self.find(&self.default_model)
    }

    pub fn find(&self, id: &str) -> Result<&ModelSpec, InferenceError> {
        self.models
            .iter()
            .find(|model| model.id == id)
            .ok_or_else(|| InferenceError::UnknownModel(id.to_owned()))
    }

    pub fn validate(&self) -> Result<(), InferenceError> {
        if self.schema_version != 2 {
            return Err(InferenceError::ModelContract(format!(
                "manifest schema_version must be 2, got {}",
                self.schema_version
            )));
        }
        if self.models.is_empty() {
            return Err(InferenceError::ModelContract(
                "manifest must contain at least one model".to_owned(),
            ));
        }
        let mut ids = std::collections::BTreeSet::new();
        for model in &self.models {
            model.validate()?;
            if !ids.insert(model.id.as_str()) {
                return Err(InferenceError::ModelContract(format!(
                    "duplicate model id: {}",
                    model.id
                )));
            }
        }
        self.default_spec()?;
        Ok(())
    }
}

#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct ModelSpec {
    pub id: String,
    pub display_name: String,
    pub version: String,
    pub description: String,
    pub license: String,
    pub license_url: String,
    pub source_url: String,
    pub download_url: String,
    pub filename: String,
    pub sha256: String,
    pub size_bytes: u64,
    pub opset: u32,
    pub input: InputSpec,
    pub output: OutputSpec,
}

#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct InputSpec {
    pub name: String,
    pub shape: [usize; 4],
    pub layout: TensorLayout,
    pub element_type: TensorDataType,
    pub scale: PixelScale,
    pub resize: InputResize,
    pub mean: [f32; 3],
    pub std: [f32; 3],
}

#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct OutputSpec {
    pub index: usize,
    pub name: String,
    pub shape: [usize; 4],
    pub element_type: TensorDataType,
    pub postprocess: MaskPostprocess,
    pub resize: MaskResize,
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum TensorLayout {
    Nchw,
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum TensorDataType {
    Float32,
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
pub enum PixelScale {
    #[serde(rename = "max-pixel")]
    MaxPixel,
    #[serde(rename = "pixel-255")]
    Pixel255,
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
pub enum InputResize {
    /// Resize oriented RGB bytes with the image crate's Lanczos-3 kernel.
    #[serde(rename = "lanczos3-u8")]
    Lanczos3U8,
    /// Resize oriented RGB bytes with the image crate's triangular bilinear kernel.
    #[serde(rename = "bilinear-u8")]
    BilinearU8,
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum MaskPostprocess {
    Clamp,
    Minmax,
    Sigmoid,
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
pub enum MaskResize {
    /// Preserve the historical U²-Net output contract: quantize at model
    /// resolution, then resize the byte plane with a Lanczos-3 kernel.
    #[serde(rename = "quantize-u8-lanczos3")]
    QuantizeU8Lanczos3,
    /// Resize normalized float32 values with the crate's fixed half-pixel
    /// bilinear implementation, then quantize once at output resolution.
    #[serde(rename = "bilinear-f32")]
    BilinearF32,
}

impl ModelSpec {
    pub fn validate(&self) -> Result<(), InferenceError> {
        if self.id.is_empty()
            || !self.id.as_bytes()[0].is_ascii_alphanumeric()
            || !self
                .id
                .bytes()
                .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-')
        {
            return Err(InferenceError::ModelContract(format!(
                "model id must contain only lowercase ASCII letters, digits, and hyphens: {:?}",
                self.id
            )));
        }
        for (label, value) in [("version", &self.version), ("filename", &self.filename)] {
            if value.is_empty()
                || value.starts_with('.')
                || !value
                    .bytes()
                    .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b'-'))
            {
                return Err(InferenceError::ModelContract(format!(
                    "model {} {label} must be one safe ASCII path component",
                    self.id
                )));
            }
        }
        if !self.filename.ends_with(".onnx") {
            return Err(InferenceError::ModelContract(format!(
                "model {} filename must end with .onnx",
                self.id
            )));
        }
        if self.sha256.len() != 64
            || !self
                .sha256
                .bytes()
                .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
        {
            return Err(InferenceError::ModelContract(format!(
                "model {} must declare a lowercase SHA-256",
                self.id
            )));
        }
        if self.size_bytes == 0 || self.opset == 0 {
            return Err(InferenceError::ModelContract(format!(
                "model {} must declare positive size_bytes and opset",
                self.id
            )));
        }
        if self.input.name.is_empty() || self.output.name.is_empty() {
            return Err(InferenceError::ModelContract(format!(
                "model {} tensor names must not be empty",
                self.id
            )));
        }
        if self.input.shape[0] != 1
            || self.input.shape[1] != 3
            || self.input.shape[2] == 0
            || self.input.shape[3] == 0
        {
            return Err(InferenceError::ModelContract(format!(
                "model {} input shape must be [1,3,height,width] with nonzero dimensions",
                self.id
            )));
        }
        if self.output.shape[0] != 1
            || self.output.shape[1] != 1
            || self.output.shape[2] == 0
            || self.output.shape[3] == 0
        {
            return Err(InferenceError::ModelContract(format!(
                "model {} output shape must be [1,1,height,width] with nonzero dimensions",
                self.id
            )));
        }
        if self
            .input
            .mean
            .iter()
            .chain(self.input.std.iter())
            .any(|value| !value.is_finite())
            || self.input.std.iter().any(|value| *value <= 0.0)
        {
            return Err(InferenceError::ModelContract(format!(
                "model {} normalization must be finite with positive standard deviations",
                self.id
            )));
        }
        for (label, dimension) in [
            ("input height", self.input.shape[2]),
            ("input width", self.input.shape[3]),
            ("output height", self.output.shape[2]),
            ("output width", self.output.shape[3]),
        ] {
            if u32::try_from(dimension).is_err() {
                return Err(InferenceError::ModelContract(format!(
                    "model {} {label} exceeds u32",
                    self.id
                )));
            }
        }
        Ok(())
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum ModelState {
    Missing,
    Ready,
    Corrupt,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ModelStatus {
    pub id: String,
    pub display_name: String,
    pub state: ModelState,
    pub size_bytes: u64,
    pub path: PathBuf,
    pub license: String,
    pub source_url: String,
}

#[derive(Clone, Copy, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DownloadProgress {
    pub downloaded_bytes: u64,
    pub total_bytes: u64,
    pub percent: u8,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct PartialDownloadState {
    schema_version: u32,
    download_url: String,
    etag: String,
    expected_sha256: String,
    expected_size_bytes: u64,
}

const PARTIAL_DOWNLOAD_SCHEMA_VERSION: u32 = 1;

#[derive(Clone, Debug)]
pub struct ModelStore {
    root: PathBuf,
}

impl ModelStore {
    pub fn new(root: PathBuf) -> Self {
        Self { root }
    }

    pub fn model_path(&self, model: &ModelSpec) -> PathBuf {
        self.root
            .join(&model.id)
            .join(&model.version)
            .join(&model.filename)
    }

    pub fn status(&self, model: &ModelSpec) -> ModelStatus {
        let path = self.model_path(model);
        let state = match fs::metadata(&path) {
            Ok(_) if verify_file(&path, model).is_ok() => ModelState::Ready,
            Ok(_) => ModelState::Corrupt,
            Err(_) => ModelState::Missing,
        };
        ModelStatus {
            id: model.id.clone(),
            display_name: model.display_name.clone(),
            state,
            size_bytes: model.size_bytes,
            path,
            license: model.license.clone(),
            source_url: model.source_url.clone(),
        }
    }

    pub fn ensure_model<F>(
        &self,
        model: &ModelSpec,
        mut on_progress: F,
    ) -> Result<PathBuf, InferenceError>
    where
        F: FnMut(DownloadProgress),
    {
        model.validate()?;
        let destination = self.model_path(model);
        let parent = destination
            .parent()
            .ok_or_else(|| InferenceError::ModelContract("model path has no parent".to_owned()))?;
        fs::create_dir_all(parent).map_err(|source| InferenceError::Io {
            path: parent.to_path_buf(),
            source,
        })?;
        let _lock = acquire_download_lock(&download_lock_path(&destination))?;

        if destination.exists() {
            match verify_file(&destination, model) {
                Ok(()) => return Ok(destination),
                Err(error) => {
                    tracing::warn!(path = %destination.display(), %error, "removing invalid cached model");
                    fs::remove_file(&destination).map_err(|source| InferenceError::Io {
                        path: destination.clone(),
                        source,
                    })?;
                }
            }
        }

        let client = reqwest::blocking::Client::builder()
            .user_agent(concat!("bg-destroyer-9000/", env!("CARGO_PKG_VERSION")))
            .build()?;
        let partial_path = partial_download_path(&destination);
        let state_path = partial_download_state_path(&destination);
        let partial = load_partial_download(&partial_path, &state_path, model)?;
        if partial
            .as_ref()
            .is_some_and(|partial| partial.downloaded == model.size_bytes)
        {
            return publish_verified_partial(&partial_path, &state_path, &destination, model);
        }
        let mut downloaded = partial.as_ref().map_or(0, |partial| partial.downloaded);
        let mut request = client.get(&model.download_url);
        if let Some(partial) = &partial {
            request = request
                .header(reqwest::header::RANGE, format!("bytes={downloaded}-"))
                .header(reqwest::header::IF_RANGE, &partial.state.etag);
        }
        let mut response = request.send()?;
        let resumed = if let Some(partial) = &partial {
            response.status() == reqwest::StatusCode::PARTIAL_CONTENT
                && response_etag(&response)?.as_deref() == Some(partial.state.etag.as_str())
                && content_range_matches(&response, downloaded, model.size_bytes)?
                && partial_response_length_matches(&response, downloaded, model.size_bytes)
        } else {
            false
        };

        if partial.is_some() && !resumed {
            // A changed ETag, a server that ignored If-Range, or a malformed
            // range response is never appended. Start a clean, fully verified
            // request instead of accepting a mixed revision.
            discard_partial_download(&partial_path, &state_path)?;
            downloaded = 0;
            response = client.get(&model.download_url).send()?;
            if response.status() != reqwest::StatusCode::OK {
                return Err(InferenceError::DownloadProtocol(format!(
                    "expected full 200 response after refusing a partial download, got {}",
                    response.status()
                )));
            }
        } else if partial.is_none() && response.status() != reqwest::StatusCode::OK {
            return Err(InferenceError::DownloadProtocol(format!(
                "expected full 200 response for a new download, got {}",
                response.status()
            )));
        }

        let etag = response_etag(&response)?;
        if !resumed {
            validate_full_response_length(&response, model)?;
        }
        let mut partial_file = OpenOptions::new()
            .create(true)
            .write(true)
            .append(resumed)
            .truncate(!resumed)
            .open(&partial_path)
            .map_err(|source| InferenceError::Io {
                path: partial_path.clone(),
                source,
            })?;
        if let Some(etag) = etag {
            write_partial_download_state(
                &state_path,
                PartialDownloadState {
                    schema_version: PARTIAL_DOWNLOAD_SCHEMA_VERSION,
                    download_url: model.download_url.clone(),
                    etag,
                    expected_sha256: model.sha256.clone(),
                    expected_size_bytes: model.size_bytes,
                },
            )?;
        } else {
            // An ETag is mandatory for a future resume. Keep downloading this
            // response, but make any later retry start from zero.
            remove_file_if_exists(&state_path)?;
        }

        if downloaded > 0 {
            on_progress(download_progress(downloaded, model.size_bytes));
        }
        let mut buffer = vec![0_u8; 256 * 1024];

        loop {
            let count = response
                .read(&mut buffer)
                .map_err(|source| InferenceError::Io {
                    path: destination.clone(),
                    source,
                })?;
            if count == 0 {
                break;
            }
            let next_downloaded = downloaded.saturating_add(count as u64);
            if next_downloaded > model.size_bytes {
                return Err(InferenceError::Size {
                    expected: model.size_bytes,
                    actual: next_downloaded,
                });
            }
            std::io::Write::write_all(&mut partial_file, &buffer[..count]).map_err(|source| {
                InferenceError::Io {
                    path: partial_path.clone(),
                    source,
                }
            })?;
            downloaded = next_downloaded;
            on_progress(download_progress(downloaded, model.size_bytes));
        }

        if downloaded != model.size_bytes {
            return Err(InferenceError::Size {
                expected: model.size_bytes,
                actual: downloaded,
            });
        }
        partial_file
            .sync_all()
            .map_err(|source| InferenceError::Io {
                path: partial_path.clone(),
                source,
            })?;
        drop(partial_file);
        publish_verified_partial(&partial_path, &state_path, &destination, model)
    }
}

struct DownloadLock {
    file: File,
}

impl Drop for DownloadLock {
    fn drop(&mut self) {
        let _ = self.file.unlock();
    }
}

struct ResumablePartial {
    downloaded: u64,
    state: PartialDownloadState,
}

fn download_lock_path(destination: &Path) -> PathBuf {
    destination.with_file_name(format!(
        ".{}.download.lock",
        destination
            .file_name()
            .and_then(OsStr::to_str)
            .unwrap_or("model.onnx")
    ))
}

fn partial_download_path(destination: &Path) -> PathBuf {
    destination.with_file_name(format!(
        ".{}.part",
        destination
            .file_name()
            .and_then(OsStr::to_str)
            .unwrap_or("model.onnx")
    ))
}

fn partial_download_state_path(destination: &Path) -> PathBuf {
    destination.with_file_name(format!(
        ".{}.part.json",
        destination
            .file_name()
            .and_then(OsStr::to_str)
            .unwrap_or("model.onnx")
    ))
}

fn acquire_download_lock(path: &Path) -> Result<DownloadLock, InferenceError> {
    if let Ok(metadata) = fs::symlink_metadata(path)
        && !metadata.file_type().is_file()
    {
        return Err(InferenceError::ModelContract(format!(
            "model download lock must be a regular file: {}",
            path.display()
        )));
    }
    let file = OpenOptions::new()
        .create(true)
        .read(true)
        .write(true)
        .truncate(false)
        .open(path)
        .map_err(|source| InferenceError::Io {
            path: path.to_path_buf(),
            source,
        })?;
    file.lock().map_err(|source| InferenceError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    Ok(DownloadLock { file })
}

fn load_partial_download(
    partial_path: &Path,
    state_path: &Path,
    model: &ModelSpec,
) -> Result<Option<ResumablePartial>, InferenceError> {
    let metadata = match fs::symlink_metadata(partial_path) {
        Ok(metadata) if metadata.file_type().is_file() => metadata,
        Ok(_) => {
            discard_partial_download(partial_path, state_path)?;
            return Ok(None);
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            remove_file_if_exists(state_path)?;
            return Ok(None);
        }
        Err(source) => {
            return Err(InferenceError::Io {
                path: partial_path.to_path_buf(),
                source,
            });
        }
    };
    if metadata.len() == 0 || metadata.len() > model.size_bytes {
        discard_partial_download(partial_path, state_path)?;
        return Ok(None);
    }

    let state = match fs::read(state_path) {
        Ok(bytes) => serde_json::from_slice::<PartialDownloadState>(&bytes).ok(),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => None,
        Err(source) => {
            return Err(InferenceError::Io {
                path: state_path.to_path_buf(),
                source,
            });
        }
    };
    let Some(state) = state else {
        discard_partial_download(partial_path, state_path)?;
        return Ok(None);
    };
    if state.schema_version != PARTIAL_DOWNLOAD_SCHEMA_VERSION
        || state.download_url != model.download_url
        || state.expected_sha256 != model.sha256
        || state.expected_size_bytes != model.size_bytes
        || state.etag.is_empty()
        || state.etag.starts_with("W/")
    {
        discard_partial_download(partial_path, state_path)?;
        return Ok(None);
    }
    Ok(Some(ResumablePartial {
        downloaded: metadata.len(),
        state,
    }))
}

fn write_partial_download_state(
    state_path: &Path,
    state: PartialDownloadState,
) -> Result<(), InferenceError> {
    let parent = state_path.parent().ok_or_else(|| {
        InferenceError::ModelContract("partial download state has no parent".to_owned())
    })?;
    let bytes = serde_json::to_vec(&state)?;
    let mut temporary = NamedTempFile::new_in(parent).map_err(|source| InferenceError::Io {
        path: state_path.to_path_buf(),
        source,
    })?;
    std::io::Write::write_all(temporary.as_file_mut(), &bytes).map_err(|source| {
        InferenceError::Io {
            path: state_path.to_path_buf(),
            source,
        }
    })?;
    temporary
        .as_file_mut()
        .sync_all()
        .map_err(|source| InferenceError::Io {
            path: state_path.to_path_buf(),
            source,
        })?;
    temporary
        .persist(state_path)
        .map_err(|error| InferenceError::Io {
            path: state_path.to_path_buf(),
            source: error.error,
        })?;
    Ok(())
}

fn discard_partial_download(partial_path: &Path, state_path: &Path) -> Result<(), InferenceError> {
    remove_file_if_exists(partial_path)?;
    remove_file_if_exists(state_path)
}

fn publish_verified_partial(
    partial_path: &Path,
    state_path: &Path,
    destination: &Path,
    model: &ModelSpec,
) -> Result<PathBuf, InferenceError> {
    verify_file(partial_path, model)?;
    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .open(partial_path)
        .map_err(|source| InferenceError::Io {
            path: partial_path.to_path_buf(),
            source,
        })?;
    let temporary = NamedTempFile::from_parts(
        file,
        TempPath::try_from_path(partial_path).map_err(|source| InferenceError::Io {
            path: partial_path.to_path_buf(),
            source,
        })?,
    );
    temporary
        .persist_noclobber(destination)
        .map_err(|error| InferenceError::Io {
            path: destination.to_path_buf(),
            source: error.error,
        })?;
    remove_file_if_exists(state_path)?;
    Ok(destination.to_path_buf())
}

fn remove_file_if_exists(path: &Path) -> Result<(), InferenceError> {
    match fs::remove_file(path) {
        Ok(()) => Ok(()),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(source) => Err(InferenceError::Io {
            path: path.to_path_buf(),
            source,
        }),
    }
}

fn response_etag(response: &reqwest::blocking::Response) -> Result<Option<String>, InferenceError> {
    let Some(value) = response.headers().get(reqwest::header::ETAG) else {
        return Ok(None);
    };
    let value = value.to_str().map_err(|error| {
        InferenceError::DownloadProtocol(format!("response ETag is not valid ASCII: {error}"))
    })?;
    if value.is_empty() || value.starts_with("W/") {
        return Ok(None);
    }
    Ok(Some(value.to_owned()))
}

fn content_range_matches(
    response: &reqwest::blocking::Response,
    expected_start: u64,
    expected_total: u64,
) -> Result<bool, InferenceError> {
    let Some(value) = response.headers().get(reqwest::header::CONTENT_RANGE) else {
        return Ok(false);
    };
    let value = value.to_str().map_err(|error| {
        InferenceError::DownloadProtocol(format!("Content-Range is not valid ASCII: {error}"))
    })?;
    let Some(range) = value.strip_prefix("bytes ") else {
        return Ok(false);
    };
    let Some((range, total)) = range.split_once('/') else {
        return Ok(false);
    };
    let Some((start, end)) = range.split_once('-') else {
        return Ok(false);
    };
    let (Ok(start), Ok(end), Ok(total)) = (
        start.parse::<u64>(),
        end.parse::<u64>(),
        total.parse::<u64>(),
    ) else {
        return Ok(false);
    };
    Ok(start == expected_start && end >= start && total == expected_total && end < total)
}

fn partial_response_length_matches(
    response: &reqwest::blocking::Response,
    downloaded: u64,
    expected_total: u64,
) -> bool {
    response
        .content_length()
        .is_none_or(|length| length == expected_total.saturating_sub(downloaded))
}

fn validate_full_response_length(
    response: &reqwest::blocking::Response,
    model: &ModelSpec,
) -> Result<(), InferenceError> {
    if let Some(actual) = response.content_length()
        && actual != model.size_bytes
    {
        return Err(InferenceError::Size {
            expected: model.size_bytes,
            actual,
        });
    }
    Ok(())
}

fn download_progress(downloaded_bytes: u64, total_bytes: u64) -> DownloadProgress {
    DownloadProgress {
        downloaded_bytes,
        total_bytes,
        percent: downloaded_bytes
            .saturating_mul(100)
            .checked_div(total_bytes)
            .unwrap_or(0)
            .min(100) as u8,
    }
}

fn verify_file(path: &Path, model: &ModelSpec) -> Result<(), InferenceError> {
    model.validate()?;
    let metadata = path
        .symlink_metadata()
        .map_err(|source| InferenceError::Io {
            path: path.to_path_buf(),
            source,
        })?;
    if !metadata.file_type().is_file() {
        return Err(InferenceError::ModelContract(format!(
            "model artifact must be a regular file: {}",
            path.display()
        )));
    }
    if metadata.len() != model.size_bytes {
        return Err(InferenceError::Size {
            expected: model.size_bytes,
            actual: metadata.len(),
        });
    }
    let mut file = File::open(path).map_err(|source| InferenceError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    let mut hasher = Sha256::new();
    std::io::copy(&mut file, &mut hasher).map_err(|source| InferenceError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    let actual = format!("{:x}", hasher.finalize());
    if actual.eq_ignore_ascii_case(&model.sha256) {
        Ok(())
    } else {
        Err(InferenceError::Checksum {
            expected: model.sha256.clone(),
            actual,
        })
    }
}

pub struct OnnxBackgroundRemover {
    session: Mutex<Session>,
    model: ModelSpec,
}

/// The normalized model output before removal strength, output resizing, byte
/// quantization, or multiplication by the oriented source alpha.
///
/// This is intentionally a read-only view of production inference. Numerical
/// parity tooling can observe it without reimplementing preprocessing or ONNX
/// execution outside this crate.
#[derive(Clone, Debug, PartialEq)]
pub struct ModelAlphaPlane {
    width: u32,
    height: u32,
    values: Vec<f32>,
}

impl ModelAlphaPlane {
    pub fn dimensions(&self) -> (u32, u32) {
        (self.width, self.height)
    }

    pub fn values(&self) -> &[f32] {
        &self.values
    }
}

/// Final, oriented output alpha represented exactly as production will encode
/// it. Values have already been bounded by the input image's source alpha.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct AlphaPlane {
    width: u32,
    height: u32,
    values: Vec<u8>,
}

impl AlphaPlane {
    pub fn dimensions(&self) -> (u32, u32) {
        (self.width, self.height)
    }

    pub fn values(&self) -> &[u8] {
        &self.values
    }

    pub fn into_values(self) -> Vec<u8> {
        self.values
    }
}

/// A production background-removal result before final RGBA assembly.
///
/// Qualification exporters observe [`Self::alpha`] while the desktop consumes
/// [`Self::into_rgba`], so both paths are guaranteed to use identical alpha.
#[derive(Clone, Debug)]
pub struct BackgroundPrediction {
    source: RgbaImage,
    alpha: AlphaPlane,
    /// Strength-independent source-bounded alpha used only while resampling
    /// RGB that has had the estimated graphics background unmixed.
    rgb_resample_alpha: Option<AlphaPlane>,
    /// Untouched oriented source retained only when a later blurred-source
    /// composite needs it and the render source RGB was cleaned in place.
    original_source: Option<RgbaImage>,
}

/// Boundaries inside production background removal. The pipeline maps these to
/// its serializable job-stage contract; this crate deliberately remains free of
/// desktop and Tauri dependencies.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum InferenceStage {
    Decoding,
    Preprocessing,
    Inference,
    Postprocessing,
}

impl BackgroundPrediction {
    pub fn dimensions(&self) -> (u32, u32) {
        self.alpha.dimensions()
    }

    pub fn alpha(&self) -> &AlphaPlane {
        &self.alpha
    }

    pub fn into_alpha(self) -> AlphaPlane {
        self.alpha
    }

    /// Splits the production result into its oriented source pixels (including
    /// original alpha) and the source-bounded removal alpha. Downstream resize
    /// stages use this to keep RGB independent of removal strength.
    pub fn into_parts(self) -> (RgbaImage, AlphaPlane) {
        (self.source, self.alpha)
    }

    /// Splits every production payload needed by alpha-safe resize and an
    /// optional blurred-source composite. AI and legacy Graphics predictions
    /// return `None` for both optional values.
    pub fn into_parts_with_original(
        self,
    ) -> (RgbaImage, AlphaPlane, Option<AlphaPlane>, Option<RgbaImage>) {
        (
            self.source,
            self.alpha,
            self.rgb_resample_alpha,
            self.original_source,
        )
    }

    pub fn into_rgba(mut self) -> RgbaImage {
        debug_assert_eq!(self.source.dimensions(), self.alpha.dimensions());
        debug_assert_eq!(self.source.pixels().len(), self.alpha.values.len());
        for (pixel, alpha) in self.source.pixels_mut().zip(self.alpha.values) {
            pixel[3] = alpha;
        }
        self.source
    }
}

impl OnnxBackgroundRemover {
    pub fn load(model_path: &Path, model: ModelSpec) -> Result<Self, InferenceError> {
        Self::load_with_intra_threads(model_path, model, production_cpu_intra_threads())
    }

    pub fn load_with_intra_threads(
        model_path: &Path,
        model: ModelSpec,
        threads: usize,
    ) -> Result<Self, InferenceError> {
        verify_file(model_path, &model)?;
        if threads == 0 || threads > 8 {
            return Err(InferenceError::ModelContract(
                "intra-op thread count must be between 1 and 8".to_owned(),
            ));
        }
        let environment = Environment::current()?;
        let cpu_devices = environment
            .devices()
            .filter(|device| {
                device.ep().ok() == Some(CPU_EXECUTION_PROVIDER)
                    && device.hardware_device().ty() == DeviceType::CPU
            })
            .collect::<Vec<_>>();
        if cpu_devices.len() != 1 {
            return Err(InferenceError::RuntimeIdentity(format!(
                "expected exactly one {CPU_EXECUTION_PROVIDER} CPU device, found {}",
                cpu_devices.len()
            )));
        }
        let provider_options = [(
            format!("{CPU_EXECUTION_PROVIDER}.use_arena"),
            "1".to_owned(),
        )];
        let session = Session::builder()?
            .with_no_environment_execution_providers()
            .map_err(|error| InferenceError::Ort(error.into()))?
            .with_devices(cpu_devices, Some(&provider_options))
            .map_err(|error| InferenceError::Ort(error.into()))?
            .with_optimization_level(GraphOptimizationLevel::Level3)
            .map_err(|error| InferenceError::Ort(error.into()))?
            .with_intra_threads(threads)
            .map_err(|error| InferenceError::Ort(error.into()))?
            .commit_from_file(model_path)?;
        validate_session_contract(&session, &model)?;
        Ok(Self {
            session: Mutex::new(session),
            model,
        })
    }

    pub fn remove_background(&self, input_path: &Path) -> Result<RgbaImage, InferenceError> {
        self.remove_background_with_strength(input_path, 50)
    }

    pub fn remove_background_with_strength(
        &self,
        input_path: &Path,
        strength: u8,
    ) -> Result<RgbaImage, InferenceError> {
        Ok(self
            .predict_background_with_strength(input_path, strength)?
            .into_rgba())
    }

    /// Run the production decode, preprocessing, and ONNX stages and expose the
    /// normalized native-resolution tensor used by subsequent postprocessing.
    pub fn predict_model_alpha(
        &self,
        input_path: &Path,
    ) -> Result<ModelAlphaPlane, InferenceError> {
        let image = decode_image(input_path)?;
        self.infer_model_alpha(&image)
    }

    /// Run the complete production pipeline and retain its exact final alpha for
    /// a qualification exporter or final RGBA assembly.
    pub fn predict_background_with_strength(
        &self,
        input_path: &Path,
        strength: u8,
    ) -> Result<BackgroundPrediction, InferenceError> {
        self.predict_background_with_progress(input_path, strength, |_| {})
    }

    /// Runs the same production path as [`Self::predict_background_with_strength`]
    /// while reporting only stage boundaries. The callback never changes image
    /// pixels, inference options, or source-alpha handling.
    pub fn predict_background_with_progress(
        &self,
        input_path: &Path,
        strength: u8,
        mut on_stage: impl FnMut(InferenceStage),
    ) -> Result<BackgroundPrediction, InferenceError> {
        self.predict_background_with_progress_and_cancellation(
            input_path,
            strength,
            None,
            &mut on_stage,
        )
    }

    /// Runs the production path with an optional one-shot cancellation token.
    /// A cancellation observed before or during ONNX Runtime execution produces
    /// [`InferenceError::Cancelled`] and never returns a partial prediction.
    pub fn predict_background_with_progress_and_cancellation(
        &self,
        input_path: &Path,
        strength: u8,
        cancellation: Option<&InferenceCancellation>,
        on_stage: &mut dyn FnMut(InferenceStage),
    ) -> Result<BackgroundPrediction, InferenceError> {
        ensure_not_cancelled(cancellation)?;
        on_stage(InferenceStage::Decoding);
        let image = decode_image(input_path)?;
        ensure_not_cancelled(cancellation)?;
        let (original_width, original_height) = image.dimensions();
        let model_alpha = self.infer_model_alpha_with_progress(&image, cancellation, on_stage)?;
        ensure_not_cancelled(cancellation)?;
        on_stage(InferenceStage::Postprocessing);
        let normalized = adjust_mask_strength(model_alpha.values(), strength);
        let (mask_width, mask_height) = model_alpha.dimensions();
        let alpha = if self.model.output.resize == MaskResize::QuantizeU8Lanczos3 {
            let source =
                image::GrayImage::from_raw(mask_width, mask_height, quantize_mask(&normalized))
                    .ok_or_else(|| {
                        InferenceError::InvalidOutput(
                            "could not construct source alpha image".to_owned(),
                        )
                    })?;
            image::imageops::resize(
                &source,
                original_width,
                original_height,
                FilterType::Lanczos3,
            )
            .into_raw()
        } else {
            let resized = resize_mask_bilinear(
                &normalized,
                mask_width as usize,
                mask_height as usize,
                original_width as usize,
                original_height as usize,
            );
            quantize_mask(&resized)
        };
        let source = image.to_rgba8();
        let alpha = source_bounded_alpha(&source, &alpha)?;
        ensure_not_cancelled(cancellation)?;
        Ok(BackgroundPrediction {
            source,
            alpha,
            rgb_resample_alpha: None,
            original_source: None,
        })
    }

    fn infer_model_alpha(&self, image: &DynamicImage) -> Result<ModelAlphaPlane, InferenceError> {
        self.infer_model_alpha_with_progress(image, None, &mut |_| {})
    }

    fn infer_model_alpha_with_progress(
        &self,
        image: &DynamicImage,
        cancellation: Option<&InferenceCancellation>,
        on_stage: &mut dyn FnMut(InferenceStage),
    ) -> Result<ModelAlphaPlane, InferenceError> {
        ensure_not_cancelled(cancellation)?;
        on_stage(InferenceStage::Preprocessing);
        let tensor_data = preprocess(image, &self.model.input);
        let shape = self.model.input.shape;
        let tensor = Tensor::from_array((shape, tensor_data))?;
        ensure_not_cancelled(cancellation)?;
        let mut session = self
            .session
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        on_stage(InferenceStage::Inference);
        let active_run = cancellation
            .map(InferenceCancellation::begin_run)
            .transpose()?;
        let outputs = match active_run.as_ref() {
            Some(active_run) => {
                session.run_with_options(ort::inputs![tensor], active_run.run_options())
            }
            None => session.run(ort::inputs![tensor]),
        };
        // Prefer the explicit user action over ORT's provider-specific error
        // text. This also handles a stop arriving just as ORT finishes.
        ensure_not_cancelled(cancellation)?;
        let outputs = outputs?;
        if self.model.output.index >= outputs.len() {
            return Err(InferenceError::InvalidOutput(format!(
                "requested output {}, but model returned {}",
                self.model.output.index,
                outputs.len()
            )));
        }
        let output = &outputs[self.model.output.index];
        let (shape, values) = output.try_extract_tensor::<f32>()?;
        if shape.len() < 2 {
            return Err(InferenceError::InvalidOutput(format!(
                "expected at least 2 output dimensions, got {shape:?}"
            )));
        }
        let mask_height = shape[shape.len() - 2] as usize;
        let mask_width = shape[shape.len() - 1] as usize;
        let mask_len = mask_width.saturating_mul(mask_height);
        if mask_len == 0 || values.len() < mask_len {
            return Err(InferenceError::InvalidOutput(format!(
                "shape {shape:?} is incompatible with {} values",
                values.len()
            )));
        }
        let actual_shape = shape
            .iter()
            .map(|dimension| usize::try_from(*dimension).ok())
            .collect::<Option<Vec<_>>>();
        if actual_shape.as_deref() != Some(self.model.output.shape.as_slice())
            || values.len() != mask_len
        {
            return Err(InferenceError::InvalidOutput(format!(
                "model output shape {shape:?} with {} values differs from declared {:?}",
                values.len(),
                self.model.output.shape
            )));
        }
        let normalized = normalize_mask(&values[..mask_len], self.model.output.postprocess);
        if normalized.iter().any(|value| !value.is_finite()) {
            return Err(InferenceError::InvalidOutput(
                "model returned a non-finite mask value".to_owned(),
            ));
        }
        Ok(ModelAlphaPlane {
            width: mask_width as u32,
            height: mask_height as u32,
            values: normalized,
        })
    }
}

fn validate_session_contract(session: &Session, model: &ModelSpec) -> Result<(), InferenceError> {
    if session.inputs().len() != 1 {
        return Err(InferenceError::ModelContract(format!(
            "model {} declares one input but graph exposes {}",
            model.id,
            session.inputs().len()
        )));
    }
    validate_tensor_outlet(
        &model.id,
        "input",
        &model.input.name,
        model.input.shape,
        session.inputs()[0].name(),
        session.inputs()[0].dtype(),
    )?;
    let output = session.outputs().get(model.output.index).ok_or_else(|| {
        InferenceError::ModelContract(format!(
            "model {} requests output {} but graph exposes {} outputs",
            model.id,
            model.output.index,
            session.outputs().len()
        ))
    })?;
    validate_tensor_outlet(
        &model.id,
        "output",
        &model.output.name,
        model.output.shape,
        output.name(),
        output.dtype(),
    )
}

fn validate_tensor_outlet(
    model_id: &str,
    label: &str,
    expected_name: &str,
    expected_shape: [usize; 4],
    actual_name: &str,
    actual_type: &ValueType,
) -> Result<(), InferenceError> {
    if actual_name != expected_name {
        return Err(InferenceError::ModelContract(format!(
            "model {model_id} {label} name is {actual_name:?}, expected {expected_name:?}"
        )));
    }
    let ValueType::Tensor { ty, shape, .. } = actual_type else {
        return Err(InferenceError::ModelContract(format!(
            "model {model_id} {label} must be a tensor, got {actual_type}"
        )));
    };
    if *ty != TensorElementType::Float32 {
        return Err(InferenceError::ModelContract(format!(
            "model {model_id} {label} must be float32, got {ty}"
        )));
    }
    let expected_shape = expected_shape.map(|dimension| dimension as i64);
    if shape.as_ref() != expected_shape {
        return Err(InferenceError::ModelContract(format!(
            "model {model_id} {label} shape is {shape}, expected {expected_shape:?}"
        )));
    }
    Ok(())
}

/// A model-free remover for logos, lettering, and other graphics drawn over a
/// mostly smooth background. It fits a robust cubic RGB surface to border samples,
/// falls back to four-corner bilinear interpolation when the fit is ill-conditioned,
/// then converts color distance into a feathered alpha mask.
#[derive(Clone, Copy, Debug, Default)]
pub struct GraphicsBackgroundRemover;

/// Execution-only Graphics & Text controls mapped from the versioned pipeline
/// by the non-Tauri production executor.
#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub struct GraphicsRemovalOptions {
    pub preserve_enclosed_details: bool,
    pub matte_refinement: GraphicsMatteRefinement,
    pub preserve_original_source: bool,
}

/// Versioned execution behavior supplied by the typed pipeline adapter.
/// Keeping every version executable prevents saved terminal/history snapshots
/// from silently acquiring the cleanup semantics of newer jobs.
#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub enum GraphicsMatteRefinement {
    #[default]
    LegacyDistance,
    BackgroundUnmixV1,
    BackgroundUnmixV2,
    BackgroundUnmixV3,
}

impl GraphicsBackgroundRemover {
    pub fn predict_background_with_strength(
        &self,
        input_path: &Path,
        strength: u8,
    ) -> Result<BackgroundPrediction, InferenceError> {
        self.predict_background_with_policy(input_path, strength, false)
    }

    /// Runs Graphics & Text with an explicit background-connectivity policy.
    /// `preserve_enclosed_details` keeps background-colored regions that cannot
    /// reach the outer image frame without crossing fully retained artwork.
    pub fn predict_background_with_policy(
        &self,
        input_path: &Path,
        strength: u8,
        preserve_enclosed_details: bool,
    ) -> Result<BackgroundPrediction, InferenceError> {
        self.predict_background_with_progress_and_cancellation(
            input_path,
            strength,
            preserve_enclosed_details,
            None,
            &mut |_| {},
        )
    }

    /// Runs the exact graphics method while exposing measured decode and mask
    /// boundaries to a non-UI caller.
    pub fn predict_background_with_progress(
        &self,
        input_path: &Path,
        strength: u8,
        mut on_stage: impl FnMut(InferenceStage),
    ) -> Result<BackgroundPrediction, InferenceError> {
        self.predict_background_with_progress_and_cancellation(
            input_path,
            strength,
            false,
            None,
            &mut on_stage,
        )
    }

    /// Runs the model-free graphics method with the same batch cancellation
    /// boundary used by model-backed removal.
    pub fn predict_background_with_progress_and_cancellation(
        &self,
        input_path: &Path,
        strength: u8,
        preserve_enclosed_details: bool,
        cancellation: Option<&InferenceCancellation>,
        on_stage: &mut dyn FnMut(InferenceStage),
    ) -> Result<BackgroundPrediction, InferenceError> {
        self.predict_background_with_options(
            input_path,
            strength,
            GraphicsRemovalOptions {
                preserve_enclosed_details,
                ..GraphicsRemovalOptions::default()
            },
            cancellation,
            on_stage,
        )
    }

    /// Runs the versioned Graphics & Text implementation selected by the
    /// pipeline adapter. Background unmix may clean removable RGB in place;
    /// the untouched source is cloned only when a blurred-source composite
    /// explicitly requires it.
    pub fn predict_background_with_options(
        &self,
        input_path: &Path,
        strength: u8,
        options: GraphicsRemovalOptions,
        cancellation: Option<&InferenceCancellation>,
        on_stage: &mut dyn FnMut(InferenceStage),
    ) -> Result<BackgroundPrediction, InferenceError> {
        ensure_not_cancelled(cancellation)?;
        on_stage(InferenceStage::Decoding);
        let image = decode_image(input_path)?;
        ensure_not_cancelled(cancellation)?;
        on_stage(InferenceStage::Postprocessing);
        let mut source = image.to_rgba8();
        let original_source = (options.matte_refinement != GraphicsMatteRefinement::LegacyDistance
            && options.preserve_original_source)
            .then(|| source.clone());
        let (alpha, rgb_resample_alpha) = match options.matte_refinement {
            GraphicsMatteRefinement::LegacyDistance => (
                graphics_background_alpha(
                    &source,
                    strength,
                    options.preserve_enclosed_details,
                    cancellation,
                )?,
                None,
            ),
            GraphicsMatteRefinement::BackgroundUnmixV1 => {
                let matte = graphics_background_unmix(
                    &mut source,
                    strength,
                    options.preserve_enclosed_details,
                    cancellation,
                )?;
                (matte.alpha, Some(matte.rgb_resample_alpha))
            }
            GraphicsMatteRefinement::BackgroundUnmixV2 => {
                let matte = graphics_background_unmix_v2(
                    &mut source,
                    strength,
                    options.preserve_enclosed_details,
                    cancellation,
                )?;
                (matte.alpha, Some(matte.rgb_resample_alpha))
            }
            GraphicsMatteRefinement::BackgroundUnmixV3 => {
                let matte = graphics_background_unmix_v3(
                    &mut source,
                    strength,
                    options.preserve_enclosed_details,
                    cancellation,
                )?;
                (matte.alpha, Some(matte.rgb_resample_alpha))
            }
        };
        ensure_not_cancelled(cancellation)?;
        Ok(BackgroundPrediction {
            source,
            alpha,
            rgb_resample_alpha,
            original_source,
        })
    }

    pub fn remove_background(
        &self,
        input_path: &Path,
        strength: u8,
    ) -> Result<RgbaImage, InferenceError> {
        Ok(self
            .predict_background_with_strength(input_path, strength)?
            .into_rgba())
    }

    pub fn remove_background_with_policy(
        &self,
        input_path: &Path,
        strength: u8,
        preserve_enclosed_details: bool,
    ) -> Result<RgbaImage, InferenceError> {
        Ok(self
            .predict_background_with_policy(input_path, strength, preserve_enclosed_details)?
            .into_rgba())
    }
}

fn preprocess(image: &DynamicImage, spec: &InputSpec) -> Vec<f32> {
    let width = spec.shape[3] as u32;
    let height = spec.shape[2] as u32;
    let filter = match spec.resize {
        InputResize::Lanczos3U8 => FilterType::Lanczos3,
        InputResize::BilinearU8 => FilterType::Triangle,
    };
    let rgb_source = image.to_rgb8();
    let rgb = image::imageops::resize(&rgb_source, width, height, filter);
    let scale = if spec.scale == PixelScale::MaxPixel {
        f32::from(
            rgb.pixels()
                .flat_map(|pixel| pixel.0)
                .max()
                .unwrap_or(1)
                .max(1),
        )
    } else {
        255.0
    };
    let plane = width as usize * height as usize;
    let mut tensor = vec![0.0_f32; plane * 3];
    for (index, pixel) in rgb.pixels().enumerate() {
        for channel in 0..3 {
            let normalized =
                (f32::from(pixel[channel]) / scale - spec.mean[channel]) / spec.std[channel];
            tensor[channel * plane + index] = normalized;
        }
    }
    tensor
}

fn normalize_mask(values: &[f32], method: MaskPostprocess) -> Vec<f32> {
    let (minimum, maximum) = if method == MaskPostprocess::Minmax {
        values.iter().fold(
            (f32::INFINITY, f32::NEG_INFINITY),
            |(minimum, maximum), value| (minimum.min(*value), maximum.max(*value)),
        )
    } else {
        (0.0, 1.0)
    };
    let span = (maximum - minimum).max(f32::EPSILON);
    values
        .iter()
        .map(|value| {
            let normalized = if method == MaskPostprocess::Sigmoid {
                1.0 / (1.0 + (-value).exp())
            } else if method == MaskPostprocess::Minmax {
                (value - minimum) / span
            } else {
                *value
            };
            normalized.clamp(0.0, 1.0)
        })
        .collect()
}

fn adjust_mask_strength(values: &[f32], strength: u8) -> Vec<f32> {
    let strength = strength.min(100);
    if strength == 50 {
        return values.to_vec();
    }
    let odds_multiplier = 9.0_f32.powf((50.0 - f32::from(strength)) / 50.0);
    values
        .iter()
        .map(|value| {
            let value = value.clamp(0.0, 1.0);
            if value == 0.0 || value == 1.0 {
                value
            } else {
                odds_multiplier * value / (1.0 - value + odds_multiplier * value)
            }
        })
        .collect()
}

fn graphics_background_alpha(
    source: &RgbaImage,
    strength: u8,
    preserve_enclosed_details: bool,
    cancellation: Option<&InferenceCancellation>,
) -> Result<AlphaPlane, InferenceError> {
    if source.width() == 0 || source.height() == 0 {
        return Ok(AlphaPlane {
            width: source.width(),
            height: source.height(),
            values: Vec::new(),
        });
    }
    let surface = BackgroundSurface::estimate(source);
    let width_scale = source.width().saturating_sub(1).max(1) as f32;
    let height_scale = source.height().saturating_sub(1).max(1) as f32;
    let outer = 6.0 + 0.78 * f32::from(strength.min(100));
    let inner = outer * 0.52;
    let pixel_count = usize::try_from(u64::from(source.width()) * u64::from(source.height()))
        .map_err(|_| {
            InferenceError::GraphicsResourceLimit(
                "pixel count cannot be represented on this target".to_owned(),
            )
        })?;
    let mut values = Vec::new();
    values.try_reserve_exact(pixel_count).map_err(|_| {
        InferenceError::GraphicsResourceLimit(format!(
            "could not reserve {pixel_count} bytes for the alpha plane"
        ))
    })?;

    for y in 0..source.height() {
        let vertical = y as f32 / height_scale;
        for x in 0..source.width() {
            let horizontal = x as f32 / width_scale;
            let expected = surface.color_at(horizontal, vertical);
            let actual = source.get_pixel(x, y).0;
            let red = f32::from(actual[0]) - expected[0];
            let green = f32::from(actual[1]) - expected[1];
            let blue = f32::from(actual[2]) - expected[2];
            let distance =
                (0.2126 * red * red + 0.7152 * green * green + 0.0722 * blue * blue).sqrt();
            let linear = ((distance - inner) / (outer - inner)).clamp(0.0, 1.0);
            let foreground = linear * linear * (3.0 - 2.0 * linear);
            values.push(((f32::from(actual[3]) * foreground).round()).clamp(0.0, 255.0) as u8);
        }
    }

    if preserve_enclosed_details {
        preserve_enclosed_graphics_details(source, &mut values, cancellation)?;
    }
    Ok(AlphaPlane {
        width: source.width(),
        height: source.height(),
        values,
    })
}

struct GraphicsUnmixMatte {
    alpha: AlphaPlane,
    rgb_resample_alpha: AlphaPlane,
}

fn graphics_background_unmix(
    source: &mut RgbaImage,
    strength: u8,
    preserve_enclosed_details: bool,
    cancellation: Option<&InferenceCancellation>,
) -> Result<GraphicsUnmixMatte, InferenceError> {
    graphics_background_unmix_impl(
        source,
        strength,
        preserve_enclosed_details,
        GraphicsUnmixVersion::V1,
        cancellation,
    )
}

fn graphics_background_unmix_v2(
    source: &mut RgbaImage,
    strength: u8,
    preserve_enclosed_details: bool,
    cancellation: Option<&InferenceCancellation>,
) -> Result<GraphicsUnmixMatte, InferenceError> {
    graphics_background_unmix_impl(
        source,
        strength,
        preserve_enclosed_details,
        GraphicsUnmixVersion::V2,
        cancellation,
    )
}

fn graphics_background_unmix_v3(
    source: &mut RgbaImage,
    strength: u8,
    preserve_enclosed_details: bool,
    cancellation: Option<&InferenceCancellation>,
) -> Result<GraphicsUnmixMatte, InferenceError> {
    graphics_background_unmix_impl(
        source,
        strength,
        preserve_enclosed_details,
        GraphicsUnmixVersion::V3,
        cancellation,
    )
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum GraphicsUnmixVersion {
    V1,
    V2,
    V3,
}

fn graphics_background_unmix_impl(
    source: &mut RgbaImage,
    strength: u8,
    preserve_enclosed_details: bool,
    version: GraphicsUnmixVersion,
    cancellation: Option<&InferenceCancellation>,
) -> Result<GraphicsUnmixMatte, InferenceError> {
    if source.width() == 0 || source.height() == 0 {
        let empty = AlphaPlane {
            width: source.width(),
            height: source.height(),
            values: Vec::new(),
        };
        return Ok(GraphicsUnmixMatte {
            alpha: empty.clone(),
            rgb_resample_alpha: empty,
        });
    }
    let surface = BackgroundSurface::estimate(source);
    let width_scale = source.width().saturating_sub(1).max(1) as f32;
    let height_scale = source.height().saturating_sub(1).max(1) as f32;
    let outer = 6.0 + 0.78 * f32::from(strength.min(100));
    let inner = outer * 0.52;
    let pixel_count = usize::try_from(u64::from(source.width()) * u64::from(source.height()))
        .map_err(|_| {
            InferenceError::GraphicsResourceLimit(
                "pixel count cannot be represented on this target".to_owned(),
            )
        })?;
    let mut values = Vec::new();
    values.try_reserve_exact(pixel_count).map_err(|_| {
        InferenceError::GraphicsResourceLimit(format!(
            "could not reserve {pixel_count} bytes for the clean graphics alpha plane"
        ))
    })?;
    let mut rgb_resample_values = Vec::new();
    rgb_resample_values
        .try_reserve_exact(pixel_count)
        .map_err(|_| {
            InferenceError::GraphicsResourceLimit(format!(
                "could not reserve {pixel_count} bytes for the graphics RGB-resampling alpha plane"
            ))
        })?;

    for y in 0..source.height() {
        let vertical = y as f32 / height_scale;
        for x in 0..source.width() {
            let horizontal = x as f32 / width_scale;
            let expected = surface.unmix_color_at(horizontal, vertical);
            let actual = source.get_pixel(x, y).0;
            let matte = background_unmix_matte(actual, expected);
            let distance = weighted_rgb_distance(actual, expected);
            let linear = ((distance - inner) / (outer - inner)).clamp(0.0, 1.0);
            let gate = linear * linear * (3.0 - 2.0 * linear);
            values.push(
                (f32::from(actual[3]) * matte * gate)
                    .round()
                    .clamp(0.0, 255.0) as u8,
            );
            rgb_resample_values
                .push((f32::from(actual[3]) * matte).round().clamp(0.0, 255.0) as u8);
        }
    }

    restore_supported_graphics_antialias(
        source,
        surface,
        width_scale,
        height_scale,
        &rgb_resample_values,
        &mut values,
        cancellation,
    )?;

    let solid_foreground = (version != GraphicsUnmixVersion::V1)
        .then(|| {
            detect_graphics_endpoint_foreground(
                source,
                surface,
                width_scale,
                height_scale,
                &rgb_resample_values,
            )
        })
        .flatten();
    let v3_cleanup = version == GraphicsUnmixVersion::V3 && solid_foreground.is_some();

    let mut reachable = if preserve_enclosed_details {
        Some(if v3_cleanup {
            graphics_background_side_reachable(source, &rgb_resample_values, cancellation)?
        } else {
            graphics_background_reachable(source, &rgb_resample_values, cancellation)?
        })
    } else {
        None
    };

    if version == GraphicsUnmixVersion::V2 {
        if let Some(reachable) = &mut reachable {
            refine_enclosed_graphics_regions_v2(
                source,
                surface,
                width_scale,
                height_scale,
                &mut values,
                &mut rgb_resample_values,
                reachable,
                solid_foreground,
                cancellation,
            )?;
        }
        harden_graphics_foreground_v2(
            source,
            &mut values,
            &mut rgb_resample_values,
            reachable.as_deref(),
        )?;
    } else if v3_cleanup {
        if let Some(reachable) = &mut reachable {
            let solid_foreground = solid_foreground.ok_or_else(|| {
                InferenceError::InvalidOutput(
                    "graphics V3 cleanup requires a detected monochrome endpoint".to_owned(),
                )
            })?;
            refine_enclosed_graphics_regions_v3(
                source,
                surface,
                width_scale,
                height_scale,
                &mut values,
                &mut rgb_resample_values,
                reachable,
                solid_foreground,
                cancellation,
            )?;
            harden_graphics_foreground_v3(
                source,
                &mut values,
                &mut rgb_resample_values,
                reachable,
            )?;
        }
    } else if let Some(reachable) = &reachable {
        let source_bytes = source.as_raw();
        for index in 0..pixel_count {
            if reachable[index] == 0 {
                values[index] = source_bytes[index * 4 + 3];
                rgb_resample_values[index] = source_bytes[index * 4 + 3];
            }
        }
    }

    // V1 mutates only removable visible antialias pixels. V2 additionally
    // normalizes the newly hardened foreground side. V3 uses the same endpoint
    // cleanup only for strictly detected monochrome marks, while protected
    // components and their opaque antialias ring were finalized above.
    for y in 0..source.height() {
        let vertical = y as f32 / height_scale;
        for x in 0..source.width() {
            let index = y as usize * source.width() as usize + x as usize;
            if let Some(reachable) = &reachable {
                if version == GraphicsUnmixVersion::V2 {
                    if matches!(
                        reachable[index],
                        GRAPHICS_COMPONENT_PRESERVED | GRAPHICS_COMPONENT_FILLED
                    ) {
                        continue;
                    }
                } else if v3_cleanup {
                    if matches!(
                        reachable[index],
                        GRAPHICS_COMPONENT_PRESERVED
                            | GRAPHICS_COMPONENT_FILLED
                            | GRAPHICS_COMPONENT_PRESERVED_EDGE
                    ) {
                        continue;
                    }
                } else if reachable[index] == 0 {
                    continue;
                }
            }
            let horizontal = x as f32 / width_scale;
            let expected = surface.unmix_color_at(horizontal, vertical);
            let pixel = source.get_pixel_mut(x, y);
            if pixel.0[3] == 0 || rgb_resample_values[index] == 0 {
                continue;
            }
            let matte = background_unmix_matte(pixel.0, expected);
            if matte <= 0.0 {
                continue;
            }
            if version == GraphicsUnmixVersion::V2 || v3_cleanup {
                let clean =
                    reconstructed_graphics_foreground(pixel.0, expected, matte, solid_foreground);
                pixel.0[..3].copy_from_slice(&clean);
            } else if matte < 1.0 {
                for (channel, background) in expected.iter().enumerate() {
                    pixel.0[channel] =
                        unmix_foreground_channel(pixel.0[channel], *background, matte);
                }
            }
        }
    }

    if version == GraphicsUnmixVersion::V2
        && let Some(reachable) = &mut reachable
    {
        harden_enclosed_graphics_transparency_v2(
            source,
            &mut values,
            &mut rgb_resample_values,
            reachable,
            cancellation,
        )?;
    } else if v3_cleanup && let Some(reachable) = &mut reachable {
        harden_enclosed_graphics_transparency_v3(
            source,
            &mut values,
            &mut rgb_resample_values,
            reachable,
            cancellation,
        )?;
    }

    Ok(GraphicsUnmixMatte {
        alpha: AlphaPlane {
            width: source.width(),
            height: source.height(),
            values,
        },
        rgb_resample_alpha: AlphaPlane {
            width: source.width(),
            height: source.height(),
            values: rgb_resample_values,
        },
    })
}

const GRAPHICS_EXTERIOR_REACHABLE: u8 = 1;
const GRAPHICS_COMPONENT_PENDING: u8 = 2;
const GRAPHICS_COMPONENT_PRESERVED: u8 = 3;
const GRAPHICS_COMPONENT_FILLED: u8 = 4;
const GRAPHICS_COMPONENT_PRESERVED_EDGE: u8 = 5;
const GRAPHICS_EXTERIOR_EDGE: u8 = 6;

/// Classifies enclosed background-side components for V2. Meaningful regions
/// such as letter counters or an icon's interior are flattened to the fitted
/// background and kept opaque. Tiny enclosed islands are raster pinholes: they
/// are filled from the surrounding reconstructed foreground instead of
/// becoming white/transparent dots inside otherwise solid strokes.
#[allow(clippy::too_many_arguments)]
fn refine_enclosed_graphics_regions_v2(
    source: &mut RgbaImage,
    surface: BackgroundSurface,
    width_scale: f32,
    height_scale: f32,
    final_alpha: &mut [u8],
    rgb_resample_alpha: &mut [u8],
    reachable: &mut [u8],
    solid_foreground: Option<[u8; 3]>,
    cancellation: Option<&InferenceCancellation>,
) -> Result<(), InferenceError> {
    let width = source.width() as usize;
    let height = source.height() as usize;
    let pixel_count = width.saturating_mul(height);
    if final_alpha.len() != pixel_count
        || rgb_resample_alpha.len() != pixel_count
        || reachable.len() != pixel_count
    {
        return Err(InferenceError::InvalidOutput(
            "graphics V2 refinement planes do not match the decoded source".to_owned(),
        ));
    }
    let max_frontier_entries =
        (MAX_GRAPHICS_CONNECTIVITY_SCRATCH_BYTES - pixel_count) / std::mem::size_of::<u32>();
    let mut frontier = VecDeque::<u32>::new();
    frontier
        .try_reserve_exact(width.min(max_frontier_entries))
        .map_err(|_| {
            InferenceError::GraphicsResourceLimit(
                "could not reserve the graphics V2 component frontier".to_owned(),
            )
        })?;
    let detail_scale = (width.min(height) / 512).max(1);
    let minimum_detail_area = 8_usize
        .saturating_mul(detail_scale)
        .saturating_mul(detail_scale);
    let minimum_detail_span = 2_usize.saturating_mul(detail_scale);

    for seed in 0..pixel_count {
        if seed.is_multiple_of(4_096) {
            ensure_not_cancelled(cancellation)?;
        }
        if reachable[seed] != 0
            || !graphics_background_side(source.as_raw()[seed * 4 + 3], rgb_resample_alpha[seed])
        {
            continue;
        }

        reachable[seed] = GRAPHICS_COMPONENT_PENDING;
        push_graphics_component_index(seed, &mut frontier, max_frontier_entries)?;
        let mut area = 0_usize;
        let mut minimum_x = width;
        let mut maximum_x = 0_usize;
        let mut minimum_y = height;
        let mut maximum_y = 0_usize;
        let mut foreground_sum = [0_u64; 3];
        let mut foreground_samples = 0_u64;

        while let Some(index) = frontier.pop_front() {
            let index = index as usize;
            area = area.saturating_add(1);
            let x = index % width;
            let y = index / width;
            minimum_x = minimum_x.min(x);
            maximum_x = maximum_x.max(x);
            minimum_y = minimum_y.min(y);
            maximum_y = maximum_y.max(y);

            for neighbor in graphics_orthogonal_neighbors(index, width, height)
                .into_iter()
                .flatten()
            {
                let neighbor_alpha = source.as_raw()[neighbor * 4 + 3];
                if reachable[neighbor] == 0
                    && graphics_background_side(neighbor_alpha, rgb_resample_alpha[neighbor])
                {
                    reachable[neighbor] = GRAPHICS_COMPONENT_PENDING;
                    push_graphics_component_index(neighbor, &mut frontier, max_frontier_entries)?;
                } else if neighbor_alpha != 0
                    && u16::from(rgb_resample_alpha[neighbor]) * 2 >= u16::from(neighbor_alpha)
                {
                    let neighbor_x = neighbor % width;
                    let neighbor_y = neighbor / width;
                    let expected = surface.unmix_color_at(
                        neighbor_x as f32 / width_scale,
                        neighbor_y as f32 / height_scale,
                    );
                    let actual = source.get_pixel(neighbor_x as u32, neighbor_y as u32).0;
                    let matte = background_unmix_matte(actual, expected);
                    let foreground = reconstructed_graphics_foreground(
                        actual,
                        expected,
                        matte,
                        solid_foreground,
                    );
                    for channel in 0..3 {
                        foreground_sum[channel] =
                            foreground_sum[channel].saturating_add(u64::from(foreground[channel]));
                    }
                    foreground_samples = foreground_samples.saturating_add(1);
                }
            }
        }

        let component_width = maximum_x.saturating_sub(minimum_x).saturating_add(1);
        let component_height = maximum_y.saturating_sub(minimum_y).saturating_add(1);
        let preserve = area >= minimum_detail_area
            && component_width >= minimum_detail_span
            && component_height >= minimum_detail_span;
        let seed_x = seed % width;
        let seed_y = seed / width;
        let seed_background =
            surface.unmix_color_at(seed_x as f32 / width_scale, seed_y as f32 / height_scale);
        let fill = if foreground_samples == 0 {
            seed_background.map(|channel| if channel >= 127.5 { 0 } else { 255 })
        } else {
            foreground_sum.map(|sum| (sum / foreground_samples).try_into().unwrap_or(u8::MAX))
        };
        let component_class = if preserve {
            GRAPHICS_COMPONENT_PRESERVED
        } else {
            GRAPHICS_COMPONENT_FILLED
        };

        reachable[seed] = component_class;
        push_graphics_component_index(seed, &mut frontier, max_frontier_entries)?;
        while let Some(index) = frontier.pop_front() {
            let index = index as usize;
            let x = index % width;
            let y = index / width;
            let source_alpha = source.as_raw()[index * 4 + 3];
            let replacement = if preserve {
                surface
                    .unmix_color_at(x as f32 / width_scale, y as f32 / height_scale)
                    .map(|channel| channel.round().clamp(0.0, 255.0) as u8)
            } else {
                fill
            };
            source.get_pixel_mut(x as u32, y as u32).0[..3].copy_from_slice(&replacement);
            final_alpha[index] = source_alpha;
            rgb_resample_alpha[index] = source_alpha;

            for neighbor in graphics_orthogonal_neighbors(index, width, height)
                .into_iter()
                .flatten()
            {
                if reachable[neighbor] == GRAPHICS_COMPONENT_PENDING {
                    reachable[neighbor] = component_class;
                    push_graphics_component_index(neighbor, &mut frontier, max_frontier_entries)?;
                }
            }
        }
    }
    Ok(())
}

/// Cleans protected monochrome interiors without changing the continuous V1
/// exterior silhouette. Enclosed background-side regions remain opaque and
/// retain a neutral endpoint/background coverage ramp; only components that
/// fit wholly inside the microscopic scale bound are filled as pinholes.
#[allow(clippy::too_many_arguments)]
fn refine_enclosed_graphics_regions_v3(
    source: &mut RgbaImage,
    surface: BackgroundSurface,
    width_scale: f32,
    height_scale: f32,
    final_alpha: &mut [u8],
    rgb_resample_alpha: &mut [u8],
    reachable: &mut [u8],
    solid_foreground: [u8; 3],
    cancellation: Option<&InferenceCancellation>,
) -> Result<(), InferenceError> {
    let width = source.width() as usize;
    let height = source.height() as usize;
    let pixel_count = width.saturating_mul(height);
    if final_alpha.len() != pixel_count
        || rgb_resample_alpha.len() != pixel_count
        || reachable.len() != pixel_count
    {
        return Err(InferenceError::InvalidOutput(
            "graphics V3 refinement planes do not match the decoded source".to_owned(),
        ));
    }
    let max_frontier_entries =
        (MAX_GRAPHICS_CONNECTIVITY_SCRATCH_BYTES - pixel_count) / std::mem::size_of::<u32>();
    let mut frontier = VecDeque::<u32>::new();
    frontier
        .try_reserve_exact(width.min(max_frontier_entries))
        .map_err(|_| {
            InferenceError::GraphicsResourceLimit(
                "could not reserve the graphics V3 component frontier".to_owned(),
            )
        })?;
    let detail_scale = (width.min(height) / 512).max(1);
    let maximum_pinhole_area = 2_usize
        .saturating_mul(detail_scale)
        .saturating_mul(detail_scale);
    let maximum_pinhole_span = 2_usize.saturating_mul(detail_scale);

    mark_graphics_exterior_edge_v3(source, rgb_resample_alpha, reachable, cancellation)?;

    for seed in 0..pixel_count {
        if seed.is_multiple_of(4_096) {
            ensure_not_cancelled(cancellation)?;
        }
        if reachable[seed] != 0
            || !graphics_background_side(source.as_raw()[seed * 4 + 3], rgb_resample_alpha[seed])
        {
            continue;
        }

        reachable[seed] = GRAPHICS_COMPONENT_PENDING;
        push_graphics_component_index(seed, &mut frontier, max_frontier_entries)?;
        let mut area = 0_usize;
        let mut minimum_x = width;
        let mut maximum_x = 0_usize;
        let mut minimum_y = height;
        let mut maximum_y = 0_usize;
        let mut detail_minimum_x = width;
        let mut detail_maximum_x = 0_usize;
        let mut detail_minimum_y = height;
        let mut detail_maximum_y = 0_usize;

        while let Some(index) = frontier.pop_front() {
            let index = index as usize;
            area = area.saturating_add(1);
            let x = index % width;
            let y = index / width;
            minimum_x = minimum_x.min(x);
            maximum_x = maximum_x.max(x);
            minimum_y = minimum_y.min(y);
            maximum_y = maximum_y.max(y);
            detail_minimum_x = detail_minimum_x.min(x);
            detail_maximum_x = detail_maximum_x.max(x);
            detail_minimum_y = detail_minimum_y.min(y);
            detail_maximum_y = detail_maximum_y.max(y);

            for neighbor in graphics_orthogonal_neighbors(index, width, height)
                .into_iter()
                .flatten()
            {
                if reachable[neighbor] == 0
                    && graphics_background_side(
                        source.as_raw()[neighbor * 4 + 3],
                        rgb_resample_alpha[neighbor],
                    )
                {
                    reachable[neighbor] = GRAPHICS_COMPONENT_PENDING;
                    push_graphics_component_index(neighbor, &mut frontier, max_frontier_entries)?;
                }
            }
            for neighbor in graphics_eight_neighbors(index, width, height)
                .into_iter()
                .flatten()
            {
                let neighbor_alpha = source.as_raw()[neighbor * 4 + 3];
                let support = rgb_resample_alpha[neighbor];
                if support > 0 && support < neighbor_alpha {
                    let neighbor_x = neighbor % width;
                    let neighbor_y = neighbor / width;
                    detail_minimum_x = detail_minimum_x.min(neighbor_x);
                    detail_maximum_x = detail_maximum_x.max(neighbor_x);
                    detail_minimum_y = detail_minimum_y.min(neighbor_y);
                    detail_maximum_y = detail_maximum_y.max(neighbor_y);
                }
            }
        }

        let component_width = maximum_x.saturating_sub(minimum_x).saturating_add(1);
        let component_height = maximum_y.saturating_sub(minimum_y).saturating_add(1);
        let detail_width = detail_maximum_x
            .saturating_sub(detail_minimum_x)
            .saturating_add(1);
        let detail_height = detail_maximum_y
            .saturating_sub(detail_minimum_y)
            .saturating_add(1);
        let fill_pinhole = area <= maximum_pinhole_area
            && component_width <= maximum_pinhole_span
            && component_height <= maximum_pinhole_span
            && detail_width <= maximum_pinhole_span
            && detail_height <= maximum_pinhole_span;
        let component_class = if fill_pinhole {
            GRAPHICS_COMPONENT_FILLED
        } else {
            GRAPHICS_COMPONENT_PRESERVED
        };

        reachable[seed] = component_class;
        push_graphics_component_index(seed, &mut frontier, max_frontier_entries)?;
        while let Some(index) = frontier.pop_front() {
            let index = index as usize;
            let x = index % width;
            let y = index / width;
            let source_alpha = source.get_pixel(x as u32, y as u32)[3];
            let replacement = if fill_pinhole {
                solid_foreground
            } else {
                clean_graphics_endpoint_mix(
                    source.get_pixel(x as u32, y as u32).0,
                    surface.unmix_color_at(x as f32 / width_scale, y as f32 / height_scale),
                    solid_foreground,
                )
            };
            source.get_pixel_mut(x as u32, y as u32).0[..3].copy_from_slice(&replacement);
            final_alpha[index] = source_alpha;
            rgb_resample_alpha[index] = source_alpha;

            for neighbor in graphics_orthogonal_neighbors(index, width, height)
                .into_iter()
                .flatten()
            {
                if reachable[neighbor] == GRAPHICS_COMPONENT_PENDING {
                    reachable[neighbor] = component_class;
                    push_graphics_component_index(neighbor, &mut frontier, max_frontier_entries)?;
                }
            }
        }
    }

    // Keep exactly one eight-connected foreground-side sample around each
    // meaningful protected region. It is opaque, but its encoded RGB remains
    // the smooth endpoint/background mix needed to antialias an interior edge.
    for index in 0..pixel_count {
        if index.is_multiple_of(4_096) {
            ensure_not_cancelled(cancellation)?;
        }
        if reachable[index] != GRAPHICS_COMPONENT_PRESERVED {
            continue;
        }
        for neighbor in graphics_eight_neighbors(index, width, height)
            .into_iter()
            .flatten()
        {
            let source_alpha = source.as_raw()[neighbor * 4 + 3];
            let support = rgb_resample_alpha[neighbor];
            if reachable[neighbor] == 0
                && support > 0
                && support < source_alpha
                && !graphics_background_side(source_alpha, support)
            {
                reachable[neighbor] = GRAPHICS_COMPONENT_PRESERVED_EDGE;
            }
        }
    }

    for index in 0..pixel_count {
        if reachable[index] != GRAPHICS_COMPONENT_PRESERVED_EDGE {
            continue;
        }
        let x = index % width;
        let y = index / width;
        let source_alpha = source.get_pixel(x as u32, y as u32)[3];
        let replacement = clean_graphics_endpoint_mix(
            source.get_pixel(x as u32, y as u32).0,
            surface.unmix_color_at(x as f32 / width_scale, y as f32 / height_scale),
            solid_foreground,
        );
        source.get_pixel_mut(x as u32, y as u32).0[..3].copy_from_slice(&replacement);
        final_alpha[index] = source_alpha;
        rgb_resample_alpha[index] = source_alpha;
    }
    Ok(())
}

fn clean_graphics_endpoint_mix(
    actual: [u8; 4],
    expected: [f32; 3],
    solid_foreground: [u8; 3],
) -> [u8; 3] {
    let matte = background_unmix_matte(actual, expected);
    std::array::from_fn(|channel| {
        (f32::from(solid_foreground[channel]) * matte + expected[channel] * (1.0 - matte))
            .round()
            .clamp(0.0, 255.0) as u8
    })
}

fn mark_graphics_exterior_edge_v3(
    source: &RgbaImage,
    rgb_resample_alpha: &[u8],
    reachable: &mut [u8],
    cancellation: Option<&InferenceCancellation>,
) -> Result<(), InferenceError> {
    let width = source.width() as usize;
    let height = source.height() as usize;
    let pixel_count = width.saturating_mul(height);
    if rgb_resample_alpha.len() != pixel_count || reachable.len() != pixel_count {
        return Err(InferenceError::InvalidOutput(
            "graphics V3 exterior-edge planes do not match the decoded source".to_owned(),
        ));
    }
    for index in 0..pixel_count {
        if index.is_multiple_of(4_096) {
            ensure_not_cancelled(cancellation)?;
        }
        if reachable[index] != GRAPHICS_EXTERIOR_REACHABLE {
            continue;
        }
        for neighbor in graphics_eight_neighbors(index, width, height)
            .into_iter()
            .flatten()
        {
            let source_alpha = source.as_raw()[neighbor * 4 + 3];
            let support = rgb_resample_alpha[neighbor];
            if reachable[neighbor] == 0
                && support > 0
                && support < source_alpha
                && !graphics_background_side(source_alpha, support)
            {
                reachable[neighbor] = GRAPHICS_EXTERIOR_EDGE;
            }
        }
    }
    Ok(())
}

fn graphics_background_side(source_alpha: u8, color_support: u8) -> bool {
    source_alpha != 0 && u16::from(color_support) * 2 < u16::from(source_alpha)
}

fn graphics_orthogonal_neighbors(index: usize, width: usize, height: usize) -> [Option<usize>; 4] {
    let x = index % width;
    let y = index / width;
    [
        (x > 0).then(|| index - 1),
        (x + 1 < width).then(|| index + 1),
        (y > 0).then(|| index - width),
        (y + 1 < height).then(|| index + width),
    ]
}

fn graphics_eight_neighbors(index: usize, width: usize, height: usize) -> [Option<usize>; 8] {
    let x = index % width;
    let y = index / width;
    [
        (x > 0).then(|| index - 1),
        (x + 1 < width).then(|| index + 1),
        (y > 0).then(|| index - width),
        (y + 1 < height).then(|| index + width),
        (x > 0 && y > 0).then(|| index - width - 1),
        (x + 1 < width && y > 0).then(|| index - width + 1),
        (x > 0 && y + 1 < height).then(|| index + width - 1),
        (x + 1 < width && y + 1 < height).then(|| index + width + 1),
    ]
}

fn push_graphics_component_index(
    index: usize,
    frontier: &mut VecDeque<u32>,
    maximum_entries: usize,
) -> Result<(), InferenceError> {
    if frontier.len() == maximum_entries {
        return Err(InferenceError::GraphicsResourceLimit(format!(
            "the graphics V2 component frontier exceeded the {MAX_GRAPHICS_CONNECTIVITY_SCRATCH_BYTES}-byte scratch limit"
        )));
    }
    if frontier.len() == frontier.capacity() {
        let remaining = maximum_entries.saturating_sub(frontier.capacity());
        let additional = frontier.capacity().max(1_024).min(remaining);
        if additional == 0 {
            return Err(InferenceError::GraphicsResourceLimit(format!(
                "the graphics V2 component frontier exceeded the {MAX_GRAPHICS_CONNECTIVITY_SCRATCH_BYTES}-byte scratch limit"
            )));
        }
        frontier.try_reserve_exact(additional).map_err(|_| {
            InferenceError::GraphicsResourceLimit(
                "could not grow the graphics V2 component frontier".to_owned(),
            )
        })?;
    }
    frontier.push_back(u32::try_from(index).map_err(|_| {
        InferenceError::GraphicsResourceLimit(
            "graphics V2 component index cannot be represented on this target".to_owned(),
        )
    })?);
    Ok(())
}

fn harden_graphics_foreground_v2(
    source: &RgbaImage,
    final_alpha: &mut [u8],
    rgb_resample_alpha: &mut [u8],
    reachable: Option<&[u8]>,
) -> Result<(), InferenceError> {
    let pixel_count = source.width() as usize * source.height() as usize;
    if final_alpha.len() != pixel_count
        || rgb_resample_alpha.len() != pixel_count
        || reachable.is_some_and(|reachable| reachable.len() != pixel_count)
    {
        return Err(InferenceError::InvalidOutput(
            "graphics V2 hardening planes do not match the decoded source".to_owned(),
        ));
    }
    for index in 0..pixel_count {
        if reachable.is_some_and(|reachable| {
            matches!(
                reachable[index],
                GRAPHICS_COMPONENT_PRESERVED | GRAPHICS_COMPONENT_FILLED
            )
        }) {
            continue;
        }
        let source_alpha = source.as_raw()[index * 4 + 3];
        if source_alpha != 0 && u16::from(rgb_resample_alpha[index]) * 2 >= u16::from(source_alpha)
        {
            final_alpha[index] = source_alpha;
            rgb_resample_alpha[index] = source_alpha;
        }
    }
    Ok(())
}

/// V3 never hardens frame-reachable pixels: those are the continuous V1 outer
/// silhouette. Only protected, non-exterior coverage becomes opaque.
fn harden_graphics_foreground_v3(
    source: &RgbaImage,
    final_alpha: &mut [u8],
    rgb_resample_alpha: &mut [u8],
    reachable: &[u8],
) -> Result<(), InferenceError> {
    let pixel_count = source.width() as usize * source.height() as usize;
    if final_alpha.len() != pixel_count
        || rgb_resample_alpha.len() != pixel_count
        || reachable.len() != pixel_count
    {
        return Err(InferenceError::InvalidOutput(
            "graphics V3 hardening planes do not match the decoded source".to_owned(),
        ));
    }
    for index in 0..pixel_count {
        if matches!(
            reachable[index],
            GRAPHICS_EXTERIOR_REACHABLE | GRAPHICS_EXTERIOR_EDGE
        ) {
            continue;
        }
        let source_alpha = source.as_raw()[index * 4 + 3];
        if source_alpha != 0 && final_alpha[index] > 0 && final_alpha[index] < source_alpha {
            final_alpha[index] = source_alpha;
            rgb_resample_alpha[index] = source_alpha;
        }
    }
    Ok(())
}

/// After the foreground half of the edge has been hardened, recompute the
/// exterior topology in the same bounded scratch map. Any remaining partial
/// alpha that cannot reach the frame is an inward fade, not an outer cutout
/// edge, so it becomes fully covered without exceeding the source alpha.
fn harden_enclosed_graphics_transparency_v2(
    source: &RgbaImage,
    final_alpha: &mut [u8],
    rgb_resample_alpha: &mut [u8],
    reachable: &mut [u8],
    cancellation: Option<&InferenceCancellation>,
) -> Result<(), InferenceError> {
    populate_graphics_background_reachable(source, final_alpha, reachable, cancellation)?;
    for index in 0..final_alpha.len() {
        let source_alpha = source.as_raw()[index * 4 + 3];
        if reachable[index] == 0 && final_alpha[index] > 0 && final_alpha[index] < source_alpha {
            final_alpha[index] = source_alpha;
            rgb_resample_alpha[index] = source_alpha;
        }
    }
    Ok(())
}

fn harden_enclosed_graphics_transparency_v3(
    source: &RgbaImage,
    final_alpha: &mut [u8],
    rgb_resample_alpha: &mut [u8],
    reachable: &mut [u8],
    cancellation: Option<&InferenceCancellation>,
) -> Result<(), InferenceError> {
    populate_graphics_background_reachable(source, final_alpha, reachable, cancellation)?;
    for index in 0..final_alpha.len() {
        let source_alpha = source.as_raw()[index * 4 + 3];
        if reachable[index] == 0 && final_alpha[index] > 0 && final_alpha[index] < source_alpha {
            final_alpha[index] = source_alpha;
            rgb_resample_alpha[index] = source_alpha;
        }
    }
    Ok(())
}

fn reconstructed_graphics_foreground(
    actual: [u8; 4],
    expected: [f32; 3],
    matte: f32,
    solid_foreground: Option<[u8; 3]>,
) -> [u8; 3] {
    if let Some(solid_foreground) = solid_foreground {
        return solid_foreground;
    }
    let minimum = actual[..3].iter().copied().min().unwrap_or(0);
    let maximum = actual[..3].iter().copied().max().unwrap_or(0);
    if expected.iter().all(|channel| *channel >= 224.0)
        && maximum <= 64
        && maximum.saturating_sub(minimum) <= 32
    {
        return [0, 0, 0];
    }
    if expected.iter().all(|channel| *channel <= 31.0)
        && minimum >= 191
        && maximum.saturating_sub(minimum) <= 32
    {
        return [255, 255, 255];
    }
    std::array::from_fn(|channel| {
        unmix_foreground_channel(actual[channel], expected[channel], matte)
    })
}

/// Detects the special but common black-on-white or white-on-black case from
/// strong foreground samples. A 96% neutral-endpoint vote is deliberately
/// strict: ordinary colored graphics retain their reconstructed colors, while
/// sparse raster noise in an otherwise monochrome mark cannot become colored
/// dots in the cleaned result.
fn detect_graphics_endpoint_foreground(
    source: &RgbaImage,
    surface: BackgroundSurface,
    width_scale: f32,
    height_scale: f32,
    rgb_resample_alpha: &[u8],
) -> Option<[u8; 3]> {
    let width = source.width() as usize;
    let mut strong_samples = 0_u64;
    let mut dark_endpoint_votes = 0_u64;
    let mut light_endpoint_votes = 0_u64;
    for (index, pixel) in source.pixels().enumerate() {
        if pixel[3] == 0 || u16::from(rgb_resample_alpha[index]) * 2 < u16::from(pixel[3]) {
            continue;
        }
        strong_samples = strong_samples.saturating_add(1);
        let x = index % width;
        let y = index / width;
        let expected = surface.unmix_color_at(x as f32 / width_scale, y as f32 / height_scale);
        let minimum = pixel.0[..3].iter().copied().min().unwrap_or(0);
        let maximum = pixel.0[..3].iter().copied().max().unwrap_or(0);
        let neutral = maximum.saturating_sub(minimum) <= 24;
        if neutral && maximum <= 160 && expected.iter().all(|channel| *channel >= 224.0) {
            dark_endpoint_votes = dark_endpoint_votes.saturating_add(1);
        }
        if neutral && minimum >= 95 && expected.iter().all(|channel| *channel <= 31.0) {
            light_endpoint_votes = light_endpoint_votes.saturating_add(1);
        }
    }
    if strong_samples == 0 {
        return None;
    }
    if dark_endpoint_votes.saturating_mul(100) >= strong_samples.saturating_mul(96) {
        Some([0, 0, 0])
    } else if light_endpoint_votes.saturating_mul(100) >= strong_samples.saturating_mul(96) {
        Some([255, 255, 255])
    } else {
        None
    }
}

/// Restores low-coverage samples only when they touch a measured foreground
/// sample. This retains the source's one-pixel antialias ramp on fine rules and
/// lettering without admitting isolated fitted-background noise. It never adds
/// coverage where the color-unmix matte measured zero.
fn restore_supported_graphics_antialias(
    source: &RgbaImage,
    surface: BackgroundSurface,
    width_scale: f32,
    height_scale: f32,
    rgb_resample_alpha: &[u8],
    final_alpha: &mut [u8],
    cancellation: Option<&InferenceCancellation>,
) -> Result<(), InferenceError> {
    const STRONG_COVERAGE: u16 = 48;

    let width = source.width() as usize;
    let height = source.height() as usize;
    let pixel_count = width.saturating_mul(height);
    if rgb_resample_alpha.len() != pixel_count || final_alpha.len() != pixel_count {
        return Err(InferenceError::InvalidOutput(
            "graphics antialias planes do not match the decoded source".to_owned(),
        ));
    }
    let source_bytes = source.as_raw();
    for index in 0..pixel_count {
        if index.is_multiple_of(4_096) {
            ensure_not_cancelled(cancellation)?;
        }
        let support = rgb_resample_alpha[index];
        if support == 0 || final_alpha[index] >= support {
            continue;
        }
        let x = index % width;
        let y = index / width;
        let min_x = x.saturating_sub(1);
        let max_x = (x + 1).min(width - 1);
        let min_y = y.saturating_sub(1);
        let max_y = (y + 1).min(height - 1);
        let current = source.get_pixel(x as u32, y as u32).0;
        let current_background =
            surface.unmix_color_at(x as f32 / width_scale, y as f32 / height_scale);
        let mut touches_foreground = false;
        'neighbors: for neighbor_y in min_y..=max_y {
            for neighbor_x in min_x..=max_x {
                let neighbor = neighbor_y * width + neighbor_x;
                if neighbor == index {
                    continue;
                }
                let source_alpha = u16::from(source_bytes[neighbor * 4 + 3]);
                if source_alpha != 0
                    && u16::from(rgb_resample_alpha[neighbor]) * 255
                        >= source_alpha * STRONG_COVERAGE
                {
                    let neighbor_pixel = source.get_pixel(neighbor_x as u32, neighbor_y as u32).0;
                    let neighbor_background = surface.unmix_color_at(
                        neighbor_x as f32 / width_scale,
                        neighbor_y as f32 / height_scale,
                    );
                    if graphics_color_direction_matches(
                        current,
                        current_background,
                        neighbor_pixel,
                        neighbor_background,
                    ) {
                        touches_foreground = true;
                        break 'neighbors;
                    }
                }
            }
        }
        if touches_foreground {
            final_alpha[index] = support;
        }
    }
    Ok(())
}

fn graphics_color_direction_matches(
    current: [u8; 4],
    current_background: [f32; 3],
    neighbor: [u8; 4],
    neighbor_background: [f32; 3],
) -> bool {
    let mut dot = 0.0_f32;
    let mut current_norm = 0.0_f32;
    let mut neighbor_norm = 0.0_f32;
    for channel in 0..3 {
        let current_delta = f32::from(current[channel]) - current_background[channel];
        let neighbor_delta = f32::from(neighbor[channel]) - neighbor_background[channel];
        dot += current_delta * neighbor_delta;
        current_norm += current_delta * current_delta;
        neighbor_norm += neighbor_delta * neighbor_delta;
    }
    dot > 0.0
        && current_norm > f32::EPSILON
        && neighbor_norm > f32::EPSILON
        && dot * dot >= 0.5 * current_norm * neighbor_norm
}

fn unmix_foreground_channel(pixel: u8, background: f32, matte: f32) -> u8 {
    ((f32::from(pixel) - (1.0 - matte) * background.clamp(0.0, 255.0)) / matte)
        .round()
        .clamp(0.0, 255.0) as u8
}

fn background_unmix_matte(actual: [u8; 4], expected: [f32; 3]) -> f32 {
    let mut matte = 0.0_f32;
    for channel in 0..3 {
        let pixel = f32::from(actual[channel]);
        let background = expected[channel].clamp(0.0, 255.0);
        // A fitted surface may land fractionally inside an encoded endpoint.
        // Treat its last seven levels as that exact endpoint so harmless
        // quantization noise cannot become a fully opaque topology barrier.
        let background = if background >= 248.0 {
            255.0
        } else if background <= 7.0 {
            0.0
        } else {
            background
        };
        let contribution = if pixel <= background {
            if background <= f32::EPSILON {
                0.0
            } else {
                (background - pixel) / background
            }
        } else if 255.0 - background <= f32::EPSILON {
            0.0
        } else {
            (pixel - background) / (255.0 - background)
        };
        matte = matte.max(contribution);
    }
    let matte = matte.clamp(0.0, 1.0);
    let near_black_on_bright = actual[..3].iter().all(|channel| *channel <= 31)
        && expected.iter().all(|channel| *channel >= 224.0);
    let near_white_on_dark = actual[..3].iter().all(|channel| *channel >= 224)
        && expected.iter().all(|channel| *channel <= 31.0);
    if matte >= 248.0 / 255.0 || near_black_on_bright || near_white_on_dark {
        1.0
    } else {
        matte
    }
}

fn weighted_rgb_distance(actual: [u8; 4], expected: [f32; 3]) -> f32 {
    let red = f32::from(actual[0]) - expected[0];
    let green = f32::from(actual[1]) - expected[1];
    let blue = f32::from(actual[2]) - expected[2];
    (0.2126 * red * red + 0.7152 * green * green + 0.0722 * blue * blue).sqrt()
}

fn preserve_enclosed_graphics_details(
    source: &RgbaImage,
    local_alpha: &mut [u8],
    cancellation: Option<&InferenceCancellation>,
) -> Result<(), InferenceError> {
    let reachable = graphics_background_reachable(source, local_alpha, cancellation)?;
    let source_bytes = source.as_raw();
    for (index, alpha) in local_alpha.iter_mut().enumerate() {
        if reachable[index] == 0 {
            *alpha = source_bytes[index * 4 + 3];
        }
    }
    Ok(())
}

fn graphics_background_reachable(
    source: &RgbaImage,
    local_alpha: &[u8],
    cancellation: Option<&InferenceCancellation>,
) -> Result<Vec<u8>, InferenceError> {
    let width = source.width() as usize;
    let height = source.height() as usize;
    let pixel_count = width.saturating_mul(height);
    if pixel_count != local_alpha.len() {
        return Err(InferenceError::InvalidOutput(
            "graphics alpha dimensions do not match the decoded source".to_owned(),
        ));
    }
    if pixel_count > MAX_GRAPHICS_CONNECTIVITY_SCRATCH_BYTES {
        return Err(InferenceError::GraphicsResourceLimit(format!(
            "the {pixel_count}-pixel connectivity map alone exceeds the {}-byte scratch limit",
            MAX_GRAPHICS_CONNECTIVITY_SCRATCH_BYTES
        )));
    }

    let mut reachable = Vec::new();
    reachable.try_reserve_exact(pixel_count).map_err(|_| {
        InferenceError::GraphicsResourceLimit(format!(
            "could not reserve {pixel_count} bytes for the connectivity map"
        ))
    })?;
    reachable.resize(pixel_count, 0_u8);

    populate_graphics_background_reachable(source, local_alpha, &mut reachable, cancellation)?;
    Ok(reachable)
}

fn graphics_background_side_reachable(
    source: &RgbaImage,
    color_support: &[u8],
    cancellation: Option<&InferenceCancellation>,
) -> Result<Vec<u8>, InferenceError> {
    let width = source.width() as usize;
    let height = source.height() as usize;
    let pixel_count = width.saturating_mul(height);
    if pixel_count != color_support.len() {
        return Err(InferenceError::InvalidOutput(
            "graphics color-support dimensions do not match the decoded source".to_owned(),
        ));
    }
    if pixel_count > MAX_GRAPHICS_CONNECTIVITY_SCRATCH_BYTES {
        return Err(InferenceError::GraphicsResourceLimit(format!(
            "the {pixel_count}-pixel connectivity map alone exceeds the {}-byte scratch limit",
            MAX_GRAPHICS_CONNECTIVITY_SCRATCH_BYTES
        )));
    }

    let mut reachable = Vec::new();
    reachable.try_reserve_exact(pixel_count).map_err(|_| {
        InferenceError::GraphicsResourceLimit(format!(
            "could not reserve {pixel_count} bytes for the connectivity map"
        ))
    })?;
    reachable.resize(pixel_count, 0_u8);
    populate_graphics_reachable(
        source,
        color_support,
        &mut reachable,
        GraphicsConnectivity::BackgroundSide,
        cancellation,
    )?;
    Ok(reachable)
}

#[derive(Clone, Copy)]
enum GraphicsConnectivity {
    AnyAttenuated,
    BackgroundSide,
}

fn populate_graphics_background_reachable(
    source: &RgbaImage,
    local_alpha: &[u8],
    reachable: &mut [u8],
    cancellation: Option<&InferenceCancellation>,
) -> Result<(), InferenceError> {
    populate_graphics_reachable(
        source,
        local_alpha,
        reachable,
        GraphicsConnectivity::AnyAttenuated,
        cancellation,
    )
}

fn populate_graphics_reachable(
    source: &RgbaImage,
    local_alpha: &[u8],
    reachable: &mut [u8],
    connectivity: GraphicsConnectivity,
    cancellation: Option<&InferenceCancellation>,
) -> Result<(), InferenceError> {
    let width = source.width() as usize;
    let height = source.height() as usize;
    let pixel_count = width.saturating_mul(height);
    if pixel_count != local_alpha.len() || pixel_count != reachable.len() {
        return Err(InferenceError::InvalidOutput(
            "graphics connectivity planes do not match the decoded source".to_owned(),
        ));
    }
    reachable.fill(0);

    let max_frontier_entries =
        (MAX_GRAPHICS_CONNECTIVITY_SCRATCH_BYTES - pixel_count) / std::mem::size_of::<u32>();
    let initial_frontier = width
        .saturating_mul(2)
        .saturating_add(height.saturating_mul(2))
        .min(max_frontier_entries);
    let mut frontier = VecDeque::<u32>::new();
    frontier.try_reserve_exact(initial_frontier).map_err(|_| {
        InferenceError::GraphicsResourceLimit(format!(
            "could not reserve {initial_frontier} connectivity frontier entries"
        ))
    })?;
    if frontier.capacity() > max_frontier_entries {
        return Err(InferenceError::GraphicsResourceLimit(format!(
            "the connectivity frontier exceeded the {}-byte scratch limit",
            MAX_GRAPHICS_CONNECTIVITY_SCRATCH_BYTES
        )));
    }

    let source_bytes = source.as_raw();

    for x in 0..width {
        enqueue_graphics_background(
            x,
            source_bytes,
            local_alpha,
            reachable,
            &mut frontier,
            max_frontier_entries,
            connectivity,
        )?;
        enqueue_graphics_background(
            (height - 1) * width + x,
            source_bytes,
            local_alpha,
            reachable,
            &mut frontier,
            max_frontier_entries,
            connectivity,
        )?;
    }
    for y in 1..height.saturating_sub(1) {
        enqueue_graphics_background(
            y * width,
            source_bytes,
            local_alpha,
            reachable,
            &mut frontier,
            max_frontier_entries,
            connectivity,
        )?;
        enqueue_graphics_background(
            y * width + width - 1,
            source_bytes,
            local_alpha,
            reachable,
            &mut frontier,
            max_frontier_entries,
            connectivity,
        )?;
    }

    let mut processed = 0_usize;
    while let Some(index) = frontier.pop_front() {
        processed += 1;
        if processed.is_multiple_of(4_096) {
            ensure_not_cancelled(cancellation)?;
        }
        let index = index as usize;
        let x = index % width;
        let y = index / width;
        if x > 0 {
            enqueue_graphics_background(
                index - 1,
                source_bytes,
                local_alpha,
                reachable,
                &mut frontier,
                max_frontier_entries,
                connectivity,
            )?;
        }
        if x + 1 < width {
            enqueue_graphics_background(
                index + 1,
                source_bytes,
                local_alpha,
                reachable,
                &mut frontier,
                max_frontier_entries,
                connectivity,
            )?;
        }
        if y > 0 {
            enqueue_graphics_background(
                index - width,
                source_bytes,
                local_alpha,
                reachable,
                &mut frontier,
                max_frontier_entries,
                connectivity,
            )?;
        }
        if y + 1 < height {
            enqueue_graphics_background(
                index + width,
                source_bytes,
                local_alpha,
                reachable,
                &mut frontier,
                max_frontier_entries,
                connectivity,
            )?;
        }
    }

    Ok(())
}

fn enqueue_graphics_background(
    index: usize,
    source_bytes: &[u8],
    local_alpha: &[u8],
    reachable: &mut [u8],
    frontier: &mut VecDeque<u32>,
    max_frontier_entries: usize,
    connectivity: GraphicsConnectivity,
) -> Result<(), InferenceError> {
    if reachable[index] != 0 {
        return Ok(());
    }
    let source_alpha = source_bytes[index * 4 + 3];
    let traversable = match connectivity {
        GraphicsConnectivity::AnyAttenuated => {
            source_alpha == 0 || local_alpha[index] < source_alpha
        }
        GraphicsConnectivity::BackgroundSide => {
            source_alpha == 0 || graphics_background_side(source_alpha, local_alpha[index])
        }
    };
    if !traversable {
        return Ok(());
    }
    if frontier.len() == max_frontier_entries {
        return Err(InferenceError::GraphicsResourceLimit(format!(
            "the connectivity frontier exceeded the {}-byte scratch limit",
            MAX_GRAPHICS_CONNECTIVITY_SCRATCH_BYTES
        )));
    }
    if frontier.len() == frontier.capacity() {
        let remaining = max_frontier_entries.saturating_sub(frontier.capacity());
        let additional = frontier.capacity().max(1_024).min(remaining);
        if additional == 0 {
            return Err(InferenceError::GraphicsResourceLimit(format!(
                "the connectivity frontier exceeded the {}-byte scratch limit",
                MAX_GRAPHICS_CONNECTIVITY_SCRATCH_BYTES
            )));
        }
        frontier.try_reserve_exact(additional).map_err(|_| {
            InferenceError::GraphicsResourceLimit(
                "could not grow the connectivity frontier".to_owned(),
            )
        })?;
        if frontier.capacity() > max_frontier_entries {
            return Err(InferenceError::GraphicsResourceLimit(format!(
                "the connectivity frontier exceeded the {}-byte scratch limit",
                MAX_GRAPHICS_CONNECTIVITY_SCRATCH_BYTES
            )));
        }
    }
    let index = u32::try_from(index).map_err(|_| {
        InferenceError::GraphicsResourceLimit(
            "connectivity index cannot be represented on this target".to_owned(),
        )
    })?;
    reachable[index as usize] = GRAPHICS_EXTERIOR_REACHABLE;
    frontier.push_back(index);
    Ok(())
}

#[cfg(test)]
fn remove_graphics_background(
    image: &DynamicImage,
    strength: u8,
    preserve_enclosed_details: bool,
) -> Result<RgbaImage, InferenceError> {
    let source = image.to_rgba8();
    let alpha = graphics_background_alpha(&source, strength, preserve_enclosed_details, None)?;
    Ok(BackgroundPrediction {
        source,
        alpha,
        rgb_resample_alpha: None,
        original_source: None,
    }
    .into_rgba())
}

const SURFACE_TERM_COUNT: usize = 10;

#[derive(Clone, Copy, Debug)]
struct BackgroundSurface {
    coefficients: Option<[[f64; 3]; SURFACE_TERM_COUNT]>,
    corners: [[f32; 3]; 4],
}

impl BackgroundSurface {
    fn estimate(image: &RgbaImage) -> Self {
        let samples = surface_samples(image);
        Self {
            coefficients: fit_surface(&samples),
            corners: estimate_corner_colors(image),
        }
    }

    fn color_at(self, horizontal: f32, vertical: f32) -> [f32; 3] {
        let Some(coefficients) = self.coefficients else {
            return bilinear_color(self.corners, horizontal, vertical);
        };
        let terms = surface_terms(
            f64::from(horizontal) * 2.0 - 1.0,
            f64::from(vertical) * 2.0 - 1.0,
        );
        let mut color = [0.0_f32; 3];
        for channel in 0..3 {
            color[channel] = terms
                .iter()
                .zip(coefficients)
                .map(|(term, coefficient)| term * coefficient[channel])
                .sum::<f64>()
                .clamp(0.0, 255.0) as f32;
        }
        color
    }

    fn unmix_color_at(self, horizontal: f32, vertical: f32) -> [f32; 3] {
        let mut color = self.color_at(horizontal, vertical);
        for (channel, value) in color.iter_mut().enumerate() {
            if self.corners.iter().all(|corner| corner[channel] >= 240.0) {
                *value = 255.0;
            } else if self.corners.iter().all(|corner| corner[channel] <= 15.0) {
                *value = 0.0;
            }
        }
        color
    }
}

#[derive(Clone, Copy, Debug)]
struct SurfaceSample {
    terms: [f64; SURFACE_TERM_COUNT],
    color: [f64; 3],
}

fn surface_terms(horizontal: f64, vertical: f64) -> [f64; SURFACE_TERM_COUNT] {
    let horizontal_squared = horizontal * horizontal;
    let vertical_squared = vertical * vertical;
    [
        1.0,
        horizontal,
        vertical,
        horizontal_squared,
        horizontal * vertical,
        vertical_squared,
        horizontal_squared * horizontal,
        horizontal_squared * vertical,
        horizontal * vertical_squared,
        vertical_squared * vertical,
    ]
}

fn surface_samples(image: &RgbaImage) -> Vec<SurfaceSample> {
    let width = image.width();
    let height = image.height();
    let patch_width = (width / 50).clamp(1, 16).min(width);
    let patch_height = (height / 50).clamp(1, 16).min(height);
    let estimated_count = 2_u64
        .saturating_mul(u64::from(patch_height))
        .saturating_mul(u64::from(width))
        .saturating_add(
            2_u64
                .saturating_mul(u64::from(patch_width))
                .saturating_mul(u64::from(height.saturating_sub(2 * patch_height))),
        );
    let stride = estimated_count.div_ceil(60_000).max(1) as usize;
    let mut samples = Vec::with_capacity(estimated_count.min(60_000) as usize);
    let mut push = |x: u32, y: u32| {
        let horizontal = if width > 1 {
            2.0 * f64::from(x) / f64::from(width - 1) - 1.0
        } else {
            0.0
        };
        let vertical = if height > 1 {
            2.0 * f64::from(y) / f64::from(height - 1) - 1.0
        } else {
            0.0
        };
        let pixel = image.get_pixel(x, y).0;
        samples.push(SurfaceSample {
            terms: surface_terms(horizontal, vertical),
            color: [
                f64::from(pixel[0]),
                f64::from(pixel[1]),
                f64::from(pixel[2]),
            ],
        });
    };

    for y in 0..patch_height {
        for x in (0..width).step_by(stride) {
            push(x, y);
        }
    }
    let bottom_start = height.saturating_sub(patch_height).max(patch_height);
    for y in bottom_start..height {
        for x in (0..width).step_by(stride) {
            push(x, y);
        }
    }
    for y in (patch_height..bottom_start).step_by(stride) {
        for x in 0..patch_width {
            push(x, y);
        }
        let right_start = width.saturating_sub(patch_width).max(patch_width);
        for x in right_start..width {
            push(x, y);
        }
    }
    samples
}

fn fit_surface(samples: &[SurfaceSample]) -> Option<[[f64; 3]; SURFACE_TERM_COUNT]> {
    if samples.len() < SURFACE_TERM_COUNT {
        return None;
    }
    let mut coefficients = None;
    for robust_pass in 0..3 {
        let mut normal = [[0.0_f64; SURFACE_TERM_COUNT]; SURFACE_TERM_COUNT];
        let mut right = [[0.0_f64; 3]; SURFACE_TERM_COUNT];
        for sample in samples {
            let weight = coefficients.map_or(1.0, |current| {
                let expected = evaluate_surface(current, sample.terms);
                let distance = color_distance(sample.color, expected);
                if distance <= 12.0 {
                    1.0
                } else {
                    12.0 / distance
                }
            });
            for row in 0..SURFACE_TERM_COUNT {
                for (entry, column_term) in normal[row].iter_mut().zip(sample.terms) {
                    *entry += weight * sample.terms[row] * column_term;
                }
                for (entry, color) in right[row].iter_mut().zip(sample.color) {
                    *entry += weight * sample.terms[row] * color;
                }
            }
        }
        let regularization = samples.len() as f64 * 1.0e-10;
        for (index, row) in normal.iter_mut().enumerate() {
            row[index] += regularization;
        }
        coefficients = solve_surface(normal, right);
        if coefficients.is_none() || robust_pass == 2 {
            break;
        }
    }
    coefficients
}

fn evaluate_surface(
    coefficients: [[f64; 3]; SURFACE_TERM_COUNT],
    terms: [f64; SURFACE_TERM_COUNT],
) -> [f64; 3] {
    let mut color = [0.0; 3];
    for channel in 0..3 {
        color[channel] = terms
            .iter()
            .zip(coefficients)
            .map(|(term, coefficient)| term * coefficient[channel])
            .sum();
    }
    color
}

fn color_distance(actual: [f64; 3], expected: [f64; 3]) -> f64 {
    let red = actual[0] - expected[0];
    let green = actual[1] - expected[1];
    let blue = actual[2] - expected[2];
    (0.2126 * red * red + 0.7152 * green * green + 0.0722 * blue * blue).sqrt()
}

fn solve_surface(
    normal: [[f64; SURFACE_TERM_COUNT]; SURFACE_TERM_COUNT],
    right: [[f64; 3]; SURFACE_TERM_COUNT],
) -> Option<[[f64; 3]; SURFACE_TERM_COUNT]> {
    let mut augmented = [[0.0_f64; SURFACE_TERM_COUNT + 3]; SURFACE_TERM_COUNT];
    for row in 0..SURFACE_TERM_COUNT {
        augmented[row][..SURFACE_TERM_COUNT].copy_from_slice(&normal[row]);
        augmented[row][SURFACE_TERM_COUNT..].copy_from_slice(&right[row]);
    }

    for pivot in 0..SURFACE_TERM_COUNT {
        let best_row = (pivot..SURFACE_TERM_COUNT).max_by(|left, right| {
            augmented[*left][pivot]
                .abs()
                .total_cmp(&augmented[*right][pivot].abs())
        })?;
        if augmented[best_row][pivot].abs() < 1.0e-12 {
            return None;
        }
        augmented.swap(pivot, best_row);
        let divisor = augmented[pivot][pivot];
        for entry in augmented[pivot].iter_mut().skip(pivot) {
            *entry /= divisor;
        }
        let pivot_row = augmented[pivot];
        for (row_index, row) in augmented.iter_mut().enumerate() {
            if row_index == pivot {
                continue;
            }
            let multiplier = row[pivot];
            for (entry, pivot_entry) in row.iter_mut().zip(pivot_row).skip(pivot) {
                *entry -= multiplier * pivot_entry;
            }
        }
    }

    let mut coefficients = [[0.0; 3]; SURFACE_TERM_COUNT];
    for row in 0..SURFACE_TERM_COUNT {
        coefficients[row].copy_from_slice(&augmented[row][SURFACE_TERM_COUNT..]);
    }
    coefficients
        .iter()
        .flatten()
        .all(|coefficient| coefficient.is_finite())
        .then_some(coefficients)
}

fn estimate_corner_colors(image: &RgbaImage) -> [[f32; 3]; 4] {
    let patch_width = (image.width() / 20).clamp(1, 32);
    let patch_height = (image.height() / 20).clamp(1, 32);
    [
        median_patch(image, 0, 0, patch_width, patch_height),
        median_patch(
            image,
            image.width() - patch_width,
            0,
            patch_width,
            patch_height,
        ),
        median_patch(
            image,
            0,
            image.height() - patch_height,
            patch_width,
            patch_height,
        ),
        median_patch(
            image,
            image.width() - patch_width,
            image.height() - patch_height,
            patch_width,
            patch_height,
        ),
    ]
}

fn median_patch(
    image: &RgbaImage,
    start_x: u32,
    start_y: u32,
    width: u32,
    height: u32,
) -> [f32; 3] {
    let mut channels = [Vec::new(), Vec::new(), Vec::new()];
    for y in start_y..start_y + height {
        for x in start_x..start_x + width {
            let pixel = image.get_pixel(x, y).0;
            for channel in 0..3 {
                channels[channel].push(pixel[channel]);
            }
        }
    }
    let mut median = [0.0; 3];
    for channel in 0..3 {
        channels[channel].sort_unstable();
        median[channel] = f32::from(channels[channel][channels[channel].len() / 2]);
    }
    median
}

fn bilinear_color(corners: [[f32; 3]; 4], horizontal: f32, vertical: f32) -> [f32; 3] {
    let mut color = [0.0; 3];
    for channel in 0..3 {
        let top = corners[0][channel] * (1.0 - horizontal) + corners[1][channel] * horizontal;
        let bottom = corners[2][channel] * (1.0 - horizontal) + corners[3][channel] * horizontal;
        color[channel] = top * (1.0 - vertical) + bottom * vertical;
    }
    color
}

fn quantize_mask(values: &[f32]) -> Vec<u8> {
    values
        .iter()
        .map(|value| (value.clamp(0.0, 1.0) * 255.0).round() as u8)
        .collect()
}

fn source_bounded_alpha(
    source: &RgbaImage,
    model_alpha: &[u8],
) -> Result<AlphaPlane, InferenceError> {
    if source.pixels().len() != model_alpha.len() {
        return Err(InferenceError::InvalidOutput(format!(
            "source contains {} pixels but resized alpha contains {} values",
            source.pixels().len(),
            model_alpha.len()
        )));
    }
    let values = source
        .pixels()
        .zip(model_alpha.iter().copied())
        .map(|(pixel, mask)| ((u16::from(pixel[3]) * u16::from(mask) + 127) / 255) as u8)
        .collect();
    Ok(AlphaPlane {
        width: source.width(),
        height: source.height(),
        values,
    })
}

fn resize_mask_bilinear(
    source: &[f32],
    source_width: usize,
    source_height: usize,
    target_width: usize,
    target_height: usize,
) -> Vec<f32> {
    if source_width == target_width && source_height == target_height {
        return source.to_vec();
    }
    let mut output = vec![0.0; target_width.saturating_mul(target_height)];
    for target_y in 0..target_height {
        let source_y = ((target_y as f32 + 0.5) * source_height as f32 / target_height as f32
            - 0.5)
            .clamp(0.0, source_height.saturating_sub(1) as f32);
        let y0 = source_y.floor() as usize;
        let y1 = (y0 + 1).min(source_height - 1);
        let wy = source_y - y0 as f32;
        for target_x in 0..target_width {
            let source_x = ((target_x as f32 + 0.5) * source_width as f32 / target_width as f32
                - 0.5)
                .clamp(0.0, source_width.saturating_sub(1) as f32);
            let x0 = source_x.floor() as usize;
            let x1 = (x0 + 1).min(source_width - 1);
            let wx = source_x - x0 as f32;
            let top =
                source[y0 * source_width + x0] * (1.0 - wx) + source[y0 * source_width + x1] * wx;
            let bottom =
                source[y1 * source_width + x0] * (1.0 - wx) + source[y1 * source_width + x1] * wx;
            output[target_y * target_width + target_x] = top * (1.0 - wy) + bottom * wy;
        }
    }
    output
}

pub fn decode_image(path: &Path) -> Result<DynamicImage, InferenceError> {
    let encoded_bytes = path
        .metadata()
        .map_err(|source| InferenceError::Io {
            path: path.to_path_buf(),
            source,
        })?
        .len();
    if encoded_bytes > MAX_ENCODED_BYTES {
        return Err(InferenceError::InputLimit {
            path: path.to_path_buf(),
            reason: format!("encoded file is {encoded_bytes} bytes; limit is {MAX_ENCODED_BYTES}"),
        });
    }

    let dimensions = image_dimensions(path)?;
    validate_dimensions(path, dimensions)?;
    let mut file = File::open(path).map_err(|source| InferenceError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    let orientation = read_orientation(&mut file).unwrap_or(1);
    file.rewind().map_err(|source| InferenceError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    let mut reader = image::ImageReader::new(BufReader::new(file))
        .with_guessed_format()
        .map_err(|source| InferenceError::Io {
            path: path.to_path_buf(),
            source,
        })?;
    let mut limits = image::Limits::default();
    limits.max_image_width = Some(MAX_IMAGE_SIDE);
    limits.max_image_height = Some(MAX_IMAGE_SIDE);
    limits.max_alloc = Some(MAX_IMAGE_PIXELS * 4);
    reader.limits(limits);
    let image = reader.decode().map_err(|source| InferenceError::Decode {
        path: path.to_path_buf(),
        source,
    })?;
    Ok(match orientation {
        2 => image.fliph(),
        3 => image.rotate180(),
        4 => image.flipv(),
        5 => image.rotate90().fliph(),
        6 => image.rotate90(),
        7 => image.rotate270().fliph(),
        8 => image.rotate270(),
        _ => image,
    })
}

fn image_dimensions(path: &Path) -> Result<(u32, u32), InferenceError> {
    image::ImageReader::open(path)
        .map_err(|source| InferenceError::Io {
            path: path.to_path_buf(),
            source,
        })?
        .with_guessed_format()
        .map_err(|source| InferenceError::Io {
            path: path.to_path_buf(),
            source,
        })?
        .into_dimensions()
        .map_err(|source| InferenceError::Decode {
            path: path.to_path_buf(),
            source,
        })
}

fn validate_dimensions(path: &Path, (width, height): (u32, u32)) -> Result<(), InferenceError> {
    let pixels = u64::from(width).saturating_mul(u64::from(height));
    if width > MAX_IMAGE_SIDE || height > MAX_IMAGE_SIDE || pixels > MAX_IMAGE_PIXELS {
        return Err(InferenceError::InputLimit {
            path: path.to_path_buf(),
            reason: format!(
                "dimensions are {width}×{height} ({pixels} pixels); limits are {MAX_IMAGE_SIDE} per side and {MAX_IMAGE_PIXELS} pixels"
            ),
        });
    }
    Ok(())
}

fn read_orientation(file: &mut File) -> Option<u32> {
    ExifReader::new()
        .read_from_container(&mut BufReader::new(file))
        .ok()?
        .get_field(Tag::Orientation, In::PRIMARY)?
        .value
        .get_uint(0)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{
        io::{BufRead, BufReader, Write},
        net::{TcpListener, TcpStream},
        sync::{
            Arc, Barrier,
            atomic::{AtomicUsize, Ordering},
            mpsc,
        },
        time::{Duration, Instant},
    };

    fn download_test_model(url: String, bytes: &[u8], version: &str) -> ModelSpec {
        let mut model = ModelCatalog::embedded()
            .unwrap()
            .default_spec()
            .unwrap()
            .clone();
        model.version = version.to_owned();
        model.filename = "fixture.onnx".to_owned();
        model.download_url = url;
        model.size_bytes = bytes.len() as u64;
        model.sha256 = format!("{:x}", Sha256::digest(bytes));
        model
    }

    fn read_request_headers(stream: &TcpStream) -> String {
        let mut reader = BufReader::new(stream.try_clone().unwrap());
        let mut headers = String::new();
        loop {
            let mut line = String::new();
            reader.read_line(&mut line).unwrap();
            if line == "\r\n" || line.is_empty() {
                break;
            }
            headers.push_str(&line);
        }
        headers
    }

    fn write_response(
        stream: &mut TcpStream,
        status: &str,
        headers: &[(&str, String)],
        body: &[u8],
    ) {
        let mut response = format!("HTTP/1.1 {status}\r\nConnection: close\r\n");
        for (name, value) in headers {
            response.push_str(name);
            response.push_str(": ");
            response.push_str(value);
            response.push_str("\r\n");
        }
        response.push_str("\r\n");
        std::io::Write::write_all(stream, response.as_bytes()).unwrap();
        std::io::Write::write_all(stream, body).unwrap();
        stream.flush().unwrap();
    }

    fn write_chunked_response(stream: &mut TcpStream, etag: &str, body: &[u8]) {
        let headers = format!(
            "HTTP/1.1 200 OK\r\nConnection: close\r\nTransfer-Encoding: chunked\r\nETag: {etag}\r\n\r\n"
        );
        std::io::Write::write_all(stream, headers.as_bytes()).unwrap();
        std::io::Write::write_all(stream, format!("{:X}\r\n", body.len()).as_bytes()).unwrap();
        std::io::Write::write_all(stream, body).unwrap();
        std::io::Write::write_all(stream, b"\r\n0\r\n\r\n").unwrap();
        stream.flush().unwrap();
    }

    #[test]
    fn linked_runtime_identity_matches_the_pinned_cpu_profile() {
        let identity = cpu_runtime_identity().unwrap();
        assert_eq!(identity.engine, ONNX_RUNTIME_ENGINE);
        assert_eq!(identity.version, ONNX_RUNTIME_VERSION);
        assert_eq!(identity.rust_binding_version, ORT_RUST_BINDING_VERSION);
        assert_eq!(identity.api_version, ORT_API_VERSION);
        assert_eq!(identity.execution_provider, CPU_EXECUTION_PROVIDER);
        assert_eq!(identity.device_selection, DEVICE_SELECTION_POLICY);
        assert!(identity.queried_build_info.contains("git-commit-id="));
        assert!((1..=8).contains(&identity.intra_threads));
    }

    #[test]
    fn embedded_manifest_is_consistent() {
        let catalog = ModelCatalog::embedded().unwrap();
        let model = catalog.default_spec().unwrap();
        assert_eq!(model.sha256.len(), 64);
        assert_eq!(model.opset, 11);
        assert_eq!(model.input.name, "input.1");
        assert_eq!(model.input.shape, [1, 3, 320, 320]);
        assert_eq!(model.input.layout, TensorLayout::Nchw);
        assert_eq!(model.input.element_type, TensorDataType::Float32);
        assert_eq!(model.input.scale, PixelScale::MaxPixel);
        assert_eq!(model.input.resize, InputResize::Lanczos3U8);
        assert_eq!(model.output.name, "1959");
        assert_eq!(model.output.shape, [1, 1, 320, 320]);
        assert_eq!(model.output.element_type, TensorDataType::Float32);

        let qualification: ModelSpec =
            serde_json::from_str(include_str!("../../../models/qualification/u2netp.json"))
                .unwrap();
        assert_eq!(&qualification, model);

        let general_lite: ModelSpec = serde_json::from_str(include_str!(
            "../../../models/qualification/birefnet-general-lite-official-onnx.json"
        ))
        .unwrap();
        general_lite.validate().unwrap();
        assert_eq!(general_lite.input.resize, InputResize::BilinearU8);
    }

    #[test]
    fn manifest_rejects_unknown_fields_and_legacy_resize_aliases() {
        let mut unknown: serde_json::Value = serde_json::from_str(EMBEDDED_MANIFEST).unwrap();
        unknown["models"][0]["input"]["unexpected"] = serde_json::json!(true);
        assert!(serde_json::from_value::<ModelCatalog>(unknown).is_err());

        let mut legacy: serde_json::Value = serde_json::from_str(EMBEDDED_MANIFEST).unwrap();
        legacy["models"][0]["output"]["resize"] = serde_json::json!("lanczos8");
        assert!(serde_json::from_value::<ModelCatalog>(legacy).is_err());

        let mut missing_input_resize: serde_json::Value =
            serde_json::from_str(EMBEDDED_MANIFEST).unwrap();
        missing_input_resize["models"][0]["input"]
            .as_object_mut()
            .unwrap()
            .remove("resize");
        assert!(serde_json::from_value::<ModelCatalog>(missing_input_resize).is_err());

        let mut unknown_input_resize: serde_json::Value =
            serde_json::from_str(EMBEDDED_MANIFEST).unwrap();
        unknown_input_resize["models"][0]["input"]["resize"] =
            serde_json::json!("implementation-default");
        assert!(serde_json::from_value::<ModelCatalog>(unknown_input_resize).is_err());
    }

    #[test]
    fn model_contract_rejects_path_components() {
        let mut model = ModelCatalog::embedded()
            .unwrap()
            .default_spec()
            .unwrap()
            .clone();
        model.version = "../escape".to_owned();
        assert!(model.validate().is_err());

        let mut model = ModelCatalog::embedded()
            .unwrap()
            .default_spec()
            .unwrap()
            .clone();
        model.filename = "not-a-model.bin".to_owned();
        assert!(model.validate().is_err());
    }

    #[test]
    fn mask_resize_preserves_corners() {
        let resized = resize_mask_bilinear(&[0.0, 1.0, 1.0, 0.0], 2, 2, 3, 3);
        assert_eq!(resized[0], 0.0);
        assert_eq!(resized[2], 1.0);
        assert!((resized[4] - 0.5).abs() < 0.001);
    }

    #[test]
    fn minmax_covers_full_alpha_range() {
        assert_eq!(
            quantize_mask(&normalize_mask(&[2.0, 3.0, 4.0], MaskPostprocess::Minmax)),
            [0, 128, 255]
        );
    }

    #[test]
    fn final_prediction_alpha_is_source_bounded_and_rendered_exactly() {
        let source = RgbaImage::from_vec(
            2,
            2,
            vec![1, 2, 3, 255, 4, 5, 6, 128, 7, 8, 9, 1, 10, 11, 12, 0],
        )
        .unwrap();
        let alpha = source_bounded_alpha(&source, &[255, 255, 128, 255]).unwrap();
        assert_eq!(alpha.dimensions(), (2, 2));
        assert_eq!(alpha.values(), &[255, 128, 1, 0]);

        let prediction = BackgroundPrediction {
            source: source.clone(),
            alpha,
            rgb_resample_alpha: None,
            original_source: None,
        };
        assert_eq!(prediction.dimensions(), (2, 2));
        let rendered = prediction.into_rgba();
        assert_eq!(
            rendered.pixels().map(|pixel| pixel[3]).collect::<Vec<_>>(),
            [255, 128, 1, 0]
        );
        assert!(
            rendered
                .pixels()
                .zip(source.pixels())
                .all(|(output, input)| output.0[..3] == input.0[..3])
        );
    }

    #[test]
    fn final_prediction_rejects_a_mismatched_plane() {
        let source = RgbaImage::new(2, 2);
        let error = source_bounded_alpha(&source, &[0, 1, 2]).unwrap_err();
        assert!(error.to_string().contains("4 pixels"));
    }

    #[test]
    fn ai_strength_keeps_the_existing_mask_at_fifty() {
        let mask = [0.0, 0.1, 0.5, 0.9, 1.0];
        assert_eq!(adjust_mask_strength(&mask, 50), mask);
    }

    #[test]
    fn ai_strength_moves_mask_in_the_documented_direction() {
        let mask = [0.0, 0.1, 0.5, 0.9, 1.0];
        let preserve = adjust_mask_strength(&mask, 0);
        let aggressive = adjust_mask_strength(&mask, 100);

        assert!(
            preserve
                .iter()
                .zip(mask)
                .all(|(adjusted, original)| *adjusted >= original)
        );
        assert!(
            aggressive
                .iter()
                .zip(mask)
                .all(|(adjusted, original)| *adjusted <= original)
        );
        assert_eq!(preserve[0], 0.0);
        assert!((preserve[1] - 0.5).abs() < 0.000_001);
        assert!((preserve[2] - 0.9).abs() < 0.000_001);
        assert_eq!(preserve[4], 1.0);
        assert_eq!(aggressive[0], 0.0);
        assert!((aggressive[2] - 0.1).abs() < 0.000_001);
        assert!((aggressive[3] - 0.5).abs() < 0.000_001);
        assert_eq!(aggressive[4], 1.0);
    }

    #[test]
    fn cancellation_targets_the_registered_ort_run_and_cannot_be_reused() {
        let cancellation = InferenceCancellation::default();
        let active_run = cancellation.begin_run().expect("create run options");

        cancellation
            .request_cancel()
            .expect("forward termination to ONNX Runtime");
        assert!(cancellation.is_cancelled());
        drop(active_run);

        assert!(
            cancellation
                .inner
                .active_run
                .lock()
                .expect("inspect released run handle")
                .is_none(),
            "a completed run must release its termination handle"
        );
        assert!(matches!(
            cancellation.begin_run(),
            Err(InferenceError::Cancelled)
        ));
    }

    #[test]
    fn graphics_method_preserves_thin_marks_on_a_smooth_background() {
        let mut fixture = RgbaImage::from_pixel(320, 120, image::Rgba([90, 145, 210, 255]));
        for x in 54..266 {
            fixture.put_pixel(x, 34, image::Rgba([20, 28, 38, 255]));
        }
        for y in 52..70 {
            for x in (74..246).step_by(13) {
                fixture.put_pixel(x, y, image::Rgba([28, 35, 44, 255]));
            }
        }
        fixture.put_pixel(80, 60, image::Rgba([28, 35, 44, 128]));

        let output =
            remove_graphics_background(&DynamicImage::ImageRgba8(fixture.clone()), 50, false)
                .expect("remove smooth background");

        assert_eq!(output.dimensions(), fixture.dimensions());
        assert_eq!(&output.get_pixel(0, 0).0[..3], &[90, 145, 210]);
        assert_eq!(output.get_pixel(0, 0)[3], 0);
        assert!(output.get_pixel(100, 34)[3] >= 250);
        assert!(output.get_pixel(100, 60)[3] >= 250);
        assert!(output.get_pixel(80, 60)[3] <= 128);
        assert_eq!(&output.get_pixel(100, 34).0[..3], &[20, 28, 38]);
    }

    #[test]
    fn graphics_edge_policy_preserves_enclosed_matching_details() {
        let mut fixture = RgbaImage::from_pixel(96, 80, image::Rgba([250, 250, 250, 255]));
        for y in 16..64 {
            for x in 18..78 {
                fixture.put_pixel(x, y, image::Rgba([5, 5, 5, 255]));
            }
        }
        for y in 25..55 {
            for x in 28..68 {
                fixture.put_pixel(x, y, image::Rgba([250, 250, 250, 255]));
            }
        }
        fixture.put_pixel(48, 40, image::Rgba([250, 250, 250, 91]));

        let legacy =
            remove_graphics_background(&DynamicImage::ImageRgba8(fixture.clone()), 50, false)
                .expect("legacy graphics mask");
        let protected =
            remove_graphics_background(&DynamicImage::ImageRgba8(fixture.clone()), 50, true)
                .expect("edge-connected graphics mask");

        assert_eq!(legacy.get_pixel(0, 0)[3], 0);
        assert_eq!(protected.get_pixel(0, 0)[3], 0);
        assert_eq!(legacy.get_pixel(40, 35)[3], 0);
        assert_eq!(protected.get_pixel(40, 35)[3], 255);
        assert_eq!(protected.get_pixel(48, 40)[3], 91);
        assert_eq!(protected.get_pixel(20, 20)[3], 255);
        for (source, output) in fixture.pixels().zip(protected.pixels()) {
            assert_eq!(&source.0[..3], &output.0[..3]);
            assert!(output[3] <= source[3]);
        }
    }

    #[test]
    fn graphics_unmix_recovers_a_known_foreground_and_recomposes_within_one_byte() {
        let background = [255.0, 255.0, 255.0];
        let pixel = [128, 128, 128, 255];
        let matte = background_unmix_matte(pixel, background);
        assert!((matte - 127.0 / 255.0).abs() <= f32::EPSILON);
        for channel in 0..3 {
            let foreground = unmix_foreground_channel(pixel[channel], background[channel], matte);
            assert_eq!(foreground, 0);
            let recomposed = f32::from(foreground) * matte + background[channel] * (1.0 - matte);
            assert!((recomposed.round() - f32::from(pixel[channel])).abs() <= 1.0);
        }
        assert_eq!(background_unmix_matte([0, 0, 0, 255], background), 1.0);
        assert_eq!(
            background_unmix_matte([15, 20, 25, 180], [245.0, 245.0, 245.0]),
            1.0
        );
    }

    #[test]
    fn graphics_unmix_restores_antialias_rgb_and_keeps_strength_out_of_color() {
        let mut fixture = RgbaImage::from_pixel(96, 96, image::Rgba([255, 255, 255, 255]));
        let center = 47.5_f32;
        let radius = 27.0_f32;
        for y in 0..fixture.height() {
            for x in 0..fixture.width() {
                let dx = x as f32 - center;
                let dy = y as f32 - center;
                let coverage = (radius + 0.75 - (dx * dx + dy * dy).sqrt()).clamp(0.0, 1.0);
                let value = (255.0 * (1.0 - coverage)).round() as u8;
                fixture.put_pixel(x, y, image::Rgba([value, value, value, 255]));
            }
        }

        let mut outputs = Vec::new();
        for strength in [0, 50, 100] {
            let mut source = fixture.clone();
            let matte = graphics_background_unmix(&mut source, strength, false, None)
                .expect("clean antialias matte");
            outputs.push(BackgroundPrediction {
                source,
                alpha: matte.alpha,
                rgb_resample_alpha: Some(matte.rgb_resample_alpha),
                original_source: None,
            });
        }

        let rgb_planes = outputs
            .iter()
            .map(|prediction| {
                prediction
                    .source
                    .pixels()
                    .flat_map(|pixel| pixel.0[..3].iter().copied())
                    .collect::<Vec<_>>()
            })
            .collect::<Vec<_>>();
        assert_eq!(rgb_planes[0], rgb_planes[1]);
        assert_eq!(rgb_planes[1], rgb_planes[2]);

        let middle = &outputs[1];
        let partial = middle
            .alpha
            .values()
            .iter()
            .enumerate()
            .filter(|(_, alpha)| **alpha > 0 && **alpha < 255)
            .collect::<Vec<_>>();
        assert!(partial.len() >= 100, "expected a feathered curved edge");
        let distinct = partial
            .iter()
            .map(|(_, alpha)| **alpha)
            .collect::<std::collections::BTreeSet<_>>();
        assert!(distinct.len() >= 8, "expected multiple antialias levels");
        for (index, _) in partial {
            let pixel = middle.source.as_raw()[index * 4..index * 4 + 3].to_vec();
            assert!(
                pixel.iter().all(|channel| *channel <= 1),
                "pale RGB fringe at {index}"
            );
        }
        for index in 0..outputs[0].alpha.values().len() {
            assert!(outputs[0].alpha.values()[index] >= outputs[1].alpha.values()[index]);
            assert!(outputs[1].alpha.values()[index] >= outputs[2].alpha.values()[index]);
        }
    }

    #[test]
    fn graphics_unmix_keeps_low_coverage_samples_on_one_pixel_diagonals() {
        let mut fixture = RgbaImage::from_pixel(64, 64, image::Rgba([255, 255, 255, 255]));
        for coordinate in 8..56 {
            fixture.put_pixel(coordinate, coordinate, image::Rgba([60, 60, 60, 255]));
            fixture.put_pixel(
                coordinate,
                coordinate + 1,
                image::Rgba([220, 220, 220, 255]),
            );
            fixture.put_pixel(
                coordinate + 1,
                coordinate,
                image::Rgba([235, 235, 235, 255]),
            );
        }
        fixture.put_pixel(4, 50, image::Rgba([220, 220, 220, 255]));

        let mut source = fixture.clone();
        let matte = graphics_background_unmix(&mut source, 50, false, None)
            .expect("clean thin diagonal matte");
        let index = |x: usize, y: usize| y * 64 + x;
        assert_eq!(matte.alpha.values()[index(30, 31)], 35);
        assert_eq!(matte.alpha.values()[index(31, 30)], 20);
        assert!(
            matte.alpha.values()[index(4, 50)] < 35,
            "an isolated background-fit deviation must not be restored to full color support"
        );
        assert_eq!(source.get_pixel(30, 31).0[..3], [0, 0, 0]);
        assert_eq!(source.get_pixel(31, 30).0[..3], [0, 0, 0]);

        for (sample_index, (input, (cleaned, alpha))) in fixture
            .pixels()
            .zip(source.pixels().zip(matte.alpha.values()))
            .enumerate()
        {
            if sample_index == index(4, 50) {
                continue;
            }
            let alpha = f32::from(*alpha) / 255.0;
            for channel in 0..3 {
                let recomposed = f32::from(cleaned[channel]) * alpha + 255.0 * (1.0 - alpha);
                assert!(
                    (recomposed.round() - f32::from(input[channel])).abs() <= 1.0,
                    "thin-line sample did not recompose: input={input:?} cleaned={cleaned:?} alpha={alpha}"
                );
            }
        }
    }

    #[test]
    fn clean_edge_connectivity_protects_inner_white_and_its_antialias() {
        let mut fixture = RgbaImage::from_pixel(72, 64, image::Rgba([255, 255, 255, 255]));
        for y in 12..52 {
            for x in 12..60 {
                fixture.put_pixel(x, y, image::Rgba([0, 0, 0, 255]));
            }
        }
        for y in 21..43 {
            for x in 22..50 {
                fixture.put_pixel(x, y, image::Rgba([255, 255, 255, 255]));
            }
        }
        for y in 20..44 {
            fixture.put_pixel(21, y, image::Rgba([128, 128, 128, 255]));
            fixture.put_pixel(50, y, image::Rgba([128, 128, 128, 255]));
        }

        let mut all_matching_source = fixture.clone();
        let all_matching = graphics_background_unmix(&mut all_matching_source, 50, false, None)
            .expect("all-matching clean matte");
        let mut protected_source = fixture.clone();
        let protected = graphics_background_unmix(&mut protected_source, 50, true, None)
            .expect("edge-connected clean matte");

        assert_eq!(all_matching.alpha.values()[32 * 72 + 32], 0);
        assert_eq!(protected.alpha.values()[32 * 72 + 32], 255);
        assert_eq!(protected.alpha.values()[30 * 72 + 21], 255);
        assert_eq!(protected_source.get_pixel(21, 30).0, [128, 128, 128, 255]);
        assert_eq!(protected_source.get_pixel(12, 30).0, [0, 0, 0, 255]);
        assert_eq!(protected.alpha.values()[0], 0);
    }

    #[test]
    fn graphics_unmix_v2_hardens_only_the_foreground_side_and_fills_pinholes() {
        let mut fixture = RgbaImage::from_pixel(64, 64, image::Rgba([255, 255, 255, 255]));
        for y in 12..52 {
            for x in 12..52 {
                fixture.put_pixel(x, y, image::Rgba([0, 0, 0, 255]));
            }
        }
        for y in 22..42 {
            for x in 22..42 {
                fixture.put_pixel(x, y, image::Rgba([255, 255, 255, 255]));
            }
            fixture.put_pixel(21, y, image::Rgba([128, 128, 128, 255]));
        }
        fixture.put_pixel(11, 30, image::Rgba([220, 220, 220, 255]));
        fixture.put_pixel(12, 30, image::Rgba([128, 128, 128, 255]));
        fixture.put_pixel(13, 30, image::Rgba([80, 80, 80, 255]));
        fixture.put_pixel(16, 24, image::Rgba([250, 250, 250, 255]));

        let mut v1_source = fixture.clone();
        let v1 =
            graphics_background_unmix(&mut v1_source, 50, true, None).expect("V1 graphics matte");
        let mut v2_source = fixture;
        let v2 = graphics_background_unmix_v2(&mut v2_source, 50, true, None)
            .expect("V2 graphics matte");
        let index = |x: usize, y: usize| y * 64 + x;

        assert!(
            v2.alpha.values()[index(11, 30)] > 0 && v2.alpha.values()[index(11, 30)] < 128,
            "the outward edge must retain partial coverage"
        );
        assert!(
            v2.alpha.values()[index(12, 30)] < 255,
            "the background half of the fitted edge must remain feathered"
        );
        assert_eq!(v2.alpha.values()[index(13, 30)], 255);
        assert_eq!(v2_source.get_pixel(13, 30).0, [0, 0, 0, 255]);
        assert!(v1.alpha.values()[index(13, 30)] < 255);

        assert_eq!(v2.alpha.values()[index(16, 24)], 255);
        assert_eq!(v2_source.get_pixel(16, 24).0, [0, 0, 0, 255]);
        assert_eq!(v1_source.get_pixel(16, 24).0, [250, 250, 250, 255]);

        assert_eq!(v2.alpha.values()[index(30, 30)], 255);
        assert_eq!(v2_source.get_pixel(30, 30).0, [255, 255, 255, 255]);
        assert_eq!(v2.alpha.values()[index(21, 30)], 255);
        assert_eq!(v2_source.get_pixel(21, 30).0, [255, 255, 255, 255]);

        let mut identity = Sha256::new();
        identity.update(v2_source.as_raw());
        identity.update(v2.alpha.values());
        identity.update(v2.rgb_resample_alpha.values());
        assert_eq!(
            format!("{:x}", identity.finalize()),
            "b87cc447c831e209750e55bb8cbfaa79dede611a8c6f85ee0af7c672d5826695"
        );
    }

    #[test]
    fn graphics_unmix_v3_keeps_smooth_outer_curves_and_clean_opaque_inner_edges() {
        const SIDE: u32 = 96;
        const CENTER: f32 = 48.0;
        const SAMPLE_SIDE: u32 = 8;
        let dot_centers = [
            (75.0_f32, 48.0_f32),
            (21.0, 48.0),
            (48.0, 75.0),
            (48.0, 21.0),
        ];
        let mut fixture = RgbaImage::from_fn(SIDE, SIDE, |x, y| {
            let mut black_samples = 0_u32;
            for sample_y in 0..SAMPLE_SIDE {
                for sample_x in 0..SAMPLE_SIDE {
                    let sample_x = x as f32 + (sample_x as f32 + 0.5) / SAMPLE_SIDE as f32;
                    let sample_y = y as f32 + (sample_y as f32 + 0.5) / SAMPLE_SIDE as f32;
                    let radius = ((sample_x - CENTER).powi(2) + (sample_y - CENTER).powi(2)).sqrt();
                    let intentional_dot = dot_centers.iter().any(|(dot_x, dot_y)| {
                        (sample_x - dot_x).powi(2) + (sample_y - dot_y).powi(2) <= 2.0_f32.powi(2)
                    });
                    black_samples += u32::from((20.0..=34.0).contains(&radius) && !intentional_dot);
                }
            }
            let black_coverage = black_samples as f32 / (SAMPLE_SIDE * SAMPLE_SIDE) as f32;
            let value = (255.0 * (1.0 - black_coverage)).round() as u8;
            image::Rgba([value, value, value, 255])
        });
        let pinhole = (65_u32, 67_u32);
        fixture.put_pixel(pinhole.0, pinhole.1, image::Rgba([255, 255, 255, 255]));

        let mut v1_source = fixture.clone();
        let v1 = graphics_background_unmix(&mut v1_source, 50, true, None)
            .expect("V1 smooth-circle matte");
        let mut v3_source = fixture;
        let v3 = graphics_background_unmix_v3(&mut v3_source, 50, true, None)
            .expect("V3 smooth-circle matte");

        let mut outer_alpha_levels = std::collections::BTreeSet::new();
        let mut inner_rgb_levels = std::collections::BTreeSet::new();
        for y in 0..SIDE {
            for x in 0..SIDE {
                let index = y as usize * SIDE as usize + x as usize;
                let radius = (((x as f32 + 0.5) - CENTER).powi(2)
                    + ((y as f32 + 0.5) - CENTER).powi(2))
                .sqrt();
                if radius >= 33.5 && v1.alpha.values()[index] > 0 && v1.alpha.values()[index] < 255
                {
                    assert_eq!(
                        v3.alpha.values()[index],
                        v1.alpha.values()[index],
                        "V3 changed continuous exterior coverage at ({x}, {y})"
                    );
                    outer_alpha_levels.insert(v3.alpha.values()[index]);
                }
                if (18.5..=21.5).contains(&radius) {
                    let pixel = v3_source.get_pixel(x, y);
                    assert_eq!(v3.alpha.values()[index], 255, "inward fade at ({x}, {y})");
                    assert_eq!(pixel[0], pixel[1]);
                    assert_eq!(pixel[1], pixel[2]);
                    if pixel[0] > 0 && pixel[0] < 255 {
                        inner_rgb_levels.insert(pixel[0]);
                    }
                }
            }
        }
        assert!(
            outer_alpha_levels.len() >= 8,
            "V3 exterior curve collapsed to {outer_alpha_levels:?}"
        );
        assert!(
            inner_rgb_levels.len() >= 4,
            "V3 protected curve lost its opaque RGB coverage ramp: {inner_rgb_levels:?}"
        );
        for (x, y) in dot_centers {
            let pixel = v3_source.get_pixel(x as u32, y as u32);
            assert_eq!(
                v3.alpha.values()[y as usize * SIDE as usize + x as usize],
                255
            );
            assert!(pixel[0] >= 248, "intentional dot at ({x}, {y}) was filled");
        }
        assert_eq!(v3_source.get_pixel(pinhole.0, pinhole.1).0, [0, 0, 0, 255]);

        let exterior = graphics_background_reachable(&v3_source, v3.alpha.values(), None)
            .expect("V3 exterior connectivity");
        for (index, alpha) in v3.alpha.values().iter().copied().enumerate() {
            if alpha > 0 && alpha < 255 {
                assert_eq!(
                    exterior[index], GRAPHICS_EXTERIOR_REACHABLE,
                    "V3 left enclosed partial alpha at index {index}"
                );
            }
        }
    }

    #[test]
    fn graphics_unmix_v3_falls_back_exactly_to_v1_for_colored_artwork() {
        let mut fixture = RgbaImage::from_pixel(64, 48, image::Rgba([250, 250, 250, 255]));
        for y in 10..38 {
            for x in 8..28 {
                fixture.put_pixel(x, y, image::Rgba([220, 30, 45, 255]));
            }
            for x in 36..56 {
                fixture.put_pixel(x, y, image::Rgba([20, 80, 220, 255]));
            }
        }
        for y in 17..31 {
            for x in 14..22 {
                fixture.put_pixel(x, y, image::Rgba([250, 250, 250, 255]));
            }
        }

        let mut v1_source = fixture.clone();
        let v1 = graphics_background_unmix(&mut v1_source, 50, true, None)
            .expect("V1 colored-graphics matte");
        let mut v3_source = fixture;
        let v3 = graphics_background_unmix_v3(&mut v3_source, 50, true, None)
            .expect("V3 colored-graphics fallback");

        assert_eq!(v3_source, v1_source);
        assert_eq!(v3.alpha.values(), v1.alpha.values());
        assert_eq!(
            v3.rgb_resample_alpha.values(),
            v1.rgb_resample_alpha.values()
        );
    }

    #[test]
    fn dimensions_enforce_area_and_side_limits() {
        let path = Path::new("oversized.png");
        assert!(validate_dimensions(path, (12_000, 12_000)).is_ok());
        assert!(validate_dimensions(path, (20_000, 20_000)).is_err());
        assert!(validate_dimensions(path, (65_536, 1)).is_err());
    }

    #[test]
    fn model_store_distinguishes_verified_and_corrupt_cache() {
        let directory = tempfile::tempdir().unwrap();
        let store = ModelStore::new(directory.path().to_path_buf());
        let mut model = ModelCatalog::embedded()
            .unwrap()
            .default_spec()
            .unwrap()
            .clone();
        model.version = "cache-test".to_owned();
        model.filename = "tiny.onnx".to_owned();
        model.size_bytes = 3;
        model.sha256 =
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad".to_owned();
        let path = store.model_path(&model);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(&path, b"abc").unwrap();
        assert_eq!(store.status(&model).state, ModelState::Ready);
        assert_eq!(store.ensure_model(&model, |_| {}).unwrap(), path);

        fs::write(&path, b"abd").unwrap();
        assert_eq!(store.status(&model).state, ModelState::Corrupt);
    }

    #[test]
    fn verified_partial_download_resumes_only_with_its_matching_etag() {
        let bytes = (0..(512 * 1024))
            .map(|index| (index % 251) as u8)
            .collect::<Vec<_>>();
        let split = bytes.len() / 2;
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let address = listener.local_addr().unwrap();
        let server_bytes = bytes.clone();
        let server = std::thread::spawn(move || {
            let (mut first, _) = listener.accept().unwrap();
            let first_headers = read_request_headers(&first).to_ascii_lowercase();
            assert!(!first_headers.contains("range:"));
            write_chunked_response(&mut first, "\"model-revision-1\"", &server_bytes[..split]);
            drop(first);

            let (mut second, _) = listener.accept().unwrap();
            let second_headers = read_request_headers(&second).to_ascii_lowercase();
            assert!(second_headers.contains(&format!("range: bytes={split}-")));
            assert!(second_headers.contains("if-range: \"model-revision-1\""));
            write_response(
                &mut second,
                "206 Partial Content",
                &[
                    ("Content-Length", (server_bytes.len() - split).to_string()),
                    (
                        "Content-Range",
                        format!(
                            "bytes {split}-{}/{}",
                            server_bytes.len() - 1,
                            server_bytes.len()
                        ),
                    ),
                    ("ETag", "\"model-revision-1\"".to_owned()),
                ],
                &server_bytes[split..],
            );
        });

        let directory = tempfile::tempdir().unwrap();
        let store = ModelStore::new(directory.path().join("models"));
        let model = download_test_model(
            format!("http://{address}/model.onnx"),
            &bytes,
            "resume-test",
        );
        assert!(store.ensure_model(&model, |_| {}).is_err());
        let destination = store.model_path(&model);
        assert!(partial_download_path(&destination).exists());
        assert!(partial_download_state_path(&destination).exists());
        let partial = load_partial_download(
            &partial_download_path(&destination),
            &partial_download_state_path(&destination),
            &model,
        )
        .unwrap()
        .expect("retain a resumable partial");
        assert_eq!(partial.downloaded, split as u64);
        assert_eq!(partial.state.etag, "\"model-revision-1\"");

        let installed = store.ensure_model(&model, |_| {}).unwrap();
        server.join().unwrap();
        assert_eq!(fs::read(installed).unwrap(), bytes);
        assert!(!partial_download_path(&destination).exists());
        assert!(!partial_download_state_path(&destination).exists());
    }

    #[test]
    fn changed_etag_discards_the_partial_and_restarts_from_zero() {
        let original = vec![7_u8; 128 * 1024];
        let replacement = vec![9_u8; 128 * 1024];
        let split = original.len() / 2;
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let address = listener.local_addr().unwrap();
        let first_body = original.clone();
        let final_body = replacement.clone();
        let server = std::thread::spawn(move || {
            let (mut first, _) = listener.accept().unwrap();
            let _ = read_request_headers(&first);
            write_chunked_response(&mut first, "\"old-revision\"", &first_body[..split]);
            drop(first);

            let (mut resume, _) = listener.accept().unwrap();
            let resume_headers = read_request_headers(&resume).to_ascii_lowercase();
            assert!(resume_headers.contains(&format!("range: bytes={split}-")));
            assert!(resume_headers.contains("if-range: \"old-revision\""));
            write_response(
                &mut resume,
                "200 OK",
                &[
                    ("Content-Length", final_body.len().to_string()),
                    ("ETag", "\"new-revision\"".to_owned()),
                ],
                &final_body,
            );

            let (mut restart, _) = listener.accept().unwrap();
            let restart_headers = read_request_headers(&restart).to_ascii_lowercase();
            assert!(!restart_headers.contains("range:"));
            assert!(!restart_headers.contains("if-range:"));
            write_response(
                &mut restart,
                "200 OK",
                &[
                    ("Content-Length", final_body.len().to_string()),
                    ("ETag", "\"new-revision\"".to_owned()),
                ],
                &final_body,
            );
        });

        let directory = tempfile::tempdir().unwrap();
        let store = ModelStore::new(directory.path().join("models"));
        let model = download_test_model(
            format!("http://{address}/model.onnx"),
            &replacement,
            "etag-change-test",
        );
        assert!(store.ensure_model(&model, |_| {}).is_err());
        assert!(
            load_partial_download(
                &partial_download_path(&store.model_path(&model)),
                &partial_download_state_path(&store.model_path(&model)),
                &model,
            )
            .unwrap()
            .is_some()
        );
        let installed = store.ensure_model(&model, |_| {}).unwrap();
        server.join().unwrap();
        assert_eq!(fs::read(installed).unwrap(), replacement);
    }

    #[test]
    fn two_callers_share_one_cross_process_download_lock() {
        let bytes = vec![42_u8; 256 * 1024];
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        listener.set_nonblocking(true).unwrap();
        let address = listener.local_addr().unwrap();
        let requests = Arc::new(AtomicUsize::new(0));
        let server_requests = Arc::clone(&requests);
        let server_body = bytes.clone();
        let (shutdown_tx, shutdown_rx) = mpsc::channel();
        let server = std::thread::spawn(move || {
            let deadline = Instant::now() + Duration::from_secs(10);
            let mut served = false;
            while Instant::now() < deadline {
                if shutdown_rx.try_recv().is_ok() {
                    break;
                }
                match listener.accept() {
                    Ok((mut stream, _)) => {
                        server_requests.fetch_add(1, Ordering::SeqCst);
                        let _ = read_request_headers(&stream);
                        if !served {
                            served = true;
                            std::thread::sleep(Duration::from_millis(75));
                            write_response(
                                &mut stream,
                                "200 OK",
                                &[
                                    ("Content-Length", server_body.len().to_string()),
                                    ("ETag", "\"shared-revision\"".to_owned()),
                                ],
                                &server_body,
                            );
                        }
                    }
                    Err(error) if error.kind() == std::io::ErrorKind::WouldBlock => {
                        std::thread::sleep(Duration::from_millis(5));
                    }
                    Err(error) => panic!("accept test server: {error}"),
                }
            }
            assert!(served, "a caller never reached the download server");
        });

        let directory = tempfile::tempdir().unwrap();
        let store = Arc::new(ModelStore::new(directory.path().join("models")));
        let model = Arc::new(download_test_model(
            format!("http://{address}/model.onnx"),
            &bytes,
            "lock-test",
        ));
        let barrier = Arc::new(Barrier::new(3));
        let first = {
            let store = Arc::clone(&store);
            let model = Arc::clone(&model);
            let barrier = Arc::clone(&barrier);
            std::thread::spawn(move || {
                barrier.wait();
                store.ensure_model(&model, |_| {})
            })
        };
        let second = {
            let store = Arc::clone(&store);
            let model = Arc::clone(&model);
            let barrier = Arc::clone(&barrier);
            std::thread::spawn(move || {
                barrier.wait();
                store.ensure_model(&model, |_| {})
            })
        };
        barrier.wait();
        assert_eq!(first.join().unwrap().unwrap(), store.model_path(&model));
        assert_eq!(second.join().unwrap().unwrap(), store.model_path(&model));
        shutdown_tx.send(()).unwrap();
        server.join().unwrap();
        assert_eq!(requests.load(Ordering::SeqCst), 1);
    }

    #[cfg(unix)]
    #[test]
    fn model_store_never_accepts_a_symlinked_artifact() {
        use std::os::unix::fs::symlink;

        let directory = tempfile::tempdir().unwrap();
        let store = ModelStore::new(directory.path().join("models"));
        let mut model = ModelCatalog::embedded()
            .unwrap()
            .default_spec()
            .unwrap()
            .clone();
        model.version = "symlink-test".to_owned();
        model.filename = "tiny.onnx".to_owned();
        model.size_bytes = 3;
        model.sha256 =
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad".to_owned();
        let target = directory.path().join("target.onnx");
        fs::write(&target, b"abc").unwrap();
        let path = store.model_path(&model);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        symlink(&target, &path).unwrap();

        assert_eq!(store.status(&model).state, ModelState::Corrupt);
        assert!(verify_file(&path, &model).is_err());
    }

    #[test]
    fn embedded_ort_intra_threads_policy_loads_recommended_threads() {
        assert_eq!(load_ort_intra_threads_policy(), Some(8));
        assert!((1..=8).contains(&production_cpu_intra_threads()));
    }
}
