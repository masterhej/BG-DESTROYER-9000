use std::{env, path::PathBuf};

use bg_inference::{ModelSpec, OnnxBackgroundRemover, decode_image};

#[test]
#[ignore = "set the private input and verified General Lite model environment variables"]
fn general_lite_preserves_the_reported_lettering_with_production_preprocessing() {
    let input = PathBuf::from(
        env::var_os("BG_DESTROYER_PRIVATE_GENERAL_LITE_INPUT")
            .expect("BG_DESTROYER_PRIVATE_GENERAL_LITE_INPUT must point to the private fixture"),
    );
    let model_path = PathBuf::from(
        env::var_os("BG_DESTROYER_TEST_QUALITY_MODEL")
            .expect("BG_DESTROYER_TEST_QUALITY_MODEL must point to the verified ONNX artifact"),
    );
    let specification: ModelSpec = serde_json::from_str(include_str!(
        "../../../models/qualification/birefnet-general-lite-official-onnx.json"
    ))
    .unwrap();
    specification.validate().unwrap();
    let remover = OnnxBackgroundRemover::load(&model_path, specification).unwrap();

    let source = decode_image(&input).unwrap().to_rgba8();
    assert_eq!(
        source.dimensions(),
        (771, 302),
        "unexpected private fixture"
    );
    let output = remover
        .predict_background_with_strength(&input, 50)
        .unwrap()
        .into_rgba();

    for (name, start_y, end_y) in [
        ("headline", 54, 123),
        ("subtitle", 130, 198),
        ("date", 231, 296),
    ] {
        let mut dark_pixels = 0_u64;
        let mut retained_pixels = 0_u64;
        for y in start_y..end_y {
            for x in 0..source.width() {
                if luma(source.get_pixel(x, y).0) < 50.0 {
                    dark_pixels += 1;
                    retained_pixels += u64::from(output.get_pixel(x, y)[3] >= 128);
                }
            }
        }
        assert!(dark_pixels > 0, "{name} region has no dark pixels");
        let recall = retained_pixels as f64 / dark_pixels as f64;
        eprintln!("{name} dark-mark recall: {recall:.6}");
        assert!(recall >= 0.98, "{name} recall was {recall:.6}");
    }

    let mut obvious_background = 0_u64;
    let mut leaked_background = 0_u64;
    let mut bright_background = 0_u64;
    let mut leaked_bright_background = 0_u64;
    for (source_pixel, output_pixel) in source.pixels().zip(output.pixels()) {
        assert_eq!(&source_pixel.0[..3], &output_pixel.0[..3]);
        assert!(output_pixel[3] <= source_pixel[3]);
        let source_luma = luma(source_pixel.0);
        if source_luma >= 150.0 {
            obvious_background += 1;
            leaked_background += u64::from(output_pixel[3] >= 128);
        }
        if source_luma >= 220.0 {
            bright_background += 1;
            leaked_bright_background += u64::from(output_pixel[3] >= 128);
        }
    }
    let leakage = leaked_background as f64 / obvious_background as f64;
    let bright_leakage = leaked_bright_background as f64 / bright_background as f64;
    eprintln!(
        "background alpha>=128 leakage: {leakage:.6}; bright-background leakage: {bright_leakage:.6}"
    );
    assert!(leakage <= 0.01, "background leakage was {leakage:.6}");
    assert!(
        bright_leakage <= 0.001,
        "bright-background leakage was {bright_leakage:.6}"
    );
}

fn luma(pixel: [u8; 4]) -> f64 {
    0.2126 * f64::from(pixel[0]) + 0.7152 * f64::from(pixel[1]) + 0.0722 * f64::from(pixel[2])
}
