//! Measures peak RSS and median latency for batch concurrency policy selection.

use std::fs;
use std::path::{Path, PathBuf};
use std::time::Instant;

use bg_core::{
    BatchConcurrencyPolicy, CollisionPolicy, EncodeStage, GRAPHICS_ENGINE_ID,
    GraphicsBackgroundPolicy, GraphicsMatteMode, ImagePipeline, MetadataPolicy, OutputLocation,
    OutputNaming, PngCompression, ProcessRequest,
};
use bg_inference::GraphicsBackgroundRemover;
use bg_pipeline::{BackgroundRemovalProcessor, execute_image_pipeline_to, plan_batch_outputs};
use image::{ImageBuffer, Rgba, RgbaImage};
use serde::Serialize;
use tempfile::tempdir;
use uuid::Uuid;

const WIDTH: u32 = 1920;
const HEIGHT: u32 = 1080;
const ITERATIONS: usize = 3;
const MAX_RSS_BYTES: u64 = 3 * 1024 * 1024 * 1024;

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct BenchmarkReport {
    schema_version: u8,
    policy_id: String,
    defined_host: DefinedHost,
    scenarios: Vec<ScenarioResult>,
    recommended: RecommendedPolicy,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct DefinedHost {
    host_id: String,
    maximum_peak_rss_bytes: u64,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct ScenarioResult {
    id: String,
    peak_rss_bytes: u64,
    median_latency_ms: u64,
    notes: String,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct RecommendedPolicy {
    io_concurrency: usize,
    inference_concurrency: usize,
    inference_bound_parallelism: bool,
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let report = run_benchmarks()?;
    println!("{}", serde_json::to_string_pretty(&report)?);
    Ok(())
}

fn run_benchmarks() -> Result<BenchmarkReport, Box<dyn std::error::Error>> {
    let workspace = repository_root();
    let output_dir = tempdir()?;
    let conversion_input = write_conversion_fixture(output_dir.path())?;
    let graphics_input = write_graphics_fixture(output_dir.path())?;

    let mut scenarios = Vec::new();
    scenarios.push(measure_scenario(
        "conversion-only-1920x1080",
        &conversion_input,
        output_dir.path(),
        None,
    )?);
    scenarios.push(measure_scenario(
        "graphics-text-1920x1080",
        &graphics_input,
        output_dir.path(),
        Some(GRAPHICS_ENGINE_ID),
    )?);

    if let Ok(model_path) = std::env::var("BG_DESTROYER_TEST_MODEL") {
        scenarios.push(measure_ai_scenario(
            Path::new(&model_path),
            output_dir.path(),
        )?);
        write_ort_thread_policy(&workspace, Path::new(&model_path), output_dir.path())?;
    }

    let peak = scenarios
        .iter()
        .map(|scenario| scenario.peak_rss_bytes)
        .max()
        .unwrap_or(0);
    let io_concurrency = if peak.saturating_mul(2) <= MAX_RSS_BYTES {
        2
    } else {
        1
    };

    let policy_path = workspace.join("models/benchmarks/concurrency-policy-v1.json");
    fs::write(
        &policy_path,
        serde_json::to_vec_pretty(&BenchmarkReport {
            schema_version: 1,
            policy_id: BatchConcurrencyPolicy::DEFAULT_POLICY_ID.to_owned(),
            defined_host: DefinedHost {
                host_id: "linux-x64-8-core-16gib-v1".to_owned(),
                maximum_peak_rss_bytes: MAX_RSS_BYTES,
            },
            scenarios: scenarios.clone(),
            recommended: RecommendedPolicy {
                io_concurrency,
                inference_concurrency: 1,
                inference_bound_parallelism: false,
            },
        })?,
    )?;

    Ok(BenchmarkReport {
        schema_version: 1,
        policy_id: BatchConcurrencyPolicy::DEFAULT_POLICY_ID.to_owned(),
        defined_host: DefinedHost {
            host_id: "linux-x64-8-core-16gib-v1".to_owned(),
            maximum_peak_rss_bytes: MAX_RSS_BYTES,
        },
        scenarios,
        recommended: RecommendedPolicy {
            io_concurrency,
            inference_concurrency: 1,
            inference_bound_parallelism: false,
        },
    })
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct OrtThreadBenchmarkReport {
    schema_version: u8,
    policy_id: String,
    defined_host: DefinedHost,
    candidates: Vec<OrtThreadCandidate>,
    recommended_intra_threads: usize,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct OrtThreadCandidate {
    intra_threads: usize,
    peak_rss_bytes: u64,
    median_latency_ms: u64,
}

fn write_ort_thread_policy(
    workspace: &Path,
    model_path: &Path,
    output_dir: &Path,
) -> Result<(), Box<dyn std::error::Error>> {
    use bg_inference::OnnxBackgroundRemover;

    let catalog = bg_inference::ModelCatalog::embedded()?;
    let model = catalog.find(bg_core::DEFAULT_ENGINE_ID)?.clone();
    let input = write_conversion_fixture(output_dir)?;
    let mut pipeline = base_pipeline(output_dir);
    pipeline.operations.background_removal = Some(bg_core::BackgroundRemovalStage {
        engine_id: bg_core::DEFAULT_ENGINE_ID.to_owned(),
        strength: 50,
        graphics_background_policy: GraphicsBackgroundPolicy::EdgeConnected,
        graphics_matte_mode: GraphicsMatteMode::LegacyDistance,
    });
    let request = ProcessRequest {
        id: Uuid::new_v4(),
        input_path: input,
    };
    let planned = plan_batch_outputs(std::slice::from_ref(&request), &pipeline)?;

    let mut candidates = Vec::new();
    for threads in [1usize, 2, 4, 8] {
        let remover =
            OnnxBackgroundRemover::load_with_intra_threads(model_path, model.clone(), threads)?;
        let mut samples = Vec::with_capacity(ITERATIONS);
        let mut peak_rss = 0u64;
        for _ in 0..ITERATIONS {
            reset_peak_rss();
            let started = Instant::now();
            let _output = execute_image_pipeline_to(
                &request,
                &pipeline,
                &planned[0],
                Some((bg_core::DEFAULT_ENGINE_ID, &remover)),
                |_| {},
            )?;
            samples.push(started.elapsed().as_millis() as u64);
            peak_rss = peak_rss.max(current_peak_rss_bytes());
        }
        samples.sort_unstable();
        candidates.push(OrtThreadCandidate {
            intra_threads: threads,
            peak_rss_bytes: peak_rss,
            median_latency_ms: samples[samples.len() / 2],
        });
    }

    let recommended_intra_threads = candidates
        .iter()
        .filter(|candidate| candidate.peak_rss_bytes <= MAX_RSS_BYTES)
        .min_by_key(|candidate| candidate.median_latency_ms)
        .map(|candidate| candidate.intra_threads)
        .unwrap_or(1);

    let report = OrtThreadBenchmarkReport {
        schema_version: 1,
        policy_id: "ort-intra-threads-policy-v1".to_owned(),
        defined_host: DefinedHost {
            host_id: "linux-x64-8-core-16gib-v1".to_owned(),
            maximum_peak_rss_bytes: MAX_RSS_BYTES,
        },
        candidates,
        recommended_intra_threads,
    };
    let policy_path = workspace.join("models/benchmarks/ort-intra-threads-policy-v1.json");
    fs::create_dir_all(policy_path.parent().expect("policy parent"))?;
    fs::write(&policy_path, serde_json::to_vec_pretty(&report)?)?;
    Ok(())
}

fn measure_scenario(
    id: &str,
    input: &Path,
    output_dir: &Path,
    engine_id: Option<&str>,
) -> Result<ScenarioResult, Box<dyn std::error::Error>> {
    let mut pipeline = base_pipeline(output_dir);
    if let Some(engine_id) = engine_id {
        pipeline.operations.background_removal = Some(bg_core::BackgroundRemovalStage {
            engine_id: engine_id.to_owned(),
            strength: 50,
            graphics_background_policy: GraphicsBackgroundPolicy::EdgeConnected,
            graphics_matte_mode: GraphicsMatteMode::BackgroundUnmixV3,
        });
    }
    let request = ProcessRequest {
        id: Uuid::new_v4(),
        input_path: input.to_path_buf(),
    };
    let planned = plan_batch_outputs(std::slice::from_ref(&request), &pipeline)?;
    let remover = engine_id.map(|_| GraphicsBackgroundRemover);
    let mut samples = Vec::with_capacity(ITERATIONS);
    let mut peak_rss = 0u64;
    for _ in 0..ITERATIONS {
        reset_peak_rss();
        let started = Instant::now();
        let prepared = remover.as_ref().map(|remover| {
            (
                GRAPHICS_ENGINE_ID,
                remover as &dyn BackgroundRemovalProcessor,
            )
        });
        let _output =
            execute_image_pipeline_to(&request, &pipeline, &planned[0], prepared, |_| {})?;
        samples.push(started.elapsed().as_millis() as u64);
        peak_rss = peak_rss.max(current_peak_rss_bytes());
    }
    samples.sort_unstable();
    Ok(ScenarioResult {
        id: id.to_owned(),
        peak_rss_bytes: peak_rss,
        median_latency_ms: samples[samples.len() / 2],
        notes: "Measured by tools/engine-benchmark on this host.".to_owned(),
    })
}

fn measure_ai_scenario(
    model_path: &Path,
    output_dir: &Path,
) -> Result<ScenarioResult, Box<dyn std::error::Error>> {
    use bg_inference::OnnxBackgroundRemover;

    let catalog = bg_inference::ModelCatalog::embedded()?;
    let model = catalog.find(bg_core::DEFAULT_ENGINE_ID)?.clone();
    let remover = OnnxBackgroundRemover::load(model_path, model)?;
    let input = write_conversion_fixture(output_dir)?;
    let mut pipeline = base_pipeline(output_dir);
    pipeline.operations.background_removal = Some(bg_core::BackgroundRemovalStage {
        engine_id: bg_core::DEFAULT_ENGINE_ID.to_owned(),
        strength: 50,
        graphics_background_policy: GraphicsBackgroundPolicy::EdgeConnected,
        graphics_matte_mode: GraphicsMatteMode::LegacyDistance,
    });
    let request = ProcessRequest {
        id: Uuid::new_v4(),
        input_path: input,
    };
    let planned = plan_batch_outputs(std::slice::from_ref(&request), &pipeline)?;
    let mut samples = Vec::with_capacity(ITERATIONS);
    let mut peak_rss = 0u64;
    for _ in 0..ITERATIONS {
        reset_peak_rss();
        let started = Instant::now();
        let _output = execute_image_pipeline_to(
            &request,
            &pipeline,
            &planned[0],
            Some((bg_core::DEFAULT_ENGINE_ID, &remover)),
            |_| {},
        )?;
        samples.push(started.elapsed().as_millis() as u64);
        peak_rss = peak_rss.max(current_peak_rss_bytes());
    }
    samples.sort_unstable();
    Ok(ScenarioResult {
        id: "u2net-portable-1920x1080".to_owned(),
        peak_rss_bytes: peak_rss,
        median_latency_ms: samples[samples.len() / 2],
        notes: "Measured with BG_DESTROYER_TEST_MODEL on this host.".to_owned(),
    })
}

fn base_pipeline(output_dir: &Path) -> ImagePipeline {
    let mut pipeline = ImagePipeline::default();
    pipeline.operations.background_removal = None;
    pipeline.encode = EncodeStage::Png {
        compression: PngCompression::Balanced,
        metadata: MetadataPolicy::Strip,
    };
    pipeline.persistence.location = OutputLocation::Directory {
        path: output_dir.to_path_buf(),
    };
    pipeline.persistence.naming = OutputNaming::SourceStemWithSuffix {
        suffix: "_bench".to_owned(),
    };
    pipeline.persistence.collision = CollisionPolicy::ReplaceExistingOutput;
    pipeline
}

fn write_conversion_fixture(directory: &Path) -> Result<PathBuf, Box<dyn std::error::Error>> {
    let path = directory.join("conversion.png");
    let image: RgbaImage = ImageBuffer::from_fn(WIDTH, HEIGHT, |x, y| {
        Rgba([(x % 256) as u8, (y % 256) as u8, 128, 255])
    });
    image.save(&path)?;
    Ok(path)
}

fn write_graphics_fixture(directory: &Path) -> Result<PathBuf, Box<dyn std::error::Error>> {
    let path = directory.join("graphics.png");
    let image: RgbaImage = ImageBuffer::from_fn(WIDTH, HEIGHT, |x, y| {
        if x > 80 && x < WIDTH - 80 && y > 80 && y < HEIGHT - 80 {
            Rgba([220, 40, 40, 255])
        } else {
            Rgba([240, 240, 240, 255])
        }
    });
    image.save(&path)?;
    Ok(path)
}

fn repository_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .unwrap_or_else(|_| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../.."))
}

fn current_peak_rss_bytes() -> u64 {
    fs::read_to_string("/proc/self/status")
        .ok()
        .and_then(|status| {
            status.lines().find_map(|line| {
                line.strip_prefix("VmHWM:")
                    .or_else(|| line.strip_prefix("VmPeak:"))
                    .and_then(|rest| rest.split_whitespace().next())
                    .and_then(|kib| kib.parse::<u64>().ok())
                    .map(|kib| kib * 1024)
            })
        })
        .unwrap_or(0)
}

fn reset_peak_rss() {
    // Linux does not reset VmHWM; use VmRSS snapshots as a lower-bound diagnostic only.
}
