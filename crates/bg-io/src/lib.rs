//! Filesystem boundary: supported-image discovery, collision-safe names, and
//! atomic, format-specific image persistence.

use std::{
    collections::HashSet,
    ffi::{OsStr, OsString},
    fs,
    io::{BufWriter, Write},
    path::{Path, PathBuf},
};

use bg_core::{EncodeStage, ImageCandidate, PngCompression, RgbColor};
use image::{
    ExtendedColorType, ImageEncoder, ImageError, ImageFormat, Rgb, RgbImage, RgbaImage,
    codecs::{
        bmp::BmpEncoder,
        jpeg::JpegEncoder,
        png::{CompressionType, FilterType as PngFilterType, PngEncoder},
        webp::WebPEncoder,
    },
    error::EncodingError,
};
use tempfile::NamedTempFile;
use thiserror::Error;
use walkdir::WalkDir;

const SUPPORTED_EXTENSIONS: &[&str] = &["bmp", "jpeg", "jpg", "png", "tif", "tiff", "webp"];

#[derive(Debug, Error)]
pub enum IoError {
    #[error("no parent directory exists for {0}")]
    MissingParent(PathBuf),
    #[error("failed to inspect {path}: {source}")]
    Inspect {
        path: PathBuf,
        #[source]
        source: std::io::Error,
    },
    #[error("failed to write {path}: {source}")]
    Write {
        path: PathBuf,
        #[source]
        source: std::io::Error,
    },
    #[error("failed to encode {path}: {source}")]
    Encode {
        path: PathBuf,
        #[source]
        source: image::ImageError,
    },
    #[error("atomic persistence was rejected before the temporary output was published")]
    PersistAborted,
    #[error("output extension must contain only lowercase ASCII letters and numbers")]
    InvalidExtension,
}

pub fn is_supported_image(path: &Path) -> bool {
    path.is_file()
        && path
            .extension()
            .and_then(|extension| extension.to_str())
            .is_some_and(|extension| {
                SUPPORTED_EXTENSIONS.contains(&extension.to_ascii_lowercase().as_str())
            })
}

/// Expands files and directories without following symlinks. Invalid and
/// unsupported entries are ignored so one bad drop does not poison the batch.
pub fn discover_images(paths: &[PathBuf], recursive: bool) -> Vec<ImageCandidate> {
    let mut seen = HashSet::new();
    let mut images = Vec::new();

    for input in paths {
        if input.is_file() {
            push_candidate(input, &mut seen, &mut images);
            continue;
        }
        if !input.is_dir() {
            continue;
        }

        let walker = if recursive {
            WalkDir::new(input)
        } else {
            WalkDir::new(input).max_depth(1)
        };

        for entry in walker
            .follow_links(false)
            .into_iter()
            .filter_map(Result::ok)
        {
            push_candidate(entry.path(), &mut seen, &mut images);
        }
    }

    images.sort_by(|left, right| left.path.cmp(&right.path));
    images
}

fn push_candidate(path: &Path, seen: &mut HashSet<PathBuf>, images: &mut Vec<ImageCandidate>) {
    if !is_supported_image(path) {
        return;
    }
    let identity = path.canonicalize().unwrap_or_else(|_| path.to_path_buf());
    if seen.insert(identity)
        && let Ok(candidate) = ImageCandidate::from_path(path.to_path_buf())
    {
        images.push(candidate);
    }
}

pub fn plan_output_path(
    input: &Path,
    output_directory: Option<&Path>,
    suffix: &str,
    overwrite: bool,
) -> Result<PathBuf, IoError> {
    plan_output_path_with_extension(input, output_directory, suffix, "png", overwrite)
}

pub fn plan_output_path_with_extension(
    input: &Path,
    output_directory: Option<&Path>,
    suffix: &str,
    extension: &str,
    overwrite: bool,
) -> Result<PathBuf, IoError> {
    if extension.is_empty()
        || !extension
            .bytes()
            .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit())
    {
        return Err(IoError::InvalidExtension);
    }
    let directory = output_directory
        .map(Path::to_path_buf)
        .or_else(|| input.parent().map(Path::to_path_buf))
        .ok_or_else(|| IoError::MissingParent(input.to_path_buf()))?;
    let stem = input.file_stem().unwrap_or_else(|| OsStr::new("image"));
    let desired = directory.join(output_filename(stem, suffix, None, extension));

    if overwrite || !desired.exists() {
        return Ok(desired);
    }

    for index in 1..=10_000 {
        let index = index.to_string();
        let candidate = directory.join(output_filename(stem, suffix, Some(&index), extension));
        if !candidate.exists() {
            return Ok(candidate);
        }
    }

    let nonce = uuid_like_nonce();
    Ok(directory.join(output_filename(stem, suffix, Some(&nonce), extension)))
}

fn output_filename(
    stem: &OsStr,
    suffix: &str,
    discriminator: Option<&str>,
    extension: &str,
) -> OsString {
    let mut filename = stem.to_os_string();
    filename.push(suffix);
    if let Some(discriminator) = discriminator {
        filename.push("_");
        filename.push(discriminator);
    }
    filename.push(".");
    filename.push(extension);
    filename
}

fn uuid_like_nonce() -> String {
    use std::time::{SystemTime, UNIX_EPOCH};
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos()
        .to_string()
}

/// Encodes to a sibling temporary file, flushes it, then persists it at the
/// final name. The destination is never left half-written.
pub fn write_png_atomic(
    image: &RgbaImage,
    destination: &Path,
    overwrite: bool,
) -> Result<(), IoError> {
    write_image_atomic(image, destination, &EncodeStage::TransparentPng, overwrite).map(|_| ())
}

/// Encodes to a sibling temporary file, flushes and syncs it, then persists it
/// at the final name. The destination is never left half-written. Metadata is
/// intentionally absent because every currently representable policy is
/// `strip`.
pub fn write_image_atomic(
    image: &RgbaImage,
    destination: &Path,
    encode: &EncodeStage,
    overwrite: bool,
) -> Result<u64, IoError> {
    write_image_atomic_with_progress(image, destination, encode, overwrite, || Ok(()))
}

/// Equivalent to [`write_image_atomic`], with a single truthful boundary just
/// before the sibling temporary file is persisted at the final name. The
/// callback can reject publication after encoding and syncing; in that case the
/// sibling temporary is dropped and no final output is created.
pub fn write_image_atomic_with_progress(
    image: &RgbaImage,
    destination: &Path,
    encode: &EncodeStage,
    overwrite: bool,
    mut before_persist: impl FnMut() -> Result<(), IoError>,
) -> Result<u64, IoError> {
    let parent = destination
        .parent()
        .ok_or_else(|| IoError::MissingParent(destination.to_path_buf()))?;
    fs::create_dir_all(parent).map_err(|source| IoError::Write {
        path: parent.to_path_buf(),
        source,
    })?;

    let mut temporary = NamedTempFile::new_in(parent).map_err(|source| IoError::Write {
        path: destination.to_path_buf(),
        source,
    })?;
    {
        let mut writer = BufWriter::new(temporary.as_file_mut());
        encode_image(image, encode, &mut writer).map_err(|source| IoError::Encode {
            path: destination.to_path_buf(),
            source,
        })?;
        writer.flush().map_err(|source| IoError::Write {
            path: destination.to_path_buf(),
            source,
        })?;
    }
    temporary
        .as_file_mut()
        .sync_all()
        .map_err(|source| IoError::Write {
            path: destination.to_path_buf(),
            source,
        })?;

    let encoded_bytes = temporary
        .as_file()
        .metadata()
        .map_err(|source| IoError::Write {
            path: destination.to_path_buf(),
            source,
        })?
        .len();
    before_persist()?;
    let persisted = if overwrite {
        temporary.persist(destination)
    } else {
        temporary.persist_noclobber(destination)
    };
    persisted.map_err(|error| IoError::Write {
        path: destination.to_path_buf(),
        source: error.error,
    })?;
    Ok(encoded_bytes)
}

fn encode_image(
    image: &RgbaImage,
    encode: &EncodeStage,
    writer: &mut (impl Write + std::io::Seek),
) -> Result<(), image::ImageError> {
    let width = image.width();
    let height = image.height();
    match encode {
        EncodeStage::TransparentPng => PngEncoder::new(writer).write_image(
            image.as_raw(),
            width,
            height,
            ExtendedColorType::Rgba8,
        ),
        EncodeStage::Png { compression, .. } => {
            let compression = match compression {
                PngCompression::Fast => CompressionType::Fast,
                PngCompression::Balanced => CompressionType::Default,
                PngCompression::Smallest => CompressionType::Best,
            };
            PngEncoder::new_with_quality(writer, compression, PngFilterType::Adaptive).write_image(
                image.as_raw(),
                width,
                height,
                ExtendedColorType::Rgba8,
            )
        }
        EncodeStage::Jpeg {
            quality,
            background,
            ..
        } => {
            let flattened = flatten_over_color(image, *background);
            JpegEncoder::new_with_quality(writer, *quality).write_image(
                flattened.as_raw(),
                width,
                height,
                ExtendedColorType::Rgb8,
            )
        }
        EncodeStage::Webp { .. } => WebPEncoder::new_lossless(writer).write_image(
            image.as_raw(),
            width,
            height,
            ExtendedColorType::Rgba8,
        ),
        EncodeStage::Bmp { .. } => BmpEncoder::new(writer).write_image(
            image.as_raw(),
            width,
            height,
            ExtendedColorType::Rgba8,
        ),
        EncodeStage::Tiff { .. } => encode_tiff_rgba(image, writer),
    }
}

/// Writes straight RGBA and explicitly identifies the fourth TIFF sample as
/// unassociated alpha. `image` 0.25.10's convenience TIFF wrapper writes four
/// samples without this required tag, which leaves independent readers free to
/// treat alpha as an unspecified extra channel.
fn encode_tiff_rgba(
    image: &RgbaImage,
    writer: &mut (impl Write + std::io::Seek),
) -> Result<(), ImageError> {
    let mut encoder = tiff::encoder::TiffEncoder::new(writer).map_err(tiff_encode_error)?;
    let mut image_encoder = encoder
        .new_image::<tiff::encoder::colortype::RGB8>(image.width(), image.height())
        .map_err(tiff_encode_error)?;
    image_encoder
        .extra_samples(&[tiff::tags::ExtraSamples::UnassociatedAlpha])
        .map_err(tiff_encode_error)?;
    image_encoder
        .write_data(image.as_raw())
        .map_err(tiff_encode_error)
}

fn tiff_encode_error(error: tiff::TiffError) -> ImageError {
    ImageError::Encoding(EncodingError::new(ImageFormat::Tiff.into(), error))
}

/// Flattens straight-alpha sRGB over an opaque sRGB color in linear light.
fn flatten_over_color(image: &RgbaImage, background: RgbColor) -> RgbImage {
    let background = [
        srgb_to_linear(background.red),
        srgb_to_linear(background.green),
        srgb_to_linear(background.blue),
    ];
    RgbImage::from_fn(image.width(), image.height(), |x, y| {
        let pixel = image.get_pixel(x, y).0;
        if pixel[3] == u8::MAX {
            return Rgb([pixel[0], pixel[1], pixel[2]]);
        }
        if pixel[3] == 0 {
            return Rgb([
                linear_to_srgb(background[0]),
                linear_to_srgb(background[1]),
                linear_to_srgb(background[2]),
            ]);
        }
        let alpha = f32::from(pixel[3]) / 255.0;
        Rgb(std::array::from_fn(|channel| {
            linear_to_srgb(
                srgb_to_linear(pixel[channel]).mul_add(alpha, background[channel] * (1.0 - alpha)),
            )
        }))
    })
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

#[cfg(test)]
mod tests {
    use super::*;
    use bg_core::MetadataPolicy;

    #[test]
    fn extensions_are_case_insensitive() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("photo.JPEG");
        fs::write(&path, b"not decoded during discovery").unwrap();
        assert!(is_supported_image(&path));
    }

    #[test]
    fn output_collisions_get_a_stable_suffix() {
        let directory = tempfile::tempdir().unwrap();
        let input = directory.path().join("cat.jpg");
        fs::write(&input, []).unwrap();
        fs::write(directory.path().join("cat_no_bg.png"), []).unwrap();
        let path = plan_output_path(&input, None, "_no_bg", false).unwrap();
        assert_eq!(path.file_name().unwrap(), "cat_no_bg_1.png");
    }

    #[test]
    fn png_write_is_decodable() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("out.png");
        let image = RgbaImage::from_pixel(2, 3, image::Rgba([1, 2, 3, 4]));
        write_png_atomic(&image, &path, false).unwrap();
        assert_eq!(image::open(path).unwrap().to_rgba8(), image);
    }

    #[test]
    fn persist_guard_drops_a_synced_temporary_without_publishing_an_output() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("out.png");
        let image = RgbaImage::from_pixel(2, 3, image::Rgba([1, 2, 3, 4]));

        let error = write_image_atomic_with_progress(
            &image,
            &path,
            &EncodeStage::TransparentPng,
            false,
            || Err(IoError::PersistAborted),
        )
        .unwrap_err();

        assert!(matches!(error, IoError::PersistAborted));
        assert!(!path.exists());
        assert_eq!(fs::read_dir(directory.path()).unwrap().count(), 0);
    }

    #[test]
    fn every_png_effort_preset_is_pixel_identical() {
        let directory = tempfile::tempdir().unwrap();
        let image = RgbaImage::from_fn(37, 29, |x, y| {
            image::Rgba([
                ((x * 17 + y * 3) % 256) as u8,
                ((x * 5 + y * 19) % 256) as u8,
                ((x * 11 + y * 7) % 256) as u8,
                ((x * 13 + y * 23) % 256) as u8,
            ])
        });

        for compression in [
            PngCompression::Fast,
            PngCompression::Balanced,
            PngCompression::Smallest,
        ] {
            let path = directory.path().join(format!("{compression:?}.png"));
            write_image_atomic(
                &image,
                &path,
                &EncodeStage::Png {
                    compression,
                    metadata: MetadataPolicy::Strip,
                },
                false,
            )
            .unwrap();
            assert_eq!(
                image::open(path).unwrap().to_rgba8(),
                image,
                "PNG {compression:?} changed pixels"
            );
        }
    }

    #[test]
    fn no_clobber_write_preserves_an_existing_file() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("out.png");
        fs::write(&path, b"existing").unwrap();
        let image = RgbaImage::from_pixel(1, 1, image::Rgba([1, 2, 3, 4]));
        assert!(write_png_atomic(&image, &path, false).is_err());
        assert_eq!(fs::read(path).unwrap(), b"existing");
    }

    #[test]
    fn every_release_format_encodes_to_a_decodable_file() {
        let directory = tempfile::tempdir().unwrap();
        let mut image = RgbaImage::from_pixel(8, 6, image::Rgba([20, 40, 60, 255]));
        image.put_pixel(0, 0, image::Rgba([200, 100, 50, 0]));
        image.put_pixel(1, 0, image::Rgba([200, 100, 50, 128]));
        let encoders = [
            EncodeStage::Png {
                compression: PngCompression::Balanced,
                metadata: MetadataPolicy::Strip,
            },
            EncodeStage::Jpeg {
                quality: 90,
                background: RgbColor::default(),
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

        for encode in encoders {
            let path = directory
                .path()
                .join(format!("output.{}", encode.extension()));
            let bytes = write_image_atomic(&image, &path, &encode, false).unwrap();
            assert!(bytes > 0, "empty {} output", encode.display_name());
            let decoded = image::open(&path).unwrap().to_rgba8();
            assert_eq!(decoded.dimensions(), image.dimensions());
            if encode.preserves_alpha() {
                assert_eq!(decoded.get_pixel(0, 0).0[3], 0, "{encode:?}");
                assert_eq!(decoded.get_pixel(1, 0).0[3], 128, "{encode:?}");
            } else {
                assert_eq!(decoded.get_pixel(0, 0).0[3], 255);
            }
        }
    }

    #[test]
    fn tiff_declares_straight_alpha_as_an_unassociated_extra_sample() {
        use std::{fs::File, io::BufReader};
        use tiff::{decoder::DecodingResult, tags::Tag};

        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("alpha.tiff");
        let mut image = RgbaImage::from_pixel(3, 2, image::Rgba([20, 40, 60, 255]));
        image.put_pixel(0, 0, image::Rgba([200, 100, 50, 0]));
        image.put_pixel(1, 0, image::Rgba([90, 80, 70, 128]));
        let encode = EncodeStage::Tiff {
            metadata: MetadataPolicy::Strip,
        };

        write_image_atomic(&image, &path, &encode, false).unwrap();

        let mut decoder = tiff::decoder::Decoder::new(BufReader::new(File::open(&path).unwrap()))
            .expect("open production TIFF");
        assert_eq!(decoder.get_tag_u16_vec(Tag::BitsPerSample).unwrap(), [8; 4]);
        assert_eq!(decoder.get_tag_u32(Tag::SamplesPerPixel).unwrap(), 4);
        assert_eq!(decoder.get_tag_u16_vec(Tag::ExtraSamples).unwrap(), [2]);
        assert_eq!(decoder.colortype().unwrap(), tiff::ColorType::RGBA(8));
        match decoder.read_image().unwrap() {
            DecodingResult::U8(pixels) => assert_eq!(pixels, image.as_raw().as_slice()),
            result => panic!("unexpected TIFF sample type: {result:?}"),
        }
    }

    #[test]
    fn bmp_rgba_uses_a_v4_header_and_explicit_alpha_mask() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("alpha.bmp");
        let image = RgbaImage::from_pixel(2, 1, image::Rgba([20, 40, 60, 128]));

        write_image_atomic(
            &image,
            &path,
            &EncodeStage::Bmp {
                metadata: MetadataPolicy::Strip,
            },
            false,
        )
        .unwrap();

        let bytes = fs::read(&path).unwrap();
        let u16_at = |offset| u16::from_le_bytes(bytes[offset..offset + 2].try_into().unwrap());
        let u32_at = |offset| u32::from_le_bytes(bytes[offset..offset + 4].try_into().unwrap());
        assert_eq!(&bytes[..2], b"BM");
        assert_eq!(u32_at(10), 14 + 108, "unexpected pixel-data offset");
        assert_eq!(u32_at(14), 108, "not a BITMAPV4HEADER");
        assert_eq!(u16_at(28), 32, "not 32-bit BGRA");
        assert_eq!(u32_at(30), 3, "not BI_BITFIELDS");
        assert_eq!(u32_at(54), 0x00ff_0000, "red mask");
        assert_eq!(u32_at(58), 0x0000_ff00, "green mask");
        assert_eq!(u32_at(62), 0x0000_00ff, "blue mask");
        assert_eq!(u32_at(66), 0xff00_0000, "alpha mask");
        assert_eq!(u32_at(70), 0x7352_4742, "not calibrated as sRGB");
        assert_eq!(image::open(&path).unwrap().to_rgba8(), image);
    }

    #[test]
    fn jpeg_flattening_uses_custom_matte_and_linear_light_at_alpha_endpoints() {
        let matte = RgbColor {
            red: 255,
            green: 0,
            blue: 0,
        };
        let mut image = RgbaImage::new(3, 1);
        image.put_pixel(0, 0, image::Rgba([1, 220, 99, 0]));
        image.put_pixel(1, 0, image::Rgba([12, 34, 56, 255]));
        image.put_pixel(2, 0, image::Rgba([0, 0, 0, 128]));

        let flattened = flatten_over_color(&image, matte);

        assert_eq!(flattened.get_pixel(0, 0).0, [255, 0, 0]);
        assert_eq!(flattened.get_pixel(1, 0).0, [12, 34, 56]);
        let semitransparent = flattened.get_pixel(2, 0).0;
        assert!((187..=188).contains(&semitransparent[0]));
        assert_eq!(&semitransparent[1..], [0, 0]);
    }

    #[test]
    fn encoded_jpeg_matches_the_explicit_linear_light_matte_with_tolerance() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("matte.jpg");
        let matte = RgbColor {
            red: 10,
            green: 120,
            blue: 240,
        };
        let image = RgbaImage::from_fn(96, 32, |x, _| match x {
            0..=31 => image::Rgba([250, 1, 2, 0]),
            32..=63 => image::Rgba([220, 30, 60, 255]),
            _ => image::Rgba([0, 0, 0, 128]),
        });
        let expected = flatten_over_color(&image, matte);

        write_image_atomic(
            &image,
            &path,
            &EncodeStage::Jpeg {
                quality: 100,
                background: matte,
                metadata: MetadataPolicy::Strip,
            },
            false,
        )
        .unwrap();

        let decoded = image::open(path).unwrap().to_rgb8();
        for x in [16, 48, 80] {
            let actual = decoded.get_pixel(x, 16).0;
            let expected = expected.get_pixel(x, 16).0;
            for channel in 0..3 {
                assert!(
                    actual[channel].abs_diff(expected[channel]) <= 3,
                    "JPEG pixel {x}, channel {channel}: actual {actual:?}, expected {expected:?}"
                );
            }
        }
    }

    #[test]
    fn output_extension_cannot_escape_the_destination() {
        let directory = tempfile::tempdir().unwrap();
        let input = directory.path().join("input.png");
        fs::write(&input, []).unwrap();
        for extension in ["", "../jpg", "JPG", "tar.gz"] {
            assert!(matches!(
                plan_output_path_with_extension(&input, None, "_out", extension, false),
                Err(IoError::InvalidExtension)
            ));
        }
    }

    #[cfg(unix)]
    #[test]
    fn output_planning_preserves_a_non_utf8_source_stem() {
        use std::os::unix::ffi::{OsStrExt, OsStringExt};

        let directory = tempfile::tempdir().unwrap();
        let input_name = OsString::from_vec(b"ph\x80oto.png".to_vec());
        let input = directory.path().join(input_name);
        // APFS on macOS rejects non-UTF-8 filenames with EILSEQ; planning still
        // preserves raw Unix bytes without requiring the input file to exist.
        #[cfg(not(target_os = "macos"))]
        fs::write(&input, []).unwrap();

        let output = plan_output_path_with_extension(&input, None, "_out", "webp", false)
            .expect("plan non-UTF8 output");

        assert_eq!(
            output.file_name().unwrap().as_bytes(),
            b"ph\x80oto_out.webp"
        );
    }
}
