use std::{env, path::PathBuf};

use bg_inference::{GraphicsBackgroundRemover, decode_image};

#[test]
#[ignore = "set BG_DESTROYER_PRIVATE_GRAPHICS_INPUT to the private 771x302 regression image"]
fn graphics_method_preserves_all_lettering_regions() {
    let input = PathBuf::from(
        env::var_os("BG_DESTROYER_PRIVATE_GRAPHICS_INPUT")
            .expect("BG_DESTROYER_PRIVATE_GRAPHICS_INPUT must point to the private fixture"),
    );
    let source = decode_image(&input).unwrap().to_rgba8();
    assert_eq!(
        source.dimensions(),
        (771, 302),
        "unexpected private fixture"
    );
    let output = GraphicsBackgroundRemover
        .remove_background(&input, 50)
        .unwrap();

    for (name, start_y, end_y) in [
        ("headline", 54, 123),
        ("subtitle", 130, 198),
        ("date", 231, 296),
    ] {
        let mut dark_pixels = 0_u64;
        let mut retained_pixels = 0_u64;
        for y in start_y..end_y {
            for x in 0..source.width() {
                let pixel = source.get_pixel(x, y);
                if luma(pixel.0) < 50.0 {
                    dark_pixels += 1;
                    retained_pixels += u64::from(output.get_pixel(x, y)[3] >= 128);
                }
            }
        }
        assert!(dark_pixels > 0, "{name} region has no dark pixels");
        let recall = retained_pixels as f64 / dark_pixels as f64;
        assert!(recall >= 0.95, "{name} recall was {recall:.4}");
    }

    let mut obvious_background = 0_u64;
    let mut leaked_background = 0_u64;
    for (source_pixel, output_pixel) in source.pixels().zip(output.pixels()) {
        assert_eq!(&source_pixel.0[..3], &output_pixel.0[..3]);
        if luma(source_pixel.0) >= 150.0 {
            obvious_background += 1;
            leaked_background += u64::from(output_pixel[3] >= 64);
        }
    }
    let leakage = leaked_background as f64 / obvious_background as f64;
    assert!(leakage <= 0.01, "background leakage was {leakage:.4}");
}

fn luma(pixel: [u8; 4]) -> f64 {
    0.2126 * f64::from(pixel[0]) + 0.7152 * f64::from(pixel[1]) + 0.0722 * f64::from(pixel[2])
}
