//! Versioned, serializable image-operation pipeline contracts.
//!
//! Decode, safety probing, EXIF orientation, and color decode are mandatory
//! prerequisites and deliberately do not appear as caller-controlled stages.
//! The field layout fixes execution order: optional background removal, then
//! one optional size operation, exactly one encode, and exactly one atomic
//! persistence stage.

use std::path::{Component, Path, PathBuf};

use serde::{Deserialize, Serialize};

use crate::{
    BatchOptions, CoreError, MAX_OUTPUT_SEQUENCE_PADDING, MIN_OUTPUT_SEQUENCE_PADDING,
    validate_engine_id, validate_output_affix, validate_suffix,
};

/// The newest pipeline schema emitted by this release.
pub const IMAGE_PIPELINE_SCHEMA_VERSION: u16 = 2;
/// The original removal-only schema remains readable for terminal snapshots
/// produced by the baseline release.
pub const LEGACY_IMAGE_PIPELINE_SCHEMA_VERSION: u16 = 1;

/// Output safety limits shared by future resize implementations.
pub const MAX_PIPELINE_OUTPUT_SIDE: u32 = 65_535;
pub const MAX_PIPELINE_OUTPUT_PIXELS: u64 = 150_000_000;

/// A complete, persistable snapshot of one image-processing configuration.
///
/// JSON object key order is not meaningful. Execution order comes from the
/// typed fields in this structure and cannot be supplied or rearranged by a
/// caller. The decode/orientation prerequisite is implicit.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct ImagePipeline {
    pub schema_version: u16,
    pub operations: OrderedImageOperations,
    pub encode: EncodeStage,
    pub persistence: PersistenceStage,
}

impl ImagePipeline {
    /// Bridges the current desktop batch options into the ordered contract.
    ///
    /// This maps the existing behavior exactly: one background-removal stage,
    /// no size operation, straight-alpha PNG, a literal suffix, and either
    /// collision-safe renaming or replacement of an existing *output*.
    pub fn from_batch_options(
        options: &BatchOptions,
        output_directory: Option<PathBuf>,
    ) -> Result<Self, CoreError> {
        options.validate()?;
        let pipeline = Self {
            schema_version: IMAGE_PIPELINE_SCHEMA_VERSION,
            operations: OrderedImageOperations {
                background_removal: Some(BackgroundRemovalStage {
                    engine_id: options.engine_id.clone(),
                    strength: options.strength,
                }),
                size: None,
            },
            encode: EncodeStage::Png {
                compression: PngCompression::Balanced,
                metadata: MetadataPolicy::Strip,
            },
            persistence: PersistenceStage {
                location: output_directory.map_or(OutputLocation::AlongsideInput, |path| {
                    OutputLocation::Directory { path }
                }),
                naming: OutputNaming::SourceStemWithSuffix {
                    suffix: options.suffix.clone(),
                },
                collision: if options.overwrite {
                    CollisionPolicy::ReplaceExistingOutput
                } else {
                    CollisionPolicy::Rename
                },
            },
        };
        pipeline.validate()?;
        Ok(pipeline)
    }

    /// Validates the schema and every nested stage without touching an image.
    pub fn validate(&self) -> Result<(), CoreError> {
        if self.schema_version != LEGACY_IMAGE_PIPELINE_SCHEMA_VERSION
            && self.schema_version != IMAGE_PIPELINE_SCHEMA_VERSION
        {
            return Err(CoreError::UnsupportedPipelineVersion {
                found: self.schema_version,
                expected: IMAGE_PIPELINE_SCHEMA_VERSION,
            });
        }
        self.operations.validate()?;
        self.encode.validate()?;
        self.persistence.validate()?;

        if self.schema_version == LEGACY_IMAGE_PIPELINE_SCHEMA_VERSION {
            if self.operations.background_removal.is_none() {
                return Err(CoreError::UnsupportedPipelineFeature {
                    feature: "schema v1 pipeline without background removal",
                });
            }
            if self.operations.size.is_some() {
                return Err(CoreError::UnsupportedPipelineFeature {
                    feature: "schema v1 size operation",
                });
            }
            if !matches!(self.encode, EncodeStage::TransparentPng) {
                return Err(CoreError::UnsupportedPipelineFeature {
                    feature: "schema v1 non-PNG encoding",
                });
            }
            if !matches!(
                self.persistence.naming,
                OutputNaming::SourceStemWithSuffix { .. }
            ) {
                return Err(CoreError::UnsupportedPipelineFeature {
                    feature: "schema v1 source-stem template",
                });
            }
            if matches!(self.persistence.collision, CollisionPolicy::Skip) {
                return Err(CoreError::UnsupportedPipelineFeature {
                    feature: "schema v1 skip collision policy",
                });
            }
        }
        Ok(())
    }

    /// Applies the capability gate of the current Rust executor.
    ///
    /// Schema v1 remains removal-only. Schema v2 adds conversion, resize, and
    /// format-specific encoding and all three collision policies. AI
    /// upscaling remains reserved and must fail rather than being ignored.
    pub fn validate_current_capabilities(&self) -> Result<(), CoreError> {
        self.validate()?;
        if let Some(size) = &self.operations.size {
            match size {
                SizeStage::Resize(_) => {}
                SizeStage::Upscale(_) => {
                    return Err(CoreError::UnsupportedPipelineFeature { feature: "upscale" });
                }
            }
        }
        Ok(())
    }

    /// Returns the semantic execution sequence for result/history snapshots.
    /// Decode and orientation are intentionally absent because they are an
    /// unconditional prerequisite rather than a user-selectable stage.
    #[must_use]
    pub fn stage_order(&self) -> Vec<PipelineStageKind> {
        let mut stages = Vec::with_capacity(4);
        if self.operations.background_removal.is_some() {
            stages.push(PipelineStageKind::BackgroundRemoval);
        }
        if let Some(size) = &self.operations.size {
            stages.push(match size {
                SizeStage::Resize(_) => PipelineStageKind::Resize,
                SizeStage::Upscale(_) => PipelineStageKind::Upscale,
            });
        }
        stages.push(PipelineStageKind::Encode);
        stages.push(PipelineStageKind::Persist);
        stages
    }
}

impl Default for ImagePipeline {
    fn default() -> Self {
        // Keep this infallible and explicit: default construction never parses
        // or validates user-controlled data.
        Self {
            schema_version: IMAGE_PIPELINE_SCHEMA_VERSION,
            operations: OrderedImageOperations {
                background_removal: Some(BackgroundRemovalStage {
                    engine_id: crate::DEFAULT_ENGINE_ID.to_owned(),
                    strength: crate::DEFAULT_REMOVAL_STRENGTH,
                }),
                size: None,
            },
            encode: EncodeStage::Png {
                compression: PngCompression::Balanced,
                metadata: MetadataPolicy::Strip,
            },
            persistence: PersistenceStage {
                location: OutputLocation::AlongsideInput,
                naming: OutputNaming::SourceStemWithSuffix {
                    suffix: crate::DEFAULT_OUTPUT_SUFFIX.to_owned(),
                },
                collision: CollisionPolicy::Rename,
            },
        }
    }
}

/// User-selectable operations in their only valid structural order.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct OrderedImageOperations {
    /// If absent, oriented source pixels pass directly to the size/encode path.
    pub background_removal: Option<BackgroundRemovalStage>,
    /// Resize and upscale are mutually exclusive because there is one typed
    /// size slot. Processing support is capability-gated by future executors.
    pub size: Option<SizeStage>,
}

impl OrderedImageOperations {
    fn validate(&self) -> Result<(), CoreError> {
        if let Some(removal) = &self.background_removal {
            removal.validate()?;
        }
        if let Some(size) = &self.size {
            size.validate()?;
        }
        Ok(())
    }
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct BackgroundRemovalStage {
    pub engine_id: String,
    pub strength: u8,
}

impl BackgroundRemovalStage {
    fn validate(&self) -> Result<(), CoreError> {
        validate_engine_id(&self.engine_id)?;
        if self.strength > 100 {
            return Err(CoreError::InvalidStrength);
        }
        Ok(())
    }
}

/// The single structural slot after removal and before encode.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(
    tag = "kind",
    content = "options",
    rename_all = "camelCase",
    deny_unknown_fields
)]
pub enum SizeStage {
    Resize(ResizeStage),
    Upscale(UpscaleStage),
}

impl SizeStage {
    fn validate(&self) -> Result<(), CoreError> {
        match self {
            Self::Resize(stage) => stage.validate(),
            Self::Upscale(stage) => stage.validate(),
        }
    }
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct ResizeStage {
    pub width: u32,
    pub height: u32,
    pub aspect_policy: ResizeAspectPolicy,
}

impl ResizeStage {
    fn validate(&self) -> Result<(), CoreError> {
        let pixels = u64::from(self.width) * u64::from(self.height);
        if self.width == 0
            || self.height == 0
            || self.width > MAX_PIPELINE_OUTPUT_SIDE
            || self.height > MAX_PIPELINE_OUTPUT_SIDE
            || pixels > MAX_PIPELINE_OUTPUT_PIXELS
        {
            return Err(CoreError::InvalidResizeDimensions {
                max_side: MAX_PIPELINE_OUTPUT_SIDE,
                max_pixels: MAX_PIPELINE_OUTPUT_PIXELS,
            });
        }
        Ok(())
    }
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum ResizeAspectPolicy {
    Fit,
    Fill,
    Stretch,
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct UpscaleStage {
    pub engine_id: String,
    pub factor: UpscaleFactor,
}

impl UpscaleStage {
    fn validate(&self) -> Result<(), CoreError> {
        validate_engine_id(&self.engine_id)
    }
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
pub enum UpscaleFactor {
    #[serde(rename = "2x")]
    X2,
    #[serde(rename = "4x")]
    X4,
    #[serde(rename = "8x")]
    X8,
}

/// Exactly one explicit, format-specific encode stage is required.
///
/// `transparentPng` is retained solely so schema-v1 snapshots remain
/// readable. New callers emit schema v2 and the explicit `png` variant.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(tag = "format", rename_all = "camelCase", deny_unknown_fields)]
pub enum EncodeStage {
    TransparentPng,
    Png {
        compression: PngCompression,
        metadata: MetadataPolicy,
    },
    Jpeg {
        quality: u8,
        background: RgbColor,
        metadata: MetadataPolicy,
    },
    /// The pinned pure-Rust encoder supports lossless WebP only.
    Webp {
        metadata: MetadataPolicy,
    },
    Bmp {
        metadata: MetadataPolicy,
    },
    Tiff {
        metadata: MetadataPolicy,
    },
}

impl EncodeStage {
    fn validate(&self) -> Result<(), CoreError> {
        if let Self::Jpeg { quality, .. } = self
            && !(1..=100).contains(quality)
        {
            return Err(CoreError::InvalidEncodeQuality {
                format: "JPEG",
                minimum: 1,
                maximum: 100,
            });
        }
        Ok(())
    }

    #[must_use]
    pub const fn extension(&self) -> &'static str {
        match self {
            Self::TransparentPng | Self::Png { .. } => "png",
            Self::Jpeg { .. } => "jpg",
            Self::Webp { .. } => "webp",
            Self::Bmp { .. } => "bmp",
            Self::Tiff { .. } => "tiff",
        }
    }

    #[must_use]
    pub const fn preserves_alpha(&self) -> bool {
        !matches!(self, Self::Jpeg { .. })
    }

    #[must_use]
    pub const fn display_name(&self) -> &'static str {
        match self {
            Self::TransparentPng | Self::Png { .. } => "PNG",
            Self::Jpeg { .. } => "JPEG",
            Self::Webp { .. } => "WebP (lossless)",
            Self::Bmp { .. } => "BMP",
            Self::Tiff { .. } => "TIFF",
        }
    }
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum PngCompression {
    Fast,
    Balanced,
    Smallest,
}

/// Pixel-only output is deliberate: decode currently does not retain a
/// trustworthy, orientation-adjusted metadata block to copy.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum MetadataPolicy {
    Strip,
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct RgbColor {
    pub red: u8,
    pub green: u8,
    pub blue: u8,
}

impl Default for RgbColor {
    fn default() -> Self {
        Self {
            red: 255,
            green: 255,
            blue: 255,
        }
    }
}

/// Atomic persistence and naming options. Atomicity and input protection are
/// invariants, not caller-controlled booleans.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct PersistenceStage {
    pub location: OutputLocation,
    pub naming: OutputNaming,
    pub collision: CollisionPolicy,
}

impl PersistenceStage {
    fn validate(&self) -> Result<(), CoreError> {
        if let OutputLocation::Directory { path } = &self.location {
            if path.as_os_str().is_empty() {
                return Err(CoreError::InvalidOutputDirectory);
            }
            // Reject `..` before any filesystem identity check. Lexically
            // collapsing it is not equivalent to OS path traversal across a
            // symlink, especially when the output directory does not exist yet.
            // Native pickers return ordinary absolute paths, so this closes an
            // untrusted-IPC ambiguity without weakening normal destinations.
            if path
                .components()
                .any(|component| matches!(component, Component::ParentDir))
            {
                return Err(CoreError::InvalidOutputDirectoryTraversal);
            }
        }
        self.naming.validate()
    }

    /// Rejects a planned destination that is the input itself, regardless of
    /// collision policy. Call this after the I/O layer resolves the final name
    /// and before it creates or replaces any filesystem entry.
    pub fn validate_destination(&self, input: &Path, output: &Path) -> Result<(), CoreError> {
        if paths_alias(input, output) {
            return Err(CoreError::OutputOverwritesInput {
                input: input.to_path_buf(),
                output: output.to_path_buf(),
            });
        }
        Ok(())
    }
}

#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase", deny_unknown_fields)]
pub enum OutputLocation {
    AlongsideInput,
    Directory { path: PathBuf },
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase", deny_unknown_fields)]
pub enum OutputNaming {
    SourceStemWithSuffix {
        suffix: String,
    },
    SourceStemTemplate {
        prefix: String,
        suffix: String,
        sequence: Option<OutputSequence>,
    },
}

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "camelCase", deny_unknown_fields)]
enum OutputNamingWire {
    SourceStemWithSuffix {
        suffix: String,
    },
    SourceStemTemplate {
        prefix: String,
        suffix: String,
        sequence: RequiredNullableOutputSequence,
    },
}

#[derive(Deserialize)]
#[serde(untagged)]
enum RequiredNullableOutputSequence {
    Sequence(OutputSequence),
    Null,
}

impl<'de> Deserialize<'de> for OutputNaming {
    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>
    where
        D: serde::Deserializer<'de>,
    {
        Ok(match OutputNamingWire::deserialize(deserializer)? {
            OutputNamingWire::SourceStemWithSuffix { suffix } => {
                Self::SourceStemWithSuffix { suffix }
            }
            OutputNamingWire::SourceStemTemplate {
                prefix,
                suffix,
                sequence,
            } => Self::SourceStemTemplate {
                prefix,
                suffix,
                sequence: match sequence {
                    RequiredNullableOutputSequence::Sequence(sequence) => Some(sequence),
                    RequiredNullableOutputSequence::Null => None,
                },
            },
        })
    }
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct OutputSequence {
    pub start: u32,
    pub padding: u8,
}

impl OutputNaming {
    fn validate(&self) -> Result<(), CoreError> {
        match self {
            Self::SourceStemWithSuffix { suffix } => validate_suffix(suffix),
            Self::SourceStemTemplate {
                prefix,
                suffix,
                sequence,
            } => {
                validate_output_affix(prefix, "prefix")?;
                validate_output_affix(suffix, "suffix")?;
                if prefix.is_empty() && suffix.is_empty() && sequence.is_none() {
                    return Err(CoreError::EmptyOutputTemplate);
                }
                if let Some(sequence) = sequence {
                    sequence.validate()?;
                }
                Ok(())
            }
        }
    }
}

impl OutputSequence {
    fn validate(&self) -> Result<(), CoreError> {
        if !(MIN_OUTPUT_SEQUENCE_PADDING..=MAX_OUTPUT_SEQUENCE_PADDING).contains(&self.padding) {
            return Err(CoreError::InvalidSequencePadding {
                minimum: MIN_OUTPUT_SEQUENCE_PADDING,
                maximum: MAX_OUTPUT_SEQUENCE_PADDING,
            });
        }
        Ok(())
    }
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum CollisionPolicy {
    Rename,
    Skip,
    /// May replace a pre-existing output artifact, never an input path.
    ReplaceExistingOutput,
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum PipelineStageKind {
    BackgroundRemoval,
    Resize,
    Upscale,
    Encode,
    Persist,
}

fn paths_alias(input: &Path, output: &Path) -> bool {
    if input == output {
        return true;
    }

    if let (Ok(input), Ok(output)) = (input.canonicalize(), output.canonicalize()) {
        return input == output;
    }

    // A new output cannot be canonicalized yet. Resolving its existing parent
    // still catches a symlinked output directory that points at the input's
    // directory.
    let Some(output_name) = output.file_name() else {
        return false;
    };
    let Some(output_parent) = output.parent() else {
        return false;
    };
    let (Ok(input), Ok(output_parent)) = (input.canonicalize(), output_parent.canonicalize())
    else {
        return false;
    };
    input == output_parent.join(output_name)
}

#[cfg(test)]
mod tests {
    use serde_json::{Value, json};

    use super::*;

    #[test]
    fn default_pipeline_maps_current_batch_behavior() {
        let mapped = ImagePipeline::from_batch_options(&BatchOptions::default(), None)
            .expect("default batch options must map");

        assert_eq!(mapped, ImagePipeline::default());
        assert!(mapped.validate_current_capabilities().is_ok());
        assert_eq!(
            mapped.stage_order(),
            vec![
                PipelineStageKind::BackgroundRemoval,
                PipelineStageKind::Encode,
                PipelineStageKind::Persist,
            ]
        );
        assert_eq!(
            serde_json::to_value(&mapped).expect("serialize pipeline"),
            json!({
                "schemaVersion": 2,
                "operations": {
                    "backgroundRemoval": { "engineId": "u2netp", "strength": 50 },
                    "size": null
                },
                "encode": {
                    "format": "png",
                    "compression": "balanced",
                    "metadata": "strip"
                },
                "persistence": {
                    "location": { "kind": "alongsideInput" },
                    "naming": {
                        "kind": "sourceStemWithSuffix",
                        "suffix": "_no_bg"
                    },
                    "collision": "rename"
                }
            })
        );
    }

    #[test]
    fn current_mapping_preserves_selected_engine_output_and_overwrite_semantics() {
        let options = BatchOptions {
            suffix: "_cutout".to_owned(),
            overwrite: true,
            engine_id: crate::GRAPHICS_ENGINE_ID.to_owned(),
            strength: 100,
        };
        let pipeline = ImagePipeline::from_batch_options(&options, Some(PathBuf::from("rendered")))
            .expect("valid current mapping");

        assert_eq!(
            pipeline.operations.background_removal,
            Some(BackgroundRemovalStage {
                engine_id: crate::GRAPHICS_ENGINE_ID.to_owned(),
                strength: 100,
            })
        );
        assert_eq!(
            pipeline.persistence,
            PersistenceStage {
                location: OutputLocation::Directory {
                    path: PathBuf::from("rendered"),
                },
                naming: OutputNaming::SourceStemWithSuffix {
                    suffix: "_cutout".to_owned(),
                },
                collision: CollisionPolicy::ReplaceExistingOutput,
            }
        );
    }

    #[test]
    fn structural_slots_fix_operation_order_and_exclusivity() {
        let mut pipeline = ImagePipeline::default();
        pipeline.operations.size = Some(SizeStage::Resize(ResizeStage {
            width: 1_920,
            height: 1_080,
            aspect_policy: ResizeAspectPolicy::Fit,
        }));
        assert!(pipeline.validate().is_ok());
        assert_eq!(
            pipeline.stage_order(),
            vec![
                PipelineStageKind::BackgroundRemoval,
                PipelineStageKind::Resize,
                PipelineStageKind::Encode,
                PipelineStageKind::Persist,
            ]
        );

        pipeline.operations.background_removal = None;
        pipeline.operations.size = Some(SizeStage::Upscale(UpscaleStage {
            engine_id: "future-upscaler".to_owned(),
            factor: UpscaleFactor::X4,
        }));
        assert!(pipeline.validate().is_ok());
        assert_eq!(
            pipeline.stage_order(),
            vec![
                PipelineStageKind::Upscale,
                PipelineStageKind::Encode,
                PipelineStageKind::Persist,
            ]
        );
        assert!(matches!(
            pipeline.validate_current_capabilities(),
            Err(CoreError::UnsupportedPipelineFeature { feature: "upscale" })
        ));
    }

    #[test]
    fn current_capability_gate_accepts_skip_but_rejects_unimplemented_upscale() {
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
        assert!(matches!(
            pipeline.validate_current_capabilities(),
            Err(CoreError::UnsupportedPipelineFeature { feature: "upscale" })
        ));

        pipeline.operations.size = None;
        pipeline.persistence.collision = CollisionPolicy::Skip;
        assert!(pipeline.validate_current_capabilities().is_ok());
    }

    #[test]
    fn unsupported_version_and_nested_values_fail_closed() {
        let mut pipeline = ImagePipeline {
            schema_version: 3,
            ..ImagePipeline::default()
        };
        assert!(matches!(
            pipeline.validate(),
            Err(CoreError::UnsupportedPipelineVersion {
                found: 3,
                expected: IMAGE_PIPELINE_SCHEMA_VERSION,
            })
        ));

        pipeline = ImagePipeline::default();
        pipeline.operations.background_removal = Some(BackgroundRemovalStage {
            engine_id: "unknown MODEL".to_owned(),
            strength: 101,
        });
        assert!(matches!(
            pipeline.validate(),
            Err(CoreError::InvalidEngineId)
        ));

        pipeline.operations.background_removal = Some(BackgroundRemovalStage {
            engine_id: crate::DEFAULT_ENGINE_ID.to_owned(),
            strength: 101,
        });
        assert!(matches!(
            pipeline.validate(),
            Err(CoreError::InvalidStrength)
        ));

        for bad_format in ["gif", "avif", "heic"] {
            let value = replace_at(
                serde_json::to_value(ImagePipeline::default()).unwrap(),
                &["encode", "format"],
                json!(bad_format),
            );
            assert!(
                serde_json::from_value::<ImagePipeline>(value).is_err(),
                "accepted unsupported format {bad_format}"
            );
        }

        let value = replace_at(
            serde_json::to_value(ImagePipeline::default()).unwrap(),
            &["operations", "size"],
            json!({ "kind": "upscale", "options": {
                "engineId": "upscaler", "factor": "3x"
            }}),
        );
        assert!(serde_json::from_value::<ImagePipeline>(value).is_err());
    }

    #[test]
    fn schema_v1_snapshot_remains_readable_but_cannot_gain_v2_features() {
        let legacy = json!({
            "schemaVersion": 1,
            "operations": {
                "backgroundRemoval": { "engineId": "u2netp", "strength": 50 },
                "size": null
            },
            "encode": { "format": "transparentPng" },
            "persistence": {
                "location": { "kind": "alongsideInput" },
                "naming": { "kind": "sourceStemWithSuffix", "suffix": "_no_bg" },
                "collision": "rename"
            }
        });
        let mut pipeline: ImagePipeline = serde_json::from_value(legacy).expect("legacy schema");
        assert!(pipeline.validate_current_capabilities().is_ok());

        pipeline.operations.background_removal = None;
        assert!(matches!(
            pipeline.validate(),
            Err(CoreError::UnsupportedPipelineFeature {
                feature: "schema v1 pipeline without background removal"
            })
        ));

        pipeline.operations.background_removal = Some(BackgroundRemovalStage {
            engine_id: crate::DEFAULT_ENGINE_ID.to_owned(),
            strength: 50,
        });
        pipeline.encode = EncodeStage::Webp {
            metadata: MetadataPolicy::Strip,
        };
        assert!(matches!(
            pipeline.validate(),
            Err(CoreError::UnsupportedPipelineFeature {
                feature: "schema v1 non-PNG encoding"
            })
        ));
    }

    #[test]
    fn v2_encode_options_are_format_specific_and_validate_quality() {
        let variants = [
            EncodeStage::Png {
                compression: PngCompression::Smallest,
                metadata: MetadataPolicy::Strip,
            },
            EncodeStage::Jpeg {
                quality: 90,
                background: RgbColor::default(),
                metadata: MetadataPolicy::Strip,
            },
            EncodeStage::Webp {
                metadata: MetadataPolicy::Strip,
            },
            EncodeStage::Bmp {
                metadata: MetadataPolicy::Strip,
            },
            EncodeStage::Tiff {
                metadata: MetadataPolicy::Strip,
            },
        ];
        for encode in variants {
            let pipeline = ImagePipeline {
                encode: encode.clone(),
                ..ImagePipeline::default()
            };
            assert!(pipeline.validate().is_ok(), "rejected {encode:?}");
            assert!(!encode.extension().is_empty());
        }

        let pipeline = ImagePipeline {
            encode: EncodeStage::Jpeg {
                quality: 0,
                background: RgbColor::default(),
                metadata: MetadataPolicy::Strip,
            },
            ..ImagePipeline::default()
        };
        assert!(matches!(
            pipeline.validate(),
            Err(CoreError::InvalidEncodeQuality { format: "JPEG", .. })
        ));
    }

    #[test]
    fn malformed_or_oversized_resize_options_are_rejected() {
        for (width, height) in [
            (0, 100),
            (100, 0),
            (MAX_PIPELINE_OUTPUT_SIDE + 1, 1),
            (20_000, 20_000),
        ] {
            let mut pipeline = ImagePipeline::default();
            pipeline.operations.size = Some(SizeStage::Resize(ResizeStage {
                width,
                height,
                aspect_policy: ResizeAspectPolicy::Fit,
            }));
            assert!(
                matches!(
                    pipeline.validate(),
                    Err(CoreError::InvalidResizeDimensions { .. })
                ),
                "accepted {width}x{height}"
            );
        }
    }

    #[test]
    fn serde_rejects_unknown_fields_missing_stages_and_attempted_decode_injection() {
        let base = serde_json::to_value(ImagePipeline::default()).unwrap();

        for (path, field) in [
            (&[][..], "decode"),
            (&["operations"][..], "resizeAfterEncode"),
            (&["operations", "backgroundRemoval"][..], "modelPath"),
            (&["encode"][..], "quality"),
            (&["persistence"][..], "allowInputOverwrite"),
            (&["persistence", "naming"][..], "prefix"),
        ] {
            let value = insert_at(base.clone(), path, field, json!(true));
            assert!(
                serde_json::from_value::<ImagePipeline>(value).is_err(),
                "accepted unknown field {field} at {path:?}"
            );
        }

        for required in ["operations", "encode", "persistence"] {
            let mut value = base.clone();
            value
                .as_object_mut()
                .expect("pipeline object")
                .remove(required);
            assert!(
                serde_json::from_value::<ImagePipeline>(value).is_err(),
                "accepted missing {required}"
            );
        }

        let duplicate_encode = r#"{
            "schemaVersion":1,
            "operations":{"backgroundRemoval":null,"size":null},
            "encode":{"format":"transparentPng"},
            "encode":{"format":"transparentPng"},
            "persistence":{
                "location":{"kind":"alongsideInput"},
                "naming":{"kind":"sourceStemWithSuffix","suffix":"_out"},
                "collision":"rename"
            }
        }"#;
        assert!(serde_json::from_str::<ImagePipeline>(duplicate_encode).is_err());
    }

    #[test]
    fn persistence_rejects_invalid_naming_location_and_input_overwrite() {
        let mut pipeline = ImagePipeline::default();
        pipeline.persistence.naming = OutputNaming::SourceStemWithSuffix {
            suffix: "../escape".to_owned(),
        };
        assert!(matches!(pipeline.validate(), Err(CoreError::InvalidSuffix)));

        pipeline = ImagePipeline::default();
        pipeline.persistence.location = OutputLocation::Directory {
            path: PathBuf::new(),
        };
        assert!(matches!(
            pipeline.validate(),
            Err(CoreError::InvalidOutputDirectory)
        ));

        pipeline.persistence.location = OutputLocation::Directory {
            path: PathBuf::from("renders/../other"),
        };
        assert!(matches!(
            pipeline.validate(),
            Err(CoreError::InvalidOutputDirectoryTraversal)
        ));

        pipeline = ImagePipeline::default();
        pipeline.persistence.collision = CollisionPolicy::ReplaceExistingOutput;
        let input = Path::new("/images/photo.png");
        assert!(matches!(
            pipeline
                .persistence
                .validate_destination(input, Path::new("/images/photo.png")),
            Err(CoreError::OutputOverwritesInput { .. })
        ));
        assert!(
            pipeline
                .persistence
                .validate_destination(input, Path::new("/images/photo_no_bg.png"))
                .is_ok()
        );
    }

    #[test]
    fn source_stem_template_is_strict_and_serializes_with_nullable_sequence() {
        let mut pipeline = ImagePipeline::default();
        pipeline.persistence.naming = OutputNaming::SourceStemTemplate {
            prefix: "final-".to_owned(),
            suffix: "-cutout".to_owned(),
            sequence: Some(OutputSequence {
                start: 7,
                padding: 4,
            }),
        };
        assert!(pipeline.validate_current_capabilities().is_ok());
        assert_eq!(
            serde_json::to_value(&pipeline.persistence.naming).unwrap(),
            json!({
                "kind": "sourceStemTemplate",
                "prefix": "final-",
                "suffix": "-cutout",
                "sequence": { "start": 7, "padding": 4 }
            })
        );

        pipeline.persistence.naming = OutputNaming::SourceStemTemplate {
            prefix: "archived-".to_owned(),
            suffix: String::new(),
            sequence: None,
        };
        assert_eq!(
            serde_json::to_value(&pipeline.persistence.naming).unwrap(),
            json!({
                "kind": "sourceStemTemplate",
                "prefix": "archived-",
                "suffix": "",
                "sequence": null
            })
        );
        assert!(pipeline.validate().is_ok());
        let explicit_null = json!({
            "kind": "sourceStemTemplate",
            "prefix": "archived-",
            "suffix": "",
            "sequence": null
        });
        assert!(serde_json::from_value::<OutputNaming>(explicit_null).is_ok());
        let missing_sequence = json!({
            "kind": "sourceStemTemplate",
            "prefix": "archived-",
            "suffix": ""
        });
        assert!(serde_json::from_value::<OutputNaming>(missing_sequence).is_err());

        for (prefix, suffix, sequence, expected) in [
            ("", "", None, "source-stem template"),
            ("bad/name", "", None, "output prefix"),
            ("", "bad:name", None, "output suffix"),
            (
                "",
                "",
                Some(OutputSequence {
                    start: 0,
                    padding: 0,
                }),
                "padding",
            ),
            (
                "",
                "",
                Some(OutputSequence {
                    start: u32::MAX,
                    padding: MAX_OUTPUT_SEQUENCE_PADDING + 1,
                }),
                "padding",
            ),
        ] {
            pipeline.persistence.naming = OutputNaming::SourceStemTemplate {
                prefix: prefix.to_owned(),
                suffix: suffix.to_owned(),
                sequence,
            };
            let error = pipeline.validate().unwrap_err().to_string();
            assert!(error.contains(expected), "unexpected error: {error}");
        }

        pipeline.persistence.naming = OutputNaming::SourceStemTemplate {
            prefix: "x".repeat(crate::MAX_OUTPUT_AFFIX_BYTES + 1),
            suffix: String::new(),
            sequence: None,
        };
        assert!(matches!(
            pipeline.validate(),
            Err(CoreError::InvalidOutputAffix {
                field: "prefix",
                ..
            })
        ));
    }

    #[test]
    fn schema_v1_rejects_the_v2_source_stem_template() {
        let mut pipeline = ImagePipeline {
            schema_version: LEGACY_IMAGE_PIPELINE_SCHEMA_VERSION,
            encode: EncodeStage::TransparentPng,
            ..ImagePipeline::default()
        };
        pipeline.persistence.naming = OutputNaming::SourceStemTemplate {
            prefix: "legacy-".to_owned(),
            suffix: String::new(),
            sequence: None,
        };
        assert!(matches!(
            pipeline.validate(),
            Err(CoreError::UnsupportedPipelineFeature {
                feature: "schema v1 source-stem template"
            })
        ));
    }

    #[test]
    fn schema_v1_rejects_the_v2_skip_collision_policy() {
        let legacy_with_skip = json!({
            "schemaVersion": 1,
            "operations": {
                "backgroundRemoval": { "engineId": "u2netp", "strength": 50 },
                "size": null
            },
            "encode": { "format": "transparentPng" },
            "persistence": {
                "location": { "kind": "alongsideInput" },
                "naming": { "kind": "sourceStemWithSuffix", "suffix": "_no_bg" },
                "collision": "skip"
            }
        });
        let pipeline: ImagePipeline =
            serde_json::from_value(legacy_with_skip).expect("recognized strict pipeline shape");

        assert!(matches!(
            pipeline.validate_current_capabilities(),
            Err(CoreError::UnsupportedPipelineFeature {
                feature: "schema v1 skip collision policy"
            })
        ));
    }

    fn insert_at(mut value: Value, path: &[&str], field: &str, inserted: Value) -> Value {
        let mut object = &mut value;
        for segment in path {
            object = object
                .get_mut(*segment)
                .unwrap_or_else(|| panic!("missing test path segment {segment}"));
        }
        object
            .as_object_mut()
            .expect("test path must resolve to an object")
            .insert(field.to_owned(), inserted);
        value
    }

    fn replace_at(mut value: Value, path: &[&str], replacement: Value) -> Value {
        let (last, parents) = path.split_last().expect("replacement path");
        let mut object = &mut value;
        for segment in parents {
            object = object
                .get_mut(*segment)
                .unwrap_or_else(|| panic!("missing test path segment {segment}"));
        }
        object
            .as_object_mut()
            .expect("test path parent must be an object")
            .insert((*last).to_owned(), replacement);
        value
    }
}
