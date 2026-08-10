//! Qualification-only, path-free protocol for one AVIF candidate case.
//!
//! The default build is only the bounded framing library. The opt-in
//! `native-worker` feature builds a guarded Linux x64 one-case dispatcher. Neither
//! form is a corpus runner, result-attestation producer, independent decoder, or
//! promotion bridge.

#![forbid(unsafe_code)]

#[cfg(feature = "native-worker")]
pub mod native_worker;

use sha2::{Digest, Sha256};
use std::error::Error;
use std::fmt;
use std::io::{self, Read, Write};

pub const PROTOCOL_ID: &str = "bgd-avif-case-worker-protocol-v1";
pub const PROTOCOL_VERSION: u16 = 1;
pub const REQUEST_HEADER_BYTES: usize = 24;
pub const ENCODE_METADATA_BYTES: usize = 32;
pub const RESPONSE_HEADER_BYTES: usize = 80;
pub const MAX_DECODE_INPUT_BYTES: u64 = 64 * 1024 * 1024;
pub const MAX_ENCODE_INPUT_BYTES: u64 = 256_000_000;
pub const MAX_DECODE_OUTPUT_BYTES: u64 = 256_000_000;
pub const MAX_ENCODE_OUTPUT_BYTES: u64 = 64 * 1024 * 1024;
pub const MAX_DIMENSION: u32 = 16_384;
pub const MAX_PIXELS: u64 = 64_000_000;
pub const MAX_ERROR_CODE_BYTES: usize = 128;
pub const MAX_MESSAGE_BYTES: usize = 4096;

const REQUEST_MAGIC: &[u8; 8] = b"BGDCWREQ";
const RESPONSE_MAGIC: &[u8; 8] = b"BGDCWRES";
const ZERO_SHA256: [u8; 32] = [0; 32];

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
#[repr(u8)]
pub enum Operation {
    Decode = 1,
    Encode = 2,
    Describe = 3,
}

impl Operation {
    fn from_byte(value: u8) -> Result<Self, ProtocolError> {
        match value {
            1 => Ok(Self::Decode),
            2 => Ok(Self::Encode),
            3 => Ok(Self::Describe),
            _ => Err(ProtocolError::UnsupportedOperation(value)),
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Chroma {
    Monochrome,
    Yuv420,
    Yuv422,
    Yuv444,
    Unsupported,
}

impl Chroma {
    fn from_byte(value: u8) -> Result<Self, ProtocolError> {
        match value {
            0 => Ok(Self::Monochrome),
            1 => Ok(Self::Yuv420),
            2 => Ok(Self::Yuv422),
            3 => Ok(Self::Yuv444),
            255 => Ok(Self::Unsupported),
            _ => Err(ProtocolError::NonCanonicalEnum("chroma", value)),
        }
    }

    const fn as_byte(self) -> u8 {
        match self {
            Self::Monochrome => 0,
            Self::Yuv420 => 1,
            Self::Yuv422 => 2,
            Self::Yuv444 => 3,
            Self::Unsupported => 255,
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum PixelRange {
    Full,
    Limited,
    Unsupported,
}

impl PixelRange {
    fn from_byte(value: u8) -> Result<Self, ProtocolError> {
        match value {
            1 => Ok(Self::Full),
            2 => Ok(Self::Limited),
            255 => Ok(Self::Unsupported),
            _ => Err(ProtocolError::NonCanonicalEnum("range", value)),
        }
    }

    const fn as_byte(self) -> u8 {
        match self {
            Self::Full => 1,
            Self::Limited => 2,
            Self::Unsupported => 255,
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum AlphaMode {
    StraightUnassociatedDirty,
    Premultiplied,
    Unsupported,
}

impl AlphaMode {
    fn from_byte(value: u8) -> Result<Self, ProtocolError> {
        match value {
            1 => Ok(Self::StraightUnassociatedDirty),
            2 => Ok(Self::Premultiplied),
            255 => Ok(Self::Unsupported),
            _ => Err(ProtocolError::NonCanonicalEnum("alpha mode", value)),
        }
    }

    const fn as_byte(self) -> u8 {
        match self {
            Self::StraightUnassociatedDirty => 1,
            Self::Premultiplied => 2,
            Self::Unsupported => 255,
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum MetadataPolicy {
    Strip,
    Preserve,
    Unsupported,
}

impl MetadataPolicy {
    fn from_byte(value: u8) -> Result<Self, ProtocolError> {
        match value {
            1 => Ok(Self::Strip),
            2 => Ok(Self::Preserve),
            255 => Ok(Self::Unsupported),
            _ => Err(ProtocolError::NonCanonicalEnum("metadata policy", value)),
        }
    }

    const fn as_byte(self) -> u8 {
        match self {
            Self::Strip => 1,
            Self::Preserve => 2,
            Self::Unsupported => 255,
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct EncodeRequest {
    pub width: u32,
    pub height: u32,
    pub color_quality: i32,
    pub alpha_quality: i32,
    pub bit_depth: i32,
    pub chroma: Chroma,
    pub range: PixelRange,
    pub alpha_mode: AlphaMode,
    pub speed: i32,
    pub worker_limit: i32,
    pub metadata_policy: MetadataPolicy,
}

impl EncodeRequest {
    #[must_use]
    pub const fn frozen(width: u32, height: u32, color_quality: i32) -> Self {
        Self {
            width,
            height,
            color_quality,
            alpha_quality: 100,
            bit_depth: 8,
            chroma: Chroma::Yuv444,
            range: PixelRange::Full,
            alpha_mode: AlphaMode::StraightUnassociatedDirty,
            speed: 10,
            worker_limit: 1,
            metadata_policy: MetadataPolicy::Strip,
        }
    }

    pub fn validate(self) -> Result<ValidatedEncodeRequest, CandidateRejection> {
        if self.width == 0 || self.height == 0 {
            return Err(CandidateRejection::encode_options(
                "invalid-dimensions",
                "encode dimensions must both be nonzero",
            ));
        }
        if self.width > MAX_DIMENSION || self.height > MAX_DIMENSION {
            return Err(CandidateRejection::encode_options(
                "dimension-limit",
                "encode dimensions exceed the 16384-pixel side limit",
            ));
        }
        let pixels = u64::from(self.width)
            .checked_mul(u64::from(self.height))
            .ok_or_else(|| {
                CandidateRejection::encode_options("pixel-limit", "encode pixel count overflowed")
            })?;
        if pixels > MAX_PIXELS {
            return Err(CandidateRejection::encode_options(
                "pixel-limit",
                "encode pixel count exceeds 64000000",
            ));
        }
        if !(1..=100).contains(&self.color_quality) {
            return Err(CandidateRejection::encode_options(
                "quality-out-of-range",
                "color quality must be 1 through 100",
            ));
        }
        if self.alpha_quality != 100 {
            return Err(CandidateRejection::encode_options(
                "alpha-quality-not-100",
                "alpha quality must be exactly 100",
            ));
        }
        if self.bit_depth != 8 {
            return Err(CandidateRejection::encode_options(
                "unsupported-bit-depth",
                "only 8-bit encode is qualified",
            ));
        }
        if self.chroma != Chroma::Yuv444 {
            return Err(CandidateRejection::encode_options(
                "unsupported-chroma",
                "only yuv444 encode is qualified",
            ));
        }
        if self.range != PixelRange::Full {
            return Err(CandidateRejection::encode_options(
                "unsupported-range",
                "only full-range encode is qualified",
            ));
        }
        if self.alpha_mode != AlphaMode::StraightUnassociatedDirty {
            return Err(CandidateRejection::encode_options(
                "unsupported-alpha-mode",
                "only straight unassociated dirty alpha is qualified",
            ));
        }
        if self.speed != 10 {
            return Err(CandidateRejection::encode_options(
                "unsupported-speed",
                "encode speed must be exactly 10",
            ));
        }
        if self.worker_limit != 1 {
            return Err(CandidateRejection::encode_options(
                "worker-limit",
                "encode worker limit must be exactly 1",
            ));
        }
        if self.metadata_policy != MetadataPolicy::Strip {
            return Err(CandidateRejection::encode_options(
                "unsupported-metadata-policy",
                "encode metadata policy must be strip",
            ));
        }
        let rgba_bytes = pixels.checked_mul(4).ok_or_else(|| {
            CandidateRejection::encode_options(
                "allocation-limit",
                "encode RGBA byte count overflowed",
            )
        })?;
        if rgba_bytes > MAX_ENCODE_INPUT_BYTES {
            return Err(CandidateRejection::encode_options(
                "allocation-limit",
                "encode RGBA input exceeds 256000000 bytes",
            ));
        }
        Ok(ValidatedEncodeRequest {
            request: self,
            rgba_bytes,
        })
    }

    fn encode_metadata(self) -> [u8; ENCODE_METADATA_BYTES] {
        let mut output = [0; ENCODE_METADATA_BYTES];
        output[0..4].copy_from_slice(&self.width.to_be_bytes());
        output[4..8].copy_from_slice(&self.height.to_be_bytes());
        output[8..12].copy_from_slice(&self.color_quality.to_be_bytes());
        output[12..16].copy_from_slice(&self.alpha_quality.to_be_bytes());
        output[16..20].copy_from_slice(&self.bit_depth.to_be_bytes());
        output[20] = self.chroma.as_byte();
        output[21] = self.range.as_byte();
        output[22] = self.alpha_mode.as_byte();
        output[23..27].copy_from_slice(&self.speed.to_be_bytes());
        output[27..31].copy_from_slice(&self.worker_limit.to_be_bytes());
        output[31] = self.metadata_policy.as_byte();
        output
    }

    fn decode_metadata(bytes: &[u8; ENCODE_METADATA_BYTES]) -> Result<Self, ProtocolError> {
        Ok(Self {
            width: u32::from_be_bytes(bytes[0..4].try_into().expect("fixed field")),
            height: u32::from_be_bytes(bytes[4..8].try_into().expect("fixed field")),
            color_quality: i32::from_be_bytes(bytes[8..12].try_into().expect("fixed field")),
            alpha_quality: i32::from_be_bytes(bytes[12..16].try_into().expect("fixed field")),
            bit_depth: i32::from_be_bytes(bytes[16..20].try_into().expect("fixed field")),
            chroma: Chroma::from_byte(bytes[20])?,
            range: PixelRange::from_byte(bytes[21])?,
            alpha_mode: AlphaMode::from_byte(bytes[22])?,
            speed: i32::from_be_bytes(bytes[23..27].try_into().expect("fixed field")),
            worker_limit: i32::from_be_bytes(bytes[27..31].try_into().expect("fixed field")),
            metadata_policy: MetadataPolicy::from_byte(bytes[31])?,
        })
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct ValidatedEncodeRequest {
    request: EncodeRequest,
    rgba_bytes: u64,
}

impl ValidatedEncodeRequest {
    #[must_use]
    pub const fn request(self) -> EncodeRequest {
        self.request
    }

    #[must_use]
    pub const fn rgba_bytes(self) -> u64 {
        self.rgba_bytes
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub enum CaseRequest {
    Decode {
        avif: Vec<u8>,
    },
    Encode {
        options: ValidatedEncodeRequest,
        rgba: Vec<u8>,
    },
    Describe,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub enum RequestOutcome {
    Ready(CaseRequest),
    Rejected(CandidateRejection),
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
#[repr(u8)]
pub enum Stage {
    None = 0,
    ContainerProbe = 1,
    Decode = 2,
    EncodeOptions = 3,
    Encode = 4,
    Worker = 5,
}

impl Stage {
    fn from_byte(value: u8) -> Result<Self, ProtocolError> {
        match value {
            0 => Ok(Self::None),
            1 => Ok(Self::ContainerProbe),
            2 => Ok(Self::Decode),
            3 => Ok(Self::EncodeOptions),
            4 => Ok(Self::Encode),
            5 => Ok(Self::Worker),
            _ => Err(ProtocolError::NonCanonicalEnum("response stage", value)),
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
#[repr(u8)]
/// Whether the candidate's full pixel decode or encode call was entered.
///
/// `Unknown` is reserved for worker faults. It is never a valid candidate
/// rejection fact and must not be coerced into a v2 `full_decode_started` value.
pub enum NativeProgress {
    NotStarted = 0,
    Started = 1,
    Unknown = 2,
}

impl NativeProgress {
    fn from_byte(value: u8) -> Result<Self, ProtocolError> {
        match value {
            0 => Ok(Self::NotStarted),
            1 => Ok(Self::Started),
            2 => Ok(Self::Unknown),
            _ => Err(ProtocolError::NonCanonicalEnum("native progress", value)),
        }
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct CandidateRejection {
    stage: Stage,
    native_progress: NativeProgress,
    error_code: String,
    message: String,
}

impl CandidateRejection {
    fn encode_options(error_code: &str, message: &str) -> Self {
        Self {
            stage: Stage::EncodeOptions,
            native_progress: NativeProgress::NotStarted,
            error_code: error_code.to_owned(),
            message: message.to_owned(),
        }
    }

    #[must_use]
    pub fn container_probe(error_code: &str, message: &str) -> Self {
        Self {
            stage: Stage::ContainerProbe,
            native_progress: NativeProgress::NotStarted,
            error_code: error_code.to_owned(),
            message: message.to_owned(),
        }
    }

    #[must_use]
    pub fn decode_started(error_code: &str, message: &str) -> Self {
        Self {
            stage: Stage::Decode,
            native_progress: NativeProgress::Started,
            error_code: error_code.to_owned(),
            message: message.to_owned(),
        }
    }

    #[must_use]
    pub fn encode_started(error_code: &str, message: &str) -> Self {
        Self {
            stage: Stage::Encode,
            native_progress: NativeProgress::Started,
            error_code: error_code.to_owned(),
            message: message.to_owned(),
        }
    }

    #[must_use]
    pub const fn stage(&self) -> Stage {
        self.stage
    }

    #[must_use]
    pub const fn native_progress(&self) -> NativeProgress {
        self.native_progress
    }

    #[must_use]
    pub fn error_code(&self) -> &str {
        &self.error_code
    }

    #[must_use]
    pub fn message(&self) -> &str {
        &self.message
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
#[repr(u8)]
pub enum ResponseStatus {
    Decoded = 1,
    Encoded = 2,
    Rejected = 3,
    WorkerError = 4,
    Described = 5,
}

impl ResponseStatus {
    fn from_byte(value: u8) -> Result<Self, ProtocolError> {
        match value {
            1 => Ok(Self::Decoded),
            2 => Ok(Self::Encoded),
            3 => Ok(Self::Rejected),
            4 => Ok(Self::WorkerError),
            5 => Ok(Self::Described),
            _ => Err(ProtocolError::NonCanonicalEnum("response status", value)),
        }
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct CaseResponse {
    pub status: ResponseStatus,
    pub stage: Stage,
    pub native_progress: NativeProgress,
    pub width: u32,
    pub height: u32,
    pub raw_width: u32,
    pub raw_height: u32,
    pub quality: i32,
    pub error_code: String,
    pub message: String,
    pub payload: Vec<u8>,
}

impl CaseResponse {
    #[must_use]
    pub fn rejected(rejection: CandidateRejection) -> Self {
        Self {
            status: ResponseStatus::Rejected,
            stage: rejection.stage,
            native_progress: rejection.native_progress,
            width: 0,
            height: 0,
            raw_width: 0,
            raw_height: 0,
            quality: -1,
            error_code: rejection.error_code,
            message: rejection.message,
            payload: Vec::new(),
        }
    }

    #[must_use]
    pub fn worker_error(error_code: &str, message: &str) -> Self {
        Self {
            status: ResponseStatus::WorkerError,
            stage: Stage::Worker,
            native_progress: NativeProgress::Unknown,
            width: 0,
            height: 0,
            raw_width: 0,
            raw_height: 0,
            quality: -1,
            error_code: error_code.to_owned(),
            message: message.to_owned(),
            payload: Vec::new(),
        }
    }

    #[must_use]
    pub fn description(message: &str) -> Self {
        Self {
            status: ResponseStatus::Described,
            stage: Stage::Worker,
            native_progress: NativeProgress::NotStarted,
            width: 0,
            height: 0,
            raw_width: 0,
            raw_height: 0,
            quality: -1,
            error_code: String::new(),
            message: message.to_owned(),
            payload: Vec::new(),
        }
    }

    fn validate(&self) -> Result<(), ProtocolError> {
        validate_text(&self.error_code, MAX_ERROR_CODE_BYTES, true, "error code")?;
        validate_text(&self.message, MAX_MESSAGE_BYTES, false, "message")?;
        validate_response_header(
            self.status,
            self.stage,
            self.native_progress,
            self.width,
            self.height,
            self.raw_width,
            self.raw_height,
            self.quality,
            self.payload.len() as u64,
            self.error_code.len() as u16,
            self.message.len() as u16,
        )
    }
}

#[derive(Debug)]
pub enum ProtocolError {
    Io(io::Error),
    InvalidMagic(&'static str),
    UnsupportedVersion(u16),
    UnsupportedOperation(u8),
    NonZeroReserved(&'static str),
    NonCanonicalEnum(&'static str, u8),
    MetadataLength { operation: Operation, actual: u16 },
    PayloadLength { operation: Operation, actual: u64 },
    PayloadLengthContract { expected: u64, actual: u64 },
    Allocation { bytes: u64 },
    TrailingData,
    InvalidText(&'static str),
    ResponseInvariant(&'static str),
}

impl fmt::Display for ProtocolError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Io(error) => write!(formatter, "protocol I/O failed: {error}"),
            Self::InvalidMagic(kind) => write!(formatter, "invalid {kind} frame magic"),
            Self::UnsupportedVersion(version) => {
                write!(formatter, "unsupported protocol version {version}")
            }
            Self::UnsupportedOperation(operation) => {
                write!(formatter, "unsupported request operation {operation}")
            }
            Self::NonZeroReserved(field) => write!(formatter, "{field} must be zero"),
            Self::NonCanonicalEnum(field, value) => {
                write!(formatter, "{field} has noncanonical value {value}")
            }
            Self::MetadataLength { operation, actual } => write!(
                formatter,
                "{operation:?} request metadata length {actual} is not canonical"
            ),
            Self::PayloadLength { operation, actual } => {
                write!(
                    formatter,
                    "{operation:?} request payload length {actual} is invalid"
                )
            }
            Self::PayloadLengthContract { expected, actual } => write!(
                formatter,
                "request payload length {actual} does not equal required {expected}"
            ),
            Self::Allocation { bytes } => {
                write!(
                    formatter,
                    "cannot allocate bounded {bytes}-byte protocol payload"
                )
            }
            Self::TrailingData => formatter.write_str("trailing data follows the single frame"),
            Self::InvalidText(field) => write!(formatter, "response {field} is not canonical"),
            Self::ResponseInvariant(message) => write!(formatter, "{message}"),
        }
    }
}

impl Error for ProtocolError {
    fn source(&self) -> Option<&(dyn Error + 'static)> {
        match self {
            Self::Io(error) => Some(error),
            _ => None,
        }
    }
}

impl From<io::Error> for ProtocolError {
    fn from(error: io::Error) -> Self {
        Self::Io(error)
    }
}

pub fn read_request(reader: &mut impl Read) -> Result<RequestOutcome, ProtocolError> {
    let mut header = [0; REQUEST_HEADER_BYTES];
    reader.read_exact(&mut header)?;
    if &header[0..8] != REQUEST_MAGIC {
        return Err(ProtocolError::InvalidMagic("request"));
    }
    let version = u16::from_be_bytes(header[8..10].try_into().expect("fixed field"));
    if version != PROTOCOL_VERSION {
        return Err(ProtocolError::UnsupportedVersion(version));
    }
    let operation = Operation::from_byte(header[10])?;
    if header[11] != 0 {
        return Err(ProtocolError::NonZeroReserved("request flags"));
    }
    let metadata_length = u16::from_be_bytes(header[12..14].try_into().expect("fixed field"));
    if header[14..16] != [0, 0] {
        return Err(ProtocolError::NonZeroReserved("request header padding"));
    }
    let payload_length = u64::from_be_bytes(header[16..24].try_into().expect("fixed field"));

    match operation {
        Operation::Decode => {
            if metadata_length != 0 {
                return Err(ProtocolError::MetadataLength {
                    operation,
                    actual: metadata_length,
                });
            }
            if payload_length == 0 || payload_length > MAX_DECODE_INPUT_BYTES {
                return Err(ProtocolError::PayloadLength {
                    operation,
                    actual: payload_length,
                });
            }
            let payload = read_payload(reader, payload_length)?;
            require_eof(reader)?;
            Ok(RequestOutcome::Ready(CaseRequest::Decode { avif: payload }))
        }
        Operation::Encode => {
            if metadata_length as usize != ENCODE_METADATA_BYTES {
                return Err(ProtocolError::MetadataLength {
                    operation,
                    actual: metadata_length,
                });
            }
            if payload_length == 0 || payload_length > MAX_ENCODE_INPUT_BYTES {
                return Err(ProtocolError::PayloadLength {
                    operation,
                    actual: payload_length,
                });
            }
            let mut metadata = [0; ENCODE_METADATA_BYTES];
            reader.read_exact(&mut metadata)?;
            let request = EncodeRequest::decode_metadata(&metadata)?;
            match request.validate() {
                Err(rejection) => {
                    drain_payload(reader, payload_length)?;
                    require_eof(reader)?;
                    Ok(RequestOutcome::Rejected(rejection))
                }
                Ok(validated) => {
                    if payload_length != validated.rgba_bytes {
                        return Err(ProtocolError::PayloadLengthContract {
                            expected: validated.rgba_bytes,
                            actual: payload_length,
                        });
                    }
                    let payload = read_payload(reader, payload_length)?;
                    require_eof(reader)?;
                    Ok(RequestOutcome::Ready(CaseRequest::Encode {
                        options: validated,
                        rgba: payload,
                    }))
                }
            }
        }
        Operation::Describe => {
            if metadata_length != 0 {
                return Err(ProtocolError::MetadataLength {
                    operation,
                    actual: metadata_length,
                });
            }
            if payload_length != 0 {
                return Err(ProtocolError::PayloadLength {
                    operation,
                    actual: payload_length,
                });
            }
            require_eof(reader)?;
            Ok(RequestOutcome::Ready(CaseRequest::Describe))
        }
    }
}

pub fn write_request(writer: &mut impl Write, request: &CaseRequest) -> Result<(), ProtocolError> {
    match request {
        CaseRequest::Decode { avif } => write_decode_request(writer, avif),
        CaseRequest::Encode { options, rgba } => {
            let validated = options.request.validate().map_err(|_| {
                ProtocolError::ResponseInvariant("cannot serialize rejected encode options")
            })?;
            if validated != *options || rgba.len() as u64 != validated.rgba_bytes {
                return Err(ProtocolError::PayloadLengthContract {
                    expected: validated.rgba_bytes,
                    actual: rgba.len() as u64,
                });
            }
            write_encode_attempt(writer, options.request, rgba)
        }
        CaseRequest::Describe => write_describe_request(writer),
    }
}

/// Writes one canonical decode attempt without accepting a path or second frame.
pub fn write_decode_request(writer: &mut impl Write, avif: &[u8]) -> Result<(), ProtocolError> {
    write_decode_request_from_reader(writer, &mut std::io::Cursor::new(avif), avif.len() as u64)
}

/// Streams one exact decode payload into a canonical request frame.
///
/// The reader must provide exactly `payload_length` bytes followed by EOF. This
/// keeps a supervisor from rebuilding the protocol header or allocating a second
/// full-size fixture copy before native work starts.
pub fn write_decode_request_from_reader(
    writer: &mut impl Write,
    reader: &mut impl Read,
    payload_length: u64,
) -> Result<(), ProtocolError> {
    validate_request_payload_length(Operation::Decode, payload_length)?;
    write_request_header(writer, Operation::Decode, &[], payload_length)?;
    copy_exact_payload(reader, writer, payload_length)
}

/// Writes one canonical path-free runtime-description request.
pub fn write_describe_request(writer: &mut impl Write) -> Result<(), ProtocolError> {
    write_request_frame(writer, Operation::Describe, &[], &[])
}

/// Writes one canonical encode attempt, including intentionally unsupported
/// candidate options used by rejected qualification cases.
///
/// This function validates only the wire-level nonempty aggregate payload bound.
/// `read_request` applies the candidate option contract and returns either a
/// ready request, a clean option rejection, or a protocol error. The future
/// supervisor remains responsible for binding `rgba` to the exact fixture.
pub fn write_encode_attempt(
    writer: &mut impl Write,
    options: EncodeRequest,
    rgba: &[u8],
) -> Result<(), ProtocolError> {
    write_encode_attempt_from_reader(
        writer,
        options,
        &mut std::io::Cursor::new(rgba),
        rgba.len() as u64,
    )
}

/// Streams one exact encode payload into a canonical request frame.
///
/// Deliberately unsupported option values remain serializable so a candidate
/// worker can return its typed `encode-options` rejection. The reader still must
/// provide exactly the declared bounded bytes followed by EOF.
pub fn write_encode_attempt_from_reader(
    writer: &mut impl Write,
    options: EncodeRequest,
    reader: &mut impl Read,
    payload_length: u64,
) -> Result<(), ProtocolError> {
    validate_request_payload_length(Operation::Encode, payload_length)?;
    write_request_header(
        writer,
        Operation::Encode,
        &options.encode_metadata(),
        payload_length,
    )?;
    copy_exact_payload(reader, writer, payload_length)
}

fn write_request_frame(
    writer: &mut impl Write,
    operation: Operation,
    metadata: &[u8],
    payload: &[u8],
) -> Result<(), ProtocolError> {
    write_request_header(writer, operation, metadata, payload.len() as u64)?;
    writer.write_all(payload)?;
    Ok(())
}

fn write_request_header(
    writer: &mut impl Write,
    operation: Operation,
    metadata: &[u8],
    payload_length: u64,
) -> Result<(), ProtocolError> {
    let mut header = [0; REQUEST_HEADER_BYTES];
    header[0..8].copy_from_slice(REQUEST_MAGIC);
    header[8..10].copy_from_slice(&PROTOCOL_VERSION.to_be_bytes());
    header[10] = operation as u8;
    let metadata_length = u16::try_from(metadata.len())
        .map_err(|_| ProtocolError::ResponseInvariant("request metadata length overflowed"))?;
    header[12..14].copy_from_slice(&metadata_length.to_be_bytes());
    header[16..24].copy_from_slice(&payload_length.to_be_bytes());
    writer.write_all(&header)?;
    writer.write_all(metadata)?;
    Ok(())
}

fn validate_request_payload_length(
    operation: Operation,
    payload_length: u64,
) -> Result<(), ProtocolError> {
    let maximum = match operation {
        Operation::Decode => MAX_DECODE_INPUT_BYTES,
        Operation::Encode => MAX_ENCODE_INPUT_BYTES,
        Operation::Describe => 0,
    };
    if payload_length == 0 || payload_length > maximum {
        return Err(ProtocolError::PayloadLength {
            operation,
            actual: payload_length,
        });
    }
    Ok(())
}

fn copy_exact_payload(
    reader: &mut impl Read,
    writer: &mut impl Write,
    payload_length: u64,
) -> Result<(), ProtocolError> {
    let mut remaining = payload_length;
    let mut buffer = [0_u8; 64 * 1024];
    while remaining != 0 {
        let wanted = usize::try_from(remaining.min(buffer.len() as u64))
            .expect("bounded request payload chunk fits usize");
        let read = reader.read(&mut buffer[..wanted])?;
        if read == 0 {
            return Err(ProtocolError::Io(io::Error::new(
                io::ErrorKind::UnexpectedEof,
                "request payload ended before its declared length",
            )));
        }
        writer.write_all(&buffer[..read])?;
        remaining -= read as u64;
    }
    require_eof(reader)
}

pub fn write_response(
    writer: &mut impl Write,
    response: &CaseResponse,
) -> Result<(), ProtocolError> {
    response.validate()?;
    let code = response.error_code.as_bytes();
    let message = response.message.as_bytes();
    let payload_hash = if response.payload.is_empty() {
        ZERO_SHA256
    } else {
        Sha256::digest(&response.payload).into()
    };
    let mut header = [0; RESPONSE_HEADER_BYTES];
    header[0..8].copy_from_slice(RESPONSE_MAGIC);
    header[8..10].copy_from_slice(&PROTOCOL_VERSION.to_be_bytes());
    header[10] = response.status as u8;
    header[11] = response.stage as u8;
    header[12] = response.native_progress as u8;
    header[16..20].copy_from_slice(&response.width.to_be_bytes());
    header[20..24].copy_from_slice(&response.height.to_be_bytes());
    header[24..28].copy_from_slice(&response.raw_width.to_be_bytes());
    header[28..32].copy_from_slice(&response.raw_height.to_be_bytes());
    header[32..36].copy_from_slice(&response.quality.to_be_bytes());
    header[36..44].copy_from_slice(&(response.payload.len() as u64).to_be_bytes());
    header[44..76].copy_from_slice(&payload_hash);
    header[76..78].copy_from_slice(&(code.len() as u16).to_be_bytes());
    header[78..80].copy_from_slice(&(message.len() as u16).to_be_bytes());
    writer.write_all(&header)?;
    writer.write_all(code)?;
    writer.write_all(message)?;
    writer.write_all(&response.payload)?;
    Ok(())
}

pub fn read_response(reader: &mut impl Read) -> Result<CaseResponse, ProtocolError> {
    let mut header = [0; RESPONSE_HEADER_BYTES];
    reader.read_exact(&mut header)?;
    if &header[0..8] != RESPONSE_MAGIC {
        return Err(ProtocolError::InvalidMagic("response"));
    }
    let version = u16::from_be_bytes(header[8..10].try_into().expect("fixed field"));
    if version != PROTOCOL_VERSION {
        return Err(ProtocolError::UnsupportedVersion(version));
    }
    let status = ResponseStatus::from_byte(header[10])?;
    let stage = Stage::from_byte(header[11])?;
    let native_progress = NativeProgress::from_byte(header[12])?;
    if header[13..16] != [0, 0, 0] {
        return Err(ProtocolError::NonZeroReserved("response flags/padding"));
    }
    let width = u32::from_be_bytes(header[16..20].try_into().expect("fixed field"));
    let height = u32::from_be_bytes(header[20..24].try_into().expect("fixed field"));
    let raw_width = u32::from_be_bytes(header[24..28].try_into().expect("fixed field"));
    let raw_height = u32::from_be_bytes(header[28..32].try_into().expect("fixed field"));
    let quality = i32::from_be_bytes(header[32..36].try_into().expect("fixed field"));
    let payload_length = u64::from_be_bytes(header[36..44].try_into().expect("fixed field"));
    let expected_hash: [u8; 32] = header[44..76].try_into().expect("fixed field");
    let code_length = u16::from_be_bytes(header[76..78].try_into().expect("fixed field"));
    let message_length = u16::from_be_bytes(header[78..80].try_into().expect("fixed field"));
    if code_length as usize > MAX_ERROR_CODE_BYTES || message_length as usize > MAX_MESSAGE_BYTES {
        return Err(ProtocolError::InvalidText("length"));
    }
    validate_response_header(
        status,
        stage,
        native_progress,
        width,
        height,
        raw_width,
        raw_height,
        quality,
        payload_length,
        code_length,
        message_length,
    )?;
    let code = read_text(reader, code_length as usize, "error code")?;
    let message = read_text(reader, message_length as usize, "message")?;
    let payload = read_payload(reader, payload_length)?;
    require_eof(reader)?;
    let actual_hash: [u8; 32] = if payload.is_empty() {
        ZERO_SHA256
    } else {
        Sha256::digest(&payload).into()
    };
    if expected_hash != actual_hash {
        return Err(ProtocolError::ResponseInvariant(
            "response payload SHA-256 mismatch",
        ));
    }
    let response = CaseResponse {
        status,
        stage,
        native_progress,
        width,
        height,
        raw_width,
        raw_height,
        quality,
        error_code: code,
        message,
        payload,
    };
    response.validate()?;
    Ok(response)
}

#[allow(clippy::too_many_arguments)]
fn validate_response_header(
    status: ResponseStatus,
    stage: Stage,
    native_progress: NativeProgress,
    width: u32,
    height: u32,
    raw_width: u32,
    raw_height: u32,
    quality: i32,
    payload_length: u64,
    code_length: u16,
    message_length: u16,
) -> Result<(), ProtocolError> {
    match status {
        ResponseStatus::Decoded => {
            let expected = checked_rgba_bytes(width, height)?;
            validate_decoded_dimension_relation(width, height, raw_width, raw_height)?;
            if stage != Stage::Decode
                || native_progress != NativeProgress::Started
                || quality != -1
                || payload_length != expected
                || payload_length > MAX_DECODE_OUTPUT_BYTES
                || code_length != 0
                || message_length != 0
            {
                return Err(ProtocolError::ResponseInvariant(
                    "decoded response header is inconsistent",
                ));
            }
        }
        ResponseStatus::Encoded => {
            validate_dimensions(width, height)?;
            if stage != Stage::Encode
                || native_progress != NativeProgress::Started
                || raw_width != 0
                || raw_height != 0
                || !(1..=100).contains(&quality)
                || payload_length == 0
                || payload_length > MAX_ENCODE_OUTPUT_BYTES
                || code_length != 0
                || message_length != 0
            {
                return Err(ProtocolError::ResponseInvariant(
                    "encoded response header is inconsistent",
                ));
            }
        }
        ResponseStatus::Rejected => {
            if !valid_rejection_progress(stage, native_progress)
                || payload_length != 0
                || width != 0
                || height != 0
                || raw_width != 0
                || raw_height != 0
                || quality != -1
                || code_length == 0
            {
                return Err(ProtocolError::ResponseInvariant(
                    "candidate rejection header is inconsistent",
                ));
            }
        }
        ResponseStatus::WorkerError => {
            if stage != Stage::Worker
                || native_progress != NativeProgress::Unknown
                || payload_length != 0
                || width != 0
                || height != 0
                || raw_width != 0
                || raw_height != 0
                || quality != -1
                || code_length == 0
            {
                return Err(ProtocolError::ResponseInvariant(
                    "worker error header is inconsistent",
                ));
            }
        }
        ResponseStatus::Described => {
            if stage != Stage::Worker
                || native_progress != NativeProgress::NotStarted
                || payload_length != 0
                || width != 0
                || height != 0
                || raw_width != 0
                || raw_height != 0
                || quality != -1
                || code_length != 0
                || message_length == 0
            {
                return Err(ProtocolError::ResponseInvariant(
                    "runtime description header is inconsistent",
                ));
            }
        }
    }
    Ok(())
}

fn checked_rgba_bytes(width: u32, height: u32) -> Result<u64, ProtocolError> {
    validate_dimensions(width, height)?
        .checked_mul(4)
        .ok_or(ProtocolError::ResponseInvariant(
            "RGBA dimensions overflowed",
        ))
}

fn validate_dimensions(width: u32, height: u32) -> Result<u64, ProtocolError> {
    if width == 0 || height == 0 || width > MAX_DIMENSION || height > MAX_DIMENSION {
        return Err(ProtocolError::ResponseInvariant(
            "response dimensions exceed the qualified side contract",
        ));
    }
    let pixels =
        u64::from(width)
            .checked_mul(u64::from(height))
            .ok_or(ProtocolError::ResponseInvariant(
                "response pixel dimensions overflowed",
            ))?;
    if pixels > MAX_PIXELS {
        return Err(ProtocolError::ResponseInvariant(
            "response dimensions exceed the qualified pixel contract",
        ));
    }
    Ok(pixels)
}

fn validate_decoded_dimension_relation(
    width: u32,
    height: u32,
    raw_width: u32,
    raw_height: u32,
) -> Result<(), ProtocolError> {
    validate_dimensions(width, height)?;
    validate_dimensions(raw_width, raw_height)?;
    if !((width == raw_width && height == raw_height)
        || (width == raw_height && height == raw_width))
    {
        return Err(ProtocolError::ResponseInvariant(
            "decoded final dimensions are neither raw dimensions nor their orientation swap",
        ));
    }
    Ok(())
}

fn valid_rejection_progress(stage: Stage, progress: NativeProgress) -> bool {
    matches!(
        (stage, progress),
        (
            Stage::ContainerProbe | Stage::EncodeOptions,
            NativeProgress::NotStarted
        ) | (Stage::Decode | Stage::Encode, NativeProgress::Started)
    )
}

fn read_payload(reader: &mut impl Read, length: u64) -> Result<Vec<u8>, ProtocolError> {
    let length_usize =
        usize::try_from(length).map_err(|_| ProtocolError::Allocation { bytes: length })?;
    let mut output = Vec::new();
    output
        .try_reserve_exact(length_usize)
        .map_err(|_| ProtocolError::Allocation { bytes: length })?;
    output.resize(length_usize, 0);
    reader.read_exact(&mut output)?;
    Ok(output)
}

fn drain_payload(reader: &mut impl Read, mut length: u64) -> Result<(), ProtocolError> {
    let mut buffer = [0; 8192];
    while length != 0 {
        let chunk = usize::try_from(length.min(buffer.len() as u64)).expect("bounded chunk");
        reader.read_exact(&mut buffer[..chunk])?;
        length -= chunk as u64;
    }
    Ok(())
}

fn require_eof(reader: &mut impl Read) -> Result<(), ProtocolError> {
    let mut extra = [0; 1];
    if reader.read(&mut extra)? == 0 {
        Ok(())
    } else {
        Err(ProtocolError::TrailingData)
    }
}

fn validate_text(
    value: &str,
    maximum: usize,
    identifier: bool,
    field: &'static str,
) -> Result<(), ProtocolError> {
    if value.len() > maximum
        || value.chars().any(char::is_control)
        || (identifier
            && !value.is_empty()
            && (!value.as_bytes()[0].is_ascii_lowercase() && !value.as_bytes()[0].is_ascii_digit()
                || !value.bytes().all(|byte| {
                    byte.is_ascii_lowercase() || byte.is_ascii_digit() || b".-".contains(&byte)
                })))
    {
        return Err(ProtocolError::InvalidText(field));
    }
    Ok(())
}

fn read_text(
    reader: &mut impl Read,
    length: usize,
    field: &'static str,
) -> Result<String, ProtocolError> {
    let bytes = read_payload(reader, length as u64)?;
    let value = String::from_utf8(bytes).map_err(|_| ProtocolError::InvalidText(field))?;
    validate_text(
        &value,
        if field == "error code" {
            MAX_ERROR_CODE_BYTES
        } else {
            MAX_MESSAGE_BYTES
        },
        field == "error code",
        field,
    )?;
    Ok(value)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    fn decode_frame(payload: &[u8]) -> Vec<u8> {
        let request = CaseRequest::Decode {
            avif: payload.to_vec(),
        };
        let mut frame = Vec::new();
        write_request(&mut frame, &request).unwrap();
        frame
    }

    fn encode_frame(options: EncodeRequest, payload: &[u8]) -> Vec<u8> {
        let mut frame = Vec::new();
        write_encode_attempt(&mut frame, options, payload).unwrap();
        frame
    }

    #[test]
    fn decode_request_round_trip_is_exact_and_requires_eof() {
        let frame = decode_frame(b"small avif bytes");
        assert_eq!(
            read_request(&mut Cursor::new(&frame)).unwrap(),
            RequestOutcome::Ready(CaseRequest::Decode {
                avif: b"small avif bytes".to_vec()
            })
        );
        let mut trailing = frame;
        trailing.push(0);
        assert!(matches!(
            read_request(&mut Cursor::new(trailing)),
            Err(ProtocolError::TrailingData)
        ));
    }

    #[test]
    fn streaming_request_writers_preserve_the_canonical_frame_and_require_eof() {
        let payload = b"streamed fixture bytes";
        let mut streamed_decode = Vec::new();
        write_decode_request_from_reader(
            &mut streamed_decode,
            &mut Cursor::new(payload),
            payload.len() as u64,
        )
        .unwrap();
        assert_eq!(streamed_decode, decode_frame(payload));

        let options = EncodeRequest::frozen(1, 1, 50);
        let rgba = [1, 2, 3, 4];
        let mut streamed_encode = Vec::new();
        write_encode_attempt_from_reader(
            &mut streamed_encode,
            options,
            &mut Cursor::new(rgba),
            rgba.len() as u64,
        )
        .unwrap();
        assert_eq!(streamed_encode, encode_frame(options, &rgba));

        assert!(matches!(
            write_decode_request_from_reader(&mut Vec::new(), &mut Cursor::new(b"x"), 2),
            Err(ProtocolError::Io(error)) if error.kind() == io::ErrorKind::UnexpectedEof
        ));
        assert!(matches!(
            write_decode_request_from_reader(&mut Vec::new(), &mut Cursor::new(b"xy"), 1),
            Err(ProtocolError::TrailingData)
        ));
    }

    #[test]
    fn runtime_description_request_and_response_are_path_free_single_frames() {
        let mut request = Vec::new();
        write_describe_request(&mut request).unwrap();
        assert_eq!(
            read_request(&mut Cursor::new(&request)).unwrap(),
            RequestOutcome::Ready(CaseRequest::Describe)
        );
        let mut invalid_request = request;
        invalid_request[16..24].copy_from_slice(&1_u64.to_be_bytes());
        invalid_request.push(0);
        assert!(matches!(
            read_request(&mut Cursor::new(invalid_request)),
            Err(ProtocolError::PayloadLength {
                operation: Operation::Describe,
                actual: 1
            })
        ));

        let response = CaseResponse::description("qualification-only=true");
        let mut response_frame = Vec::new();
        write_response(&mut response_frame, &response).unwrap();
        assert_eq!(
            read_response(&mut Cursor::new(response_frame)).unwrap(),
            response
        );
    }

    #[test]
    fn valid_encode_request_round_trip_carries_every_frozen_option() {
        let options = EncodeRequest::frozen(2, 3, 77);
        let rgba = vec![42; 24];
        let validated = options.validate().unwrap();
        let request = CaseRequest::Encode {
            options: validated,
            rgba: rgba.clone(),
        };
        let mut frame = Vec::new();
        write_request(&mut frame, &request).unwrap();
        assert_eq!(
            read_request(&mut Cursor::new(frame)).unwrap(),
            RequestOutcome::Ready(CaseRequest::Encode {
                options: validated,
                rgba,
            })
        );
    }

    #[test]
    fn every_encode_option_rejects_before_native_work() {
        let mutations: Vec<(&str, EncodeRequest)> = vec![
            ("invalid-dimensions", EncodeRequest::frozen(0, 1, 50)),
            ("dimension-limit", EncodeRequest::frozen(16_385, 1, 50)),
            ("pixel-limit", EncodeRequest::frozen(16_384, 16_384, 50)),
            ("quality-out-of-range", EncodeRequest::frozen(1, 1, 0)),
            (
                "alpha-quality-not-100",
                EncodeRequest {
                    alpha_quality: 99,
                    ..EncodeRequest::frozen(1, 1, 50)
                },
            ),
            (
                "unsupported-bit-depth",
                EncodeRequest {
                    bit_depth: 10,
                    ..EncodeRequest::frozen(1, 1, 50)
                },
            ),
            (
                "unsupported-chroma",
                EncodeRequest {
                    chroma: Chroma::Yuv420,
                    ..EncodeRequest::frozen(1, 1, 50)
                },
            ),
            (
                "unsupported-range",
                EncodeRequest {
                    range: PixelRange::Limited,
                    ..EncodeRequest::frozen(1, 1, 50)
                },
            ),
            (
                "unsupported-alpha-mode",
                EncodeRequest {
                    alpha_mode: AlphaMode::Premultiplied,
                    ..EncodeRequest::frozen(1, 1, 50)
                },
            ),
            (
                "unsupported-speed",
                EncodeRequest {
                    speed: 9,
                    ..EncodeRequest::frozen(1, 1, 50)
                },
            ),
            (
                "worker-limit",
                EncodeRequest {
                    worker_limit: 2,
                    ..EncodeRequest::frozen(1, 1, 50)
                },
            ),
            (
                "unsupported-metadata-policy",
                EncodeRequest {
                    metadata_policy: MetadataPolicy::Preserve,
                    ..EncodeRequest::frozen(1, 1, 50)
                },
            ),
        ];
        for (expected, options) in mutations {
            let frame = encode_frame(options, &[1, 2, 3, 4]);
            let RequestOutcome::Rejected(rejection) =
                read_request(&mut Cursor::new(frame)).unwrap()
            else {
                panic!("invalid options were accepted");
            };
            assert_eq!(rejection.error_code, expected);
            assert_eq!(rejection.stage, Stage::EncodeOptions);
            assert_eq!(rejection.native_progress, NativeProgress::NotStarted);
        }
    }

    #[test]
    fn malformed_headers_and_noncanonical_metadata_fail_closed() {
        let base = decode_frame(b"x");
        for (offset, replacement) in [(0, b'X'), (11, 1), (14, 1)] {
            let mut frame = base.clone();
            frame[offset] = replacement;
            assert!(read_request(&mut Cursor::new(frame)).is_err());
        }
        let mut version = base.clone();
        version[8..10].copy_from_slice(&2_u16.to_be_bytes());
        assert!(matches!(
            read_request(&mut Cursor::new(version)),
            Err(ProtocolError::UnsupportedVersion(2))
        ));
        let mut operation = base.clone();
        operation[10] = 9;
        assert!(matches!(
            read_request(&mut Cursor::new(operation)),
            Err(ProtocolError::UnsupportedOperation(9))
        ));

        let mut noncanonical = encode_frame(EncodeRequest::frozen(1, 1, 50), &[0; 4]);
        noncanonical[REQUEST_HEADER_BYTES + 20] = 7;
        assert!(matches!(
            read_request(&mut Cursor::new(noncanonical)),
            Err(ProtocolError::NonCanonicalEnum("chroma", 7))
        ));
    }

    #[test]
    fn truncated_oversized_and_length_mismatch_frames_fail_before_allocation() {
        for length in 0..REQUEST_HEADER_BYTES {
            let input = vec![0; length];
            assert!(matches!(
                read_request(&mut Cursor::new(input)),
                Err(ProtocolError::Io(_))
            ));
        }
        let mut oversized = decode_frame(b"x");
        oversized[16..24].copy_from_slice(&(MAX_DECODE_INPUT_BYTES + 1).to_be_bytes());
        assert!(matches!(
            read_request(&mut Cursor::new(oversized)),
            Err(ProtocolError::PayloadLength { .. })
        ));
        let mismatch = encode_frame(EncodeRequest::frozen(2, 2, 50), &[0; 4]);
        assert!(matches!(
            read_request(&mut Cursor::new(mismatch)),
            Err(ProtocolError::PayloadLengthContract {
                expected: 16,
                actual: 4
            })
        ));

        let invalid_options = EncodeRequest::frozen(1, 1, 0);
        assert!(matches!(
            write_encode_attempt(&mut Vec::new(), invalid_options, &[]),
            Err(ProtocolError::PayloadLength {
                operation: Operation::Encode,
                actual: 0
            })
        ));
        let mut truncated_rejection = encode_frame(invalid_options, &[1, 2, 3, 4]);
        truncated_rejection.pop();
        assert!(matches!(
            read_request(&mut Cursor::new(truncated_rejection)),
            Err(ProtocolError::Io(_))
        ));
        let mut trailing_rejection = encode_frame(invalid_options, &[1, 2, 3, 4]);
        trailing_rejection.push(0);
        assert!(matches!(
            read_request(&mut Cursor::new(trailing_rejection)),
            Err(ProtocolError::TrailingData)
        ));
    }

    #[test]
    fn response_round_trips_and_binds_payload_hash() {
        let response = CaseResponse {
            status: ResponseStatus::Decoded,
            stage: Stage::Decode,
            native_progress: NativeProgress::Started,
            width: 1,
            height: 1,
            raw_width: 1,
            raw_height: 1,
            quality: -1,
            error_code: String::new(),
            message: String::new(),
            payload: vec![1, 2, 3, 4],
        };
        let mut frame = Vec::new();
        write_response(&mut frame, &response).unwrap();
        assert_eq!(read_response(&mut Cursor::new(&frame)).unwrap(), response);

        let last = frame.len() - 1;
        frame[last] ^= 1;
        assert!(matches!(
            read_response(&mut Cursor::new(frame)),
            Err(ProtocolError::ResponseInvariant(
                "response payload SHA-256 mismatch"
            ))
        ));
    }

    #[test]
    fn rejection_and_worker_error_are_payload_free_and_text_bounded() {
        let rejection = CandidateRejection::encode_options("worker-limit", "one worker required");
        for response in [
            CaseResponse::rejected(rejection),
            CaseResponse::worker_error("protocol-error", "invalid input frame"),
        ] {
            let mut frame = Vec::new();
            write_response(&mut frame, &response).unwrap();
            assert_eq!(read_response(&mut Cursor::new(frame)).unwrap(), response);
        }

        let mut invalid = CaseResponse::worker_error("Bad_Code", "invalid");
        assert!(matches!(
            write_response(&mut Vec::new(), &invalid),
            Err(ProtocolError::InvalidText("error code"))
        ));
        invalid = CaseResponse::worker_error("protocol-error", &"x".repeat(MAX_MESSAGE_BYTES + 1));
        assert!(matches!(
            write_response(&mut Vec::new(), &invalid),
            Err(ProtocolError::InvalidText("message"))
        ));
    }

    #[test]
    fn response_invariants_prevent_status_relabeling_and_trailing_frames() {
        let response = CaseResponse::worker_error("protocol-error", "bad frame");
        let mut frame = Vec::new();
        write_response(&mut frame, &response).unwrap();
        let mut relabeled = frame.clone();
        relabeled[10] = ResponseStatus::Rejected as u8;
        assert!(matches!(
            read_response(&mut Cursor::new(relabeled)),
            Err(ProtocolError::ResponseInvariant(_))
        ));
        frame.push(0);
        assert!(matches!(
            read_response(&mut Cursor::new(frame)),
            Err(ProtocolError::TrailingData)
        ));
    }

    #[test]
    fn impossible_response_header_is_rejected_before_payload_read() {
        let response = CaseResponse::worker_error("protocol-error", "bad frame");
        let mut frame = Vec::new();
        write_response(&mut frame, &response).unwrap();
        frame[10] = ResponseStatus::Decoded as u8;
        frame[11] = Stage::Decode as u8;
        frame[12] = NativeProgress::Started as u8;
        frame[16..20].copy_from_slice(&1_u32.to_be_bytes());
        frame[20..24].copy_from_slice(&1_u32.to_be_bytes());
        frame[24..28].copy_from_slice(&1_u32.to_be_bytes());
        frame[28..32].copy_from_slice(&1_u32.to_be_bytes());
        frame[36..44].copy_from_slice(&MAX_DECODE_OUTPUT_BYTES.to_be_bytes());
        assert!(matches!(
            read_response(&mut Cursor::new(&frame[..RESPONSE_HEADER_BYTES])),
            Err(ProtocolError::ResponseInvariant(
                "decoded response header is inconsistent"
            ))
        ));
    }

    #[test]
    fn candidate_rejection_progress_pairs_are_closed() {
        for (stage, native_progress) in [
            (Stage::EncodeOptions, NativeProgress::Started),
            (Stage::ContainerProbe, NativeProgress::Started),
            (Stage::Decode, NativeProgress::NotStarted),
            (Stage::Encode, NativeProgress::Unknown),
        ] {
            let response = CaseResponse {
                status: ResponseStatus::Rejected,
                stage,
                native_progress,
                width: 0,
                height: 0,
                raw_width: 0,
                raw_height: 0,
                quality: -1,
                error_code: "candidate-rejection".to_owned(),
                message: "rejected".to_owned(),
                payload: Vec::new(),
            };
            assert!(matches!(
                write_response(&mut Vec::new(), &response),
                Err(ProtocolError::ResponseInvariant(
                    "candidate rejection header is inconsistent"
                ))
            ));
        }

        for rejection in [
            CandidateRejection::container_probe("container-rejected", "bad container"),
            CandidateRejection::decode_started("decode-rejected", "decode failed"),
            CandidateRejection::encode_started("encode-rejected", "encode failed"),
        ] {
            write_response(&mut Vec::new(), &CaseResponse::rejected(rejection)).unwrap();
        }
    }

    #[test]
    fn response_dimensions_stay_inside_the_qualified_slice() {
        let oversized_encode = CaseResponse {
            status: ResponseStatus::Encoded,
            stage: Stage::Encode,
            native_progress: NativeProgress::Started,
            width: MAX_DIMENSION + 1,
            height: 1,
            raw_width: 0,
            raw_height: 0,
            quality: 50,
            error_code: String::new(),
            message: String::new(),
            payload: vec![1],
        };
        assert!(write_response(&mut Vec::new(), &oversized_encode).is_err());

        let invalid_relation = CaseResponse {
            status: ResponseStatus::Decoded,
            stage: Stage::Decode,
            native_progress: NativeProgress::Started,
            width: 2,
            height: 1,
            raw_width: 3,
            raw_height: 1,
            quality: -1,
            error_code: String::new(),
            message: String::new(),
            payload: vec![0; 8],
        };
        assert!(matches!(
            write_response(&mut Vec::new(), &invalid_relation),
            Err(ProtocolError::ResponseInvariant(
                "decoded final dimensions are neither raw dimensions nor their orientation swap"
            ))
        ));

        let swapped = CaseResponse {
            raw_width: 1,
            raw_height: 2,
            ..CaseResponse {
                status: ResponseStatus::Decoded,
                stage: Stage::Decode,
                native_progress: NativeProgress::Started,
                width: 2,
                height: 1,
                raw_width: 0,
                raw_height: 0,
                quality: -1,
                error_code: String::new(),
                message: String::new(),
                payload: vec![0; 8],
            }
        };
        write_response(&mut Vec::new(), &swapped).unwrap();
    }
}
