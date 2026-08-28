//! Stable domain types shared by the desktop shell, I/O, and inference layers.

use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use thiserror::Error;
use uuid::Uuid;

mod batch;
mod pipeline;
mod semver;
mod update_manifest;

pub use batch::*;
pub use pipeline::*;
pub use semver::*;
pub use update_manifest::*;

pub const DEFAULT_OUTPUT_SUFFIX: &str = "_no_bg";
pub const DEFAULT_ENGINE_ID: &str = "u2netp";
pub const DEFAULT_REMOVAL_STRENGTH: u8 = 50;
pub const GRAPHICS_ENGINE_ID: &str = "graphics-text";
/// Prefixes and suffixes are serialized UTF-8 literals. Keeping each affix
/// small leaves useful room for the source stem, sequence, and extension under
/// common 255-byte filesystem component limits.
pub const MAX_OUTPUT_AFFIX_BYTES: usize = 64;
pub const MIN_OUTPUT_SEQUENCE_PADDING: u8 = 1;
/// Padding is deliberately bounded below the widest `u32` value so unusually
/// wide cosmetic fields cannot consume arbitrary filename space.
pub const MAX_OUTPUT_SEQUENCE_PADDING: u8 = 9;
/// Terminal work without an atomically persisted output must remain below 100.
pub const TERMINAL_NON_SUCCESS_PROGRESS: u8 = 99;

#[derive(Debug, Error)]
pub enum CoreError {
    #[error("input path does not exist: {0}")]
    InputMissing(PathBuf),
    #[error("input path is not a regular file: {0}")]
    InputNotFile(PathBuf),
    #[error("output suffix must be a non-empty portable filename literal")]
    InvalidSuffix,
    #[error(
        "output {field} must be at most {max_bytes} UTF-8 bytes and contain no path separators, control characters, or Windows-illegal filename characters"
    )]
    InvalidOutputAffix {
        field: &'static str,
        max_bytes: usize,
    },
    #[error("source-stem template must include a prefix, suffix, or sequence")]
    EmptyOutputTemplate,
    #[error("output sequence padding must be between {minimum} and {maximum}")]
    InvalidSequencePadding { minimum: u8, maximum: u8 },
    #[error("removal engine ID must contain only lowercase letters, numbers, and hyphens")]
    InvalidEngineId,
    #[error("removal strength must be between 0 and 100")]
    InvalidStrength,
    #[error("pipeline schema version {found} is unsupported; expected {expected}")]
    UnsupportedPipelineVersion { found: u16, expected: u16 },
    #[error("pipeline feature is not available in the current executor: {feature}")]
    UnsupportedPipelineFeature { feature: &'static str },
    #[error("{format} quality must be between {minimum} and {maximum}")]
    InvalidEncodeQuality {
        format: &'static str,
        minimum: u8,
        maximum: u8,
    },
    #[error(
        "resize dimensions must be non-zero, no larger than {max_side} per side, and no larger than {max_pixels} total pixels"
    )]
    InvalidResizeDimensions { max_side: u32, max_pixels: u64 },
    #[error("blurred-source background radius must be between {minimum} and {maximum}")]
    InvalidCompositeBlurRadius { minimum: u8, maximum: u8 },
    #[error(
        "custom background image path must be an absolute path without parent-directory traversal"
    )]
    InvalidCompositeImagePath,
    #[error("output directory must not be empty")]
    InvalidOutputDirectory,
    #[error("output directory must not contain parent-directory (`..`) traversal")]
    InvalidOutputDirectoryTraversal,
    #[error("output path {output} aliases input path {input}; inputs are never overwritten")]
    OutputOverwritesInput { input: PathBuf, output: PathBuf },
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct ProcessRequest {
    pub id: Uuid,
    pub input_path: PathBuf,
}

impl ProcessRequest {
    pub fn validate(&self) -> Result<(), CoreError> {
        if !self.input_path.exists() {
            return Err(CoreError::InputMissing(self.input_path.clone()));
        }
        if !self.input_path.is_file() {
            return Err(CoreError::InputNotFile(self.input_path.clone()));
        }
        Ok(())
    }
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct BatchOptions {
    #[serde(default = "default_suffix")]
    pub suffix: String,
    #[serde(default)]
    pub overwrite: bool,
    #[serde(default = "default_engine_id")]
    pub engine_id: String,
    #[serde(default = "default_strength")]
    pub strength: u8,
}

impl Default for BatchOptions {
    fn default() -> Self {
        Self {
            suffix: default_suffix(),
            overwrite: false,
            engine_id: default_engine_id(),
            strength: default_strength(),
        }
    }
}

impl BatchOptions {
    pub fn validate(&self) -> Result<(), CoreError> {
        validate_suffix(&self.suffix)?;
        validate_engine_id(&self.engine_id)?;
        if self.strength > 100 {
            return Err(CoreError::InvalidStrength);
        }
        Ok(())
    }
}

pub(crate) fn validate_suffix(suffix: &str) -> Result<(), CoreError> {
    if suffix.trim().is_empty() || !is_portable_filename_literal(suffix) {
        return Err(CoreError::InvalidSuffix);
    }
    Ok(())
}

pub(crate) fn validate_output_affix(affix: &str, field: &'static str) -> Result<(), CoreError> {
    if !is_portable_filename_literal(affix) {
        return Err(CoreError::InvalidOutputAffix {
            field,
            max_bytes: MAX_OUTPUT_AFFIX_BYTES,
        });
    }
    Ok(())
}

fn is_portable_filename_literal(value: &str) -> bool {
    value.len() <= MAX_OUTPUT_AFFIX_BYTES
        && value.chars().all(|character| {
            !character.is_control()
                && !matches!(
                    character,
                    '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*'
                )
        })
}

pub(crate) fn validate_engine_id(engine_id: &str) -> Result<(), CoreError> {
    if engine_id.is_empty()
        || engine_id.len() > 64
        || !engine_id
            .bytes()
            .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-')
    {
        return Err(CoreError::InvalidEngineId);
    }
    Ok(())
}

fn default_suffix() -> String {
    DEFAULT_OUTPUT_SUFFIX.to_owned()
}

fn default_engine_id() -> String {
    DEFAULT_ENGINE_ID.to_owned()
}

const fn default_strength() -> u8 {
    DEFAULT_REMOVAL_STRENGTH
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum JobState {
    Queued,
    Loading,
    Processing,
    Saving,
    Completed,
    Skipped,
    Failed,
    Cancelled,
}

/// The concrete stage currently using the serialized full-image work gate.
///
/// Stage changes are timestamps, not estimated percentage milestones. The UI
/// may use the elapsed time to describe an active item and derive a batch ETA
/// only from completed, atomically persisted items.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum JobStage {
    Decoding,
    Preprocessing,
    Inference,
    Postprocessing,
    Resizing,
    Compositing,
    Encoding,
    Persisting,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct JobProgress {
    pub id: Uuid,
    pub state: JobState,
    pub progress: u8,
    pub stage: Option<JobStage>,
    pub elapsed_ms: Option<u64>,
    pub output_path: Option<PathBuf>,
    pub output_size_bytes: Option<u64>,
    pub output_width: Option<u32>,
    pub output_height: Option<u32>,
    pub output_format: Option<String>,
    pub error: Option<String>,
    pub pipeline: Option<ImagePipeline>,
}

/// Facts about a successfully persisted output. These are supplied only after
/// the atomic write returns successfully and are intentionally separate from
/// in-progress timing updates.
#[derive(Clone, Debug)]
pub struct CompletedOutput {
    pub path: PathBuf,
    pub size_bytes: u64,
    pub width: u32,
    pub height: u32,
    pub format: String,
}

impl JobProgress {
    /// Records the start of one measured production stage. In-progress work
    /// deliberately has no fractional completion claim: only `completed` can
    /// reach 100 after `Persisting` has successfully returned.
    pub fn stage_started(id: Uuid, state: JobState, stage: JobStage, elapsed_ms: u64) -> Self {
        Self {
            id,
            state,
            progress: 0,
            stage: Some(stage),
            elapsed_ms: Some(elapsed_ms),
            output_path: None,
            output_size_bytes: None,
            output_width: None,
            output_height: None,
            output_format: None,
            error: None,
            pipeline: None,
        }
    }

    pub fn completed(
        id: Uuid,
        output: CompletedOutput,
        pipeline: ImagePipeline,
        elapsed_ms: u64,
    ) -> Self {
        Self {
            id,
            state: JobState::Completed,
            progress: 100,
            stage: None,
            elapsed_ms: Some(elapsed_ms),
            output_path: Some(output.path),
            output_size_bytes: Some(output.size_bytes),
            output_width: Some(output.width),
            output_height: Some(output.height),
            output_format: Some(output.format),
            error: None,
            pipeline: Some(pipeline),
        }
    }

    pub fn failed(id: Uuid, error: impl Into<String>) -> Self {
        Self {
            id,
            state: JobState::Failed,
            progress: TERMINAL_NON_SUCCESS_PROGRESS,
            stage: None,
            elapsed_ms: None,
            output_path: None,
            output_size_bytes: None,
            output_width: None,
            output_height: None,
            output_format: None,
            error: Some(error.into()),
            pipeline: None,
        }
    }

    pub fn failed_with_pipeline(
        id: Uuid,
        error: impl Into<String>,
        pipeline: ImagePipeline,
    ) -> Self {
        Self {
            id,
            state: JobState::Failed,
            progress: TERMINAL_NON_SUCCESS_PROGRESS,
            stage: None,
            elapsed_ms: None,
            output_path: None,
            output_size_bytes: None,
            output_width: None,
            output_height: None,
            output_format: None,
            error: Some(error.into()),
            pipeline: Some(pipeline),
        }
    }

    pub fn cancelled(id: Uuid, pipeline: ImagePipeline) -> Self {
        Self {
            id,
            state: JobState::Cancelled,
            progress: TERMINAL_NON_SUCCESS_PROGRESS,
            stage: None,
            elapsed_ms: None,
            output_path: None,
            output_size_bytes: None,
            output_width: None,
            output_height: None,
            output_format: None,
            error: None,
            pipeline: Some(pipeline),
        }
    }

    /// Records a terminal collision skip without claiming ownership of the
    /// pre-existing path that caused it.
    pub fn skipped(id: Uuid, pipeline: ImagePipeline) -> Self {
        Self {
            id,
            state: JobState::Skipped,
            progress: TERMINAL_NON_SUCCESS_PROGRESS,
            stage: None,
            elapsed_ms: None,
            output_path: None,
            output_size_bytes: None,
            output_width: None,
            output_height: None,
            output_format: None,
            error: None,
            pipeline: Some(pipeline),
        }
    }
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ImageCandidate {
    pub path: PathBuf,
    pub name: String,
    pub size_bytes: u64,
}

impl ImageCandidate {
    pub fn from_path(path: PathBuf) -> std::io::Result<Self> {
        let metadata = path.metadata()?;
        let name = path
            .file_name()
            .and_then(|name| name.to_str())
            .unwrap_or("image")
            .to_owned();
        Ok(Self {
            path,
            name,
            size_bytes: metadata.len(),
        })
    }
}

pub fn display_path(path: &Path) -> String {
    path.to_string_lossy().into_owned()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn options_reject_path_traversal() {
        for suffix in ["", " ", "../cutout", "\\cutout", "bad:name", "bad\nname"] {
            let options = BatchOptions {
                suffix: suffix.to_owned(),
                overwrite: false,
                ..BatchOptions::default()
            };
            assert!(options.validate().is_err(), "accepted {suffix:?}");
        }
        let oversized = BatchOptions {
            suffix: "x".repeat(MAX_OUTPUT_AFFIX_BYTES + 1),
            ..BatchOptions::default()
        };
        assert!(oversized.validate().is_err());
    }

    #[test]
    fn options_validate_engine_and_strength() {
        let valid = BatchOptions {
            engine_id: GRAPHICS_ENGINE_ID.to_owned(),
            strength: 100,
            ..BatchOptions::default()
        };
        assert!(valid.validate().is_ok());

        for engine_id in ["", "AI Model", "../model", "UPPER"] {
            let options = BatchOptions {
                engine_id: engine_id.to_owned(),
                ..BatchOptions::default()
            };
            assert!(options.validate().is_err(), "accepted {engine_id:?}");
        }

        let too_strong = BatchOptions {
            strength: 101,
            ..BatchOptions::default()
        };
        assert!(too_strong.validate().is_err());
    }

    #[test]
    fn measured_stage_progress_never_claims_fractional_completion() {
        let stage =
            JobProgress::stage_started(Uuid::nil(), JobState::Processing, JobStage::Inference, 42);
        assert_eq!(stage.progress, 0);
        assert_eq!(stage.stage, Some(JobStage::Inference));
        assert_eq!(stage.elapsed_ms, Some(42));
    }

    #[test]
    fn terminal_progress_records_the_exact_pipeline_snapshot() {
        let pipeline = ImagePipeline::default();
        let completed = JobProgress::completed(
            Uuid::nil(),
            CompletedOutput {
                path: PathBuf::from("result.png"),
                size_bytes: 123,
                width: 40,
                height: 30,
                format: "png".to_owned(),
            },
            pipeline.clone(),
            1234,
        );
        assert_eq!(completed.pipeline, Some(pipeline.clone()));
        assert_eq!(completed.output_size_bytes, Some(123));
        assert_eq!(completed.output_width, Some(40));
        assert_eq!(completed.output_height, Some(30));
        assert_eq!(completed.output_format.as_deref(), Some("png"));
        assert_eq!(completed.progress, 100);
        assert_eq!(completed.elapsed_ms, Some(1234));

        let failed = JobProgress::failed_with_pipeline(Uuid::nil(), "failed", pipeline.clone());
        assert_eq!(failed.pipeline, Some(pipeline.clone()));
        assert_eq!(failed.progress, TERMINAL_NON_SUCCESS_PROGRESS);

        let cancelled = JobProgress::cancelled(Uuid::nil(), pipeline.clone());
        assert_eq!(cancelled.pipeline, Some(pipeline.clone()));
        assert_eq!(cancelled.progress, TERMINAL_NON_SUCCESS_PROGRESS);

        let skipped = JobProgress::skipped(Uuid::nil(), pipeline);
        assert_eq!(skipped.state, JobState::Skipped);
        assert_eq!(skipped.progress, TERMINAL_NON_SUCCESS_PROGRESS);
        assert!(skipped.output_path.is_none());
        assert!(skipped.output_size_bytes.is_none());
    }
}
