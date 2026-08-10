//! Native qualification dispatcher for one already-framed AVIF case.
//!
//! This module is compiled only behind the explicit `native-worker` feature. It
//! does not open paths, spawn processes, write evidence, or set resource policy.

use crate::{
    CandidateRejection, CaseRequest, CaseResponse, NativeProgress, ProtocolError, RequestOutcome,
    ResponseStatus, Stage, ValidatedEncodeRequest, read_request, write_response,
};
use avif_libavif::{
    AOM_VERSION as DECODER_AOM_VERSION, DAV1D_VERSION, DecodeError, DecodePhase, LIBAVIF_VERSION,
    decode_with_phase, native_identity as decoder_native_identity,
};
use avif_libavif_aom::{
    EncodeError, EncodeOptions, encode_rgba8, native_identity as encoder_native_identity,
};
use std::io::{Read, Write};

/// Reads exactly one request frame, dispatches it locally, and writes one response
/// frame. A malformed request becomes a worker error, never a typed candidate
/// rejection.
pub fn run_once(reader: &mut impl Read, writer: &mut impl Write) -> Result<(), ProtocolError> {
    let response = match read_request(reader) {
        Ok(outcome) => dispatch(outcome),
        Err(error) => CaseResponse::worker_error("protocol-error", &bounded_message(&error)),
    };
    write_response(writer, &response)?;
    writer.flush()?;
    Ok(())
}

fn dispatch(outcome: RequestOutcome) -> CaseResponse {
    match outcome {
        RequestOutcome::Ready(CaseRequest::Decode { avif }) => decode_response(&avif),
        RequestOutcome::Ready(CaseRequest::Encode { options, rgba }) => {
            encode_response(options, &rgba)
        }
        RequestOutcome::Ready(CaseRequest::Describe) => runtime_description_response(),
        RequestOutcome::Rejected(rejection) => CaseResponse::rejected(rejection),
    }
}

fn runtime_description_response() -> CaseResponse {
    match runtime_description() {
        Ok(description) => CaseResponse::description(&description),
        Err(error) => CaseResponse::worker_error("runtime-description-invariant", &error),
    }
}

fn runtime_description() -> Result<String, String> {
    let decoder = decoder_native_identity();
    let encoder = encoder_native_identity();
    let expected_codecs = format!("dav1d [dec]:{DAV1D_VERSION}, aom [enc]:v{DECODER_AOM_VERSION}");
    if decoder.profile != "combined-candidate-v1"
        || decoder.libavif_version != LIBAVIF_VERSION
        || decoder.codec_versions != expected_codecs
        || decoder.aom_archive_sha256.is_none()
        || encoder.libavif_version != LIBAVIF_VERSION
        || encoder.aom_direct_version != format!("v{DECODER_AOM_VERSION}")
        || encoder.codec_versions != expected_codecs
        || encoder.encoder_backend != "aom"
        || encoder.decoder_backend != "dav1d"
        || decoder.libavif_archive_sha256 != encoder.libavif_archive_sha256
        || decoder.dav1d_archive_sha256 != encoder.dav1d_archive_sha256
        || decoder.aom_archive_sha256 != Some(encoder.aom_archive_sha256)
    {
        return Err(
            "native runtime identity did not satisfy the combined candidate contract".to_owned(),
        );
    }
    Ok(format!(
        "protocol={}; target=x86_64-unknown-linux-gnu; qualification-only=true; independent=false; corpus-runner=false; promotion-evidence=false; decode-profile={}; libavif-version={}; codec-versions={}; libavif-sha256={}; dav1d-sha256={}; aom-sha256={}; decode-source-input-sha256={}",
        crate::PROTOCOL_ID,
        decoder.profile,
        decoder.libavif_version,
        decoder.codec_versions,
        decoder.libavif_archive_sha256,
        decoder.dav1d_archive_sha256,
        encoder.aom_archive_sha256,
        decoder.source_input_set_sha256,
    ))
}

fn decode_response(avif: &[u8]) -> CaseResponse {
    match decode_with_phase(avif) {
        Ok(decoded) => CaseResponse {
            status: ResponseStatus::Decoded,
            stage: Stage::Decode,
            native_progress: NativeProgress::Started,
            width: decoded.width,
            height: decoded.height,
            raw_width: decoded.facts.raw_width,
            raw_height: decoded.facts.raw_height,
            quality: -1,
            error_code: String::new(),
            message: String::new(),
            payload: decoded.rgba,
        },
        Err(error) => decode_error_response(error.phase(), error.into_error()),
    }
}

fn decode_error_response(phase: DecodePhase, error: DecodeError) -> CaseResponse {
    let message = bounded_message(&error);
    match (phase, error) {
        (
            DecodePhase::BeforeFullDecode,
            DecodeError::EmptyInput
            | DecodeError::EncodedLimit { .. }
            | DecodeError::Container(_)
            | DecodeError::SequenceHeader(_)
            | DecodeError::InvalidDimensions { .. }
            | DecodeError::DimensionLimit { .. }
            | DecodeError::PixelLimit { .. }
            | DecodeError::RustRgbaWorkingSetLimit { .. }
            | DecodeError::ImageCount(_)
            | DecodeError::Sequence
            | DecodeError::Progressive
            | DecodeError::GainMap
            | DecodeError::UnsupportedBitDepth(_)
            | DecodeError::UnsupportedPixelFormat
            | DecodeError::IccProfile(_)
            | DecodeError::ExifMetadata(_)
            | DecodeError::HdrMetadata
            | DecodeError::UnsupportedColor { .. }
            | DecodeError::PixelAspectRatio
            | DecodeError::CleanAperture
            | DecodeError::UnknownTransformFlags(_)
            | DecodeError::InvalidRotation(_)
            | DecodeError::InvalidMirror(_)
            | DecodeError::PremultipliedAlpha
            | DecodeError::InvalidExtent { .. }
            | DecodeError::Native {
                stage: "parse" | "inspect",
                ..
            },
        ) => CaseResponse::rejected(CandidateRejection::container_probe(
            "avif-container-rejected",
            &message,
        )),
        (
            DecodePhase::FullDecodeEntered,
            DecodeError::Native {
                stage: "decode" | "RGBA conversion",
                ..
            },
        ) => CaseResponse::rejected(CandidateRejection::decode_started(
            "avif-decode-rejected",
            &message,
        )),
        (_, DecodeError::NativeIdentity { .. }) => {
            CaseResponse::worker_error("native-identity-failed", &message)
        }
        (_, DecodeError::NativeCreate) => {
            CaseResponse::worker_error("native-create-failed", &message)
        }
        (_, DecodeError::AllocationFailed { .. }) => {
            CaseResponse::worker_error("allocation-failed", &message)
        }
        (_, DecodeError::ContainerNativeMismatch { .. })
        | (_, DecodeError::InvalidRgbaBuffer { .. })
        | (_, DecodeError::Native { .. })
        | (_, DecodeError::EmptyInput)
        | (_, DecodeError::EncodedLimit { .. })
        | (_, DecodeError::Container(_))
        | (_, DecodeError::SequenceHeader(_))
        | (_, DecodeError::InvalidDimensions { .. })
        | (_, DecodeError::DimensionLimit { .. })
        | (_, DecodeError::PixelLimit { .. })
        | (_, DecodeError::RustRgbaWorkingSetLimit { .. })
        | (_, DecodeError::ImageCount(_))
        | (_, DecodeError::Sequence)
        | (_, DecodeError::Progressive)
        | (_, DecodeError::GainMap)
        | (_, DecodeError::UnsupportedBitDepth(_))
        | (_, DecodeError::UnsupportedPixelFormat)
        | (_, DecodeError::IccProfile(_))
        | (_, DecodeError::ExifMetadata(_))
        | (_, DecodeError::HdrMetadata)
        | (_, DecodeError::UnsupportedColor { .. })
        | (_, DecodeError::PixelAspectRatio)
        | (_, DecodeError::CleanAperture)
        | (_, DecodeError::UnknownTransformFlags(_))
        | (_, DecodeError::InvalidRotation(_))
        | (_, DecodeError::InvalidMirror(_))
        | (_, DecodeError::PremultipliedAlpha)
        | (_, DecodeError::InvalidExtent { .. }) => {
            CaseResponse::worker_error("decode-phase-invariant", &message)
        }
    }
}

fn encode_response(options: ValidatedEncodeRequest, rgba: &[u8]) -> CaseResponse {
    let request = options.request();
    let encode_options = match EncodeOptions::new(request.color_quality) {
        Ok(options) => options,
        Err(error) => return encode_error_response(error),
    };
    match encode_rgba8(request.width, request.height, rgba, encode_options) {
        Ok(encoded) => CaseResponse {
            status: ResponseStatus::Encoded,
            stage: Stage::Encode,
            native_progress: NativeProgress::Started,
            width: request.width,
            height: request.height,
            raw_width: 0,
            raw_height: 0,
            quality: i32::from(encoded.facts.quality),
            error_code: String::new(),
            message: String::new(),
            payload: encoded.into_bytes(),
        },
        Err(error) => encode_error_response(error),
    }
}

fn encode_error_response(error: EncodeError) -> CaseResponse {
    let message = bounded_message(&error);
    match error {
        EncodeError::Native { .. } | EncodeError::OutputLimit { .. } => CaseResponse::rejected(
            CandidateRejection::encode_started("avif-encode-rejected", &message),
        ),
        EncodeError::NativeIdentity { .. } => {
            CaseResponse::worker_error("native-identity-failed", &message)
        }
        EncodeError::OutputAllocation { .. } | EncodeError::BufferAllocation { .. } => {
            CaseResponse::worker_error("allocation-failed", &message)
        }
        EncodeError::Quality(_)
        | EncodeError::InvalidDimensions { .. }
        | EncodeError::DimensionLimit { .. }
        | EncodeError::PixelLimit { .. }
        | EncodeError::AllocationLimit { .. }
        | EncodeError::RgbaLength { .. }
        | EncodeError::InvalidNativeOutput => {
            CaseResponse::worker_error("encode-contract-invariant", &message)
        }
    }
}

fn bounded_message(error: &impl std::fmt::Display) -> String {
    let mut output = String::new();
    for character in error.to_string().chars() {
        let normalized = if character.is_control() {
            ' '
        } else {
            character
        };
        if output.len() + normalized.len_utf8() > crate::MAX_MESSAGE_BYTES {
            break;
        }
        output.push(normalized);
    }
    if output.is_empty() {
        "unavailable worker diagnostic".to_owned()
    } else {
        output
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{
        EncodeRequest, MAX_MESSAGE_BYTES, read_response, write_describe_request,
        write_encode_attempt,
    };
    use std::io::Cursor;

    #[test]
    fn malformed_request_becomes_a_worker_error_not_a_candidate_rejection() {
        let mut output = Vec::new();
        run_once(&mut Cursor::new(Vec::<u8>::new()), &mut output).expect("write worker error");
        let response = read_response(&mut Cursor::new(output)).expect("read worker error");
        assert_eq!(response.status, ResponseStatus::WorkerError);
        assert_eq!(response.stage, Stage::Worker);
        assert_eq!(response.native_progress, NativeProgress::Unknown);
        assert_eq!(response.error_code, "protocol-error");
    }

    #[test]
    fn unsupported_encode_options_reject_without_native_work() {
        let options = EncodeRequest {
            worker_limit: 2,
            ..EncodeRequest::frozen(1, 1, 50)
        };
        let mut input = Vec::new();
        write_encode_attempt(&mut input, options, &[0, 0, 0, 0]).expect("write attempt");
        let mut output = Vec::new();
        run_once(&mut Cursor::new(input), &mut output).expect("write rejection");
        let response = read_response(&mut Cursor::new(output)).expect("read rejection");
        assert_eq!(response.status, ResponseStatus::Rejected);
        assert_eq!(response.stage, Stage::EncodeOptions);
        assert_eq!(response.native_progress, NativeProgress::NotStarted);
        assert_eq!(response.error_code, "worker-limit");
    }

    #[test]
    fn decode_mapping_never_guesses_a_phase() {
        let preflight =
            decode_error_response(DecodePhase::BeforeFullDecode, DecodeError::EmptyInput);
        assert_eq!(preflight.status, ResponseStatus::Rejected);
        assert_eq!(preflight.stage, Stage::ContainerProbe);
        assert_eq!(preflight.native_progress, NativeProgress::NotStarted);

        let inconsistent =
            decode_error_response(DecodePhase::FullDecodeEntered, DecodeError::EmptyInput);
        assert_eq!(inconsistent.status, ResponseStatus::WorkerError);
        assert_eq!(inconsistent.native_progress, NativeProgress::Unknown);
    }

    #[test]
    fn worker_messages_are_control_free_and_bounded() {
        let message = bounded_message(&format!("bad\n{}", "x".repeat(MAX_MESSAGE_BYTES + 10)));
        assert!(message.len() <= MAX_MESSAGE_BYTES);
        assert!(!message.chars().any(char::is_control));
    }

    #[test]
    fn native_dispatcher_encodes_then_decodes_a_bounded_alpha_fixture() {
        let source = vec![
            255, 0, 0, 0, 0, 255, 0, 85, 0, 0, 255, 170, 255, 255, 0, 255,
        ];
        let mut encode_input = Vec::new();
        write_encode_attempt(&mut encode_input, EncodeRequest::frozen(2, 2, 100), &source)
            .expect("write valid encode request");
        let mut encode_output = Vec::new();
        run_once(&mut Cursor::new(encode_input), &mut encode_output)
            .expect("dispatch native encode");
        let encoded = read_response(&mut Cursor::new(encode_output)).expect("read encode response");
        assert_eq!(encoded.status, ResponseStatus::Encoded);
        assert_eq!(encoded.stage, Stage::Encode);
        assert_eq!(encoded.native_progress, NativeProgress::Started);
        assert_eq!(encoded.quality, 100);

        let mut decode_input = Vec::new();
        crate::write_decode_request(&mut decode_input, &encoded.payload)
            .expect("write native output for decode");
        let mut decode_output = Vec::new();
        run_once(&mut Cursor::new(decode_input), &mut decode_output)
            .expect("dispatch native decode");
        let decoded = read_response(&mut Cursor::new(decode_output)).expect("read decode response");
        assert_eq!(decoded.status, ResponseStatus::Decoded);
        assert_eq!(decoded.stage, Stage::Decode);
        assert_eq!(decoded.native_progress, NativeProgress::Started);
        assert_eq!((decoded.width, decoded.height), (2, 2));
        assert_eq!((decoded.raw_width, decoded.raw_height), (2, 2));
        assert_eq!(
            decoded
                .payload
                .chunks_exact(4)
                .map(|pixel| pixel[3])
                .collect::<Vec<_>>(),
            source
                .chunks_exact(4)
                .map(|pixel| pixel[3])
                .collect::<Vec<_>>(),
            "the qualified encoder/decoder path must retain exact alpha"
        );
    }

    #[test]
    fn runtime_description_is_path_free_and_discloses_qualification_limits() {
        let mut input = Vec::new();
        write_describe_request(&mut input).expect("write runtime description request");
        let mut output = Vec::new();
        run_once(&mut Cursor::new(input), &mut output).expect("dispatch runtime description");
        let response = read_response(&mut Cursor::new(output)).expect("read runtime description");
        assert_eq!(response.status, ResponseStatus::Described);
        assert_eq!(response.stage, Stage::Worker);
        assert_eq!(response.native_progress, NativeProgress::NotStarted);
        assert!(response.payload.is_empty());
        assert!(response.error_code.is_empty());
        assert!(response.message.contains("qualification-only=true"));
        assert!(response.message.contains("independent=false"));
        assert!(response.message.contains("corpus-runner=false"));
        assert!(response.message.contains("promotion-evidence=false"));
        assert!(!response.message.contains('/'));
    }
}
