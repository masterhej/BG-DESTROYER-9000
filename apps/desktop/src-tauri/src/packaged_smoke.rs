//! Headless packaged-smoke entry point for installed artifacts.

use std::path::{Path, PathBuf};
use std::sync::{Arc, mpsc};
use std::time::{Duration, Instant};

use bg_core::{
    BackgroundRemovalStage, CollisionPolicy, EncodeStage, GraphicsBackgroundPolicy,
    GraphicsMatteMode, ImagePipeline, MetadataPolicy, OutputLocation, OutputNaming, PngCompression,
    ProcessRequest,
};
use bg_inference::{
    InferenceCancellation, InferenceError, ModelCatalog, ModelSpec, ModelState, ModelStore,
    OnnxBackgroundRemover,
};
use bg_pipeline::{
    BackgroundRemovalProcessor, execute_image_pipeline_to_with_cancellation, plan_batch_outputs,
};
use image::{ImageReader, Rgb, RgbImage};
use serde::Serialize;
use uuid::Uuid;

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PackagedSmokeReport {
    pub schema_version: u8,
    pub portrait_output: String,
    pub landscape_output: String,
    pub portrait_fixture_id: Option<String>,
    pub landscape_fixture_id: Option<String>,
    pub model_verified: bool,
    pub cancellation_confirmed: bool,
}

pub fn run_packaged_smoke() -> i32 {
    match run_packaged_smoke_inner() {
        Ok(report) => {
            match serde_json::to_string(&report) {
                Ok(json) => println!("{json}"),
                Err(error) => {
                    eprintln!("packaged smoke report serialization failed: {error}");
                    return 1;
                }
            }
            0
        }
        Err(error) => {
            eprintln!("packaged smoke failed: {error}");
            1
        }
    }
}

fn run_packaged_smoke_inner() -> Result<PackagedSmokeReport, String> {
    let workspace = tempfile::tempdir().map_err(|error| error.to_string())?;
    let root = workspace.path();
    let input_dir = root.join("inputs");
    let output_dir = root.join("outputs");
    let model_dir = root.join("models");
    std::fs::create_dir_all(&input_dir).map_err(|error| error.to_string())?;
    std::fs::create_dir_all(&output_dir).map_err(|error| error.to_string())?;

    let (portrait_input, portrait_fixture_id) = resolve_smoke_input(
        "BG_DESTROYER_SMOKE_PORTRAIT_INPUT",
        &input_dir.join("portrait.png"),
        write_portrait_fixture,
        "orientation-2",
    )?;
    let (landscape_input, landscape_fixture_id) = resolve_smoke_input(
        "BG_DESTROYER_SMOKE_LANDSCAPE_INPUT",
        &input_dir.join("landscape.png"),
        write_landscape_fixture,
        "orientation-3",
    )?;

    let catalog = ModelCatalog::embedded().map_err(|error| error.to_string())?;
    let model = catalog
        .default_spec()
        .map_err(|error| error.to_string())?
        .clone();
    let store = ModelStore::new(model_dir);
    let model_path = ensure_verified_model(&store, &model)?;
    let remover = OnnxBackgroundRemover::load(&model_path, model.clone())
        .map_err(|error| error.to_string())?;
    let model_verified = if std::env::var("BG_DESTROYER_TEST_MODEL").is_ok() {
        true
    } else {
        store.status(&model).state == ModelState::Ready
    };
    if !model_verified {
        return Err("model store did not report a verified model".to_owned());
    }

    let pipeline = smoke_pipeline(output_dir.clone());
    let portrait_output = process_fixture(&portrait_input, &pipeline, &remover, "portrait-smoke")?;
    let landscape_output =
        process_fixture(&landscape_input, &pipeline, &remover, "landscape-smoke")?;
    verify_alpha_png(&portrait_output)?;
    verify_alpha_png(&landscape_output)?;

    let cancellation_confirmed = verify_inference_cancellation(&remover, &input_dir)?;

    Ok(PackagedSmokeReport {
        schema_version: 1,
        portrait_output: portrait_output.display().to_string(),
        landscape_output: landscape_output.display().to_string(),
        portrait_fixture_id,
        landscape_fixture_id,
        model_verified,
        cancellation_confirmed,
    })
}

fn resolve_smoke_input(
    env_var: &str,
    fallback_path: &Path,
    write_fallback: fn(&Path) -> Result<(), String>,
    golden_fixture_id: &str,
) -> Result<(PathBuf, Option<String>), String> {
    if let Ok(path) = std::env::var(env_var) {
        let source = PathBuf::from(path);
        if !source.is_file() {
            return Err(format!(
                "{env_var} does not point to a readable file: {}",
                source.display()
            ));
        }
        return Ok((source, Some(golden_fixture_id.to_owned())));
    }
    write_fallback(fallback_path)?;
    Ok((fallback_path.to_path_buf(), None))
}

fn ensure_verified_model(store: &ModelStore, model: &ModelSpec) -> Result<PathBuf, String> {
    if let Ok(path) = std::env::var("BG_DESTROYER_TEST_MODEL") {
        return Ok(PathBuf::from(path));
    }
    store
        .ensure_model(model, |_| {})
        .map_err(|error| error.to_string())
}

fn smoke_pipeline(output_dir: PathBuf) -> ImagePipeline {
    let mut pipeline = ImagePipeline::default();
    pipeline.operations.background_removal = Some(BackgroundRemovalStage {
        engine_id: bg_core::DEFAULT_ENGINE_ID.to_owned(),
        strength: 50,
        graphics_background_policy: GraphicsBackgroundPolicy::EdgeConnected,
        graphics_matte_mode: GraphicsMatteMode::LegacyDistance,
    });
    pipeline.encode = EncodeStage::Png {
        compression: PngCompression::Balanced,
        metadata: MetadataPolicy::Strip,
    };
    pipeline.persistence.location = OutputLocation::Directory { path: output_dir };
    pipeline.persistence.naming = OutputNaming::SourceStemWithSuffix {
        suffix: "_smoke".to_owned(),
    };
    pipeline.persistence.collision = CollisionPolicy::ReplaceExistingOutput;
    pipeline
}

fn process_fixture(
    input: &Path,
    pipeline: &ImagePipeline,
    remover: &OnnxBackgroundRemover,
    label: &str,
) -> Result<PathBuf, String> {
    let request = ProcessRequest {
        id: Uuid::new_v4(),
        input_path: input.to_path_buf(),
    };
    let planned = plan_batch_outputs(std::slice::from_ref(&request), pipeline)
        .map_err(|error| error.to_string())?;
    let output = execute_image_pipeline_to_with_cancellation(
        &request,
        pipeline,
        &planned[0],
        Some((
            bg_core::DEFAULT_ENGINE_ID,
            remover as &dyn BackgroundRemovalProcessor,
        )),
        None,
        |_| {},
    )
    .map_err(|error| error.to_string())?;
    if !output.path.exists() {
        return Err(format!("{label} output was not written"));
    }
    Ok(output.path)
}

fn verify_alpha_png(path: &Path) -> Result<(), String> {
    let image = ImageReader::open(path)
        .map_err(|error| error.to_string())?
        .decode()
        .map_err(|error| error.to_string())?
        .into_rgba8();
    if image.width() == 0 || image.height() == 0 {
        return Err(format!("{} decoded to an empty image", path.display()));
    }
    if image.pixels().all(|pixel| pixel[3] == 255) {
        return Err(format!("{} has no partial alpha", path.display()));
    }
    Ok(())
}

fn verify_inference_cancellation(
    remover: &OnnxBackgroundRemover,
    input_dir: &Path,
) -> Result<bool, String> {
    let input_path = input_dir.join("cancellation.png");
    let image = RgbImage::from_pixel(96, 64, Rgb([80, 130, 180]));
    image.save(&input_path).map_err(|error| error.to_string())?;

    let cancellation = Arc::new(InferenceCancellation::default());
    let worker_cancellation = Arc::clone(&cancellation);
    let (active_tx, active_rx) = mpsc::channel();
    let worker = std::thread::spawn(move || {
        let deadline = Instant::now() + Duration::from_secs(10);
        while Instant::now() < deadline {
            if worker_cancellation.has_active_run().unwrap_or(false) {
                let _ = worker_cancellation.request_cancel();
                let _ = active_tx.send(true);
                return;
            }
            std::thread::yield_now();
        }
        let _ = active_tx.send(false);
    });

    let result = remover.predict_background_with_progress_and_cancellation(
        &input_path,
        50,
        Some(&cancellation),
        &mut |_| {},
    );
    if !active_rx
        .recv()
        .map_err(|_| "cancellation worker dropped")?
    {
        return Err("ONNX Runtime run did not become active".to_owned());
    }
    worker.join().map_err(|_| "cancellation worker panicked")?;
    if !matches!(result, Err(InferenceError::Cancelled)) {
        return Err("inference cancellation smoke did not return Cancelled".to_owned());
    }
    if cancellation
        .has_active_run()
        .map_err(|error| error.to_string())?
    {
        return Err("cancellation left an active ONNX run registered".to_owned());
    }
    Ok(true)
}

fn write_portrait_fixture(path: &Path) -> Result<(), String> {
    let mut image = RgbImage::new(480, 600);
    for (x, y, pixel) in image.enumerate_pixels_mut() {
        *pixel = if x > 120 && x < 360 && y > 120 && y < 480 {
            Rgb([210, 70, 70])
        } else {
            Rgb([235, 235, 235])
        };
    }
    image.save(path).map_err(|error| error.to_string())
}

fn write_landscape_fixture(path: &Path) -> Result<(), String> {
    let mut image = RgbImage::new(1_280, 720);
    for (x, y, pixel) in image.enumerate_pixels_mut() {
        *pixel = if x > 420 && x < 860 && y > 180 && y < 540 {
            Rgb([40, 90, 180])
        } else {
            Rgb([228, 228, 228])
        };
    }
    image.save(path).map_err(|error| error.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn portrait_and_landscape_fixtures_are_non_empty() {
        let directory = tempfile::tempdir().expect("tempdir");
        let portrait = directory.path().join("portrait.png");
        let landscape = directory.path().join("landscape.png");
        write_portrait_fixture(&portrait).expect("portrait");
        write_landscape_fixture(&landscape).expect("landscape");
        assert!(portrait.metadata().expect("portrait metadata").len() > 0);
        assert!(landscape.metadata().expect("landscape metadata").len() > 0);
    }

    #[test]
    #[ignore = "set BG_DESTROYER_TEST_MODEL to a verified ONNX file"]
    fn full_packaged_smoke_with_verified_model() {
        let exit_code = run_packaged_smoke();
        assert_eq!(exit_code, 0, "packaged smoke should succeed");
    }

    #[test]
    fn golden_fixture_env_vars_are_honored() {
        let directory = tempfile::tempdir().expect("tempdir");
        let portrait = directory.path().join("portrait.tiff");
        let landscape = directory.path().join("landscape.tiff");
        std::fs::write(&portrait, b"portrait-fixture").expect("portrait");
        std::fs::write(&landscape, b"landscape-fixture").expect("landscape");
        unsafe {
            std::env::set_var(
                "BG_DESTROYER_SMOKE_PORTRAIT_INPUT",
                portrait.display().to_string(),
            );
            std::env::set_var(
                "BG_DESTROYER_SMOKE_LANDSCAPE_INPUT",
                landscape.display().to_string(),
            );
        }
        let fallback = directory.path().join("fallback.png");
        let (resolved_portrait, portrait_id) = resolve_smoke_input(
            "BG_DESTROYER_SMOKE_PORTRAIT_INPUT",
            &fallback,
            |_| Ok(()),
            "orientation-2",
        )
        .expect("portrait");
        let (resolved_landscape, landscape_id) = resolve_smoke_input(
            "BG_DESTROYER_SMOKE_LANDSCAPE_INPUT",
            &fallback,
            |_| Ok(()),
            "orientation-3",
        )
        .expect("landscape");
        assert_eq!(resolved_portrait, portrait);
        assert_eq!(resolved_landscape, landscape);
        assert_eq!(portrait_id.as_deref(), Some("orientation-2"));
        assert_eq!(landscape_id.as_deref(), Some("orientation-3"));
        unsafe {
            std::env::remove_var("BG_DESTROYER_SMOKE_PORTRAIT_INPUT");
            std::env::remove_var("BG_DESTROYER_SMOKE_LANDSCAPE_INPUT");
        }
    }
}
