//! Qualification-only cross-binding of the direct libavif/libaom encoder to
//! the separate project-owned bounded libavif/dav1d decoder entry point.
//!
//! This crate deliberately has no production-workspace, schema, IPC, UI,
//! persistence, corpus-runner, or promotion integration.

#![forbid(unsafe_code)]

use sha2::{Digest, Sha256};
use std::error::Error;
use std::fmt;

pub const CONTRACT_ID: &str = "bgd-avif-cross-binding-diagnostic-v1";
pub const REQUIRED_DECODER_PROFILE: &str = "combined-candidate-v1";
pub const FIXTURE_WIDTH: u32 = 37;
pub const FIXTURE_HEIGHT: u32 = 29;
pub const FIRST_QUALITY: u8 = 1;
pub const LAST_QUALITY: u8 = 100;
pub const QUALITY_COUNT: usize = (LAST_QUALITY - FIRST_QUALITY + 1) as usize;
pub const QUALITY_100_MAXIMUM_CHANNEL_DELTA: u8 = 2;
pub const QUALITY_100_MAXIMUM_ABSOLUTE_ERROR_SUM: u64 = 2_048;
pub const REQUIRED_ALPHA_QUALITY: u8 = 100;
pub const REQUIRED_SPEED: u8 = 10;
pub const REQUIRED_WORKERS: u8 = 1;

const COMBINED_SOURCE_INPUT_SET_SHA256: &str =
    "5c171a32438de2a120078fa431fb214f6bb04a8e0ac1352c0ba26430da9fa573";
const COMBINED_LIBAVIF_SHA256: &str =
    "d5833a0d282d5b6c3439b9b834c26de3e0368e84eacaa841d7b5981caac6a9d7";
const DAV1D_SHA256: &str = "8411d093b320d1c9098b2cc6cdc80f3ff5578b78dc3a5a692bff153658af3df5";
const AOM_SHA256: &str = "9a1c2a1f763ad7eb9f874895142a514998bd40ca75b5b3dc2820d3a217a901d4";
const CODEC_INVENTORY: &str = "dav1d [dec]:1.5.3, aom [enc]:v3.14.1";
const LIBAVIF_VERSION: &str = "1.4.2";
const AOM_DIRECT_VERSION: &str = "v3.14.1";
const ENCODER_BACKEND: &str = "aom";
const DECODER_BACKEND: &str = "dav1d";
const LIBAVIF_HEADER_SHA256: &str =
    "43ec2563fcc739a4d5ca18e22f74bc15e76a11f8c9a82bd7e1ee572bff7afc04";
const AOM_CODEC_HEADER_SHA256: &str =
    "2771dcd2e2250a130821b5742cf188109487784b032f1c3500650cf587809f82";
const AOM_IMAGE_HEADER_SHA256: &str =
    "3780cbb28a68b78d78643ea15b217f86f2c87647d78c644ebeedc105d8c77cf5";
const AOM_INTEGER_HEADER_SHA256: &str =
    "9af5a90e9cfd1290e2b763647efc7abdb1ad3113382986fcfa300f23176bb106";
const ENCODER_SHIM_C_SHA256: &str =
    "53b2de1485645253b8aa28270721c4e0d81ca1ea47310b032ab1f1ec6162095a";
const ENCODER_SHIM_HEADER_SHA256: &str =
    "bb289ae01e8bbd9b78d612b9e50401788ecba831943ce548133cf399839cfe5e";
const COMPILER_SHA256: &str = "968a5cf67c518bbdaa34943da63f469bff2821f0453946375c76fc03f8cf691e";
const ARCHIVER_SHA256: &str = "137630253ba0e8574753b71aee4940d6037df4cfd0fd7aefaf198c9ace6b8aed";
const RANLIB_SHA256: &str = "b3ccd88d1c4bbeff5612a8bd0be6fd6bb09c2fcf1f717350fb5f04787c70bc8e";
#[cfg(test)]
const EXPECTED_SOURCE_RGBA_SHA256: &str =
    "a21c5973147d2e49a3d869549d2f3a81ff3a3e56b09a742448920b847a31d9d8";
#[cfg(test)]
const EXPECTED_SOURCE_ALPHA_SHA256: &str =
    "d4adaf662ddeb1849917cc8ced03a6a5023020400e5115a01454ac31ab34d6ed";
#[cfg(test)]
const EXPECTED_DIAGNOSTIC_SHA256: &str =
    "6a1c402d68e694b2cf648ccfd4b149fd8660f0501ddf97e5014ea52828646748";

const _: () = {
    assert!(encoder::MAX_DIMENSION == decoder::MAX_DIMENSION);
    assert!(encoder::MAX_PIXELS == decoder::MAX_PIXELS as u64);
    assert!(encoder::MAX_OUTPUT_BYTES == decoder::MAX_ENCODED_BYTES);
    assert!(encoder::FIXED_ALPHA_QUALITY == REQUIRED_ALPHA_QUALITY);
    assert!(encoder::FIXED_SPEED == REQUIRED_SPEED);
    assert!(encoder::FIXED_WORKERS == REQUIRED_WORKERS);
};

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct CrossNativeIdentity {
    pub decoder_profile: &'static str,
    pub decoder_source_input_set_sha256: &'static str,
    pub libavif_version: String,
    pub aom_direct_version: String,
    pub encoder_backend: String,
    pub decoder_backend: String,
    pub libavif_archive_sha256: &'static str,
    pub dav1d_archive_sha256: &'static str,
    pub aom_archive_sha256: &'static str,
    pub encoder_libavif_header_sha256: &'static str,
    pub encoder_aom_codec_header_sha256: &'static str,
    pub encoder_aom_image_header_sha256: &'static str,
    pub encoder_aom_integer_header_sha256: &'static str,
    pub encoder_shim_c_sha256: &'static str,
    pub encoder_shim_header_sha256: &'static str,
    pub compiler_sha256: &'static str,
    pub archiver_sha256: &'static str,
    pub ranlib_sha256: &'static str,
    pub codec_versions: String,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct AlphaPopulation {
    pub minimum: u8,
    pub maximum: u8,
    pub level_count: u16,
    pub transparent_pixels: u32,
    pub partial_pixels: u32,
    pub opaque_pixels: u32,
    pub dirty_transparent_pixels: u32,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct RgbComparisonFacts {
    pub changed_pixels: u32,
    pub changed_channels: u32,
    pub maximum_channel_delta: u8,
    pub absolute_error_sum: u64,
    pub decoded_nonzero_hidden_rgb_pixels: u32,
    pub hidden_rgb_maximum_channel_delta: u8,
    pub hidden_rgb_absolute_error_sum: u64,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct QualityRoundTripFacts {
    pub quality: u8,
    pub encoded_bytes: usize,
    pub container_sha256: String,
    pub rgb: RgbComparisonFacts,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct SweepFacts {
    pub contract_id: &'static str,
    pub width: u32,
    pub height: u32,
    pub source_rgba_sha256: String,
    pub source_alpha_sha256: String,
    pub source_alpha: AlphaPopulation,
    pub native_identity: CrossNativeIdentity,
    pub qualities: Vec<QualityRoundTripFacts>,
    /// A diagnostic fingerprint over the source facts plus all 100 ordered
    /// container hashes, encoded sizes, and RGB comparison facts. It is not a
    /// codec-run-v1 attestation or promotion artifact.
    pub diagnostic_sha256: String,
}

#[derive(Debug)]
pub enum ProbeError {
    NativeIdentity {
        field: &'static str,
        expected: String,
        actual: String,
    },
    FixtureAllocation {
        bytes: usize,
    },
    FactsAllocation {
        entries: usize,
    },
    Encode {
        quality: u8,
        source: encoder::EncodeError,
    },
    Decode {
        quality: u8,
        source: decoder::DecodeError,
    },
    EncoderFact {
        quality: u8,
        field: &'static str,
        expected: String,
        actual: String,
    },
    DimensionMismatch {
        quality: u8,
        expected_width: u32,
        expected_height: u32,
        actual_width: u32,
        actual_height: u32,
    },
    DecodedLength {
        quality: u8,
        expected: usize,
        actual: usize,
    },
    AlphaMismatch {
        quality: u8,
        pixel_index: usize,
        expected: u8,
        actual: u8,
    },
    DecoderFact {
        quality: u8,
        field: &'static str,
        expected: String,
        actual: String,
    },
    ArithmeticOverflow {
        quality: u8,
        field: &'static str,
    },
}

impl fmt::Display for ProbeError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::NativeIdentity {
                field,
                expected,
                actual,
            } => write!(
                formatter,
                "cross-binding native identity mismatch for {field}: expected {expected}, got {actual}"
            ),
            Self::FixtureAllocation { bytes } => {
                write!(
                    formatter,
                    "cannot allocate {bytes} bytes for the fixed fixture"
                )
            }
            Self::FactsAllocation { entries } => {
                write!(formatter, "cannot allocate {entries} quality fact entries")
            }
            Self::Encode { quality, source } => {
                write!(
                    formatter,
                    "quality {quality} candidate encode failed: {source}"
                )
            }
            Self::Decode { quality, source } => write!(
                formatter,
                "quality {quality} bounded decoder entry point rejected candidate bytes: {source}"
            ),
            Self::EncoderFact {
                quality,
                field,
                expected,
                actual,
            } => write!(
                formatter,
                "quality {quality} encoder fact mismatch for {field}: expected {expected}, got {actual}"
            ),
            Self::DimensionMismatch {
                quality,
                expected_width,
                expected_height,
                actual_width,
                actual_height,
            } => write!(
                formatter,
                "quality {quality} decoded dimensions {actual_width}x{actual_height}; expected {expected_width}x{expected_height}"
            ),
            Self::DecodedLength {
                quality,
                expected,
                actual,
            } => write!(
                formatter,
                "quality {quality} decoded RGBA length {actual}; expected {expected}"
            ),
            Self::AlphaMismatch {
                quality,
                pixel_index,
                expected,
                actual,
            } => write!(
                formatter,
                "quality {quality} changed alpha at pixel {pixel_index}: expected {expected}, got {actual}"
            ),
            Self::DecoderFact {
                quality,
                field,
                expected,
                actual,
            } => write!(
                formatter,
                "quality {quality} decoder fact mismatch for {field}: expected {expected}, got {actual}"
            ),
            Self::ArithmeticOverflow { quality, field } => write!(
                formatter,
                "quality {quality} overflowed the bounded {field} comparison"
            ),
        }
    }
}

impl Error for ProbeError {
    fn source(&self) -> Option<&(dyn Error + 'static)> {
        match self {
            Self::Encode { source, .. } => Some(source),
            Self::Decode { source, .. } => Some(source),
            _ => None,
        }
    }
}

/// Runs the fixed, in-memory dirty-alpha fixture through every candidate color
/// quality. Each candidate container is passed directly to the separate public
/// bounded decoder entry point, and only compact facts survive each iteration.
pub fn run_all_qualities() -> Result<SweepFacts, ProbeError> {
    let native_identity = verify_native_identity()?;
    let source = fixture()?;
    let expected_rgba_bytes = source.len();
    let source_rgba_sha256 = sha256_hex(&source);
    let (source_alpha_sha256, source_alpha) = alpha_facts(&source);

    let mut qualities = Vec::new();
    qualities
        .try_reserve_exact(QUALITY_COUNT)
        .map_err(|_| ProbeError::FactsAllocation {
            entries: QUALITY_COUNT,
        })?;

    let mut diagnostic = Sha256::new();
    diagnostic.update(b"bgd-avif-cross-binding-diagnostic-v1\0");
    diagnostic.update(FIXTURE_WIDTH.to_be_bytes());
    diagnostic.update(FIXTURE_HEIGHT.to_be_bytes());
    diagnostic.update([REQUIRED_ALPHA_QUALITY, REQUIRED_SPEED, REQUIRED_WORKERS]);
    diagnostic.update(source_rgba_sha256.as_bytes());
    diagnostic.update([0]);
    diagnostic.update(source_alpha_sha256.as_bytes());
    diagnostic.update([0]);
    for identity in [
        native_identity.decoder_profile,
        native_identity.decoder_source_input_set_sha256,
        native_identity.libavif_version.as_str(),
        native_identity.aom_direct_version.as_str(),
        native_identity.encoder_backend.as_str(),
        native_identity.decoder_backend.as_str(),
        native_identity.libavif_archive_sha256,
        native_identity.dav1d_archive_sha256,
        native_identity.aom_archive_sha256,
        native_identity.encoder_libavif_header_sha256,
        native_identity.encoder_aom_codec_header_sha256,
        native_identity.encoder_aom_image_header_sha256,
        native_identity.encoder_aom_integer_header_sha256,
        native_identity.encoder_shim_c_sha256,
        native_identity.encoder_shim_header_sha256,
        native_identity.compiler_sha256,
        native_identity.archiver_sha256,
        native_identity.ranlib_sha256,
        native_identity.codec_versions.as_str(),
    ] {
        diagnostic.update(identity.as_bytes());
        diagnostic.update([0]);
    }

    for quality in FIRST_QUALITY..=LAST_QUALITY {
        let options = encoder::EncodeOptions::new(i32::from(quality))
            .map_err(|source| ProbeError::Encode { quality, source })?;
        let encoded = encoder::encode_rgba8(FIXTURE_WIDTH, FIXTURE_HEIGHT, &source, options)
            .map_err(|source| ProbeError::Encode { quality, source })?;
        validate_encoder_facts(quality, &encoded)?;
        let encoded_bytes = encoded.as_bytes();
        let container_sha256 = sha256_hex(encoded_bytes);
        let decoded = decoder::decode(encoded_bytes)
            .map_err(|source| ProbeError::Decode { quality, source })?;

        validate_decoder_facts(quality, encoded_bytes.len(), &decoded)?;
        if decoded.width != FIXTURE_WIDTH || decoded.height != FIXTURE_HEIGHT {
            return Err(ProbeError::DimensionMismatch {
                quality,
                expected_width: FIXTURE_WIDTH,
                expected_height: FIXTURE_HEIGHT,
                actual_width: decoded.width,
                actual_height: decoded.height,
            });
        }
        if decoded.rgba.len() != expected_rgba_bytes {
            return Err(ProbeError::DecodedLength {
                quality,
                expected: expected_rgba_bytes,
                actual: decoded.rgba.len(),
            });
        }
        let rgb = compare_pixels(quality, &source, &decoded.rgba)?;
        let facts = QualityRoundTripFacts {
            quality,
            encoded_bytes: encoded_bytes.len(),
            container_sha256,
            rgb,
        };
        update_diagnostic(&mut diagnostic, &facts)?;
        qualities.push(facts);
    }

    Ok(SweepFacts {
        contract_id: CONTRACT_ID,
        width: FIXTURE_WIDTH,
        height: FIXTURE_HEIGHT,
        source_rgba_sha256,
        source_alpha_sha256,
        source_alpha,
        native_identity,
        qualities,
        diagnostic_sha256: format!("{:x}", diagnostic.finalize()),
    })
}

pub fn verify_native_identity() -> Result<CrossNativeIdentity, ProbeError> {
    let encoder = encoder::native_identity();
    let decoder = decoder::native_identity();

    require_native("decoder profile", REQUIRED_DECODER_PROFILE, decoder.profile)?;
    require_native(
        "decoder source input set",
        COMBINED_SOURCE_INPUT_SET_SHA256,
        decoder.source_input_set_sha256,
    )?;
    let decoder_aom = decoder
        .aom_archive_sha256
        .ok_or_else(|| ProbeError::NativeIdentity {
            field: "decoder libaom archive",
            expected: AOM_SHA256.to_owned(),
            actual: "<absent>".to_owned(),
        })?;
    require_native(
        "combined libavif archive",
        COMBINED_LIBAVIF_SHA256,
        encoder.libavif_archive_sha256,
    )?;
    require_native(
        "encoder/decoder libavif archive",
        encoder.libavif_archive_sha256,
        decoder.libavif_archive_sha256,
    )?;
    require_native("dav1d archive", DAV1D_SHA256, encoder.dav1d_archive_sha256)?;
    require_native(
        "encoder/decoder dav1d archive",
        encoder.dav1d_archive_sha256,
        decoder.dav1d_archive_sha256,
    )?;
    require_native("libaom archive", AOM_SHA256, encoder.aom_archive_sha256)?;
    require_native(
        "encoder/decoder libaom archive",
        encoder.aom_archive_sha256,
        decoder_aom,
    )?;
    require_native(
        "encoder codec inventory",
        CODEC_INVENTORY,
        &encoder.codec_versions,
    )?;
    require_native(
        "encoder/decoder codec inventory",
        &encoder.codec_versions,
        &decoder.codec_versions,
    )?;
    require_native(
        "encoder libavif runtime version",
        LIBAVIF_VERSION,
        &encoder.libavif_version,
    )?;
    require_native(
        "encoder/decoder libavif runtime version",
        &encoder.libavif_version,
        &decoder.libavif_version,
    )?;
    require_native(
        "direct libaom runtime version",
        AOM_DIRECT_VERSION,
        &encoder.aom_direct_version,
    )?;
    require_native("encoder backend", ENCODER_BACKEND, &encoder.encoder_backend)?;
    require_native("decoder backend", DECODER_BACKEND, &encoder.decoder_backend)?;
    require_native(
        "encoder libavif public header",
        LIBAVIF_HEADER_SHA256,
        encoder.libavif_header_sha256,
    )?;
    require_native(
        "encoder aom_codec.h public header",
        AOM_CODEC_HEADER_SHA256,
        encoder.aom_codec_header_sha256,
    )?;
    require_native(
        "encoder aom_image.h public header",
        AOM_IMAGE_HEADER_SHA256,
        encoder.aom_image_header_sha256,
    )?;
    require_native(
        "encoder aom_integer.h public header",
        AOM_INTEGER_HEADER_SHA256,
        encoder.aom_integer_header_sha256,
    )?;
    require_native(
        "encoder C shim",
        ENCODER_SHIM_C_SHA256,
        encoder.shim_c_sha256,
    )?;
    require_native(
        "encoder shim header",
        ENCODER_SHIM_HEADER_SHA256,
        encoder.shim_header_sha256,
    )?;
    require_native(
        "compiler executable",
        COMPILER_SHA256,
        encoder.compiler_sha256,
    )?;
    require_native(
        "archiver executable",
        ARCHIVER_SHA256,
        encoder.archiver_sha256,
    )?;
    require_native(
        "archive indexer executable",
        RANLIB_SHA256,
        encoder.ranlib_sha256,
    )?;
    require_native(
        "encoder/decoder compiler executable",
        encoder.compiler_sha256,
        decoder.compiler_sha256,
    )?;
    require_native(
        "encoder/decoder archiver executable",
        encoder.archiver_sha256,
        decoder.archiver_sha256,
    )?;
    require_native(
        "encoder/decoder archive indexer executable",
        encoder.ranlib_sha256,
        decoder.ranlib_sha256,
    )?;

    Ok(CrossNativeIdentity {
        decoder_profile: decoder.profile,
        decoder_source_input_set_sha256: decoder.source_input_set_sha256,
        libavif_version: decoder.libavif_version,
        aom_direct_version: encoder.aom_direct_version,
        encoder_backend: encoder.encoder_backend,
        decoder_backend: encoder.decoder_backend,
        libavif_archive_sha256: decoder.libavif_archive_sha256,
        dav1d_archive_sha256: decoder.dav1d_archive_sha256,
        aom_archive_sha256: decoder_aom,
        encoder_libavif_header_sha256: encoder.libavif_header_sha256,
        encoder_aom_codec_header_sha256: encoder.aom_codec_header_sha256,
        encoder_aom_image_header_sha256: encoder.aom_image_header_sha256,
        encoder_aom_integer_header_sha256: encoder.aom_integer_header_sha256,
        encoder_shim_c_sha256: encoder.shim_c_sha256,
        encoder_shim_header_sha256: encoder.shim_header_sha256,
        compiler_sha256: encoder.compiler_sha256,
        archiver_sha256: encoder.archiver_sha256,
        ranlib_sha256: encoder.ranlib_sha256,
        codec_versions: decoder.codec_versions,
    })
}

fn require_native(
    field: &'static str,
    expected: impl Into<String>,
    actual: impl Into<String>,
) -> Result<(), ProbeError> {
    let expected = expected.into();
    let actual = actual.into();
    if actual != expected {
        return Err(ProbeError::NativeIdentity {
            field,
            expected,
            actual,
        });
    }
    Ok(())
}

fn fixture() -> Result<Vec<u8>, ProbeError> {
    let bytes = FIXTURE_WIDTH as usize * FIXTURE_HEIGHT as usize * 4;
    let mut rgba = Vec::new();
    rgba.try_reserve_exact(bytes)
        .map_err(|_| ProbeError::FixtureAllocation { bytes })?;
    for y in 0..FIXTURE_HEIGHT {
        for x in 0..FIXTURE_WIDTH {
            let x = x as usize;
            let y = y as usize;
            let alpha = if (x * 5 + y * 3).is_multiple_of(13) {
                0
            } else if (x * 11 + y * 7).is_multiple_of(17) {
                255
            } else {
                ((x * 7 + y * 17) % 254 + 1) as u8
            };
            let mut red = (x * 47 + y * 11 + 19) as u8;
            let green = (x * 13 + y * 53 + 71) as u8;
            let blue = (x * 29 + y * 31 + 137) as u8;
            if alpha == 0 {
                red |= 1;
            }
            rgba.extend_from_slice(&[red, green, blue, alpha]);
        }
    }
    Ok(rgba)
}

fn alpha_facts(rgba: &[u8]) -> (String, AlphaPopulation) {
    let mut digest = Sha256::new();
    let mut levels = [false; 256];
    let mut minimum = u8::MAX;
    let mut maximum = u8::MIN;
    let mut transparent_pixels = 0u32;
    let mut partial_pixels = 0u32;
    let mut opaque_pixels = 0u32;
    let mut dirty_transparent_pixels = 0u32;
    for pixel in rgba.chunks_exact(4) {
        let alpha = pixel[3];
        digest.update([alpha]);
        levels[usize::from(alpha)] = true;
        minimum = minimum.min(alpha);
        maximum = maximum.max(alpha);
        match alpha {
            0 => {
                transparent_pixels += 1;
                if pixel[..3] != [0, 0, 0] {
                    dirty_transparent_pixels += 1;
                }
            }
            255 => opaque_pixels += 1,
            _ => partial_pixels += 1,
        }
    }
    (
        format!("{:x}", digest.finalize()),
        AlphaPopulation {
            minimum,
            maximum,
            level_count: levels.iter().filter(|present| **present).count() as u16,
            transparent_pixels,
            partial_pixels,
            opaque_pixels,
            dirty_transparent_pixels,
        },
    )
}

fn validate_encoder_facts(quality: u8, encoded: &encoder::EncodedAvif) -> Result<(), ProbeError> {
    require_encoder_fact(quality, "width", FIXTURE_WIDTH, encoded.facts.width)?;
    require_encoder_fact(quality, "height", FIXTURE_HEIGHT, encoded.facts.height)?;
    require_encoder_fact(quality, "color quality", quality, encoded.facts.quality)?;
    require_encoder_fact(
        quality,
        "alpha quality",
        REQUIRED_ALPHA_QUALITY,
        encoded.facts.alpha_quality,
    )?;
    require_encoder_fact(quality, "speed", REQUIRED_SPEED, encoded.facts.speed)?;
    require_encoder_fact(
        quality,
        "worker count",
        REQUIRED_WORKERS,
        encoded.facts.workers,
    )?;
    require_encoder_fact(
        quality,
        "encoded byte count",
        encoded.as_bytes().len(),
        encoded.facts.encoded_bytes,
    )?;
    Ok(())
}

fn require_encoder_fact<T>(
    quality: u8,
    field: &'static str,
    expected: T,
    actual: T,
) -> Result<(), ProbeError>
where
    T: fmt::Debug + PartialEq,
{
    if actual != expected {
        return Err(ProbeError::EncoderFact {
            quality,
            field,
            expected: format!("{expected:?}"),
            actual: format!("{actual:?}"),
        });
    }
    Ok(())
}

fn validate_decoder_facts(
    quality: u8,
    encoded_bytes: usize,
    decoded: &decoder::DecodedImage,
) -> Result<(), ProbeError> {
    require_decoder_fact(
        quality,
        "encoded byte count",
        encoded_bytes,
        decoded.facts.encoded_bytes,
    )?;
    require_decoder_fact(quality, "raw width", FIXTURE_WIDTH, decoded.facts.raw_width)?;
    require_decoder_fact(
        quality,
        "raw height",
        FIXTURE_HEIGHT,
        decoded.facts.raw_height,
    )?;
    require_decoder_fact(quality, "alpha presence", true, decoded.facts.alpha_present)?;
    require_decoder_fact(
        quality,
        "transform contract",
        decoder::AppliedTransforms::default(),
        decoded.facts.transforms,
    )?;
    require_decoder_fact(
        quality,
        "coded image item count",
        2u32,
        decoded.facts.container.coded_image_items,
    )?;
    require_decoder_fact(
        quality,
        "alpha auxiliary reference",
        true,
        decoded.facts.container.auxiliary_reference_present,
    )?;
    let properties = &decoded.facts.container.properties;
    for (field, expected, actual) in [
        ("property width", FIXTURE_WIDTH, properties.width),
        ("property height", FIXTURE_HEIGHT, properties.height),
    ] {
        require_decoder_fact(quality, field, expected, actual)?;
    }
    require_decoder_fact(quality, "color channels", 3u8, properties.color_channels)?;
    require_decoder_fact(quality, "color bit depth", 8u8, properties.color_bit_depth)?;
    require_decoder_fact(
        quality,
        "alpha channels",
        Some(1u8),
        properties.alpha_channels,
    )?;
    require_decoder_fact(
        quality,
        "alpha bit depth",
        Some(8u8),
        properties.alpha_bit_depth,
    )?;
    require_decoder_fact(quality, "color primaries", 1u16, properties.color_primaries)?;
    require_decoder_fact(
        quality,
        "transfer characteristics",
        13u16,
        properties.transfer_characteristics,
    )?;
    require_decoder_fact(
        quality,
        "matrix coefficients",
        6u16,
        properties.matrix_coefficients,
    )?;
    require_decoder_fact(quality, "full range", true, properties.full_range)?;
    require_decoder_fact(
        quality,
        "YUV444 pixel format",
        1u8,
        properties.expected_yuv_format,
    )?;
    require_decoder_fact(
        quality,
        "sequence header count",
        2usize,
        decoded.facts.sequence_headers.len(),
    )?;
    Ok(())
}

fn require_decoder_fact<T>(
    quality: u8,
    field: &'static str,
    expected: T,
    actual: T,
) -> Result<(), ProbeError>
where
    T: fmt::Debug + PartialEq,
{
    if actual != expected {
        return Err(ProbeError::DecoderFact {
            quality,
            field,
            expected: format!("{expected:?}"),
            actual: format!("{actual:?}"),
        });
    }
    Ok(())
}

fn compare_pixels(
    quality: u8,
    source: &[u8],
    decoded: &[u8],
) -> Result<RgbComparisonFacts, ProbeError> {
    let mut changed_pixels = 0u32;
    let mut changed_channels = 0u32;
    let mut maximum_channel_delta = 0u8;
    let mut absolute_error_sum = 0u64;
    let mut decoded_nonzero_hidden_rgb_pixels = 0u32;
    let mut hidden_rgb_maximum_channel_delta = 0u8;
    let mut hidden_rgb_absolute_error_sum = 0u64;

    for (pixel_index, (before, after)) in source
        .chunks_exact(4)
        .zip(decoded.chunks_exact(4))
        .enumerate()
    {
        if before[3] != after[3] {
            return Err(ProbeError::AlphaMismatch {
                quality,
                pixel_index,
                expected: before[3],
                actual: after[3],
            });
        }
        if before[..3] != after[..3] {
            changed_pixels =
                changed_pixels
                    .checked_add(1)
                    .ok_or(ProbeError::ArithmeticOverflow {
                        quality,
                        field: "changed-pixel count",
                    })?;
        }
        if before[3] == 0 && after[..3] != [0, 0, 0] {
            decoded_nonzero_hidden_rgb_pixels = decoded_nonzero_hidden_rgb_pixels
                .checked_add(1)
                .ok_or(ProbeError::ArithmeticOverflow {
                    quality,
                    field: "hidden-RGB pixel count",
                })?;
        }
        for channel in 0..3 {
            let delta = before[channel].abs_diff(after[channel]);
            maximum_channel_delta = maximum_channel_delta.max(delta);
            absolute_error_sum = absolute_error_sum.checked_add(u64::from(delta)).ok_or(
                ProbeError::ArithmeticOverflow {
                    quality,
                    field: "RGB absolute-error sum",
                },
            )?;
            if delta != 0 {
                changed_channels =
                    changed_channels
                        .checked_add(1)
                        .ok_or(ProbeError::ArithmeticOverflow {
                            quality,
                            field: "changed-channel count",
                        })?;
            }
            if before[3] == 0 {
                hidden_rgb_maximum_channel_delta = hidden_rgb_maximum_channel_delta.max(delta);
                hidden_rgb_absolute_error_sum = hidden_rgb_absolute_error_sum
                    .checked_add(u64::from(delta))
                    .ok_or(ProbeError::ArithmeticOverflow {
                        quality,
                        field: "hidden-RGB absolute-error sum",
                    })?;
            }
        }
    }

    Ok(RgbComparisonFacts {
        changed_pixels,
        changed_channels,
        maximum_channel_delta,
        absolute_error_sum,
        decoded_nonzero_hidden_rgb_pixels,
        hidden_rgb_maximum_channel_delta,
        hidden_rgb_absolute_error_sum,
    })
}

fn update_diagnostic(digest: &mut Sha256, facts: &QualityRoundTripFacts) -> Result<(), ProbeError> {
    let encoded_bytes =
        u64::try_from(facts.encoded_bytes).map_err(|_| ProbeError::ArithmeticOverflow {
            quality: facts.quality,
            field: "encoded-byte count",
        })?;
    digest.update([facts.quality]);
    digest.update(encoded_bytes.to_be_bytes());
    digest.update(facts.container_sha256.as_bytes());
    digest.update([0]);
    digest.update(facts.rgb.changed_pixels.to_be_bytes());
    digest.update(facts.rgb.changed_channels.to_be_bytes());
    digest.update([facts.rgb.maximum_channel_delta]);
    digest.update(facts.rgb.absolute_error_sum.to_be_bytes());
    digest.update(facts.rgb.decoded_nonzero_hidden_rgb_pixels.to_be_bytes());
    digest.update([facts.rgb.hidden_rgb_maximum_channel_delta]);
    digest.update(facts.rgb.hidden_rgb_absolute_error_sum.to_be_bytes());
    Ok(())
}

fn sha256_hex(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn native_profiles_and_archives_are_cross_bound() {
        let identity = verify_native_identity().expect("exact combined identity");
        assert_eq!(identity.decoder_profile, REQUIRED_DECODER_PROFILE);
        assert_eq!(
            identity.decoder_source_input_set_sha256,
            COMBINED_SOURCE_INPUT_SET_SHA256
        );
        assert_eq!(identity.libavif_archive_sha256, COMBINED_LIBAVIF_SHA256);
        assert_eq!(identity.dav1d_archive_sha256, DAV1D_SHA256);
        assert_eq!(identity.aom_archive_sha256, AOM_SHA256);
        assert_eq!(identity.libavif_version, LIBAVIF_VERSION);
        assert_eq!(identity.aom_direct_version, AOM_DIRECT_VERSION);
        assert_eq!(identity.encoder_backend, ENCODER_BACKEND);
        assert_eq!(identity.decoder_backend, DECODER_BACKEND);
        assert_eq!(
            identity.encoder_libavif_header_sha256,
            LIBAVIF_HEADER_SHA256
        );
        assert_eq!(
            identity.encoder_aom_codec_header_sha256,
            AOM_CODEC_HEADER_SHA256
        );
        assert_eq!(
            identity.encoder_aom_image_header_sha256,
            AOM_IMAGE_HEADER_SHA256
        );
        assert_eq!(
            identity.encoder_aom_integer_header_sha256,
            AOM_INTEGER_HEADER_SHA256
        );
        assert_eq!(identity.encoder_shim_c_sha256, ENCODER_SHIM_C_SHA256);
        assert_eq!(
            identity.encoder_shim_header_sha256,
            ENCODER_SHIM_HEADER_SHA256
        );
        assert_eq!(identity.compiler_sha256, COMPILER_SHA256);
        assert_eq!(identity.archiver_sha256, ARCHIVER_SHA256);
        assert_eq!(identity.ranlib_sha256, RANLIB_SHA256);
        assert_eq!(identity.codec_versions, CODEC_INVENTORY);
    }

    #[test]
    fn all_qualities_cross_the_separate_bounded_decoder() {
        let sweep = run_all_qualities().expect("all-quality cross-binding diagnostic");
        assert_eq!(sweep.contract_id, CONTRACT_ID);
        assert_eq!((sweep.width, sweep.height), (FIXTURE_WIDTH, FIXTURE_HEIGHT));
        assert_eq!(sweep.source_rgba_sha256, EXPECTED_SOURCE_RGBA_SHA256);
        assert_eq!(sweep.source_alpha_sha256, EXPECTED_SOURCE_ALPHA_SHA256);
        assert_eq!(sweep.diagnostic_sha256, EXPECTED_DIAGNOSTIC_SHA256);
        assert_eq!(sweep.qualities.len(), QUALITY_COUNT);
        assert_eq!(sweep.source_alpha.minimum, 0);
        assert_eq!(sweep.source_alpha.maximum, 255);
        assert!(sweep.source_alpha.partial_pixels > 0);
        assert!(sweep.source_alpha.transparent_pixels > 0);
        assert!(sweep.source_alpha.opaque_pixels > 0);
        assert_eq!(
            sweep.source_alpha.dirty_transparent_pixels,
            sweep.source_alpha.transparent_pixels
        );

        for (index, facts) in sweep.qualities.iter().enumerate() {
            assert_eq!(facts.quality as usize, index + 1);
            assert!(facts.encoded_bytes > 0);
            assert!(facts.encoded_bytes <= encoder::MAX_OUTPUT_BYTES);
            assert_eq!(facts.container_sha256.len(), 64);
            assert!(facts.rgb.decoded_nonzero_hidden_rgb_pixels > 0);
        }

        let quality_100 = sweep.qualities.last().expect("quality 100 facts");
        assert_eq!(quality_100.quality, 100);
        assert!(
            quality_100.rgb.changed_pixels > 0,
            "matrix-6 quality 100 must remain explicitly lossy"
        );
        assert!(
            quality_100.rgb.maximum_channel_delta <= QUALITY_100_MAXIMUM_CHANNEL_DELTA,
            "quality-100 RGB drift exceeded the diagnostic cap: {:?}",
            quality_100.rgb
        );
        assert!(
            quality_100.rgb.absolute_error_sum <= QUALITY_100_MAXIMUM_ABSOLUTE_ERROR_SUM,
            "quality-100 RGB error exceeded the diagnostic cap: {:?}",
            quality_100.rgb
        );

        eprintln!(
            "cross-binding diagnostic={} source_rgba={} source_alpha={} q1={:?} q100={:?}",
            sweep.diagnostic_sha256,
            sweep.source_rgba_sha256,
            sweep.source_alpha_sha256,
            sweep.qualities.first().expect("quality 1"),
            quality_100
        );
    }
}
