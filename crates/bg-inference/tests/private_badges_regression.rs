use std::{collections::VecDeque, env, path::PathBuf};

use bg_inference::{
    GraphicsBackgroundRemover, GraphicsMatteRefinement, GraphicsRemovalOptions, decode_image,
};

const BADGE_NAMES: &[&str] = &[
    "5 passenger seating.png",
    "60-40 split fold seats.png",
    "7 passenger seating.png",
    "ChatGPT Image Aug 27, 2026, 03_04_21 AM.png",
    "advanced safety.png",
    "captains chairs.png",
    "eyesight.png",
    "fold down seating cargo.png",
    "heated seats.png",
    "premium audio.png",
    "price offer.png",
    "shop now.png",
    "symmetrical awd.png",
    "tow hitch.png",
];

#[test]
#[ignore = "set BG_DESTROYER_PRIVATE_BADGE_DIR to the private badge fixture directory"]
fn graphics_method_removes_outer_white_and_preserves_enclosed_white_artwork() {
    let fixture_root = PathBuf::from(
        env::var_os("BG_DESTROYER_PRIVATE_BADGE_DIR")
            .expect("BG_DESTROYER_PRIVATE_BADGE_DIR must point to the private badge fixtures"),
    );
    let mut enclosed_bright_pixels = 0_u64;
    let mut retained_enclosed_bright_pixels = 0_u64;
    let output_root = env::var_os("BG_DESTROYER_PRIVATE_BADGE_OUTPUT_DIR").map(PathBuf::from);
    if let Some(output_root) = &output_root {
        std::fs::create_dir_all(output_root).expect("create private badge output directory");
    }

    for name in BADGE_NAMES {
        let path = fixture_root.join(name);
        let source = decode_image(&path)
            .unwrap_or_else(|error| panic!("could not decode {name}: {error}"))
            .to_rgba8();
        let output = GraphicsBackgroundRemover
            .predict_background_with_options(
                &path,
                50,
                GraphicsRemovalOptions {
                    preserve_enclosed_details: true,
                    matte_refinement: GraphicsMatteRefinement::BackgroundUnmixV3,
                    preserve_original_source: false,
                },
                None,
                &mut |_| {},
            )
            .unwrap_or_else(|error| panic!("could not process {name}: {error}"));
        let output = output.into_rgba();
        if let Some(output_root) = &output_root {
            output
                .save(output_root.join(name))
                .unwrap_or_else(|error| panic!("could not save {name}: {error}"));
        }
        assert_eq!(source.dimensions(), output.dimensions(), "{name}");

        let outer_bright = border_connected_bright(&source);
        let mut dark_pixels = 0_u64;
        let mut retained_dark_pixels = 0_u64;
        let mut removable_outer_pixels = 0_u64;
        let mut removed_outer_pixels = 0_u64;
        let mut badge_enclosed_bright = 0_u64;
        let mut retained_enclosed_bright = 0_u64;
        let mut solid_neutral_dark = 0_u64;
        let mut cleaned_solid_neutral_dark = 0_u64;
        let mut isolated_light_pinholes = 0_u64;
        let mut partial_alpha_levels = std::collections::BTreeSet::new();
        let mut visible_fringe_luma = Vec::new();
        for (index, (source_pixel, output_pixel)) in
            source.pixels().zip(output.pixels()).enumerate()
        {
            assert!(output_pixel[3] <= source_pixel[3], "{name}");
            if source_pixel[3] == 0 {
                assert_eq!(
                    &source_pixel.0[..3],
                    &output_pixel.0[..3],
                    "{name} changed hidden source RGB"
                );
            }
            let source_luma = luma(source_pixel.0);
            if source_luma <= 50.0 && source_pixel[3] > 0 {
                dark_pixels += 1;
                retained_dark_pixels += u64::from(output_pixel[3] >= 200);
            }
            if source_luma >= 230.0 && outer_bright[index] {
                removable_outer_pixels += 1;
                removed_outer_pixels += u64::from(output_pixel[3] <= 16);
            }
            if source_luma >= 230.0 && !outer_bright[index] && source_pixel[3] > 0 {
                badge_enclosed_bright += 1;
                retained_enclosed_bright += u64::from(output_pixel[3] == source_pixel[3]);
            }
            let source_min = source_pixel.0[..3].iter().copied().min().unwrap();
            let source_max = source_pixel.0[..3].iter().copied().max().unwrap();
            if source_luma <= 4.0
                && source_max.saturating_sub(source_min) <= 12
                && source_pixel[3] > 0
            {
                solid_neutral_dark += 1;
                cleaned_solid_neutral_dark +=
                    u64::from(output_pixel.0[..3].iter().all(|channel| *channel <= 4));
            }
            if is_isolated_light_pinhole(&output, index) {
                isolated_light_pinholes += 1;
            }
            if output_pixel[3] > 0 && output_pixel[3] < source_pixel[3] {
                partial_alpha_levels.insert(output_pixel[3]);
                visible_fringe_luma.push(luma(output_pixel.0) * f64::from(output_pixel[3]) / 255.0);
            }
        }

        assert!(dark_pixels > 0, "{name} has no dark artwork");
        assert_eq!(
            retained_dark_pixels, dark_pixels,
            "{name} lost dark artwork"
        );
        assert_eq!(
            cleaned_solid_neutral_dark, solid_neutral_dark,
            "{name} left dotted or translucent pixels in a solid neutral-black mark"
        );
        assert_eq!(
            isolated_light_pinholes, 0,
            "{name} retained isolated light pinholes inside solid artwork"
        );
        assert!(removable_outer_pixels > 0, "{name} has no outer background");
        let outer_recall = removed_outer_pixels as f64 / removable_outer_pixels as f64;
        assert!(
            outer_recall >= 0.995,
            "{name} outer-background removal was {outer_recall:.4}"
        );
        assert!(
            visible_fringe_luma.len() >= 20,
            "{name} did not retain a meaningful antialias edge"
        );
        assert!(
            partial_alpha_levels.len() >= 4,
            "{name} collapsed its edge to too few alpha levels"
        );
        visible_fringe_luma.sort_by(f64::total_cmp);
        let mean = visible_fringe_luma.iter().sum::<f64>() / visible_fringe_luma.len() as f64;
        let p99 = visible_fringe_luma[((visible_fringe_luma.len() - 1) * 99) / 100];
        assert!(mean <= 4.0, "{name} visible-fringe luma mean was {mean:.2}");
        assert!(p99 <= 12.0, "{name} visible-fringe luma p99 was {p99:.2}");
        assert_partial_alpha_is_exterior_connected(&source, &output, name);
        if *name == "premium audio.png" {
            assert_premium_audio_curve_and_markers(&output);
        }
        enclosed_bright_pixels += badge_enclosed_bright;
        retained_enclosed_bright_pixels += retained_enclosed_bright;
    }

    assert!(
        enclosed_bright_pixels > 20_000,
        "private badge corpus did not expose the enclosed-white regression"
    );
    assert!(
        retained_enclosed_bright_pixels > 10_000,
        "private badge corpus did not retain meaningful enclosed-white detail"
    );
}

fn assert_premium_audio_curve_and_markers(output: &image::RgbaImage) {
    assert_eq!(output.dimensions(), (323, 275));
    let marker_regions = [
        (157_u32, 55_u32, 164_u32, 61_u32),
        (123, 67, 132, 75),
        (191, 70, 199, 78),
        (157, 145, 164, 152),
    ];
    for (minimum_x, minimum_y, maximum_x, maximum_y) in marker_regions {
        let retained = (minimum_y..maximum_y).any(|y| {
            (minimum_x..maximum_x).any(|x| {
                let pixel = output.get_pixel(x, y);
                pixel[3] == 255 && luma(pixel.0) >= 80.0
            })
        });
        assert!(
            retained,
            "premium audio lost the intentional marker in {minimum_x},{minimum_y}..{maximum_x},{maximum_y}"
        );
    }

    let mut exterior_levels = std::collections::BTreeSet::new();
    let mut exterior_partial_pixels = 0_usize;
    for y in 0..output.height() {
        for x in 0..output.width() {
            let radius = ((x as f64 - 159.0).powi(2) + (y as f64 - 102.0).powi(2)).sqrt();
            let alpha = output.get_pixel(x, y)[3];
            if radius <= 60.0 {
                assert!(
                    alpha == 0 || alpha == 255,
                    "premium audio retained an inward alpha fade at ({x}, {y})"
                );
            }
            if (61.0..=69.0).contains(&radius) && alpha > 0 && alpha < 255 {
                exterior_levels.insert(alpha);
                exterior_partial_pixels += 1;
            }
        }
    }
    assert!(
        exterior_partial_pixels >= 100,
        "premium audio lost its continuous circular exterior edge"
    );
    assert!(
        exterior_levels.len() >= 8,
        "premium audio circular edge collapsed to {exterior_levels:?}"
    );
}

fn is_isolated_light_pinhole(image: &image::RgbaImage, index: usize) -> bool {
    let width = image.width() as usize;
    let height = image.height() as usize;
    let x = index % width;
    let y = index / width;
    if x == 0 || x + 1 == width || y == 0 || y + 1 == height {
        return false;
    }
    let pixel = image.get_pixel(x as u32, y as u32);
    if pixel[3] < 200 || luma(pixel.0) < 180.0 {
        return false;
    }
    [index - 1, index + 1, index - width, index + width]
        .into_iter()
        .all(|neighbor| {
            let neighbor = image.get_pixel((neighbor % width) as u32, (neighbor / width) as u32);
            neighbor[3] >= 200 && luma(neighbor.0) <= 64.0
        })
}

fn assert_partial_alpha_is_exterior_connected(
    source: &image::RgbaImage,
    output: &image::RgbaImage,
    name: &str,
) {
    let width = output.width() as usize;
    let height = output.height() as usize;
    let mut connected = vec![false; width * height];
    let mut frontier = VecDeque::new();
    let enqueue = |index: usize, connected: &mut [bool], frontier: &mut VecDeque<usize>| {
        let source_alpha = source.as_raw()[index * 4 + 3];
        let output_alpha = output.as_raw()[index * 4 + 3];
        if !connected[index] && output_alpha < source_alpha {
            connected[index] = true;
            frontier.push_back(index);
        }
    };
    for x in 0..width {
        enqueue(x, &mut connected, &mut frontier);
        enqueue((height - 1) * width + x, &mut connected, &mut frontier);
    }
    for y in 1..height.saturating_sub(1) {
        enqueue(y * width, &mut connected, &mut frontier);
        enqueue(y * width + width - 1, &mut connected, &mut frontier);
    }
    while let Some(index) = frontier.pop_front() {
        let x = index % width;
        let y = index / width;
        if x > 0 {
            enqueue(index - 1, &mut connected, &mut frontier);
        }
        if x + 1 < width {
            enqueue(index + 1, &mut connected, &mut frontier);
        }
        if y > 0 {
            enqueue(index - width, &mut connected, &mut frontier);
        }
        if y + 1 < height {
            enqueue(index + width, &mut connected, &mut frontier);
        }
    }
    for (index, is_connected) in connected.iter().enumerate() {
        let source_alpha = source.as_raw()[index * 4 + 3];
        let output_alpha = output.as_raw()[index * 4 + 3];
        if output_alpha > 0 && output_alpha < source_alpha {
            assert!(
                *is_connected,
                "{name} has an inward or enclosed transparency fade at pixel {index}"
            );
        }
    }
}

fn border_connected_bright(image: &image::RgbaImage) -> Vec<bool> {
    let width = image.width() as usize;
    let height = image.height() as usize;
    let mut connected = vec![false; width * height];
    let mut frontier = VecDeque::new();

    for x in 0..width {
        enqueue_bright(image, width, x, &mut connected, &mut frontier);
        enqueue_bright(
            image,
            width,
            (height - 1) * width + x,
            &mut connected,
            &mut frontier,
        );
    }
    for y in 1..height.saturating_sub(1) {
        enqueue_bright(image, width, y * width, &mut connected, &mut frontier);
        enqueue_bright(
            image,
            width,
            y * width + width - 1,
            &mut connected,
            &mut frontier,
        );
    }
    while let Some(index) = frontier.pop_front() {
        let x = index % width;
        let y = index / width;
        if x > 0 {
            enqueue_bright(image, width, index - 1, &mut connected, &mut frontier);
        }
        if x + 1 < width {
            enqueue_bright(image, width, index + 1, &mut connected, &mut frontier);
        }
        if y > 0 {
            enqueue_bright(image, width, index - width, &mut connected, &mut frontier);
        }
        if y + 1 < height {
            enqueue_bright(image, width, index + width, &mut connected, &mut frontier);
        }
    }
    connected
}

fn enqueue_bright(
    image: &image::RgbaImage,
    width: usize,
    index: usize,
    connected: &mut [bool],
    frontier: &mut VecDeque<usize>,
) {
    if !connected[index]
        && image.as_raw()[index * 4 + 3] > 0
        && luma(
            image
                .get_pixel((index % width) as u32, (index / width) as u32)
                .0,
        ) >= 180.0
    {
        connected[index] = true;
        frontier.push_back(index);
    }
}

fn luma(pixel: [u8; 4]) -> f64 {
    0.2126 * f64::from(pixel[0]) + 0.7152 * f64::from(pixel[1]) + 0.0722 * f64::from(pixel[2])
}
