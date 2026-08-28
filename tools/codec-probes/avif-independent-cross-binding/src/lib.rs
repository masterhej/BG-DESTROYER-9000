//! Qualification-only cross-binding of the direct libavif/libaom encoder to the
//! separately linked `libgav1` independent decoder.
//!
//! This crate deliberately has no production-workspace, schema, IPC, UI,
//! persistence, corpus-runner, or promotion integration.

#![forbid(unsafe_code)]

use sha2::{Digest, Sha256};
use std::error::Error;
use std::fmt;

pub const CONTRACT_ID: &str = "bgd-avif-independent-cross-binding-diagnostic-v1";
pub const FIXTURE_WIDTH: u32 = 37;
pub const FIXTURE_HEIGHT: u32 = 29;
pub const FIRST_QUALITY: u8 = 1;
pub const LAST_QUALITY: u8 = 100;
pub const QUALITY_COUNT: usize = (LAST_QUALITY - FIRST_QUALITY + 1) as usize;
pub const QUALITY_100_MAXIMUM_CHANNEL_DELTA: u8 = 3;
pub const QUALITY_100_MAXIMUM_ABSOLUTE_ERROR_SUM: u64 = 3_072;
pub const REQUIRED_ALPHA_QUALITY: u8 = 100;
pub const REQUIRED_SPEED: u8 = 10;
pub const REQUIRED_WORKERS: u8 = 1;

pub const EXPECTED_SOURCE_RGBA_SHA256: &str =
    "4175222453a62f44c190b93a15dd844ac74fc6cf57c4d56c6a2284406cc02cb1";
pub const EXPECTED_SOURCE_ALPHA_SHA256: &str =
    "eaf9d88d2c20f539517defcdf359ebdac765a21b7323a7dbe6b1ea4deac5b3c8";
pub const EXPECTED_HIDDEN_RGB_SHA256: &str =
    "e4039ac494a3c20cdc582c7a101d00e613b6ab24578d9dabd9e7454157ca7cd1";
pub const EXPECTED_ZERO_ALPHA_SAMPLES: u32 = 62;
pub const EXPECTED_PARTIAL_ALPHA_SAMPLES: u32 = 940;
pub const EXPECTED_FULL_ALPHA_SAMPLES: u32 = 71;

const LIBGAV1_SOURCE_BUILD_REPORT_SHA256: &str =
    "992f59b93bef93c6e4d34d845e95accdd334b5db2dc7f7e693209b4d2f5bbc12";
const LIBGAV1_STATIC_ARCHIVE_SHA256: &str =
    "4a4266850c91506845d15b8d9407ca855dfbc2d3cdd9319cc35f02bf4170cf4b";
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
pub struct PlaneCrossBindingFacts {
    pub container_sha256: String,
    pub primary_sample_sha256: String,
    pub alpha_sample_sha256: String,
    pub primary_y_plane_sha256: String,
    pub primary_u_plane_sha256: String,
    pub primary_v_plane_sha256: String,
    pub alpha_y_plane_sha256: String,
    pub primary_y_stride: u32,
    pub primary_u_stride: u32,
    pub primary_v_stride: u32,
    pub alpha_y_stride: u32,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct QualityRoundTripFacts {
    pub quality: u8,
    pub encoded_bytes: usize,
    pub planes: PlaneCrossBindingFacts,
    pub rgb: RgbComparisonFacts,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct SweepFacts {
    pub contract_id: &'static str,
    pub width: u32,
    pub height: u32,
    pub source_rgba_sha256: String,
    pub source_alpha_sha256: String,
    pub hidden_rgb_sha256: String,
    pub source_alpha: AlphaPopulation,
    pub encoder_native_identity: EncoderNativeIdentity,
    pub qualities: Vec<QualityRoundTripFacts>,
    pub diagnostic_sha256: String,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct EncoderNativeIdentity {
    pub libavif_version: String,
    pub aom_direct_version: String,
    pub encoder_backend: String,
    pub decoder_backend: String,
    pub libavif_archive_sha256: &'static str,
    pub dav1d_archive_sha256: &'static str,
    pub aom_archive_sha256: &'static str,
    pub codec_versions: String,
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
    Extractor {
        quality: u8,
        source: bg_avif_libgav1_probe::ContainerError,
    },
    IndependentDecode {
        quality: u8,
        message: String,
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
    EvidenceMismatch {
        quality: u8,
        field: &'static str,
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
                "independent cross-binding native identity mismatch for {field}: expected {expected}, got {actual}"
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
            Self::Extractor { quality, source } => write!(
                formatter,
                "quality {quality} independent extractor rejected candidate bytes: {source}"
            ),
            Self::IndependentDecode { quality, message } => write!(
                formatter,
                "quality {quality} independent libgav1 decode failed: {message}"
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
            Self::EvidenceMismatch { quality, field } => write!(
                formatter,
                "quality {quality} independent evidence mismatch for {field}"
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
            Self::Extractor { source, .. } => Some(source),
            _ => None,
        }
    }
}

/// Builds the frozen procedural dirty-alpha fixture from
/// `generate_avif_raster_fixture.py`.
pub fn fixture() -> Result<Vec<u8>, ProbeError> {
    let bytes = FIXTURE_WIDTH as usize * FIXTURE_HEIGHT as usize * 4;
    let mut rgba = Vec::new();
    rgba.try_reserve_exact(bytes)
        .map_err(|_| ProbeError::FixtureAllocation { bytes })?;
    for y in 0..FIXTURE_HEIGHT {
        for x in 0..FIXTURE_WIDTH {
            let index = y * FIXTURE_WIDTH + x;
            let mut red = (47 * x + 11 * y + if x >= 18 { 73 } else { 0 }) & 0xFF;
            let green = (13 * x + 53 * y + if y >= 14 { 91 } else { 0 }) & 0xFF;
            let mut blue =
                (29 * x + 31 * y + if (x + y).is_multiple_of(7) { 127 } else { 0 }) & 0xFF;
            let mut alpha = (index * 73) & 0xFF;
            if x < 5 && y < 5 {
                alpha = 0;
            } else if x >= 31 && y >= 23 {
                alpha = 255;
            } else if x == 18 || y == 14 {
                alpha = if (x + y).is_multiple_of(2) { 0 } else { 255 };
            }
            if alpha == 0 {
                red = (red + 17) & 0xFF;
                green = (green + 31) & 0xFF;
                blue = (blue + 47) & 0xFF;
                if red == 0 && green == 0 && blue == 0 {
                    blue = 1;
                }
            }
            rgba.extend_from_slice(&[red as u8, green as u8, blue as u8, alpha as u8]);
        }
    }
    Ok(rgba)
}

pub fn verify_encoder_native_identity() -> Result<EncoderNativeIdentity, ProbeError> {
    let encoder = encoder::native_identity();
    require_native(
        "combined libavif archive",
        COMBINED_LIBAVIF_SHA256,
        encoder.libavif_archive_sha256,
    )?;
    require_native("dav1d archive", DAV1D_SHA256, encoder.dav1d_archive_sha256)?;
    require_native("libaom archive", AOM_SHA256, encoder.aom_archive_sha256)?;
    require_native(
        "encoder codec inventory",
        CODEC_INVENTORY,
        &encoder.codec_versions,
    )?;
    require_native(
        "encoder libavif runtime version",
        LIBAVIF_VERSION,
        &encoder.libavif_version,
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
    Ok(EncoderNativeIdentity {
        libavif_version: encoder.libavif_version,
        aom_direct_version: encoder.aom_direct_version,
        encoder_backend: encoder.encoder_backend,
        decoder_backend: encoder.decoder_backend,
        libavif_archive_sha256: encoder.libavif_archive_sha256,
        dav1d_archive_sha256: encoder.dav1d_archive_sha256,
        aom_archive_sha256: encoder.aom_archive_sha256,
        codec_versions: encoder.codec_versions,
    })
}

#[cfg(feature = "native-diagnostic")]
pub fn run_all_qualities() -> Result<SweepFacts, ProbeError> {
    use bg_avif_libgav1_probe::native::{
        SOURCE_BUILD_REPORT_SHA256, STATIC_ARCHIVE_SHA256, decode_candidate_container,
    };

    if SOURCE_BUILD_REPORT_SHA256 != LIBGAV1_SOURCE_BUILD_REPORT_SHA256 {
        return Err(ProbeError::NativeIdentity {
            field: "libgav1 source-build report",
            expected: LIBGAV1_SOURCE_BUILD_REPORT_SHA256.to_owned(),
            actual: SOURCE_BUILD_REPORT_SHA256.to_owned(),
        });
    }
    if STATIC_ARCHIVE_SHA256 != LIBGAV1_STATIC_ARCHIVE_SHA256 {
        return Err(ProbeError::NativeIdentity {
            field: "libgav1 static archive",
            expected: LIBGAV1_STATIC_ARCHIVE_SHA256.to_owned(),
            actual: STATIC_ARCHIVE_SHA256.to_owned(),
        });
    }

    let encoder_native_identity = verify_encoder_native_identity()?;
    let source = fixture()?;
    let expected_rgba_bytes = source.len();
    let source_rgba_sha256 = sha256_hex(&source);
    let (source_alpha_sha256, source_alpha) = alpha_facts(&source);
    let hidden_rgb_sha256 = hidden_rgb_sha256(&source);

    let mut qualities = Vec::new();
    qualities
        .try_reserve_exact(QUALITY_COUNT)
        .map_err(|_| ProbeError::FactsAllocation {
            entries: QUALITY_COUNT,
        })?;

    let mut diagnostic = Sha256::new();
    diagnostic.update(b"bgd-avif-independent-cross-binding-diagnostic-v1\0");
    diagnostic.update(FIXTURE_WIDTH.to_be_bytes());
    diagnostic.update(FIXTURE_HEIGHT.to_be_bytes());
    diagnostic.update([REQUIRED_ALPHA_QUALITY, REQUIRED_SPEED, REQUIRED_WORKERS]);
    diagnostic.update(source_rgba_sha256.as_bytes());
    diagnostic.update([0]);
    diagnostic.update(source_alpha_sha256.as_bytes());
    diagnostic.update([0]);
    diagnostic.update(hidden_rgb_sha256.as_bytes());
    diagnostic.update([0]);
    for identity in [
        encoder_native_identity.libavif_version.as_str(),
        encoder_native_identity.aom_direct_version.as_str(),
        encoder_native_identity.encoder_backend.as_str(),
        encoder_native_identity.decoder_backend.as_str(),
        encoder_native_identity.libavif_archive_sha256,
        encoder_native_identity.dav1d_archive_sha256,
        encoder_native_identity.aom_archive_sha256,
        encoder_native_identity.codec_versions.as_str(),
        LIBGAV1_SOURCE_BUILD_REPORT_SHA256,
        LIBGAV1_STATIC_ARCHIVE_SHA256,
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
        let _samples = bg_avif_libgav1_probe::extract_candidate_samples(encoded_bytes)
            .map_err(|source| ProbeError::Extractor { quality, source })?;
        let decoded = decode_candidate_container(encoded_bytes).map_err(|error| {
            ProbeError::IndependentDecode {
                quality,
                message: error.to_string(),
            }
        })?;
        if decoded.profile.width != FIXTURE_WIDTH || decoded.profile.height != FIXTURE_HEIGHT {
            return Err(ProbeError::DimensionMismatch {
                quality,
                expected_width: FIXTURE_WIDTH,
                expected_height: FIXTURE_HEIGHT,
                actual_width: decoded.profile.width,
                actual_height: decoded.profile.height,
            });
        }
        if decoded.rgba.len() != expected_rgba_bytes {
            return Err(ProbeError::DecodedLength {
                quality,
                expected: expected_rgba_bytes,
                actual: decoded.rgba.len(),
            });
        }
        let evidence = &decoded.evidence;
        let planes = PlaneCrossBindingFacts {
            container_sha256: hex32(&evidence.container_sha256),
            primary_sample_sha256: hex32(&evidence.primary_sample_sha256),
            alpha_sample_sha256: hex32(&evidence.alpha_sample_sha256),
            primary_y_plane_sha256: hex32(&evidence.primary.y.row_packed_sha256),
            primary_u_plane_sha256: hex32(&evidence.primary.u.row_packed_sha256),
            primary_v_plane_sha256: hex32(&evidence.primary.v.row_packed_sha256),
            alpha_y_plane_sha256: hex32(&evidence.alpha.y.row_packed_sha256),
            primary_y_stride: u32::try_from(evidence.primary.y.stride).map_err(|_| {
                ProbeError::EvidenceMismatch {
                    quality,
                    field: "primary Y stride",
                }
            })?,
            primary_u_stride: u32::try_from(evidence.primary.u.stride).map_err(|_| {
                ProbeError::EvidenceMismatch {
                    quality,
                    field: "primary U stride",
                }
            })?,
            primary_v_stride: u32::try_from(evidence.primary.v.stride).map_err(|_| {
                ProbeError::EvidenceMismatch {
                    quality,
                    field: "primary V stride",
                }
            })?,
            alpha_y_stride: u32::try_from(evidence.alpha.y.stride).map_err(|_| {
                ProbeError::EvidenceMismatch {
                    quality,
                    field: "alpha Y stride",
                }
            })?,
        };
        if hex32(&evidence.rgba_sha256) != sha256_hex(&decoded.rgba)
            || hex32(&evidence.alpha_sha256) != alpha_sha256_hex(&decoded.rgba)
        {
            return Err(ProbeError::EvidenceMismatch {
                quality,
                field: "final RGBA or alpha hash",
            });
        }
        let rgb = compare_pixels(quality, &source, &decoded.rgba)?;
        let facts = QualityRoundTripFacts {
            quality,
            encoded_bytes: encoded_bytes.len(),
            planes,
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
        hidden_rgb_sha256,
        source_alpha,
        encoder_native_identity,
        qualities,
        diagnostic_sha256: format!("{:x}", diagnostic.finalize()),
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

fn hidden_rgb_sha256(rgba: &[u8]) -> String {
    let mut digest = Sha256::new();
    for pixel in rgba.chunks_exact(4) {
        if pixel[3] == 0 {
            digest.update(&pixel[..3]);
        }
    }
    format!("{:x}", digest.finalize())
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

fn compare_pixels(
    quality: u8,
    source: &[u8],
    decoded: &[u8],
) -> Result<RgbComparisonFacts, ProbeError> {
    if source.len() != decoded.len() {
        return Err(ProbeError::DecodedLength {
            quality,
            expected: source.len(),
            actual: decoded.len(),
        });
    }
    let mut changed_pixels = 0u32;
    let mut changed_channels = 0u32;
    let mut maximum_channel_delta = 0u8;
    let mut absolute_error_sum = 0u64;
    let mut decoded_nonzero_hidden_rgb_pixels = 0u32;
    let mut hidden_rgb_maximum_channel_delta = 0u8;
    let mut hidden_rgb_absolute_error_sum = 0u64;
    for (index, (source_pixel, decoded_pixel)) in source
        .chunks_exact(4)
        .zip(decoded.chunks_exact(4))
        .enumerate()
    {
        if source_pixel[3] != decoded_pixel[3] {
            return Err(ProbeError::AlphaMismatch {
                quality,
                pixel_index: index,
                expected: source_pixel[3],
                actual: decoded_pixel[3],
            });
        }
        for channel in 0..3 {
            let delta = source_pixel[channel].abs_diff(decoded_pixel[channel]);
            if delta != 0 {
                changed_channels =
                    changed_channels
                        .checked_add(1)
                        .ok_or(ProbeError::ArithmeticOverflow {
                            quality,
                            field: "changed-channel count",
                        })?;
                maximum_channel_delta = maximum_channel_delta.max(delta);
                absolute_error_sum = absolute_error_sum.checked_add(u64::from(delta)).ok_or(
                    ProbeError::ArithmeticOverflow {
                        quality,
                        field: "absolute RGB error sum",
                    },
                )?;
            }
        }
        if source_pixel != decoded_pixel {
            changed_pixels =
                changed_pixels
                    .checked_add(1)
                    .ok_or(ProbeError::ArithmeticOverflow {
                        quality,
                        field: "changed-pixel count",
                    })?;
        }
        if source_pixel[3] == 0 && source_pixel[..3] != [0, 0, 0] {
            if decoded_pixel[..3] != [0, 0, 0] {
                decoded_nonzero_hidden_rgb_pixels += 1;
            }
            for channel in 0..3 {
                let delta = source_pixel[channel].abs_diff(decoded_pixel[channel]);
                hidden_rgb_maximum_channel_delta = hidden_rgb_maximum_channel_delta.max(delta);
                hidden_rgb_absolute_error_sum = hidden_rgb_absolute_error_sum
                    .checked_add(u64::from(delta))
                    .ok_or(ProbeError::ArithmeticOverflow {
                        quality,
                        field: "hidden RGB absolute error sum",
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
    for value in [
        facts.planes.container_sha256.as_str(),
        facts.planes.primary_sample_sha256.as_str(),
        facts.planes.alpha_sample_sha256.as_str(),
        facts.planes.primary_y_plane_sha256.as_str(),
        facts.planes.primary_u_plane_sha256.as_str(),
        facts.planes.primary_v_plane_sha256.as_str(),
        facts.planes.alpha_y_plane_sha256.as_str(),
    ] {
        digest.update(value.as_bytes());
        digest.update([0]);
    }
    digest.update(facts.planes.primary_y_stride.to_be_bytes());
    digest.update(facts.planes.primary_u_stride.to_be_bytes());
    digest.update(facts.planes.primary_v_stride.to_be_bytes());
    digest.update(facts.planes.alpha_y_stride.to_be_bytes());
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

fn alpha_sha256_hex(rgba: &[u8]) -> String {
    let mut digest = Sha256::new();
    for pixel in rgba.chunks_exact(4) {
        digest.update([pixel[3]]);
    }
    format!("{:x}", digest.finalize())
}

fn hex32(bytes: &[u8; 32]) -> String {
    format!("{:x}", bytes)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn frozen_procedural_fixture_matches_definition_input_identities() {
        let rgba = fixture().expect("fixture allocation");
        let (alpha_sha256, population) = alpha_facts(&rgba);
        assert_eq!(rgba.len(), 4_292);
        assert_eq!(sha256_hex(&rgba), EXPECTED_SOURCE_RGBA_SHA256);
        assert_eq!(alpha_sha256, EXPECTED_SOURCE_ALPHA_SHA256);
        assert_eq!(hidden_rgb_sha256(&rgba), EXPECTED_HIDDEN_RGB_SHA256);
        assert_eq!(population.level_count, 256);
        assert_eq!(population.transparent_pixels, EXPECTED_ZERO_ALPHA_SAMPLES);
        assert_eq!(population.partial_pixels, EXPECTED_PARTIAL_ALPHA_SAMPLES);
        assert_eq!(population.opaque_pixels, EXPECTED_FULL_ALPHA_SAMPLES);
        assert_eq!(
            population.dirty_transparent_pixels,
            population.transparent_pixels
        );
    }

    #[cfg(feature = "native-diagnostic")]
    #[test]
    fn narrow_extractor_accepts_emitted_container_at_boundary_qualities() {
        for (width, height, quality) in
            [(1, 1, 1), (2, 3, 50), (FIXTURE_WIDTH, FIXTURE_HEIGHT, 100)]
        {
            let rgba = fixture_at(width, height);
            let encoded = encoder::encode_rgba8(
                width,
                height,
                &rgba,
                encoder::EncodeOptions::new(quality).expect("quality"),
            )
            .expect("encode requires native opt-in");
            let samples = bg_avif_libgav1_probe::extract_candidate_samples(encoded.as_bytes())
                .expect("extractor accepts emitted container");
            assert_eq!(
                (samples.profile.width, samples.profile.height),
                (width, height)
            );
            assert!(!samples.primary.is_empty());
            assert!(!samples.alpha.is_empty());
        }
    }

    #[cfg(feature = "native-diagnostic")]
    #[test]
    fn all_qualities_cross_the_independent_libgav1_decoder() {
        let sweep = run_all_qualities().expect("independent cross-binding diagnostic");
        assert_eq!(sweep.contract_id, CONTRACT_ID);
        assert_eq!((sweep.width, sweep.height), (FIXTURE_WIDTH, FIXTURE_HEIGHT));
        assert_eq!(sweep.source_rgba_sha256, EXPECTED_SOURCE_RGBA_SHA256);
        assert_eq!(sweep.source_alpha_sha256, EXPECTED_SOURCE_ALPHA_SHA256);
        assert_eq!(sweep.hidden_rgb_sha256, EXPECTED_HIDDEN_RGB_SHA256);
        assert_eq!(sweep.qualities.len(), QUALITY_COUNT);
        assert_eq!(sweep.source_alpha.level_count, 256);
        assert_eq!(
            sweep.source_alpha.dirty_transparent_pixels,
            sweep.source_alpha.transparent_pixels
        );

        for (index, facts) in sweep.qualities.iter().enumerate() {
            assert_eq!(facts.quality as usize, index + 1);
            assert!(facts.encoded_bytes > 0);
            assert!(facts.encoded_bytes <= encoder::MAX_OUTPUT_BYTES);
            assert_eq!(facts.planes.container_sha256.len(), 64);
            assert_ne!(
                facts.planes.primary_sample_sha256,
                facts.planes.alpha_sample_sha256
            );
            assert!(facts.rgb.decoded_nonzero_hidden_rgb_pixels > 0);
            assert_eq!(facts.rgb.hidden_rgb_maximum_channel_delta, 0);
        }

        let quality_100 = sweep.qualities.last().expect("quality 100 facts");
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
            "independent cross-binding diagnostic={} source_rgba={} source_alpha={} hidden_rgb={}",
            sweep.diagnostic_sha256,
            sweep.source_rgba_sha256,
            sweep.source_alpha_sha256,
            sweep.hidden_rgb_sha256,
        );
    }

    #[cfg(feature = "native-diagnostic")]
    #[test]
    fn repeated_runs_are_byte_identical_for_every_quality() {
        let first = run_all_qualities().expect("first sweep");
        let second = run_all_qualities().expect("second sweep");
        assert_eq!(first, second);
    }

    fn fixture_at(width: u32, height: u32) -> Vec<u8> {
        let mut rgba = Vec::with_capacity(width as usize * height as usize * 4);
        for y in 0..height {
            for x in 0..width {
                let index = y * width + x;
                let mut red = (47 * x + 11 * y + if x >= 18 { 73 } else { 0 }) & 0xFF;
                let green = (13 * x + 53 * y + if y >= 14 { 91 } else { 0 }) & 0xFF;
                let mut blue =
                    (29 * x + 31 * y + if (x + y).is_multiple_of(7) { 127 } else { 0 }) & 0xFF;
                let mut alpha = (index * 73) & 0xFF;
                if x < 5 && y < 5 {
                    alpha = 0;
                } else if x >= 31 && y >= 23 {
                    alpha = 255;
                } else if x == 18 || y == 14 {
                    alpha = if (x + y).is_multiple_of(2) { 0 } else { 255 };
                }
                if alpha == 0 {
                    red = (red + 17) & 0xFF;
                    green = (green + 31) & 0xFF;
                    blue = (blue + 47) & 0xFF;
                    if red == 0 && green == 0 && blue == 0 {
                        blue = 1;
                    }
                }
                rgba.extend_from_slice(&[red as u8, green as u8, blue as u8, alpha as u8]);
            }
        }
        rgba
    }
}
