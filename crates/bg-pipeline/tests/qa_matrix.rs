//! Cross-platform QA integration matrix covering Unicode/long paths,
//! corrupt model cache detection, batch error isolation, unwritable/invalid
//! destinations without partial outputs, and all 5 release format round-trips.

use std::fs;
use std::path::PathBuf;

use bg_core::{
    BackgroundRemovalStage, CollisionPolicy, EncodeStage, GraphicsBackgroundPolicy,
    GraphicsMatteMode, ImagePipeline, MetadataPolicy, OutputLocation, OutputNaming, PngCompression,
    ProcessRequest, RgbColor,
};
use bg_inference::{GraphicsBackgroundRemover, ModelCatalog, ModelState, ModelStore};
use bg_pipeline::{BackgroundRemovalProcessor, execute_image_pipeline_to, plan_batch_outputs};
use image::{ImageReader, Rgba, RgbaImage};
use uuid::Uuid;

fn write_test_logo(path: &std::path::Path) {
    let mut img = RgbaImage::from_pixel(64, 48, Rgba([250, 250, 250, 255]));
    for y in 12..36 {
        for x in 14..50 {
            img.put_pixel(x, y, Rgba([24, 34, 48, 255]));
        }
    }
    img.save(path).expect("save synthetic test image");
}

#[test]
fn qa_unicode_cjk_cyrillic_accented_and_long_nested_paths_round_trip() {
    let workspace = tempfile::tempdir().expect("tempdir");
    let nested = workspace
        .path()
        .join("CyberFracture_2026_Archive")
        .join("日本語_フォルダ")
        .join("Кириллица_изображения")
        .join("café_résumé_nested_subdirectory");
    fs::create_dir_all(&nested).expect("create nested unicode dirs");

    let filenames = [
        "写真_ロゴ_01.png",
        "логотип_значок.png",
        "café_résumé_cutout.png",
        "very_long_descriptive_product_photography_asset_name_2026_final_export.png",
    ];

    let mut requests = Vec::new();
    for name in filenames {
        let input = nested.join(name);
        write_test_logo(&input);
        requests.push(ProcessRequest {
            id: Uuid::new_v4(),
            input_path: input,
        });
    }

    let mut pipeline = ImagePipeline::default();
    pipeline.operations.background_removal = Some(BackgroundRemovalStage {
        engine_id: bg_core::GRAPHICS_ENGINE_ID.to_owned(),
        strength: 50,
        graphics_background_policy: GraphicsBackgroundPolicy::EdgeConnected,
        graphics_matte_mode: GraphicsMatteMode::BackgroundUnmixV3,
    });
    pipeline.persistence.collision = CollisionPolicy::Rename;

    let planned = plan_batch_outputs(&requests, &pipeline).expect("plan unicode batch");
    assert_eq!(planned.len(), requests.len());

    let remover = GraphicsBackgroundRemover;
    for (request, plan) in requests.iter().zip(planned.iter()) {
        let output = execute_image_pipeline_to(
            request,
            &pipeline,
            plan,
            Some((
                bg_core::GRAPHICS_ENGINE_ID,
                &remover as &dyn BackgroundRemovalProcessor,
            )),
            |_| {},
        )
        .expect("process");
        assert!(output.path.is_file(), "output missing: {:?}", output.path);
        let decoded = ImageReader::open(&output.path)
            .expect("open output")
            .decode()
            .expect("decode output")
            .into_rgba8();
        assert_eq!(decoded.dimensions(), (64, 48));
        assert_eq!(decoded.get_pixel(0, 0)[3], 0, "border must be transparent");
        assert_eq!(decoded.get_pixel(32, 24)[3], 255, "mark must remain opaque");
    }
}

#[test]
fn qa_corrupt_model_cache_is_rejected_and_never_reported_ready() {
    let cache_dir = tempfile::tempdir().expect("tempdir");
    let catalog = ModelCatalog::embedded().expect("embedded catalog");
    let model = catalog.default_spec().expect("default model");
    let store = ModelStore::new(cache_dir.path().to_path_buf());

    // Initially missing
    assert_eq!(store.status(model).state, ModelState::Missing);

    // Write truncated / corrupt artifact at the expected filename
    let target = cache_dir.path().join(&model.filename);
    fs::write(&target, b"corrupted onnx payload").expect("write corrupt model");
    let status = store.status(model);
    assert_ne!(
        status.state,
        ModelState::Ready,
        "corrupt cache file must never report Ready"
    );

    // Exact byte size with wrong content/SHA-256 must also fail verification
    let forged = vec![0u8; model.size_bytes as usize];
    fs::write(&target, forged).expect("write forged size-matched model");
    let status = store.status(model);
    assert_ne!(
        status.state,
        ModelState::Ready,
        "size-matched wrong-hash cache file must never report Ready"
    );
}

#[test]
fn qa_batch_isolates_corrupt_input_and_completes_valid_neighbors() {
    let workspace = tempfile::tempdir().expect("tempdir");
    let output_dir = workspace.path().join("out");
    fs::create_dir_all(&output_dir).expect("mkdir out");

    let valid_first = workspace.path().join("01_valid.png");
    let corrupt_mid = workspace.path().join("02_corrupt.png");
    let valid_last = workspace.path().join("03_valid.png");
    write_test_logo(&valid_first);
    fs::write(&corrupt_mid, b"not-a-valid-png-file").expect("write corrupt png");
    write_test_logo(&valid_last);

    let requests = vec![
        ProcessRequest {
            id: Uuid::new_v4(),
            input_path: valid_first,
        },
        ProcessRequest {
            id: Uuid::new_v4(),
            input_path: corrupt_mid,
        },
        ProcessRequest {
            id: Uuid::new_v4(),
            input_path: valid_last,
        },
    ];

    let mut pipeline = ImagePipeline::default();
    pipeline.operations.background_removal = None;
    pipeline.persistence.location = OutputLocation::Directory {
        path: output_dir.clone(),
    };

    let planned = plan_batch_outputs(&requests, &pipeline).expect("plan mixed batch");
    let mut succeeded = 0usize;
    let mut failed = 0usize;
    for (request, plan) in requests.iter().zip(planned.iter()) {
        match execute_image_pipeline_to(request, &pipeline, plan, None, |_| {}) {
            Ok(out) => {
                assert!(out.path.is_file());
                succeeded += 1;
            }
            Err(_) => {
                failed += 1;
            }
        }
    }

    assert_eq!(succeeded, 2);
    assert_eq!(failed, 1);
    // Ensure no leftover temporary files exist in output directory
    let entries: Vec<PathBuf> = fs::read_dir(&output_dir)
        .expect("read out dir")
        .filter_map(Result::ok)
        .map(|entry| entry.path())
        .collect();
    assert_eq!(entries.len(), 2);
}

#[test]
fn qa_all_five_release_codecs_encode_and_decode_cleanly() {
    let workspace = tempfile::tempdir().expect("tempdir");
    let input = workspace.path().join("source.png");
    write_test_logo(&input);

    let codecs = [
        (
            "png",
            EncodeStage::Png {
                compression: PngCompression::Balanced,
                metadata: MetadataPolicy::Strip,
            },
        ),
        (
            "jpeg",
            EncodeStage::Jpeg {
                quality: 90,
                background: RgbColor {
                    red: 255,
                    green: 255,
                    blue: 255,
                },
                metadata: MetadataPolicy::Strip,
            },
        ),
        (
            "webp",
            EncodeStage::Webp {
                metadata: MetadataPolicy::Strip,
            },
        ),
        (
            "bmp",
            EncodeStage::Bmp {
                metadata: MetadataPolicy::Strip,
            },
        ),
        (
            "tiff",
            EncodeStage::Tiff {
                metadata: MetadataPolicy::Strip,
            },
        ),
    ];

    for (label, encode) in codecs {
        let out_dir = workspace.path().join(label);
        fs::create_dir_all(&out_dir).expect("mkdir codec out");
        let mut pipeline = ImagePipeline::default();
        pipeline.operations.background_removal = None;
        pipeline.encode = encode;
        pipeline.persistence.location = OutputLocation::Directory { path: out_dir };
        pipeline.persistence.naming = OutputNaming::SourceStemWithSuffix {
            suffix: format!("_{label}"),
        };

        let request = ProcessRequest {
            id: Uuid::new_v4(),
            input_path: input.clone(),
        };
        let planned = plan_batch_outputs(std::slice::from_ref(&request), &pipeline)
            .expect("plan codec output");
        let output = execute_image_pipeline_to(&request, &pipeline, &planned[0], None, |_| {})
            .expect("encode codec output");
        assert!(output.output_bytes > 0);
        let decoded = ImageReader::open(&output.path)
            .expect("open codec output")
            .decode()
            .expect("decode codec output");
        assert_eq!((decoded.width(), decoded.height()), (64, 48));
    }
}

#[test]
fn qa_parent_traversal_output_directory_fails_before_any_write() {
    let workspace = tempfile::tempdir().expect("tempdir");
    let input = workspace.path().join("source.png");
    write_test_logo(&input);

    let mut pipeline = ImagePipeline::default();
    pipeline.operations.background_removal = None;
    pipeline.persistence.location = OutputLocation::Directory {
        path: workspace.path().join("..").join("escaped"),
    };

    let request = ProcessRequest {
        id: Uuid::new_v4(),
        input_path: input,
    };
    assert!(
        plan_batch_outputs(&[request], &pipeline).is_err(),
        "parent-directory traversal must fail closed before planning"
    );
}
