//! A narrow, independent AVIF item extractor for qualification only.
//!
//! This module deliberately does not decode AV1 or convert pixels. It validates
//! the one bounded item layout emitted by the frozen candidate encoder and lends
//! its two AV1 sample slices to a future, separately linked `libgav1` boundary.
//! It must not grow into a permissive general-purpose ISOBMFF parser.

use std::error::Error;
use std::fmt;

pub const MAX_CONTAINER_BYTES: usize = 64 * 1024 * 1024;
pub const MAX_DIMENSION: u32 = 16_384;
pub const MAX_PIXELS: u64 = 64_000_000;
const MAX_META_CHILDREN: usize = 6;
const MAX_ITEM_PROPERTIES: usize = 8;
const MAX_ASSOCIATIONS_PER_ITEM: usize = 4;
const ALPHA_AUXILIARY_URN: &[u8] = b"urn:mpeg:mpegB:cicp:systems:auxiliary:alpha\0";
const CICP_NCLX: [u8; 11] = [b'n', b'c', b'l', b'x', 0, 1, 0, 13, 0, 6, 0x80];

/// The reviewed narrow profile that a future native stage must re-check after
/// libgav1 exposes AV1 sequence facts.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct CandidateProfile {
    pub width: u32,
    pub height: u32,
    pub color_item_id: u16,
    pub alpha_item_id: u16,
}

/// The separately gated native `libgav1` boundary.
///
/// This module remains qualification-only. It deliberately exposes raw decoded
/// planes rather than an RGBA conversion; the caller must preserve the borrowed
/// frame until it has recorded the required plane evidence and then call
/// [`native::NativeFrame::finish`].
#[cfg(feature = "native-probe")]
pub mod native {
    use core::ffi::{c_char, c_int, c_uchar, c_uint};
    use sha2::{Digest, Sha256};
    use std::error::Error;
    use std::ffi::CStr;
    use std::fmt;
    use std::io::{self, Read, Write};
    use std::marker::PhantomData;
    use std::ptr::NonNull;

    /// The static-source report identity accepted by this native build.
    pub const SOURCE_BUILD_REPORT_SHA256: &str = env!("BG_LIBGAV1_SOURCE_REPORT_SHA256");
    /// The static archive identity accepted by this native build.
    pub const STATIC_ARCHIVE_SHA256: &str = env!("BG_LIBGAV1_STATIC_SHA256");
    pub const PRIMARY_NATIVE_BYTES: u64 = 268_435_456;
    pub const ALPHA_NATIVE_BYTES: u64 = 100_663_296;
    const MAX_DIMENSION: u32 = 16_384;
    const MAX_PIXELS: u64 = 64_000_000;

    /// The reviewed, independently reimplemented candidate-response envelope.
    /// It is intentionally a narrow read-only bridge for an `Encoded` response;
    /// this package does not depend on the candidate worker crate to parse it.
    pub const CANDIDATE_RESPONSE_HEADER_BYTES: usize = 80;
    /// The fixed output header for one independent join result, followed by raw
    /// RGBA8 bytes. It is a process handoff, never a persisted receipt.
    pub const INDEPENDENT_JOIN_HEADER_BYTES: usize = 384;
    const CANDIDATE_RESPONSE_MAGIC: &[u8; 8] = b"BGDCWRES";
    const INDEPENDENT_JOIN_MAGIC: &[u8; 8] = b"BGDLGJ01";
    const WIRE_VERSION: u16 = 1;
    const MAX_CANDIDATE_CONTAINER_BYTES: u64 = 64 * 1024 * 1024;

    const IMAGE_FORMAT_YUV444: u32 = 2;
    const IMAGE_FORMAT_MONOCHROME400: u32 = 3;
    const COLOR_RANGE_FULL: u32 = 1;
    const COLOR_PRIMARY_BT709: u32 = 1;
    const TRANSFER_SRGB: u32 = 13;
    const MATRIX_BT601: u32 = 6;

    const STATUS_OK: c_int = 0;
    const STATUS_INVALID_ARGUMENT: c_int = -1;
    const STATUS_NATIVE: c_int = -2;
    const STATUS_CALLBACK: c_int = -3;
    const STATUS_ALLOCATION: c_int = -4;
    const STATUS_FRAME: c_int = -5;
    const STATUS_EOS: c_int = -6;

    #[repr(C)]
    struct BgLibgav1Decoder {
        _private: [u8; 0],
    }

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct RawExpectation {
        width: c_uint,
        height: c_uint,
        bitdepth: c_uint,
        image_format: c_uint,
        color_range: c_uint,
        color_primary: c_uint,
        transfer_characteristics: c_uint,
        matrix_coefficients: c_uint,
        maximum_native_bytes: u64,
    }

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct RawFrame {
        width: c_uint,
        height: c_uint,
        bitdepth: c_uint,
        image_format: c_uint,
        color_range: c_uint,
        color_primary: c_uint,
        transfer_characteristics: c_uint,
        matrix_coefficients: c_uint,
        stride: [i32; 3],
        plane: [*mut c_uchar; 3],
    }

    unsafe extern "C" {
        fn bg_libgav1_max_bitdepth() -> c_int;
        fn bg_libgav1_decode_one(
            sample: *const c_uchar,
            sample_length: usize,
            expectation: *const RawExpectation,
            decoder_out: *mut *mut BgLibgav1Decoder,
            frame_out: *mut RawFrame,
        ) -> c_int;
        fn bg_libgav1_finish(decoder: *mut BgLibgav1Decoder) -> c_int;
        fn bg_libgav1_destroy(decoder: *mut BgLibgav1Decoder);
        fn bg_libgav1_diagnostic(decoder: *const BgLibgav1Decoder) -> *const c_char;
        #[cfg(test)]
        fn bg_libgav1_test_callback_contract(
            expectation: *const RawExpectation,
            supplied_bitdepth: c_uint,
            supplied_image_format: c_uint,
            supplied_width: c_uint,
            supplied_height: c_uint,
            invoke_size_changed_twice: c_uint,
        ) -> c_int;
        #[cfg(test)]
        fn bg_libgav1_test_create_destroy() -> c_int;
    }

    /// The only two output layouts accepted by the independent contract.
    #[derive(Clone, Copy, Debug, Eq, PartialEq)]
    pub enum ImageFormat {
        Yuv444,
        Monochrome400,
    }

    impl ImageFormat {
        const fn raw(self) -> u32 {
            match self {
                Self::Yuv444 => IMAGE_FORMAT_YUV444,
                Self::Monochrome400 => IMAGE_FORMAT_MONOCHROME400,
            }
        }
    }

    /// Exact frame facts expected from an already extracted AV1 sample.
    #[derive(Clone, Copy, Debug, Eq, PartialEq)]
    pub struct NativeDecodeExpectation {
        pub width: u32,
        pub height: u32,
        pub image_format: ImageFormat,
        pub maximum_native_bytes: u64,
        color_primary: u32,
        transfer_characteristics: u32,
        matrix_coefficients: u32,
    }

    impl NativeDecodeExpectation {
        #[must_use]
        pub const fn primary(width: u32, height: u32) -> Self {
            Self {
                width,
                height,
                image_format: ImageFormat::Yuv444,
                maximum_native_bytes: PRIMARY_NATIVE_BYTES,
                color_primary: COLOR_PRIMARY_BT709,
                transfer_characteristics: TRANSFER_SRGB,
                matrix_coefficients: MATRIX_BT601,
            }
        }

        #[must_use]
        pub const fn alpha(width: u32, height: u32) -> Self {
            Self {
                width,
                height,
                image_format: ImageFormat::Monochrome400,
                maximum_native_bytes: ALPHA_NATIVE_BYTES,
                color_primary: 2,
                transfer_characteristics: 2,
                matrix_coefficients: 2,
            }
        }

        fn raw(self) -> RawExpectation {
            RawExpectation {
                width: self.width,
                height: self.height,
                bitdepth: 8,
                image_format: self.image_format.raw(),
                color_range: COLOR_RANGE_FULL,
                color_primary: self.color_primary,
                transfer_characteristics: self.transfer_characteristics,
                matrix_coefficients: self.matrix_coefficients,
                maximum_native_bytes: self.maximum_native_bytes,
            }
        }

        fn validate(self) -> Result<(), NativeDecodeError> {
            let pixels = u64::from(self.width)
                .checked_mul(u64::from(self.height))
                .ok_or(NativeDecodeError::InvalidExpectation)?;
            if self.width == 0
                || self.height == 0
                || self.width > MAX_DIMENSION
                || self.height > MAX_DIMENSION
                || pixels > MAX_PIXELS
                || self.maximum_native_bytes == 0
            {
                return Err(NativeDecodeError::InvalidExpectation);
            }
            let fixed_limit = match self.image_format {
                ImageFormat::Yuv444 => PRIMARY_NATIVE_BYTES,
                ImageFormat::Monochrome400 => ALPHA_NATIVE_BYTES,
            };
            if self.maximum_native_bytes > fixed_limit {
                return Err(NativeDecodeError::InvalidExpectation);
            }
            Ok(())
        }
    }

    /// Facts copied from the C-owned decoder buffer after it passed the native
    /// callback, geometry, format, and CICP checks.
    #[derive(Clone, Copy, Debug, Eq, PartialEq)]
    pub struct NativeFrameInfo {
        pub width: u32,
        pub height: u32,
        pub image_format: ImageFormat,
        pub strides: [usize; 3],
        pub color_range: u32,
        pub color_primary: u32,
        pub transfer_characteristics: u32,
        pub matrix_coefficients: u32,
    }

    /// A borrowed raw decoded plane. Its bytes end at `stride * height` and can
    /// include right-side decoder padding; consumers must use only `width`
    /// bytes of each row.
    #[derive(Clone, Copy, Debug)]
    pub struct NativePlane<'a> {
        bytes: &'a [u8],
        pub width: usize,
        pub height: usize,
        pub stride: usize,
    }

    impl<'a> NativePlane<'a> {
        #[must_use]
        pub const fn bytes(self) -> &'a [u8] {
            self.bytes
        }

        #[must_use]
        pub fn row(self, row: usize) -> Option<&'a [u8]> {
            let start = row.checked_mul(self.stride)?;
            self.bytes.get(start..start.checked_add(self.width)?)
        }
    }

    /// A successful native frame. It borrows the input sample to make the C API
    /// input-lifetime rule explicit and owns the native decoder until `finish`.
    pub struct NativeFrame<'sample> {
        decoder: Option<NonNull<BgLibgav1Decoder>>,
        raw: RawFrame,
        info: NativeFrameInfo,
        _sample: PhantomData<&'sample [u8]>,
    }

    impl<'sample> NativeFrame<'sample> {
        #[must_use]
        pub const fn info(&self) -> NativeFrameInfo {
            self.info
        }

        pub fn luma(&self) -> Result<NativePlane<'_>, NativeDecodeError> {
            self.plane(0)
        }

        pub fn chroma_u(&self) -> Result<Option<NativePlane<'_>>, NativeDecodeError> {
            if self.info.image_format == ImageFormat::Monochrome400 {
                return Ok(None);
            }
            self.plane(1).map(Some)
        }

        pub fn chroma_v(&self) -> Result<Option<NativePlane<'_>>, NativeDecodeError> {
            if self.info.image_format == ImageFormat::Monochrome400 {
                return Ok(None);
            }
            self.plane(2).map(Some)
        }

        fn plane(&self, index: usize) -> Result<NativePlane<'_>, NativeDecodeError> {
            let pointer =
                NonNull::new(self.raw.plane[index]).ok_or(NativeDecodeError::FrameAccess)?;
            let stride = usize::try_from(self.raw.stride[index])
                .map_err(|_| NativeDecodeError::FrameAccess)?;
            let width =
                usize::try_from(self.info.width).map_err(|_| NativeDecodeError::FrameAccess)?;
            let height =
                usize::try_from(self.info.height).map_err(|_| NativeDecodeError::FrameAccess)?;
            let byte_len = stride
                .checked_mul(height)
                .ok_or(NativeDecodeError::FrameAccess)?;
            if stride < width
                || byte_len
                    > usize::try_from(self.fixed_native_limit())
                        .expect("fixed native limit fits usize")
            {
                return Err(NativeDecodeError::FrameAccess);
            }
            // The C shim verified the complete `stride * height` range against
            // the exact callback allocation and keeps that allocation live until
            // finish/Drop. Rust repeats all integer checks before lending it.
            let bytes = unsafe { std::slice::from_raw_parts(pointer.as_ptr(), byte_len) };
            Ok(NativePlane {
                bytes,
                width,
                height,
                stride,
            })
        }

        const fn fixed_native_limit(&self) -> u64 {
            match self.info.image_format {
                ImageFormat::Yuv444 => PRIMARY_NATIVE_BYTES,
                ImageFormat::Monochrome400 => ALPHA_NATIVE_BYTES,
            }
        }

        /// Enforces the no-extra-frame/EOS contract and releases native memory.
        pub fn finish(mut self) -> Result<(), NativeDecodeError> {
            let decoder = self
                .decoder
                .take()
                .expect("native frame decoder is present");
            let code = unsafe { bg_libgav1_finish(decoder.as_ptr()) };
            let diagnostic = unsafe { diagnostic(decoder.as_ptr()) };
            unsafe { bg_libgav1_destroy(decoder.as_ptr()) };
            status_result("finish", code, diagnostic)
        }
    }

    impl Drop for NativeFrame<'_> {
        fn drop(&mut self) {
            if let Some(decoder) = self.decoder.take() {
                // Drop cannot surface the EOS result. Qualification consumers
                // must call finish before accepting any copied plane evidence.
                unsafe { bg_libgav1_destroy(decoder.as_ptr()) };
            }
        }
    }

    #[derive(Clone, Debug, Eq, PartialEq)]
    pub enum NativeDecodeError {
        EmptySample,
        SampleTooLarge {
            actual: usize,
            maximum: usize,
        },
        InvalidExpectation,
        FrameAccess,
        Native {
            stage: &'static str,
            code: i32,
            diagnostic: String,
        },
    }

    impl fmt::Display for NativeDecodeError {
        fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            match self {
                Self::EmptySample => formatter.write_str("AV1 sample is empty"),
                Self::SampleTooLarge { actual, maximum } => write!(
                    formatter,
                    "AV1 sample is {actual} bytes; maximum is {maximum}"
                ),
                Self::InvalidExpectation => formatter
                    .write_str("native AV1 expectation violates the fixed qualification contract"),
                Self::FrameAccess => {
                    formatter.write_str("native AV1 frame pointers or strides are invalid")
                }
                Self::Native {
                    stage,
                    code,
                    diagnostic,
                } => write!(
                    formatter,
                    "libgav1 {stage} failed with wrapper status {code}: {diagnostic}"
                ),
            }
        }
    }

    impl Error for NativeDecodeError {}

    /// Decodes one pre-extracted AV1 sample under the sealed callback contract.
    /// No container parsing, RGB conversion, or alpha composition happens here.
    pub fn decode_sample<'sample>(
        sample: &'sample [u8],
        expectation: NativeDecodeExpectation,
    ) -> Result<NativeFrame<'sample>, NativeDecodeError> {
        if sample.is_empty() {
            return Err(NativeDecodeError::EmptySample);
        }
        if sample.len() > 64 * 1024 * 1024 {
            return Err(NativeDecodeError::SampleTooLarge {
                actual: sample.len(),
                maximum: 64 * 1024 * 1024,
            });
        }
        expectation.validate()?;
        let raw_expectation = expectation.raw();
        let mut decoder = std::ptr::null_mut();
        let mut raw = RawFrame {
            width: 0,
            height: 0,
            bitdepth: 0,
            image_format: 0,
            color_range: 0,
            color_primary: 0,
            transfer_characteristics: 0,
            matrix_coefficients: 0,
            stride: [0; 3],
            plane: [std::ptr::null_mut(); 3],
        };
        let code = unsafe {
            bg_libgav1_decode_one(
                sample.as_ptr(),
                sample.len(),
                &raw_expectation,
                &mut decoder,
                &mut raw,
            )
        };
        if code != STATUS_OK {
            return Err(status_error(
                "decode",
                code,
                "native decoder rejected sample",
            ));
        }
        let decoder = NonNull::new(decoder).ok_or_else(|| {
            status_error(
                "decode",
                STATUS_NATIVE,
                "native decoder returned a null handle",
            )
        })?;
        let image_format = match raw.image_format {
            IMAGE_FORMAT_YUV444 => ImageFormat::Yuv444,
            IMAGE_FORMAT_MONOCHROME400 => ImageFormat::Monochrome400,
            _ => {
                unsafe { bg_libgav1_destroy(decoder.as_ptr()) };
                return Err(NativeDecodeError::FrameAccess);
            }
        };
        let strides = raw
            .stride
            .map(|stride| usize::try_from(stride).unwrap_or_default());
        Ok(NativeFrame {
            decoder: Some(decoder),
            raw,
            info: NativeFrameInfo {
                width: raw.width,
                height: raw.height,
                image_format,
                strides,
                color_range: raw.color_range,
                color_primary: raw.color_primary,
                transfer_characteristics: raw.transfer_characteristics,
                matrix_coefficients: raw.matrix_coefficients,
            },
            _sample: PhantomData,
        })
    }

    /// Hash and geometry for one displayed raw plane. Padding is deliberately
    /// excluded: the digest is exactly `width * height` decoded sample bytes,
    /// while `stride` records the separately checked native layout.
    #[derive(Clone, Copy, Debug, Eq, PartialEq)]
    pub struct RawPlaneEvidence {
        pub width: u32,
        pub height: u32,
        pub stride: usize,
        pub row_packed_sha256: [u8; 32],
    }

    #[derive(Clone, Copy, Debug, Eq, PartialEq)]
    pub struct PrimaryPlaneEvidence {
        pub frame: NativeFrameInfo,
        pub y: RawPlaneEvidence,
        pub u: RawPlaneEvidence,
        pub v: RawPlaneEvidence,
    }

    #[derive(Clone, Copy, Debug, Eq, PartialEq)]
    pub struct AlphaPlaneEvidence {
        pub frame: NativeFrameInfo,
        pub y: RawPlaneEvidence,
    }

    /// The immutable byte relationships established by the in-memory join. A
    /// descriptor-bound runner must retain and cross-check these values rather
    /// than treating this library result itself as a receipt.
    #[derive(Clone, Copy, Debug, Eq, PartialEq)]
    pub struct IndependentDecodeEvidence {
        pub container_sha256: [u8; 32],
        pub primary_sample_sha256: [u8; 32],
        pub alpha_sample_sha256: [u8; 32],
        pub primary: PrimaryPlaneEvidence,
        pub alpha: AlphaPlaneEvidence,
        pub rgba_sha256: [u8; 32],
        pub alpha_sha256: [u8; 32],
    }

    /// An independent raw-plane-to-RGBA result. It is intentionally an
    /// in-memory qualification artifact with no file, descriptor, receipt, or
    /// candidate implementation dependency.
    #[derive(Debug)]
    pub struct IndependentDecodedImage {
        pub profile: crate::CandidateProfile,
        pub rgba: Vec<u8>,
        pub evidence: IndependentDecodeEvidence,
    }

    /// An exact candidate `Encoded` response re-read by the independent process.
    /// The response hash binds the complete candidate frame, while `container`
    /// is independently checked again as the narrow AVIF profile.
    #[derive(Debug)]
    pub struct CandidateEncodeResponse {
        pub width: u32,
        pub height: u32,
        pub quality: i32,
        pub response_sha256: [u8; 32],
        pub container: Vec<u8>,
    }

    /// The bounded, path-free result passed back to a descriptor-bound parent.
    /// It carries every byte identity needed to cross-bind the candidate response,
    /// the narrowed AVIF samples, raw visible planes, and final RGBA8 bytes.
    #[derive(Debug)]
    pub struct IndependentJoinOutput {
        pub candidate_response_sha256: [u8; 32],
        pub candidate_quality: i32,
        pub decoded: IndependentDecodedImage,
    }

    #[derive(Debug)]
    pub enum IndependentDecodeError {
        Container(crate::ContainerError),
        OutputSize,
        OutputAllocation { bytes: usize },
        Native(NativeDecodeError),
        UnexpectedPlaneLayout,
        Conversion,
    }

    impl fmt::Display for IndependentDecodeError {
        fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            match self {
                Self::Container(error) => write!(
                    formatter,
                    "independent container extraction failed: {error}"
                ),
                Self::OutputSize => {
                    formatter.write_str("independent RGBA output exceeds the fixed contract")
                }
                Self::OutputAllocation { bytes } => write!(
                    formatter,
                    "cannot allocate {bytes} bytes for independent RGBA output"
                ),
                Self::Native(error) => {
                    write!(formatter, "independent native decode failed: {error}")
                }
                Self::UnexpectedPlaneLayout => formatter
                    .write_str("independent native decoder returned an unexpected plane layout"),
                Self::Conversion => {
                    formatter.write_str("independent fixed-point color conversion failed")
                }
            }
        }
    }

    impl Error for IndependentDecodeError {
        fn source(&self) -> Option<&(dyn Error + 'static)> {
            match self {
                Self::Container(error) => Some(error),
                Self::Native(error) => Some(error),
                _ => None,
            }
        }
    }

    /// Errors in the small inter-process handoff. This parser deliberately
    /// accepts neither a candidate request nor a decoded candidate response.
    #[derive(Debug)]
    pub enum IndependentWireError {
        Io(io::Error),
        Header(&'static str),
        Allocation { bytes: u64 },
        PayloadHash,
        TrailingData,
        Decode(IndependentDecodeError),
        Dimensions,
        OutputSize,
        Evidence,
    }

    impl fmt::Display for IndependentWireError {
        fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            match self {
                Self::Io(error) => write!(formatter, "independent join I/O failed: {error}"),
                Self::Header(message) => write!(formatter, "candidate response is invalid: {message}"),
                Self::Allocation { bytes } => write!(
                    formatter,
                    "cannot allocate bounded {bytes}-byte candidate container"
                ),
                Self::PayloadHash => formatter.write_str("candidate response payload hash mismatch"),
                Self::TrailingData => formatter.write_str("candidate response has trailing data"),
                Self::Decode(error) => write!(formatter, "independent join decode failed: {error}"),
                Self::Dimensions => formatter.write_str(
                    "candidate response dimensions differ from independently decoded AVIF dimensions",
                ),
                Self::OutputSize => formatter.write_str("independent join RGBA output size is invalid"),
                Self::Evidence => formatter.write_str(
                    "independent join evidence does not match the returned RGBA8 bytes",
                ),
            }
        }
    }

    impl Error for IndependentWireError {
        fn source(&self) -> Option<&(dyn Error + 'static)> {
            match self {
                Self::Io(error) => Some(error),
                Self::Decode(error) => Some(error),
                _ => None,
            }
        }
    }

    impl From<io::Error> for IndependentWireError {
        fn from(error: io::Error) -> Self {
            Self::Io(error)
        }
    }

    /// Joins the independently written narrow container extractor to two
    /// sequential public-C-API libgav1 decodes. It reserves final RGBA before
    /// primary native decode, converts primary while its callback buffers live,
    /// finishes that decoder, then fills alpha in-place from a second decoder.
    pub fn decode_candidate_container(
        container: &[u8],
    ) -> Result<IndependentDecodedImage, IndependentDecodeError> {
        let samples = crate::extract_candidate_samples(container)
            .map_err(IndependentDecodeError::Container)?;
        let pixels = u64::from(samples.profile.width)
            .checked_mul(u64::from(samples.profile.height))
            .ok_or(IndependentDecodeError::OutputSize)?;
        let output_bytes = pixels
            .checked_mul(4)
            .and_then(|bytes| usize::try_from(bytes).ok())
            .filter(|bytes| *bytes <= 256_000_000)
            .ok_or(IndependentDecodeError::OutputSize)?;
        let mut rgba = Vec::new();
        rgba.try_reserve_exact(output_bytes).map_err(|_| {
            IndependentDecodeError::OutputAllocation {
                bytes: output_bytes,
            }
        })?;
        rgba.resize(output_bytes, 0);

        let primary = decode_sample(
            samples.primary,
            NativeDecodeExpectation::primary(samples.profile.width, samples.profile.height),
        )
        .map_err(IndependentDecodeError::Native)?;
        let primary_evidence = convert_primary(&primary, &mut rgba)?;
        primary.finish().map_err(IndependentDecodeError::Native)?;

        let alpha = decode_sample(
            samples.alpha,
            NativeDecodeExpectation::alpha(samples.profile.width, samples.profile.height),
        )
        .map_err(IndependentDecodeError::Native)?;
        let alpha_evidence = copy_alpha(&alpha, &mut rgba)?;
        alpha.finish().map_err(IndependentDecodeError::Native)?;

        let evidence = IndependentDecodeEvidence {
            container_sha256: sha256(container),
            primary_sample_sha256: sha256(samples.primary),
            alpha_sample_sha256: sha256(samples.alpha),
            primary: primary_evidence,
            alpha: alpha_evidence,
            rgba_sha256: sha256(&rgba),
            alpha_sha256: alpha_sha256_from_rgba(&rgba),
        };
        Ok(IndependentDecodedImage {
            profile: samples.profile,
            rgba,
            evidence,
        })
    }

    /// Reads exactly one candidate `Encoded` response frame through an
    /// independently implemented, bounded parser. The candidate protocol is
    /// deliberately restated here rather than imported from candidate code so
    /// a framing bug cannot be shared by the decoder boundary.
    pub fn read_candidate_encode_response(
        reader: &mut impl Read,
    ) -> Result<CandidateEncodeResponse, IndependentWireError> {
        let mut header = [0_u8; CANDIDATE_RESPONSE_HEADER_BYTES];
        reader.read_exact(&mut header)?;
        if &header[0..8] != CANDIDATE_RESPONSE_MAGIC {
            return Err(IndependentWireError::Header("magic is unsupported"));
        }
        if u16::from_be_bytes([header[8], header[9]]) != WIRE_VERSION {
            return Err(IndependentWireError::Header("version is unsupported"));
        }
        // Only a successful candidate encode can enter the independent decode
        // stage: status=Encoded, stage=Encode, and native progress=Started.
        if header[10] != 2 || header[11] != 4 || header[12] != 1 || header[13..16] != [0; 3] {
            return Err(IndependentWireError::Header(
                "not a canonical successful encoded response",
            ));
        }
        let width = u32::from_be_bytes(header[16..20].try_into().expect("fixed field"));
        let height = u32::from_be_bytes(header[20..24].try_into().expect("fixed field"));
        let raw_width = u32::from_be_bytes(header[24..28].try_into().expect("fixed field"));
        let raw_height = u32::from_be_bytes(header[28..32].try_into().expect("fixed field"));
        let quality = i32::from_be_bytes(header[32..36].try_into().expect("fixed field"));
        let payload_length = u64::from_be_bytes(header[36..44].try_into().expect("fixed field"));
        let expected_payload_sha256: [u8; 32] = header[44..76].try_into().expect("fixed field");
        if raw_width != 0
            || raw_height != 0
            || !(1..=100).contains(&quality)
            || header[76..80] != [0; 4]
        {
            return Err(IndependentWireError::Header(
                "encoded response metadata is not canonical",
            ));
        }
        let pixels = u64::from(width)
            .checked_mul(u64::from(height))
            .ok_or(IndependentWireError::Header("dimensions overflow"))?;
        if width == 0
            || height == 0
            || width > MAX_DIMENSION
            || height > MAX_DIMENSION
            || pixels > MAX_PIXELS
        {
            return Err(IndependentWireError::Header(
                "dimensions exceed the fixed contract",
            ));
        }
        if payload_length == 0 || payload_length > MAX_CANDIDATE_CONTAINER_BYTES {
            return Err(IndependentWireError::Header(
                "container length exceeds the fixed contract",
            ));
        }
        let length =
            usize::try_from(payload_length).map_err(|_| IndependentWireError::Allocation {
                bytes: payload_length,
            })?;
        let mut container = Vec::new();
        container
            .try_reserve_exact(length)
            .map_err(|_| IndependentWireError::Allocation {
                bytes: payload_length,
            })?;
        container.resize(length, 0);
        reader.read_exact(&mut container)?;
        let actual_payload_sha256: [u8; 32] = Sha256::digest(&container).into();
        if expected_payload_sha256 != actual_payload_sha256 {
            return Err(IndependentWireError::PayloadHash);
        }
        let mut extra = [0_u8; 1];
        if reader.read(&mut extra)? != 0 {
            return Err(IndependentWireError::TrailingData);
        }
        let mut response_hasher = Sha256::new();
        response_hasher.update(header);
        response_hasher.update(&container);
        Ok(CandidateEncodeResponse {
            width,
            height,
            quality,
            response_sha256: response_hasher.finalize().into(),
            container,
        })
    }

    /// Decodes a bounded candidate response only after the response frame and
    /// its container identity have been independently validated.
    pub fn decode_candidate_encode_response(
        response: CandidateEncodeResponse,
    ) -> Result<IndependentJoinOutput, IndependentWireError> {
        let decoded = decode_candidate_container(&response.container)
            .map_err(IndependentWireError::Decode)?;
        if decoded.profile.width != response.width || decoded.profile.height != response.height {
            return Err(IndependentWireError::Dimensions);
        }
        let expected_size = usize::try_from(decoded.profile.width)
            .ok()
            .and_then(|width| {
                usize::try_from(decoded.profile.height)
                    .ok()
                    .and_then(|height| width.checked_mul(height))
            })
            .and_then(|pixels| pixels.checked_mul(4))
            .ok_or(IndependentWireError::OutputSize)?;
        if decoded.rgba.len() != expected_size {
            return Err(IndependentWireError::OutputSize);
        }
        Ok(IndependentJoinOutput {
            candidate_response_sha256: response.response_sha256,
            candidate_quality: response.quality,
            decoded,
        })
    }

    /// Writes a single canonical, EOF-terminated independent join result. The
    /// caller owns persistence; this function has no paths, descriptor, clock,
    /// or receipt behavior.
    pub fn write_independent_join_output(
        writer: &mut impl Write,
        output: &IndependentJoinOutput,
    ) -> Result<(), IndependentWireError> {
        let rgba_length = u64::try_from(output.decoded.rgba.len())
            .map_err(|_| IndependentWireError::OutputSize)?;
        let expected_size = u64::from(output.decoded.profile.width)
            .checked_mul(u64::from(output.decoded.profile.height))
            .and_then(|pixels| pixels.checked_mul(4))
            .ok_or(IndependentWireError::OutputSize)?;
        if rgba_length != expected_size {
            return Err(IndependentWireError::OutputSize);
        }
        if sha256(&output.decoded.rgba) != output.decoded.evidence.rgba_sha256
            || alpha_sha256_from_rgba(&output.decoded.rgba) != output.decoded.evidence.alpha_sha256
        {
            return Err(IndependentWireError::Evidence);
        }
        let primary = output.decoded.evidence.primary;
        let alpha = output.decoded.evidence.alpha;
        let mut header = [0_u8; INDEPENDENT_JOIN_HEADER_BYTES];
        header[0..8].copy_from_slice(INDEPENDENT_JOIN_MAGIC);
        header[8..10].copy_from_slice(&WIRE_VERSION.to_be_bytes());
        header[12..16].copy_from_slice(&output.decoded.profile.width.to_be_bytes());
        header[16..20].copy_from_slice(&output.decoded.profile.height.to_be_bytes());
        header[20..24].copy_from_slice(&output.candidate_quality.to_be_bytes());
        header[24..32].copy_from_slice(&rgba_length.to_be_bytes());
        header[32..64].copy_from_slice(&output.candidate_response_sha256);
        header[64..96].copy_from_slice(&output.decoded.evidence.container_sha256);
        header[96..128].copy_from_slice(&output.decoded.evidence.primary_sample_sha256);
        header[128..160].copy_from_slice(&output.decoded.evidence.alpha_sample_sha256);
        header[160..192].copy_from_slice(&output.decoded.evidence.rgba_sha256);
        header[192..224].copy_from_slice(&output.decoded.evidence.alpha_sha256);
        header[224..256].copy_from_slice(&primary.y.row_packed_sha256);
        header[256..288].copy_from_slice(&primary.u.row_packed_sha256);
        header[288..320].copy_from_slice(&primary.v.row_packed_sha256);
        header[320..352].copy_from_slice(&alpha.y.row_packed_sha256);
        for (offset, stride) in [
            (352, primary.y.stride),
            (356, primary.u.stride),
            (360, primary.v.stride),
            (364, alpha.y.stride),
        ] {
            let stride = u32::try_from(stride).map_err(|_| IndependentWireError::OutputSize)?;
            header[offset..offset + 4].copy_from_slice(&stride.to_be_bytes());
        }
        writer.write_all(&header)?;
        writer.write_all(&output.decoded.rgba)?;
        writer.flush()?;
        Ok(())
    }

    fn convert_primary(
        frame: &NativeFrame<'_>,
        rgba: &mut [u8],
    ) -> Result<PrimaryPlaneEvidence, IndependentDecodeError> {
        let y = frame.luma().map_err(IndependentDecodeError::Native)?;
        let u = frame
            .chroma_u()
            .map_err(IndependentDecodeError::Native)?
            .ok_or(IndependentDecodeError::UnexpectedPlaneLayout)?;
        let v = frame
            .chroma_v()
            .map_err(IndependentDecodeError::Native)?
            .ok_or(IndependentDecodeError::UnexpectedPlaneLayout)?;
        if frame.info().image_format != ImageFormat::Yuv444
            || rgba.len()
                != y.width
                    .checked_mul(y.height)
                    .and_then(|pixels| pixels.checked_mul(4))
                    .ok_or(IndependentDecodeError::Conversion)?
        {
            return Err(IndependentDecodeError::UnexpectedPlaneLayout);
        }
        for row in 0..y.height {
            let y_row = y.row(row).ok_or(IndependentDecodeError::Conversion)?;
            let u_row = u.row(row).ok_or(IndependentDecodeError::Conversion)?;
            let v_row = v.row(row).ok_or(IndependentDecodeError::Conversion)?;
            for column in 0..y.width {
                let pixel_offset = row
                    .checked_mul(y.width)
                    .and_then(|offset| offset.checked_add(column))
                    .and_then(|offset| offset.checked_mul(4))
                    .ok_or(IndependentDecodeError::Conversion)?;
                let [red, green, blue] =
                    fixed_bt601_rgb8(y_row[column], u_row[column], v_row[column]);
                rgba[pixel_offset] = red;
                rgba[pixel_offset + 1] = green;
                rgba[pixel_offset + 2] = blue;
            }
        }
        Ok(PrimaryPlaneEvidence {
            frame: frame.info(),
            y: plane_evidence(y)?,
            u: plane_evidence(u)?,
            v: plane_evidence(v)?,
        })
    }

    fn copy_alpha(
        frame: &NativeFrame<'_>,
        rgba: &mut [u8],
    ) -> Result<AlphaPlaneEvidence, IndependentDecodeError> {
        let alpha = frame.luma().map_err(IndependentDecodeError::Native)?;
        if frame.info().image_format != ImageFormat::Monochrome400
            || rgba.len()
                != alpha
                    .width
                    .checked_mul(alpha.height)
                    .and_then(|pixels| pixels.checked_mul(4))
                    .ok_or(IndependentDecodeError::Conversion)?
        {
            return Err(IndependentDecodeError::UnexpectedPlaneLayout);
        }
        for row in 0..alpha.height {
            let source = alpha.row(row).ok_or(IndependentDecodeError::Conversion)?;
            for (column, alpha_value) in source.iter().copied().enumerate() {
                let offset = row
                    .checked_mul(alpha.width)
                    .and_then(|offset| offset.checked_add(column))
                    .and_then(|offset| offset.checked_mul(4))
                    .ok_or(IndependentDecodeError::Conversion)?;
                rgba[offset + 3] = alpha_value;
            }
        }
        Ok(AlphaPlaneEvidence {
            frame: frame.info(),
            y: plane_evidence(alpha)?,
        })
    }

    fn plane_evidence(plane: NativePlane<'_>) -> Result<RawPlaneEvidence, IndependentDecodeError> {
        let mut hasher = Sha256::new();
        for row in 0..plane.height {
            hasher.update(plane.row(row).ok_or(IndependentDecodeError::Conversion)?);
        }
        Ok(RawPlaneEvidence {
            width: u32::try_from(plane.width).map_err(|_| IndependentDecodeError::Conversion)?,
            height: u32::try_from(plane.height).map_err(|_| IndependentDecodeError::Conversion)?,
            stride: plane.stride,
            row_packed_sha256: hasher.finalize().into(),
        })
    }

    fn sha256(bytes: &[u8]) -> [u8; 32] {
        Sha256::digest(bytes).into()
    }

    fn alpha_sha256_from_rgba(rgba: &[u8]) -> [u8; 32] {
        let mut hasher = Sha256::new();
        for pixel in rgba.chunks_exact(4) {
            hasher.update([pixel[3]]);
        }
        hasher.finalize().into()
    }

    /// Converts one full-range 8-bit BT.601 YUV444 sample with the fixed
    /// independent integer contract. It is public only so the separate
    /// qualification parity harness can compare this exact implementation to the
    /// candidate's direct libavif conversion; production code must not call it.
    #[must_use]
    pub fn fixed_bt601_rgb8(y: u8, u: u8, v: u8) -> [u8; 3] {
        let y = i64::from(y);
        let cb = i64::from(u) - 128;
        let cr = i64::from(v) - 128;
        [
            round_clamped(1000 * y + 1402 * cr, 1000),
            round_clamped(587000 * y - 202008 * cb - 419198 * cr, 587000),
            round_clamped(1000 * y + 1772 * cb, 1000),
        ]
    }

    fn round_clamped(numerator: i64, denominator: i64) -> u8 {
        debug_assert!(denominator > 0);
        if numerator <= 0 {
            return 0;
        }
        let upper = 255_i64 * denominator;
        if numerator >= upper {
            return 255;
        }
        // The inputs above are bounded 8-bit samples and these three fixed
        // denominators, so both intermediate expressions fit signed 64-bit.
        ((numerator * 2 + denominator) / (denominator * 2)) as u8
    }

    #[must_use]
    pub fn max_bitdepth() -> i32 {
        unsafe { bg_libgav1_max_bitdepth() }
    }

    fn status_result(
        stage: &'static str,
        code: i32,
        diagnostic: String,
    ) -> Result<(), NativeDecodeError> {
        if code == STATUS_OK {
            Ok(())
        } else {
            Err(status_error(stage, code, diagnostic))
        }
    }

    fn status_error(
        stage: &'static str,
        code: i32,
        diagnostic: impl Into<String>,
    ) -> NativeDecodeError {
        let known = [
            STATUS_INVALID_ARGUMENT,
            STATUS_NATIVE,
            STATUS_CALLBACK,
            STATUS_ALLOCATION,
            STATUS_FRAME,
            STATUS_EOS,
        ];
        let diagnostic = if known.contains(&code) {
            diagnostic.into()
        } else {
            format!("unexpected wrapper status {code}: {}", diagnostic.into())
        };
        NativeDecodeError::Native {
            stage,
            code,
            diagnostic,
        }
    }

    unsafe fn diagnostic(decoder: *const BgLibgav1Decoder) -> String {
        let pointer = unsafe { bg_libgav1_diagnostic(decoder) };
        if pointer.is_null() {
            return "no native diagnostic".to_owned();
        }
        unsafe { CStr::from_ptr(pointer) }
            .to_string_lossy()
            .into_owned()
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        #[test]
        fn sealed_build_identity_and_c_api_smoke_are_present() {
            assert_eq!(SOURCE_BUILD_REPORT_SHA256.len(), 64);
            assert_eq!(STATIC_ARCHIVE_SHA256.len(), 64);
            assert_eq!(max_bitdepth(), 8);
            assert_eq!(unsafe { bg_libgav1_test_create_destroy() }, STATUS_OK);
        }

        #[test]
        fn callbacks_reject_contract_drift_before_allocation() {
            let expected = NativeDecodeExpectation::primary(1, 1).raw();
            assert_eq!(
                unsafe {
                    bg_libgav1_test_callback_contract(&expected, 10, IMAGE_FORMAT_YUV444, 1, 1, 0)
                },
                STATUS_CALLBACK
            );
            assert_eq!(
                unsafe {
                    bg_libgav1_test_callback_contract(
                        &expected,
                        8,
                        IMAGE_FORMAT_MONOCHROME400,
                        1,
                        1,
                        0,
                    )
                },
                STATUS_CALLBACK
            );
            assert_eq!(
                unsafe {
                    bg_libgav1_test_callback_contract(&expected, 8, IMAGE_FORMAT_YUV444, 2, 1, 0)
                },
                STATUS_CALLBACK
            );
            assert_eq!(
                unsafe {
                    bg_libgav1_test_callback_contract(&expected, 8, IMAGE_FORMAT_YUV444, 1, 1, 1)
                },
                STATUS_CALLBACK
            );
        }

        #[test]
        fn callbacks_enforce_aggregate_limit_and_accept_tiny_valid_buffers() {
            let too_small = NativeDecodeExpectation {
                maximum_native_bytes: 1,
                ..NativeDecodeExpectation::primary(1, 1)
            }
            .raw();
            assert_eq!(
                unsafe {
                    bg_libgav1_test_callback_contract(&too_small, 8, IMAGE_FORMAT_YUV444, 1, 1, 0)
                },
                STATUS_ALLOCATION
            );
            let valid_primary = NativeDecodeExpectation::primary(1, 1).raw();
            assert_eq!(
                unsafe {
                    bg_libgav1_test_callback_contract(
                        &valid_primary,
                        8,
                        IMAGE_FORMAT_YUV444,
                        1,
                        1,
                        0,
                    )
                },
                STATUS_OK
            );
            let valid_alpha = NativeDecodeExpectation::alpha(1, 1).raw();
            assert_eq!(
                unsafe {
                    bg_libgav1_test_callback_contract(
                        &valid_alpha,
                        8,
                        IMAGE_FORMAT_MONOCHROME400,
                        1,
                        1,
                        0,
                    )
                },
                STATUS_OK
            );
        }

        #[test]
        fn fixed_point_bt601_contract_clamps_and_rounds_half_up() {
            assert_eq!(round_clamped(-1, 1000), 0);
            assert_eq!(round_clamped(255_000, 1000), 255);
            assert_eq!(round_clamped(1_500, 1000), 2);
            assert_eq!(round_clamped(179_456, 1000), 179);
            assert_eq!(round_clamped(226_816, 1000), 227);
        }

        #[test]
        fn fixed_point_bt601_full_domain_mapping_is_frozen() {
            let mut hasher = Sha256::new();
            for y in 0..=u8::MAX {
                for u in 0..=u8::MAX {
                    for v in 0..=u8::MAX {
                        hasher.update(fixed_bt601_rgb8(y, u, v));
                    }
                }
            }
            assert_eq!(
                hasher.finalize().as_slice(),
                &[
                    0x0b, 0xa8, 0x33, 0x6e, 0xb8, 0x68, 0x8d, 0x01, 0xb4, 0xea, 0xaa, 0xe8, 0x6c,
                    0x58, 0x9b, 0xa9, 0xf0, 0x05, 0x85, 0x2b, 0xe0, 0x00, 0xce, 0x53, 0x78, 0x7c,
                    0xc8, 0x89, 0x28, 0x32, 0x92, 0xde,
                ],
                "the exhaustive independent BT.601 mapping changed"
            );
        }

        #[test]
        fn independent_response_bridge_rejects_noncanonical_candidate_metadata_before_reading() {
            let mut frame = [0_u8; CANDIDATE_RESPONSE_HEADER_BYTES];
            frame[0..8].copy_from_slice(CANDIDATE_RESPONSE_MAGIC);
            frame[8..10].copy_from_slice(&WIRE_VERSION.to_be_bytes());
            frame[10] = 2;
            frame[11] = 4;
            frame[12] = 1;
            frame[16..20].copy_from_slice(&1_u32.to_be_bytes());
            frame[20..24].copy_from_slice(&1_u32.to_be_bytes());
            frame[24..28].copy_from_slice(&1_u32.to_be_bytes());
            frame[32..36].copy_from_slice(&1_i32.to_be_bytes());
            frame[36..44].copy_from_slice(&1_u64.to_be_bytes());
            assert!(matches!(
                read_candidate_encode_response(&mut std::io::Cursor::new(frame)),
                Err(IndependentWireError::Header(
                    "encoded response metadata is not canonical"
                ))
            ));
        }

        #[test]
        fn independent_response_bridge_writes_only_evidence_bound_rgba() {
            let rgba = vec![10, 20, 30, 40];
            let plane = RawPlaneEvidence {
                width: 1,
                height: 1,
                stride: 64,
                row_packed_sha256: [5; 32],
            };
            let output = IndependentJoinOutput {
                candidate_response_sha256: [1; 32],
                candidate_quality: 80,
                decoded: IndependentDecodedImage {
                    profile: crate::CandidateProfile {
                        width: 1,
                        height: 1,
                        color_item_id: 1,
                        alpha_item_id: 2,
                    },
                    rgba: rgba.clone(),
                    evidence: IndependentDecodeEvidence {
                        container_sha256: [2; 32],
                        primary_sample_sha256: [3; 32],
                        alpha_sample_sha256: [4; 32],
                        primary: PrimaryPlaneEvidence {
                            frame: NativeFrameInfo {
                                width: 1,
                                height: 1,
                                image_format: ImageFormat::Yuv444,
                                strides: [64, 64, 64],
                                color_range: COLOR_RANGE_FULL,
                                color_primary: COLOR_PRIMARY_BT709,
                                transfer_characteristics: TRANSFER_SRGB,
                                matrix_coefficients: MATRIX_BT601,
                            },
                            y: plane,
                            u: plane,
                            v: plane,
                        },
                        alpha: AlphaPlaneEvidence {
                            frame: NativeFrameInfo {
                                width: 1,
                                height: 1,
                                image_format: ImageFormat::Monochrome400,
                                strides: [64, 0, 0],
                                color_range: COLOR_RANGE_FULL,
                                color_primary: 2,
                                transfer_characteristics: 2,
                                matrix_coefficients: 2,
                            },
                            y: plane,
                        },
                        rgba_sha256: sha256(&rgba),
                        alpha_sha256: alpha_sha256_from_rgba(&rgba),
                    },
                },
            };
            let mut bytes = Vec::new();
            write_independent_join_output(&mut bytes, &output).expect("write result");
            assert_eq!(bytes.len(), INDEPENDENT_JOIN_HEADER_BYTES + 4);
            assert_eq!(&bytes[0..8], INDEPENDENT_JOIN_MAGIC);
            assert_eq!(
                u32::from_be_bytes(bytes[12..16].try_into().expect("width")),
                1
            );
            assert_eq!(
                i32::from_be_bytes(bytes[20..24].try_into().expect("quality")),
                80
            );
            assert_eq!(&bytes[32..64], &[1; 32]);
            assert_eq!(&bytes[INDEPENDENT_JOIN_HEADER_BYTES..], rgba.as_slice());
        }

        #[test]
        #[ignore = "requires an externally retained candidate AVIF; this is not descriptor evidence"]
        fn external_candidate_container_reaches_the_independent_native_join() {
            let path = std::env::var_os("BG_DESTROYER_AVIF_LIBGAV1_CANDIDATE_AVIF")
                .expect("external candidate AVIF path is required");
            let bytes = std::fs::read(&path).expect("read external candidate AVIF");
            let decoded = decode_candidate_container(&bytes).expect("independent native join");
            eprintln!(
                "independent native smoke {}x{} primary CICP {}/{}/{} alpha CICP {}/{}/{} container={:02x?} rgba={:02x?}",
                decoded.profile.width,
                decoded.profile.height,
                decoded.evidence.primary.frame.color_primary,
                decoded.evidence.primary.frame.transfer_characteristics,
                decoded.evidence.primary.frame.matrix_coefficients,
                decoded.evidence.alpha.frame.color_primary,
                decoded.evidence.alpha.frame.transfer_characteristics,
                decoded.evidence.alpha.frame.matrix_coefficients,
                decoded.evidence.container_sha256,
                decoded.evidence.rgba_sha256,
            );
            assert_eq!(
                decoded.rgba.len(),
                usize::try_from(decoded.profile.width).expect("width")
                    * usize::try_from(decoded.profile.height).expect("height")
                    * 4
            );
            assert_ne!(decoded.evidence.container_sha256, [0; 32]);
            assert_ne!(decoded.evidence.primary_sample_sha256, [0; 32]);
            assert_ne!(decoded.evidence.alpha_sample_sha256, [0; 32]);
            assert_ne!(decoded.evidence.rgba_sha256, [0; 32]);
            assert_ne!(decoded.evidence.alpha_sha256, [0; 32]);
        }
    }
}

/// Borrowed AV1 payload ranges. The original checked container must remain live
/// through the native decoder's enqueue/dequeue/EOS lifecycle.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Av1Samples<'a> {
    pub profile: CandidateProfile,
    pub primary: &'a [u8],
    pub alpha: &'a [u8],
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub enum ContainerError {
    Empty,
    EncodedLimit { actual: usize, maximum: usize },
    InvalidBox { context: &'static str },
    TopLevelLayout,
    FileType,
    MetaLayout,
    Handler,
    PrimaryItem,
    ItemInfo,
    ItemReference,
    ItemLocation,
    PropertyLayout,
    PropertyValue { kind: [u8; 4] },
    Association,
    Dimensions { width: u32, height: u32 },
    PixelLimit { pixels: u64, maximum: u64 },
    ExtentOutsideMediaData,
    MissingSample,
}

impl fmt::Display for ContainerError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Empty => formatter.write_str("AVIF container is empty"),
            Self::EncodedLimit { actual, maximum } => {
                write!(
                    formatter,
                    "AVIF container is {actual} bytes; maximum is {maximum}"
                )
            }
            Self::InvalidBox { context } => write!(formatter, "invalid {context} box"),
            Self::TopLevelLayout => formatter.write_str("AVIF top-level layout is unsupported"),
            Self::FileType => formatter.write_str("AVIF file type is unsupported"),
            Self::MetaLayout => formatter.write_str("AVIF meta layout is unsupported"),
            Self::Handler => formatter.write_str("AVIF handler is unsupported"),
            Self::PrimaryItem => formatter.write_str("AVIF primary item is unsupported"),
            Self::ItemInfo => formatter.write_str("AVIF item info is unsupported"),
            Self::ItemReference => formatter.write_str("AVIF item reference is unsupported"),
            Self::ItemLocation => formatter.write_str("AVIF item location is unsupported"),
            Self::PropertyLayout => formatter.write_str("AVIF property layout is unsupported"),
            Self::PropertyValue { kind } => {
                write!(formatter, "AVIF property {:?} is unsupported", kind)
            }
            Self::Association => formatter.write_str("AVIF property associations are unsupported"),
            Self::Dimensions { width, height } => {
                write!(
                    formatter,
                    "AVIF dimensions {width}x{height} are unsupported"
                )
            }
            Self::PixelLimit { pixels, maximum } => {
                write!(formatter, "AVIF has {pixels} pixels; maximum is {maximum}")
            }
            Self::ExtentOutsideMediaData => {
                formatter.write_str("AVIF item extent is not wholly inside mdat")
            }
            Self::MissingSample => formatter.write_str("AVIF required AV1 sample is absent"),
        }
    }
}

impl Error for ContainerError {}

/// Extracts the two AV1 sample slices from the reviewed candidate-output profile.
///
/// This is intentionally stricter than AVIF generally: any unexpected box,
/// property, item, layout, transform, metadata, multiple extent, or external
/// reference fails before an AV1 decoder is created.
pub fn extract_candidate_samples(input: &[u8]) -> Result<Av1Samples<'_>, ContainerError> {
    if input.is_empty() {
        return Err(ContainerError::Empty);
    }
    if input.len() > MAX_CONTAINER_BYTES {
        return Err(ContainerError::EncodedLimit {
            actual: input.len(),
            maximum: MAX_CONTAINER_BYTES,
        });
    }

    let top = parse_boxes(input, 0, 3, "top-level")?;
    if top.len() != 3
        || top[0].kind != *b"ftyp"
        || top[1].kind != *b"meta"
        || top[2].kind != *b"mdat"
    {
        return Err(ContainerError::TopLevelLayout);
    }
    validate_file_type(top[0].payload)?;

    let meta = top[1];
    let media_data = top[2];
    let meta_payload = full_box(meta.payload, 0, "meta")?;
    let children = parse_boxes(
        meta_payload,
        meta.payload_start + 4,
        MAX_META_CHILDREN,
        "meta",
    )?;
    let expected_meta_children = [*b"hdlr", *b"pitm", *b"iloc", *b"iinf", *b"iref", *b"iprp"];
    if children
        .iter()
        .map(|entry| entry.kind)
        .ne(expected_meta_children)
    {
        return Err(ContainerError::MetaLayout);
    }

    validate_handler(children[0].payload)?;
    let color_item_id = parse_primary_item(children[1].payload)?;
    let item_ids = parse_item_info(children[3].payload)?;
    let (alpha_item_id, referenced_color_id) = parse_item_reference(children[4].payload)?;
    if referenced_color_id != color_item_id
        || color_item_id == alpha_item_id
        || !same_two_ids(item_ids, color_item_id, alpha_item_id)
    {
        return Err(ContainerError::ItemReference);
    }

    let properties = parse_properties(children[5].payload)?;
    let profile = validate_associations(
        properties.associations,
        properties.properties,
        color_item_id,
        alpha_item_id,
    )?;
    let locations = parse_locations(children[2].payload, color_item_id, alpha_item_id)?;
    let primary = sample_slice(input, media_data, locations.color)?;
    let alpha = sample_slice(input, media_data, locations.alpha)?;

    Ok(Av1Samples {
        profile,
        primary,
        alpha,
    })
}

#[derive(Clone, Copy)]
struct BoxEntry<'a> {
    kind: [u8; 4],
    payload: &'a [u8],
    payload_start: usize,
}

fn parse_boxes<'a>(
    bytes: &'a [u8],
    absolute_start: usize,
    maximum: usize,
    context: &'static str,
) -> Result<Vec<BoxEntry<'a>>, ContainerError> {
    let mut cursor = 0usize;
    let mut boxes = Vec::new();
    while cursor < bytes.len() {
        if boxes.len() == maximum || bytes.len().saturating_sub(cursor) < 8 {
            return Err(ContainerError::InvalidBox { context });
        }
        let size32 = read_u32(&bytes[cursor..cursor + 4], context)?;
        let kind = bytes[cursor + 4..cursor + 8]
            .try_into()
            .map_err(|_| ContainerError::InvalidBox { context })?;
        let (header, size) = if size32 == 1 {
            if bytes.len().saturating_sub(cursor) < 16 {
                return Err(ContainerError::InvalidBox { context });
            }
            let size = usize::try_from(read_u64(&bytes[cursor + 8..cursor + 16], context)?)
                .map_err(|_| ContainerError::InvalidBox { context })?;
            (16usize, size)
        } else if size32 == 0 {
            return Err(ContainerError::InvalidBox { context });
        } else {
            (8usize, size32 as usize)
        };
        if size < header {
            return Err(ContainerError::InvalidBox { context });
        }
        let end = cursor
            .checked_add(size)
            .filter(|end| *end <= bytes.len())
            .ok_or(ContainerError::InvalidBox { context })?;
        let payload_start = absolute_start
            .checked_add(cursor)
            .and_then(|value| value.checked_add(header))
            .ok_or(ContainerError::InvalidBox { context })?;
        boxes.push(BoxEntry {
            kind,
            payload: &bytes[cursor + header..end],
            payload_start,
        });
        cursor = end;
    }
    if cursor != bytes.len() || boxes.is_empty() {
        return Err(ContainerError::InvalidBox { context });
    }
    Ok(boxes)
}

fn validate_file_type(payload: &[u8]) -> Result<(), ContainerError> {
    if payload != b"avif\0\0\0\0avifmif1miafMA1A" {
        return Err(ContainerError::FileType);
    }
    Ok(())
}

fn full_box<'a>(
    payload: &'a [u8],
    expected_version: u8,
    context: &'static str,
) -> Result<&'a [u8], ContainerError> {
    if payload.len() < 4 || payload[0] != expected_version || payload[1..4] != [0, 0, 0] {
        return Err(ContainerError::InvalidBox { context });
    }
    Ok(&payload[4..])
}

fn validate_handler(payload: &[u8]) -> Result<(), ContainerError> {
    let fields = full_box(payload, 0, "hdlr")?;
    if fields.len() < 8 || fields[..4] != [0, 0, 0, 0] || fields[4..8] != *b"pict" {
        return Err(ContainerError::Handler);
    }
    Ok(())
}

fn parse_primary_item(payload: &[u8]) -> Result<u16, ContainerError> {
    let fields = full_box(payload, 0, "pitm")?;
    if fields.len() != 2 {
        return Err(ContainerError::PrimaryItem);
    }
    let id = read_u16(fields, "pitm")?;
    if id == 0 {
        return Err(ContainerError::PrimaryItem);
    }
    Ok(id)
}

fn parse_item_info(payload: &[u8]) -> Result<[u16; 2], ContainerError> {
    let fields = full_box(payload, 0, "iinf")?;
    if fields.len() < 2 || usize::from(read_u16(&fields[..2], "iinf")?) != 2 {
        return Err(ContainerError::ItemInfo);
    }
    let entries = parse_boxes(&fields[2..], 0, 2, "iinf")?;
    if entries.len() != 2 || entries.iter().any(|entry| entry.kind != *b"infe") {
        return Err(ContainerError::ItemInfo);
    }
    let mut ids = [0u16; 2];
    for (index, entry) in entries.iter().enumerate() {
        let fields = full_box(entry.payload, 2, "infe")?;
        if fields.len() < 8 || fields[4..8] != *b"av01" {
            return Err(ContainerError::ItemInfo);
        }
        let id = read_u16(&fields[..2], "infe")?;
        if id == 0 || ids[..index].contains(&id) {
            return Err(ContainerError::ItemInfo);
        }
        ids[index] = id;
    }
    Ok(ids)
}

fn parse_item_reference(payload: &[u8]) -> Result<(u16, u16), ContainerError> {
    let fields = full_box(payload, 0, "iref")?;
    let references = parse_boxes(fields, 0, 1, "iref")?;
    let auxl = references
        .first()
        .filter(|entry| entry.kind == *b"auxl")
        .ok_or(ContainerError::ItemReference)?;
    if auxl.payload.len() != 6 || read_u16(&auxl.payload[2..4], "auxl")? != 1 {
        return Err(ContainerError::ItemReference);
    }
    let alpha = read_u16(&auxl.payload[..2], "auxl")?;
    let color = read_u16(&auxl.payload[4..], "auxl")?;
    if alpha == 0 || color == 0 {
        return Err(ContainerError::ItemReference);
    }
    Ok((alpha, color))
}

struct PropertyGraph<'a> {
    properties: Vec<Property<'a>>,
    associations: Vec<ItemAssociation>,
}

#[derive(Clone, Copy)]
struct Property<'a> {
    kind: [u8; 4],
    payload: &'a [u8],
}

struct ItemAssociation {
    item_id: u16,
    indices: [u8; MAX_ASSOCIATIONS_PER_ITEM],
    count: usize,
}

fn parse_properties(payload: &[u8]) -> Result<PropertyGraph<'_>, ContainerError> {
    let children = parse_boxes(payload, 0, 2, "iprp")?;
    if children.len() != 2 || children[0].kind != *b"ipco" || children[1].kind != *b"ipma" {
        return Err(ContainerError::PropertyLayout);
    }
    let property_boxes = parse_boxes(children[0].payload, 0, MAX_ITEM_PROPERTIES, "ipco")?;
    if property_boxes.is_empty() {
        return Err(ContainerError::PropertyLayout);
    }
    let mut properties = Vec::with_capacity(property_boxes.len());
    for property in property_boxes {
        if [*b"ispe", *b"pixi", *b"av1C", *b"colr", *b"auxC"].contains(&property.kind) {
            properties.push(Property {
                kind: property.kind,
                payload: property.payload,
            });
        } else {
            return Err(ContainerError::PropertyValue {
                kind: property.kind,
            });
        }
    }
    let fields = full_box(children[1].payload, 0, "ipma")?;
    if fields.len() < 4 || read_u32(&fields[..4], "ipma")? != 2 {
        return Err(ContainerError::Association);
    }
    let mut cursor = 4usize;
    let mut associations = Vec::with_capacity(2);
    for _ in 0..2 {
        let item_id = read_u16_at(fields, &mut cursor, "ipma")?;
        let count = usize::from(read_u8_at(fields, &mut cursor, "ipma")?);
        if item_id == 0
            || count != MAX_ASSOCIATIONS_PER_ITEM
            || associations
                .iter()
                .any(|entry: &ItemAssociation| entry.item_id == item_id)
        {
            return Err(ContainerError::Association);
        }
        let mut indices = [0u8; MAX_ASSOCIATIONS_PER_ITEM];
        for index in 0..MAX_ASSOCIATIONS_PER_ITEM {
            let association = read_u8_at(fields, &mut cursor, "ipma")?;
            let property_index = association & 0x7f;
            if property_index == 0
                || usize::from(property_index) > properties.len()
                || indices[..index].contains(&property_index)
                || ((association & 0x80) != 0)
                    != (properties[usize::from(property_index - 1)].kind == *b"av1C")
            {
                return Err(ContainerError::Association);
            }
            indices[index] = property_index;
        }
        associations.push(ItemAssociation {
            item_id,
            indices,
            count,
        });
    }
    if cursor != fields.len() {
        return Err(ContainerError::Association);
    }
    Ok(PropertyGraph {
        properties,
        associations,
    })
}

fn validate_associations(
    associations: Vec<ItemAssociation>,
    properties: Vec<Property<'_>>,
    color_item_id: u16,
    alpha_item_id: u16,
) -> Result<CandidateProfile, ContainerError> {
    if associations.len() != 2 {
        return Err(ContainerError::Association);
    }
    let color = associations
        .iter()
        .find(|entry| entry.item_id == color_item_id)
        .ok_or(ContainerError::Association)?;
    let alpha = associations
        .iter()
        .find(|entry| entry.item_id == alpha_item_id)
        .ok_or(ContainerError::Association)?;
    let color_facts = item_properties(color, &properties, true)?;
    let alpha_facts = item_properties(alpha, &properties, false)?;
    if color_facts.width != alpha_facts.width || color_facts.height != alpha_facts.height {
        return Err(ContainerError::Dimensions {
            width: color_facts.width,
            height: color_facts.height,
        });
    }
    Ok(CandidateProfile {
        width: color_facts.width,
        height: color_facts.height,
        color_item_id,
        alpha_item_id,
    })
}

struct ItemProperties {
    width: u32,
    height: u32,
}

fn item_properties(
    association: &ItemAssociation,
    properties: &[Property<'_>],
    is_color: bool,
) -> Result<ItemProperties, ContainerError> {
    if association.count != MAX_ASSOCIATIONS_PER_ITEM {
        return Err(ContainerError::Association);
    }
    let mut dimensions = None;
    let mut pixel_information = false;
    let mut configuration = false;
    let mut color = false;
    let mut alpha = false;
    for index in association.indices {
        let property = properties
            .get(usize::from(index - 1))
            .ok_or(ContainerError::Association)?;
        if property.kind == *b"ispe" && dimensions.is_none() {
            dimensions = Some(parse_dimensions(property.payload)?);
        } else if property.kind == *b"pixi" && !pixel_information {
            validate_pixel_information(property.payload, is_color)?;
            pixel_information = true;
        } else if property.kind == *b"av1C" && !configuration {
            validate_av1_configuration(property.payload, is_color)?;
            configuration = true;
        } else if property.kind == *b"colr" && is_color && !color {
            if property.payload != CICP_NCLX {
                return Err(ContainerError::PropertyValue { kind: *b"colr" });
            }
            color = true;
        } else if property.kind == *b"auxC" && !is_color && !alpha {
            let fields = full_box(property.payload, 0, "auxC")?;
            if fields != ALPHA_AUXILIARY_URN {
                return Err(ContainerError::PropertyValue { kind: *b"auxC" });
            }
            alpha = true;
        } else {
            return Err(ContainerError::PropertyValue {
                kind: property.kind,
            });
        }
    }
    if dimensions.is_none()
        || !pixel_information
        || !configuration
        || (is_color && !color)
        || (!is_color && !alpha)
    {
        return Err(ContainerError::Association);
    }
    let (width, height) = dimensions.ok_or(ContainerError::Association)?;
    Ok(ItemProperties { width, height })
}

fn parse_dimensions(payload: &[u8]) -> Result<(u32, u32), ContainerError> {
    let fields = full_box(payload, 0, "ispe")?;
    if fields.len() != 8 {
        return Err(ContainerError::PropertyValue { kind: *b"ispe" });
    }
    let width = read_u32(&fields[..4], "ispe")?;
    let height = read_u32(&fields[4..], "ispe")?;
    let pixels = u64::from(width) * u64::from(height);
    if width == 0 || height == 0 || width > MAX_DIMENSION || height > MAX_DIMENSION {
        return Err(ContainerError::Dimensions { width, height });
    }
    if pixels > MAX_PIXELS {
        return Err(ContainerError::PixelLimit {
            pixels,
            maximum: MAX_PIXELS,
        });
    }
    Ok((width, height))
}

fn validate_pixel_information(payload: &[u8], is_color: bool) -> Result<(), ContainerError> {
    let fields = full_box(payload, 0, "pixi")?;
    let expected: &[u8] = if is_color { &[3, 8, 8, 8] } else { &[1, 8] };
    if fields != expected {
        return Err(ContainerError::PropertyValue { kind: *b"pixi" });
    }
    Ok(())
}

fn validate_av1_configuration(payload: &[u8], is_color: bool) -> Result<(), ContainerError> {
    if payload.len() != 4 || payload[0] != 0x81 || payload[3] != 0 {
        return Err(ContainerError::PropertyValue { kind: *b"av1C" });
    }
    let profile = payload[1] >> 5;
    let flags = payload[2];
    let high_bitdepth = flags & 0x40 != 0;
    let twelve_bit = flags & 0x20 != 0;
    let monochrome = flags & 0x10 != 0;
    let subsampling_x = flags & 0x08 != 0;
    let subsampling_y = flags & 0x04 != 0;
    let expected = if is_color {
        (1, false, false, false, false, false)
    } else {
        (0, false, false, true, true, true)
    };
    if (
        profile,
        high_bitdepth,
        twelve_bit,
        monochrome,
        subsampling_x,
        subsampling_y,
    ) != expected
    {
        return Err(ContainerError::PropertyValue { kind: *b"av1C" });
    }
    Ok(())
}

#[derive(Clone, Copy)]
struct ItemRange {
    start: usize,
    len: usize,
}

struct Locations {
    color: ItemRange,
    alpha: ItemRange,
}

fn parse_locations(
    payload: &[u8],
    color_item_id: u16,
    alpha_item_id: u16,
) -> Result<Locations, ContainerError> {
    let fields = full_box(payload, 0, "iloc")?;
    if fields.len() < 4
        || fields[0] != 0x44
        || fields[1] != 0
        || read_u16(&fields[2..4], "iloc")? != 2
    {
        return Err(ContainerError::ItemLocation);
    }
    let mut cursor = 4usize;
    let mut color = None;
    let mut alpha = None;
    for _ in 0..2 {
        let item_id = read_u16_at(fields, &mut cursor, "iloc")?;
        if item_id != color_item_id && item_id != alpha_item_id {
            return Err(ContainerError::ItemLocation);
        }
        if read_u16_at(fields, &mut cursor, "iloc")? != 0
            || read_u16_at(fields, &mut cursor, "iloc")? != 1
        {
            return Err(ContainerError::ItemLocation);
        }
        let start = usize::try_from(read_u32_at(fields, &mut cursor, "iloc")?)
            .map_err(|_| ContainerError::ItemLocation)?;
        let len = usize::try_from(read_u32_at(fields, &mut cursor, "iloc")?)
            .map_err(|_| ContainerError::ItemLocation)?;
        if len == 0 {
            return Err(ContainerError::ItemLocation);
        }
        let destination = if item_id == color_item_id {
            &mut color
        } else {
            &mut alpha
        };
        if destination.replace(ItemRange { start, len }).is_some() {
            return Err(ContainerError::ItemLocation);
        }
    }
    if cursor != fields.len() {
        return Err(ContainerError::ItemLocation);
    }
    Ok(Locations {
        color: color.ok_or(ContainerError::MissingSample)?,
        alpha: alpha.ok_or(ContainerError::MissingSample)?,
    })
}

fn sample_slice<'a>(
    input: &'a [u8],
    media_data: BoxEntry<'_>,
    range: ItemRange,
) -> Result<&'a [u8], ContainerError> {
    let media_start = media_data.payload_start;
    let media_end = media_start
        .checked_add(media_data.payload.len())
        .ok_or(ContainerError::ExtentOutsideMediaData)?;
    let end = range
        .start
        .checked_add(range.len)
        .ok_or(ContainerError::ExtentOutsideMediaData)?;
    if range.start < media_start || end > media_end {
        return Err(ContainerError::ExtentOutsideMediaData);
    }
    input
        .get(range.start..end)
        .ok_or(ContainerError::ExtentOutsideMediaData)
}

fn same_two_ids(ids: [u16; 2], first: u16, second: u16) -> bool {
    (ids[0] == first && ids[1] == second) || (ids[0] == second && ids[1] == first)
}

fn read_u8_at(
    bytes: &[u8],
    cursor: &mut usize,
    context: &'static str,
) -> Result<u8, ContainerError> {
    let value = *bytes
        .get(*cursor)
        .ok_or(ContainerError::InvalidBox { context })?;
    *cursor = cursor
        .checked_add(1)
        .ok_or(ContainerError::InvalidBox { context })?;
    Ok(value)
}

fn read_u16_at(
    bytes: &[u8],
    cursor: &mut usize,
    context: &'static str,
) -> Result<u16, ContainerError> {
    let end = cursor
        .checked_add(2)
        .ok_or(ContainerError::InvalidBox { context })?;
    let value = read_u16(
        bytes
            .get(*cursor..end)
            .ok_or(ContainerError::InvalidBox { context })?,
        context,
    )?;
    *cursor = end;
    Ok(value)
}

fn read_u32_at(
    bytes: &[u8],
    cursor: &mut usize,
    context: &'static str,
) -> Result<u32, ContainerError> {
    let end = cursor
        .checked_add(4)
        .ok_or(ContainerError::InvalidBox { context })?;
    let value = read_u32(
        bytes
            .get(*cursor..end)
            .ok_or(ContainerError::InvalidBox { context })?,
        context,
    )?;
    *cursor = end;
    Ok(value)
}

fn read_u16(bytes: &[u8], context: &'static str) -> Result<u16, ContainerError> {
    bytes
        .try_into()
        .map(u16::from_be_bytes)
        .map_err(|_| ContainerError::InvalidBox { context })
}

fn read_u32(bytes: &[u8], context: &'static str) -> Result<u32, ContainerError> {
    bytes
        .try_into()
        .map(u32::from_be_bytes)
        .map_err(|_| ContainerError::InvalidBox { context })
}

fn read_u64(bytes: &[u8], context: &'static str) -> Result<u64, ContainerError> {
    bytes
        .try_into()
        .map(u64::from_be_bytes)
        .map_err(|_| ContainerError::InvalidBox { context })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn extracts_two_borrowed_candidate_samples() {
        let fixture = valid_container();
        let samples = extract_candidate_samples(&fixture).expect("valid narrow fixture");
        assert_eq!(samples.profile.width, 3);
        assert_eq!(samples.profile.height, 2);
        assert_eq!(samples.primary, b"primary-av1");
        assert_eq!(samples.alpha, b"alpha-av1");
        assert_eq!(samples.profile.color_item_id, 1);
        assert_eq!(samples.profile.alpha_item_id, 2);
    }

    #[test]
    fn rejects_top_level_and_extent_shortcuts() {
        let mut wrong_top = valid_container();
        wrong_top[4..8].copy_from_slice(b"free");
        assert_eq!(
            extract_candidate_samples(&wrong_top),
            Err(ContainerError::TopLevelLayout)
        );

        let mut outside = valid_container();
        let location_offset = find_box_payload(&outside, b"iloc").expect("iloc");
        let first_extent_offset = location_offset + 14;
        outside[first_extent_offset..first_extent_offset + 4]
            .copy_from_slice(&u32::MAX.to_be_bytes());
        assert_eq!(
            extract_candidate_samples(&outside),
            Err(ContainerError::ExtentOutsideMediaData)
        );
    }

    #[test]
    fn rejects_profile_and_association_drift() {
        let mut wrong_color = valid_container();
        let color_offset = find_property_payload(&wrong_color, b"colr", 0).expect("colr");
        wrong_color[color_offset + 9] = 7;
        assert_eq!(
            extract_candidate_samples(&wrong_color),
            Err(ContainerError::PropertyValue { kind: *b"colr" })
        );

        let mut duplicate = valid_container();
        let ipma = find_box_payload(&duplicate, b"ipma").expect("ipma");
        duplicate[ipma + 7] = 0x81;
        assert_eq!(
            extract_candidate_samples(&duplicate),
            Err(ContainerError::Association)
        );
    }

    #[test]
    fn rejects_malformed_box_external_extent_and_unknown_property() {
        let mut zero_sized = valid_container();
        zero_sized[..4].fill(0);
        assert!(matches!(
            extract_candidate_samples(&zero_sized),
            Err(ContainerError::InvalidBox { .. })
        ));

        let mut external = valid_container();
        let location_offset = find_box_payload(&external, b"iloc").expect("iloc");
        external[location_offset + 10..location_offset + 12].copy_from_slice(&1u16.to_be_bytes());
        assert_eq!(
            extract_candidate_samples(&external),
            Err(ContainerError::ItemLocation)
        );

        let mut unexpected = valid_container();
        let colr_payload = find_property_payload(&unexpected, b"colr", 0).expect("colr");
        unexpected[colr_payload - 4..colr_payload].copy_from_slice(b"irot");
        assert_eq!(
            extract_candidate_samples(&unexpected),
            Err(ContainerError::PropertyValue { kind: *b"irot" })
        );
    }

    fn valid_container() -> Vec<u8> {
        let ftyp = boxed(*b"ftyp", b"avif\0\0\0\0avifmif1miafMA1A");
        let primary = b"primary-av1";
        let alpha = b"alpha-av1";
        let first_meta = meta(0, 0, primary.len() as u32, alpha.len() as u32);
        let media_start = ftyp.len() + first_meta.len() + 8;
        let meta = meta(
            media_start as u32,
            (media_start + primary.len()) as u32,
            primary.len() as u32,
            alpha.len() as u32,
        );
        let mut media = Vec::new();
        media.extend_from_slice(primary);
        media.extend_from_slice(alpha);
        let mdat = boxed(*b"mdat", &media);
        [ftyp, meta, mdat].concat()
    }

    fn meta(primary_offset: u32, alpha_offset: u32, primary_len: u32, alpha_len: u32) -> Vec<u8> {
        let hdlr = full_boxed(*b"hdlr", 0, &[*b"\0\0\0\0", *b"pict"].concat());
        let pitm = full_boxed(*b"pitm", 0, &1u16.to_be_bytes());
        let mut iloc_fields = vec![0x44, 0, 0, 2];
        for (item_id, offset, length) in [
            (1u16, primary_offset, primary_len),
            (2, alpha_offset, alpha_len),
        ] {
            iloc_fields.extend_from_slice(&item_id.to_be_bytes());
            iloc_fields.extend_from_slice(&0u16.to_be_bytes());
            iloc_fields.extend_from_slice(&1u16.to_be_bytes());
            iloc_fields.extend_from_slice(&offset.to_be_bytes());
            iloc_fields.extend_from_slice(&length.to_be_bytes());
        }
        let iloc = full_boxed(*b"iloc", 0, &iloc_fields);

        let mut iinf_fields = 2u16.to_be_bytes().to_vec();
        for item_id in [1u16, 2] {
            let mut infe_fields = Vec::new();
            infe_fields.extend_from_slice(&item_id.to_be_bytes());
            infe_fields.extend_from_slice(&0u16.to_be_bytes());
            infe_fields.extend_from_slice(b"av01");
            infe_fields.push(0);
            iinf_fields.extend_from_slice(&full_boxed(*b"infe", 2, &infe_fields));
        }
        let iinf = full_boxed(*b"iinf", 0, &iinf_fields);

        let mut auxl_payload = Vec::new();
        auxl_payload.extend_from_slice(&2u16.to_be_bytes());
        auxl_payload.extend_from_slice(&1u16.to_be_bytes());
        auxl_payload.extend_from_slice(&1u16.to_be_bytes());
        let iref = full_boxed(*b"iref", 0, &boxed(*b"auxl", &auxl_payload));

        let properties = [
            ispe(3, 2),
            pixi(&[8, 8, 8]),
            av1c(1, 0),
            boxed(*b"colr", &CICP_NCLX),
            ispe(3, 2),
            pixi(&[8]),
            av1c(0, 0x1c),
            full_boxed(*b"auxC", 0, ALPHA_AUXILIARY_URN),
        ]
        .concat();
        let ipco = boxed(*b"ipco", &properties);
        let mut ipma_fields = 2u32.to_be_bytes().to_vec();
        ipma_fields.extend_from_slice(&1u16.to_be_bytes());
        ipma_fields.push(4);
        ipma_fields.extend_from_slice(&[1, 2, 0x83, 4]);
        ipma_fields.extend_from_slice(&2u16.to_be_bytes());
        ipma_fields.push(4);
        ipma_fields.extend_from_slice(&[5, 6, 0x87, 8]);
        let ipma = full_boxed(*b"ipma", 0, &ipma_fields);
        let iprp = boxed(*b"iprp", &[ipco, ipma].concat());
        full_boxed(*b"meta", 0, &[hdlr, pitm, iloc, iinf, iref, iprp].concat())
    }

    fn ispe(width: u32, height: u32) -> Vec<u8> {
        full_boxed(
            *b"ispe",
            0,
            &[width.to_be_bytes(), height.to_be_bytes()].concat(),
        )
    }

    fn pixi(depths: &[u8]) -> Vec<u8> {
        let mut fields = vec![depths.len() as u8];
        fields.extend_from_slice(depths);
        full_boxed(*b"pixi", 0, &fields)
    }

    fn av1c(profile: u8, flags: u8) -> Vec<u8> {
        boxed(*b"av1C", &[0x81, profile << 5, flags, 0])
    }

    fn full_boxed(kind: [u8; 4], version: u8, fields: &[u8]) -> Vec<u8> {
        let mut payload = vec![version, 0, 0, 0];
        payload.extend_from_slice(fields);
        boxed(kind, &payload)
    }

    fn boxed(kind: [u8; 4], payload: &[u8]) -> Vec<u8> {
        let size = u32::try_from(payload.len() + 8).expect("test box size");
        let mut output = size.to_be_bytes().to_vec();
        output.extend_from_slice(&kind);
        output.extend_from_slice(payload);
        output
    }

    fn find_box_payload(bytes: &[u8], kind: &[u8; 4]) -> Option<usize> {
        let mut offset = 0usize;
        while offset + 8 <= bytes.len() {
            let size = u32::from_be_bytes(bytes[offset..offset + 4].try_into().ok()?) as usize;
            if size < 8 || offset.checked_add(size)? > bytes.len() {
                return None;
            }
            if &bytes[offset + 4..offset + 8] == kind {
                return Some(offset + 8);
            }
            if matches!(&bytes[offset + 4..offset + 8], b"meta" | b"iprp" | b"ipco") {
                let child_start = if &bytes[offset + 4..offset + 8] == b"meta" {
                    offset + 12
                } else {
                    offset + 8
                };
                if let Some(found) = find_box_payload(&bytes[child_start..offset + size], kind) {
                    return Some(child_start + found);
                }
            }
            offset += size;
        }
        None
    }

    fn find_property_payload(bytes: &[u8], kind: &[u8; 4], occurrence: usize) -> Option<usize> {
        let mut seen = 0usize;
        let mut offset = 0usize;
        while offset + 8 <= bytes.len() {
            let size = u32::from_be_bytes(bytes[offset..offset + 4].try_into().ok()?) as usize;
            if size < 8 || offset.checked_add(size)? > bytes.len() {
                return None;
            }
            let box_kind = &bytes[offset + 4..offset + 8];
            if box_kind == kind {
                if seen == occurrence {
                    return Some(offset + 8);
                }
                seen += 1;
            }
            if matches!(box_kind, b"meta" | b"iprp" | b"ipco") {
                let child_start = if box_kind == b"meta" {
                    offset + 12
                } else {
                    offset + 8
                };
                if let Some(found) = find_property_payload(
                    &bytes[child_start..offset + size],
                    kind,
                    occurrence.saturating_sub(seen),
                ) {
                    return Some(child_start + found);
                }
            }
            offset += size;
        }
        None
    }
}
