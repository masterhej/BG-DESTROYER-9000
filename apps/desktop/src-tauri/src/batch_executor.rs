//! Ordered batch execution with bounded IO parallelism.

use std::collections::BTreeMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc;
use std::sync::{Arc, Mutex};
use std::thread;

use bg_core::{
    BatchParallelismClass, CompletedOutput, GRAPHICS_ENGINE_ID, ImagePipeline, JobProgress,
    JobState, ProcessRequest,
};
use bg_inference::GraphicsBackgroundRemover;
use bg_inference::InferenceCancellation;
use bg_pipeline::{PipelineOutput, PlannedOutput, PlannedOutputDisposition};
use tauri::{AppHandle, Emitter};

use crate::history::{HistoryEngineSnapshot, HistoryFileResult, HistoryOutput};
use crate::image_work::ImageWorkCoordinator;
use crate::watch::WatchService;
use crate::{
    BatchRemover, BatchSummary, JOB_PROGRESS_EVENT, ProcessOneError, finalize_batch_history,
    process_one,
};

pub fn batch_parallelism_class(pipeline: &ImagePipeline) -> BatchParallelismClass {
    match pipeline.operations.background_removal.as_ref() {
        None => BatchParallelismClass::ConversionOnly,
        Some(removal) if removal.engine_id == GRAPHICS_ENGINE_ID => {
            BatchParallelismClass::IoBoundRemoval
        }
        Some(_) => BatchParallelismClass::InferenceBound,
    }
}

pub struct BatchRunContext<'a> {
    pub app: &'a AppHandle,
    pub pipeline: &'a ImagePipeline,
    pub requests: &'a [ProcessRequest],
    pub planned_outputs: &'a [PlannedOutput],
    pub image_work: Arc<ImageWorkCoordinator>,
    pub cancellation: Arc<InferenceCancellation>,
    pub pause_requested: Arc<AtomicBool>,
    pub prepared_removal: Option<(&'a str, &'a BatchRemover)>,
    pub watch_service: Option<&'a Arc<WatchService>>,
    pub record_history: bool,
    pub history_directory: Option<&'a std::path::Path>,
    pub history_run_id: Option<uuid::Uuid>,
    pub history_started_at: u64,
    pub history_engine: Option<HistoryEngineSnapshot>,
    pub io_concurrency: usize,
}

pub fn run_batch(ctx: BatchRunContext<'_>) -> Result<BatchSummary, String> {
    if ctx.io_concurrency <= 1 {
        run_batch_sequential(ctx)
    } else {
        run_batch_parallel_io(ctx)
    }
}

fn run_batch_sequential(ctx: BatchRunContext<'_>) -> Result<BatchSummary, String> {
    let mut summary = empty_summary();
    let mut history_results = ctx.record_history.then(Vec::new);
    for (index, (request, planned)) in ctx
        .requests
        .iter()
        .zip(ctx.planned_outputs.iter())
        .enumerate()
    {
        if handle_pre_item_cancel(&ctx, index, &mut summary, &mut history_results)? {
            break;
        }
        if handle_pre_item_pause(&ctx, &mut summary) {
            break;
        }
        if planned.disposition == PlannedOutputDisposition::Skipped {
            record_skipped(&ctx, request, &mut summary, &mut history_results);
            continue;
        }
        dispatch_item(
            &ctx,
            request,
            planned,
            &mut summary,
            &mut history_results,
            index,
        )?;
    }
    finalize(&ctx, &mut summary, history_results);
    Ok(summary)
}

fn run_batch_parallel_io(ctx: BatchRunContext<'_>) -> Result<BatchSummary, String> {
    let mut summary = empty_summary();
    let mut history_results = ctx.record_history.then(Vec::new);
    let mut work_items = Vec::new();
    for (index, (request, planned)) in ctx
        .requests
        .iter()
        .zip(ctx.planned_outputs.iter())
        .enumerate()
    {
        if handle_pre_item_cancel(&ctx, index, &mut summary, &mut history_results)? {
            finalize(&ctx, &mut summary, history_results);
            return Ok(summary);
        }
        if handle_pre_item_pause(&ctx, &mut summary) {
            finalize(&ctx, &mut summary, history_results);
            return Ok(summary);
        }
        if planned.disposition == PlannedOutputDisposition::Skipped {
            record_skipped(&ctx, request, &mut summary, &mut history_results);
            continue;
        }
        work_items.push((index, request.clone(), planned.clone()));
    }
    if work_items.is_empty() {
        finalize(&ctx, &mut summary, history_results);
        return Ok(summary);
    }
    let queue = Arc::new(Mutex::new(work_items));
    let (tx, rx) = mpsc::channel::<(usize, ParallelItemOutcome)>();
    let parallel_engine_id = ctx
        .pipeline
        .operations
        .background_removal
        .as_ref()
        .map(|removal| removal.engine_id.clone());
    let workers = (0..ctx.io_concurrency)
        .map(|_| {
            let queue = Arc::clone(&queue);
            let tx = tx.clone();
            let app = ctx.app.clone();
            let pipeline = ctx.pipeline.clone();
            let image_work = Arc::clone(&ctx.image_work);
            let cancellation = Arc::clone(&ctx.cancellation);
            let pause_requested = Arc::clone(&ctx.pause_requested);
            let parallel_engine_id = parallel_engine_id.clone();
            thread::spawn(move || {
                loop {
                    if pause_requested.load(Ordering::Acquire) {
                        break;
                    }
                    let next = {
                        let mut guard = queue
                            .lock()
                            .expect("batch work queue lock should not be poisoned");
                        guard.pop()
                    };
                    let Some((index, request, planned)) = next else {
                        break;
                    };
                    let local_remover = parallel_engine_id.as_deref().map(|engine_id| {
                        if engine_id == GRAPHICS_ENGINE_ID {
                            BatchRemover::Graphics(GraphicsBackgroundRemover)
                        } else {
                            panic!("parallel batch worker received an inference-bound engine");
                        }
                    });
                    let prepared = parallel_engine_id.as_deref().zip(local_remover.as_ref());
                    let outcome = match process_one(
                        &app,
                        prepared,
                        &request,
                        &pipeline,
                        &planned,
                        image_work.as_ref(),
                        cancellation.as_ref(),
                    ) {
                        Ok(Some(output)) => ParallelItemOutcome::Completed(output),
                        Ok(None) => ParallelItemOutcome::GateCancelled,
                        Err(ProcessOneError::Pipeline(bg_pipeline::PipelineError::Cancelled)) => {
                            ParallelItemOutcome::Cancelled
                        }
                        Err(error) => ParallelItemOutcome::Failed(error.to_string()),
                    };
                    let _ = tx.send((index, outcome));
                }
            })
        })
        .collect::<Vec<_>>();
    drop(tx);
    let mut pending = workers.len();
    let mut buffer = BTreeMap::<usize, ParallelItemOutcome>::new();
    let mut next_emit = 0usize;
    while pending > 0 {
        let (index, outcome) = rx
            .recv()
            .map_err(|_| "batch worker exited before reporting its result".to_owned())?;
        pending -= 1;
        buffer.insert(index, outcome);
        while let Some(outcome) = buffer.remove(&next_emit) {
            if ctx.planned_outputs[next_emit].disposition == PlannedOutputDisposition::Skipped {
                next_emit += 1;
                continue;
            }
            let request = &ctx.requests[next_emit];
            match outcome {
                ParallelItemOutcome::Completed(output) => {
                    record_completed(&ctx, request, output, &mut summary, &mut history_results);
                }
                ParallelItemOutcome::GateCancelled => {
                    cancel_remaining(&ctx, next_emit, &mut summary, &mut history_results);
                    pending = 0;
                    buffer.clear();
                    break;
                }
                ParallelItemOutcome::Cancelled => {
                    record_cancelled(&ctx, request, &mut summary, &mut history_results);
                    cancel_remaining(&ctx, next_emit + 1, &mut summary, &mut history_results);
                    pending = 0;
                    buffer.clear();
                    break;
                }
                ParallelItemOutcome::Failed(message) => {
                    record_failed(&ctx, request, message, &mut summary, &mut history_results);
                }
            }
            next_emit += 1;
        }
    }
    for worker in workers {
        let _ = worker.join();
    }
    if ctx.pause_requested.load(Ordering::Acquire)
        && queue.lock().map(|guard| !guard.is_empty()).unwrap_or(false)
    {
        summary.paused = true;
    }
    finalize(&ctx, &mut summary, history_results);
    Ok(summary)
}

fn dispatch_item(
    ctx: &BatchRunContext<'_>,
    request: &ProcessRequest,
    planned: &PlannedOutput,
    summary: &mut BatchSummary,
    history_results: &mut Option<Vec<HistoryFileResult>>,
    index: usize,
) -> Result<(), String> {
    match process_one(
        ctx.app,
        ctx.prepared_removal,
        request,
        ctx.pipeline,
        planned,
        ctx.image_work.as_ref(),
        ctx.cancellation.as_ref(),
    ) {
        Ok(Some(output)) => {
            record_completed(ctx, request, output, summary, history_results);
            Ok(())
        }
        Ok(None) => {
            cancel_remaining(ctx, index, summary, history_results);
            Ok(())
        }
        Err(ProcessOneError::Pipeline(bg_pipeline::PipelineError::Cancelled)) => {
            record_cancelled(ctx, request, summary, history_results);
            cancel_remaining(ctx, index + 1, summary, history_results);
            Ok(())
        }
        Err(error) => {
            record_failed(ctx, request, error.to_string(), summary, history_results);
            Ok(())
        }
    }
}

enum ParallelItemOutcome {
    Completed(PipelineOutput),
    GateCancelled,
    Cancelled,
    Failed(String),
}

fn empty_summary() -> BatchSummary {
    BatchSummary {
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
    }
}

fn finalize(
    ctx: &BatchRunContext<'_>,
    summary: &mut BatchSummary,
    history_results: Option<Vec<HistoryFileResult>>,
) {
    finalize_batch_history(
        summary,
        ctx.history_directory,
        ctx.history_run_id,
        ctx.history_started_at,
        ctx.history_engine.clone(),
        ctx.pipeline.clone(),
        history_results,
    );
}

fn handle_pre_item_pause(ctx: &BatchRunContext<'_>, summary: &mut BatchSummary) -> bool {
    if ctx.pause_requested.load(Ordering::Acquire) {
        summary.paused = true;
        true
    } else {
        false
    }
}

fn handle_pre_item_cancel(
    ctx: &BatchRunContext<'_>,
    index: usize,
    summary: &mut BatchSummary,
    history_results: &mut Option<Vec<HistoryFileResult>>,
) -> Result<bool, String> {
    if ctx.cancellation.is_cancelled() {
        cancel_remaining(ctx, index, summary, history_results);
        return Ok(true);
    }
    Ok(false)
}

fn record_skipped(
    ctx: &BatchRunContext<'_>,
    request: &ProcessRequest,
    summary: &mut BatchSummary,
    history_results: &mut Option<Vec<HistoryFileResult>>,
) {
    summary.skipped += 1;
    let _ = ctx.app.emit(
        JOB_PROGRESS_EVENT,
        JobProgress::skipped(request.id, ctx.pipeline.clone()),
    );
    if let Some(results) = history_results {
        results.push(HistoryFileResult::terminal(
            request.id,
            request.input_path.clone(),
            JobState::Skipped,
            None,
        ));
    }
}

fn record_completed(
    ctx: &BatchRunContext<'_>,
    request: &ProcessRequest,
    output: PipelineOutput,
    summary: &mut BatchSummary,
    history_results: &mut Option<Vec<HistoryFileResult>>,
) {
    summary.completed += 1;
    summary.completed_input_bytes = summary
        .completed_input_bytes
        .saturating_add(output.input_bytes);
    summary.completed_output_bytes = summary
        .completed_output_bytes
        .saturating_add(output.output_bytes);
    *summary
        .outputs_by_format
        .entry(ctx.pipeline.encode.extension().to_owned())
        .or_default() += 1;
    if let Some(results) = history_results {
        results.push(HistoryFileResult::completed(
            request.id,
            request.input_path.clone(),
            output.input_bytes,
            HistoryOutput {
                path: output.path.clone(),
                size_bytes: output.output_bytes,
                width: output.width,
                height: output.height,
                format: ctx.pipeline.encode.extension().to_owned(),
            },
            output.elapsed_ms,
        ));
    }
    if let Some(service) = ctx.watch_service {
        service.register_recent_output(output.path.clone());
        service.register_recent_output(request.input_path.clone());
    }
    let _ = ctx.app.emit(
        JOB_PROGRESS_EVENT,
        JobProgress::completed(
            request.id,
            CompletedOutput {
                path: output.path,
                size_bytes: output.output_bytes,
                width: output.width,
                height: output.height,
                format: ctx.pipeline.encode.extension().to_owned(),
            },
            ctx.pipeline.clone(),
            output.elapsed_ms,
        ),
    );
}

fn record_cancelled(
    ctx: &BatchRunContext<'_>,
    request: &ProcessRequest,
    summary: &mut BatchSummary,
    history_results: &mut Option<Vec<HistoryFileResult>>,
) {
    summary.cancelled += 1;
    let _ = ctx.app.emit(
        JOB_PROGRESS_EVENT,
        JobProgress::cancelled(request.id, ctx.pipeline.clone()),
    );
    if let Some(results) = history_results {
        results.push(HistoryFileResult::terminal(
            request.id,
            request.input_path.clone(),
            JobState::Cancelled,
            None,
        ));
    }
}

fn record_failed(
    ctx: &BatchRunContext<'_>,
    request: &ProcessRequest,
    message: String,
    summary: &mut BatchSummary,
    history_results: &mut Option<Vec<HistoryFileResult>>,
) {
    summary.failed += 1;
    let _ = ctx.app.emit(
        JOB_PROGRESS_EVENT,
        JobProgress::failed_with_pipeline(request.id, message.clone(), ctx.pipeline.clone()),
    );
    if let Some(results) = history_results {
        results.push(HistoryFileResult::terminal(
            request.id,
            request.input_path.clone(),
            JobState::Failed,
            Some(message),
        ));
    }
}

fn cancel_remaining(
    ctx: &BatchRunContext<'_>,
    from_index: usize,
    summary: &mut BatchSummary,
    history_results: &mut Option<Vec<HistoryFileResult>>,
) {
    for pending in &ctx.requests[from_index..] {
        let event = JobProgress::cancelled(pending.id, ctx.pipeline.clone());
        let _ = ctx.app.emit(JOB_PROGRESS_EVENT, event);
        summary.cancelled += 1;
        if let Some(results) = history_results {
            results.push(HistoryFileResult::terminal(
                pending.id,
                pending.input_path.clone(),
                JobState::Cancelled,
                None,
            ));
        }
    }
}

#[cfg(test)]
mod tests {
    use bg_core::DEFAULT_ENGINE_ID;

    use super::*;

    #[test]
    fn classifies_pipeline_parallelism() {
        let mut pipeline = ImagePipeline::default();
        pipeline.operations.background_removal = None;
        assert_eq!(
            batch_parallelism_class(&pipeline),
            BatchParallelismClass::ConversionOnly
        );
        pipeline.operations.background_removal = Some(bg_core::BackgroundRemovalStage {
            engine_id: GRAPHICS_ENGINE_ID.to_owned(),
            strength: 50,
            graphics_background_policy: bg_core::GraphicsBackgroundPolicy::EdgeConnected,
            graphics_matte_mode: bg_core::GraphicsMatteMode::BackgroundUnmixV3,
        });
        assert_eq!(
            batch_parallelism_class(&pipeline),
            BatchParallelismClass::IoBoundRemoval
        );
        pipeline.operations.background_removal = Some(bg_core::BackgroundRemovalStage {
            engine_id: DEFAULT_ENGINE_ID.to_owned(),
            strength: 50,
            graphics_background_policy: bg_core::GraphicsBackgroundPolicy::EdgeConnected,
            graphics_matte_mode: bg_core::GraphicsMatteMode::BackgroundUnmixV3,
        });
        assert_eq!(
            batch_parallelism_class(&pipeline),
            BatchParallelismClass::InferenceBound
        );
    }
}
