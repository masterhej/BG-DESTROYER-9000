//! Qualification-only, bounded AVIF decode probe over libavif.
//!
//! This crate is deliberately outside the production Cargo workspace. Its
//! native dependency is opt-in and exact-version gated by `build.rs`.

#![deny(unsafe_op_in_unsafe_fn)]

mod container;
mod sequence;

pub use container::{ContainerError, ContainerFacts, PropertyFacts};
pub use sequence::{SequenceHeaderError, SequenceHeaderFacts};

use std::error::Error;
use std::ffi::{CStr, c_char, c_int};
use std::fmt;
use std::marker::PhantomData;
use std::ptr::NonNull;

pub const LIBAVIF_VERSION: &str = "1.4.2";
pub const DAV1D_VERSION: &str = "1.5.3";
pub const AOM_VERSION: &str = "3.14.1";
pub const MAX_ENCODED_BYTES: usize = 64 * 1024 * 1024;
pub const MAX_METADATA_BYTES: usize = 8 * 1024 * 1024;
pub const MAX_DIMENSION: u32 = 16_384;
pub const MAX_PIXELS: u32 = 64_000_000;
/// Maximum aggregate bytes simultaneously owned by Rust for decoded RGBA
/// planes. A non-identity transform needs both the native-conversion output and
/// one final transformed plane, so its per-image allowance is half this value.
pub const MAX_RUST_RGBA_WORKING_SET_BYTES: usize = MAX_PIXELS as usize * 4;

const AVIF_RESULT_OK: c_int = 0;
const TRANSFORM_PASP: u32 = 1 << 0;
const TRANSFORM_CLAP: u32 = 1 << 1;
const TRANSFORM_IROT: u32 = 1 << 2;
const TRANSFORM_IMIR: u32 = 1 << 3;
const KNOWN_TRANSFORMS: u32 = TRANSFORM_PASP | TRANSFORM_CLAP | TRANSFORM_IROT | TRANSFORM_IMIR;

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct NativeIdentity {
    pub profile: &'static str,
    pub libavif_version: String,
    pub codec_versions: String,
    /// Ordered archives, public headers, and C shim sources. Compiler tools and
    /// build flags have separate identities and are not included in this digest.
    pub source_input_set_sha256: &'static str,
    pub libavif_archive_sha256: &'static str,
    pub dav1d_archive_sha256: &'static str,
    pub aom_archive_sha256: Option<&'static str>,
    pub shim_c_sha256: &'static str,
    pub shim_header_sha256: &'static str,
    pub compiler_sha256: &'static str,
    pub archiver_sha256: &'static str,
    pub ranlib_sha256: &'static str,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum MirrorAxis {
    TopToBottom,
    LeftToRight,
}

#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub struct AppliedTransforms {
    pub counter_clockwise_quarter_turns: Option<u8>,
    pub mirror_axis: Option<MirrorAxis>,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct DecodeFacts {
    pub encoded_bytes: usize,
    pub raw_width: u32,
    pub raw_height: u32,
    pub alpha_present: bool,
    pub color_obu_bytes: u64,
    pub alpha_obu_bytes: u64,
    pub container: ContainerFacts,
    pub sequence_headers: Vec<SequenceHeaderFacts>,
    pub transforms: AppliedTransforms,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct DecodedImage {
    pub width: u32,
    pub height: u32,
    /// Straight (unassociated) RGBA8. RGB samples are not zeroed when alpha is
    /// zero; premultiplied AVIF input is rejected before decode.
    pub rgba: Vec<u8>,
    pub facts: DecodeFacts,
}

/// The furthest native stage entered by a failed decode attempt.
///
/// `FullDecodeEntered` changes immediately before the one non-interruptible
/// `avifDecoderNextImage` call. A caller must not infer a more precise state
/// from a [`DecodeError`] without this companion fact.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum DecodePhase {
    BeforeFullDecode,
    FullDecodeEntered,
}

#[derive(Debug)]
pub enum DecodeError {
    EmptyInput,
    EncodedLimit {
        actual: usize,
        maximum: usize,
    },
    Container(ContainerError),
    SequenceHeader(SequenceHeaderError),
    NativeIdentity {
        expected: String,
        actual: String,
    },
    NativeCreate,
    Native {
        stage: &'static str,
        result: String,
        diagnostic: String,
    },
    ContainerNativeMismatch {
        field: &'static str,
        preflight: String,
        native: String,
    },
    InvalidDimensions {
        width: u32,
        height: u32,
    },
    DimensionLimit {
        width: u32,
        height: u32,
        maximum: u32,
    },
    PixelLimit {
        pixels: u64,
        maximum: u32,
    },
    RustRgbaWorkingSetLimit {
        rgba_bytes: u64,
        buffer_count: u8,
        aggregate_bytes: u64,
        maximum: usize,
    },
    AllocationFailed {
        bytes: usize,
        purpose: &'static str,
    },
    InvalidRgbaBuffer {
        actual: usize,
        expected: usize,
    },
    ImageCount(u32),
    Sequence,
    Progressive,
    GainMap,
    UnsupportedBitDepth(u32),
    UnsupportedPixelFormat,
    IccProfile(u64),
    ExifMetadata(u64),
    HdrMetadata,
    UnsupportedColor {
        primaries: u32,
        transfer: u32,
        matrix: u32,
    },
    PixelAspectRatio,
    CleanAperture,
    UnknownTransformFlags(u32),
    InvalidRotation(u32),
    InvalidMirror(u32),
    PremultipliedAlpha,
    InvalidExtent {
        offset: u64,
        size: u64,
        encoded: usize,
    },
}

/// A typed decode failure paired with the truthful native progress boundary.
///
/// The legacy [`decode`] API intentionally returns only [`DecodeError`] for
/// compatibility. Qualification callers that need to report whether a full
/// native decode began must use [`decode_with_phase`].
#[derive(Debug)]
pub struct PhasedDecodeError {
    phase: DecodePhase,
    error: DecodeError,
}

impl PhasedDecodeError {
    #[must_use]
    pub const fn phase(&self) -> DecodePhase {
        self.phase
    }

    #[must_use]
    pub const fn error(&self) -> &DecodeError {
        &self.error
    }

    #[must_use]
    pub fn into_error(self) -> DecodeError {
        self.error
    }
}

impl fmt::Display for PhasedDecodeError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            formatter,
            "decode failed at {:?}: {}",
            self.phase, self.error
        )
    }
}

impl Error for PhasedDecodeError {
    fn source(&self) -> Option<&(dyn Error + 'static)> {
        Some(&self.error)
    }
}

impl fmt::Display for DecodeError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::EmptyInput => formatter.write_str("AVIF input is empty"),
            Self::EncodedLimit { actual, maximum } => {
                write!(
                    formatter,
                    "encoded input is {actual} bytes; maximum is {maximum}"
                )
            }
            Self::Container(error) => write!(formatter, "container preflight failed: {error}"),
            Self::SequenceHeader(error) => {
                write!(formatter, "AV1 Sequence Header preflight failed: {error}")
            }
            Self::NativeIdentity { expected, actual } => {
                write!(
                    formatter,
                    "native identity mismatch: expected {expected}, got {actual}"
                )
            }
            Self::NativeCreate => formatter.write_str("libavif decoder allocation failed"),
            Self::Native {
                stage,
                result,
                diagnostic,
            } => write!(formatter, "libavif {stage} failed: {result} ({diagnostic})"),
            Self::ContainerNativeMismatch {
                field,
                preflight,
                native,
            } => write!(
                formatter,
                "container/native {field} mismatch: preflight {preflight}, native {native}"
            ),
            Self::InvalidDimensions { width, height } => {
                write!(formatter, "invalid decoded dimensions {width}x{height}")
            }
            Self::DimensionLimit {
                width,
                height,
                maximum,
            } => write!(
                formatter,
                "decoded dimensions {width}x{height} exceed {maximum} per side"
            ),
            Self::PixelLimit { pixels, maximum } => {
                write!(
                    formatter,
                    "decoded image has {pixels} pixels; maximum is {maximum}"
                )
            }
            Self::RustRgbaWorkingSetLimit {
                rgba_bytes,
                buffer_count,
                aggregate_bytes,
                maximum,
            } => {
                write!(
                    formatter,
                    "Rust RGBA working set is {aggregate_bytes} bytes ({buffer_count} \
                     buffers of {rgba_bytes} bytes); maximum is {maximum}"
                )
            }
            Self::AllocationFailed { bytes, purpose } => {
                write!(formatter, "could not allocate {bytes} bytes for {purpose}")
            }
            Self::InvalidRgbaBuffer { actual, expected } => write!(
                formatter,
                "RGBA buffer has {actual} bytes; expected exactly {expected}"
            ),
            Self::ImageCount(count) => write!(formatter, "expected one still image, found {count}"),
            Self::Sequence => formatter.write_str("image-sequence tracks are unsupported"),
            Self::Progressive => formatter.write_str("progressive AVIF is unsupported"),
            Self::GainMap => formatter.write_str("gain-map AVIF is unsupported"),
            Self::UnsupportedBitDepth(depth) => {
                write!(formatter, "only 8-bit AVIF is qualified; found {depth}-bit")
            }
            Self::UnsupportedPixelFormat => formatter.write_str("missing AV1 color planes"),
            Self::IccProfile(bytes) => {
                write!(
                    formatter,
                    "ICC-bearing AVIF is not yet qualified ({bytes} bytes)"
                )
            }
            Self::ExifMetadata(bytes) => {
                write!(
                    formatter,
                    "Exif-bearing AVIF is not yet qualified ({bytes} bytes)"
                )
            }
            Self::HdrMetadata => formatter.write_str("HDR/light-level metadata is unsupported"),
            Self::UnsupportedColor {
                primaries,
                transfer,
                matrix,
            } => write!(
                formatter,
                "only explicit CICP 1/13/0 or 1/13/6 is qualified; found {primaries}/{transfer}/{matrix}"
            ),
            Self::PixelAspectRatio => formatter.write_str("pasp is not yet qualified"),
            Self::CleanAperture => formatter.write_str("clap is not yet qualified"),
            Self::UnknownTransformFlags(flags) => {
                write!(formatter, "unknown transform flags 0x{flags:x}")
            }
            Self::InvalidRotation(angle) => write!(formatter, "invalid irot angle {angle}"),
            Self::InvalidMirror(axis) => write!(formatter, "invalid imir axis {axis}"),
            Self::PremultipliedAlpha => {
                formatter.write_str("premultiplied AVIF alpha is not yet qualified")
            }
            Self::InvalidExtent {
                offset,
                size,
                encoded,
            } => write!(
                formatter,
                "declared sample extent {offset}+{size} escapes {encoded}-byte input"
            ),
        }
    }
}

impl Error for DecodeError {
    fn source(&self) -> Option<&(dyn Error + 'static)> {
        match self {
            Self::Container(error) => Some(error),
            Self::SequenceHeader(error) => Some(error),
            _ => None,
        }
    }
}

impl From<ContainerError> for DecodeError {
    fn from(error: ContainerError) -> Self {
        Self::Container(error)
    }
}

impl From<SequenceHeaderError> for DecodeError {
    fn from(error: SequenceHeaderError) -> Self {
        Self::SequenceHeader(error)
    }
}

/// Decodes the deliberately narrow qualification contract.
///
/// The encoded-size, BMFF, exact-extent OBU-envelope, and Sequence Header checks
/// happen before libavif parsing. Native parse receives the same fixed dimension,
/// pixel, image-count, strictness, source, backend, and thread limits; all surfaced
/// facts and the aggregate Rust RGBA working set are validated before AV1 decode.
/// Full-size Rust allocations are fallible. Native decoder/YUV allocations are not
/// yet comprehensively bounded.
pub fn decode(bytes: &[u8]) -> Result<DecodedImage, DecodeError> {
    decode_with_phase(bytes).map_err(PhasedDecodeError::into_error)
}

/// Decodes the qualification slice and preserves the full-decode progress fact on
/// failure.
///
/// All preflight and native-parse failures report [`DecodePhase::BeforeFullDecode`].
/// The phase flips immediately before `avifDecoderNextImage`; that native call and
/// every later failure report [`DecodePhase::FullDecodeEntered`].
pub fn decode_with_phase(bytes: &[u8]) -> Result<DecodedImage, PhasedDecodeError> {
    let mut phase = DecodePhase::BeforeFullDecode;
    decode_inner(bytes, &mut phase).map_err(|error| PhasedDecodeError { phase, error })
}

fn decode_inner(bytes: &[u8], phase: &mut DecodePhase) -> Result<DecodedImage, DecodeError> {
    if bytes.is_empty() {
        return Err(DecodeError::EmptyInput);
    }
    if bytes.len() > MAX_ENCODED_BYTES {
        return Err(DecodeError::EncodedLimit {
            actual: bytes.len(),
            maximum: MAX_ENCODED_BYTES,
        });
    }
    let inspection = container::inspect_for_decode(bytes, MAX_METADATA_BYTES)?;
    validate_native_identity()?;
    let sequence_headers = sequence::validate(bytes, &inspection.coded_items)?;
    let container = inspection.facts;

    let mut decoder = NativeDecoder::new(bytes)?;
    decoder.parse()?;
    let parsed = decoder.info()?;
    validate_container_native_contract(&container, &parsed)?;
    validate_sequence_native_contract(&sequence_headers, &parsed)?;
    let parsed_contract = validate_info(&parsed, bytes.len())?;

    decoder.next_image(phase)?;
    let decoded = decoder.info()?;
    validate_container_native_contract(&container, &decoded)?;
    validate_sequence_native_contract(&sequence_headers, &decoded)?;
    let decoded_contract = validate_info(&decoded, bytes.len())?;
    if parsed_contract.transforms != decoded_contract.transforms
        || parsed.width != decoded.width
        || parsed.height != decoded.height
        || parsed.depth != decoded.depth
    {
        return Err(DecodeError::Native {
            stage: "post-decode contract check",
            result: "container/bitstream disagreement".to_owned(),
            diagnostic: decoder.diagnostic(),
        });
    }

    let mut rgba =
        allocate_zeroed_rgba(decoded_contract.rgba_bytes, "native RGBA conversion output")?;
    decoder.convert_to_rgba8(&mut rgba)?;
    let (width, height, rgba) = apply_transforms(
        decoded.width,
        decoded.height,
        rgba,
        decoded_contract.transforms,
    )?;

    Ok(DecodedImage {
        width,
        height,
        rgba,
        facts: DecodeFacts {
            encoded_bytes: bytes.len(),
            raw_width: decoded.width,
            raw_height: decoded.height,
            alpha_present: decoded.alpha_present != 0,
            color_obu_bytes: decoded.color_obu_size,
            alpha_obu_bytes: decoded.alpha_obu_size,
            container,
            sequence_headers,
            transforms: decoded_contract.transforms,
        },
    })
}

fn enter_full_decode<T>(
    phase: &mut DecodePhase,
    native_call: impl FnOnce() -> Result<T, DecodeError>,
) -> Result<T, DecodeError> {
    *phase = DecodePhase::FullDecodeEntered;
    native_call()
}

#[must_use]
pub fn native_identity() -> NativeIdentity {
    let version = unsafe {
        // SAFETY: libavif returns a process-lifetime NUL-terminated version string.
        c_string(bg_avif_version())
    };
    let mut codecs = [0 as c_char; 256];
    unsafe {
        // SAFETY: the shim contract requires exactly a 256-byte writable buffer.
        bg_avif_codec_versions(codecs.as_mut_ptr());
    }
    let codec_versions = unsafe {
        // SAFETY: avifCodecVersions always NUL-terminates its 256-byte output.
        CStr::from_ptr(codecs.as_ptr())
            .to_string_lossy()
            .into_owned()
    };
    NativeIdentity {
        profile: env!("BG_AVIF_DECODE_PROFILE"),
        libavif_version: version,
        codec_versions,
        source_input_set_sha256: env!("BG_AVIF_SOURCE_INPUT_SET_SHA256"),
        libavif_archive_sha256: env!("BG_AVIF_LIBAVIF_ARCHIVE_SHA256"),
        dav1d_archive_sha256: env!("BG_AVIF_DAV1D_ARCHIVE_SHA256"),
        aom_archive_sha256: nonempty_identity(env!("BG_AVIF_AOM_ARCHIVE_SHA256")),
        shim_c_sha256: env!("BG_AVIF_SHIM_C_SHA256"),
        shim_header_sha256: env!("BG_AVIF_SHIM_HEADER_SHA256"),
        compiler_sha256: env!("BG_AVIF_CC_SHA256"),
        archiver_sha256: env!("BG_AVIF_AR_SHA256"),
        ranlib_sha256: env!("BG_AVIF_RANLIB_SHA256"),
    }
}

fn nonempty_identity(value: &'static str) -> Option<&'static str> {
    (!value.is_empty()).then_some(value)
}

fn validate_native_identity() -> Result<(), DecodeError> {
    let identity = native_identity();
    if identity.libavif_version != LIBAVIF_VERSION {
        return Err(DecodeError::NativeIdentity {
            expected: format!("libavif {LIBAVIF_VERSION}"),
            actual: identity.libavif_version,
        });
    }
    let (expected_codecs, aom_archive_required) = match identity.profile {
        "decoder-only-v1" => (format!("dav1d [dec]:{DAV1D_VERSION}"), false),
        "combined-candidate-v1" => (
            format!("dav1d [dec]:{DAV1D_VERSION}, aom [enc]:v{AOM_VERSION}"),
            true,
        ),
        profile => {
            return Err(DecodeError::NativeIdentity {
                expected: "decoder-only-v1 or combined-candidate-v1 profile".to_owned(),
                actual: profile.to_owned(),
            });
        }
    };
    if identity.codec_versions != expected_codecs
        || identity.aom_archive_sha256.is_some() != aom_archive_required
    {
        return Err(DecodeError::NativeIdentity {
            expected: format!(
                "exact profile-bound codec inventory {expected_codecs:?} with aom archive required={aom_archive_required}"
            ),
            actual: format!(
                "codec inventory {:?}, aom archive present={}",
                identity.codec_versions,
                identity.aom_archive_sha256.is_some()
            ),
        });
    }
    Ok(())
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
struct ValidatedImageContract {
    transforms: AppliedTransforms,
    rgba_bytes: usize,
}

fn validate_info(
    info: &NativeInfo,
    encoded_len: usize,
) -> Result<ValidatedImageContract, DecodeError> {
    if info.width == 0 || info.height == 0 {
        return Err(DecodeError::InvalidDimensions {
            width: info.width,
            height: info.height,
        });
    }
    if info.width > MAX_DIMENSION || info.height > MAX_DIMENSION {
        return Err(DecodeError::DimensionLimit {
            width: info.width,
            height: info.height,
            maximum: MAX_DIMENSION,
        });
    }
    let pixels = u64::from(info.width) * u64::from(info.height);
    if pixels > u64::from(MAX_PIXELS) {
        return Err(DecodeError::PixelLimit {
            pixels,
            maximum: MAX_PIXELS,
        });
    }
    if info.image_count != 1 {
        return Err(DecodeError::ImageCount(info.image_count));
    }
    if info.sequence_track_present != 0 {
        return Err(DecodeError::Sequence);
    }
    if info.progressive_state != 0 {
        return Err(DecodeError::Progressive);
    }
    if info.gain_map_present != 0 {
        return Err(DecodeError::GainMap);
    }
    if info.depth != 8 {
        return Err(DecodeError::UnsupportedBitDepth(info.depth));
    }
    if info.yuv_format == 0 {
        return Err(DecodeError::UnsupportedPixelFormat);
    }
    if info.icc_size != 0 {
        return Err(DecodeError::IccProfile(info.icc_size));
    }
    if info.exif_size != 0 {
        return Err(DecodeError::ExifMetadata(info.exif_size));
    }
    if info.clli_max_cll != 0 || info.clli_max_pall != 0 {
        return Err(DecodeError::HdrMetadata);
    }
    if (
        info.color_primaries,
        info.transfer_characteristics,
        info.matrix_coefficients,
    ) != (1, 13, 6)
        && (
            info.color_primaries,
            info.transfer_characteristics,
            info.matrix_coefficients,
        ) != (1, 13, 0)
    {
        return Err(DecodeError::UnsupportedColor {
            primaries: info.color_primaries,
            transfer: info.transfer_characteristics,
            matrix: info.matrix_coefficients,
        });
    }
    if info.transform_flags & !KNOWN_TRANSFORMS != 0 {
        return Err(DecodeError::UnknownTransformFlags(
            info.transform_flags & !KNOWN_TRANSFORMS,
        ));
    }
    if info.transform_flags & TRANSFORM_PASP != 0 {
        return Err(DecodeError::PixelAspectRatio);
    }
    if info.transform_flags & TRANSFORM_CLAP != 0 {
        return Err(DecodeError::CleanAperture);
    }
    if info.alpha_present != 0 && info.alpha_premultiplied != 0 {
        return Err(DecodeError::PremultipliedAlpha);
    }
    let rotation = if info.transform_flags & TRANSFORM_IROT != 0 {
        let angle = u8::try_from(info.irot_angle)
            .ok()
            .filter(|angle| *angle <= 3)
            .ok_or(DecodeError::InvalidRotation(info.irot_angle))?;
        Some(angle)
    } else {
        None
    };
    let mirror_axis = if info.transform_flags & TRANSFORM_IMIR != 0 {
        Some(match info.imir_axis {
            0 => MirrorAxis::TopToBottom,
            1 => MirrorAxis::LeftToRight,
            axis => return Err(DecodeError::InvalidMirror(axis)),
        })
    } else {
        None
    };
    let extent_end = info
        .extent_offset
        .checked_add(info.extent_size)
        .filter(|end| *end <= encoded_len as u64);
    if info.extent_size == 0 || extent_end.is_none() {
        return Err(DecodeError::InvalidExtent {
            offset: info.extent_offset,
            size: info.extent_size,
            encoded: encoded_len,
        });
    }
    let transforms = AppliedTransforms {
        counter_clockwise_quarter_turns: rotation,
        mirror_axis,
    };
    let rgba_bytes = validate_rust_rgba_working_set(info.width, info.height, transforms)?;
    Ok(ValidatedImageContract {
        transforms,
        rgba_bytes,
    })
}

fn validate_container_native_contract(
    container: &ContainerFacts,
    info: &NativeInfo,
) -> Result<(), DecodeError> {
    let properties = &container.properties;
    require_native_fact("width", properties.width, info.width)?;
    require_native_fact("height", properties.height, info.height)?;
    require_native_fact(
        "bit depth",
        u32::from(properties.color_bit_depth),
        info.depth,
    )?;
    require_native_fact(
        "pixel format",
        u32::from(properties.expected_yuv_format),
        info.yuv_format,
    )?;
    require_native_fact("range", u32::from(properties.full_range), info.yuv_range)?;
    require_native_fact(
        "alpha presence",
        u32::from(properties.alpha_channels.is_some()),
        info.alpha_present,
    )?;
    require_native_fact(
        "colour primaries",
        u32::from(properties.color_primaries),
        info.color_primaries,
    )?;
    require_native_fact(
        "transfer characteristics",
        u32::from(properties.transfer_characteristics),
        info.transfer_characteristics,
    )?;
    require_native_fact(
        "matrix coefficients",
        u32::from(properties.matrix_coefficients),
        info.matrix_coefficients,
    )?;
    let expected_transform_flags = properties.rotation.map_or(0, |_| TRANSFORM_IROT)
        | properties.mirror_axis.map_or(0, |_| TRANSFORM_IMIR);
    require_native_fact(
        "transform flags",
        expected_transform_flags,
        info.transform_flags,
    )?;
    if let Some(rotation) = properties.rotation {
        require_native_fact("rotation", u32::from(rotation), info.irot_angle)?;
    }
    if let Some(axis) = properties.mirror_axis {
        require_native_fact("mirror axis", u32::from(axis), info.imir_axis)?;
    }
    Ok(())
}

fn validate_sequence_native_contract(
    sequence_headers: &[SequenceHeaderFacts],
    info: &NativeInfo,
) -> Result<(), DecodeError> {
    let primary = sequence_headers
        .iter()
        .find(|facts| facts.is_primary)
        .ok_or_else(|| DecodeError::ContainerNativeMismatch {
            field: "primary Sequence Header",
            preflight: "missing".to_owned(),
            native: "present".to_owned(),
        })?;
    require_native_fact(
        "Sequence Header bit depth",
        u32::from(primary.bit_depth),
        info.depth,
    )?;
    require_native_fact(
        "Sequence Header pixel format",
        u32::from(primary.expected_yuv_format),
        info.yuv_format,
    )?;
    require_native_fact(
        "Sequence Header range",
        u32::from(primary.full_range),
        info.yuv_range,
    )?;
    for (field, sequence, native) in [
        (
            "Sequence Header colour primaries",
            u32::from(primary.color_primaries),
            info.color_primaries,
        ),
        (
            "Sequence Header transfer characteristics",
            u32::from(primary.transfer_characteristics),
            info.transfer_characteristics,
        ),
        (
            "Sequence Header matrix coefficients",
            u32::from(primary.matrix_coefficients),
            info.matrix_coefficients,
        ),
    ] {
        // An AV1 value of 2 is explicitly unspecified; the reviewed nclx
        // property then supplies the native image fact. Every explicit value
        // must remain identical through libavif parse and decode.
        if sequence != 2 {
            require_native_fact(field, sequence, native)?;
        }
    }
    if info.width > primary.max_width {
        return Err(DecodeError::ContainerNativeMismatch {
            field: "Sequence Header maximum width",
            preflight: format!("at most {}", primary.max_width),
            native: info.width.to_string(),
        });
    }
    if info.height > primary.max_height {
        return Err(DecodeError::ContainerNativeMismatch {
            field: "Sequence Header maximum height",
            preflight: format!("at most {}", primary.max_height),
            native: info.height.to_string(),
        });
    }
    Ok(())
}

fn require_native_fact<T>(field: &'static str, preflight: T, native: T) -> Result<(), DecodeError>
where
    T: Eq + fmt::Display,
{
    if preflight != native {
        return Err(DecodeError::ContainerNativeMismatch {
            field,
            preflight: preflight.to_string(),
            native: native.to_string(),
        });
    }
    Ok(())
}

fn validate_rust_rgba_working_set(
    width: u32,
    height: u32,
    transforms: AppliedTransforms,
) -> Result<usize, DecodeError> {
    let buffer_count = if transforms_need_output(transforms) {
        2u8
    } else {
        1u8
    };
    let rgba_bytes = u64::from(width)
        .checked_mul(u64::from(height))
        .and_then(|pixels| pixels.checked_mul(4))
        .ok_or(DecodeError::RustRgbaWorkingSetLimit {
            rgba_bytes: u64::MAX,
            buffer_count,
            aggregate_bytes: u64::MAX,
            maximum: MAX_RUST_RGBA_WORKING_SET_BYTES,
        })?;
    let aggregate_bytes = rgba_bytes.checked_mul(u64::from(buffer_count)).ok_or(
        DecodeError::RustRgbaWorkingSetLimit {
            rgba_bytes,
            buffer_count,
            aggregate_bytes: u64::MAX,
            maximum: MAX_RUST_RGBA_WORKING_SET_BYTES,
        },
    )?;
    if aggregate_bytes > MAX_RUST_RGBA_WORKING_SET_BYTES as u64 {
        return Err(DecodeError::RustRgbaWorkingSetLimit {
            rgba_bytes,
            buffer_count,
            aggregate_bytes,
            maximum: MAX_RUST_RGBA_WORKING_SET_BYTES,
        });
    }
    usize::try_from(rgba_bytes).map_err(|_| DecodeError::RustRgbaWorkingSetLimit {
        rgba_bytes,
        buffer_count,
        aggregate_bytes,
        maximum: MAX_RUST_RGBA_WORKING_SET_BYTES,
    })
}

fn transforms_need_output(transforms: AppliedTransforms) -> bool {
    transforms
        .counter_clockwise_quarter_turns
        .is_some_and(|angle| angle != 0)
        || transforms.mirror_axis.is_some()
}

fn allocate_zeroed_rgba(bytes: usize, purpose: &'static str) -> Result<Vec<u8>, DecodeError> {
    let mut rgba = Vec::new();
    rgba.try_reserve_exact(bytes)
        .map_err(|_| DecodeError::AllocationFailed { bytes, purpose })?;
    rgba.resize(bytes, 0);
    Ok(rgba)
}

fn apply_transforms(
    width: u32,
    height: u32,
    rgba: Vec<u8>,
    transforms: AppliedTransforms,
) -> Result<(u32, u32, Vec<u8>), DecodeError> {
    let expected = validate_rust_rgba_working_set(width, height, transforms)?;
    if rgba.len() != expected {
        return Err(DecodeError::InvalidRgbaBuffer {
            actual: rgba.len(),
            expected,
        });
    }
    let angle = transforms.counter_clockwise_quarter_turns.unwrap_or(0);
    if angle > 3 {
        return Err(DecodeError::InvalidRotation(u32::from(angle)));
    }
    if !transforms_need_output(transforms) {
        return Ok((width, height, rgba));
    }

    let (output_width, output_height) = if angle.is_multiple_of(2) {
        (width, height)
    } else {
        (height, width)
    };
    let mut transformed = allocate_zeroed_rgba(expected, "transformed RGBA output")?;
    for y in 0..height {
        for x in 0..width {
            let (rotated_x, rotated_y) = match angle {
                0 => (x, y),
                1 => (y, width - 1 - x),
                2 => (width - 1 - x, height - 1 - y),
                3 => (height - 1 - y, x),
                _ => return Err(DecodeError::InvalidRotation(u32::from(angle))),
            };
            let (output_x, output_y) = match transforms.mirror_axis {
                None => (rotated_x, rotated_y),
                Some(MirrorAxis::TopToBottom) => (rotated_x, output_height - 1 - rotated_y),
                Some(MirrorAxis::LeftToRight) => (output_width - 1 - rotated_x, rotated_y),
            };
            copy_pixel(
                &rgba,
                width,
                x,
                y,
                &mut transformed,
                output_width,
                output_x,
                output_y,
            );
        }
    }
    Ok((output_width, output_height, transformed))
}

#[allow(clippy::too_many_arguments)]
fn copy_pixel(
    source: &[u8],
    source_width: u32,
    source_x: u32,
    source_y: u32,
    destination: &mut [u8],
    destination_width: u32,
    destination_x: u32,
    destination_y: u32,
) {
    let source_offset = ((source_y as usize * source_width as usize) + source_x as usize) * 4;
    let destination_offset =
        ((destination_y as usize * destination_width as usize) + destination_x as usize) * 4;
    destination[destination_offset..destination_offset + 4]
        .copy_from_slice(&source[source_offset..source_offset + 4]);
}

#[repr(C)]
struct BgAvifDecoder {
    _private: [u8; 0],
}

#[repr(C)]
#[derive(Clone, Copy, Debug, Default)]
struct NativeInfo {
    width: u32,
    height: u32,
    depth: u32,
    image_count: u32,
    progressive_state: u32,
    transform_flags: u32,
    yuv_format: u32,
    yuv_range: u32,
    alpha_present: u32,
    alpha_premultiplied: u32,
    sequence_track_present: u32,
    gain_map_present: u32,
    irot_angle: u32,
    imir_axis: u32,
    color_primaries: u32,
    transfer_characteristics: u32,
    matrix_coefficients: u32,
    clli_max_cll: u32,
    clli_max_pall: u32,
    icc_size: u64,
    exif_size: u64,
    color_obu_size: u64,
    alpha_obu_size: u64,
    extent_offset: u64,
    extent_size: u64,
}

unsafe extern "C" {
    fn bg_avif_version() -> *const c_char;
    fn bg_avif_codec_versions(output: *mut c_char);
    fn bg_avif_result_string(result: c_int) -> *const c_char;
    fn bg_avif_decoder_create(pixel_limit: u32, dimension_limit: u32) -> *mut BgAvifDecoder;
    fn bg_avif_decoder_destroy(decoder: *mut BgAvifDecoder);
    fn bg_avif_decoder_set_memory(
        decoder: *mut BgAvifDecoder,
        bytes: *const u8,
        length: usize,
    ) -> c_int;
    fn bg_avif_decoder_parse(decoder: *mut BgAvifDecoder) -> c_int;
    fn bg_avif_decoder_info(decoder: *mut BgAvifDecoder, output: *mut NativeInfo) -> c_int;
    fn bg_avif_decoder_next_image(decoder: *mut BgAvifDecoder) -> c_int;
    fn bg_avif_decoder_to_rgba8(
        decoder: *mut BgAvifDecoder,
        output: *mut u8,
        output_size: usize,
    ) -> c_int;
    fn bg_avif_decoder_diagnostic(decoder: *const BgAvifDecoder) -> *const c_char;
}

struct NativeDecoder<'input> {
    inner: NonNull<BgAvifDecoder>,
    _input: PhantomData<&'input [u8]>,
}

impl<'input> NativeDecoder<'input> {
    fn new(bytes: &'input [u8]) -> Result<Self, DecodeError> {
        let inner = unsafe {
            // SAFETY: fixed nonzero limits satisfy the C constructor contract.
            bg_avif_decoder_create(MAX_PIXELS, MAX_DIMENSION)
        };
        let decoder = Self {
            inner: NonNull::new(inner).ok_or(DecodeError::NativeCreate)?,
            _input: PhantomData,
        };
        let result = unsafe {
            // SAFETY: bytes remains alive for `'input`, which outlives decoder;
            // libavif does not copy this memory.
            bg_avif_decoder_set_memory(decoder.inner.as_ptr(), bytes.as_ptr(), bytes.len())
        };
        decoder.check("set memory", result)?;
        Ok(decoder)
    }

    fn parse(&mut self) -> Result<(), DecodeError> {
        let result = unsafe {
            // SAFETY: inner is a live decoder uniquely owned by this wrapper.
            bg_avif_decoder_parse(self.inner.as_ptr())
        };
        self.check("parse", result)
    }

    fn info(&mut self) -> Result<NativeInfo, DecodeError> {
        let mut info = NativeInfo::default();
        let result = unsafe {
            // SAFETY: output points to a correctly sized initialized C layout.
            bg_avif_decoder_info(self.inner.as_ptr(), &mut info)
        };
        self.check("inspect", result)?;
        Ok(info)
    }

    fn next_image(&mut self, phase: &mut DecodePhase) -> Result<(), DecodeError> {
        enter_full_decode(phase, || {
            let result = unsafe {
                // SAFETY: parse succeeded and the strict contract permits one frame.
                bg_avif_decoder_next_image(self.inner.as_ptr())
            };
            self.check("decode", result)
        })
    }

    fn convert_to_rgba8(&mut self, output: &mut [u8]) -> Result<(), DecodeError> {
        let result = unsafe {
            // SAFETY: output is the checked width*height*4 allocation and remains
            // exclusively borrowed for the complete native conversion.
            bg_avif_decoder_to_rgba8(self.inner.as_ptr(), output.as_mut_ptr(), output.len())
        };
        self.check("RGBA conversion", result)
    }

    fn check(&self, stage: &'static str, result: c_int) -> Result<(), DecodeError> {
        if result == AVIF_RESULT_OK {
            return Ok(());
        }
        let result_string = unsafe {
            // SAFETY: libavif returns a process-lifetime result string.
            c_string(bg_avif_result_string(result))
        };
        Err(DecodeError::Native {
            stage,
            result: result_string,
            diagnostic: self.diagnostic(),
        })
    }

    fn diagnostic(&self) -> String {
        unsafe {
            // SAFETY: pointer is valid while the decoder is live and refers to
            // its fixed NUL-terminated diagnostics buffer.
            c_string(bg_avif_decoder_diagnostic(self.inner.as_ptr()))
        }
    }
}

impl Drop for NativeDecoder<'_> {
    fn drop(&mut self) {
        unsafe {
            // SAFETY: this is the sole owner and destruction happens exactly once.
            bg_avif_decoder_destroy(self.inner.as_ptr());
        }
    }
}

unsafe fn c_string(pointer: *const c_char) -> String {
    if pointer.is_null() {
        return "<null>".to_owned();
    }
    unsafe { CStr::from_ptr(pointer) }
        .to_string_lossy()
        .into_owned()
}

#[cfg(test)]
mod tests {
    use super::*;
    use png::{BitDepth, ColorType, Encoder};
    use std::ffi::OsString;
    use std::fs::{self, File};
    use std::io::BufWriter;
    use std::path::{Path, PathBuf};
    use std::process::Command;
    use std::sync::atomic::{AtomicU64, Ordering};

    #[test]
    fn phase_bearing_decode_keeps_preflight_failures_before_full_decode() {
        let error = decode_with_phase(&[]).expect_err("empty input must fail");
        assert_eq!(error.phase(), DecodePhase::BeforeFullDecode);
        assert!(matches!(error.error(), DecodeError::EmptyInput));

        assert!(matches!(decode(&[]), Err(DecodeError::EmptyInput)));
    }

    #[test]
    fn full_decode_boundary_marks_phase_before_propagating_native_error() {
        let mut phase = DecodePhase::BeforeFullDecode;
        let result: Result<(), DecodeError> =
            enter_full_decode(&mut phase, || Err(DecodeError::NativeCreate));
        let error = result.expect_err("simulated native full-decode failure must propagate");
        assert_eq!(phase, DecodePhase::FullDecodeEntered);
        assert!(matches!(error, DecodeError::NativeCreate));
    }

    #[test]
    fn native_identity_reports_the_exact_profile_and_build_inputs() {
        validate_native_identity().expect("reviewed native identity");
        let identity = native_identity();
        match identity.profile {
            "decoder-only-v1" => {
                assert_eq!(
                    identity.libavif_archive_sha256,
                    "72e4b44c1b95fbdcc459f9d98a169828037805d3a4835a467d0c06dddfdd98b0"
                );
                assert_eq!(identity.aom_archive_sha256, None);
                assert_eq!(
                    identity.source_input_set_sha256,
                    "8088cc953a40795754a1c9b58d10b68b586422f28288357c368bc33a18497de5"
                );
            }
            "combined-candidate-v1" => {
                assert_eq!(
                    identity.libavif_archive_sha256,
                    "d5833a0d282d5b6c3439b9b834c26de3e0368e84eacaa841d7b5981caac6a9d7"
                );
                assert_eq!(
                    identity.aom_archive_sha256,
                    Some("9a1c2a1f763ad7eb9f874895142a514998bd40ca75b5b3dc2820d3a217a901d4")
                );
                assert_eq!(
                    identity.source_input_set_sha256,
                    "5c171a32438de2a120078fa431fb214f6bb04a8e0ac1352c0ba26430da9fa573"
                );
            }
            profile => panic!("unexpected compile-time native profile {profile}"),
        }
        assert_eq!(
            identity.dav1d_archive_sha256,
            "8411d093b320d1c9098b2cc6cdc80f3ff5578b78dc3a5a692bff153658af3df5"
        );
        assert_eq!(
            identity.shim_c_sha256,
            "3c5ac7b2d6e9ae548dcc85156d3870444533688e7228334cbbb1745957ac50c9"
        );
        assert_eq!(
            identity.shim_header_sha256,
            "9c561678f008393b6033d38f68149f4d57c2abc1aba789a7ccd850c6b1631ce1"
        );
        assert_eq!(
            identity.compiler_sha256,
            "968a5cf67c518bbdaa34943da63f469bff2821f0453946375c76fc03f8cf691e"
        );
        assert_eq!(
            identity.archiver_sha256,
            "137630253ba0e8574753b71aee4940d6037df4cfd0fd7aefaf198c9ace6b8aed"
        );
        assert_eq!(
            identity.ranlib_sha256,
            "b3ccd88d1c4bbeff5612a8bd0be6fd6bb09c2fcf1f717350fb5f04787c70bc8e"
        );
    }

    #[test]
    fn rotate_then_mirror_matches_the_miaf_order() {
        let pixels: Vec<u8> = (1..=6).flat_map(|value| [value, 0, 0, 255]).collect();
        let transforms = AppliedTransforms {
            counter_clockwise_quarter_turns: Some(1),
            mirror_axis: Some(MirrorAxis::LeftToRight),
        };
        let (width, height, transformed) =
            apply_transforms(3, 2, pixels, transforms).expect("valid transform");
        assert_eq!((width, height), (2, 3));
        let red: Vec<u8> = transformed.chunks_exact(4).map(|pixel| pixel[0]).collect();
        assert_eq!(red, [6, 3, 5, 2, 4, 1]);
    }

    #[test]
    fn combined_transform_matches_independent_matrix_reference() {
        let pixels: Vec<u8> = (1..=6).flat_map(|value| [value, 0, 0, 255]).collect();
        for angle in 0..=3 {
            for mirror_axis in [
                None,
                Some(MirrorAxis::TopToBottom),
                Some(MirrorAxis::LeftToRight),
            ] {
                let transforms = AppliedTransforms {
                    counter_clockwise_quarter_turns: Some(angle),
                    mirror_axis,
                };
                let actual = apply_transforms(3, 2, pixels.clone(), transforms)
                    .expect("valid transform combination");
                let expected = reference_transform(3, 2, &pixels, transforms);
                assert_eq!(actual, expected, "angle {angle}, mirror {mirror_axis:?}");
            }
        }
    }

    #[test]
    fn transformed_image_over_aggregate_cap_fails_predecode_contract() {
        let mut info = valid_native_info(10_000, 4_000);
        let untransformed = validate_info(&info, 2).expect("one 160 MB RGBA plane fits");
        assert_eq!(untransformed.rgba_bytes, 160_000_000);

        info.transform_flags = TRANSFORM_IROT;
        info.irot_angle = 1;
        assert!(matches!(
            validate_info(&info, 2),
            Err(DecodeError::RustRgbaWorkingSetLimit {
                rgba_bytes: 160_000_000,
                buffer_count: 2,
                aggregate_bytes: 320_000_000,
                maximum: MAX_RUST_RGBA_WORKING_SET_BYTES,
            })
        ));
    }

    #[test]
    fn property_preflight_is_cross_checked_against_native_parse_facts() {
        let container = ContainerFacts {
            declared_items: 2,
            coded_image_items: 2,
            extent_count: 2,
            located_bytes: 2,
            auxiliary_reference_present: true,
            properties: PropertyFacts {
                property_count: 8,
                association_count: 10,
                width: 3,
                height: 2,
                color_channels: 3,
                color_bit_depth: 8,
                alpha_channels: Some(1),
                alpha_bit_depth: Some(8),
                color_primaries: 1,
                transfer_characteristics: 13,
                matrix_coefficients: 6,
                full_range: true,
                expected_yuv_format: 1,
                sequence_profile: 1,
                sequence_level: 0,
                sequence_tier: false,
                monochrome: false,
                chroma_subsampling_x: false,
                chroma_subsampling_y: false,
                chroma_sample_position: 0,
                rotation: Some(1),
                mirror_axis: None,
            },
            metadata_bytes: 1,
        };
        let mut native = valid_native_info(3, 2);
        native.yuv_range = 1;
        native.alpha_present = 1;
        native.transform_flags = TRANSFORM_IROT;
        native.irot_angle = 1;
        assert!(validate_container_native_contract(&container, &native).is_ok());

        for (field, mutate) in [
            (
                "width",
                (|info: &mut NativeInfo| info.width = 4) as fn(&mut NativeInfo),
            ),
            ("height", |info: &mut NativeInfo| info.height = 3),
            ("bit depth", |info: &mut NativeInfo| info.depth = 10),
            ("pixel format", |info: &mut NativeInfo| info.yuv_format = 3),
            ("range", |info: &mut NativeInfo| info.yuv_range = 0),
            ("alpha presence", |info: &mut NativeInfo| {
                info.alpha_present = 0
            }),
            ("colour primaries", |info: &mut NativeInfo| {
                info.color_primaries = 2
            }),
            ("transfer characteristics", |info: &mut NativeInfo| {
                info.transfer_characteristics = 2;
            }),
            ("matrix coefficients", |info: &mut NativeInfo| {
                info.matrix_coefficients = 0;
            }),
            ("transform flags", |info: &mut NativeInfo| {
                info.transform_flags = 0
            }),
            ("rotation", |info: &mut NativeInfo| info.irot_angle = 2),
        ] {
            let mut mismatch = native;
            mutate(&mut mismatch);
            assert!(
                matches!(
                    validate_container_native_contract(&container, &mismatch),
                    Err(DecodeError::ContainerNativeMismatch {
                        field: actual,
                        ..
                    }) if actual == field
                ),
                "native {field} mismatch must fail closed"
            );
        }

        let mut mirrored_container = container;
        mirrored_container.properties.mirror_axis = Some(1);
        native.transform_flags |= TRANSFORM_IMIR;
        native.imir_axis = 1;
        assert!(validate_container_native_contract(&mirrored_container, &native).is_ok());
        native.imir_axis = 0;
        assert!(matches!(
            validate_container_native_contract(&mirrored_container, &native),
            Err(DecodeError::ContainerNativeMismatch {
                field: "mirror axis",
                ..
            })
        ));
    }

    #[test]
    fn sequence_header_preflight_is_cross_checked_against_native_facts() {
        let sequence = vec![valid_sequence_facts(3, 2)];
        let native = valid_native_info(3, 2);
        assert!(validate_sequence_native_contract(&sequence, &native).is_ok());

        for (field, mutate) in [
            (
                "Sequence Header bit depth",
                (|info: &mut NativeInfo| info.depth = 10) as fn(&mut NativeInfo),
            ),
            ("Sequence Header pixel format", |info| info.yuv_format = 3),
            ("Sequence Header range", |info| info.yuv_range = 1),
            ("Sequence Header colour primaries", |info| {
                info.color_primaries = 9;
            }),
            ("Sequence Header transfer characteristics", |info| {
                info.transfer_characteristics = 1;
            }),
            ("Sequence Header matrix coefficients", |info| {
                info.matrix_coefficients = 0;
            }),
        ] {
            let mut mismatch = native;
            mutate(&mut mismatch);
            assert!(matches!(
                validate_sequence_native_contract(&sequence, &mismatch),
                Err(DecodeError::ContainerNativeMismatch {
                    field: actual,
                    ..
                }) if actual == field
            ));
        }

        let mut too_wide = native;
        too_wide.width = 4;
        assert!(matches!(
            validate_sequence_native_contract(&sequence, &too_wide),
            Err(DecodeError::ContainerNativeMismatch {
                field: "Sequence Header maximum width",
                ..
            })
        ));
        let mut too_tall = native;
        too_tall.height = 3;
        assert!(matches!(
            validate_sequence_native_contract(&sequence, &too_tall),
            Err(DecodeError::ContainerNativeMismatch {
                field: "Sequence Header maximum height",
                ..
            })
        ));

        let mut unspecified = valid_sequence_facts(3, 2);
        unspecified.color_primaries = 2;
        unspecified.transfer_characteristics = 2;
        unspecified.matrix_coefficients = 2;
        assert!(validate_sequence_native_contract(&[unspecified], &native).is_ok());
    }

    #[test]
    fn full_size_allocations_are_fallible() {
        let error = allocate_zeroed_rgba(usize::MAX, "allocation failure test")
            .expect_err("capacity overflow must be returned, not panic");
        assert!(matches!(
            error,
            DecodeError::AllocationFailed {
                bytes: usize::MAX,
                purpose: "allocation failure test",
            }
        ));
    }

    #[test]
    fn transform_rejects_a_mismatched_input_plane() {
        let error = apply_transforms(
            2,
            2,
            vec![0; 15],
            AppliedTransforms {
                counter_clockwise_quarter_turns: Some(1),
                mirror_axis: None,
            },
        )
        .expect_err("short plane must be typed");
        assert!(matches!(
            error,
            DecodeError::InvalidRgbaBuffer {
                actual: 15,
                expected: 16,
            }
        ));
    }

    #[test]
    fn explicit_libavif_fixture_proves_transform_and_hidden_rgb() {
        let Some(avifenc) = explicit_avifenc_path() else {
            eprintln!("BG_DESTROYER_AVIFENC is unset; native fixture round trip not requested");
            return;
        };
        assert!(avifenc.is_file(), "explicit avifenc path must be a file");
        let version = command_text(&avifenc, &[OsString::from("--version")]);
        assert!(
            version.contains("Version: 1.4.2"),
            "fixture encoder must be libavif 1.4.2, got: {version}"
        );

        let temp = ProbeTempDir::new();
        let png_path = temp.path.join("source.png");
        let avif_path = temp.path.join("rotated.avif");
        let mirrored_avif_path = temp.path.join("rotated-mirrored.avif");
        let source = vec![
            255, 0, 0, 255, 0, 255, 0, 0, 0, 0, 255, 255, 255, 255, 0, 128, 255, 0, 255, 0, 0, 255,
            255, 255,
        ];
        write_rgba_png(&png_path, 3, 2, &source);
        let output = Command::new(&avifenc)
            .args([
                OsString::from("--lossless"),
                OsString::from("--jobs"),
                OsString::from("1"),
                OsString::from("--cicp"),
                OsString::from("1/13/0"),
                OsString::from("--irot"),
                OsString::from("1"),
                OsString::from("--"),
                png_path.as_os_str().to_owned(),
                avif_path.as_os_str().to_owned(),
            ])
            .output()
            .expect("run explicit avifenc");
        assert!(
            output.status.success(),
            "avifenc failed: {}",
            String::from_utf8_lossy(&output.stderr)
        );

        let encoded = fs::read(&avif_path).expect("read generated AVIF");
        let decoded = decode(&encoded).expect("decode generated AVIF");
        let (expected_width, expected_height, expected) = apply_transforms(
            3,
            2,
            source.clone(),
            AppliedTransforms {
                counter_clockwise_quarter_turns: Some(1),
                mirror_axis: None,
            },
        )
        .expect("valid expected transform");
        assert_eq!(
            (decoded.width, decoded.height),
            (expected_width, expected_height)
        );
        assert_eq!(decoded.rgba, expected, "lossless straight RGBA changed");
        assert_eq!(
            decoded.facts.transforms.counter_clockwise_quarter_turns,
            Some(1)
        );
        assert_eq!(decoded.facts.container.declared_items, 2);
        assert_eq!(decoded.facts.container.coded_image_items, 2);
        assert_eq!(decoded.facts.container.extent_count, 2);
        assert!(decoded.facts.container.located_bytes > 0);
        assert!(decoded.facts.container.auxiliary_reference_present);
        let properties = &decoded.facts.container.properties;
        assert_eq!(properties.property_count, 8);
        assert_eq!(properties.association_count, 10);
        assert_eq!((properties.width, properties.height), (3, 2));
        assert_eq!(properties.color_channels, 3);
        assert_eq!(properties.color_bit_depth, 8);
        assert_eq!(properties.alpha_channels, Some(1));
        assert_eq!(properties.alpha_bit_depth, Some(8));
        assert_eq!(
            (
                properties.color_primaries,
                properties.transfer_characteristics,
                properties.matrix_coefficients,
            ),
            (1, 13, 0)
        );
        assert!(properties.full_range);
        assert_eq!(properties.expected_yuv_format, 1);
        assert_eq!(properties.sequence_profile, 1);
        assert_eq!(properties.sequence_level, 0);
        assert!(!properties.sequence_tier);
        assert!(!properties.monochrome);
        assert!(!properties.chroma_subsampling_x);
        assert!(!properties.chroma_subsampling_y);
        assert_eq!(properties.chroma_sample_position, 0);
        assert_eq!(properties.rotation, Some(1));
        assert_eq!(properties.mirror_axis, None);
        assert_real_sequence_headers(&decoded.facts.sequence_headers, 3, 2);

        let output = Command::new(&avifenc)
            .args([
                OsString::from("--lossless"),
                OsString::from("--jobs"),
                OsString::from("1"),
                OsString::from("--cicp"),
                OsString::from("1/13/0"),
                OsString::from("--irot"),
                OsString::from("1"),
                OsString::from("--imir"),
                OsString::from("1"),
                OsString::from("--"),
                png_path.as_os_str().to_owned(),
                mirrored_avif_path.as_os_str().to_owned(),
            ])
            .output()
            .expect("run explicit mirrored avifenc fixture");
        assert!(
            output.status.success(),
            "avifenc mirrored fixture failed: {}",
            String::from_utf8_lossy(&output.stderr)
        );

        let encoded = fs::read(&mirrored_avif_path).expect("read mirrored AVIF");
        let decoded = decode(&encoded).expect("decode mirrored AVIF");
        let (expected_width, expected_height, expected) = apply_transforms(
            3,
            2,
            source,
            AppliedTransforms {
                counter_clockwise_quarter_turns: Some(1),
                mirror_axis: Some(MirrorAxis::LeftToRight),
            },
        )
        .expect("valid expected rotation and mirror");
        assert_eq!(
            (decoded.width, decoded.height),
            (expected_width, expected_height)
        );
        assert_eq!(
            decoded.rgba, expected,
            "lossless rotated/mirrored straight RGBA changed"
        );
        let properties = &decoded.facts.container.properties;
        assert_eq!(properties.property_count, 9);
        assert_eq!(properties.association_count, 12);
        assert_eq!(properties.rotation, Some(1));
        assert_eq!(properties.mirror_axis, Some(1));
        assert_real_sequence_headers(&decoded.facts.sequence_headers, 3, 2);
    }

    fn assert_real_sequence_headers(facts: &[SequenceHeaderFacts], width: u32, height: u32) {
        assert_eq!(facts.len(), 2);
        let color = facts
            .iter()
            .find(|facts| facts.is_primary)
            .expect("fixture primary sequence facts");
        let alpha = facts
            .iter()
            .find(|facts| !facts.is_primary)
            .expect("fixture alpha sequence facts");
        for facts in [color, alpha] {
            assert_eq!(facts.obu_count, 3);
            assert_eq!(facts.sequence_header_offset, 2);
            assert_eq!((facts.max_width, facts.max_height), (width, height));
            assert_eq!(facts.bit_depth, 8);
            assert_eq!(facts.level, 0);
            assert!(!facts.tier);
            assert_eq!(facts.operating_points, 1);
            assert!(facts.still_picture);
            assert!(facts.reduced_still_picture_header);
            assert!(!facts.timing_info_present);
            assert!(!facts.film_grain_present);
        }
        assert_eq!(color.profile, 1);
        assert_eq!(color.sequence_header_bytes, 9);
        assert_eq!(color.expected_yuv_format, 1);
        assert!(!color.monochrome);
        assert!(!color.chroma_subsampling_x);
        assert!(!color.chroma_subsampling_y);
        assert_eq!(color.chroma_sample_position, 0);
        assert_eq!(
            (
                color.color_primaries,
                color.transfer_characteristics,
                color.matrix_coefficients,
            ),
            (1, 13, 0)
        );
        assert!(color.full_range);
        assert_eq!(alpha.profile, 0);
        assert_eq!(alpha.sequence_header_bytes, 7);
        assert_eq!(alpha.expected_yuv_format, 4);
        assert!(alpha.monochrome);
        assert!(alpha.chroma_subsampling_x);
        assert!(alpha.chroma_subsampling_y);
        assert_eq!(alpha.chroma_sample_position, 0);
        assert!(alpha.full_range);
    }

    fn explicit_avifenc_path() -> Option<PathBuf> {
        std::env::var_os("BG_DESTROYER_AVIFENC")
            .filter(|value| !value.is_empty())
            .map(PathBuf::from)
    }

    fn valid_native_info(width: u32, height: u32) -> NativeInfo {
        NativeInfo {
            width,
            height,
            depth: 8,
            image_count: 1,
            yuv_format: 1,
            color_primaries: 1,
            transfer_characteristics: 13,
            matrix_coefficients: 6,
            extent_size: 1,
            ..NativeInfo::default()
        }
    }

    fn valid_sequence_facts(width: u32, height: u32) -> SequenceHeaderFacts {
        SequenceHeaderFacts {
            item_id: 1,
            is_primary: true,
            logical_item_bytes: 16,
            obu_count: 3,
            sequence_header_offset: 2,
            sequence_header_bytes: 10,
            profile: 1,
            level: 0,
            tier: false,
            max_width: width,
            max_height: height,
            bit_depth: 8,
            expected_yuv_format: 1,
            color_primaries: 1,
            transfer_characteristics: 13,
            matrix_coefficients: 6,
            full_range: false,
            monochrome: false,
            chroma_subsampling_x: false,
            chroma_subsampling_y: false,
            chroma_sample_position: 0,
            color_description_present: true,
            operating_points: 1,
            still_picture: true,
            reduced_still_picture_header: true,
            timing_info_present: false,
            film_grain_present: false,
        }
    }

    fn reference_transform(
        width: u32,
        height: u32,
        rgba: &[u8],
        transforms: AppliedTransforms,
    ) -> (u32, u32, Vec<u8>) {
        let mut rows: Vec<Vec<[u8; 4]>> = rgba
            .chunks_exact(4)
            .map(|pixel| pixel.try_into().expect("four-byte test pixel"))
            .collect::<Vec<_>>()
            .chunks_exact(width as usize)
            .map(<[_]>::to_vec)
            .collect();
        assert_eq!(rows.len(), height as usize);
        for _ in 0..transforms.counter_clockwise_quarter_turns.unwrap_or(0) {
            let old_height = rows.len();
            let old_width = rows[0].len();
            let mut rotated = vec![vec![[0; 4]; old_height]; old_width];
            for (y, row) in rows.iter().enumerate() {
                for (x, pixel) in row.iter().enumerate() {
                    rotated[old_width - 1 - x][y] = *pixel;
                }
            }
            rows = rotated;
        }
        match transforms.mirror_axis {
            None => {}
            Some(MirrorAxis::TopToBottom) => rows.reverse(),
            Some(MirrorAxis::LeftToRight) => {
                for row in &mut rows {
                    row.reverse();
                }
            }
        }
        let output_height = u32::try_from(rows.len()).expect("test height");
        let output_width = u32::try_from(rows[0].len()).expect("test width");
        let output = rows.into_iter().flatten().flatten().collect();
        (output_width, output_height, output)
    }

    fn command_text(path: &Path, arguments: &[OsString]) -> String {
        let output = Command::new(path)
            .args(arguments)
            .output()
            .expect("run explicit command");
        assert!(output.status.success(), "explicit command failed");
        format!(
            "{}{}",
            String::from_utf8_lossy(&output.stdout),
            String::from_utf8_lossy(&output.stderr)
        )
    }

    fn write_rgba_png(path: &Path, width: u32, height: u32, rgba: &[u8]) {
        let file = File::create(path).expect("create temporary PNG");
        let mut encoder = Encoder::new(BufWriter::new(file), width, height);
        encoder.set_color(ColorType::Rgba);
        encoder.set_depth(BitDepth::Eight);
        encoder
            .write_header()
            .expect("write PNG header")
            .write_image_data(rgba)
            .expect("write PNG pixels");
    }

    static NEXT_TEMP_ID: AtomicU64 = AtomicU64::new(0);

    struct ProbeTempDir {
        path: PathBuf,
    }

    impl ProbeTempDir {
        fn new() -> Self {
            let id = NEXT_TEMP_ID.fetch_add(1, Ordering::Relaxed);
            let path = std::env::temp_dir().join(format!(
                "bg-destroyer-avif-libavif-probe-{}-{id}",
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
