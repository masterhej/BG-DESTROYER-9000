//! Qualification-only AVIF encoder probe.
//!
//! This crate deliberately has no integration with the production workspace.

use ravif::{AlphaColorMode, BitDepth, ColorModel, Encoder, Img, RGBA8};
use rayon::{ThreadPool, ThreadPoolBuilder};
use std::error::Error;
use std::fmt;
use std::sync::OnceLock;

pub const WIDTH: usize = 37;
pub const HEIGHT: usize = 29;
pub const COLOR_QUALITY: f32 = 80.0;
pub const ALPHA_QUALITY: f32 = 100.0;
pub const SPEED: u8 = 10;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum HiddenRgbVariant {
    Primary,
    Alternate,
}

#[derive(Debug)]
pub struct ProbeArtifact {
    pub avif: Vec<u8>,
    pub color_payload_bytes: usize,
    pub alpha_payload_bytes: usize,
}

#[derive(Debug)]
pub enum ProbeError {
    ThreadPool(rayon::ThreadPoolBuildError),
    Encode(ravif::Error),
}

impl fmt::Display for ProbeError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::ThreadPool(error) => write!(formatter, "build private encoder pool: {error}"),
            Self::Encode(error) => write!(formatter, "encode AVIF fixture: {error}"),
        }
    }
}

impl Error for ProbeError {
    fn source(&self) -> Option<&(dyn Error + 'static)> {
        match self {
            Self::ThreadPool(error) => Some(error),
            Self::Encode(error) => Some(error),
        }
    }
}

impl From<rayon::ThreadPoolBuildError> for ProbeError {
    fn from(error: rayon::ThreadPoolBuildError) -> Self {
        Self::ThreadPool(error)
    }
}

impl From<ravif::Error> for ProbeError {
    fn from(error: ravif::Error) -> Self {
        Self::Encode(error)
    }
}

/// Generates a deterministic RGBA fixture with opaque, soft, and dirty transparent
/// pixels. The variants differ only in RGB samples whose alpha is exactly zero.
#[must_use]
pub fn fixture(variant: HiddenRgbVariant) -> Vec<RGBA8> {
    let mut pixels = Vec::with_capacity(WIDTH * HEIGHT);

    for y in 0..HEIGHT {
        for x in 0..WIDTH {
            let alpha = if (x * 5 + y * 3) % 13 == 0 {
                0
            } else if (x * 11 + y * 7) % 17 == 0 {
                255
            } else {
                ((x * 7 + y * 17) % 254 + 1) as u8
            };

            let mut red = (x * 47 + y * 11 + 19) as u8;
            let mut green = (x * 13 + y * 53 + 71) as u8;
            let mut blue = (x * 29 + y * 31 + 137) as u8;

            if alpha == 0 && variant == HiddenRgbVariant::Alternate {
                red ^= 0xff;
                green = green.wrapping_add(113);
                blue = blue.rotate_left(3);
            }

            pixels.push(RGBA8::new(red, green, blue, alpha));
        }
    }

    pixels
}

/// Encodes the frozen qualification fixture using the evaluated narrow AVIF
/// contract. Assembly support and ravif's threading feature are disabled; the
/// unavoidable av-scenechange Rayon dependency is confined to a private pool.
pub fn encode_fixture(variant: HiddenRgbVariant) -> Result<ProbeArtifact, ProbeError> {
    encode_pixels(fixture(variant), AlphaColorMode::UnassociatedDirty)
}

fn encode_pixels(
    pixels: Vec<RGBA8>,
    alpha_mode: AlphaColorMode,
) -> Result<ProbeArtifact, ProbeError> {
    let pool = encoder_pool()?;
    let encoded = pool.install(move || {
        Encoder::new()
            .with_quality(COLOR_QUALITY)
            .with_alpha_quality(ALPHA_QUALITY)
            .with_speed(SPEED)
            .with_bit_depth(BitDepth::Eight)
            .with_internal_color_model(ColorModel::YCbCr)
            .with_alpha_color_mode(alpha_mode)
            .with_num_threads(Some(1))
            .encode_rgba(Img::new(pixels.as_slice(), WIDTH, HEIGHT))
    })?;

    Ok(ProbeArtifact {
        avif: encoded.avif_file,
        color_payload_bytes: encoded.color_byte_size,
        alpha_payload_bytes: encoded.alpha_byte_size,
    })
}

static ENCODER_POOL: OnceLock<ThreadPool> = OnceLock::new();

fn encoder_pool() -> Result<&'static ThreadPool, rayon::ThreadPoolBuildError> {
    if let Some(pool) = ENCODER_POOL.get() {
        return Ok(pool);
    }

    let pool = ThreadPoolBuilder::new()
        .num_threads(1)
        .thread_name(|index| format!("avif-ravif-probe-{index}"))
        .build()?;
    Ok(ENCODER_POOL.get_or_init(|| pool))
}

#[cfg(test)]
mod tests {
    use super::*;
    use png::{BitDepth as PngBitDepth, ColorType, Decoder};
    use sha2::{Digest, Sha256};
    use std::ffi::OsString;
    use std::fs::{self, File};
    use std::io::BufReader;
    use std::path::{Path, PathBuf};
    use std::process::Command;
    use std::sync::atomic::{AtomicU64, Ordering};

    const EXPECTED_RGBA_SHA256: &str =
        "8c87efa7f717f982b3ad18ba6b768aa6b3ce2b59be1397e399f3526af6b04588";
    const EXPECTED_AVIF_SHA256: &str =
        "81ed18da9a9892c5ed78413f6c2e127d6f50e1c6fca9850f222700168dd8ec1d";

    #[test]
    fn generated_fixture_identity_is_frozen() {
        let pixels = fixture(HiddenRgbVariant::Primary);
        assert_eq!(pixels.len(), WIDTH * HEIGHT);
        assert!(pixels.iter().any(|pixel| pixel.a == 0));
        assert!(pixels.iter().any(|pixel| pixel.a == 255));
        assert!(pixels.iter().any(|pixel| pixel.a > 0 && pixel.a < 255));
        assert!(
            pixels
                .iter()
                .any(|pixel| pixel.a == 0 && (pixel.r != 0 || pixel.g != 0 || pixel.b != 0))
        );

        let raw: Vec<u8> = pixels
            .iter()
            .flat_map(|pixel| [pixel.r, pixel.g, pixel.b, pixel.a])
            .collect();
        assert_eq!(sha256(&raw), EXPECTED_RGBA_SHA256);
    }

    #[test]
    fn complete_encode_runs_in_the_private_one_thread_pool() {
        let pool = encoder_pool().expect("private encoder pool");
        assert_eq!(pool.current_num_threads(), 1);
        assert_eq!(pool.install(rayon::current_num_threads), 1);

        // The pinned graph retains real Rayon through rav1e -> av-scenechange,
        // while assembly dependencies stay absent.
        let lock = include_str!("../Cargo.lock");
        assert!(lock.contains("name = \"rayon\"\nversion = \"1.12.0\""));
        assert!(!lock.contains("name = \"nasm-rs\""));
    }

    #[test]
    fn encode_is_deterministic_and_has_frozen_identity() {
        let first = encode_fixture(HiddenRgbVariant::Primary).expect("first encode");
        let second = encode_fixture(HiddenRgbVariant::Primary).expect("second encode");

        assert_eq!(first.avif, second.avif);
        assert_eq!(first.color_payload_bytes, second.color_payload_bytes);
        assert_eq!(first.alpha_payload_bytes, second.alpha_payload_bytes);
        assert!(first.color_payload_bytes > 0);
        assert!(first.alpha_payload_bytes > 0);
        assert_eq!(sha256(&first.avif), EXPECTED_AVIF_SHA256);
    }

    #[test]
    fn encoded_container_declares_expected_still_dimensions_and_alpha() {
        let artifact = encode_fixture(HiddenRgbVariant::Primary).expect("encode fixture");
        let boxes = top_level_boxes(&artifact.avif).expect("valid top-level boxes");

        assert_eq!(boxes[0].kind, *b"ftyp");
        assert_eq!(&boxes[0].payload[0..4], b"avif");
        assert!(boxes.iter().any(|entry| entry.kind == *b"meta"));
        assert!(boxes.iter().any(|entry| entry.kind == *b"mdat"));

        let metadata_end = boxes
            .iter()
            .find(|entry| entry.kind == *b"mdat")
            .expect("mdat")
            .offset;
        let metadata = &artifact.avif[..metadata_end];
        let dimensions = find_ispe_dimensions(metadata);
        // avif-serialize emits one ispe property and associates that property with
        // both the primary and auxiliary-alpha items.
        assert_eq!(dimensions.len(), 1, "shared primary/alpha ispe property");
        assert!(
            dimensions
                .iter()
                .all(|&(width, height)| width == WIDTH as u32 && height == HEIGHT as u32)
        );

        assert!(contains(metadata, b"auxC"));
        assert!(contains(
            metadata,
            b"urn:mpeg:mpegB:cicp:systems:auxiliary:alpha"
        ));
        assert!(!contains(metadata, b"prem"));

        // avif-serialize deliberately omits a redundant colr/nclx property when
        // the encoded description matches its BT.709/sRGB/BT.601/full-range
        // default. The complete artifact hash pins the AV1 sequence header.
        assert!(!contains(metadata, b"colr"));
        assert!(!contains(metadata, b"nclx"));
    }

    #[test]
    fn dirty_mode_keeps_hidden_rgb_observable_to_the_encoder() {
        let primary_pixels = fixture(HiddenRgbVariant::Primary);
        let alternate_pixels = fixture(HiddenRgbVariant::Alternate);

        for (primary, alternate) in primary_pixels.iter().zip(&alternate_pixels) {
            assert_eq!(primary.a, alternate.a);
            if primary.a != 0 {
                assert_eq!(primary, alternate);
            }
        }

        let primary = encode_pixels(primary_pixels, AlphaColorMode::UnassociatedDirty)
            .expect("encode primary hidden RGB");
        let alternate = encode_pixels(alternate_pixels, AlphaColorMode::UnassociatedDirty)
            .expect("encode alternate hidden RGB");

        assert_ne!(
            primary.avif, alternate.avif,
            "changing only fully transparent RGB must affect dirty-alpha color coding"
        );
        assert_eq!(primary.alpha_payload_bytes, alternate.alpha_payload_bytes);
    }

    #[test]
    fn libavif_alpha_round_trip_is_exact_only_when_explicitly_enabled() {
        let Some(avifdec) = explicit_avifdec_path() else {
            eprintln!("BG_DESTROYER_AVIFDEC is unset; external alpha round trip not requested");
            return;
        };

        assert!(
            avifdec.is_file(),
            "BG_DESTROYER_AVIFDEC must name an explicit executable file: {}",
            avifdec.display()
        );
        let version = run_avifdec_version(&avifdec);
        assert!(
            version.contains("Version: 1.4.2"),
            "reference decoder must be libavif 1.4.2, got: {version}"
        );
        eprintln!("reference decoder identity:\n{version}");

        let temp = ProbeTempDir::new();
        let avif_path = temp.path.join("fixture.avif");
        let png_path = temp.path.join("fixture.png");
        let source = fixture(HiddenRgbVariant::Primary);
        let artifact = encode_fixture(HiddenRgbVariant::Primary).expect("encode fixture");
        fs::write(&avif_path, artifact.avif).expect("write temporary AVIF");

        let output = Command::new(&avifdec)
            .args([
                OsString::from("--jobs"),
                OsString::from("1"),
                OsString::from("--depth"),
                OsString::from("8"),
                OsString::from("--png-compress"),
                OsString::from("0"),
                OsString::from("--size-limit"),
                OsString::from((WIDTH * HEIGHT).to_string()),
                OsString::from("--dimension-limit"),
                OsString::from(WIDTH.max(HEIGHT).to_string()),
                OsString::from("--"),
                avif_path.as_os_str().to_owned(),
                png_path.as_os_str().to_owned(),
            ])
            .output()
            .expect("run explicit avifdec path");
        assert!(
            output.status.success(),
            "avifdec failed: {}",
            String::from_utf8_lossy(&output.stderr)
        );

        let (width, height, rgba) = decode_rgba8_png(&png_path);
        assert_eq!((width, height), (WIDTH as u32, HEIGHT as u32));
        assert_eq!(rgba.len(), source.len() * 4);
        let mut changed = 0usize;
        let mut maximum_delta = 0u8;
        for (decoded, expected) in rgba.chunks_exact(4).zip(source) {
            let delta = decoded[3].abs_diff(expected.a);
            if delta != 0 {
                changed += 1;
                maximum_delta = maximum_delta.max(delta);
            }
        }
        assert_eq!(
            changed,
            0,
            "alpha quality 100 changed {changed}/{} samples; maximum absolute delta {maximum_delta}",
            WIDTH * HEIGHT
        );
    }

    fn sha256(bytes: &[u8]) -> String {
        format!("{:x}", Sha256::digest(bytes))
    }

    #[derive(Debug)]
    struct BoxEntry<'a> {
        kind: [u8; 4],
        offset: usize,
        payload: &'a [u8],
    }

    fn top_level_boxes(mut bytes: &[u8]) -> Result<Vec<BoxEntry<'_>>, String> {
        let total_len = bytes.len();
        let mut offset = 0usize;
        let mut boxes = Vec::new();

        while !bytes.is_empty() {
            if bytes.len() < 8 {
                return Err(format!("truncated box header at byte {offset}"));
            }
            let size = u32::from_be_bytes(bytes[0..4].try_into().expect("four bytes")) as usize;
            if size < 8 || size > bytes.len() {
                return Err(format!("invalid box size {size} at byte {offset}"));
            }
            let kind = bytes[4..8].try_into().expect("four-byte box type");
            boxes.push(BoxEntry {
                kind,
                offset,
                payload: &bytes[8..size],
            });
            bytes = &bytes[size..];
            offset = total_len - bytes.len();
        }

        Ok(boxes)
    }

    fn find_ispe_dimensions(bytes: &[u8]) -> Vec<(u32, u32)> {
        bytes
            .windows(4)
            .enumerate()
            .filter_map(|(type_offset, kind)| {
                if kind != b"ispe" || type_offset < 4 || type_offset + 16 > bytes.len() {
                    return None;
                }
                let start = type_offset - 4;
                let size = u32::from_be_bytes(bytes[start..type_offset].try_into().ok()?) as usize;
                if size < 20 || start.checked_add(size)? > bytes.len() {
                    return None;
                }
                let width =
                    u32::from_be_bytes(bytes[type_offset + 8..type_offset + 12].try_into().ok()?);
                let height =
                    u32::from_be_bytes(bytes[type_offset + 12..type_offset + 16].try_into().ok()?);
                Some((width, height))
            })
            .collect()
    }

    fn contains(haystack: &[u8], needle: &[u8]) -> bool {
        !needle.is_empty()
            && haystack
                .windows(needle.len())
                .any(|window| window == needle)
    }

    fn explicit_avifdec_path() -> Option<PathBuf> {
        std::env::var_os("BG_DESTROYER_AVIFDEC")
            .filter(|value| !value.is_empty())
            .map(PathBuf::from)
    }

    fn run_avifdec_version(path: &Path) -> String {
        let output = Command::new(path)
            .arg("--version")
            .output()
            .expect("run avifdec --version");
        assert!(output.status.success(), "avifdec --version failed");
        format!(
            "{}{}",
            String::from_utf8_lossy(&output.stdout),
            String::from_utf8_lossy(&output.stderr)
        )
    }

    fn decode_rgba8_png(path: &Path) -> (u32, u32, Vec<u8>) {
        let decoder = Decoder::new(BufReader::new(File::open(path).expect("open decoded PNG")));
        let mut reader = decoder.read_info().expect("read decoded PNG header");
        let mut bytes = vec![0; reader.output_buffer_size().expect("bounded PNG buffer")];
        let info = reader.next_frame(&mut bytes).expect("decode PNG frame");
        assert_eq!(info.color_type, ColorType::Rgba);
        assert_eq!(info.bit_depth, PngBitDepth::Eight);
        bytes.truncate(info.buffer_size());
        (info.width, info.height, bytes)
    }

    static NEXT_TEMP_ID: AtomicU64 = AtomicU64::new(0);

    struct ProbeTempDir {
        path: PathBuf,
    }

    impl ProbeTempDir {
        fn new() -> Self {
            let id = NEXT_TEMP_ID.fetch_add(1, Ordering::Relaxed);
            let path = std::env::temp_dir().join(format!(
                "bg-destroyer-avif-ravif-probe-{}-{id}",
                std::process::id()
            ));
            fs::create_dir(&path).expect("create isolated probe directory");
            Self { path }
        }
    }

    impl Drop for ProbeTempDir {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.path);
        }
    }
}
