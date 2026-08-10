//! Qualification-only direct-libavif/libaom AVIF encode probe.
//!
//! This crate deliberately has no integration with the production workspace.

#![deny(unsafe_op_in_unsafe_fn)]

use std::error::Error;
use std::ffi::{CStr, c_char, c_int};
use std::fmt;
use std::ptr::NonNull;

pub const LIBAVIF_VERSION: &str = "1.4.2";
pub const AOM_VERSION: &str = "3.14.1";
pub const DAV1D_VERSION: &str = "1.5.3";
pub const FIXED_SPEED: u8 = 10;
pub const FIXED_WORKERS: u8 = 1;
pub const FIXED_ALPHA_QUALITY: u8 = 100;
pub const MAX_DIMENSION: u32 = 16_384;
pub const MAX_PIXELS: u64 = 64_000_000;
pub const MAX_RGBA_BYTES: usize = 256_000_000;
pub const MAX_OUTPUT_BYTES: usize = 64 * 1024 * 1024;
#[cfg(feature = "colour-parity")]
pub const COLOUR_PARITY_WIDTH: u32 = 4096;
#[cfg(feature = "colour-parity")]
pub const COLOUR_PARITY_HEIGHT: u32 = 4096;
#[cfg(feature = "colour-parity")]
pub const COLOUR_PARITY_PIXELS: usize = 16_777_216;

const AVIF_RESULT_OK: c_int = 0;
const BG_AVIF_STATUS_OUTPUT_LIMIT: c_int = -1;
const DIAGNOSTIC_BYTES: usize = 256;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct EncodeOptions {
    quality: u8,
}

impl EncodeOptions {
    /// Creates the deliberately narrow lossy-color encode options.
    ///
    /// Quality 100 is still a lossy CICP 1/13/6 color contract. Alpha quality,
    /// speed, worker count, pixel format, color signaling, and metadata policy
    /// are fixed by the implementation and cannot be changed by callers.
    pub fn new(quality: i32) -> Result<Self, EncodeError> {
        if !(1..=100).contains(&quality) {
            return Err(EncodeError::Quality(quality));
        }
        Ok(Self {
            quality: quality as u8,
        })
    }

    #[must_use]
    pub const fn quality(self) -> u8 {
        self.quality
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct NativeIdentity {
    pub libavif_version: String,
    pub aom_direct_version: String,
    pub codec_versions: String,
    pub encoder_backend: String,
    pub decoder_backend: String,
    pub libavif_archive_sha256: &'static str,
    pub aom_archive_sha256: &'static str,
    pub dav1d_archive_sha256: &'static str,
    pub libavif_header_sha256: &'static str,
    pub aom_codec_header_sha256: &'static str,
    pub aom_image_header_sha256: &'static str,
    pub aom_integer_header_sha256: &'static str,
    pub shim_c_sha256: &'static str,
    pub shim_header_sha256: &'static str,
    pub compiler_sha256: &'static str,
    pub archiver_sha256: &'static str,
    pub ranlib_sha256: &'static str,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct EncodeFacts {
    pub width: u32,
    pub height: u32,
    pub quality: u8,
    pub alpha_quality: u8,
    pub speed: u8,
    pub workers: u8,
    pub encoded_bytes: usize,
}

#[derive(Debug, Eq, PartialEq)]
pub struct EncodedAvif {
    bytes: Vec<u8>,
    pub facts: EncodeFacts,
}

impl EncodedAvif {
    #[must_use]
    pub fn as_bytes(&self) -> &[u8] {
        &self.bytes
    }

    #[must_use]
    pub fn into_bytes(self) -> Vec<u8> {
        self.bytes
    }
}

#[derive(Debug, Eq, PartialEq)]
pub enum EncodeError {
    Quality(i32),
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
        maximum: u64,
    },
    AllocationLimit {
        bytes: u64,
        maximum: usize,
    },
    RgbaLength {
        expected: usize,
        actual: usize,
    },
    ColourParityPlaneLength {
        expected: usize,
        actual: usize,
    },
    NativeIdentity {
        expected: String,
        actual: String,
    },
    Native {
        stage: &'static str,
        result: String,
        diagnostic: String,
    },
    OutputLimit {
        maximum: usize,
    },
    OutputAllocation {
        bytes: usize,
    },
    BufferAllocation {
        stage: &'static str,
        bytes: usize,
    },
    InvalidNativeOutput,
}

impl fmt::Display for EncodeError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Quality(quality) => {
                write!(
                    formatter,
                    "AVIF color quality must be 1 through 100; got {quality}"
                )
            }
            Self::InvalidDimensions { width, height } => {
                write!(formatter, "invalid image dimensions {width}x{height}")
            }
            Self::DimensionLimit {
                width,
                height,
                maximum,
            } => write!(
                formatter,
                "image dimensions {width}x{height} exceed {maximum} per side"
            ),
            Self::PixelLimit { pixels, maximum } => {
                write!(formatter, "image has {pixels} pixels; maximum is {maximum}")
            }
            Self::AllocationLimit { bytes, maximum } => write!(
                formatter,
                "RGBA input requires {bytes} bytes; maximum is {maximum}"
            ),
            Self::RgbaLength { expected, actual } => write!(
                formatter,
                "RGBA input length mismatch: expected {expected} bytes, got {actual}"
            ),
            Self::ColourParityPlaneLength { expected, actual } => write!(
                formatter,
                "colour-parity YUV plane length mismatch: expected {expected} bytes, got {actual}"
            ),
            Self::NativeIdentity { expected, actual } => write!(
                formatter,
                "native identity mismatch: expected {expected}, got {actual}"
            ),
            Self::Native {
                stage,
                result,
                diagnostic,
            } => write!(formatter, "libavif {stage} failed: {result} ({diagnostic})"),
            Self::OutputLimit { maximum } => {
                write!(
                    formatter,
                    "encoded AVIF exceeds the {maximum}-byte output limit"
                )
            }
            Self::OutputAllocation { bytes } => {
                write!(formatter, "cannot allocate {bytes} bytes for encoded AVIF")
            }
            Self::BufferAllocation { stage, bytes } => {
                write!(formatter, "cannot allocate {bytes} bytes for {stage}")
            }
            Self::InvalidNativeOutput => {
                formatter.write_str("libavif returned an invalid successful output buffer")
            }
        }
    }
}

impl Error for EncodeError {}

/// Encodes straight, unassociated RGBA8 through the frozen qualification slice.
///
/// All caller-controlled fields are validated before the first native call.
/// The C boundary is defensive as well. The native result is owned through an
/// RAII handle, size-checked, copied once into a fallibly reserved bounded Rust
/// vector, and freed on every success or error path.
pub fn encode_rgba8(
    width: u32,
    height: u32,
    rgba: &[u8],
    options: EncodeOptions,
) -> Result<EncodedAvif, EncodeError> {
    validate_request(width, height, rgba.len())?;
    validate_native_identity()?;

    let native = NativeOutput::encode(width, height, rgba, options)?;
    let native_bytes = native.as_bytes()?;
    if native_bytes.len() > MAX_OUTPUT_BYTES {
        return Err(EncodeError::OutputLimit {
            maximum: MAX_OUTPUT_BYTES,
        });
    }
    let mut bytes = Vec::new();
    bytes
        .try_reserve_exact(native_bytes.len())
        .map_err(|_| EncodeError::OutputAllocation {
            bytes: native_bytes.len(),
        })?;
    bytes.extend_from_slice(native_bytes);

    Ok(EncodedAvif {
        facts: EncodeFacts {
            width,
            height,
            quality: options.quality,
            alpha_quality: FIXED_ALPHA_QUALITY,
            speed: FIXED_SPEED,
            workers: FIXED_WORKERS,
            encoded_bytes: bytes.len(),
        },
        bytes,
    })
}

/// Converts one fixed 4096×4096 packed YUV444 batch through the candidate's exact
/// direct-libavif configuration. This is an opt-in diagnostic reference used only
/// by the separate exhaustive colour-parity harness; it is neither an AVIF decoder
/// nor a production colour-conversion API.
#[cfg(feature = "colour-parity")]
pub fn yuv444_to_rgb8_for_colour_parity(
    y: &[u8],
    u: &[u8],
    v: &[u8],
) -> Result<Vec<u8>, EncodeError> {
    for plane in [y, u, v] {
        if plane.len() != COLOUR_PARITY_PIXELS {
            return Err(EncodeError::ColourParityPlaneLength {
                expected: COLOUR_PARITY_PIXELS,
                actual: plane.len(),
            });
        }
    }
    validate_native_identity()?;
    let bytes = COLOUR_PARITY_PIXELS
        .checked_mul(3)
        .ok_or(EncodeError::AllocationLimit {
            bytes: u64::MAX,
            maximum: MAX_RGBA_BYTES,
        })?;
    let mut rgb = Vec::new();
    rgb.try_reserve_exact(bytes)
        .map_err(|_| EncodeError::BufferAllocation {
            stage: "colour parity RGB",
            bytes,
        })?;
    rgb.resize(bytes, 0);
    let mut diagnostic = [0 as c_char; DIAGNOSTIC_BYTES];
    let result = unsafe {
        // SAFETY: all three input slices and the output vector have the fixed,
        // nonzero sizes the narrow C bridge validates before reading or writing.
        bg_avif_yuv444_to_rgb8_for_colour_parity(
            y.as_ptr(),
            u.as_ptr(),
            v.as_ptr(),
            COLOUR_PARITY_PIXELS,
            rgb.as_mut_ptr(),
            rgb.len(),
            diagnostic.as_mut_ptr(),
        )
    };
    if result != AVIF_RESULT_OK {
        return Err(native_error(
            "colour parity conversion",
            result,
            &diagnostic,
        ));
    }
    Ok(rgb)
}

#[must_use]
pub fn native_identity() -> NativeIdentity {
    let mut codecs = [0 as c_char; DIAGNOSTIC_BYTES];
    unsafe {
        // SAFETY: the shim requires exactly one writable 256-byte buffer.
        bg_avif_encode_codec_versions(codecs.as_mut_ptr());
    }
    NativeIdentity {
        libavif_version: unsafe {
            // SAFETY: the library returns a process-lifetime version string.
            c_string(bg_avif_encode_libavif_version())
        },
        aom_direct_version: unsafe {
            // SAFETY: libaom returns a process-lifetime version string.
            c_string(bg_avif_encode_aom_version())
        },
        codec_versions: unsafe {
            // SAFETY: avifCodecVersions NUL-terminates its fixed-size output.
            CStr::from_ptr(codecs.as_ptr())
                .to_string_lossy()
                .into_owned()
        },
        encoder_backend: unsafe {
            // SAFETY: codec names are process-lifetime strings or NULL.
            c_string(bg_avif_encode_backend_name())
        },
        decoder_backend: unsafe {
            // SAFETY: codec names are process-lifetime strings or NULL.
            c_string(bg_avif_encode_decoder_name())
        },
        libavif_archive_sha256: env!("BG_AVIF_LIBAVIF_ARCHIVE_SHA256"),
        aom_archive_sha256: env!("BG_AVIF_AOM_ARCHIVE_SHA256"),
        dav1d_archive_sha256: env!("BG_AVIF_DAV1D_ARCHIVE_SHA256"),
        libavif_header_sha256: env!("BG_AVIF_LIBAVIF_HEADER_SHA256"),
        aom_codec_header_sha256: env!("BG_AVIF_AOM_CODEC_HEADER_SHA256"),
        aom_image_header_sha256: env!("BG_AVIF_AOM_IMAGE_HEADER_SHA256"),
        aom_integer_header_sha256: env!("BG_AVIF_AOM_INTEGER_HEADER_SHA256"),
        shim_c_sha256: env!("BG_AVIF_SHIM_C_SHA256"),
        shim_header_sha256: env!("BG_AVIF_SHIM_HEADER_SHA256"),
        compiler_sha256: env!("BG_AVIF_CC_SHA256"),
        archiver_sha256: env!("BG_AVIF_AR_SHA256"),
        ranlib_sha256: env!("BG_AVIF_RANLIB_SHA256"),
    }
}

fn validate_request(width: u32, height: u32, rgba_len: usize) -> Result<usize, EncodeError> {
    if width == 0 || height == 0 {
        return Err(EncodeError::InvalidDimensions { width, height });
    }
    if width > MAX_DIMENSION || height > MAX_DIMENSION {
        return Err(EncodeError::DimensionLimit {
            width,
            height,
            maximum: MAX_DIMENSION,
        });
    }
    let pixels = u64::from(width) * u64::from(height);
    if pixels > MAX_PIXELS {
        return Err(EncodeError::PixelLimit {
            pixels,
            maximum: MAX_PIXELS,
        });
    }
    let bytes = pixels.checked_mul(4).ok_or(EncodeError::AllocationLimit {
        bytes: u64::MAX,
        maximum: MAX_RGBA_BYTES,
    })?;
    if bytes > MAX_RGBA_BYTES as u64 {
        return Err(EncodeError::AllocationLimit {
            bytes,
            maximum: MAX_RGBA_BYTES,
        });
    }
    let expected = usize::try_from(bytes).map_err(|_| EncodeError::AllocationLimit {
        bytes,
        maximum: MAX_RGBA_BYTES,
    })?;
    if rgba_len != expected {
        return Err(EncodeError::RgbaLength {
            expected,
            actual: rgba_len,
        });
    }
    Ok(expected)
}

fn validate_native_identity() -> Result<(), EncodeError> {
    let identity = native_identity();
    require_identity("libavif 1.4.2", &identity.libavif_version, LIBAVIF_VERSION)?;
    require_identity(
        "direct libaom v3.14.1",
        &identity.aom_direct_version,
        "v3.14.1",
    )?;
    require_identity("encoder backend aom", &identity.encoder_backend, "aom")?;
    require_identity("decoder backend dav1d", &identity.decoder_backend, "dav1d")?;

    let expected_codecs = format!("dav1d [dec]:{DAV1D_VERSION}, aom [enc]:v{AOM_VERSION}");
    require_identity(
        "the exact reviewed dav1d decoder and libaom encoder inventory",
        &identity.codec_versions,
        &expected_codecs,
    )?;
    Ok(())
}

fn require_identity(label: &str, actual: &str, expected: &str) -> Result<(), EncodeError> {
    if actual == expected {
        Ok(())
    } else {
        Err(EncodeError::NativeIdentity {
            expected: label.to_owned(),
            actual: actual.to_owned(),
        })
    }
}

struct NativeOutput(NonNull<BgAvifEncoded>);

impl NativeOutput {
    fn encode(
        width: u32,
        height: u32,
        rgba: &[u8],
        options: EncodeOptions,
    ) -> Result<Self, EncodeError> {
        let mut output = std::ptr::null_mut();
        let mut diagnostic = [0 as c_char; DIAGNOSTIC_BYTES];
        let result = unsafe {
            // SAFETY: validated dimensions make rgba exactly width*height*4;
            // output and diagnostic are writable for the call duration.
            bg_avif_encode_rgba8(
                rgba.as_ptr(),
                rgba.len(),
                width,
                height,
                c_int::from(options.quality),
                MAX_OUTPUT_BYTES,
                &mut output,
                diagnostic.as_mut_ptr(),
            )
        };
        if result == BG_AVIF_STATUS_OUTPUT_LIMIT {
            return Err(EncodeError::OutputLimit {
                maximum: MAX_OUTPUT_BYTES,
            });
        }
        if result != AVIF_RESULT_OK {
            return Err(native_error("encode", result, &diagnostic));
        }
        NonNull::new(output)
            .map(Self)
            .ok_or(EncodeError::InvalidNativeOutput)
    }

    fn as_bytes(&self) -> Result<&[u8], EncodeError> {
        let length = unsafe {
            // SAFETY: self owns a live native output handle.
            bg_avif_encoded_size(self.0.as_ptr())
        };
        let data = unsafe {
            // SAFETY: self owns a live native output handle.
            bg_avif_encoded_data(self.0.as_ptr())
        };
        if length == 0 || length > MAX_OUTPUT_BYTES || data.is_null() {
            return Err(EncodeError::InvalidNativeOutput);
        }
        Ok(unsafe {
            // SAFETY: the handle owns at least length initialized bytes until Drop.
            std::slice::from_raw_parts(data, length)
        })
    }
}

impl Drop for NativeOutput {
    fn drop(&mut self) {
        unsafe {
            // SAFETY: this handle is uniquely owned and destroyed exactly once.
            bg_avif_encoded_destroy(self.0.as_ptr());
        }
    }
}

fn native_error(stage: &'static str, result: c_int, diagnostic: &[c_char]) -> EncodeError {
    let result_text = unsafe {
        // SAFETY: the shim returns a process-lifetime string for every status.
        c_string(bg_avif_encode_result_string(result))
    };
    let diagnostic = unsafe {
        // SAFETY: every shim path NUL-terminates this fixed-size buffer.
        CStr::from_ptr(diagnostic.as_ptr())
            .to_string_lossy()
            .into_owned()
    };
    EncodeError::Native {
        stage,
        result: result_text,
        diagnostic,
    }
}

unsafe fn c_string(pointer: *const c_char) -> String {
    if pointer.is_null() {
        return "<null>".to_owned();
    }
    unsafe {
        // SAFETY: the caller establishes a live NUL-terminated C string.
        CStr::from_ptr(pointer).to_string_lossy().into_owned()
    }
}

#[repr(C)]
struct BgAvifEncoded {
    _private: [u8; 0],
}

unsafe extern "C" {
    fn bg_avif_encode_libavif_version() -> *const c_char;
    fn bg_avif_encode_aom_version() -> *const c_char;
    fn bg_avif_encode_codec_versions(output: *mut c_char);
    fn bg_avif_encode_backend_name() -> *const c_char;
    fn bg_avif_encode_decoder_name() -> *const c_char;
    fn bg_avif_encode_result_string(result: c_int) -> *const c_char;
    fn bg_avif_encode_rgba8(
        rgba: *const u8,
        rgba_size: usize,
        width: u32,
        height: u32,
        quality: c_int,
        output_limit: usize,
        output: *mut *mut BgAvifEncoded,
        diagnostic: *mut c_char,
    ) -> c_int;
    fn bg_avif_encoded_data(output: *const BgAvifEncoded) -> *const u8;
    fn bg_avif_encoded_size(output: *const BgAvifEncoded) -> usize;
    fn bg_avif_encoded_destroy(output: *mut BgAvifEncoded);
    #[cfg(feature = "colour-parity")]
    fn bg_avif_yuv444_to_rgb8_for_colour_parity(
        y: *const u8,
        u: *const u8,
        v: *const u8,
        plane_size: usize,
        rgb: *mut u8,
        rgb_size: usize,
        diagnostic: *mut c_char,
    ) -> c_int;
    #[cfg(test)]
    fn bg_avif_encode_validate_limits(
        rgba_size: usize,
        width: u32,
        height: u32,
        quality: c_int,
        output_limit: usize,
    ) -> c_int;
    #[cfg(test)]
    fn bg_avif_decode_rgba8_for_test(
        encoded: *const u8,
        encoded_size: usize,
        width: u32,
        height: u32,
        pixel_limit: u32,
        dimension_limit: u32,
        rgba: *mut u8,
        rgba_size: usize,
        diagnostic: *mut c_char,
    ) -> c_int;
}

#[cfg(test)]
fn decode_for_test(encoded: &[u8], width: u32, height: u32) -> Result<Vec<u8>, EncodeError> {
    let requested = u64::from(width)
        .checked_mul(u64::from(height))
        .and_then(|pixels| pixels.checked_mul(4))
        .ok_or(EncodeError::AllocationLimit {
            bytes: u64::MAX,
            maximum: MAX_RGBA_BYTES,
        })?;
    let requested = usize::try_from(requested).map_err(|_| EncodeError::AllocationLimit {
        bytes: requested,
        maximum: MAX_RGBA_BYTES,
    })?;
    let allocation = validate_request(width, height, requested)?;
    let mut rgba = Vec::new();
    rgba.try_reserve_exact(allocation)
        .map_err(|_| EncodeError::BufferAllocation {
            stage: "test decode RGBA",
            bytes: allocation,
        })?;
    rgba.resize(allocation, 0);
    let mut diagnostic = [0 as c_char; DIAGNOSTIC_BYTES];
    let result = unsafe {
        // SAFETY: encoded and output slices remain live, and all limits and
        // dimensions fit the C ABI types.
        bg_avif_decode_rgba8_for_test(
            encoded.as_ptr(),
            encoded.len(),
            width,
            height,
            MAX_PIXELS as u32,
            MAX_DIMENSION,
            rgba.as_mut_ptr(),
            rgba.len(),
            diagnostic.as_mut_ptr(),
        )
    };
    if result != AVIF_RESULT_OK {
        return Err(native_error("test decode", result, &diagnostic));
    }
    Ok(rgba)
}

#[cfg(test)]
mod tests {
    use super::*;
    use bg_avif_libgav1_probe::extract_candidate_samples;
    use sha2::{Digest, Sha256};

    const WIDTH: u32 = 37;
    const HEIGHT: u32 = 29;
    const EXPECTED_RGBA_SHA256: &str =
        "8c87efa7f717f982b3ad18ba6b768aa6b3ce2b59be1397e399f3526af6b04588";
    const EXPECTED_QUALITY_80_AVIF_SHA256: &str =
        "f4b60ae9227ca8837354532fb40f5f5d6de83f7006ef4c59099c46fe4f363815";
    const EXPECTED_NCLX_PAYLOAD: &[u8] = b"nclx\0\x01\0\r\0\x06\x80";
    const AVIF_RESULT_INVALID_ARGUMENT: c_int = 24;

    #[derive(Clone, Copy, Debug, Eq, PartialEq)]
    enum HiddenRgbVariant {
        Primary,
        Alternate,
    }

    #[test]
    fn option_bounds_fail_closed() {
        assert_eq!(EncodeOptions::new(0), Err(EncodeError::Quality(0)));
        assert_eq!(EncodeOptions::new(101), Err(EncodeError::Quality(101)));
        assert_eq!(EncodeOptions::new(-1), Err(EncodeError::Quality(-1)));
        assert_eq!(EncodeOptions::new(1).expect("minimum").quality(), 1);
        assert_eq!(EncodeOptions::new(100).expect("maximum").quality(), 100);
    }

    #[cfg(feature = "colour-parity")]
    #[test]
    fn colour_parity_bridge_rejects_short_planes_before_native_identity() {
        let short = vec![0_u8; COLOUR_PARITY_PIXELS - 1];
        let full = vec![0_u8; COLOUR_PARITY_PIXELS];
        assert_eq!(
            yuv444_to_rgb8_for_colour_parity(&short, &full, &full),
            Err(EncodeError::ColourParityPlaneLength {
                expected: COLOUR_PARITY_PIXELS,
                actual: COLOUR_PARITY_PIXELS - 1,
            })
        );
    }

    #[test]
    fn request_bounds_fail_before_native_encoding() {
        assert_eq!(
            validate_request(0, 1, 0),
            Err(EncodeError::InvalidDimensions {
                width: 0,
                height: 1
            })
        );
        assert!(matches!(
            validate_request(MAX_DIMENSION + 1, 1, 0),
            Err(EncodeError::DimensionLimit { .. })
        ));
        assert!(matches!(
            validate_request(10_000, 10_000, 0),
            Err(EncodeError::PixelLimit { .. })
        ));
        assert_eq!(
            validate_request(2, 2, 15),
            Err(EncodeError::RgbaLength {
                expected: 16,
                actual: 15
            })
        );
    }

    #[test]
    fn native_stack_identity_is_exact() {
        validate_native_identity().expect("reviewed native identity");
        let identity = native_identity();
        assert_eq!(identity.libavif_version, "1.4.2");
        assert_eq!(identity.aom_direct_version, "v3.14.1");
        assert_eq!(identity.encoder_backend, "aom");
        assert_eq!(identity.decoder_backend, "dav1d");
        assert_eq!(
            identity.codec_versions,
            "dav1d [dec]:1.5.3, aom [enc]:v3.14.1"
        );
        assert_eq!(
            identity.libavif_archive_sha256,
            "d5833a0d282d5b6c3439b9b834c26de3e0368e84eacaa841d7b5981caac6a9d7"
        );
        assert_eq!(
            identity.aom_archive_sha256,
            "9a1c2a1f763ad7eb9f874895142a514998bd40ca75b5b3dc2820d3a217a901d4"
        );
        assert_eq!(
            identity.dav1d_archive_sha256,
            "8411d093b320d1c9098b2cc6cdc80f3ff5578b78dc3a5a692bff153658af3df5"
        );
        assert_eq!(
            identity.libavif_header_sha256,
            "43ec2563fcc739a4d5ca18e22f74bc15e76a11f8c9a82bd7e1ee572bff7afc04"
        );
        assert_eq!(
            identity.aom_codec_header_sha256,
            "2771dcd2e2250a130821b5742cf188109487784b032f1c3500650cf587809f82"
        );
        assert_eq!(
            identity.aom_image_header_sha256,
            "3780cbb28a68b78d78643ea15b217f86f2c87647d78c644ebeedc105d8c77cf5"
        );
        assert_eq!(
            identity.aom_integer_header_sha256,
            "9af5a90e9cfd1290e2b763647efc7abdb1ad3113382986fcfa300f23176bb106"
        );
        assert_eq!(
            identity.shim_c_sha256,
            "53b2de1485645253b8aa28270721c4e0d81ca1ea47310b032ab1f1ec6162095a"
        );
        assert_eq!(
            identity.shim_header_sha256,
            "bb289ae01e8bbd9b78d612b9e50401788ecba831943ce548133cf399839cfe5e"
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
    fn native_boundary_rechecks_every_fixed_limit() {
        assert_eq!(
            native_limit_status(MAX_RGBA_BYTES, 8_000, 8_000, 80, MAX_OUTPUT_BYTES),
            AVIF_RESULT_OK,
            "the exact pixel and RGBA maxima remain valid"
        );
        assert_eq!(
            native_limit_status(4, 0, 1, 80, MAX_OUTPUT_BYTES),
            AVIF_RESULT_INVALID_ARGUMENT
        );
        let oversized_width = MAX_DIMENSION + 1;
        let oversized = vec![0u8; oversized_width as usize * 4];
        assert_eq!(
            native_limit_status(oversized.len(), oversized_width, 1, 80, MAX_OUTPUT_BYTES,),
            AVIF_RESULT_INVALID_ARGUMENT
        );

        let over_pixel_height =
            u32::try_from(MAX_PIXELS / u64::from(MAX_DIMENSION) + 1).expect("height fits u32");
        let over_pixels = u64::from(MAX_DIMENSION) * u64::from(over_pixel_height);
        let over_pixel_bytes = usize::try_from(over_pixels * 4).expect("bytes fit usize");
        assert!(over_pixels > MAX_PIXELS);
        assert!(over_pixel_bytes > MAX_RGBA_BYTES);
        assert_eq!(
            native_limit_status(
                over_pixel_bytes,
                MAX_DIMENSION,
                over_pixel_height,
                80,
                MAX_OUTPUT_BYTES,
            ),
            AVIF_RESULT_INVALID_ARGUMENT
        );
        assert_eq!(
            native_limit_status(MAX_RGBA_BYTES + 1, 8_000, 8_000, 80, MAX_OUTPUT_BYTES),
            AVIF_RESULT_INVALID_ARGUMENT
        );
        assert_eq!(
            native_limit_status(4, 1, 1, 0, MAX_OUTPUT_BYTES),
            AVIF_RESULT_INVALID_ARGUMENT
        );
        assert_eq!(
            native_limit_status(4, 1, 1, 101, MAX_OUTPUT_BYTES),
            AVIF_RESULT_INVALID_ARGUMENT
        );
        assert_eq!(
            native_limit_status(4, 1, 1, 80, MAX_OUTPUT_BYTES + 1),
            AVIF_RESULT_INVALID_ARGUMENT
        );

        // Exercise the actual encode entry point as well as the shared scalar
        // validator so a future call-site bypass cannot pass unnoticed.
        assert_eq!(
            raw_encode_status(
                oversized_width,
                1,
                &oversized,
                oversized.len(),
                MAX_OUTPUT_BYTES,
            ),
            AVIF_RESULT_INVALID_ARGUMENT
        );

        let pixel = [0u8; 4];
        assert_eq!(
            raw_encode_status(1, 1, &pixel, pixel.len(), MAX_OUTPUT_BYTES + 1),
            AVIF_RESULT_INVALID_ARGUMENT
        );
    }

    #[test]
    fn generated_fixture_identity_is_frozen() {
        let rgba = fixture(HiddenRgbVariant::Primary);
        assert_eq!(rgba.len(), WIDTH as usize * HEIGHT as usize * 4);
        assert!(rgba.chunks_exact(4).any(|pixel| pixel[3] == 0));
        assert!(rgba.chunks_exact(4).any(|pixel| pixel[3] == 255));
        assert!(
            rgba.chunks_exact(4)
                .any(|pixel| pixel[3] > 0 && pixel[3] < 255)
        );
        assert!(
            rgba.chunks_exact(4)
                .any(|pixel| pixel[3] == 0 && pixel[..3] != [0, 0, 0])
        );
        assert_eq!(sha256(&rgba), EXPECTED_RGBA_SHA256);
    }

    #[test]
    fn quality_80_encode_is_deterministic_and_content_addressed() {
        let rgba = fixture(HiddenRgbVariant::Primary);
        let options = EncodeOptions::new(80).expect("options");
        let first = encode_rgba8(WIDTH, HEIGHT, &rgba, options).expect("first encode");
        let second = encode_rgba8(WIDTH, HEIGHT, &rgba, options).expect("second encode");

        assert_eq!(first, second);
        assert_eq!(first.facts.quality, 80);
        assert_eq!(first.facts.alpha_quality, 100);
        assert_eq!(first.facts.speed, 10);
        assert_eq!(first.facts.workers, 1);
        assert_eq!(first.facts.encoded_bytes, first.as_bytes().len());
        assert_eq!(sha256(first.as_bytes()), EXPECTED_QUALITY_80_AVIF_SHA256);
    }

    #[test]
    fn output_is_a_single_metadata_stripped_avif_container() {
        let rgba = fixture(HiddenRgbVariant::Primary);
        let encoded = encode_rgba8(
            WIDTH,
            HEIGHT,
            &rgba,
            EncodeOptions::new(80).expect("options"),
        )
        .expect("encode");
        let boxes = top_level_boxes(encoded.as_bytes()).expect("valid top-level boxes");
        assert_eq!(
            boxes.iter().map(|entry| entry.kind).collect::<Vec<_>>(),
            vec![*b"ftyp", *b"meta", *b"mdat"],
            "the frozen candidate output must keep the independent probe's narrow top-level layout"
        );
        assert_eq!(boxes.first().map(|entry| entry.kind), Some(*b"ftyp"));
        assert_eq!(&boxes[0].payload[..4], b"avif");
        assert_eq!(
            boxes.iter().filter(|entry| entry.kind == *b"meta").count(),
            1
        );
        assert_eq!(
            boxes.iter().filter(|entry| entry.kind == *b"mdat").count(),
            1
        );

        let mdat = boxes
            .iter()
            .find(|entry| entry.kind == *b"mdat")
            .expect("mdat");
        let metadata = &encoded.as_bytes()[..mdat.offset];
        for forbidden in [
            b"Exif".as_slice(),
            b"mime".as_slice(),
            b"irot".as_slice(),
            b"imir".as_slice(),
            b"clap".as_slice(),
            b"pasp".as_slice(),
            b"prem".as_slice(),
        ] {
            assert!(!contains(metadata, forbidden), "unexpected metadata marker");
        }
        assert!(contains(metadata, b"colr"));
        assert!(contains(metadata, b"nclx"));
        assert_alpha_auxiliary_topology(
            boxes
                .iter()
                .find(|entry| entry.kind == *b"meta")
                .expect("meta")
                .payload,
            encoded.as_bytes(),
            mdat,
        );
    }

    #[test]
    fn narrow_layout_is_stable_at_boundary_qualities_and_dimensions() {
        for (width, height, quality) in [(1, 1, 1), (2, 3, 50), (WIDTH, HEIGHT, 100)] {
            let rgba = layout_fixture(width, height);
            let encoded = encode_rgba8(
                width,
                height,
                &rgba,
                EncodeOptions::new(quality).expect("quality"),
            )
            .expect("encode");
            let boxes = top_level_boxes(encoded.as_bytes()).expect("valid top-level boxes");
            assert_eq!(
                boxes.iter().map(|entry| entry.kind).collect::<Vec<_>>(),
                vec![*b"ftyp", *b"meta", *b"mdat"],
                "quality {quality}, {width}x{height} top-level layout"
            );
            let mdat = boxes.last().expect("mdat");
            assert_alpha_auxiliary_topology(
                boxes
                    .iter()
                    .find(|entry| entry.kind == *b"meta")
                    .expect("meta")
                    .payload,
                encoded.as_bytes(),
                mdat,
            );
            let independent = extract_candidate_samples(encoded.as_bytes())
                .expect("independent narrow extractor must accept the frozen candidate output");
            assert_eq!(
                (independent.profile.width, independent.profile.height),
                (width, height)
            );
            assert!(!independent.primary.is_empty(), "primary AV1 sample");
            assert!(!independent.alpha.is_empty(), "alpha AV1 sample");
            let metadata = &encoded.as_bytes()[..mdat.offset];
            for forbidden in [
                b"Exif".as_slice(),
                b"mime".as_slice(),
                b"irot".as_slice(),
                b"imir".as_slice(),
                b"clap".as_slice(),
                b"pasp".as_slice(),
                b"prem".as_slice(),
            ] {
                assert!(
                    !contains(metadata, forbidden),
                    "quality {quality}, {width}x{height} has unexpected metadata"
                );
            }
        }
    }

    #[test]
    fn ipma_parser_preserves_essentiality() {
        let payload = [0, 0, 0, 0, 0, 0, 0, 1, 0, 7, 2, 0x81, 0x02];
        let associations = property_associations(&payload, 2);
        assert_eq!(associations.len(), 1);
        assert_eq!(associations[0].0, 7);
        assert_eq!(
            associations[0].1,
            [
                PropertyAssociation {
                    index: 1,
                    essential: true
                },
                PropertyAssociation {
                    index: 2,
                    essential: false
                }
            ]
        );
    }

    #[test]
    #[should_panic(expected = "duplicate property association")]
    fn ipma_parser_rejects_duplicate_property_associations() {
        let payload = [0, 0, 0, 0, 0, 0, 0, 1, 0, 7, 2, 0x81, 0x01];
        let _ = property_associations(&payload, 1);
    }

    #[test]
    fn nclx_contract_rejects_wrong_cicp_or_range() {
        assert!(is_exact_nclx(EXPECTED_NCLX_PAYLOAD));
        for offset in [5usize, 7, 9, 10] {
            let mut wrong = EXPECTED_NCLX_PAYLOAD.to_vec();
            wrong[offset] ^= 1;
            assert!(!is_exact_nclx(&wrong), "offset {offset} was not bound");
        }
    }

    #[test]
    fn every_quality_is_deterministic_and_preserves_every_alpha() {
        let rgba = fixture(HiddenRgbVariant::Primary);
        for quality in 1..=100 {
            let options = EncodeOptions::new(quality).expect("quality");
            let first = encode_rgba8(WIDTH, HEIGHT, &rgba, options).expect("first encode");
            let second = encode_rgba8(WIDTH, HEIGHT, &rgba, options).expect("second encode");
            assert_eq!(
                first, second,
                "quality {quality} produced nondeterministic bytes"
            );
            assert_eq!(first.facts.quality, quality as u8);
            assert_eq!(first.facts.alpha_quality, FIXED_ALPHA_QUALITY);
            let decoded = decode_for_test(first.as_bytes(), WIDTH, HEIGHT).expect("decode");
            for (index, (source, round_trip)) in rgba
                .chunks_exact(4)
                .zip(decoded.chunks_exact(4))
                .enumerate()
            {
                assert_eq!(
                    round_trip[3], source[3],
                    "quality {quality} changed alpha at pixel {index}"
                );
            }
        }
    }

    #[test]
    fn dirty_hidden_rgb_remains_observable() {
        let primary = fixture(HiddenRgbVariant::Primary);
        let alternate = fixture(HiddenRgbVariant::Alternate);
        for (first, second) in primary.chunks_exact(4).zip(alternate.chunks_exact(4)) {
            assert_eq!(first[3], second[3]);
            if first[3] != 0 {
                assert_eq!(first, second);
            }
        }

        let options = EncodeOptions::new(80).expect("options");
        let primary_encoded =
            encode_rgba8(WIDTH, HEIGHT, &primary, options).expect("primary encode");
        let alternate_encoded =
            encode_rgba8(WIDTH, HEIGHT, &alternate, options).expect("alternate encode");
        assert_ne!(primary_encoded.as_bytes(), alternate_encoded.as_bytes());

        for (source, encoded) in [
            (&primary, primary_encoded.as_bytes()),
            (&alternate, alternate_encoded.as_bytes()),
        ] {
            let decoded = decode_for_test(encoded, WIDTH, HEIGHT).expect("decode");
            assert!(
                source
                    .chunks_exact(4)
                    .zip(decoded.chunks_exact(4))
                    .all(|(before, after)| before[3] == after[3])
            );
        }
    }

    #[test]
    fn quality_100_is_explicitly_not_an_exact_rgb_contract() {
        let rgba = fixture(HiddenRgbVariant::Primary);
        let encoded = encode_rgba8(
            WIDTH,
            HEIGHT,
            &rgba,
            EncodeOptions::new(100).expect("options"),
        )
        .expect("encode");
        let decoded = decode_for_test(encoded.as_bytes(), WIDTH, HEIGHT).expect("decode");
        let changed_rgb = rgba
            .chunks_exact(4)
            .zip(decoded.chunks_exact(4))
            .filter(|(source, round_trip)| source[..3] != round_trip[..3])
            .count();
        assert!(changed_rgb > 0, "CICP 1/13/6 quality 100 is still lossy");
        assert!(
            rgba.chunks_exact(4)
                .zip(decoded.chunks_exact(4))
                .all(|(source, round_trip)| source[3] == round_trip[3])
        );
    }

    fn fixture(variant: HiddenRgbVariant) -> Vec<u8> {
        let mut rgba = Vec::with_capacity(WIDTH as usize * HEIGHT as usize * 4);
        for y in 0..HEIGHT as usize {
            for x in 0..WIDTH as usize {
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
                rgba.extend_from_slice(&[red, green, blue, alpha]);
            }
        }
        rgba
    }

    fn layout_fixture(width: u32, height: u32) -> Vec<u8> {
        let mut rgba = Vec::with_capacity(width as usize * height as usize * 4);
        for pixel in 0..width as usize * height as usize {
            let alpha = match pixel % 3 {
                0 => 0,
                1 => 127,
                _ => 255,
            };
            rgba.extend_from_slice(&[
                (pixel as u8).wrapping_mul(37).wrapping_add(19),
                (pixel as u8).wrapping_mul(53).wrapping_add(71),
                (pixel as u8).wrapping_mul(29).wrapping_add(137),
                alpha,
            ]);
        }
        rgba
    }

    fn sha256(bytes: &[u8]) -> String {
        format!("{:x}", Sha256::digest(bytes))
    }

    fn raw_encode_status(
        width: u32,
        height: u32,
        rgba: &[u8],
        rgba_size: usize,
        output_limit: usize,
    ) -> c_int {
        let mut output = std::ptr::null_mut();
        let mut diagnostic = [0 as c_char; DIAGNOSTIC_BYTES];
        let result = unsafe {
            // SAFETY: the test passes live input/output/diagnostic storage. Each
            // deliberately invalid request must be rejected before native reads.
            bg_avif_encode_rgba8(
                rgba.as_ptr(),
                rgba_size,
                width,
                height,
                80,
                output_limit,
                &mut output,
                diagnostic.as_mut_ptr(),
            )
        };
        if !output.is_null() {
            unsafe {
                // SAFETY: a non-NULL output is owned by the caller even if a
                // regression unexpectedly accepted this negative request.
                bg_avif_encoded_destroy(output);
            }
            panic!("invalid native request unexpectedly returned an output");
        }
        result
    }

    fn native_limit_status(
        rgba_size: usize,
        width: u32,
        height: u32,
        quality: c_int,
        output_limit: usize,
    ) -> c_int {
        unsafe {
            // SAFETY: this shared native validator accepts scalar values only.
            bg_avif_encode_validate_limits(rgba_size, width, height, quality, output_limit)
        }
    }

    fn assert_alpha_auxiliary_topology(
        meta_payload: &[u8],
        container: &[u8],
        media_data: &BoxEntry<'_>,
    ) {
        assert!(
            meta_payload.starts_with(&[0, 0, 0, 0]),
            "meta full-box flags"
        );
        let children = top_level_boxes(&meta_payload[4..]).expect("meta child boxes");

        let iinf = exactly_one_box(&children, *b"iinf");
        let item_ids = av1_item_ids(iinf.payload);
        assert_eq!(item_ids.len(), 2, "one color and one alpha AV1 item");

        let iref = exactly_one_box(&children, *b"iref");
        assert!(iref.payload.starts_with(&[0, 0, 0, 0]), "iref v0 flags");
        let references = top_level_boxes(&iref.payload[4..]).expect("iref child boxes");
        assert_eq!(references.len(), 1, "only the alpha auxiliary reference");
        let auxl = exactly_one_box(&references, *b"auxl");
        assert_eq!(auxl.payload.len(), 6, "one v0 auxl target");
        let alpha_item = be_u16(&auxl.payload[0..2]);
        assert_eq!(be_u16(&auxl.payload[2..4]), 1, "one auxl target");
        let color_item = be_u16(&auxl.payload[4..6]);
        assert_ne!(alpha_item, 0);
        assert_ne!(color_item, 0);
        assert_ne!(alpha_item, color_item);
        let mut related_items = vec![alpha_item, color_item];
        related_items.sort_unstable();
        let mut declared_items = item_ids;
        declared_items.sort_unstable();
        assert_eq!(
            related_items, declared_items,
            "auxl must bind both AV1 items"
        );
        assert_single_extent_item_locations(&children, &related_items, container, media_data);

        let pitm = exactly_one_box(&children, *b"pitm");
        assert_eq!(pitm.payload.len(), 6, "pitm v0 primary item");
        assert_eq!(&pitm.payload[..4], &[0, 0, 0, 0], "pitm v0 flags");
        let primary_item = be_u16(&pitm.payload[4..6]);
        assert_eq!(primary_item, color_item, "primary item must be color");

        let iprp = exactly_one_box(&children, *b"iprp");
        let property_children = top_level_boxes(iprp.payload).expect("iprp child boxes");
        let ipco = exactly_one_box(&property_children, *b"ipco");
        let properties = top_level_boxes(ipco.payload).expect("ipco properties");
        let auxc_indices = properties
            .iter()
            .enumerate()
            .filter_map(|(index, property)| (property.kind == *b"auxC").then_some(index + 1))
            .collect::<Vec<_>>();
        assert_eq!(auxc_indices.len(), 1, "exactly one alpha auxC property");
        let auxc_index = auxc_indices[0];
        assert_eq!(
            properties[auxc_index - 1].payload,
            b"\0\0\0\0urn:mpeg:mpegB:cicp:systems:auxiliary:alpha\0",
            "standard unassociated alpha auxiliary type"
        );
        let colr_indices = properties
            .iter()
            .enumerate()
            .filter_map(|(index, property)| (property.kind == *b"colr").then_some(index + 1))
            .collect::<Vec<_>>();
        assert_eq!(colr_indices.len(), 1, "exactly one color property");
        let colr_index = colr_indices[0];
        assert!(
            is_exact_nclx(properties[colr_index - 1].payload),
            "primary colr must be exact full-range CICP 1/13/6 nclx"
        );

        let ipma = exactly_one_box(&property_children, *b"ipma");
        let associations = property_associations(ipma.payload, properties.len());
        assert_eq!(associations.len(), 2, "one association entry per AV1 item");
        for (_, item_properties) in &associations {
            for association in item_properties {
                let kind = properties[association.index - 1].kind;
                assert_eq!(
                    association.essential,
                    kind == *b"av1C",
                    "property {:?} essentiality",
                    kind
                );
            }
        }
        let alpha_properties = associations
            .iter()
            .find_map(|(item, properties)| (*item == alpha_item).then_some(properties))
            .expect("alpha property associations");
        let alpha_auxc = alpha_properties
            .iter()
            .filter(|association| association.index == auxc_index)
            .collect::<Vec<_>>();
        assert_eq!(alpha_auxc.len(), 1, "alpha item must carry auxC once");
        assert!(!alpha_auxc[0].essential, "alpha auxC must be nonessential");
        assert!(
            !alpha_properties
                .iter()
                .any(|association| association.index == colr_index),
            "alpha item must not carry primary colr"
        );
        let color_properties = associations
            .iter()
            .find_map(|(item, properties)| (*item == color_item).then_some(properties))
            .expect("color property associations");
        assert!(
            !color_properties
                .iter()
                .any(|association| association.index == auxc_index),
            "color item must not carry alpha auxC"
        );
        let color_colr = color_properties
            .iter()
            .filter(|association| association.index == colr_index)
            .collect::<Vec<_>>();
        assert_eq!(
            color_colr.len(),
            1,
            "primary color item must carry exact nclx once"
        );
        assert!(
            !color_colr[0].essential,
            "primary nclx must be nonessential"
        );
    }

    fn av1_item_ids(iinf_payload: &[u8]) -> Vec<u16> {
        assert!(iinf_payload.len() >= 6, "iinf header");
        assert_eq!(&iinf_payload[..4], &[0, 0, 0, 0], "iinf v0 flags");
        let declared_count = usize::from(be_u16(&iinf_payload[4..6]));
        let entries = top_level_boxes(&iinf_payload[6..]).expect("iinf entries");
        assert_eq!(entries.len(), declared_count, "iinf entry count");
        entries
            .iter()
            .map(|entry| {
                assert_eq!(entry.kind, *b"infe");
                assert!(entry.payload.len() >= 12, "infe v2 fields");
                assert_eq!(entry.payload[0], 2, "infe version");
                assert_eq!(&entry.payload[1..4], &[0, 0, 0], "infe flags");
                assert_eq!(&entry.payload[8..12], b"av01", "AV1 item type");
                be_u16(&entry.payload[4..6])
            })
            .collect()
    }

    #[derive(Clone, Copy, Debug, Eq, PartialEq)]
    struct PropertyAssociation {
        index: usize,
        essential: bool,
    }

    fn property_associations(
        payload: &[u8],
        property_count: usize,
    ) -> Vec<(u16, Vec<PropertyAssociation>)> {
        assert!(payload.len() >= 8, "ipma header");
        assert_eq!(&payload[..4], &[0, 0, 0, 0], "ipma v0 flags");
        let entry_count = u32::from_be_bytes(payload[4..8].try_into().expect("entry count"));
        let mut cursor = 8usize;
        let mut associations = Vec::new();
        for _ in 0..entry_count {
            let item = be_u16(payload.get(cursor..cursor + 2).expect("ipma item id"));
            cursor += 2;
            assert!(
                !associations
                    .iter()
                    .any(|(existing_item, _)| *existing_item == item),
                "duplicate ipma item association"
            );
            let association_count = usize::from(*payload.get(cursor).expect("association count"));
            cursor += 1;
            let mut properties = Vec::with_capacity(association_count);
            for _ in 0..association_count {
                let association = *payload.get(cursor).expect("property association");
                cursor += 1;
                let property = usize::from(association & 0x7f);
                assert!(property > 0 && property <= property_count, "property index");
                assert!(
                    !properties
                        .iter()
                        .any(|existing: &PropertyAssociation| existing.index == property),
                    "duplicate property association"
                );
                properties.push(PropertyAssociation {
                    index: property,
                    essential: association & 0x80 != 0,
                });
            }
            associations.push((item, properties));
        }
        assert_eq!(cursor, payload.len(), "no trailing ipma bytes");
        associations
    }

    fn assert_single_extent_item_locations(
        meta_children: &[BoxEntry<'_>],
        item_ids: &[u16],
        container: &[u8],
        media_data: &BoxEntry<'_>,
    ) {
        let location = exactly_one_box(meta_children, *b"iloc");
        assert!(location.payload.len() >= 8, "iloc v0 header");
        assert_eq!(
            &location.payload[..4],
            &[0, 0, 0, 0],
            "candidate output uses iloc v0 without flags"
        );
        let offset_size = usize::from(location.payload[4] >> 4);
        let length_size = usize::from(location.payload[4] & 0x0f);
        let base_offset_size = usize::from(location.payload[5] >> 4);
        assert_eq!(
            location.payload[5] & 0x0f,
            0,
            "iloc v0 reserved nibble is zero"
        );
        assert_eq!(
            (offset_size, length_size, base_offset_size),
            (4, 4, 0),
            "candidate output has one directly addressable 32-bit extent per item"
        );
        assert_eq!(
            usize::from(be_u16(&location.payload[6..8])),
            item_ids.len(),
            "iloc declares both AV1 items"
        );

        let mdat_header_size = match u32::from_be_bytes(
            container[media_data.offset..media_data.offset + 4]
                .try_into()
                .expect("mdat size"),
        ) {
            1 => 16usize,
            0 | 8.. => 8usize,
            invalid => panic!("invalid mdat short size {invalid}"),
        };
        let media_start = media_data
            .offset
            .checked_add(mdat_header_size)
            .expect("mdat start");
        let media_end = media_start
            .checked_add(media_data.payload.len())
            .expect("mdat end");

        let mut cursor = 8usize;
        let mut observed_ids = Vec::new();
        for _ in item_ids {
            let item_id = be_u16(
                location
                    .payload
                    .get(cursor..cursor + 2)
                    .expect("iloc item id"),
            );
            cursor += 2;
            assert_eq!(
                be_u16(
                    location
                        .payload
                        .get(cursor..cursor + 2)
                        .expect("iloc data reference"),
                ),
                0,
                "candidate output does not require an external data reference"
            );
            cursor += 2;
            assert_eq!(
                read_uint(location.payload, &mut cursor, base_offset_size),
                0,
                "candidate output has no item base offset"
            );
            assert_eq!(
                be_u16(
                    location
                        .payload
                        .get(cursor..cursor + 2)
                        .expect("iloc extent count"),
                ),
                1,
                "candidate item has exactly one extent"
            );
            cursor += 2;
            let extent_offset = read_uint(location.payload, &mut cursor, offset_size);
            let extent_length = read_uint(location.payload, &mut cursor, length_size);
            assert!(extent_length > 0, "candidate AV1 extent is nonempty");
            let extent_start = usize::try_from(extent_offset).expect("extent offset fits usize");
            let extent_end = extent_start
                .checked_add(usize::try_from(extent_length).expect("extent length fits usize"))
                .expect("extent end");
            assert!(
                extent_start >= media_start && extent_end <= media_end,
                "candidate AV1 extent remains wholly inside mdat"
            );
            observed_ids.push(item_id);
        }
        assert_eq!(cursor, location.payload.len(), "iloc has no trailing bytes");
        observed_ids.sort_unstable();
        assert_eq!(observed_ids, item_ids, "iloc binds exactly the AV1 items");
    }

    fn read_uint(bytes: &[u8], cursor: &mut usize, width: usize) -> u64 {
        assert!(width <= 8, "field width fits u64");
        let end = cursor.checked_add(width).expect("field end");
        let field = bytes.get(*cursor..end).expect("field bytes");
        *cursor = end;
        field
            .iter()
            .fold(0u64, |value, byte| (value << 8) | u64::from(*byte))
    }

    fn is_exact_nclx(payload: &[u8]) -> bool {
        payload == EXPECTED_NCLX_PAYLOAD
    }

    fn exactly_one_box<'a>(boxes: &'a [BoxEntry<'a>], kind: [u8; 4]) -> &'a BoxEntry<'a> {
        let matches = boxes
            .iter()
            .filter(|entry| entry.kind == kind)
            .collect::<Vec<_>>();
        assert_eq!(matches.len(), 1, "exactly one {:?} box", kind);
        matches[0]
    }

    fn be_u16(bytes: &[u8]) -> u16 {
        u16::from_be_bytes(bytes.try_into().expect("two bytes"))
    }

    #[derive(Debug)]
    struct BoxEntry<'a> {
        kind: [u8; 4],
        offset: usize,
        payload: &'a [u8],
    }

    fn top_level_boxes(bytes: &[u8]) -> Result<Vec<BoxEntry<'_>>, String> {
        let mut offset = 0usize;
        let mut boxes = Vec::new();
        while offset < bytes.len() {
            let remaining = bytes
                .get(offset..)
                .ok_or_else(|| "invalid offset".to_owned())?;
            if remaining.len() < 8 {
                return Err(format!("truncated box header at byte {offset}"));
            }
            let short_size = u32::from_be_bytes(remaining[..4].try_into().expect("four bytes"));
            let kind: [u8; 4] = remaining[4..8].try_into().expect("four bytes");
            let (header, size) = match short_size {
                0 => (8usize, remaining.len()),
                1 => {
                    if remaining.len() < 16 {
                        return Err(format!("truncated extended box at byte {offset}"));
                    }
                    let size =
                        u64::from_be_bytes(remaining[8..16].try_into().expect("eight bytes"));
                    let size = usize::try_from(size)
                        .map_err(|_| format!("box size does not fit usize at byte {offset}"))?;
                    (16, size)
                }
                value => (8, value as usize),
            };
            if size < header || size > remaining.len() {
                return Err(format!("invalid box size {size} at byte {offset}"));
            }
            boxes.push(BoxEntry {
                kind,
                offset,
                payload: &remaining[header..size],
            });
            offset = offset
                .checked_add(size)
                .ok_or_else(|| "box offset overflow".to_owned())?;
        }
        Ok(boxes)
    }

    fn contains(haystack: &[u8], needle: &[u8]) -> bool {
        haystack
            .windows(needle.len())
            .any(|candidate| candidate == needle)
    }
}
