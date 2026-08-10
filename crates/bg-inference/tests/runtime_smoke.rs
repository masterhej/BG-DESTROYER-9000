use std::{
    path::PathBuf,
    sync::{Arc, mpsc},
    time::{Duration, Instant},
};

use bg_inference::{
    InferenceCancellation, InferenceError, ModelCatalog, ModelSpec, OnnxBackgroundRemover,
};
use image::{Rgb, RgbImage};

/// Exercises the real native runtime and model graph. CI enables this in the
/// packaged smoke job after downloading the manifest-pinned model.
#[test]
#[ignore = "set BG_DESTROYER_TEST_MODEL to a verified ONNX file"]
fn current_ort_loads_and_runs_the_pinned_model() {
    let model_path = PathBuf::from(
        std::env::var_os("BG_DESTROYER_TEST_MODEL")
            .expect("BG_DESTROYER_TEST_MODEL must point to the pinned ONNX model"),
    );
    let catalog = ModelCatalog::embedded().unwrap();
    let spec = catalog.default_spec().unwrap().clone();
    let remover = OnnxBackgroundRemover::load(&model_path, spec).unwrap();

    let directory = tempfile::tempdir().unwrap();
    let input_path = directory.path().join("landscape.png");
    let mut image = RgbImage::from_pixel(96, 64, Rgb([230, 230, 230]));
    for y in 8..56 {
        for x in 28..68 {
            image.put_pixel(x, y, Rgb([30, 80, 160]));
        }
    }
    image.save(&input_path).unwrap();

    let model_alpha = remover.predict_model_alpha(&input_path).unwrap();
    assert_eq!(model_alpha.dimensions(), (320, 320));
    assert!(
        model_alpha
            .values()
            .iter()
            .all(|value| value.is_finite() && (0.0..=1.0).contains(value))
    );
    let prediction = remover
        .predict_background_with_strength(&input_path, 50)
        .unwrap();
    assert_eq!(prediction.dimensions(), (96, 64));
    let expected_alpha = prediction.alpha().values().to_vec();
    let result = prediction.into_rgba();
    assert_eq!(result.dimensions(), (96, 64));
    assert_eq!(
        result.pixels().map(|pixel| pixel[3]).collect::<Vec<_>>(),
        expected_alpha
    );
    assert!(result.pixels().any(|pixel| pixel[3] < 255));
}

/// Exercises the production handle against a real ONNX Runtime invocation.
/// The worker waits for `Session::run` to register its exact `RunOptions`
/// before signalling it, preventing a pre-run cancellation from masquerading
/// as an interrupted inference test.
#[test]
#[ignore = "set BG_DESTROYER_TEST_MODEL to a verified ONNX file"]
fn current_ort_terminates_an_active_pinned_model_run() {
    let model_path = PathBuf::from(
        std::env::var_os("BG_DESTROYER_TEST_MODEL")
            .expect("BG_DESTROYER_TEST_MODEL must point to the pinned ONNX model"),
    );
    let catalog = ModelCatalog::embedded().unwrap();
    let remover =
        OnnxBackgroundRemover::load(&model_path, catalog.default_spec().unwrap().clone()).unwrap();

    let directory = tempfile::tempdir().unwrap();
    let input_path = directory.path().join("termination.png");
    let image = RgbImage::from_pixel(1_920, 1_080, Rgb([80, 130, 180]));
    image.save(&input_path).unwrap();

    let cancellation = Arc::new(InferenceCancellation::default());
    let worker_cancellation = Arc::clone(&cancellation);
    let (active_tx, active_rx) = mpsc::channel();
    let worker = std::thread::spawn(move || {
        let deadline = Instant::now() + Duration::from_secs(10);
        while Instant::now() < deadline {
            if worker_cancellation.has_active_run().unwrap() {
                worker_cancellation.request_cancel().unwrap();
                active_tx.send(true).unwrap();
                return;
            }
            std::thread::yield_now();
        }
        active_tx.send(false).unwrap();
    });

    let result = remover.predict_background_with_progress_and_cancellation(
        &input_path,
        50,
        Some(&cancellation),
        &mut |_| {},
    );
    assert!(
        active_rx.recv().unwrap(),
        "ONNX Runtime run did not become active"
    );
    worker.join().unwrap();
    assert!(matches!(result, Err(InferenceError::Cancelled)));
    assert!(!cancellation.has_active_run().unwrap());
}

/// Keeps the qualified candidate out of the release manifest while exercising
/// its exact fixed-shape contract through the production Rust inference path.
#[test]
#[ignore = "set BG_DESTROYER_TEST_QUALITY_MODEL to the official General Lite ONNX file"]
fn current_ort_loads_and_runs_the_quality_candidate() {
    let model_path = PathBuf::from(std::env::var_os("BG_DESTROYER_TEST_QUALITY_MODEL").expect(
        "BG_DESTROYER_TEST_QUALITY_MODEL must point to the official General Lite ONNX model",
    ));
    let spec: ModelSpec = serde_json::from_str(include_str!(
        "../../../models/qualification/birefnet-general-lite-official-onnx.json"
    ))
    .unwrap();
    spec.validate().unwrap();
    let remover = OnnxBackgroundRemover::load(&model_path, spec).unwrap();

    let directory = tempfile::tempdir().unwrap();
    let input_path = directory.path().join("portrait.png");
    let mut image = RgbImage::from_pixel(64, 96, Rgb([235, 235, 235]));
    for y in 12..88 {
        for x in 18..46 {
            image.put_pixel(x, y, Rgb([45, 95, 165]));
        }
    }
    image.save(&input_path).unwrap();

    let result = remover.remove_background(&input_path).unwrap();
    assert_eq!(result.dimensions(), (64, 96));
    assert!(result.pixels().any(|pixel| pixel[3] > 0));
    assert!(result.pixels().any(|pixel| pixel[3] < 250));
}
