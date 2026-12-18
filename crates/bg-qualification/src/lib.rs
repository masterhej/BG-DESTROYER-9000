//! Content-addressed production alpha-plane export for model qualification.

use std::{
    collections::{BTreeMap, BTreeSet},
    fs::{self, File},
    io::{Read, Write},
    path::{Component, Path, PathBuf},
};

use bg_inference::{
    AlphaPlane, CPU_EXECUTION_PROVIDER, CPU_INTRA_THREADS_POLICY, DEVICE_SELECTION_POLICY,
    GRAPH_OPTIMIZATION_LEVEL, ModelSpec, ONNX_RUNTIME_ENGINE, ONNX_RUNTIME_VERSION,
    ORT_API_VERSION, ORT_RUST_BINDING_VERSION, OnnxBackgroundRemover, cpu_runtime_identity,
};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use tempfile::NamedTempFile;
use thiserror::Error;

const DESCRIPTOR_SCHEMA_VERSION: u32 = 2;
const BUILD_MANIFEST_SCHEMA_VERSION: u32 = 1;
const PREDICTION_INDEX_SCHEMA_VERSION: u32 = 2;
const RUN_REPORT_SCHEMA_VERSION: u32 = 2;
const APPLICATION_ID: &str = "bg-destroyer-9000";
const METRIC_PROTOCOL: &str = "bgd-alpha-quality-v1";
const INFERENCE_DEVICE: &str = "cpu";
const PREPROCESSING_CONTRACT: &str = "bg-inference-oriented-rgb-v2";
const POSTPROCESSING_CONTRACT: &str = "bg-inference-final-alpha-u8-v1";
const REMOVAL_STRENGTH: u8 = 50;
const RETAINED_RUNNER_PATH: &str = "runner/bg-qualification-runner.bin";
const RETAINED_BUILD_MANIFEST_PATH: &str = "runner/runner-build-manifest.json";
const UNBOUND_DEVELOPMENT_REVISION: &str = "0000000000000000000000000000000000000000";
const MAX_DESCRIPTOR_BYTES: u64 = 16 * 1024 * 1024;
const MAX_BUILD_MANIFEST_BYTES: u64 = 1024 * 1024;
const MAX_RUNNER_ARTIFACT_BYTES: u64 = 1024 * 1024 * 1024;
const MAX_MODEL_CONTRACT_BYTES: u64 = 1024 * 1024;
const MAX_MODEL_ARTIFACT_BYTES: u64 = 2 * 1024 * 1024 * 1024;
const MAX_INPUT_BYTES: u64 = 1024 * 1024 * 1024;
const MAX_IMAGE_SIDE: u32 = 65_535;
const MAX_IMAGE_PIXELS: u64 = 150_000_000;
const MAX_CORPUS_DEPENDENCIES: usize = 64;
const MAX_CORPUS_METADATA_BYTES: u64 = 64 * 1024 * 1024;
const MAX_CORPUS_ARTIFACTS: usize = 20_000;
const MAX_CORPUS_CASES: usize = 10_000;

#[derive(Debug, Error)]
pub enum QualificationError {
    #[error("invalid qualification contract: {0}")]
    Contract(String),
    #[error("file I/O failed at {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: std::io::Error,
    },
    #[error("invalid JSON at {path}: {source}")]
    Json {
        path: PathBuf,
        #[source]
        source: serde_json::Error,
    },
    #[error("production inference failed: {0}")]
    Inference(#[from] bg_inference::InferenceError),
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct RunDescriptor {
    schema_version: u32,
    producer_version: String,
    producer_revision: String,
    runner: RunnerBinding,
    corpus: CorpusBinding,
    metric_protocol: String,
    inference_version: String,
    preprocessing_contract: String,
    postprocessing_contract: String,
    removal_strength: u8,
    model: ModelBinding,
    cases: Vec<CaseBinding>,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct RunnerBinding {
    build_manifest_path: String,
    build_manifest_sha256: String,
    build_manifest_size_bytes: u64,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct CorpusBinding {
    id: String,
    manifest_path: String,
    manifest_sha256: String,
    manifest_size_bytes: u64,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct ModelBinding {
    id: String,
    contract_sha256: String,
    contract_size_bytes: u64,
    artifact_sha256: String,
    artifact_size_bytes: u64,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct CaseBinding {
    id: String,
    input_path: String,
    input_sha256: String,
    input_size_bytes: u64,
    output_width: u32,
    output_height: u32,
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
struct RunnerBuildManifest {
    schema_version: u32,
    application: String,
    runner: RunnerBuildIdentity,
    runtime: RuntimeBuildIdentity,
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
struct RunnerBuildIdentity {
    crate_name: String,
    version: String,
    revision: String,
    revision_binding: String,
    target_triple: String,
    build_profile: String,
    rustc_version: String,
    artifact_sha256: String,
    artifact_size_bytes: u64,
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
struct RuntimeBuildIdentity {
    engine: String,
    version: String,
    device: String,
    queried_build_info: String,
    rust_binding: String,
    rust_binding_version: String,
    api_version: u32,
    linkage: String,
    execution_provider: String,
    device_selection: String,
    provider_options: ProviderOptions,
    session_options: SessionOptions,
    source: RuntimeSourceIdentity,
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
struct ProviderOptions {
    cpu_arena: bool,
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
struct SessionOptions {
    graph_optimization_level: String,
    intra_threads_policy: String,
    intra_threads: usize,
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
struct RuntimeSourceIdentity {
    binding: String,
    kind: Option<String>,
    locator: Option<String>,
    revision: Option<String>,
    sha256: Option<String>,
    build_flags: Option<String>,
}

#[derive(Clone, Debug)]
struct VerifiedRunnerIdentity {
    manifest: RunnerBuildManifest,
    manifest_sha256: String,
    manifest_size_bytes: u64,
    manifest_path: PathBuf,
}

#[derive(Debug, Deserialize)]
struct CorpusManifestDocument {
    schema_version: u32,
    corpus_id: String,
    metric_protocol: String,
    metric_contract: CorpusMetricContractBinding,
    exact_alpha_attestation_registry: CorpusMetadataBinding,
    catalogs: Vec<CorpusCatalogReference>,
    artifacts: Vec<CorpusArtifactBinding>,
    cases: Vec<CorpusCaseBinding>,
}

#[derive(Debug, Deserialize)]
struct CorpusMetricContractBinding {
    id: String,
    protocol_id: String,
    path: String,
    sha256: String,
    size_bytes: u64,
}

#[derive(Debug, Deserialize)]
struct CorpusMetadataBinding {
    id: String,
    path: String,
    sha256: String,
    size_bytes: u64,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct CorpusCatalogReference {
    path: String,
    sha256: String,
}

#[derive(Debug, Deserialize)]
struct CorpusCatalogDocument {
    schema_version: u32,
    catalog_id: String,
    artifacts: Vec<CorpusArtifactBinding>,
    cases: Vec<CorpusCaseBinding>,
}

#[derive(Debug, Deserialize)]
struct CorpusArtifactBinding {
    id: String,
    role: String,
    cache_path: String,
    width: u32,
    height: u32,
    exif_orientation: u8,
    sha256: String,
    size_bytes: u64,
}

#[derive(Debug, Deserialize)]
struct CorpusCaseBinding {
    id: String,
    input: String,
}

#[derive(Clone, Debug, Serialize)]
struct PredictionIndex {
    schema_version: u32,
    prediction_set_id: String,
    model_id: String,
    corpus_id: String,
    corpus_manifest_sha256: String,
    metric_protocol: String,
    provenance: Provenance,
    predictions: Vec<PredictionRow>,
}

#[derive(Clone, Debug, Serialize)]
struct Provenance {
    producer: ProducerProvenance,
    runner: RunnerProvenance,
    model: ModelProvenance,
    inference: RuntimeBuildIdentity,
    contracts: ContractProvenance,
    numeric_settings: NumericSettings,
}

#[derive(Clone, Debug, Serialize)]
struct ProducerProvenance {
    application: &'static str,
    version: &'static str,
    revision: String,
}

#[derive(Clone, Debug, Serialize)]
struct RunnerProvenance {
    artifact_path: &'static str,
    artifact_sha256: String,
    artifact_size_bytes: u64,
    build_manifest_path: &'static str,
    build_manifest_sha256: String,
    build_manifest_size_bytes: u64,
    target_triple: String,
    build_profile: String,
    rustc_version: String,
}

#[derive(Clone, Debug, Serialize)]
struct ModelProvenance {
    artifact_sha256: String,
    manifest_sha256: String,
}

#[derive(Clone, Debug, Serialize)]
struct ContractProvenance {
    preprocessing: &'static str,
    postprocessing: &'static str,
}

#[derive(Clone, Copy, Debug, Serialize)]
struct NumericSettings {
    removal_strength: u8,
}

#[derive(Clone, Debug, Serialize)]
struct PredictionRow {
    case_id: String,
    path: String,
    sha256: String,
    size_bytes: u64,
    shape: [u32; 2],
    dtype: &'static str,
}

#[derive(Clone, Debug, Serialize)]
struct CaseReport {
    case_id: String,
    status: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    prediction: Option<PredictionRow>,
    #[serde(skip_serializing_if = "Option::is_none")]
    error: Option<CaseFailure>,
}

#[derive(Clone, Debug, Serialize)]
struct CaseFailure {
    code: &'static str,
    message: String,
}

#[derive(Clone, Debug, Serialize)]
struct IndexIdentity {
    path: &'static str,
    sha256: String,
    size_bytes: u64,
}

#[derive(Clone, Debug, Serialize)]
struct RunReportDocument {
    schema_version: u32,
    status: &'static str,
    prediction_set_id: String,
    descriptor_sha256: String,
    descriptor_size_bytes: u64,
    producer_revision_binding: &'static str,
    runtime_source_binding: String,
    runner_artifact: ArtifactIdentity,
    runner_build_manifest: ArtifactIdentity,
    corpus_scope: &'static str,
    corpus_case_count: usize,
    total_cases: usize,
    succeeded_cases: usize,
    failed_cases: usize,
    prediction_index: Option<IndexIdentity>,
    cases: Vec<CaseReport>,
}

#[derive(Clone, Debug, Serialize)]
struct ArtifactIdentity {
    sha256: String,
    size_bytes: u64,
}

#[derive(Clone, Debug)]
pub struct ExportSummary {
    pub status: &'static str,
    pub producer_revision_binding: &'static str,
    pub runtime_source_binding: String,
    pub corpus_scope: &'static str,
    pub corpus_case_count: usize,
    pub prediction_set_id: String,
    pub total_cases: usize,
    pub succeeded_cases: usize,
    pub failed_cases: usize,
}

trait AlphaPredictor {
    fn predict(&self, path: &Path) -> Result<PredictedAlpha, String>;
}

struct PredictedAlpha {
    width: u32,
    height: u32,
    values: Vec<u8>,
}

impl AlphaPredictor for OnnxBackgroundRemover {
    fn predict(&self, path: &Path) -> Result<PredictedAlpha, String> {
        self.predict_background_with_strength(path, REMOVAL_STRENGTH)
            .map(|prediction| prediction.into_alpha())
            .map(PredictedAlpha::from)
            .map_err(|error| error.to_string())
    }
}

impl From<AlphaPlane> for PredictedAlpha {
    fn from(alpha: AlphaPlane) -> Self {
        let (width, height) = alpha.dimensions();
        Self {
            width,
            height,
            values: alpha.into_values(),
        }
    }
}

/// Atomically write a build manifest for the exact runner executable invoking this
/// function. The manifest is generated by, and later verified against, that binary.
pub fn write_build_manifest(path: &Path) -> Result<(), QualificationError> {
    let manifest = current_runner_build_manifest()?;
    write_atomic_new(path, &json_bytes(&manifest)?)
}

fn current_runner_build_manifest() -> Result<RunnerBuildManifest, QualificationError> {
    let executable = std::env::current_exe().map_err(|source| QualificationError::Io {
        path: PathBuf::from("current executable"),
        source,
    })?;
    let (artifact_sha256, artifact_size_bytes) = identify_regular_file(
        &executable,
        MAX_RUNNER_ARTIFACT_BYTES,
        "qualification runner executable",
    )?;
    let (revision, revision_binding) = embedded_runner_revision()?;
    let runtime = cpu_runtime_identity()?;
    if runtime.queried_build_info.is_empty()
        || runtime.queried_build_info.len() > 16 * 1024
        || runtime.queried_build_info.contains('\0')
    {
        return Err(QualificationError::Contract(
            "queried ONNX Runtime build information is invalid".to_owned(),
        ));
    }
    Ok(RunnerBuildManifest {
        schema_version: BUILD_MANIFEST_SCHEMA_VERSION,
        application: APPLICATION_ID.to_owned(),
        runner: RunnerBuildIdentity {
            crate_name: env!("CARGO_PKG_NAME").to_owned(),
            version: env!("CARGO_PKG_VERSION").to_owned(),
            revision,
            revision_binding: revision_binding.to_owned(),
            target_triple: env!("BG_QUALIFICATION_TARGET_TRIPLE").to_owned(),
            build_profile: env!("BG_QUALIFICATION_BUILD_PROFILE").to_owned(),
            rustc_version: env!("BG_QUALIFICATION_RUSTC_VERSION").to_owned(),
            artifact_sha256,
            artifact_size_bytes,
        },
        runtime: RuntimeBuildIdentity {
            engine: runtime.engine.to_owned(),
            version: runtime.version.to_owned(),
            device: INFERENCE_DEVICE.to_owned(),
            queried_build_info: runtime.queried_build_info.to_owned(),
            rust_binding: "ort".to_owned(),
            rust_binding_version: runtime.rust_binding_version.to_owned(),
            api_version: runtime.api_version,
            linkage: embedded_runtime_linkage()?.to_owned(),
            execution_provider: runtime.execution_provider.to_owned(),
            device_selection: runtime.device_selection.to_owned(),
            provider_options: ProviderOptions {
                cpu_arena: runtime.cpu_arena,
            },
            session_options: SessionOptions {
                graph_optimization_level: runtime.graph_optimization_level.to_owned(),
                intra_threads_policy: runtime.intra_threads_policy.to_owned(),
                intra_threads: runtime.intra_threads,
            },
            source: embedded_runtime_source()?,
        },
    })
}

fn embedded_runner_revision() -> Result<(String, &'static str), QualificationError> {
    match option_env!("BG_DESTROYER_BUILD_REVISION") {
        Some(value) if value == UNBOUND_DEVELOPMENT_REVISION => Err(QualificationError::Contract(
            "BG_DESTROYER_BUILD_REVISION must not use the reserved all-zero development identity"
                .to_owned(),
        )),
        Some(value) if !is_revision(value) => Err(QualificationError::Contract(
            "runner BG_DESTROYER_BUILD_REVISION is not a lowercase 40- or 64-character hash"
                .to_owned(),
        )),
        Some(value) => Ok((value.to_owned(), "embedded-build-revision")),
        None => Ok((
            UNBOUND_DEVELOPMENT_REVISION.to_owned(),
            "unbound-development",
        )),
    }
}

fn embedded_runtime_source() -> Result<RuntimeSourceIdentity, QualificationError> {
    let values = [
        env!("BG_QUALIFICATION_ORT_SOURCE_KIND"),
        env!("BG_QUALIFICATION_ORT_SOURCE_LOCATOR"),
        env!("BG_QUALIFICATION_ORT_SOURCE_REVISION"),
        env!("BG_QUALIFICATION_ORT_SOURCE_SHA256"),
        env!("BG_QUALIFICATION_ORT_BUILD_FLAGS"),
    ];
    if values.iter().all(|value| value.is_empty()) {
        return Ok(RuntimeSourceIdentity {
            binding: "unbound-development".to_owned(),
            kind: None,
            locator: None,
            revision: None,
            sha256: None,
            build_flags: None,
        });
    }
    if values.iter().any(|value| value.is_empty()) {
        return Err(QualificationError::Contract(
            "ORT build provenance must set all BG_DESTROYER_ORT_SOURCE_* and BG_DESTROYER_ORT_BUILD_FLAGS values together"
                .to_owned(),
        ));
    }
    require_id(values[0], "ORT source kind")?;
    require_safe_text(values[1], 4096, "ORT source locator")?;
    if !is_revision(values[2]) {
        return Err(QualificationError::Contract(
            "ORT source revision must be a lowercase 40- or 64-character hash".to_owned(),
        ));
    }
    require_sha256(values[3], "ORT source SHA-256")?;
    require_safe_text(values[4], 16 * 1024, "ORT build flags")?;
    Ok(RuntimeSourceIdentity {
        binding: "embedded-build-metadata".to_owned(),
        kind: Some(values[0].to_owned()),
        locator: Some(values[1].to_owned()),
        revision: Some(values[2].to_owned()),
        sha256: Some(values[3].to_owned()),
        build_flags: Some(values[4].to_owned()),
    })
}

fn embedded_runtime_linkage() -> Result<&'static str, QualificationError> {
    let linkage = env!("BG_QUALIFICATION_ORT_LINKAGE");
    let has_source = !env!("BG_QUALIFICATION_ORT_SOURCE_KIND").is_empty();
    match (linkage, has_source) {
        ("", false) => Ok("unrecorded-development"),
        ("static", true) => Ok(linkage),
        _ => Err(QualificationError::Contract(
            "BG_DESTROYER_ORT_LINKAGE must be static and must be set together with complete ORT source metadata"
                .to_owned(),
        )),
    }
}

fn require_safe_text(value: &str, maximum: usize, label: &str) -> Result<(), QualificationError> {
    if value.is_empty() || value.len() > maximum || value.contains('\0') {
        return Err(QualificationError::Contract(format!(
            "{label} must be non-empty UTF-8 without NUL bytes and at most {maximum} bytes"
        )));
    }
    Ok(())
}

fn validate_bound_runner_identity(
    descriptor_root: &Path,
    descriptor: &RunDescriptor,
) -> Result<VerifiedRunnerIdentity, QualificationError> {
    let path = checked_relative_path(
        descriptor_root,
        &descriptor.runner.build_manifest_path,
        "runner build manifest",
    )?;
    let bytes = read_regular_file(
        &path,
        Some((
            descriptor.runner.build_manifest_size_bytes,
            &descriptor.runner.build_manifest_sha256,
        )),
        MAX_BUILD_MANIFEST_BYTES,
        "runner build manifest",
    )?;
    let manifest: RunnerBuildManifest =
        serde_json::from_slice(&bytes).map_err(|source| QualificationError::Json {
            path: path.clone(),
            source,
        })?;
    let expected = current_runner_build_manifest()?;
    validate_build_manifest_contract(&manifest)?;
    if manifest != expected {
        return Err(QualificationError::Contract(
            "runner build manifest does not describe the invoking executable and linked runtime"
                .to_owned(),
        ));
    }
    if manifest.runner.revision != descriptor.producer_revision {
        return Err(QualificationError::Contract(
            "runner build manifest revision differs from the run descriptor".to_owned(),
        ));
    }
    Ok(VerifiedRunnerIdentity {
        manifest,
        manifest_sha256: sha256(&bytes),
        manifest_size_bytes: bytes.len() as u64,
        manifest_path: path,
    })
}

fn validate_build_manifest_contract(
    manifest: &RunnerBuildManifest,
) -> Result<(), QualificationError> {
    if manifest.schema_version != BUILD_MANIFEST_SCHEMA_VERSION
        || manifest.application != APPLICATION_ID
        || manifest.runner.crate_name != env!("CARGO_PKG_NAME")
        || manifest.runner.version != env!("CARGO_PKG_VERSION")
    {
        return Err(QualificationError::Contract(
            "runner build manifest application or schema identity is invalid".to_owned(),
        ));
    }
    require_sha256(&manifest.runner.artifact_sha256, "runner artifact SHA-256")?;
    require_bounded_size(
        manifest.runner.artifact_size_bytes,
        MAX_RUNNER_ARTIFACT_BYTES,
        "runner artifact size",
    )?;
    require_safe_text(&manifest.runner.target_triple, 256, "runner target triple")?;
    require_safe_text(&manifest.runner.build_profile, 64, "runner build profile")?;
    require_safe_text(&manifest.runner.rustc_version, 1024, "runner rustc version")?;
    if manifest.runtime.engine != ONNX_RUNTIME_ENGINE
        || manifest.runtime.version != ONNX_RUNTIME_VERSION
        || manifest.runtime.device != INFERENCE_DEVICE
        || manifest.runtime.rust_binding != "ort"
        || manifest.runtime.rust_binding_version != ORT_RUST_BINDING_VERSION
        || manifest.runtime.api_version != ORT_API_VERSION
        || manifest.runtime.execution_provider != CPU_EXECUTION_PROVIDER
        || manifest.runtime.device_selection != DEVICE_SELECTION_POLICY
        || !manifest.runtime.provider_options.cpu_arena
        || manifest.runtime.session_options.graph_optimization_level != GRAPH_OPTIMIZATION_LEVEL
        || manifest.runtime.session_options.intra_threads_policy != CPU_INTRA_THREADS_POLICY
        || manifest.runtime.session_options.intra_threads == 0
        || manifest.runtime.session_options.intra_threads > 8
    {
        return Err(QualificationError::Contract(
            "runner build manifest runtime profile differs from production CPU inference"
                .to_owned(),
        ));
    }
    require_safe_text(
        &manifest.runtime.queried_build_info,
        16 * 1024,
        "queried ORT build info",
    )?;
    match manifest.runtime.source.binding.as_str() {
        "unbound-development" if manifest.runtime.linkage == "unrecorded-development" => {}
        "embedded-build-metadata" if manifest.runtime.linkage == "static" => {}
        _ => {
            return Err(QualificationError::Contract(
                "ORT linkage and source binding are inconsistent".to_owned(),
            ));
        }
    }
    match manifest.runtime.source.binding.as_str() {
        "unbound-development"
            if manifest.runtime.source.kind.is_none()
                && manifest.runtime.source.locator.is_none()
                && manifest.runtime.source.revision.is_none()
                && manifest.runtime.source.sha256.is_none()
                && manifest.runtime.source.build_flags.is_none() => {}
        "embedded-build-metadata" => {
            let kind = manifest.runtime.source.kind.as_deref().ok_or_else(|| {
                QualificationError::Contract("ORT source kind is missing".to_owned())
            })?;
            let locator = manifest.runtime.source.locator.as_deref().ok_or_else(|| {
                QualificationError::Contract("ORT source locator is missing".to_owned())
            })?;
            let revision = manifest.runtime.source.revision.as_deref().ok_or_else(|| {
                QualificationError::Contract("ORT source revision is missing".to_owned())
            })?;
            let source_sha256 = manifest.runtime.source.sha256.as_deref().ok_or_else(|| {
                QualificationError::Contract("ORT source SHA-256 is missing".to_owned())
            })?;
            let flags = manifest
                .runtime
                .source
                .build_flags
                .as_deref()
                .ok_or_else(|| {
                    QualificationError::Contract("ORT build flags are missing".to_owned())
                })?;
            require_id(kind, "ORT source kind")?;
            require_safe_text(locator, 4096, "ORT source locator")?;
            if !is_revision(revision) {
                return Err(QualificationError::Contract(
                    "ORT source revision must be a lowercase immutable hash".to_owned(),
                ));
            }
            let queried_revision = manifest
                .runtime
                .queried_build_info
                .split(',')
                .map(str::trim)
                .find_map(|part| part.strip_prefix("git-commit-id="))
                .ok_or_else(|| {
                    QualificationError::Contract(
                        "queried ORT build info does not contain git-commit-id".to_owned(),
                    )
                })?;
            if queried_revision.len() < 7
                || !queried_revision
                    .bytes()
                    .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
                || !revision.starts_with(queried_revision)
            {
                return Err(QualificationError::Contract(
                    "declared ORT source revision contradicts queried runtime build info"
                        .to_owned(),
                ));
            }
            require_sha256(source_sha256, "ORT source SHA-256")?;
            require_safe_text(flags, 16 * 1024, "ORT build flags")?;
        }
        _ => {
            return Err(QualificationError::Contract(
                "ORT source binding and metadata are inconsistent".to_owned(),
            ));
        }
    }
    Ok(())
}

/// Export exact final alpha from the production Rust pipeline.
pub fn export_predictions(
    descriptor_path: &Path,
    model_contract_path: &Path,
    model_artifact_path: &Path,
    corpus_cache_root: &Path,
    output_root: &Path,
) -> Result<ExportSummary, QualificationError> {
    let descriptor_bytes = read_regular_file(
        descriptor_path,
        None,
        MAX_DESCRIPTOR_BYTES,
        "run descriptor",
    )?;
    let descriptor: RunDescriptor =
        serde_json::from_slice(&descriptor_bytes).map_err(|source| QualificationError::Json {
            path: descriptor_path.to_path_buf(),
            source,
        })?;
    validate_descriptor(&descriptor)?;
    let producer_revision_binding = validate_runner_build_revision(&descriptor.producer_revision)?;
    let descriptor_sha256 = sha256(&descriptor_bytes);
    let prediction_set_id = format!("bgdq-{descriptor_sha256}");

    let descriptor_root = descriptor_path.parent().ok_or_else(|| {
        QualificationError::Contract("run descriptor must have a parent directory".to_owned())
    })?;
    let runner = validate_bound_runner_identity(descriptor_root, &descriptor)?;
    let manifest_path = checked_relative_path(
        descriptor_root,
        &descriptor.corpus.manifest_path,
        "corpus manifest",
    )?;
    let manifest_bytes = read_regular_file(
        &manifest_path,
        Some((
            descriptor.corpus.manifest_size_bytes,
            &descriptor.corpus.manifest_sha256,
        )),
        MAX_DESCRIPTOR_BYTES,
        "corpus manifest",
    )?;
    let corpus_case_count =
        validate_corpus_descriptor_bindings(&descriptor, &manifest_bytes, &manifest_path)?;

    let contract_bytes = read_regular_file(
        model_contract_path,
        Some((
            descriptor.model.contract_size_bytes,
            &descriptor.model.contract_sha256,
        )),
        MAX_MODEL_CONTRACT_BYTES,
        "model contract",
    )?;
    let model: ModelSpec =
        serde_json::from_slice(&contract_bytes).map_err(|source| QualificationError::Json {
            path: model_contract_path.to_path_buf(),
            source,
        })?;
    model.validate()?;
    if model.id != descriptor.model.id
        || model.sha256 != descriptor.model.artifact_sha256
        || model.size_bytes != descriptor.model.artifact_size_bytes
    {
        return Err(QualificationError::Contract(
            "model contract identity differs from the run descriptor".to_owned(),
        ));
    }
    verify_regular_file(
        model_artifact_path,
        (
            descriptor.model.artifact_size_bytes,
            &descriptor.model.artifact_sha256,
        ),
        MAX_MODEL_ARTIFACT_BYTES,
        "model artifact",
    )?;
    let remover = OnnxBackgroundRemover::load(model_artifact_path, model)?;
    verify_regular_file(
        model_artifact_path,
        (
            descriptor.model.artifact_size_bytes,
            &descriptor.model.artifact_sha256,
        ),
        MAX_MODEL_ARTIFACT_BYTES,
        "model artifact after session load",
    )?;

    prepare_output_directory(output_root)?;
    retain_runner_evidence(output_root, &runner)?;
    let context = ExportContext {
        descriptor: &descriptor,
        descriptor_sha256: &descriptor_sha256,
        descriptor_size_bytes: descriptor_bytes.len() as u64,
        prediction_set_id: &prediction_set_id,
        producer_revision_binding,
        runner: &runner,
        corpus_case_count,
        corpus_cache_root,
        output_root,
    };
    export_with_predictor(context, &remover)
}

fn retain_runner_evidence(
    output_root: &Path,
    runner: &VerifiedRunnerIdentity,
) -> Result<(), QualificationError> {
    let evidence_root = output_root.join("runner");
    fs::create_dir(&evidence_root).map_err(|source| QualificationError::Io {
        path: evidence_root,
        source,
    })?;
    let executable = std::env::current_exe().map_err(|source| QualificationError::Io {
        path: PathBuf::from("current executable"),
        source,
    })?;
    verify_regular_file(
        &executable,
        (
            runner.manifest.runner.artifact_size_bytes,
            &runner.manifest.runner.artifact_sha256,
        ),
        MAX_RUNNER_ARTIFACT_BYTES,
        "qualification runner executable",
    )?;
    let manifest_bytes = read_regular_file(
        &runner.manifest_path,
        Some((runner.manifest_size_bytes, &runner.manifest_sha256)),
        MAX_BUILD_MANIFEST_BYTES,
        "runner build manifest",
    )?;
    copy_regular_file_atomic_new(
        &executable,
        &output_root.join(RETAINED_RUNNER_PATH),
        (
            runner.manifest.runner.artifact_size_bytes,
            &runner.manifest.runner.artifact_sha256,
        ),
        MAX_RUNNER_ARTIFACT_BYTES,
        "qualification runner executable",
    )?;
    write_atomic_new(
        &output_root.join(RETAINED_BUILD_MANIFEST_PATH),
        &manifest_bytes,
    )?;
    verify_regular_file(
        &executable,
        (
            runner.manifest.runner.artifact_size_bytes,
            &runner.manifest.runner.artifact_sha256,
        ),
        MAX_RUNNER_ARTIFACT_BYTES,
        "qualification runner executable after evidence retention",
    )
}

struct ExportContext<'a> {
    descriptor: &'a RunDescriptor,
    descriptor_sha256: &'a str,
    descriptor_size_bytes: u64,
    prediction_set_id: &'a str,
    producer_revision_binding: &'static str,
    runner: &'a VerifiedRunnerIdentity,
    corpus_case_count: usize,
    corpus_cache_root: &'a Path,
    output_root: &'a Path,
}

fn export_with_predictor(
    context: ExportContext<'_>,
    predictor: &dyn AlphaPredictor,
) -> Result<ExportSummary, QualificationError> {
    let planes_root = context.output_root.join("planes");
    fs::create_dir(&planes_root).map_err(|source| QualificationError::Io {
        path: planes_root.clone(),
        source,
    })?;

    let mut reports = Vec::with_capacity(context.descriptor.cases.len());
    let mut predictions = Vec::with_capacity(context.descriptor.cases.len());
    for case in &context.descriptor.cases {
        match export_case(
            case,
            context.corpus_cache_root,
            context.output_root,
            predictor,
        ) {
            Ok(prediction) => {
                predictions.push(prediction.clone());
                reports.push(CaseReport {
                    case_id: case.id.clone(),
                    status: "exported",
                    prediction: Some(prediction),
                    error: None,
                });
            }
            Err(error) => reports.push(CaseReport {
                case_id: case.id.clone(),
                status: "error",
                prediction: None,
                error: Some(error),
            }),
        }
    }

    if current_runner_build_manifest()? != context.runner.manifest {
        return Err(QualificationError::Contract(
            "qualification runner or linked runtime identity changed during the run".to_owned(),
        ));
    }

    let index_identity = if predictions.is_empty() {
        None
    } else {
        let index = PredictionIndex {
            schema_version: PREDICTION_INDEX_SCHEMA_VERSION,
            prediction_set_id: context.prediction_set_id.to_owned(),
            model_id: context.descriptor.model.id.clone(),
            corpus_id: context.descriptor.corpus.id.clone(),
            corpus_manifest_sha256: context.descriptor.corpus.manifest_sha256.clone(),
            metric_protocol: context.descriptor.metric_protocol.clone(),
            provenance: Provenance {
                producer: ProducerProvenance {
                    application: APPLICATION_ID,
                    version: env!("CARGO_PKG_VERSION"),
                    revision: context.descriptor.producer_revision.clone(),
                },
                runner: RunnerProvenance {
                    artifact_path: RETAINED_RUNNER_PATH,
                    artifact_sha256: context.runner.manifest.runner.artifact_sha256.clone(),
                    artifact_size_bytes: context.runner.manifest.runner.artifact_size_bytes,
                    build_manifest_path: RETAINED_BUILD_MANIFEST_PATH,
                    build_manifest_sha256: context.runner.manifest_sha256.clone(),
                    build_manifest_size_bytes: context.runner.manifest_size_bytes,
                    target_triple: context.runner.manifest.runner.target_triple.clone(),
                    build_profile: context.runner.manifest.runner.build_profile.clone(),
                    rustc_version: context.runner.manifest.runner.rustc_version.clone(),
                },
                model: ModelProvenance {
                    artifact_sha256: context.descriptor.model.artifact_sha256.clone(),
                    manifest_sha256: context.descriptor.model.contract_sha256.clone(),
                },
                inference: context.runner.manifest.runtime.clone(),
                contracts: ContractProvenance {
                    preprocessing: PREPROCESSING_CONTRACT,
                    postprocessing: POSTPROCESSING_CONTRACT,
                },
                numeric_settings: NumericSettings {
                    removal_strength: REMOVAL_STRENGTH,
                },
            },
            predictions,
        };
        let bytes = json_bytes(&index)?;
        let path = context.output_root.join("prediction-index.json");
        write_atomic_new(&path, &bytes)?;
        Some(IndexIdentity {
            path: "prediction-index.json",
            sha256: sha256(&bytes),
            size_bytes: bytes.len() as u64,
        })
    };

    let succeeded_cases = reports
        .iter()
        .filter(|report| report.status == "exported")
        .count();
    let failed_cases = reports.len() - succeeded_cases;
    let status = if failed_cases == 0 {
        "complete"
    } else {
        "incomplete"
    };
    let corpus_scope = if context.descriptor.cases.len() == context.corpus_case_count {
        "full"
    } else {
        "subset"
    };
    let report = RunReportDocument {
        schema_version: RUN_REPORT_SCHEMA_VERSION,
        status,
        prediction_set_id: context.prediction_set_id.to_owned(),
        descriptor_sha256: context.descriptor_sha256.to_owned(),
        descriptor_size_bytes: context.descriptor_size_bytes,
        producer_revision_binding: context.producer_revision_binding,
        runtime_source_binding: context.runner.manifest.runtime.source.binding.clone(),
        runner_artifact: ArtifactIdentity {
            sha256: context.runner.manifest.runner.artifact_sha256.clone(),
            size_bytes: context.runner.manifest.runner.artifact_size_bytes,
        },
        runner_build_manifest: ArtifactIdentity {
            sha256: context.runner.manifest_sha256.clone(),
            size_bytes: context.runner.manifest_size_bytes,
        },
        corpus_scope,
        corpus_case_count: context.corpus_case_count,
        total_cases: reports.len(),
        succeeded_cases,
        failed_cases,
        prediction_index: index_identity,
        cases: reports,
    };
    write_atomic_new(
        &context.output_root.join("run-report.json"),
        &json_bytes(&report)?,
    )?;
    Ok(ExportSummary {
        status,
        producer_revision_binding: context.producer_revision_binding,
        runtime_source_binding: context.runner.manifest.runtime.source.binding.clone(),
        corpus_scope,
        corpus_case_count: context.corpus_case_count,
        prediction_set_id: context.prediction_set_id.to_owned(),
        total_cases: report.total_cases,
        succeeded_cases,
        failed_cases,
    })
}

fn export_case(
    case: &CaseBinding,
    cache_root: &Path,
    output_root: &Path,
    predictor: &dyn AlphaPredictor,
) -> Result<PredictionRow, CaseFailure> {
    let input =
        checked_relative_path(cache_root, &case.input_path, "case input").map_err(|error| {
            CaseFailure {
                code: "input-path-invalid",
                message: error.to_string(),
            }
        })?;
    verify_regular_file(
        &input,
        (case.input_size_bytes, &case.input_sha256),
        MAX_INPUT_BYTES,
        "case input",
    )
    .map_err(|error| CaseFailure {
        code: "input-identity-invalid",
        message: error.to_string(),
    })?;
    let prediction = predictor.predict(&input);
    verify_regular_file(
        &input,
        (case.input_size_bytes, &case.input_sha256),
        MAX_INPUT_BYTES,
        "case input after inference",
    )
    .map_err(|error| CaseFailure {
        code: "input-changed-during-inference",
        message: error.to_string(),
    })?;
    let alpha = prediction.map_err(|message| CaseFailure {
        code: "production-inference-failed",
        message,
    })?;
    if (alpha.width, alpha.height) != (case.output_width, case.output_height) {
        return Err(CaseFailure {
            code: "output-shape-mismatch",
            message: format!(
                "production returned {:?}, expected ({}, {})",
                (alpha.width, alpha.height),
                case.output_width,
                case.output_height
            ),
        });
    }
    let expected_values = u64::from(case.output_width) * u64::from(case.output_height);
    if alpha.values.len() as u64 != expected_values {
        return Err(CaseFailure {
            code: "output-byte-count-mismatch",
            message: format!(
                "production returned {} bytes, expected {expected_values}",
                alpha.values.len()
            ),
        });
    }
    let relative_path = format!("planes/{}.alpha.u8", case.id);
    let path = output_root.join(&relative_path);
    write_atomic_new(&path, &alpha.values).map_err(|error| CaseFailure {
        code: "output-write-failed",
        message: error.to_string(),
    })?;
    Ok(PredictionRow {
        case_id: case.id.clone(),
        path: relative_path,
        sha256: sha256(&alpha.values),
        size_bytes: alpha.values.len() as u64,
        shape: [case.output_height, case.output_width],
        dtype: "uint8",
    })
}

fn validate_descriptor(descriptor: &RunDescriptor) -> Result<(), QualificationError> {
    if descriptor.schema_version != DESCRIPTOR_SCHEMA_VERSION {
        return Err(QualificationError::Contract(format!(
            "run descriptor schema_version must be {DESCRIPTOR_SCHEMA_VERSION}"
        )));
    }
    if !is_revision(&descriptor.producer_revision) {
        return Err(QualificationError::Contract(
            "producer_revision must be a lowercase 40- or 64-character hash".to_owned(),
        ));
    }
    if descriptor.producer_version != env!("CARGO_PKG_VERSION") {
        return Err(QualificationError::Contract(format!(
            "producer_version must match this runner ({})",
            env!("CARGO_PKG_VERSION")
        )));
    }
    if descriptor.metric_protocol != METRIC_PROTOCOL {
        return Err(QualificationError::Contract(format!(
            "metric_protocol must be {METRIC_PROTOCOL}"
        )));
    }
    if descriptor.inference_version != ONNX_RUNTIME_VERSION
        || descriptor.preprocessing_contract != PREPROCESSING_CONTRACT
        || descriptor.postprocessing_contract != POSTPROCESSING_CONTRACT
        || descriptor.removal_strength != REMOVAL_STRENGTH
    {
        return Err(QualificationError::Contract(
            "descriptor execution profile differs from the production qualification profile"
                .to_owned(),
        ));
    }
    require_id(&descriptor.corpus.id, "corpus.id")?;
    require_safe_relative(
        &descriptor.runner.build_manifest_path,
        "runner.build_manifest_path",
    )?;
    require_sha256(
        &descriptor.runner.build_manifest_sha256,
        "runner.build_manifest_sha256",
    )?;
    require_bounded_size(
        descriptor.runner.build_manifest_size_bytes,
        MAX_BUILD_MANIFEST_BYTES,
        "runner.build_manifest_size_bytes",
    )?;
    require_safe_relative(&descriptor.corpus.manifest_path, "corpus.manifest_path")?;
    require_sha256(&descriptor.corpus.manifest_sha256, "corpus.manifest_sha256")?;
    require_bounded_size(
        descriptor.corpus.manifest_size_bytes,
        MAX_DESCRIPTOR_BYTES,
        "corpus.manifest_size_bytes",
    )?;
    require_id(&descriptor.model.id, "model.id")?;
    require_sha256(&descriptor.model.contract_sha256, "model.contract_sha256")?;
    require_bounded_size(
        descriptor.model.contract_size_bytes,
        MAX_MODEL_CONTRACT_BYTES,
        "model.contract_size_bytes",
    )?;
    require_sha256(&descriptor.model.artifact_sha256, "model.artifact_sha256")?;
    require_bounded_size(
        descriptor.model.artifact_size_bytes,
        MAX_MODEL_ARTIFACT_BYTES,
        "model.artifact_size_bytes",
    )?;
    if descriptor.cases.is_empty() {
        return Err(QualificationError::Contract(
            "run descriptor must contain at least one case".to_owned(),
        ));
    }
    let mut ids = BTreeSet::new();
    let mut paths = BTreeSet::new();
    let mut previous_id: Option<&str> = None;
    for case in &descriptor.cases {
        require_id(&case.id, "cases[].id")?;
        if previous_id.is_some_and(|previous| previous >= case.id.as_str()) {
            return Err(QualificationError::Contract(
                "cases must be strictly sorted by id".to_owned(),
            ));
        }
        previous_id = Some(&case.id);
        if !ids.insert(case.id.clone()) {
            return Err(QualificationError::Contract(format!(
                "duplicate case id: {}",
                case.id
            )));
        }
        require_safe_relative(&case.input_path, "cases[].input_path")?;
        if !paths.insert(case.input_path.to_ascii_lowercase()) {
            return Err(QualificationError::Contract(format!(
                "case input paths must be unique: {}",
                case.input_path
            )));
        }
        require_sha256(&case.input_sha256, "cases[].input_sha256")?;
        require_bounded_size(case.input_size_bytes, MAX_INPUT_BYTES, "input_size_bytes")?;
        let pixels = u64::from(case.output_width) * u64::from(case.output_height);
        if case.output_width == 0
            || case.output_height == 0
            || case.output_width > MAX_IMAGE_SIDE
            || case.output_height > MAX_IMAGE_SIDE
            || pixels > MAX_IMAGE_PIXELS
        {
            return Err(QualificationError::Contract(format!(
                "case {} output dimensions exceed safety limits",
                case.id
            )));
        }
    }
    Ok(())
}

fn validate_runner_build_revision(revision: &str) -> Result<&'static str, QualificationError> {
    let (embedded, binding) = embedded_runner_revision()?;
    if embedded != revision {
        return Err(QualificationError::Contract(
            if binding == "unbound-development" {
                "this runner has no embedded source revision; an unbound development run must use the all-zero diagnostic revision"
                .to_owned()
            } else {
                format!(
                    "descriptor producer_revision differs from the revision embedded in this runner ({embedded})"
                )
            },
        ));
    }
    Ok(binding)
}

fn validate_corpus_descriptor_bindings(
    descriptor: &RunDescriptor,
    manifest_bytes: &[u8],
    manifest_path: &Path,
) -> Result<usize, QualificationError> {
    let manifest_root = manifest_path.parent().ok_or_else(|| {
        QualificationError::Contract("corpus manifest must have a parent directory".to_owned())
    })?;
    let manifest: CorpusManifestDocument =
        serde_json::from_slice(manifest_bytes).map_err(|source| QualificationError::Json {
            path: manifest_path.to_path_buf(),
            source,
        })?;
    if manifest.schema_version != 1 {
        return Err(QualificationError::Contract(
            "corpus manifest schema_version must be 1".to_owned(),
        ));
    }
    if manifest.corpus_id != descriptor.corpus.id {
        return Err(QualificationError::Contract(
            "descriptor corpus id differs from the bound corpus manifest".to_owned(),
        ));
    }
    if manifest.metric_protocol != descriptor.metric_protocol {
        return Err(QualificationError::Contract(
            "descriptor metric protocol differs from the bound corpus manifest".to_owned(),
        ));
    }
    if manifest.metric_contract.id != METRIC_PROTOCOL
        || manifest.metric_contract.protocol_id != METRIC_PROTOCOL
    {
        return Err(QualificationError::Contract(
            "corpus metric contract identity differs from the production metric protocol"
                .to_owned(),
        ));
    }
    if manifest.catalogs.len().saturating_add(2) > MAX_CORPUS_DEPENDENCIES {
        return Err(QualificationError::Contract(format!(
            "corpus metadata exceeds the {MAX_CORPUS_DEPENDENCIES}-dependency limit"
        )));
    }
    let mut metadata_bytes = manifest_bytes.len() as u64;
    for size in [
        manifest.metric_contract.size_bytes,
        manifest.exact_alpha_attestation_registry.size_bytes,
    ] {
        metadata_bytes = metadata_bytes.checked_add(size).ok_or_else(|| {
            QualificationError::Contract("corpus metadata byte count overflowed".to_owned())
        })?;
    }
    if metadata_bytes > MAX_CORPUS_METADATA_BYTES {
        return Err(QualificationError::Contract(format!(
            "corpus metadata exceeds the {MAX_CORPUS_METADATA_BYTES}-byte cumulative limit"
        )));
    }

    let mut dependency_paths = BTreeSet::from([
        "corpus-manifest.json".to_owned(),
        "run-descriptor.json".to_owned(),
        descriptor.runner.build_manifest_path.to_ascii_lowercase(),
    ]);
    if let Some(name) = manifest_path.file_name().and_then(|value| value.to_str()) {
        dependency_paths.insert(name.to_ascii_lowercase());
    }
    verify_corpus_metadata_binding(
        manifest_root,
        &manifest.metric_contract.id,
        &manifest.metric_contract.path,
        &manifest.metric_contract.sha256,
        manifest.metric_contract.size_bytes,
        "corpus metric contract",
        &mut dependency_paths,
    )?;
    verify_corpus_metadata_binding(
        manifest_root,
        &manifest.exact_alpha_attestation_registry.id,
        &manifest.exact_alpha_attestation_registry.path,
        &manifest.exact_alpha_attestation_registry.sha256,
        manifest.exact_alpha_attestation_registry.size_bytes,
        "exact-alpha attestation registry",
        &mut dependency_paths,
    )?;

    let mut artifacts = BTreeMap::new();
    let mut artifact_ids = BTreeSet::new();
    let mut artifact_paths = BTreeSet::new();
    let mut cases = BTreeMap::new();
    let mut case_ids = BTreeSet::new();
    insert_corpus_artifacts(
        manifest.artifacts,
        "root corpus manifest",
        &mut artifacts,
        &mut artifact_ids,
        &mut artifact_paths,
    )?;
    insert_corpus_cases(
        manifest.cases,
        "root corpus manifest",
        &mut cases,
        &mut case_ids,
    )?;

    for reference in manifest.catalogs {
        require_safe_relative(&reference.path, "catalogs[].path")?;
        require_sha256(&reference.sha256, "catalogs[].sha256")?;
        if !dependency_paths.insert(reference.path.to_ascii_lowercase()) {
            return Err(QualificationError::Contract(format!(
                "duplicate case-folded corpus catalog path: {}",
                reference.path
            )));
        }
        let path = checked_relative_path(manifest_root, &reference.path, "corpus catalog")?;
        let bytes = read_regular_file(&path, None, MAX_DESCRIPTOR_BYTES, "corpus catalog")?;
        metadata_bytes = metadata_bytes
            .checked_add(bytes.len() as u64)
            .ok_or_else(|| {
                QualificationError::Contract("corpus metadata byte count overflowed".to_owned())
            })?;
        if metadata_bytes > MAX_CORPUS_METADATA_BYTES {
            return Err(QualificationError::Contract(format!(
                "corpus metadata exceeds the {MAX_CORPUS_METADATA_BYTES}-byte cumulative limit"
            )));
        }
        let actual_sha256 = sha256(&bytes);
        if actual_sha256 != reference.sha256 {
            return Err(QualificationError::Contract(format!(
                "corpus catalog {} SHA-256 differs: expected {}, got {actual_sha256}",
                reference.path, reference.sha256
            )));
        }
        let catalog: CorpusCatalogDocument =
            serde_json::from_slice(&bytes).map_err(|source| QualificationError::Json {
                path: path.clone(),
                source,
            })?;
        if catalog.schema_version != 1 {
            return Err(QualificationError::Contract(format!(
                "corpus catalog {} schema_version must be 1",
                reference.path
            )));
        }
        require_id(&catalog.catalog_id, "catalog_id")?;
        insert_corpus_artifacts(
            catalog.artifacts,
            &reference.path,
            &mut artifacts,
            &mut artifact_ids,
            &mut artifact_paths,
        )?;
        insert_corpus_cases(catalog.cases, &reference.path, &mut cases, &mut case_ids)?;
    }

    for corpus_case in cases.values() {
        let artifact = artifacts.get(&corpus_case.input).ok_or_else(|| {
            QualificationError::Contract(format!(
                "corpus case {} references missing input artifact {}",
                corpus_case.id, corpus_case.input
            ))
        })?;
        if artifact.role != "input" {
            return Err(QualificationError::Contract(format!(
                "corpus case {} does not reference an input-role artifact",
                corpus_case.id
            )));
        }
    }

    for selected in &descriptor.cases {
        let corpus_case = cases.get(&selected.id).ok_or_else(|| {
            QualificationError::Contract(format!(
                "descriptor case {} is absent from the bound corpus",
                selected.id
            ))
        })?;
        let artifact = artifacts.get(&corpus_case.input).ok_or_else(|| {
            QualificationError::Contract(format!(
                "descriptor case {} references a missing corpus input",
                selected.id
            ))
        })?;
        let (output_width, output_height) = if (5..=8).contains(&artifact.exif_orientation) {
            (artifact.height, artifact.width)
        } else {
            (artifact.width, artifact.height)
        };
        if selected.input_path != artifact.cache_path
            || selected.input_sha256 != artifact.sha256
            || selected.input_size_bytes != artifact.size_bytes
            || selected.output_width != output_width
            || selected.output_height != output_height
        {
            return Err(QualificationError::Contract(format!(
                "descriptor case {} differs from its bound corpus input identity",
                selected.id
            )));
        }
    }
    Ok(cases.len())
}

#[allow(clippy::too_many_arguments)]
fn verify_corpus_metadata_binding(
    root: &Path,
    id: &str,
    relative_path: &str,
    expected_sha256: &str,
    expected_size: u64,
    label: &str,
    dependency_paths: &mut BTreeSet<String>,
) -> Result<(), QualificationError> {
    require_id(id, label)?;
    require_safe_relative(relative_path, label)?;
    require_sha256(expected_sha256, label)?;
    require_bounded_size(expected_size, MAX_DESCRIPTOR_BYTES, label)?;
    if !dependency_paths.insert(relative_path.to_ascii_lowercase()) {
        return Err(QualificationError::Contract(format!(
            "duplicate or reserved corpus dependency path: {relative_path}"
        )));
    }
    let path = checked_relative_path(root, relative_path, label)?;
    read_regular_file(
        &path,
        Some((expected_size, expected_sha256)),
        MAX_DESCRIPTOR_BYTES,
        label,
    )?;
    Ok(())
}

fn insert_corpus_artifacts(
    rows: Vec<CorpusArtifactBinding>,
    source: &str,
    artifacts: &mut BTreeMap<String, CorpusArtifactBinding>,
    folded_ids: &mut BTreeSet<String>,
    folded_paths: &mut BTreeSet<String>,
) -> Result<(), QualificationError> {
    for artifact in rows {
        require_id(&artifact.id, "corpus artifact id")?;
        require_id(&artifact.role, "corpus artifact role")?;
        require_safe_relative(&artifact.cache_path, "corpus artifact cache_path")?;
        require_sha256(&artifact.sha256, "corpus artifact sha256")?;
        require_bounded_size(
            artifact.size_bytes,
            MAX_INPUT_BYTES,
            "corpus artifact size_bytes",
        )?;
        let pixels = u64::from(artifact.width) * u64::from(artifact.height);
        if artifact.width == 0
            || artifact.height == 0
            || artifact.width > MAX_IMAGE_SIDE
            || artifact.height > MAX_IMAGE_SIDE
            || pixels > MAX_IMAGE_PIXELS
            || !(1..=8).contains(&artifact.exif_orientation)
        {
            return Err(QualificationError::Contract(format!(
                "corpus artifact {} has invalid image geometry",
                artifact.id
            )));
        }
        if !folded_ids.insert(artifact.id.to_ascii_lowercase()) {
            return Err(QualificationError::Contract(format!(
                "duplicate case-folded corpus artifact id {} in {source}",
                artifact.id
            )));
        }
        if !folded_paths.insert(artifact.cache_path.to_ascii_lowercase()) {
            return Err(QualificationError::Contract(format!(
                "duplicate case-folded corpus artifact path {} in {source}",
                artifact.cache_path
            )));
        }
        artifacts.insert(artifact.id.clone(), artifact);
        if artifacts.len() > MAX_CORPUS_ARTIFACTS {
            return Err(QualificationError::Contract(format!(
                "corpus exceeds the {MAX_CORPUS_ARTIFACTS}-artifact limit"
            )));
        }
    }
    Ok(())
}

fn insert_corpus_cases(
    rows: Vec<CorpusCaseBinding>,
    source: &str,
    cases: &mut BTreeMap<String, CorpusCaseBinding>,
    folded_ids: &mut BTreeSet<String>,
) -> Result<(), QualificationError> {
    for corpus_case in rows {
        require_id(&corpus_case.id, "corpus case id")?;
        require_id(&corpus_case.input, "corpus case input")?;
        if !folded_ids.insert(corpus_case.id.to_ascii_lowercase()) {
            return Err(QualificationError::Contract(format!(
                "duplicate case-folded corpus case id {} in {source}",
                corpus_case.id
            )));
        }
        cases.insert(corpus_case.id.clone(), corpus_case);
        if cases.len() > MAX_CORPUS_CASES {
            return Err(QualificationError::Contract(format!(
                "corpus exceeds the {MAX_CORPUS_CASES}-case limit"
            )));
        }
    }
    Ok(())
}

fn require_id(value: &str, label: &str) -> Result<(), QualificationError> {
    if value.is_empty()
        || !value.as_bytes()[0].is_ascii_alphanumeric()
        || !value.bytes().all(|byte| {
            byte.is_ascii_lowercase() || byte.is_ascii_digit() || matches!(byte, b'.' | b'-')
        })
    {
        return Err(QualificationError::Contract(format!(
            "{label} must be a lowercase ASCII id"
        )));
    }
    Ok(())
}

fn require_sha256(value: &str, label: &str) -> Result<(), QualificationError> {
    if value.len() != 64
        || !value
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
    {
        return Err(QualificationError::Contract(format!(
            "{label} must be a lowercase SHA-256"
        )));
    }
    Ok(())
}

fn is_revision(value: &str) -> bool {
    matches!(value.len(), 40 | 64)
        && value
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
}

fn require_bounded_size(value: u64, maximum: u64, label: &str) -> Result<(), QualificationError> {
    if value == 0 || value > maximum {
        return Err(QualificationError::Contract(format!(
            "{label} must be from 1 through {maximum} bytes"
        )));
    }
    Ok(())
}

fn require_safe_relative(value: &str, label: &str) -> Result<(), QualificationError> {
    if value.is_empty()
        || value.contains('\0')
        || value.contains('\\')
        || value.contains(':')
        || value
            .split('/')
            .any(|part| part.is_empty() || matches!(part, "." | ".."))
    {
        return Err(QualificationError::Contract(format!(
            "{label} is not a safe relative path"
        )));
    }
    let path = Path::new(value);
    if path.is_absolute()
        || path
            .components()
            .any(|component| !matches!(component, Component::Normal(_)))
    {
        return Err(QualificationError::Contract(format!(
            "{label} is not a safe relative path"
        )));
    }
    Ok(())
}

fn checked_relative_path(
    root: &Path,
    relative: &str,
    label: &str,
) -> Result<PathBuf, QualificationError> {
    require_safe_relative(relative, label)?;
    ensure_no_symlink_components(root, false, label)?;
    let root_metadata = root
        .symlink_metadata()
        .map_err(|source| QualificationError::Io {
            path: root.to_path_buf(),
            source,
        })?;
    if !root_metadata.is_dir() || root_metadata.file_type().is_symlink() {
        return Err(QualificationError::Contract(format!(
            "{label} root must be a non-symlink directory"
        )));
    }
    let mut current = root.to_path_buf();
    for component in Path::new(relative).components() {
        let Component::Normal(part) = component else {
            return Err(QualificationError::Contract(format!(
                "{label} is not a safe relative path"
            )));
        };
        current.push(part);
        let metadata = current
            .symlink_metadata()
            .map_err(|source| QualificationError::Io {
                path: current.clone(),
                source,
            })?;
        if metadata.file_type().is_symlink() {
            return Err(QualificationError::Contract(format!(
                "{label} must not traverse symbolic links"
            )));
        }
    }
    Ok(current)
}

fn read_regular_file(
    path: &Path,
    expected: Option<(u64, &str)>,
    maximum: u64,
    label: &str,
) -> Result<Vec<u8>, QualificationError> {
    ensure_no_symlink_components(path, false, label)?;
    let metadata = path
        .symlink_metadata()
        .map_err(|source| QualificationError::Io {
            path: path.to_path_buf(),
            source,
        })?;
    if !metadata.file_type().is_file() {
        return Err(QualificationError::Contract(format!(
            "{label} must be a regular non-symlink file"
        )));
    }
    if metadata.len() == 0 || metadata.len() > maximum {
        return Err(QualificationError::Contract(format!(
            "{label} has an invalid or excessive byte size"
        )));
    }
    if let Some((expected_size, _)) = expected
        && metadata.len() != expected_size
    {
        return Err(QualificationError::Contract(format!(
            "{label} size differs: expected {expected_size}, got {}",
            metadata.len()
        )));
    }
    let mut file = File::open(path).map_err(|source| QualificationError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    let capacity = usize::try_from(metadata.len()).map_err(|_| {
        QualificationError::Contract(format!("{label} size does not fit memory limits"))
    })?;
    let mut bytes = Vec::with_capacity(capacity);
    let mut buffer = [0_u8; 64 * 1024];
    loop {
        let count = file
            .read(&mut buffer)
            .map_err(|source| QualificationError::Io {
                path: path.to_path_buf(),
                source,
            })?;
        if count == 0 {
            break;
        }
        if bytes.len().saturating_add(count) as u64 > maximum {
            return Err(QualificationError::Contract(format!(
                "{label} grew beyond its maximum while it was read"
            )));
        }
        bytes.extend_from_slice(&buffer[..count]);
    }
    if bytes.len() as u64 != metadata.len() {
        return Err(QualificationError::Contract(format!(
            "{label} changed while it was read"
        )));
    }
    if let Some((_, expected_sha256)) = expected {
        let actual = sha256(&bytes);
        if actual != expected_sha256 {
            return Err(QualificationError::Contract(format!(
                "{label} SHA-256 differs: expected {expected_sha256}, got {actual}"
            )));
        }
    }
    ensure_no_symlink_components(path, false, label)?;
    Ok(bytes)
}

fn identify_regular_file(
    path: &Path,
    maximum: u64,
    label: &str,
) -> Result<(String, u64), QualificationError> {
    ensure_no_symlink_components(path, false, label)?;
    let metadata = path
        .symlink_metadata()
        .map_err(|source| QualificationError::Io {
            path: path.to_path_buf(),
            source,
        })?;
    if !metadata.file_type().is_file() {
        return Err(QualificationError::Contract(format!(
            "{label} must be a regular non-symlink file"
        )));
    }
    if metadata.len() == 0 || metadata.len() > maximum {
        return Err(QualificationError::Contract(format!(
            "{label} has an invalid or excessive byte size"
        )));
    }
    let mut file = File::open(path).map_err(|source| QualificationError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    let mut hasher = Sha256::new();
    let mut observed = 0_u64;
    let mut buffer = [0_u8; 256 * 1024];
    loop {
        let count = file
            .read(&mut buffer)
            .map_err(|source| QualificationError::Io {
                path: path.to_path_buf(),
                source,
            })?;
        if count == 0 {
            break;
        }
        observed = observed.saturating_add(count as u64);
        if observed > metadata.len() || observed > maximum {
            return Err(QualificationError::Contract(format!(
                "{label} grew while it was read"
            )));
        }
        hasher.update(&buffer[..count]);
    }
    if observed != metadata.len() {
        return Err(QualificationError::Contract(format!(
            "{label} changed while it was read"
        )));
    }
    ensure_no_symlink_components(path, false, label)?;
    Ok((format!("{:x}", hasher.finalize()), observed))
}

fn verify_regular_file(
    path: &Path,
    expected: (u64, &str),
    maximum: u64,
    label: &str,
) -> Result<(), QualificationError> {
    ensure_no_symlink_components(path, false, label)?;
    let metadata = path
        .symlink_metadata()
        .map_err(|source| QualificationError::Io {
            path: path.to_path_buf(),
            source,
        })?;
    if !metadata.file_type().is_file() {
        return Err(QualificationError::Contract(format!(
            "{label} must be a regular non-symlink file"
        )));
    }
    if metadata.len() == 0 || metadata.len() > maximum {
        return Err(QualificationError::Contract(format!(
            "{label} has an invalid or excessive byte size"
        )));
    }
    if metadata.len() != expected.0 {
        return Err(QualificationError::Contract(format!(
            "{label} size differs: expected {}, got {}",
            expected.0,
            metadata.len()
        )));
    }
    let mut file = File::open(path).map_err(|source| QualificationError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    let mut hasher = Sha256::new();
    let mut observed = 0_u64;
    let mut buffer = vec![0_u8; 256 * 1024];
    loop {
        let count = file
            .read(&mut buffer)
            .map_err(|source| QualificationError::Io {
                path: path.to_path_buf(),
                source,
            })?;
        if count == 0 {
            break;
        }
        observed = observed.saturating_add(count as u64);
        if observed > expected.0 {
            return Err(QualificationError::Contract(format!(
                "{label} grew while it was read"
            )));
        }
        hasher.update(&buffer[..count]);
    }
    if observed != expected.0 {
        return Err(QualificationError::Contract(format!(
            "{label} changed while it was read"
        )));
    }
    let actual = format!("{:x}", hasher.finalize());
    if actual != expected.1 {
        return Err(QualificationError::Contract(format!(
            "{label} SHA-256 differs: expected {}, got {actual}",
            expected.1
        )));
    }
    ensure_no_symlink_components(path, false, label)?;
    Ok(())
}

fn ensure_no_symlink_components(
    path: &Path,
    allow_missing_final: bool,
    label: &str,
) -> Result<(), QualificationError> {
    if path.as_os_str().is_empty() {
        return Err(QualificationError::Contract(format!(
            "{label} path must not be empty"
        )));
    }
    let absolute = if path.is_absolute() {
        path.to_path_buf()
    } else {
        std::env::current_dir()
            .map_err(|source| QualificationError::Io {
                path: PathBuf::from("."),
                source,
            })?
            .join(path)
    };
    let component_count = absolute.components().count();
    let mut current = PathBuf::new();
    for (index, component) in absolute.components().enumerate() {
        current.push(component.as_os_str());
        if matches!(component, Component::Prefix(_) | Component::RootDir) {
            continue;
        }
        match current.symlink_metadata() {
            Ok(metadata) if metadata.file_type().is_symlink() => {
                return Err(QualificationError::Contract(format!(
                    "{label} path must not traverse symbolic links"
                )));
            }
            Ok(_) => {}
            Err(source)
                if allow_missing_final
                    && index + 1 == component_count
                    && source.kind() == std::io::ErrorKind::NotFound => {}
            Err(source) => {
                return Err(QualificationError::Io {
                    path: current,
                    source,
                });
            }
        }
    }
    Ok(())
}

fn prepare_output_directory(path: &Path) -> Result<(), QualificationError> {
    if path.file_name().is_none() {
        return Err(QualificationError::Contract(
            "output directory must not be a filesystem root".to_owned(),
        ));
    }
    ensure_no_symlink_components(path, !path.exists(), "output directory")?;
    match path.symlink_metadata() {
        Ok(metadata) => {
            if !metadata.is_dir() || metadata.file_type().is_symlink() {
                return Err(QualificationError::Contract(
                    "output must be a non-symlink directory".to_owned(),
                ));
            }
            let mut entries = fs::read_dir(path).map_err(|source| QualificationError::Io {
                path: path.to_path_buf(),
                source,
            })?;
            if entries
                .next()
                .transpose()
                .map_err(|source| QualificationError::Io {
                    path: path.to_path_buf(),
                    source,
                })?
                .is_some()
            {
                return Err(QualificationError::Contract(
                    "output directory must be empty; evidence is never overwritten".to_owned(),
                ));
            }
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            fs::create_dir(path).map_err(|source| QualificationError::Io {
                path: path.to_path_buf(),
                source,
            })?;
        }
        Err(source) => {
            return Err(QualificationError::Io {
                path: path.to_path_buf(),
                source,
            });
        }
    }
    ensure_no_symlink_components(path, false, "output directory")?;
    Ok(())
}

fn json_bytes(value: &impl Serialize) -> Result<Vec<u8>, QualificationError> {
    let mut bytes = serde_json::to_vec_pretty(value).map_err(|source| {
        QualificationError::Contract(format!("cannot serialize qualification evidence: {source}"))
    })?;
    bytes.push(b'\n');
    Ok(bytes)
}

fn write_atomic_new(path: &Path, bytes: &[u8]) -> Result<(), QualificationError> {
    let parent = path.parent().ok_or_else(|| {
        QualificationError::Contract("output artifact must have a parent".to_owned())
    })?;
    ensure_no_symlink_components(path, true, "output artifact")?;
    let mut temporary = NamedTempFile::new_in(parent).map_err(|source| QualificationError::Io {
        path: parent.to_path_buf(),
        source,
    })?;
    temporary
        .write_all(bytes)
        .and_then(|()| temporary.as_file_mut().sync_all())
        .map_err(|source| QualificationError::Io {
            path: path.to_path_buf(),
            source,
        })?;
    temporary
        .persist_noclobber(path)
        .map_err(|error| QualificationError::Io {
            path: path.to_path_buf(),
            source: error.error,
        })?;
    Ok(())
}

fn copy_regular_file_atomic_new(
    source_path: &Path,
    output_path: &Path,
    expected: (u64, &str),
    maximum: u64,
    label: &str,
) -> Result<(), QualificationError> {
    ensure_no_symlink_components(source_path, false, label)?;
    let metadata = source_path
        .symlink_metadata()
        .map_err(|source| QualificationError::Io {
            path: source_path.to_path_buf(),
            source,
        })?;
    if !metadata.file_type().is_file()
        || metadata.len() == 0
        || metadata.len() > maximum
        || metadata.len() != expected.0
    {
        return Err(QualificationError::Contract(format!(
            "{label} has an unexpected file identity"
        )));
    }

    let parent = output_path.parent().ok_or_else(|| {
        QualificationError::Contract("output artifact must have a parent".to_owned())
    })?;
    ensure_no_symlink_components(output_path, true, "output artifact")?;
    let mut source = File::open(source_path).map_err(|source| QualificationError::Io {
        path: source_path.to_path_buf(),
        source,
    })?;
    let mut temporary = NamedTempFile::new_in(parent).map_err(|source| QualificationError::Io {
        path: parent.to_path_buf(),
        source,
    })?;
    let mut hasher = Sha256::new();
    let mut observed = 0_u64;
    let mut buffer = [0_u8; 256 * 1024];
    loop {
        let count = source
            .read(&mut buffer)
            .map_err(|source| QualificationError::Io {
                path: source_path.to_path_buf(),
                source,
            })?;
        if count == 0 {
            break;
        }
        observed = observed.saturating_add(count as u64);
        if observed > expected.0 || observed > maximum {
            return Err(QualificationError::Contract(format!(
                "{label} grew while it was retained"
            )));
        }
        hasher.update(&buffer[..count]);
        temporary
            .write_all(&buffer[..count])
            .map_err(|source| QualificationError::Io {
                path: output_path.to_path_buf(),
                source,
            })?;
    }
    let actual_sha256 = format!("{:x}", hasher.finalize());
    if observed != expected.0 || actual_sha256 != expected.1 {
        return Err(QualificationError::Contract(format!(
            "{label} changed while it was retained"
        )));
    }
    temporary
        .as_file_mut()
        .sync_all()
        .map_err(|source| QualificationError::Io {
            path: output_path.to_path_buf(),
            source,
        })?;
    verify_regular_file(source_path, expected, maximum, label)?;
    temporary
        .persist_noclobber(output_path)
        .map_err(|error| QualificationError::Io {
            path: output_path.to_path_buf(),
            source: error.error,
        })?;
    Ok(())
}

fn sha256(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn descriptor(cases: Vec<CaseBinding>) -> RunDescriptor {
        RunDescriptor {
            schema_version: DESCRIPTOR_SCHEMA_VERSION,
            producer_version: env!("CARGO_PKG_VERSION").to_owned(),
            producer_revision: "1".repeat(40),
            runner: RunnerBinding {
                build_manifest_path: "runner-build-manifest.json".to_owned(),
                build_manifest_sha256: "9".repeat(64),
                build_manifest_size_bytes: 100,
            },
            corpus: CorpusBinding {
                id: "fixture-corpus".to_owned(),
                manifest_path: "manifest.json".to_owned(),
                manifest_sha256: "2".repeat(64),
                manifest_size_bytes: 10,
            },
            metric_protocol: METRIC_PROTOCOL.to_owned(),
            inference_version: ONNX_RUNTIME_VERSION.to_owned(),
            preprocessing_contract: PREPROCESSING_CONTRACT.to_owned(),
            postprocessing_contract: POSTPROCESSING_CONTRACT.to_owned(),
            removal_strength: REMOVAL_STRENGTH,
            model: ModelBinding {
                id: "fixture-model".to_owned(),
                contract_sha256: "3".repeat(64),
                contract_size_bytes: 100,
                artifact_sha256: "4".repeat(64),
                artifact_size_bytes: 100,
            },
            cases,
        }
    }

    fn runner_identity() -> VerifiedRunnerIdentity {
        let manifest = current_runner_build_manifest().unwrap();
        let manifest_bytes = json_bytes(&manifest).unwrap();
        VerifiedRunnerIdentity {
            manifest,
            manifest_sha256: sha256(&manifest_bytes),
            manifest_size_bytes: manifest_bytes.len() as u64,
            manifest_path: PathBuf::from("runner-build-manifest.json"),
        }
    }

    fn case(id: &str, input_path: &str) -> CaseBinding {
        CaseBinding {
            id: id.to_owned(),
            input_path: input_path.to_owned(),
            input_sha256: "5".repeat(64),
            input_size_bytes: 10,
            output_width: 2,
            output_height: 2,
        }
    }

    #[test]
    fn descriptor_rejects_traversal_and_unsorted_cases() {
        let invalid = descriptor(vec![case("case-a", "../input.png")]);
        assert!(validate_descriptor(&invalid).is_err());

        let invalid = descriptor(vec![case("case-b", "b.png"), case("case-a", "a.png")]);
        assert!(validate_descriptor(&invalid).is_err());
        assert!(require_safe_relative("inputs/./a.png", "input").is_err());
        assert!(require_safe_relative("inputs//a.png", "input").is_err());
    }

    #[test]
    fn producer_revision_must_match_the_runner_build_identity() {
        match option_env!("BG_DESTROYER_BUILD_REVISION") {
            Some(embedded) if is_revision(embedded) => {
                assert_eq!(
                    validate_runner_build_revision(embedded).unwrap(),
                    "embedded-build-revision"
                );
                let different = if embedded == "9".repeat(40) {
                    "8".repeat(40)
                } else {
                    "9".repeat(40)
                };
                assert!(validate_runner_build_revision(&different).is_err());
            }
            Some(_) => {
                assert!(validate_runner_build_revision(&"9".repeat(40)).is_err());
            }
            None => {
                assert_eq!(
                    validate_runner_build_revision(UNBOUND_DEVELOPMENT_REVISION).unwrap(),
                    "unbound-development"
                );
                assert!(validate_runner_build_revision(&"9".repeat(40)).is_err());
            }
        }
    }

    #[test]
    fn descriptor_cases_must_match_the_bound_corpus_inputs() {
        let directory = tempfile::tempdir().unwrap();
        let root = directory.path().canonicalize().unwrap();
        let metric_bytes = b"metric contract";
        let registry_bytes = b"exact alpha registry";
        fs::write(root.join("metric.json"), metric_bytes).unwrap();
        fs::write(root.join("registry.json"), registry_bytes).unwrap();
        let manifest = serde_json::json!({
            "schema_version": 1,
            "corpus_id": "fixture-corpus",
            "metric_protocol": METRIC_PROTOCOL,
            "metric_contract": {
                "id": METRIC_PROTOCOL,
                "protocol_id": METRIC_PROTOCOL,
                "path": "metric.json",
                "sha256": sha256(metric_bytes),
                "size_bytes": metric_bytes.len()
            },
            "exact_alpha_attestation_registry": {
                "id": "fixture-exact-registry",
                "path": "registry.json",
                "sha256": sha256(registry_bytes),
                "size_bytes": registry_bytes.len()
            },
            "catalogs": [],
            "artifacts": [{
                "id": "case-a.input",
                "role": "input",
                "cache_path": "inputs/a.png",
                "width": 2,
                "height": 3,
                "exif_orientation": 6,
                "sha256": "5".repeat(64),
                "size_bytes": 5
            }],
            "cases": [{"id": "case-a", "input": "case-a.input"}]
        });
        let bytes = serde_json::to_vec(&manifest).unwrap();
        let mut binding = case("case-a", "inputs/a.png");
        binding.input_size_bytes = 5;
        binding.output_width = 3;
        binding.output_height = 2;
        let valid = descriptor(vec![binding]);
        let manifest_path = root.join("corpus-manifest.json");

        assert_eq!(
            validate_corpus_descriptor_bindings(&valid, &bytes, &manifest_path).unwrap(),
            1
        );

        let mut tampered_binding = case("case-a", "inputs/other.png");
        tampered_binding.input_size_bytes = 5;
        tampered_binding.output_width = 3;
        tampered_binding.output_height = 2;
        let tampered = descriptor(vec![tampered_binding]);
        assert!(validate_corpus_descriptor_bindings(&tampered, &bytes, &manifest_path).is_err());
    }

    #[test]
    fn corpus_dependency_count_is_bounded_before_files_are_opened() {
        let catalogs = (0..63)
            .map(|index| {
                serde_json::json!({
                    "path": format!("catalog-{index}.json"),
                    "sha256": "7".repeat(64)
                })
            })
            .collect::<Vec<_>>();
        let manifest = serde_json::json!({
            "schema_version": 1,
            "corpus_id": "fixture-corpus",
            "metric_protocol": METRIC_PROTOCOL,
            "metric_contract": {
                "id": METRIC_PROTOCOL,
                "protocol_id": METRIC_PROTOCOL,
                "path": "metric.json",
                "sha256": "7".repeat(64),
                "size_bytes": 1
            },
            "exact_alpha_attestation_registry": {
                "id": "fixture-exact-registry",
                "path": "registry.json",
                "sha256": "7".repeat(64),
                "size_bytes": 1
            },
            "catalogs": catalogs,
            "artifacts": [],
            "cases": []
        });
        let bytes = serde_json::to_vec(&manifest).unwrap();
        let binding = descriptor(vec![case("case-a", "input.png")]);
        let directory = tempfile::tempdir().unwrap();

        let error = validate_corpus_descriptor_bindings(
            &binding,
            &bytes,
            &directory.path().join("corpus-manifest.json"),
        )
        .unwrap_err();
        assert!(error.to_string().contains("dependency limit"));
    }

    #[test]
    fn descriptor_rejects_unknown_fields() {
        let value = serde_json::json!({
            "schema_version": DESCRIPTOR_SCHEMA_VERSION,
            "producer_version": env!("CARGO_PKG_VERSION"),
            "producer_revision": "1".repeat(40),
            "runner": {
                "build_manifest_path": "runner-build-manifest.json",
                "build_manifest_sha256": "9".repeat(64),
                "build_manifest_size_bytes": 100
            },
            "corpus": {
                "id": "fixture-corpus",
                "manifest_path": "manifest.json",
                "manifest_sha256": "2".repeat(64),
                "manifest_size_bytes": 10
            },
            "metric_protocol": METRIC_PROTOCOL,
            "inference_version": ONNX_RUNTIME_VERSION,
            "preprocessing_contract": PREPROCESSING_CONTRACT,
            "postprocessing_contract": POSTPROCESSING_CONTRACT,
            "removal_strength": REMOVAL_STRENGTH,
            "model": {
                "id": "fixture-model",
                "contract_sha256": "3".repeat(64),
                "contract_size_bytes": 100,
                "artifact_sha256": "4".repeat(64),
                "artifact_size_bytes": 100
            },
            "cases": [{
                "id": "case-a",
                "input_path": "a.png",
                "input_sha256": "5".repeat(64),
                "input_size_bytes": 10,
                "output_width": 2,
                "output_height": 2,
                "unexpected": true
            }]
        });
        assert!(serde_json::from_value::<RunDescriptor>(value).is_err());
    }

    #[test]
    fn output_directory_must_be_empty() {
        let directory = tempfile::tempdir().unwrap();
        let output = directory.path().join("output");
        fs::create_dir(&output).unwrap();
        fs::write(output.join("existing"), b"evidence").unwrap();
        assert!(prepare_output_directory(&output).is_err());
    }

    #[cfg(unix)]
    #[test]
    fn checked_paths_reject_symlink_components() {
        use std::os::unix::fs::symlink;

        let directory = tempfile::tempdir().unwrap();
        let real = directory.path().join("real");
        fs::create_dir(&real).unwrap();
        fs::write(real.join("input.png"), b"x").unwrap();
        symlink(&real, directory.path().join("linked")).unwrap();
        assert!(checked_relative_path(directory.path(), "linked/input.png", "input").is_err());
        assert!(
            read_regular_file(
                &directory.path().join("linked/input.png"),
                None,
                10,
                "input",
            )
            .is_err()
        );
        assert!(prepare_output_directory(&directory.path().join("linked/output")).is_err());
    }

    struct FakePredictor;

    impl AlphaPredictor for FakePredictor {
        fn predict(&self, path: &Path) -> Result<PredictedAlpha, String> {
            if path.file_name().and_then(|name| name.to_str()) == Some("b.input") {
                return Err("intentional per-case failure".to_owned());
            }
            Ok(PredictedAlpha {
                width: 2,
                height: 2,
                values: vec![0, 64, 128, 255],
            })
        }
    }

    struct MutatingPredictor;

    impl AlphaPredictor for MutatingPredictor {
        fn predict(&self, path: &Path) -> Result<PredictedAlpha, String> {
            fs::write(path, b"omega").map_err(|error| error.to_string())?;
            Ok(PredictedAlpha {
                width: 2,
                height: 2,
                values: vec![0, 64, 128, 255],
            })
        }
    }

    #[test]
    fn exporter_rejects_an_input_changed_during_inference() {
        let directory = tempfile::tempdir().unwrap();
        let root = directory.path().canonicalize().unwrap();
        let cache = root.join("cache");
        fs::create_dir(&cache).unwrap();
        fs::write(cache.join("a.input"), b"alpha").unwrap();
        let mut binding = case("case-a", "a.input");
        binding.input_size_bytes = 5;
        binding.input_sha256 = sha256(b"alpha");
        let output = root.join("output");
        prepare_output_directory(&output).unwrap();
        fs::create_dir(output.join("planes")).unwrap();

        let failure = export_case(&binding, &cache, &output, &MutatingPredictor).unwrap_err();

        assert_eq!(failure.code, "input-changed-during-inference");
        assert!(!output.join("planes/case-a.alpha.u8").exists());
    }

    #[test]
    fn exporter_continues_after_a_case_error_and_writes_strict_index() {
        let directory = tempfile::tempdir().unwrap();
        let root = directory.path().canonicalize().unwrap();
        let cache = root.join("cache");
        fs::create_dir(&cache).unwrap();
        fs::write(cache.join("a.input"), b"alpha").unwrap();
        fs::write(cache.join("b.input"), b"bravo").unwrap();
        let mut a = case("case-a", "a.input");
        a.input_size_bytes = 5;
        a.input_sha256 = sha256(b"alpha");
        let mut b = case("case-b", "b.input");
        b.input_size_bytes = 5;
        b.input_sha256 = sha256(b"bravo");
        let descriptor = descriptor(vec![a, b]);
        validate_descriptor(&descriptor).unwrap();

        let output = root.join("output");
        prepare_output_directory(&output).unwrap();
        let runner = runner_identity();
        let summary = export_with_predictor(
            ExportContext {
                descriptor: &descriptor,
                descriptor_sha256: &"6".repeat(64),
                descriptor_size_bytes: 123,
                prediction_set_id: &format!("bgdq-{}", "6".repeat(64)),
                producer_revision_binding: "unbound-development",
                runner: &runner,
                corpus_case_count: 2,
                corpus_cache_root: &cache,
                output_root: &output,
            },
            &FakePredictor,
        )
        .unwrap();

        assert_eq!(summary.status, "incomplete");
        assert_eq!(summary.producer_revision_binding, "unbound-development");
        assert_eq!(summary.corpus_scope, "full");
        assert_eq!(summary.corpus_case_count, 2);
        assert_eq!(summary.succeeded_cases, 1);
        assert_eq!(summary.failed_cases, 1);
        assert_eq!(
            fs::read(output.join("planes/case-a.alpha.u8")).unwrap(),
            [0, 64, 128, 255]
        );
        assert!(!output.join("planes/case-b.alpha.u8").exists());
        let index: serde_json::Value =
            serde_json::from_slice(&fs::read(output.join("prediction-index.json")).unwrap())
                .unwrap();
        assert_eq!(index["schema_version"], PREDICTION_INDEX_SCHEMA_VERSION);
        assert_eq!(index["predictions"].as_array().unwrap().len(), 1);
        assert_eq!(index["predictions"][0]["shape"], serde_json::json!([2, 2]));
        assert_eq!(index["predictions"][0]["dtype"], "uint8");
        assert_eq!(
            index["provenance"]["numeric_settings"]["removal_strength"],
            50
        );
        assert_eq!(
            index["provenance"]["inference"]["execution_provider"],
            CPU_EXECUTION_PROVIDER
        );
        let report: serde_json::Value =
            serde_json::from_slice(&fs::read(output.join("run-report.json")).unwrap()).unwrap();
        assert_eq!(report["status"], "incomplete");
        assert_eq!(report["producer_revision_binding"], "unbound-development");
        assert_eq!(report["corpus_scope"], "full");
        assert_eq!(report["corpus_case_count"], 2);
        assert_eq!(report["failed_cases"], 1);
    }
}
