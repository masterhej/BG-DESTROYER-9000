//! Shared, non-Tauri execution of the ordered image pipeline.
//!
//! The desktop adapter prepares an optional removal engine and serializes calls
//! through its full-image gate. This crate owns the actual decode/remove/resize/
//! composite/encode/persist sequence so future entry points cannot grow a
//! second image implementation.

use std::{
    collections::{HashMap, HashSet, hash_map::Entry},
    ffi::{OsStr, OsString},
    fs, io,
    path::{Component, Path, PathBuf},
    sync::{Arc, Mutex},
    time::Instant,
};

use bg_core::{
    BackgroundRemovalStage, CompositeImageFit, CompositeStage, EncodeStage,
    GraphicsBackgroundPolicy, GraphicsMatteMode, ImagePipeline, JobStage, JobState, OutputLocation,
    OutputNaming, ProcessRequest, ResizeAspectPolicy, ResizeStage, RgbColor, SizeStage,
};
use bg_inference::{
    AlphaPlane, BackgroundPrediction, GraphicsBackgroundRemover, GraphicsMatteRefinement,
    GraphicsRemovalOptions, InferenceCancellation, InferenceError, InferenceStage,
    OnnxBackgroundRemover, decode_image,
};
use image::{GrayImage, Rgba, Rgba32FImage, RgbaImage, imageops::FilterType};
use serde::Serialize;
use thiserror::Error;
use unicode_normalization::UnicodeNormalization;
use uuid::Uuid;

/// Caps the resize buffers that can be requested in one serialized image job.
/// The estimate includes the source RGBA plane, image's floating-point
/// separable-resize intermediates, and the final RGBA plane.
pub const MAX_RESIZE_WORKING_BYTES: u64 = 1_500_000_000;
/// Bounds the foreground, decoded secondary background, linear blur buffers,
/// and opaque composite output that can coexist inside the shared image gate.
pub const MAX_COMPOSITE_WORKING_BYTES: u64 = 1_500_000_000;
const MAX_COLLISION_RENAME_ATTEMPTS: u32 = 10_000;
/// Round-trip-safe WebP side limit for the pinned codec stack. The VP8L format
/// and encoder permit 16,384, but image-webp 0.2.4's decoder wraps that exact
/// maximum to zero while parsing the frame header.
pub const MAX_WEBP_OUTPUT_SIDE: u32 = 16_383;

#[derive(Debug, Error)]
pub enum PipelineError {
    #[error(transparent)]
    Validation(#[from] bg_core::CoreError),
    #[error("pipeline requests removal engine {requested}, but {prepared} is prepared")]
    RemovalEngineMismatch { requested: String, prepared: String },
    #[error("pipeline requests removal engine {0}, but no removal engine is prepared")]
    RemovalEngineMissing(String),
    #[error(transparent)]
    Inference(#[from] InferenceError),
    #[error("image processing was cancelled")]
    Cancelled,
    #[error(transparent)]
    Persistence(#[from] bg_io::IoError),
    #[error(
        "resize would require approximately {estimated_bytes} working bytes; limit is {limit_bytes}"
    )]
    ResizeMemoryLimit {
        estimated_bytes: u64,
        limit_bytes: u64,
    },
    #[error(
        "background composite would require approximately {estimated_bytes} working bytes; limit is {limit_bytes}"
    )]
    CompositeMemoryLimit {
        estimated_bytes: u64,
        limit_bytes: u64,
    },
    #[error("{format} supports at most {maximum} pixels per side; output is {width}×{height}")]
    FormatDimensionLimit {
        format: &'static str,
        maximum: u32,
        width: u32,
        height: u32,
    },
    #[error("could not inspect input {path}: {source}")]
    InputMetadata {
        path: PathBuf,
        #[source]
        source: std::io::Error,
    },
    #[error("custom background image is not a regular file: {0}")]
    CompositeImageNotFile(PathBuf),
    #[error("batch contains duplicate request ID {0}")]
    DuplicateRequestId(Uuid),
    #[error("planned output {output} aliases batch input {input}; inputs are never overwritten")]
    OutputAliasesBatchInput { input: PathBuf, output: PathBuf },
    #[error("multiple batch items resolve to replace-existing destination {0}")]
    DuplicateBatchDestination(PathBuf),
    #[error("output destination is already reserved by another active batch: {0}")]
    OutputAlreadyReserved(PathBuf),
    #[error(
        "multiple existing names are equivalent under portable case/Unicode rules for destination {0}"
    )]
    AmbiguousPortableCollision(PathBuf),
    #[error(
        "output sequence overflow: start {start} plus zero-based request index {request_index} exceeds u32"
    )]
    SequenceOverflow { start: u32, request_index: usize },
    #[error("could not inspect output path {path}: {source}")]
    OutputInspection {
        path: PathBuf,
        #[source]
        source: std::io::Error,
    },
    #[error("could not reserve a collision-safe output name for {0}")]
    OutputReservationExhausted(PathBuf),
    #[error("the planned output belongs to a different request")]
    PlannedRequestMismatch,
    #[error("the planned output was produced by a different image pipeline")]
    PlannedPipelineMismatch,
    #[error("the planned output disposition does not match the pipeline collision policy")]
    PlannedDispositionMismatch,
    #[error("a skipped output plan cannot be executed")]
    PlannedOutputSkipped,
    #[error("planned output became occupied before it could be persisted: {0}")]
    PlannedDestinationOccupied(PathBuf),
    #[error("the process-wide output reservation registry is unavailable")]
    ReservationRegistryUnavailable,
}

pub trait BackgroundRemovalProcessor: Sync {
    fn predict_background(
        &self,
        input_path: &Path,
        removal: &BackgroundRemovalStage,
        preserve_original_source: bool,
        cancellation: Option<&InferenceCancellation>,
        on_stage: &mut dyn FnMut(InferenceStage),
    ) -> Result<BackgroundPrediction, InferenceError>;
}

impl BackgroundRemovalProcessor for OnnxBackgroundRemover {
    fn predict_background(
        &self,
        input_path: &Path,
        removal: &BackgroundRemovalStage,
        _preserve_original_source: bool,
        cancellation: Option<&InferenceCancellation>,
        on_stage: &mut dyn FnMut(InferenceStage),
    ) -> Result<BackgroundPrediction, InferenceError> {
        OnnxBackgroundRemover::predict_background_with_progress_and_cancellation(
            self,
            input_path,
            removal.strength,
            cancellation,
            on_stage,
        )
    }
}

impl BackgroundRemovalProcessor for GraphicsBackgroundRemover {
    fn predict_background(
        &self,
        input_path: &Path,
        removal: &BackgroundRemovalStage,
        preserve_original_source: bool,
        cancellation: Option<&InferenceCancellation>,
        on_stage: &mut dyn FnMut(InferenceStage),
    ) -> Result<BackgroundPrediction, InferenceError> {
        GraphicsBackgroundRemover::predict_background_with_options(
            self,
            input_path,
            removal.strength,
            GraphicsRemovalOptions {
                preserve_enclosed_details: removal.graphics_background_policy
                    == GraphicsBackgroundPolicy::EdgeConnected,
                matte_refinement: match removal.graphics_matte_mode {
                    GraphicsMatteMode::LegacyDistance => GraphicsMatteRefinement::LegacyDistance,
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
        )
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct PipelineOutput {
    pub path: PathBuf,
    pub input_bytes: u64,
    pub output_bytes: u64,
    pub width: u32,
    pub height: u32,
    /// Wall-clock duration measured from the first decode boundary through the
    /// successful atomic persistence. This is suitable for a next-item ETA,
    /// never for a fabricated fractional-completion percentage.
    pub elapsed_ms: u64,
}

/// A measured boundary in the production image pipeline.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct PipelineProgress {
    pub state: JobState,
    pub stage: JobStage,
    pub elapsed_ms: u64,
}

fn ensure_not_cancelled(cancellation: Option<&InferenceCancellation>) -> Result<(), PipelineError> {
    if cancellation.is_some_and(InferenceCancellation::is_cancelled) {
        return Err(PipelineError::Cancelled);
    }
    Ok(())
}

/// Why a batch planner selected a particular output path.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum PlannedOutputDisposition {
    /// The preferred output name was unused when the batch was planned.
    Available,
    /// A filesystem entry, protected input, or earlier reservation required a
    /// deterministic numbered suffix.
    Renamed,
    /// The pipeline explicitly permits replacing a pre-existing output.
    ReplaceExisting,
    /// The desired portable filename collided and policy requested no work.
    Skipped,
}

/// One output reservation bound to its request, pipeline, and protected batch.
///
/// The protected input paths and pipeline are retained privately so execution
/// can revalidate the exact plan immediately before persistence. Callers cannot
/// weaken input protection by supplying a smaller list later.
#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PlannedOutput {
    pub request_id: Uuid,
    pub input_path: PathBuf,
    pub output_path: PathBuf,
    pub disposition: PlannedOutputDisposition,
    #[serde(skip_serializing)]
    protected_inputs: Arc<[PathBuf]>,
    #[serde(skip_serializing)]
    pipeline: Arc<ImagePipeline>,
}

/// Process-wide owner of portable output identities held by active batches.
/// Clones share the same registry; previews intentionally do not use it.
#[derive(Clone, Default)]
pub struct OutputReservationRegistry {
    inner: Arc<Mutex<HashSet<CollisionIdentity>>>,
}

/// A batch plan whose non-skipped destinations remain reserved until drop.
/// All early returns, cancellations, and task failures therefore release the
/// destinations without bespoke cleanup paths.
pub struct OutputPlanLease {
    outputs: Vec<PlannedOutput>,
    reservations: Vec<CollisionIdentity>,
    registry: OutputReservationRegistry,
}

impl OutputPlanLease {
    #[must_use]
    pub fn outputs(&self) -> &[PlannedOutput] {
        &self.outputs
    }
}

impl Drop for OutputPlanLease {
    fn drop(&mut self) {
        if let Ok(mut active) = self.registry.inner.lock() {
            for identity in &self.reservations {
                active.remove(identity);
            }
        }
    }
}

#[derive(Clone, Debug, Eq, Hash, PartialEq)]
struct CollisionIdentity {
    parent: PathBuf,
    filename: PortableFilename,
}

#[derive(Clone, Debug, Eq, Hash, PartialEq)]
enum PortableFilename {
    Unicode(String),
    /// Invalid UTF-8 stays byte/native exact. It is never lossy-normalized or
    /// replaced while making a collision decision.
    Native(OsString),
}

/// Executes one validated item. The caller must hold the application's shared
/// full-image gate for the duration of this call.
pub fn execute_image_pipeline(
    request: &ProcessRequest,
    pipeline: &ImagePipeline,
    prepared_removal: Option<(&str, &dyn BackgroundRemovalProcessor)>,
    report_progress: impl FnMut(PipelineProgress),
) -> Result<PipelineOutput, PipelineError> {
    let mut planned = plan_batch_outputs(std::slice::from_ref(request), pipeline)?;
    let planned = planned.pop().ok_or(PipelineError::PlannedRequestMismatch)?;
    execute_image_pipeline_to_with_cancellation(
        request,
        pipeline,
        &planned,
        prepared_removal,
        None,
        report_progress,
    )
}

/// Executes one item at its previously reserved destination.
///
/// The caller must hold the application's shared full-image gate. The plan is
/// bound to the exact request, pipeline, and full set of batch inputs. Input
/// aliases are checked both before decode and immediately before the atomic
/// write, while the destination itself is never silently replanned.
pub fn execute_image_pipeline_to(
    request: &ProcessRequest,
    pipeline: &ImagePipeline,
    planned: &PlannedOutput,
    prepared_removal: Option<(&str, &dyn BackgroundRemovalProcessor)>,
    report_progress: impl FnMut(PipelineProgress),
) -> Result<PipelineOutput, PipelineError> {
    execute_image_pipeline_to_with_cancellation(
        request,
        pipeline,
        planned,
        prepared_removal,
        None,
        report_progress,
    )
}

/// Executes one item with a one-shot cancellation token. Cancellation is
/// checked at every production boundary, and model-backed removal registers
/// the token with ONNX Runtime for the duration of its current `Session::run`.
pub fn execute_image_pipeline_to_with_cancellation(
    request: &ProcessRequest,
    pipeline: &ImagePipeline,
    planned: &PlannedOutput,
    prepared_removal: Option<(&str, &dyn BackgroundRemovalProcessor)>,
    cancellation: Option<&InferenceCancellation>,
    mut report_progress: impl FnMut(PipelineProgress),
) -> Result<PipelineOutput, PipelineError> {
    request.validate()?;
    pipeline.validate_current_capabilities()?;
    validate_planned_binding(request, pipeline, planned)?;
    validate_planned_destination(planned)?;
    ensure_not_cancelled(cancellation)?;
    let input_bytes = request
        .input_path
        .metadata()
        .map_err(|source| PipelineError::InputMetadata {
            path: request.input_path.clone(),
            source,
        })?
        .len();
    let started = Instant::now();
    let mut report_stage = |state: JobState, stage: JobStage| {
        report_progress(PipelineProgress {
            state,
            stage,
            elapsed_ms: started.elapsed().as_millis().try_into().unwrap_or(u64::MAX),
        });
    };
    let prediction = if let Some(removal) = &pipeline.operations.background_removal {
        let Some((prepared_id, processor)) = prepared_removal else {
            return Err(PipelineError::RemovalEngineMissing(
                removal.engine_id.clone(),
            ));
        };
        if prepared_id != removal.engine_id {
            return Err(PipelineError::RemovalEngineMismatch {
                requested: removal.engine_id.clone(),
                prepared: prepared_id.to_owned(),
            });
        }
        let preserve_original_source = matches!(
            pipeline.operations.composite,
            Some(CompositeStage::BlurredSource { .. })
        );
        let prediction = processor
            .predict_background(
                &request.input_path,
                removal,
                preserve_original_source,
                cancellation,
                &mut |stage| {
                    let (state, stage) = match stage {
                        InferenceStage::Decoding => (JobState::Loading, JobStage::Decoding),
                        InferenceStage::Preprocessing => {
                            (JobState::Processing, JobStage::Preprocessing)
                        }
                        InferenceStage::Inference => (JobState::Processing, JobStage::Inference),
                        InferenceStage::Postprocessing => {
                            (JobState::Processing, JobStage::Postprocessing)
                        }
                    };
                    report_stage(state, stage);
                },
            )
            .map_err(|error| match error {
                InferenceError::Cancelled => PipelineError::Cancelled,
                other => PipelineError::Inference(other),
            })?;
        Some(prediction)
    } else {
        None
    };
    ensure_not_cancelled(cancellation)?;

    let needs_blurred_source = matches!(
        pipeline.operations.composite,
        Some(CompositeStage::BlurredSource { .. })
    );
    let (mut image, blurred_source) = match (prediction, &pipeline.operations.size) {
        (Some(prediction), Some(SizeStage::Resize(resize))) => {
            report_stage(JobState::Processing, JobStage::Resizing);
            let (source, alpha, rgb_resample_alpha, original_source) =
                prediction.into_parts_with_original();
            let blurred_source = needs_blurred_source.then(|| {
                original_source.map_or_else(|| opaque_source(&source), opaque_source_owned)
            });
            let image = resize_removed_rgba(source, alpha, rgb_resample_alpha, resize)?;
            let blurred_source = match blurred_source {
                Some(source) => Some(resize_rgba(&source, resize)?),
                None => None,
            };
            (image, blurred_source)
        }
        (Some(prediction), None) => {
            report_stage(JobState::Processing, JobStage::Postprocessing);
            let (source, alpha, _rgb_resample_alpha, original_source) =
                prediction.into_parts_with_original();
            let blurred_source = needs_blurred_source.then(|| {
                original_source.map_or_else(|| opaque_source(&source), opaque_source_owned)
            });
            let image = apply_alpha(source, alpha)?;
            (image, blurred_source)
        }
        (None, Some(SizeStage::Resize(resize))) => {
            report_stage(JobState::Loading, JobStage::Decoding);
            let decoded = decode_image(&request.input_path)?.to_rgba8();
            let blurred_source = needs_blurred_source.then(|| opaque_source(&decoded));
            report_stage(JobState::Processing, JobStage::Resizing);
            let image = resize_rgba(&decoded, resize)?;
            let blurred_source = match blurred_source {
                Some(source) => Some(resize_rgba(&source, resize)?),
                None => None,
            };
            (image, blurred_source)
        }
        (None, None) => {
            report_stage(JobState::Loading, JobStage::Decoding);
            let image = decode_image(&request.input_path)?.to_rgba8();
            let blurred_source = needs_blurred_source.then(|| opaque_source(&image));
            (image, blurred_source)
        }
        (_, Some(SizeStage::Upscale(_))) => {
            return Err(
                bg_core::CoreError::UnsupportedPipelineFeature { feature: "upscale" }.into(),
            );
        }
    };
    ensure_not_cancelled(cancellation)?;
    if let Some(composite) = &pipeline.operations.composite {
        report_stage(JobState::Processing, JobStage::Compositing);
        image = apply_composite(&image, blurred_source.as_ref(), composite)?;
    }
    ensure_not_cancelled(cancellation)?;
    validate_format_dimensions(&pipeline.encode, image.width(), image.height())?;

    report_stage(JobState::Saving, JobStage::Encoding);
    validate_planned_destination(planned)?;
    ensure_not_cancelled(cancellation)?;
    let output_bytes = bg_io::write_image_atomic_with_progress(
        &image,
        &planned.output_path,
        &pipeline.encode,
        overwrite(pipeline),
        || {
            if cancellation.is_some_and(InferenceCancellation::is_cancelled) {
                return Err(bg_io::IoError::PersistAborted);
            }
            report_stage(JobState::Saving, JobStage::Persisting);
            Ok(())
        },
    )
    .map_err(|error| match error {
        bg_io::IoError::PersistAborted => PipelineError::Cancelled,
        other => PipelineError::Persistence(other),
    })?;
    Ok(PipelineOutput {
        path: planned.output_path.clone(),
        input_bytes,
        output_bytes,
        width: image.width(),
        height: image.height(),
        elapsed_ms: started.elapsed().as_millis().try_into().unwrap_or(u64::MAX),
    })
}

/// Plans every output in request order without decoding an image.
///
/// Existing filesystem entries, every batch input, and all earlier output
/// reservations participate in collision handling. A returned plan is the
/// execution contract: callers should pass its entries to
/// [`execute_image_pipeline_to`] rather than resolving names again.
pub fn plan_batch_outputs(
    requests: &[ProcessRequest],
    pipeline: &ImagePipeline,
) -> Result<Vec<PlannedOutput>, PipelineError> {
    Ok(plan_batch_outputs_with_active(requests, pipeline, &HashSet::new())?.outputs)
}

impl OutputReservationRegistry {
    /// Atomically plans a batch against every currently active batch and then
    /// leases each non-skipped portable destination until the returned value
    /// is dropped.
    pub fn reserve_batch_outputs(
        &self,
        requests: &[ProcessRequest],
        pipeline: &ImagePipeline,
    ) -> Result<OutputPlanLease, PipelineError> {
        let mut active = self
            .inner
            .lock()
            .map_err(|_| PipelineError::ReservationRegistryUnavailable)?;
        let build = plan_batch_outputs_with_active(requests, pipeline, &active)?;
        for identity in &build.reservations {
            active.insert(identity.clone());
        }
        drop(active);
        Ok(OutputPlanLease {
            outputs: build.outputs,
            reservations: build.reservations,
            registry: self.clone(),
        })
    }
}

struct PlanBuild {
    outputs: Vec<PlannedOutput>,
    reservations: Vec<CollisionIdentity>,
}

fn plan_batch_outputs_with_active(
    requests: &[ProcessRequest],
    pipeline: &ImagePipeline,
    active: &HashSet<CollisionIdentity>,
) -> Result<PlanBuild, PipelineError> {
    pipeline.validate_current_capabilities()?;

    let mut request_ids = HashSet::with_capacity(requests.len());
    for request in requests {
        request.validate()?;
        if !request_ids.insert(request.id) {
            return Err(PipelineError::DuplicateRequestId(request.id));
        }
    }

    let mut protected_paths = requests
        .iter()
        .map(|request| request.input_path.clone())
        .collect::<Vec<_>>();
    if let Some(CompositeStage::Image(stage)) = &pipeline.operations.composite {
        let metadata = stage
            .path
            .metadata()
            .map_err(|source| PipelineError::InputMetadata {
                path: stage.path.clone(),
                source,
            })?;
        if !metadata.is_file() {
            return Err(PipelineError::CompositeImageNotFile(stage.path.clone()));
        }
        protected_paths.push(stage.path.clone());
    }
    let protected_inputs = Arc::<[PathBuf]>::from(protected_paths);
    let mut protected_identities = HashSet::with_capacity(protected_inputs.len());
    for input in protected_inputs.iter() {
        protected_identities.insert(collision_identity(input).map_err(|source| {
            PipelineError::InputMetadata {
                path: input.clone(),
                source,
            }
        })?);
    }

    let bound_pipeline = Arc::new(pipeline.clone());
    let mut unavailable = active.clone();
    let mut local_reservations = HashSet::with_capacity(requests.len());
    let mut acquired = Vec::with_capacity(requests.len());
    let mut planned = Vec::with_capacity(requests.len());
    let mut inventory = DestinationInventory::default();
    for (request_index, request) in requests.iter().enumerate() {
        let desired = desired_output_path(&request.input_path, pipeline, request_index)?;
        let (output_path, disposition, identity) = match pipeline.persistence.collision {
            bg_core::CollisionPolicy::Rename => reserve_renamed_output(
                &desired,
                pipeline.encode.extension(),
                &protected_identities,
                &unavailable,
                &mut inventory,
            )?,
            bg_core::CollisionPolicy::ReplaceExistingOutput => {
                let inspection = inventory.inspect(&desired)?;
                let output_path = match inspection.existing_paths.as_slice() {
                    [] => desired.clone(),
                    [existing] => existing.clone(),
                    _ => return Err(PipelineError::AmbiguousPortableCollision(desired)),
                };
                validate_destination_against_inputs(&output_path, &protected_inputs)?;
                if active.contains(&inspection.identity) {
                    return Err(PipelineError::OutputAlreadyReserved(output_path));
                }
                if local_reservations.contains(&inspection.identity) {
                    return Err(PipelineError::DuplicateBatchDestination(desired));
                }
                (
                    output_path,
                    PlannedOutputDisposition::ReplaceExisting,
                    Some(inspection.identity),
                )
            }
            bg_core::CollisionPolicy::Skip => {
                let inspection = inventory.inspect(&desired)?;
                if !inspection.existing_paths.is_empty()
                    || protected_identities.contains(&inspection.identity)
                    || unavailable.contains(&inspection.identity)
                {
                    (desired, PlannedOutputDisposition::Skipped, None)
                } else {
                    (
                        desired,
                        PlannedOutputDisposition::Available,
                        Some(inspection.identity),
                    )
                }
            }
        };
        if let Some(identity) = identity {
            local_reservations.insert(identity.clone());
            unavailable.insert(identity.clone());
            acquired.push(identity);
        }
        planned.push(PlannedOutput {
            request_id: request.id,
            input_path: request.input_path.clone(),
            output_path,
            disposition,
            protected_inputs: Arc::clone(&protected_inputs),
            pipeline: Arc::clone(&bound_pipeline),
        });
    }
    Ok(PlanBuild {
        outputs: planned,
        reservations: acquired,
    })
}

fn reserve_renamed_output(
    desired: &Path,
    extension: &str,
    protected_inputs: &HashSet<CollisionIdentity>,
    reservations: &HashSet<CollisionIdentity>,
    inventory: &mut DestinationInventory,
) -> Result<(PathBuf, PlannedOutputDisposition, Option<CollisionIdentity>), PipelineError> {
    if let Some(identity) = available_identity(desired, protected_inputs, reservations, inventory)?
    {
        return Ok((
            desired.to_path_buf(),
            PlannedOutputDisposition::Available,
            Some(identity),
        ));
    }

    for index in 1..=MAX_COLLISION_RENAME_ATTEMPTS {
        let candidate = suffixed_output_path(desired, extension, &index.to_string())?;
        if let Some(identity) =
            available_identity(&candidate, protected_inputs, reservations, inventory)?
        {
            return Ok((candidate, PlannedOutputDisposition::Renamed, Some(identity)));
        }
    }

    Err(PipelineError::OutputReservationExhausted(
        desired.to_path_buf(),
    ))
}

fn available_identity(
    candidate: &Path,
    protected_inputs: &HashSet<CollisionIdentity>,
    reservations: &HashSet<CollisionIdentity>,
    inventory: &mut DestinationInventory,
) -> Result<Option<CollisionIdentity>, PipelineError> {
    let inspection = inventory.inspect(candidate)?;
    if !inspection.existing_paths.is_empty()
        || protected_inputs.contains(&inspection.identity)
        || reservations.contains(&inspection.identity)
    {
        Ok(None)
    } else {
        Ok(Some(inspection.identity))
    }
}

fn desired_output_path(
    input_path: &Path,
    pipeline: &ImagePipeline,
    request_index: usize,
) -> Result<PathBuf, PipelineError> {
    let output_directory = match &pipeline.persistence.location {
        OutputLocation::AlongsideInput => input_path
            .parent()
            .ok_or_else(|| bg_io::IoError::MissingParent(input_path.to_path_buf()))?,
        OutputLocation::Directory { path } => path.as_path(),
    };
    let source_stem = input_path
        .file_stem()
        .unwrap_or_else(|| OsStr::new("image"));
    let mut filename = OsString::new();
    match &pipeline.persistence.naming {
        OutputNaming::SourceStemWithSuffix { suffix } => {
            filename.push(source_stem);
            filename.push(suffix);
        }
        OutputNaming::SourceStemTemplate {
            prefix,
            suffix,
            sequence,
        } => {
            filename.push(prefix);
            filename.push(source_stem);
            filename.push(suffix);
            if let Some(sequence) = sequence {
                let index =
                    u32::try_from(request_index).map_err(|_| PipelineError::SequenceOverflow {
                        start: sequence.start,
                        request_index,
                    })?;
                let value =
                    sequence
                        .start
                        .checked_add(index)
                        .ok_or(PipelineError::SequenceOverflow {
                            start: sequence.start,
                            request_index,
                        })?;
                filename.push("_");
                filename.push(format!(
                    "{value:0width$}",
                    width = usize::from(sequence.padding)
                ));
            }
        }
    };
    filename.push(".");
    filename.push(pipeline.encode.extension());
    Ok(output_directory.join(filename))
}

fn suffixed_output_path(
    desired: &Path,
    extension: &str,
    suffix: &str,
) -> Result<PathBuf, PipelineError> {
    let parent = desired
        .parent()
        .ok_or_else(|| bg_io::IoError::MissingParent(desired.to_path_buf()))?;
    let mut filename = desired
        .file_stem()
        .unwrap_or_else(|| OsStr::new("image"))
        .to_os_string();
    filename.push("_");
    filename.push(suffix);
    filename.push(".");
    filename.push(extension);
    Ok(parent.join(filename))
}

#[derive(Default)]
struct DestinationInventory {
    directories: HashMap<PathBuf, DirectorySnapshot>,
}

#[derive(Default)]
struct DirectorySnapshot {
    entries: HashMap<PortableFilename, Vec<OsString>>,
}

struct CandidateInspection {
    identity: CollisionIdentity,
    existing_paths: Vec<PathBuf>,
}

impl DestinationInventory {
    fn inspect(&mut self, path: &Path) -> Result<CandidateInspection, PipelineError> {
        let parent = path
            .parent()
            .ok_or_else(|| bg_io::IoError::MissingParent(path.to_path_buf()))?;
        let parent_identity =
            path_identity(parent).map_err(|source| PipelineError::OutputInspection {
                path: parent.to_path_buf(),
                source,
            })?;
        let snapshot = match self.directories.entry(parent_identity.clone()) {
            Entry::Occupied(entry) => entry.into_mut(),
            Entry::Vacant(entry) => entry.insert(scan_destination_directory(parent)?),
        };
        let filename = path
            .file_name()
            .ok_or_else(|| bg_io::IoError::MissingParent(path.to_path_buf()))?;
        let portable = portable_filename(filename);
        let existing_paths = snapshot
            .entries
            .get(&portable)
            .into_iter()
            .flatten()
            .map(|name| parent.join(name))
            .collect();
        Ok(CandidateInspection {
            identity: CollisionIdentity {
                parent: parent_identity,
                filename: portable,
            },
            existing_paths,
        })
    }
}

fn scan_destination_directory(parent: &Path) -> Result<DirectorySnapshot, PipelineError> {
    let entries = match fs::read_dir(parent) {
        Ok(entries) => entries,
        Err(error) if error.kind() == io::ErrorKind::NotFound => {
            return Ok(DirectorySnapshot::default());
        }
        Err(source) => {
            return Err(PipelineError::OutputInspection {
                path: parent.to_path_buf(),
                source,
            });
        }
    };
    let mut snapshot = DirectorySnapshot::default();
    for entry in entries {
        let entry = entry.map_err(|source| PipelineError::OutputInspection {
            path: parent.to_path_buf(),
            source,
        })?;
        let name = entry.file_name();
        snapshot
            .entries
            .entry(portable_filename(&name))
            .or_default()
            .push(name);
    }
    Ok(snapshot)
}

fn collision_identity(path: &Path) -> io::Result<CollisionIdentity> {
    let parent = path
        .parent()
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "path has no parent"))?;
    let filename = path
        .file_name()
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "path has no filename"))?;
    Ok(CollisionIdentity {
        parent: path_identity(parent)?,
        filename: portable_filename(filename),
    })
}

fn portable_filename(filename: &OsStr) -> PortableFilename {
    match filename.to_str() {
        Some(filename) => {
            let lowercase = filename.chars().flat_map(char::to_lowercase);
            PortableFilename::Unicode(lowercase.nfc().collect())
        }
        None => PortableFilename::Native(filename.to_os_string()),
    }
}

/// Resolves symlinks in the longest existing ancestor, then appends any
/// missing tail components. This gives new output files and existing aliases a
/// common identity without requiring the destination directory to exist yet.
fn path_identity(path: &Path) -> io::Result<PathBuf> {
    if let Ok(canonical) = fs::canonicalize(path) {
        return Ok(canonical);
    }

    let absolute = if path.is_absolute() {
        path.to_path_buf()
    } else {
        std::env::current_dir()?.join(path)
    };
    let normalized = normalize_lexically(&absolute);
    let mut cursor = normalized.as_path();
    let mut missing = Vec::<OsString>::new();
    loop {
        match fs::canonicalize(cursor) {
            Ok(mut canonical) => {
                for component in missing.iter().rev() {
                    canonical.push(component);
                }
                return Ok(normalize_lexically(&canonical));
            }
            Err(error) if error.kind() == io::ErrorKind::NotFound => {
                let Some(filename) = cursor.file_name() else {
                    return Err(error);
                };
                missing.push(filename.to_os_string());
                let Some(parent) = cursor.parent() else {
                    return Err(error);
                };
                cursor = parent;
            }
            Err(error) => return Err(error),
        }
    }
}

fn normalize_lexically(path: &Path) -> PathBuf {
    let mut normalized = PathBuf::new();
    for component in path.components() {
        match component {
            Component::Prefix(prefix) => normalized.push(prefix.as_os_str()),
            Component::RootDir => normalized.push(component.as_os_str()),
            Component::CurDir => {}
            Component::ParentDir => {
                if normalized.file_name().is_some() {
                    normalized.pop();
                }
            }
            Component::Normal(value) => normalized.push(value),
        }
    }
    normalized
}

fn validate_planned_binding(
    request: &ProcessRequest,
    pipeline: &ImagePipeline,
    planned: &PlannedOutput,
) -> Result<(), PipelineError> {
    if request.id != planned.request_id || request.input_path != planned.input_path {
        return Err(PipelineError::PlannedRequestMismatch);
    }
    if pipeline != planned.pipeline.as_ref() {
        return Err(PipelineError::PlannedPipelineMismatch);
    }
    let disposition_matches = match pipeline.persistence.collision {
        bg_core::CollisionPolicy::Rename => matches!(
            planned.disposition,
            PlannedOutputDisposition::Available | PlannedOutputDisposition::Renamed
        ),
        bg_core::CollisionPolicy::ReplaceExistingOutput => {
            planned.disposition == PlannedOutputDisposition::ReplaceExisting
        }
        bg_core::CollisionPolicy::Skip => matches!(
            planned.disposition,
            PlannedOutputDisposition::Available | PlannedOutputDisposition::Skipped
        ),
    };
    if !disposition_matches {
        return Err(PipelineError::PlannedDispositionMismatch);
    }
    if planned.disposition == PlannedOutputDisposition::Skipped {
        return Err(PipelineError::PlannedOutputSkipped);
    }
    Ok(())
}

fn validate_planned_destination(planned: &PlannedOutput) -> Result<(), PipelineError> {
    validate_destination_against_inputs(&planned.output_path, &planned.protected_inputs)?;
    let inspection = DestinationInventory::default().inspect(&planned.output_path)?;
    match planned.disposition {
        PlannedOutputDisposition::Available | PlannedOutputDisposition::Renamed => {
            if inspection.existing_paths.is_empty() {
                Ok(())
            } else {
                Err(PipelineError::PlannedDestinationOccupied(
                    planned.output_path.clone(),
                ))
            }
        }
        PlannedOutputDisposition::ReplaceExisting => match inspection.existing_paths.as_slice() {
            [] => Ok(()),
            [existing] if existing == &planned.output_path => Ok(()),
            [_] => Err(PipelineError::PlannedDestinationOccupied(
                planned.output_path.clone(),
            )),
            _ => Err(PipelineError::AmbiguousPortableCollision(
                planned.output_path.clone(),
            )),
        },
        PlannedOutputDisposition::Skipped => Err(PipelineError::PlannedOutputSkipped),
    }
}

fn validate_destination_against_inputs(
    output: &Path,
    inputs: &[PathBuf],
) -> Result<(), PipelineError> {
    let output_exact = path_identity(output).map_err(|source| PipelineError::OutputInspection {
        path: output.to_path_buf(),
        source,
    })?;
    let output_portable =
        collision_identity(output).map_err(|source| PipelineError::OutputInspection {
            path: output.to_path_buf(),
            source,
        })?;
    for input in inputs {
        let input_exact = path_identity(input).map_err(|source| PipelineError::InputMetadata {
            path: input.clone(),
            source,
        })?;
        let input_portable =
            collision_identity(input).map_err(|source| PipelineError::InputMetadata {
                path: input.clone(),
                source,
            })?;
        if output_exact == input_exact || output_portable == input_portable {
            return Err(PipelineError::OutputAliasesBatchInput {
                input: input.clone(),
                output: output.to_path_buf(),
            });
        }
    }
    Ok(())
}

/// Resolves the current filesystem name for one pipeline item without
/// decoding it. Multi-item callers should use [`plan_batch_outputs`] so names
/// are reserved against earlier items in the same batch.
pub fn plan_pipeline_output_path(
    input_path: &Path,
    pipeline: &ImagePipeline,
) -> Result<PathBuf, PipelineError> {
    let request = ProcessRequest {
        id: Uuid::nil(),
        input_path: input_path.to_path_buf(),
    };
    plan_batch_outputs(std::slice::from_ref(&request), pipeline)?
        .pop()
        .map(|planned| planned.output_path)
        .ok_or(PipelineError::PlannedRequestMismatch)
}

fn overwrite(pipeline: &ImagePipeline) -> bool {
    matches!(
        pipeline.persistence.collision,
        bg_core::CollisionPolicy::ReplaceExistingOutput
    )
}

fn validate_format_dimensions(
    encode: &EncodeStage,
    width: u32,
    height: u32,
) -> Result<(), PipelineError> {
    if matches!(encode, EncodeStage::Webp { .. })
        && (width > MAX_WEBP_OUTPUT_SIDE || height > MAX_WEBP_OUTPUT_SIDE)
    {
        return Err(PipelineError::FormatDimensionLimit {
            format: "WebP",
            maximum: MAX_WEBP_OUTPUT_SIDE,
            width,
            height,
        });
    }
    Ok(())
}

/// Returns the exact pixel dimensions produced by a resize stage before any
/// fill crop is applied. `Fill` can therefore be larger than its final box.
#[must_use]
pub fn intermediate_resize_dimensions(
    source_width: u32,
    source_height: u32,
    resize: &ResizeStage,
) -> (u32, u32) {
    match resize.aspect_policy {
        ResizeAspectPolicy::Stretch => (resize.width, resize.height),
        ResizeAspectPolicy::Fit => {
            fit_dimensions(source_width, source_height, resize.width, resize.height)
        }
        ResizeAspectPolicy::Fill => {
            fill_dimensions(source_width, source_height, resize.width, resize.height)
        }
    }
}

#[must_use]
pub fn final_resize_dimensions(
    source_width: u32,
    source_height: u32,
    resize: &ResizeStage,
) -> (u32, u32) {
    match resize.aspect_policy {
        ResizeAspectPolicy::Fill | ResizeAspectPolicy::Stretch => (resize.width, resize.height),
        ResizeAspectPolicy::Fit => {
            intermediate_resize_dimensions(source_width, source_height, resize)
        }
    }
}

fn resize_rgba(image: &RgbaImage, resize: &ResizeStage) -> Result<RgbaImage, PipelineError> {
    let (intermediate_width, intermediate_height) =
        intermediate_resize_dimensions(image.width(), image.height(), resize);
    let (final_width, final_height) =
        final_resize_dimensions(image.width(), image.height(), resize);
    let estimated_bytes = estimated_resize_working_bytes(
        image.width(),
        image.height(),
        intermediate_width,
        intermediate_height,
        final_width,
        final_height,
    );
    if estimated_bytes > MAX_RESIZE_WORKING_BYTES {
        return Err(PipelineError::ResizeMemoryLimit {
            estimated_bytes,
            limit_bytes: MAX_RESIZE_WORKING_BYTES,
        });
    }

    if image.dimensions() == (intermediate_width, intermediate_height)
        && resize.aspect_policy != ResizeAspectPolicy::Fill
    {
        return Ok(image.clone());
    }

    // image::imageops requires premultiplied, scene-linear samples. Convert
    // sRGB to linear float, premultiply, resize once, then unpremultiply and
    // encode back to straight-alpha sRGB. This prevents both dark fringes and
    // hidden RGB from bleeding through transparent edges.
    let premultiplied = Rgba32FImage::from_fn(image.width(), image.height(), |x, y| {
        let source = image.get_pixel(x, y).0;
        let alpha = f32::from(source[3]) / 255.0;
        Rgba([
            srgb_to_linear(source[0]) * alpha,
            srgb_to_linear(source[1]) * alpha,
            srgb_to_linear(source[2]) * alpha,
            alpha,
        ])
    });
    let resized = image::imageops::resize(
        &premultiplied,
        intermediate_width,
        intermediate_height,
        FilterType::Lanczos3,
    );
    let resized = if resize.aspect_policy == ResizeAspectPolicy::Fill {
        let x = (intermediate_width - final_width) / 2;
        let y = (intermediate_height - final_height) / 2;
        image::imageops::crop_imm(&resized, x, y, final_width, final_height).to_image()
    } else {
        resized
    };
    Ok(RgbaImage::from_fn(final_width, final_height, |x, y| {
        let pixel = resized.get_pixel(x, y).0;
        let alpha = pixel[3].clamp(0.0, 1.0);
        if alpha <= f32::EPSILON {
            return Rgba([0, 0, 0, 0]);
        }
        Rgba([
            linear_to_srgb(pixel[0] / alpha),
            linear_to_srgb(pixel[1] / alpha),
            linear_to_srgb(pixel[2] / alpha),
            (alpha * 255.0).round().clamp(0.0, 255.0) as u8,
        ])
    }))
}

fn resize_removed_rgba(
    mut source: RgbaImage,
    removed_alpha: AlphaPlane,
    rgb_resample_alpha: Option<AlphaPlane>,
    resize: &ResizeStage,
) -> Result<RgbaImage, PipelineError> {
    validate_removed_resize_memory(
        source.width(),
        source.height(),
        resize,
        rgb_resample_alpha.is_some(),
    )?;
    let source_alpha = GrayImage::from_raw(
        source.width(),
        source.height(),
        source.pixels().map(|pixel| pixel.0[3]).collect(),
    )
    .ok_or_else(|| {
        InferenceError::InvalidOutput("could not construct source alpha plane".to_owned())
    })?;
    if let Some(rgb_resample_alpha) = rgb_resample_alpha {
        if source.dimensions() != rgb_resample_alpha.dimensions()
            || source.pixels().len() != rgb_resample_alpha.values().len()
        {
            return Err(InferenceError::InvalidOutput(
                "graphics RGB-resampling alpha dimensions do not match its source".to_owned(),
            )
            .into());
        }
        for (pixel, alpha) in source.pixels_mut().zip(rgb_resample_alpha.into_values()) {
            pixel.0[3] = alpha;
        }
    }
    let mut resized_source = resize_rgba(&source, resize)?;
    let removed_alpha =
        GrayImage::from_raw(source.width(), source.height(), removed_alpha.into_values())
            .ok_or_else(|| {
                InferenceError::InvalidOutput("could not construct removed alpha plane".to_owned())
            })?;
    let resized_source_alpha = resize_alpha(&source_alpha, resize)?;
    let resized_removed_alpha = resize_alpha(&removed_alpha, resize)?;
    for ((pixel, removed), source) in resized_source
        .pixels_mut()
        .zip(resized_removed_alpha.pixels())
        .zip(resized_source_alpha.pixels())
    {
        pixel.0[3] = removed.0[0].min(source.0[0]).min(pixel.0[3]);
    }
    Ok(resized_source)
}

fn apply_alpha(
    mut source: RgbaImage,
    removed_alpha: AlphaPlane,
) -> Result<RgbaImage, PipelineError> {
    if source.dimensions() != removed_alpha.dimensions()
        || source.pixels().len() != removed_alpha.values().len()
    {
        return Err(InferenceError::InvalidOutput(
            "background-removal alpha dimensions do not match its source".to_owned(),
        )
        .into());
    }
    for (pixel, alpha) in source.pixels_mut().zip(removed_alpha.into_values()) {
        pixel.0[3] = alpha;
    }
    Ok(source)
}

fn opaque_source(source: &RgbaImage) -> RgbaImage {
    RgbaImage::from_fn(source.width(), source.height(), |x, y| {
        let mut pixel = *source.get_pixel(x, y);
        pixel.0[3] = 255;
        pixel
    })
}

fn opaque_source_owned(mut source: RgbaImage) -> RgbaImage {
    for pixel in source.pixels_mut() {
        pixel.0[3] = 255;
    }
    source
}

fn apply_composite(
    foreground: &RgbaImage,
    blurred_source: Option<&RgbaImage>,
    composite: &CompositeStage,
) -> Result<RgbaImage, PipelineError> {
    match composite {
        CompositeStage::Solid { color } => {
            validate_composite_memory(foreground.width(), foreground.height(), 20)?;
            Ok(composite_over(foreground, None, *color))
        }
        CompositeStage::BlurredSource { radius } => {
            let source = blurred_source.ok_or_else(|| {
                PipelineError::Inference(InferenceError::InvalidOutput(
                    "blurred-source composite was not given the oriented source image".to_owned(),
                ))
            })?;
            if source.dimensions() != foreground.dimensions() {
                return Err(InferenceError::InvalidOutput(
                    "blurred-source dimensions do not match the foreground".to_owned(),
                )
                .into());
            }
            validate_composite_memory(foreground.width(), foreground.height(), 72)?;
            let blurred = blur_opaque_linear(source, *radius);
            Ok(composite_over_image(foreground, &blurred))
        }
        CompositeStage::Image(stage) => {
            let source = decode_image(&stage.path)?.to_rgba8();
            let source_pixels = u64::from(source.width()) * u64::from(source.height());
            let target_pixels = u64::from(foreground.width()) * u64::from(foreground.height());
            let estimated_bytes = source_pixels
                .saturating_mul(8)
                .saturating_add(target_pixels.saturating_mul(40));
            if estimated_bytes > MAX_COMPOSITE_WORKING_BYTES {
                return Err(PipelineError::CompositeMemoryLimit {
                    estimated_bytes,
                    limit_bytes: MAX_COMPOSITE_WORKING_BYTES,
                });
            }
            let backdrop = resize_composite_image(
                &source,
                foreground.width(),
                foreground.height(),
                stage.fit,
            )?;
            Ok(composite_over_image(foreground, &backdrop))
        }
    }
}

fn validate_composite_memory(
    width: u32,
    height: u32,
    bytes_per_pixel: u64,
) -> Result<(), PipelineError> {
    let estimated_bytes = u64::from(width)
        .saturating_mul(u64::from(height))
        .saturating_mul(bytes_per_pixel);
    if estimated_bytes > MAX_COMPOSITE_WORKING_BYTES {
        Err(PipelineError::CompositeMemoryLimit {
            estimated_bytes,
            limit_bytes: MAX_COMPOSITE_WORKING_BYTES,
        })
    } else {
        Ok(())
    }
}

fn resize_composite_image(
    image: &RgbaImage,
    width: u32,
    height: u32,
    fit: CompositeImageFit,
) -> Result<RgbaImage, PipelineError> {
    let resize = ResizeStage {
        width,
        height,
        aspect_policy: match fit {
            CompositeImageFit::Cover => ResizeAspectPolicy::Fill,
            CompositeImageFit::Stretch => ResizeAspectPolicy::Stretch,
        },
    };
    resize_rgba(image, &resize)
}

/// Blurs an already-opaque source in scene-linear RGB. It intentionally drops
/// the source alpha before blur so semi-transparent source pixels cannot create
/// dark halos in the saved opaque backdrop.
fn blur_opaque_linear(image: &RgbaImage, radius: u8) -> RgbaImage {
    let linear = Rgba32FImage::from_fn(image.width(), image.height(), |x, y| {
        let pixel = image.get_pixel(x, y).0;
        Rgba([
            srgb_to_linear(pixel[0]),
            srgb_to_linear(pixel[1]),
            srgb_to_linear(pixel[2]),
            1.0,
        ])
    });
    let blurred = image::imageops::blur(&linear, f32::from(radius));
    RgbaImage::from_fn(blurred.width(), blurred.height(), |x, y| {
        let pixel = blurred.get_pixel(x, y).0;
        Rgba([
            linear_to_srgb(pixel[0]),
            linear_to_srgb(pixel[1]),
            linear_to_srgb(pixel[2]),
            255,
        ])
    })
}

fn composite_over(
    foreground: &RgbaImage,
    background: Option<&RgbaImage>,
    solid: RgbColor,
) -> RgbaImage {
    RgbaImage::from_fn(foreground.width(), foreground.height(), |x, y| {
        let foreground = foreground.get_pixel(x, y).0;
        let alpha = f32::from(foreground[3]) / 255.0;
        let backdrop = background.map_or([solid.red, solid.green, solid.blue, 255], |image| {
            image.get_pixel(x, y).0
        });
        let backdrop_alpha = f32::from(backdrop[3]) / 255.0;
        let backdrop_factor = backdrop_alpha * (1.0 - alpha);
        Rgba([
            linear_to_srgb(
                srgb_to_linear(foreground[0]) * alpha
                    + srgb_to_linear(backdrop[0]) * backdrop_factor,
            ),
            linear_to_srgb(
                srgb_to_linear(foreground[1]) * alpha
                    + srgb_to_linear(backdrop[1]) * backdrop_factor,
            ),
            linear_to_srgb(
                srgb_to_linear(foreground[2]) * alpha
                    + srgb_to_linear(backdrop[2]) * backdrop_factor,
            ),
            255,
        ])
    })
}

fn composite_over_image(foreground: &RgbaImage, background: &RgbaImage) -> RgbaImage {
    debug_assert_eq!(foreground.dimensions(), background.dimensions());
    composite_over(
        foreground,
        Some(background),
        RgbColor {
            red: 0,
            green: 0,
            blue: 0,
        },
    )
}

fn resize_alpha(image: &GrayImage, resize: &ResizeStage) -> Result<GrayImage, PipelineError> {
    let (intermediate_width, intermediate_height) =
        intermediate_resize_dimensions(image.width(), image.height(), resize);
    let (final_width, final_height) =
        final_resize_dimensions(image.width(), image.height(), resize);
    let estimated_bytes = estimated_alpha_resize_working_bytes(
        image.width(),
        image.height(),
        intermediate_width,
        intermediate_height,
        final_width,
        final_height,
    );
    validate_resize_memory(estimated_bytes)?;
    if image.dimensions() == (intermediate_width, intermediate_height)
        && resize.aspect_policy != ResizeAspectPolicy::Fill
    {
        return Ok(image.clone());
    }
    // Triangle has non-negative normalized weights, so resizing both the
    // removed and source alpha planes preserves their pointwise ordering.
    let resized = image::imageops::resize(
        image,
        intermediate_width,
        intermediate_height,
        FilterType::Triangle,
    );
    if resize.aspect_policy == ResizeAspectPolicy::Fill {
        let x = (intermediate_width - final_width) / 2;
        let y = (intermediate_height - final_height) / 2;
        Ok(image::imageops::crop_imm(&resized, x, y, final_width, final_height).to_image())
    } else {
        Ok(resized)
    }
}

fn estimated_resize_working_bytes(
    source_width: u32,
    source_height: u32,
    intermediate_width: u32,
    intermediate_height: u32,
    final_width: u32,
    final_height: u32,
) -> u64 {
    let pixels = |width: u32, height: u32| u64::from(width) * u64::from(height);
    let source = pixels(source_width, source_height) * 20; // original RGBA8 + linear RGBA32F
    let vertical_float = pixels(source_width, intermediate_height) * 16;
    let intermediate = pixels(intermediate_width, intermediate_height) * 20; // float + RGBA8
    let final_copy = pixels(final_width, final_height) * 20; // fill crop float + final RGBA8
    source
        .saturating_add(vertical_float)
        .saturating_add(intermediate)
        .saturating_add(final_copy)
}

fn estimated_alpha_resize_working_bytes(
    source_width: u32,
    source_height: u32,
    intermediate_width: u32,
    intermediate_height: u32,
    final_width: u32,
    final_height: u32,
) -> u64 {
    let pixels = |width: u32, height: u32| u64::from(width).saturating_mul(u64::from(height));
    pixels(source_width, source_height)
        .saturating_add(pixels(source_width, intermediate_height).saturating_mul(16))
        .saturating_add(pixels(intermediate_width, intermediate_height).saturating_mul(17))
        .saturating_add(pixels(final_width, final_height).saturating_mul(5))
}

fn validate_removed_resize_memory(
    source_width: u32,
    source_height: u32,
    resize: &ResizeStage,
    has_rgb_resample_alpha: bool,
) -> Result<(), PipelineError> {
    let (intermediate_width, intermediate_height) =
        intermediate_resize_dimensions(source_width, source_height, resize);
    let (final_width, final_height) = final_resize_dimensions(source_width, source_height, resize);
    let source_pixels = u64::from(source_width).saturating_mul(u64::from(source_height));
    let final_pixels = u64::from(final_width).saturating_mul(u64::from(final_height));

    // The removal alpha remains live while the RGBA image is resized. During
    // the second alpha resize, the source RGBA/alpha, first resized alpha, and
    // resized RGBA also remain live. Budget the larger aggregate phase rather
    // than allowing each component to consume the entire limit independently.
    let rgba_phase = estimated_resize_working_bytes(
        source_width,
        source_height,
        intermediate_width,
        intermediate_height,
        final_width,
        final_height,
    )
    .saturating_add(source_pixels)
    .saturating_add(if has_rgb_resample_alpha {
        source_pixels
    } else {
        0
    });
    let alpha_phase = estimated_alpha_resize_working_bytes(
        source_width,
        source_height,
        intermediate_width,
        intermediate_height,
        final_width,
        final_height,
    )
    .saturating_add(source_pixels.saturating_mul(5))
    .saturating_add(final_pixels.saturating_mul(5));
    validate_resize_memory(rgba_phase.max(alpha_phase))
}

fn validate_resize_memory(estimated_bytes: u64) -> Result<(), PipelineError> {
    if estimated_bytes > MAX_RESIZE_WORKING_BYTES {
        Err(PipelineError::ResizeMemoryLimit {
            estimated_bytes,
            limit_bytes: MAX_RESIZE_WORKING_BYTES,
        })
    } else {
        Ok(())
    }
}

fn srgb_to_linear(value: u8) -> f32 {
    let value = f32::from(value) / 255.0;
    if value <= 0.040_45 {
        value / 12.92
    } else {
        ((value + 0.055) / 1.055).powf(2.4)
    }
}

fn linear_to_srgb(value: f32) -> u8 {
    let value = value.clamp(0.0, 1.0);
    let encoded = if value <= 0.003_130_8 {
        value * 12.92
    } else {
        1.055 * value.powf(1.0 / 2.4) - 0.055
    };
    (encoded * 255.0).round().clamp(0.0, 255.0) as u8
}

fn fit_dimensions(
    source_width: u32,
    source_height: u32,
    target_width: u32,
    target_height: u32,
) -> (u32, u32) {
    if u64::from(target_width) * u64::from(source_height)
        <= u64::from(target_height) * u64::from(source_width)
    {
        (
            target_width,
            rounded_ratio(source_height, target_width, source_width),
        )
    } else {
        (
            rounded_ratio(source_width, target_height, source_height),
            target_height,
        )
    }
}

fn fill_dimensions(
    source_width: u32,
    source_height: u32,
    target_width: u32,
    target_height: u32,
) -> (u32, u32) {
    if u64::from(target_width) * u64::from(source_height)
        >= u64::from(target_height) * u64::from(source_width)
    {
        (
            target_width,
            ceiling_ratio(source_height, target_width, source_width),
        )
    } else {
        (
            ceiling_ratio(source_width, target_height, source_height),
            target_height,
        )
    }
}

fn rounded_ratio(value: u32, multiplier: u32, divisor: u32) -> u32 {
    ((u64::from(value) * u64::from(multiplier) + u64::from(divisor) / 2) / u64::from(divisor))
        .max(1) as u32
}

fn ceiling_ratio(value: u32, multiplier: u32, divisor: u32) -> u32 {
    (u64::from(value) * u64::from(multiplier))
        .div_ceil(u64::from(divisor))
        .max(1) as u32
}

#[cfg(test)]
mod tests {
    use super::*;
    use bg_core::{
        CompositeImageStage, CompositeStage, EncodeStage, JobStage, JobState, MetadataPolicy,
        OutputLocation, OutputNaming, PngCompression,
    };
    use image::{GenericImageView, Rgba};
    use tempfile::tempdir;
    use uuid::Uuid;

    fn conversion_pipeline(directory: &Path) -> ImagePipeline {
        let mut pipeline = ImagePipeline::default();
        pipeline.operations.background_removal = None;
        pipeline.encode = EncodeStage::Png {
            compression: PngCompression::Balanced,
            metadata: MetadataPolicy::Strip,
        };
        pipeline.persistence.location = OutputLocation::Directory {
            path: directory.to_path_buf(),
        };
        pipeline.persistence.naming = OutputNaming::SourceStemWithSuffix {
            suffix: "_converted".to_owned(),
        };
        pipeline
    }

    #[test]
    fn composite_uses_linear_light_and_makes_alpha_explicitly_opaque() {
        let foreground = RgbaImage::from_pixel(1, 1, Rgba([255, 0, 0, 128]));
        let result = apply_composite(
            &foreground,
            None,
            &CompositeStage::Solid {
                color: RgbColor {
                    red: 0,
                    green: 0,
                    blue: 255,
                },
            },
        )
        .expect("solid composite");
        let pixel = result.get_pixel(0, 0).0;
        assert_eq!(pixel[3], 255);
        assert!((187..=188).contains(&pixel[0]), "red={}", pixel[0]);
        assert_eq!(pixel[1], 0);
        assert!((187..=188).contains(&pixel[2]), "blue={}", pixel[2]);
    }

    #[test]
    fn blurred_source_is_linear_opaque_and_uses_the_oriented_source() {
        let foreground = RgbaImage::from_pixel(3, 2, Rgba([255, 255, 255, 0]));
        let source = RgbaImage::from_pixel(3, 2, Rgba([12, 34, 56, 255]));
        let result = apply_composite(
            &foreground,
            Some(&source),
            &CompositeStage::BlurredSource { radius: 8 },
        )
        .expect("blurred source composite");
        for pixel in result.pixels() {
            assert_eq!(pixel.0, [12, 34, 56, 255]);
        }
    }

    #[test]
    fn custom_background_is_oriented_scaled_and_protected_from_output_overwrite() {
        let directory = tempdir().expect("temp directory");
        let input = directory.path().join("subject.png");
        let background = directory.path().join("subject_no_bg.png");
        RgbaImage::from_pixel(2, 1, Rgba([255, 0, 0, 0]))
            .save(&input)
            .expect("subject input");
        let backdrop = RgbaImage::from_pixel(1, 2, Rgba([0, 255, 0, 255]));
        backdrop.save(&background).expect("background input");
        let request = ProcessRequest {
            id: Uuid::new_v4(),
            input_path: input,
        };
        let mut pipeline = conversion_pipeline(directory.path());
        pipeline.operations.composite = Some(CompositeStage::Image(CompositeImageStage {
            path: background.clone(),
            fit: CompositeImageFit::Cover,
        }));
        pipeline.persistence.naming = OutputNaming::SourceStemTemplate {
            prefix: "".to_owned(),
            suffix: "".to_owned(),
            sequence: Some(bg_core::OutputSequence {
                start: 1,
                padding: 1,
            }),
        };
        pipeline.persistence.collision = bg_core::CollisionPolicy::ReplaceExistingOutput;
        let planned =
            plan_batch_outputs(std::slice::from_ref(&request), &pipeline).expect("plan output");
        let output = execute_image_pipeline_to(&request, &pipeline, &planned[0], None, |_| {})
            .expect("custom background output");
        let saved = image::open(output.path).expect("saved output").to_rgba8();
        assert_eq!(saved.dimensions(), (2, 1));
        assert_eq!(saved.get_pixel(0, 0).0, [0, 255, 0, 255]);
        assert_eq!(saved.get_pixel(1, 0).0, [0, 255, 0, 255]);

        pipeline.persistence.naming = OutputNaming::SourceStemWithSuffix {
            suffix: "_no_bg".to_owned(),
        };
        let error = plan_batch_outputs(std::slice::from_ref(&request), &pipeline)
            .expect_err("the custom input must be protected from replacement");
        assert!(matches!(
            error,
            PipelineError::OutputAliasesBatchInput { .. }
        ));
    }

    fn request(id: u128, input_path: PathBuf) -> ProcessRequest {
        ProcessRequest {
            id: Uuid::from_u128(id),
            input_path,
        }
    }

    fn create_planning_input(path: &Path) {
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, b"planner only").unwrap();
    }

    #[test]
    fn batch_planner_reserves_existing_and_earlier_output_names_in_order() {
        let directory = tempdir().unwrap();
        let first = directory.path().join("first/photo.png");
        let second = directory.path().join("second/photo.png");
        create_planning_input(&first);
        create_planning_input(&second);
        let output_directory = directory.path().join("out");
        std::fs::create_dir_all(&output_directory).unwrap();
        std::fs::write(output_directory.join("photo_converted.png"), b"existing").unwrap();
        let pipeline = conversion_pipeline(&output_directory);
        let requests = [request(1, first), request(2, second)];

        let planned = plan_batch_outputs(&requests, &pipeline).unwrap();

        assert_eq!(planned.len(), 2);
        assert_eq!(
            planned[0].output_path.file_name().unwrap(),
            "photo_converted_1.png"
        );
        assert_eq!(
            planned[1].output_path.file_name().unwrap(),
            "photo_converted_2.png"
        );
        assert_eq!(planned[0].disposition, PlannedOutputDisposition::Renamed);
        assert_eq!(planned[1].disposition, PlannedOutputDisposition::Renamed);
    }

    #[test]
    fn batch_planner_marks_the_preferred_name_available_then_reserves_numbering() {
        let directory = tempdir().unwrap();
        let first = directory.path().join("first/photo.png");
        let second = directory.path().join("second/photo.png");
        create_planning_input(&first);
        create_planning_input(&second);
        let output_directory = directory.path().join("out");
        let pipeline = conversion_pipeline(&output_directory);
        let requests = [request(1, first), request(2, second)];

        let planned = plan_batch_outputs(&requests, &pipeline).unwrap();

        assert_eq!(
            planned[0].output_path.file_name().unwrap(),
            "photo_converted.png"
        );
        assert_eq!(planned[0].disposition, PlannedOutputDisposition::Available);
        assert_eq!(
            planned[1].output_path.file_name().unwrap(),
            "photo_converted_1.png"
        );
        assert_eq!(planned[1].disposition, PlannedOutputDisposition::Renamed);
        let serialized = serde_json::to_value(&planned[1]).unwrap();
        assert_eq!(serialized["disposition"], "renamed");
        assert!(serialized.get("requestId").is_some());
        assert!(serialized.get("inputPath").is_some());
        assert!(serialized.get("outputPath").is_some());
        assert_eq!(serialized.as_object().unwrap().len(), 4);
    }

    #[test]
    fn replace_policy_rejects_duplicate_batch_destinations() {
        let directory = tempdir().unwrap();
        let first = directory.path().join("first/photo.png");
        let second = directory.path().join("second/photo.png");
        create_planning_input(&first);
        create_planning_input(&second);
        let mut pipeline = conversion_pipeline(&directory.path().join("out"));
        pipeline.persistence.collision = bg_core::CollisionPolicy::ReplaceExistingOutput;
        let requests = [request(1, first), request(2, second)];

        let error = plan_batch_outputs(&requests, &pipeline).unwrap_err();

        assert!(matches!(
            error,
            PipelineError::DuplicateBatchDestination(path)
                if path.file_name().unwrap() == "photo_converted.png"
        ));
    }

    #[test]
    fn batch_planner_rejects_duplicate_request_ids() {
        let directory = tempdir().unwrap();
        let first = directory.path().join("first.png");
        let second = directory.path().join("second.png");
        create_planning_input(&first);
        create_planning_input(&second);
        let pipeline = conversion_pipeline(&directory.path().join("out"));
        let requests = [request(7, first), request(7, second)];

        let error = plan_batch_outputs(&requests, &pipeline).unwrap_err();

        assert!(matches!(
            error,
            PipelineError::DuplicateRequestId(id) if id == Uuid::from_u128(7)
        ));
    }

    #[test]
    fn every_batch_input_is_protected_during_rename_and_replace_planning() {
        let directory = tempdir().unwrap();
        let first = directory.path().join("photo.png");
        let second = directory.path().join("photo_converted.png");
        create_planning_input(&first);
        create_planning_input(&second);
        let requests = [request(1, first), request(2, second.clone())];
        let rename = conversion_pipeline(directory.path());

        let planned = plan_batch_outputs(&requests, &rename).unwrap();

        assert_eq!(
            planned[0].output_path.file_name().unwrap(),
            "photo_converted_1.png"
        );
        let mut replace = rename;
        replace.persistence.collision = bg_core::CollisionPolicy::ReplaceExistingOutput;
        let error = plan_batch_outputs(&requests, &replace).unwrap_err();
        assert!(matches!(
            error,
            PipelineError::OutputAliasesBatchInput { input, .. } if input == second
        ));
    }

    #[test]
    fn execution_uses_the_exact_reserved_path_even_when_items_run_out_of_order() {
        let directory = tempdir().unwrap();
        let first = directory.path().join("first/photo.png");
        let second = directory.path().join("second/photo.png");
        std::fs::create_dir_all(first.parent().unwrap()).unwrap();
        std::fs::create_dir_all(second.parent().unwrap()).unwrap();
        RgbaImage::from_pixel(3, 2, Rgba([1, 2, 3, 255]))
            .save(&first)
            .unwrap();
        RgbaImage::from_pixel(3, 2, Rgba([4, 5, 6, 255]))
            .save(&second)
            .unwrap();
        let output_directory = directory.path().join("out");
        let pipeline = conversion_pipeline(&output_directory);
        let requests = [request(1, first), request(2, second)];
        let planned = plan_batch_outputs(&requests, &pipeline).unwrap();

        let second_output =
            execute_image_pipeline_to(&requests[1], &pipeline, &planned[1], None, |_| {}).unwrap();
        let first_output =
            execute_image_pipeline_to(&requests[0], &pipeline, &planned[0], None, |_| {}).unwrap();

        assert_eq!(
            second_output.path.file_name().unwrap(),
            "photo_converted_1.png"
        );
        assert_eq!(
            first_output.path.file_name().unwrap(),
            "photo_converted.png"
        );
        assert!(second_output.path.exists());
        assert!(first_output.path.exists());
    }

    #[cfg(unix)]
    #[test]
    fn symlinked_output_directory_cannot_alias_another_batch_input() {
        use std::os::unix::fs::symlink;

        let directory = tempdir().unwrap();
        let real = directory.path().join("real");
        std::fs::create_dir_all(&real).unwrap();
        let first = real.join("photo.png");
        let protected = real.join("photo_converted.png");
        create_planning_input(&first);
        create_planning_input(&protected);
        let alias = directory.path().join("alias");
        symlink(&real, &alias).unwrap();
        let requests = [request(1, first), request(2, protected.clone())];
        let mut pipeline = conversion_pipeline(&alias);
        pipeline.persistence.collision = bg_core::CollisionPolicy::ReplaceExistingOutput;

        let error = plan_batch_outputs(&requests, &pipeline).unwrap_err();

        assert!(matches!(
            error,
            PipelineError::OutputAliasesBatchInput { input, .. } if input == protected
        ));
    }

    #[cfg(unix)]
    #[test]
    fn parent_traversal_after_a_symlink_is_rejected_before_output_planning() {
        use std::os::unix::fs::symlink;

        let directory = tempdir().unwrap();
        let base = directory.path().join("base");
        let actual = directory.path().join("actual");
        let child = actual.join("child");
        let protected_directory = actual.join("protected");
        std::fs::create_dir_all(&base).unwrap();
        std::fs::create_dir_all(&child).unwrap();
        std::fs::create_dir_all(&protected_directory).unwrap();
        symlink(&child, base.join("link")).unwrap();

        let source = base.join("photo.png");
        let protected = protected_directory.join("photo_converted.png");
        create_planning_input(&source);
        create_planning_input(&protected);
        let protected_before = std::fs::read(&protected).unwrap();

        // Filesystem traversal would resolve `link/../protected` to
        // `actual/protected`, not to lexical `base/protected`. Reject the
        // ambiguous directory at the typed boundary rather than trying to
        // normalize it before symlink resolution.
        let mut pipeline = conversion_pipeline(&base.join("link/../protected"));
        pipeline.persistence.collision = bg_core::CollisionPolicy::ReplaceExistingOutput;
        let requests = [request(1, source), request(2, protected.clone())];

        let error = plan_batch_outputs(&requests, &pipeline)
            .expect_err("parent traversal must fail before output planning");

        assert!(matches!(
            error,
            PipelineError::Validation(bg_core::CoreError::InvalidOutputDirectoryTraversal)
        ));
        assert_eq!(std::fs::read(protected).unwrap(), protected_before);
    }

    #[cfg(unix)]
    #[test]
    fn execution_rechecks_a_preplanned_destination_before_overwrite() {
        use std::os::unix::fs::symlink;

        let directory = tempdir().unwrap();
        let first = directory.path().join("first.png");
        let protected = directory.path().join("protected.png");
        RgbaImage::from_pixel(2, 2, Rgba([1, 2, 3, 255]))
            .save(&first)
            .unwrap();
        RgbaImage::from_pixel(2, 2, Rgba([9, 8, 7, 255]))
            .save(&protected)
            .unwrap();
        let output_directory = directory.path().join("out");
        let mut pipeline = conversion_pipeline(&output_directory);
        pipeline.persistence.collision = bg_core::CollisionPolicy::ReplaceExistingOutput;
        let requests = [request(1, first), request(2, protected.clone())];
        let planned = plan_batch_outputs(&requests, &pipeline).unwrap();
        std::fs::create_dir_all(&output_directory).unwrap();
        symlink(&protected, &planned[0].output_path).unwrap();
        let protected_before = std::fs::read(&protected).unwrap();

        let error = execute_image_pipeline_to(&requests[0], &pipeline, &planned[0], None, |_| {})
            .unwrap_err();

        assert!(matches!(
            error,
            PipelineError::OutputAliasesBatchInput { input, .. } if input == protected
        ));
        assert_eq!(std::fs::read(protected).unwrap(), protected_before);
    }

    #[test]
    fn conversion_only_pipeline_decodes_and_persists_without_an_engine() {
        let directory = tempdir().unwrap();
        let input = directory.path().join("source.png");
        let source = RgbaImage::from_pixel(9, 7, Rgba([10, 20, 30, 123]));
        source.save(&input).unwrap();
        let output_directory = directory.path().join("out");
        let pipeline = conversion_pipeline(&output_directory);
        let request = ProcessRequest {
            id: Uuid::nil(),
            input_path: input,
        };
        let mut progress = Vec::new();
        let output = execute_image_pipeline(&request, &pipeline, None, |event| {
            progress.push(event);
        })
        .unwrap();

        assert_eq!(output.path.file_name().unwrap(), "source_converted.png");
        assert_eq!(image::open(output.path).unwrap().to_rgba8(), source);
        assert_eq!(output.width, 9);
        assert_eq!(output.height, 7);
        assert!(output.output_bytes > 0);
        assert_eq!(
            progress
                .iter()
                .map(|event| (event.state, event.stage))
                .collect::<Vec<_>>(),
            vec![
                (JobState::Loading, JobStage::Decoding),
                (JobState::Saving, JobStage::Encoding),
                (JobState::Saving, JobStage::Persisting),
            ]
        );
        assert!(
            progress
                .windows(2)
                .all(|pair| pair[0].elapsed_ms <= pair[1].elapsed_ms)
        );
        assert!(output.elapsed_ms >= progress.last().unwrap().elapsed_ms);
    }

    #[test]
    fn cancellation_prevents_decode_and_atomic_output_creation() {
        let directory = tempdir().unwrap();
        let input = directory.path().join("source.png");
        RgbaImage::from_pixel(9, 7, Rgba([10, 20, 30, 123]))
            .save(&input)
            .unwrap();
        let output_directory = directory.path().join("out");
        let pipeline = conversion_pipeline(&output_directory);
        let request = ProcessRequest {
            id: Uuid::nil(),
            input_path: input,
        };
        let planned = plan_batch_outputs(std::slice::from_ref(&request), &pipeline).unwrap();
        let cancellation = InferenceCancellation::default();
        cancellation.request_cancel().unwrap();

        let error = execute_image_pipeline_to_with_cancellation(
            &request,
            &pipeline,
            &planned[0],
            None,
            Some(&cancellation),
            |_| {},
        )
        .unwrap_err();

        assert!(matches!(error, PipelineError::Cancelled));
        assert!(!planned[0].output_path.exists());
    }

    #[test]
    fn stop_at_the_encode_boundary_never_publishes_the_synced_output() {
        let directory = tempdir().unwrap();
        let input = directory.path().join("source.png");
        RgbaImage::from_pixel(9, 7, Rgba([10, 20, 30, 123]))
            .save(&input)
            .unwrap();
        let output_directory = directory.path().join("out");
        let pipeline = conversion_pipeline(&output_directory);
        let request = ProcessRequest {
            id: Uuid::nil(),
            input_path: input,
        };
        let planned = plan_batch_outputs(std::slice::from_ref(&request), &pipeline).unwrap();
        let cancellation = InferenceCancellation::default();

        let error = execute_image_pipeline_to_with_cancellation(
            &request,
            &pipeline,
            &planned[0],
            None,
            Some(&cancellation),
            |progress| {
                if progress.stage == JobStage::Encoding {
                    cancellation.request_cancel().unwrap();
                }
            },
        )
        .unwrap_err();

        assert!(matches!(error, PipelineError::Cancelled));
        assert!(!planned[0].output_path.exists());
    }

    #[test]
    fn aspect_policies_have_exact_documented_dimensions() {
        let mut resize = ResizeStage {
            width: 100,
            height: 100,
            aspect_policy: ResizeAspectPolicy::Fit,
        };
        assert_eq!(final_resize_dimensions(200, 100, &resize), (100, 50));
        resize.aspect_policy = ResizeAspectPolicy::Fill;
        assert_eq!(
            intermediate_resize_dimensions(200, 100, &resize),
            (200, 100)
        );
        assert_eq!(final_resize_dimensions(200, 100, &resize), (100, 100));
        resize.aspect_policy = ResizeAspectPolicy::Stretch;
        assert_eq!(final_resize_dimensions(200, 100, &resize), (100, 100));
    }

    #[test]
    fn alpha_is_premultiplied_during_resize_to_prevent_hidden_color_bleed() {
        let mut source = RgbaImage::from_pixel(2, 1, Rgba([255, 0, 0, 255]));
        source.put_pixel(1, 0, Rgba([0, 0, 255, 0]));
        let resized = resize_rgba(
            &source,
            &ResizeStage {
                width: 16,
                height: 8,
                aspect_policy: ResizeAspectPolicy::Stretch,
            },
        )
        .unwrap();
        assert_eq!(resized.dimensions(), (16, 8));
        for pixel in resized.pixels().filter(|pixel| pixel.0[3] > 0) {
            assert!(pixel.0[0] >= pixel.0[2], "hidden blue leaked: {pixel:?}");
        }
    }

    #[test]
    fn fill_resize_center_crops_to_the_requested_box() {
        let source = RgbaImage::from_pixel(20, 10, Rgba([1, 2, 3, 255]));
        let resized = resize_rgba(
            &source,
            &ResizeStage {
                width: 8,
                height: 8,
                aspect_policy: ResizeAspectPolicy::Fill,
            },
        )
        .unwrap();
        assert_eq!(resized.dimensions(), (8, 8));
    }

    #[test]
    fn removal_resize_applies_one_aggregate_memory_budget() {
        let side = 4_430;
        let resize = ResizeStage {
            width: side,
            height: side,
            aspect_policy: ResizeAspectPolicy::Stretch,
        };
        let (intermediate_width, intermediate_height) =
            intermediate_resize_dimensions(side, side, &resize);
        let (final_width, final_height) = final_resize_dimensions(side, side, &resize);
        let rgba_only = estimated_resize_working_bytes(
            side,
            side,
            intermediate_width,
            intermediate_height,
            final_width,
            final_height,
        );
        let alpha_only = estimated_alpha_resize_working_bytes(
            side,
            side,
            intermediate_width,
            intermediate_height,
            final_width,
            final_height,
        );
        assert!(rgba_only <= MAX_RESIZE_WORKING_BYTES);
        assert!(alpha_only <= MAX_RESIZE_WORKING_BYTES);

        let error = validate_removed_resize_memory(side, side, &resize, true)
            .expect_err("the aggregate live buffers must exceed the budget");
        assert!(matches!(
            error,
            PipelineError::ResizeMemoryLimit {
                estimated_bytes,
                limit_bytes: MAX_RESIZE_WORKING_BYTES,
            } if estimated_bytes > MAX_RESIZE_WORKING_BYTES
        ));
    }

    #[test]
    fn removal_strength_cannot_change_resized_rgb_or_exceed_resized_source_alpha() {
        let directory = tempdir().unwrap();
        let input = directory.path().join("graphic.png");
        let mut source = RgbaImage::from_pixel(64, 48, Rgba([245, 245, 245, 210]));
        for y in 14..34 {
            for x in 18..46 {
                source.put_pixel(x, y, Rgba([20, 30, 40, 180]));
            }
        }
        source.save(&input).unwrap();
        let request = ProcessRequest {
            id: Uuid::nil(),
            input_path: input,
        };
        let resize_options = ResizeStage {
            width: 96,
            height: 72,
            aspect_policy: ResizeAspectPolicy::Stretch,
        };
        let source_alpha = GrayImage::from_fn(source.width(), source.height(), |x, y| {
            image::Luma([source.get_pixel(x, y)[3]])
        });
        let resized_source_alpha = resize_alpha(&source_alpha, &resize_options).unwrap();
        let resize = SizeStage::Resize(resize_options);

        let remover = GraphicsBackgroundRemover;
        let mut results = Vec::new();
        for strength in [0, 50, 100] {
            let mut pipeline = conversion_pipeline(&directory.path().join(format!("s{strength}")));
            pipeline.operations.background_removal = Some(bg_core::BackgroundRemovalStage {
                engine_id: bg_core::GRAPHICS_ENGINE_ID.to_owned(),
                strength,
                graphics_background_policy: bg_core::GraphicsBackgroundPolicy::EdgeConnected,
                graphics_matte_mode: bg_core::GraphicsMatteMode::BackgroundUnmixV3,
            });
            pipeline.operations.size = Some(resize.clone());
            let output = execute_image_pipeline(
                &request,
                &pipeline,
                Some((bg_core::GRAPHICS_ENGINE_ID, &remover)),
                |_| {},
            )
            .unwrap();
            results.push(image::open(output.path).unwrap().to_rgba8());
        }

        for pair in results.windows(2) {
            for (left, right) in pair[0].pixels().zip(pair[1].pixels()) {
                assert_eq!(&left.0[..3], &right.0[..3]);
            }
        }
        for result in &results {
            for (pixel, source_alpha) in result.pixels().zip(resized_source_alpha.pixels()) {
                assert!(pixel.0[3] <= source_alpha.0[0]);
                if pixel.0[3] > 0 && pixel.0[3] < source_alpha.0[0] {
                    assert!(
                        pixel.0[..3].iter().all(|channel| *channel <= 80),
                        "resized clean edge retained pale RGB: {pixel:?}"
                    );
                }
            }
        }
    }

    #[test]
    fn clean_graphics_blur_uses_the_untouched_source_even_after_resize() {
        let directory = tempdir().unwrap();
        let input = directory.path().join("antialiased.png");
        let mut source = RgbaImage::from_pixel(32, 24, Rgba([255, 255, 255, 255]));
        for y in 5..19 {
            for x in 8..24 {
                source.put_pixel(x, y, Rgba([0, 0, 0, 255]));
            }
            source.put_pixel(7, y, Rgba([128, 128, 128, 255]));
            source.put_pixel(24, y, Rgba([128, 128, 128, 255]));
        }
        source.save(&input).unwrap();
        let request = ProcessRequest {
            id: Uuid::nil(),
            input_path: input,
        };
        let resize = ResizeStage {
            width: 64,
            height: 48,
            aspect_policy: ResizeAspectPolicy::Stretch,
        };
        let removal = bg_core::BackgroundRemovalStage {
            engine_id: bg_core::GRAPHICS_ENGINE_ID.to_owned(),
            strength: 50,
            graphics_background_policy: bg_core::GraphicsBackgroundPolicy::EdgeConnected,
            graphics_matte_mode: bg_core::GraphicsMatteMode::BackgroundUnmixV3,
        };
        let remover = GraphicsBackgroundRemover;

        let mut foreground_pipeline = conversion_pipeline(&directory.path().join("foreground"));
        foreground_pipeline.operations.background_removal = Some(removal.clone());
        foreground_pipeline.operations.size = Some(SizeStage::Resize(resize.clone()));
        let foreground_output = execute_image_pipeline(
            &request,
            &foreground_pipeline,
            Some((bg_core::GRAPHICS_ENGINE_ID, &remover)),
            |_| {},
        )
        .unwrap();
        let foreground = image::open(foreground_output.path).unwrap().to_rgba8();

        let blur_stage = CompositeStage::BlurredSource { radius: 4 };
        let mut composite_pipeline = conversion_pipeline(&directory.path().join("composite"));
        composite_pipeline.operations.background_removal = Some(removal);
        composite_pipeline.operations.size = Some(SizeStage::Resize(resize.clone()));
        composite_pipeline.operations.composite = Some(blur_stage.clone());
        let composite_output = execute_image_pipeline(
            &request,
            &composite_pipeline,
            Some((bg_core::GRAPHICS_ENGINE_ID, &remover)),
            |_| {},
        )
        .unwrap();
        let actual = image::open(composite_output.path).unwrap().to_rgba8();

        let original_resized = resize_rgba(&opaque_source(&source), &resize).unwrap();
        let expected = apply_composite(&foreground, Some(&original_resized), &blur_stage).unwrap();
        assert_eq!(actual, expected);
    }

    #[test]
    fn source_stem_template_numbers_in_request_order_before_collision_suffixes() {
        let directory = tempdir().unwrap();
        let first = directory.path().join("first/alpha.png");
        let second = directory.path().join("second/beta.png");
        create_planning_input(&first);
        create_planning_input(&second);
        let output_directory = directory.path().join("out");
        std::fs::create_dir_all(&output_directory).unwrap();
        std::fs::write(output_directory.join("pre-alpha-done_008.png"), b"existing").unwrap();
        let mut pipeline = conversion_pipeline(&output_directory);
        pipeline.persistence.naming = OutputNaming::SourceStemTemplate {
            prefix: "pre-".to_owned(),
            suffix: "-done".to_owned(),
            sequence: Some(bg_core::OutputSequence {
                start: 8,
                padding: 3,
            }),
        };

        let planned = plan_batch_outputs(&[request(1, first), request(2, second)], &pipeline)
            .expect("plan numbered template");

        assert_eq!(
            planned[0].output_path.file_name().unwrap(),
            "pre-alpha-done_008_1.png"
        );
        assert_eq!(planned[0].disposition, PlannedOutputDisposition::Renamed);
        assert_eq!(
            planned[1].output_path.file_name().unwrap(),
            "pre-beta-done_009.png"
        );
        assert_eq!(planned[1].disposition, PlannedOutputDisposition::Available);
    }

    #[test]
    fn source_stem_template_sequence_overflow_is_typed() {
        let directory = tempdir().unwrap();
        let first = directory.path().join("first.png");
        let second = directory.path().join("second.png");
        create_planning_input(&first);
        create_planning_input(&second);
        let mut pipeline = conversion_pipeline(&directory.path().join("out"));
        pipeline.persistence.naming = OutputNaming::SourceStemTemplate {
            prefix: String::new(),
            suffix: String::new(),
            sequence: Some(bg_core::OutputSequence {
                start: u32::MAX,
                padding: 1,
            }),
        };

        let error = plan_batch_outputs(&[request(1, first), request(2, second)], &pipeline)
            .expect_err("the second sequence value must overflow");

        assert!(matches!(
            error,
            PipelineError::SequenceOverflow {
                start: u32::MAX,
                request_index: 1
            }
        ));
    }

    #[test]
    fn portable_collision_inventory_matches_ascii_case() {
        let directory = tempdir().unwrap();
        let input = directory.path().join("input/photo.png");
        create_planning_input(&input);
        let output_directory = directory.path().join("out");
        std::fs::create_dir_all(&output_directory).unwrap();
        std::fs::write(output_directory.join("PHOTO_CONVERTED.PNG"), b"existing").unwrap();
        let pipeline = conversion_pipeline(&output_directory);

        let planned = plan_batch_outputs(&[request(1, input)], &pipeline).unwrap();

        assert_eq!(
            planned[0].output_path.file_name().unwrap(),
            "photo_converted_1.png"
        );
        assert_eq!(planned[0].disposition, PlannedOutputDisposition::Renamed);
    }

    #[test]
    fn portable_collision_inventory_matches_composed_and_decomposed_unicode() {
        let directory = tempdir().unwrap();
        let input = directory.path().join("input/caf\u{e9}.png");
        create_planning_input(&input);
        let output_directory = directory.path().join("out");
        std::fs::create_dir_all(&output_directory).unwrap();
        std::fs::write(
            output_directory.join("cafe\u{301}_converted.png"),
            b"existing",
        )
        .unwrap();
        let pipeline = conversion_pipeline(&output_directory);

        let planned = plan_batch_outputs(&[request(1, input)], &pipeline).unwrap();

        assert_eq!(
            planned[0].output_path.file_name().unwrap(),
            "caf\u{e9}_converted_1.png"
        );
        assert_eq!(planned[0].disposition, PlannedOutputDisposition::Renamed);
    }

    #[test]
    fn skip_policy_never_executes_or_claims_an_occupied_output() {
        let directory = tempdir().unwrap();
        let input = directory.path().join("photo.png");
        RgbaImage::from_pixel(2, 2, Rgba([1, 2, 3, 255]))
            .save(&input)
            .unwrap();
        let existing = directory.path().join("photo_converted.png");
        std::fs::write(&existing, b"pre-existing artifact").unwrap();
        let existing_bytes = std::fs::read(&existing).unwrap();
        let mut pipeline = conversion_pipeline(directory.path());
        pipeline.persistence.collision = bg_core::CollisionPolicy::Skip;
        let request = request(1, input);
        let planned = plan_batch_outputs(std::slice::from_ref(&request), &pipeline).unwrap();

        assert_eq!(planned[0].disposition, PlannedOutputDisposition::Skipped);
        assert_eq!(planned[0].output_path, existing);
        assert!(matches!(
            execute_image_pipeline_to(&request, &pipeline, &planned[0], None, |_| {}),
            Err(PipelineError::PlannedOutputSkipped)
        ));
        assert_eq!(std::fs::read(existing).unwrap(), existing_bytes);
    }

    #[test]
    fn skip_policy_reserves_the_first_duplicate_and_skips_the_second() {
        let directory = tempdir().unwrap();
        let first = directory.path().join("first/photo.png");
        let second = directory.path().join("second/photo.png");
        create_planning_input(&first);
        create_planning_input(&second);
        let mut pipeline = conversion_pipeline(&directory.path().join("out"));
        pipeline.persistence.collision = bg_core::CollisionPolicy::Skip;

        let planned = plan_batch_outputs(&[request(1, first), request(2, second)], &pipeline)
            .expect("plan skip duplicates");

        assert_eq!(planned[0].disposition, PlannedOutputDisposition::Available);
        assert_eq!(planned[1].disposition, PlannedOutputDisposition::Skipped);
        assert_eq!(planned[0].output_path, planned[1].output_path);
    }

    #[test]
    fn skip_policy_treats_every_batch_input_as_protected() {
        let directory = tempdir().unwrap();
        let first = directory.path().join("photo.png");
        let protected = directory.path().join("photo_converted.png");
        create_planning_input(&first);
        create_planning_input(&protected);
        let mut pipeline = conversion_pipeline(directory.path());
        pipeline.persistence.collision = bg_core::CollisionPolicy::Skip;

        let planned = plan_batch_outputs(
            &[request(1, first), request(2, protected.clone())],
            &pipeline,
        )
        .expect("plan protected-input skips");

        assert_eq!(planned[0].output_path, protected);
        assert_eq!(planned[0].disposition, PlannedOutputDisposition::Skipped);
    }

    #[test]
    fn concurrent_batch_leases_reserve_distinct_exact_paths_and_release_on_drop() {
        let directory = tempdir().unwrap();
        let first = directory.path().join("first/photo.png");
        let second = directory.path().join("second/photo.png");
        create_planning_input(&first);
        create_planning_input(&second);
        let pipeline = conversion_pipeline(&directory.path().join("out"));
        let registry = OutputReservationRegistry::default();
        let start = Arc::new(std::sync::Barrier::new(3));
        let release = Arc::new(std::sync::Barrier::new(3));
        let (sender, receiver) = std::sync::mpsc::channel();
        let mut workers = Vec::new();

        for input in [first, second] {
            let registry = registry.clone();
            let pipeline = pipeline.clone();
            let start = Arc::clone(&start);
            let release = Arc::clone(&release);
            let sender = sender.clone();
            workers.push(std::thread::spawn(move || {
                start.wait();
                let lease = registry
                    .reserve_batch_outputs(&[request(1, input)], &pipeline)
                    .expect("reserve concurrent batch");
                sender.send(lease.outputs()[0].output_path.clone()).unwrap();
                release.wait();
                drop(lease);
            }));
        }
        drop(sender);
        start.wait();
        let mut names = [receiver.recv().unwrap(), receiver.recv().unwrap()]
            .map(|path| path.file_name().unwrap().to_string_lossy().into_owned());
        names.sort();
        assert_eq!(names, ["photo_converted.png", "photo_converted_1.png"]);
        release.wait();
        for worker in workers {
            worker.join().unwrap();
        }

        let third = directory.path().join("third/photo.png");
        create_planning_input(&third);
        let lease = registry
            .reserve_batch_outputs(&[request(3, third)], &pipeline)
            .expect("released destination can be reserved again");
        assert_eq!(
            lease.outputs()[0].output_path.file_name().unwrap(),
            "photo_converted.png"
        );
    }

    #[test]
    fn active_leases_execute_their_exact_reserved_paths_out_of_order() {
        let directory = tempdir().unwrap();
        let first = directory.path().join("first/photo.png");
        let second = directory.path().join("second/photo.png");
        std::fs::create_dir_all(first.parent().unwrap()).unwrap();
        std::fs::create_dir_all(second.parent().unwrap()).unwrap();
        RgbaImage::from_pixel(3, 2, Rgba([1, 2, 3, 255]))
            .save(&first)
            .unwrap();
        RgbaImage::from_pixel(3, 2, Rgba([4, 5, 6, 255]))
            .save(&second)
            .unwrap();
        let pipeline = conversion_pipeline(&directory.path().join("out"));
        let registry = OutputReservationRegistry::default();
        let first_request = request(1, first);
        let second_request = request(2, second);
        let first_lease = registry
            .reserve_batch_outputs(std::slice::from_ref(&first_request), &pipeline)
            .unwrap();
        let second_lease = registry
            .reserve_batch_outputs(std::slice::from_ref(&second_request), &pipeline)
            .unwrap();

        let second_output = execute_image_pipeline_to(
            &second_request,
            &pipeline,
            &second_lease.outputs()[0],
            None,
            |_| {},
        )
        .unwrap();
        let first_output = execute_image_pipeline_to(
            &first_request,
            &pipeline,
            &first_lease.outputs()[0],
            None,
            |_| {},
        )
        .unwrap();

        assert_eq!(
            second_output.path.file_name().unwrap(),
            "photo_converted_1.png"
        );
        assert_eq!(
            first_output.path.file_name().unwrap(),
            "photo_converted.png"
        );
    }

    #[test]
    fn webp_round_trip_boundary_fails_before_creating_any_output() {
        let directory = tempdir().unwrap();
        let input_directory = directory.path().join("inputs");
        std::fs::create_dir_all(&input_directory).unwrap();
        let accepted_input = input_directory.join("accepted.png");
        let rejected_input = input_directory.join("rejected.png");
        RgbaImage::from_pixel(MAX_WEBP_OUTPUT_SIDE, 1, Rgba([1, 2, 3, 4]))
            .save(&accepted_input)
            .unwrap();
        RgbaImage::from_pixel(MAX_WEBP_OUTPUT_SIDE + 1, 1, Rgba([5, 6, 7, 8]))
            .save(&rejected_input)
            .unwrap();

        let output_directory = directory.path().join("outputs");
        let mut pipeline = conversion_pipeline(&output_directory);
        pipeline.encode = EncodeStage::Webp {
            metadata: MetadataPolicy::Strip,
        };

        let rejected_request = request(2, rejected_input);
        let rejected_path = plan_pipeline_output_path(&rejected_request.input_path, &pipeline)
            .expect("plan rejected WebP name");
        let error = execute_image_pipeline(&rejected_request, &pipeline, None, |_| {})
            .expect_err("WebP must reject a side the pinned decoder cannot round-trip");
        assert!(matches!(
            error,
            PipelineError::FormatDimensionLimit {
                format: "WebP",
                maximum: MAX_WEBP_OUTPUT_SIDE,
                width: 16_384,
                height: 1,
            }
        ));
        assert!(!rejected_path.exists());
        assert!(
            !output_directory.exists(),
            "format rejection must happen before creating a destination or temporary file"
        );

        let accepted_request = request(1, accepted_input);
        let output = execute_image_pipeline(&accepted_request, &pipeline, None, |_| {})
            .expect("WebP must accept its round-trip-safe maximum side");
        assert_eq!((output.width, output.height), (MAX_WEBP_OUTPUT_SIDE, 1));
        assert_eq!(
            image::open(&output.path).unwrap().dimensions(),
            (MAX_WEBP_OUTPUT_SIDE, 1)
        );
        let output_names = std::fs::read_dir(&output_directory)
            .unwrap()
            .map(|entry| entry.unwrap().file_name())
            .collect::<Vec<_>>();
        assert_eq!(output_names, [output.path.file_name().unwrap()]);
    }

    #[test]
    fn oriented_conversion_strips_exif_icc_xmp_and_comments_from_every_output() {
        use image::{ExtendedColorType, ImageEncoder, Rgb, RgbImage, codecs::jpeg::JpegEncoder};

        const EXIF_SENTINEL: &[u8] = b"BG_DESTROYER_EXIF_SENTINEL_20260809";
        const ICC_SENTINEL: &[u8] = b"BG_DESTROYER_ICC_SENTINEL_20260809";
        const XMP_SENTINEL: &[u8] = b"BG_DESTROYER_XMP_SENTINEL_20260809";
        const COMMENT_SENTINEL: &[u8] = b"BG_DESTROYER_COMMENT_SENTINEL_20260809";

        let directory = tempdir().unwrap();
        let input = directory.path().join("metadata-source.jpg");
        let source = RgbImage::from_fn(40, 20, |x, _| {
            if x < 20 {
                Rgb([240, 20, 20])
            } else {
                Rgb([20, 20, 240])
            }
        });
        let mut encoded = Vec::new();
        let mut encoder = JpegEncoder::new_with_quality(&mut encoded, 100);
        encoder
            .set_exif_metadata(exif_orientation_6_with_description(EXIF_SENTINEL))
            .unwrap();
        encoder.set_icc_profile(ICC_SENTINEL.to_vec()).unwrap();
        encoder
            .write_image(
                source.as_raw(),
                source.width(),
                source.height(),
                ExtendedColorType::Rgb8,
            )
            .unwrap();
        let encoded = jpeg_with_segment(
            jpeg_with_segment(encoded, 0xe1, XMP_SENTINEL),
            0xfe,
            COMMENT_SENTINEL,
        );
        for sentinel in [EXIF_SENTINEL, ICC_SENTINEL, XMP_SENTINEL, COMMENT_SENTINEL] {
            assert!(contains_bytes(&encoded, sentinel));
        }
        std::fs::write(&input, encoded).unwrap();

        let oriented = bg_inference::decode_image(&input).expect("decode oriented metadata source");
        assert_eq!(oriented.dimensions(), (20, 40));
        let oriented = oriented.to_rgb8();
        let top = oriented.get_pixel(10, 8).0;
        let bottom = oriented.get_pixel(10, 31).0;
        assert!(top[0] > top[2], "orientation 6 did not put red on top");
        assert!(
            bottom[2] > bottom[0],
            "orientation 6 did not put blue on bottom"
        );

        let encoders = [
            EncodeStage::Png {
                compression: PngCompression::Balanced,
                metadata: MetadataPolicy::Strip,
            },
            EncodeStage::Jpeg {
                quality: 100,
                background: bg_core::RgbColor::default(),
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

        for (index, encode) in encoders.into_iter().enumerate() {
            let output_directory = directory.path().join(format!("output-{index}"));
            let mut pipeline = conversion_pipeline(&output_directory);
            pipeline.encode = encode.clone();
            let output = execute_image_pipeline(
                &request(index as u128 + 1, input.clone()),
                &pipeline,
                None,
                |_| {},
            )
            .unwrap_or_else(|error| panic!("{} conversion failed: {error}", encode.display_name()));

            assert_eq!((output.width, output.height), (20, 40), "{encode:?}");
            let bytes = std::fs::read(&output.path).unwrap();
            for sentinel in [EXIF_SENTINEL, ICC_SENTINEL, XMP_SENTINEL, COMMENT_SENTINEL] {
                assert!(
                    !contains_bytes(&bytes, sentinel),
                    "{} retained source metadata",
                    encode.display_name()
                );
            }

            // Decoding through the production orientation path again must not
            // rotate the already-oriented pixels a second time.
            let decoded = bg_inference::decode_image(&output.path)
                .unwrap_or_else(|error| {
                    panic!("{} output failed to decode: {error}", encode.display_name())
                })
                .to_rgb8();
            assert_eq!(decoded.dimensions(), (20, 40), "{encode:?}");
            let top = decoded.get_pixel(10, 8).0;
            let bottom = decoded.get_pixel(10, 31).0;
            assert!(top[0] > top[2], "{} top pixel", encode.display_name());
            assert!(
                bottom[2] > bottom[0],
                "{} bottom pixel",
                encode.display_name()
            );
        }
    }

    fn exif_orientation_6_with_description(description: &[u8]) -> Vec<u8> {
        let description_count = u32::try_from(description.len() + 1).unwrap();
        let description_offset = 8_u32 + 2 + 2 * 12 + 4;
        let mut exif = Vec::new();
        exif.extend_from_slice(b"II");
        exif.extend_from_slice(&42_u16.to_le_bytes());
        exif.extend_from_slice(&8_u32.to_le_bytes());
        exif.extend_from_slice(&2_u16.to_le_bytes());

        // Orientation: SHORT, one value, rotate 90 degrees clockwise.
        exif.extend_from_slice(&0x0112_u16.to_le_bytes());
        exif.extend_from_slice(&3_u16.to_le_bytes());
        exif.extend_from_slice(&1_u32.to_le_bytes());
        exif.extend_from_slice(&6_u16.to_le_bytes());
        exif.extend_from_slice(&0_u16.to_le_bytes());

        // ImageDescription: a real offset-backed EXIF value and strip sentinel.
        exif.extend_from_slice(&0x010e_u16.to_le_bytes());
        exif.extend_from_slice(&2_u16.to_le_bytes());
        exif.extend_from_slice(&description_count.to_le_bytes());
        exif.extend_from_slice(&description_offset.to_le_bytes());
        exif.extend_from_slice(&0_u32.to_le_bytes());
        exif.extend_from_slice(description);
        exif.push(0);
        exif
    }

    fn jpeg_with_segment(encoded: Vec<u8>, marker: u8, payload: &[u8]) -> Vec<u8> {
        assert!(encoded.starts_with(&[0xff, 0xd8]));
        let segment_length = u16::try_from(payload.len() + 2).unwrap();
        let mut output = Vec::with_capacity(encoded.len() + payload.len() + 4);
        output.extend_from_slice(&encoded[..2]);
        output.extend_from_slice(&[0xff, marker]);
        output.extend_from_slice(&segment_length.to_be_bytes());
        output.extend_from_slice(payload);
        output.extend_from_slice(&encoded[2..]);
        output
    }

    fn contains_bytes(haystack: &[u8], needle: &[u8]) -> bool {
        haystack
            .windows(needle.len())
            .any(|window| window == needle)
    }
}
