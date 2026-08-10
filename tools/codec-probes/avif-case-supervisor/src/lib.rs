//! Qualification-only, fresh-process supervisor for the AVIF single-case worker.
//!
//! The default build exposes only argument-independent domain types. The explicit
//! `native-supervisor` feature builds a Linux x64 executable which always starts
//! its own exact binary in worker mode; callers cannot nominate an arbitrary
//! executable, image path, or sandbox helper.

#![deny(unsafe_op_in_unsafe_fn)]

use bg_avif_case_worker::{EncodeRequest, ProtocolError};
use std::fmt;
use std::io;
use std::time::Duration;

pub const MAX_TIMEOUT_MILLISECONDS: u64 = 3_600_000;
pub const MAX_ADDRESS_SPACE_BYTES: u64 = 34_359_738_368;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct ProcessLimits {
    pub timeout: Duration,
    pub address_space_bytes: u64,
}

impl ProcessLimits {
    pub fn new(
        timeout_milliseconds: u64,
        address_space_bytes: u64,
    ) -> Result<Self, SupervisorError> {
        if !(1..=MAX_TIMEOUT_MILLISECONDS).contains(&timeout_milliseconds) {
            return Err(SupervisorError::Arguments(
                "timeout milliseconds must be 1 through 3600000".to_owned(),
            ));
        }
        if !(1..=MAX_ADDRESS_SPACE_BYTES).contains(&address_space_bytes) {
            return Err(SupervisorError::Arguments(
                "address-space bytes must be 1 through 34359738368".to_owned(),
            ));
        }
        Ok(Self {
            timeout: Duration::from_millis(timeout_milliseconds),
            address_space_bytes,
        })
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Invocation {
    Decode {
        input_length: u64,
    },
    Encode {
        input_length: u64,
        options: EncodeRequest,
    },
}

impl Invocation {
    pub fn decode(input_length: u64) -> Result<Self, SupervisorError> {
        if input_length == 0 || input_length > bg_avif_case_worker::MAX_DECODE_INPUT_BYTES {
            return Err(SupervisorError::Arguments(
                "decode input length is outside the bounded worker contract".to_owned(),
            ));
        }
        Ok(Self::Decode { input_length })
    }

    pub fn encode(input_length: u64, options: EncodeRequest) -> Result<Self, SupervisorError> {
        if input_length == 0 || input_length > bg_avif_case_worker::MAX_ENCODE_INPUT_BYTES {
            return Err(SupervisorError::Arguments(
                "encode input length is outside the bounded worker contract".to_owned(),
            ));
        }
        Ok(Self::Encode {
            input_length,
            options,
        })
    }

    #[must_use]
    pub const fn input_length(self) -> u64 {
        match self {
            Self::Decode { input_length } | Self::Encode { input_length, .. } => input_length,
        }
    }
}

#[derive(Debug)]
pub enum SupervisorError {
    Arguments(String),
    Input(ProtocolError),
    Spawn(io::Error),
    Wait(io::Error),
    WorkerExited { code: Option<i32> },
    WorkerOutput(ProtocolError),
    TimedOut,
    WorkerThreadPanicked,
    Sandbox(String),
    Output(ProtocolError),
}

impl fmt::Display for SupervisorError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Arguments(message) => {
                write!(formatter, "invalid supervisor arguments: {message}")
            }
            Self::Input(error) => write!(formatter, "invalid supervisor input: {error}"),
            Self::Spawn(error) => {
                write!(formatter, "cannot start isolated candidate worker: {error}")
            }
            Self::Wait(error) => write!(
                formatter,
                "cannot wait for isolated candidate worker: {error}"
            ),
            Self::WorkerExited { code } => write!(
                formatter,
                "candidate worker exited without a valid response: {code:?}"
            ),
            Self::WorkerOutput(error) => write!(
                formatter,
                "candidate worker emitted an invalid response: {error}"
            ),
            Self::TimedOut => write!(
                formatter,
                "candidate worker exceeded its descriptor-bound timeout"
            ),
            Self::WorkerThreadPanicked => write!(formatter, "candidate response reader panicked"),
            Self::Sandbox(message) => {
                write!(formatter, "candidate worker sandbox failed: {message}")
            }
            Self::Output(error) => write!(
                formatter,
                "cannot write validated candidate response: {error}"
            ),
        }
    }
}

impl std::error::Error for SupervisorError {}

#[cfg(feature = "native-supervisor")]
pub mod linux;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn limits_and_invocations_are_bounded_before_a_worker_starts() {
        assert!(ProcessLimits::new(1, 1).is_ok());
        assert!(ProcessLimits::new(0, 1).is_err());
        assert!(ProcessLimits::new(MAX_TIMEOUT_MILLISECONDS + 1, 1).is_err());
        assert!(ProcessLimits::new(1, 0).is_err());
        assert!(ProcessLimits::new(1, MAX_ADDRESS_SPACE_BYTES + 1).is_err());
        assert!(Invocation::decode(1).is_ok());
        assert!(Invocation::decode(0).is_err());
        assert!(Invocation::encode(4, EncodeRequest::frozen(1, 1, 50)).is_ok());
        assert!(Invocation::encode(0, EncodeRequest::frozen(1, 1, 50)).is_err());
    }

    #[test]
    fn public_encode_terms_are_the_worker_terms_not_a_second_contract() {
        let request = EncodeRequest {
            width: 2,
            height: 3,
            color_quality: 100,
            alpha_quality: 100,
            bit_depth: 8,
            chroma: bg_avif_case_worker::Chroma::Yuv444,
            range: bg_avif_case_worker::PixelRange::Full,
            alpha_mode: bg_avif_case_worker::AlphaMode::StraightUnassociatedDirty,
            speed: 10,
            worker_limit: 1,
            metadata_policy: bg_avif_case_worker::MetadataPolicy::Strip,
        };
        assert_eq!(Invocation::encode(24, request).unwrap().input_length(), 24);
    }
}
