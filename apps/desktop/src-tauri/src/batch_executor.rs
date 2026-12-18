//! Ordered batch execution with bounded IO parallelism.

use std::collections::{BTreeMap, VecDeque};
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
    let can_parallelize = ctx.io_concurrency > 1
        && !matches!(
            batch_parallelism_class(ctx.pipeline),
            BatchParallelismClass::InferenceBound
        );
    if !can_parallelize {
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
    let parallel_engine_id = ctx
        .pipeline
        .operations
        .background_removal
        .as_ref()
        .map(|removal| removal.engine_id.clone());
    let app = ctx.app.clone();
    let pipeline = ctx.pipeline.clone();
    let image_work = Arc::clone(&ctx.image_work);
    let cancellation = Arc::clone(&ctx.cancellation);

    let ordered_outcomes = execute_parallel_fifo(
        ctx.requests,
        ctx.planned_outputs,
        ctx.io_concurrency,
        Arc::clone(&ctx.cancellation),
        Arc::clone(&ctx.pause_requested),
        move |request, planned| {
            let local_remover = match parallel_engine_id.as_deref() {
                None => None,
                Some(engine_id) if engine_id == GRAPHICS_ENGINE_ID => {
                    Some(BatchRemover::Graphics(GraphicsBackgroundRemover))
                }
                Some(engine_id) => {
                    return ParallelItemOutcome::Failed(format!(
                        "parallel IO worker cannot execute inference-bound engine '{engine_id}'"
                    ));
                }
            };
            let prepared = parallel_engine_id.as_deref().zip(local_remover.as_ref());
            match process_one(
                &app,
                prepared,
                request,
                &pipeline,
                planned,
                image_work.as_ref(),
                cancellation.as_ref(),
            ) {
                Ok(Some(output)) => ParallelItemOutcome::Completed(output),
                Ok(None) => ParallelItemOutcome::GateCancelled,
                Err(ProcessOneError::Pipeline(bg_pipeline::PipelineError::Cancelled)) => {
                    ParallelItemOutcome::Cancelled
                }
                Err(error) => ParallelItemOutcome::Failed(error.to_string()),
            }
        },
        |index, outcome| {
            let request = &ctx.requests[index];
            match outcome {
                OrderedItemOutcome::Skipped => {
                    record_skipped(&ctx, request, &mut summary, &mut history_results);
                }
                OrderedItemOutcome::Completed(output) => {
                    record_completed(&ctx, request, output, &mut summary, &mut history_results);
                }
                OrderedItemOutcome::Cancelled => {
                    record_cancelled(&ctx, request, &mut summary, &mut history_results);
                }
                OrderedItemOutcome::Failed(message) => {
                    record_failed(&ctx, request, message, &mut summary, &mut history_results);
                }
            }
        },
    )?;

    if ordered_outcomes.paused {
        summary.paused = true;
    }
    finalize(&ctx, &mut summary, history_results);
    Ok(summary)
}

#[derive(Debug, Eq, PartialEq)]
struct ParallelScheduleStatus {
    paused: bool,
}

enum OrderedItemOutcome {
    Skipped,
    Completed(PipelineOutput),
    Cancelled,
    Failed(String),
}

enum ParallelItemOutcome {
    Completed(PipelineOutput),
    GateCancelled,
    Cancelled,
    Failed(String),
}

/// Runs non-skipped items in FIFO queue order across `io_concurrency` workers
/// while emitting terminal outcomes strictly in request index order.
///
/// Checking pause and cancellation under the same queue mutex guarantees a
/// clean prefix of started items: once pause is observed, no later index is
/// popped, every already-popped item finishes cleanly and emits in order, and
/// every remaining item stays queued (`paused = true`).
fn execute_parallel_fifo<F, Emit>(
    requests: &[ProcessRequest],
    planned_outputs: &[PlannedOutput],
    io_concurrency: usize,
    cancellation: Arc<InferenceCancellation>,
    pause_requested: Arc<AtomicBool>,
    worker_fn: F,
    mut emit: Emit,
) -> Result<ParallelScheduleStatus, String>
where
    F: Fn(&ProcessRequest, &PlannedOutput) -> ParallelItemOutcome + Send + Sync + 'static,
    Emit: FnMut(usize, OrderedItemOutcome),
{
    let worker_fn = Arc::new(worker_fn);
    let total = requests.len().min(planned_outputs.len());
    let mut work_items = VecDeque::new();
    for (index, (request, planned)) in requests
        .iter()
        .zip(planned_outputs.iter())
        .enumerate()
        .take(total)
    {
        if planned.disposition != PlannedOutputDisposition::Skipped {
            work_items.push_back((index, request.clone(), planned.clone()));
        }
    }

    let worker_count = io_concurrency.clamp(1, 4).min(work_items.len());
    let queue = Arc::new(Mutex::new(work_items));
    let (tx, rx) = mpsc::channel::<(usize, ParallelItemOutcome)>();
    let mut workers = Vec::with_capacity(worker_count);
    for _ in 0..worker_count {
        let queue = Arc::clone(&queue);
        let tx = tx.clone();
        let cancellation = Arc::clone(&cancellation);
        let pause_requested = Arc::clone(&pause_requested);
        let worker_fn = Arc::clone(&worker_fn);
        workers.push(thread::spawn(move || {
            loop {
                let next = {
                    let mut guard = queue
                        .lock()
                        .unwrap_or_else(std::sync::PoisonError::into_inner);
                    if cancellation.is_cancelled() || pause_requested.load(Ordering::Acquire) {
                        break;
                    }
                    guard.pop_front()
                };
                let Some((index, request, planned)) = next else {
                    break;
                };
                let outcome = worker_fn(&request, &planned);
                if tx.send((index, outcome)).is_err() {
                    break;
                }
            }
        }));
    }
    drop(tx);

    let mut buffer = BTreeMap::<usize, ParallelItemOutcome>::new();
    let mut next_emit = 0usize;

    let advance_skipped = |next_emit: &mut usize,
                           emit: &mut Emit,
                           cancellation: &InferenceCancellation,
                           pause_requested: &AtomicBool| {
        while *next_emit < total
            && planned_outputs[*next_emit].disposition == PlannedOutputDisposition::Skipped
        {
            if cancellation.is_cancelled() || pause_requested.load(Ordering::Acquire) {
                break;
            }
            emit(*next_emit, OrderedItemOutcome::Skipped);
            *next_emit += 1;
        }
    };

    advance_skipped(&mut next_emit, &mut emit, &cancellation, &pause_requested);

    for (index, outcome) in rx {
        buffer.insert(index, outcome);
        while next_emit < total {
            if planned_outputs[next_emit].disposition == PlannedOutputDisposition::Skipped {
                if cancellation.is_cancelled() || pause_requested.load(Ordering::Acquire) {
                    break;
                }
                emit(next_emit, OrderedItemOutcome::Skipped);
                next_emit += 1;
                continue;
            }
            let Some(outcome) = buffer.remove(&next_emit) else {
                break;
            };
            emit(next_emit, map_parallel_outcome(outcome));
            next_emit += 1;
        }
    }

    for worker in workers {
        let _ = worker.join();
    }

    // All workers have now exited, so `buffer` contains every remaining outcome
    // from items that had already been popped before a stop or pause.
    let mut paused = false;
    while next_emit < total {
        if let Some(outcome) = buffer.remove(&next_emit) {
            emit(next_emit, map_parallel_outcome(outcome));
            next_emit += 1;
            continue;
        }
        if cancellation.is_cancelled() {
            emit(next_emit, OrderedItemOutcome::Cancelled);
            next_emit += 1;
            continue;
        }
        if pause_requested.load(Ordering::Acquire) {
            paused = true;
            break;
        }
        if planned_outputs[next_emit].disposition == PlannedOutputDisposition::Skipped {
            emit(next_emit, OrderedItemOutcome::Skipped);
            next_emit += 1;
            continue;
        }
        return Err(format!(
            "batch worker exited before reporting result for queue item {next_emit}"
        ));
    }

    // Drain any out-of-order completed/failed outcomes that finished while an
    // earlier item was paused/cancelled (for instance if two workers raced
    // around a cancellation boundary), so persisted files are never dropped.
    for (index, outcome) in buffer {
        emit(index, map_parallel_outcome(outcome));
    }

    Ok(ParallelScheduleStatus { paused })
}

fn map_parallel_outcome(outcome: ParallelItemOutcome) -> OrderedItemOutcome {
    match outcome {
        ParallelItemOutcome::Completed(output) => OrderedItemOutcome::Completed(output),
        ParallelItemOutcome::GateCancelled | ParallelItemOutcome::Cancelled => {
            OrderedItemOutcome::Cancelled
        }
        ParallelItemOutcome::Failed(message) => OrderedItemOutcome::Failed(message),
    }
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
    use std::fs;
    use std::path::PathBuf;
    use std::sync::atomic::AtomicUsize;

    use bg_core::{CollisionPolicy, DEFAULT_ENGINE_ID, OutputLocation};
    use bg_pipeline::plan_batch_outputs;
    use tempfile::tempdir;
    use uuid::Uuid;

    use super::*;

    fn fixture_batch(
        count: usize,
        skip_indices: &[usize],
    ) -> (tempfile::TempDir, Vec<ProcessRequest>, Vec<PlannedOutput>) {
        let directory = tempdir().expect("tempdir");
        let output_dir = directory.path().join("out");
        fs::create_dir_all(&output_dir).expect("create output dir");
        let mut requests = Vec::with_capacity(count);
        for index in 0..count {
            let input_path = directory.path().join(format!("item_{index}.png"));
            fs::write(&input_path, b"fixture").expect("write fixture");
            if skip_indices.contains(&index) {
                fs::write(
                    output_dir.join(format!("item_{index}_no_bg.png")),
                    b"exists",
                )
                .expect("write existing output");
            }
            requests.push(ProcessRequest {
                id: Uuid::new_v4(),
                input_path,
            });
        }
        let mut pipeline = ImagePipeline::default();
        pipeline.operations.background_removal = None;
        pipeline.persistence.location = OutputLocation::Directory { path: output_dir };
        pipeline.persistence.collision = CollisionPolicy::Skip;
        let planned = plan_batch_outputs(&requests, &pipeline).expect("plan batch");
        (directory, requests, planned)
    }

    fn fake_output(path: PathBuf) -> PipelineOutput {
        PipelineOutput {
            path,
            input_bytes: 10,
            output_bytes: 8,
            width: 4,
            height: 4,
            elapsed_ms: 5,
        }
    }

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

    #[test]
    fn parallel_fifo_processes_every_item_and_preserves_order_across_skips_and_failures() {
        let (_dir, requests, planned) = fixture_batch(6, &[0, 3]);
        let cancellation = Arc::new(InferenceCancellation::default());
        let pause_requested = Arc::new(AtomicBool::new(false));
        let mut emitted = Vec::new();

        let status = execute_parallel_fifo(
            &requests,
            &planned,
            2,
            cancellation,
            pause_requested,
            |request, planned| {
                if request
                    .input_path
                    .file_name()
                    .and_then(|name| name.to_str())
                    == Some("item_2.png")
                {
                    ParallelItemOutcome::Failed("corrupt fixture".to_owned())
                } else {
                    ParallelItemOutcome::Completed(fake_output(planned.output_path.clone()))
                }
            },
            |index, outcome| {
                let tag = match outcome {
                    OrderedItemOutcome::Skipped => "skipped",
                    OrderedItemOutcome::Completed(_) => "completed",
                    OrderedItemOutcome::Failed(_) => "failed",
                    OrderedItemOutcome::Cancelled => "cancelled",
                };
                emitted.push((index, tag));
            },
        )
        .expect("parallel fifo");

        assert!(!status.paused);
        assert_eq!(
            emitted,
            vec![
                (0, "skipped"),
                (1, "completed"),
                (2, "failed"),
                (3, "skipped"),
                (4, "completed"),
                (5, "completed"),
            ]
        );
    }

    #[test]
    fn parallel_fifo_pauses_cleanly_without_dropping_in_flight_work_or_erroring() {
        let (_dir, requests, planned) = fixture_batch(5, &[]);
        let cancellation = Arc::new(InferenceCancellation::default());
        let pause_requested = Arc::new(AtomicBool::new(false));
        let pause_flag = Arc::clone(&pause_requested);
        let started = Arc::new(AtomicUsize::new(0));
        let started_counter = Arc::clone(&started);
        let mut emitted = Vec::new();

        let status = execute_parallel_fifo(
            &requests,
            &planned,
            2,
            cancellation,
            pause_requested,
            move |_request, planned| {
                if started_counter.fetch_add(1, Ordering::AcqRel) == 0 {
                    pause_flag.store(true, Ordering::Release);
                }
                thread::sleep(std::time::Duration::from_millis(15));
                ParallelItemOutcome::Completed(fake_output(planned.output_path.clone()))
            },
            |index, outcome| {
                if matches!(outcome, OrderedItemOutcome::Completed(_)) {
                    emitted.push(index);
                }
            },
        )
        .expect("pause should succeed cleanly");

        assert!(status.paused);
        assert!(!emitted.is_empty());
        assert!(emitted.len() < requests.len());
        let expected: Vec<usize> = (0..emitted.len()).collect();
        assert_eq!(emitted, expected);
    }

    #[test]
    fn parallel_fifo_cancellation_preserves_completed_and_cancels_unstarted_items() {
        let (_dir, requests, planned) = fixture_batch(5, &[4]);
        let cancellation = Arc::new(InferenceCancellation::default());
        let cancel_flag = Arc::clone(&cancellation);
        let pause_requested = Arc::new(AtomicBool::new(false));
        let mut emitted = Vec::new();

        let status = execute_parallel_fifo(
            &requests,
            &planned,
            2,
            cancellation,
            pause_requested,
            move |request, planned| {
                if request
                    .input_path
                    .file_name()
                    .and_then(|name| name.to_str())
                    == Some("item_0.png")
                {
                    let _ = cancel_flag.request_cancel();
                    ParallelItemOutcome::Completed(fake_output(planned.output_path.clone()))
                } else {
                    thread::sleep(std::time::Duration::from_millis(15));
                    ParallelItemOutcome::Cancelled
                }
            },
            |index, outcome| {
                let tag = match outcome {
                    OrderedItemOutcome::Skipped => "skipped",
                    OrderedItemOutcome::Completed(_) => "completed",
                    OrderedItemOutcome::Failed(_) => "failed",
                    OrderedItemOutcome::Cancelled => "cancelled",
                };
                emitted.push((index, tag));
            },
        )
        .expect("cancellation should succeed");

        assert!(!status.paused);
        assert_eq!(emitted.len(), 5);
        assert_eq!(emitted[0], (0, "completed"));
        assert!(emitted.iter().skip(1).all(|(_, tag)| *tag == "cancelled"));
    }
}
