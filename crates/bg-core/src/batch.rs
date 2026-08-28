//! Batch concurrency contracts shared by the desktop shell and benchmark tooling.

use serde::{Deserialize, Serialize};

/// User-facing batch throughput mode. Performance never raises inference
/// concurrency above the benchmarked policy cap.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum BatchPerformanceMode {
    Standard,
    Performance,
}

impl BatchPerformanceMode {
    pub fn parse(value: &str) -> Result<Self, String> {
        match value {
            "standard" => Ok(Self::Standard),
            "performance" => Ok(Self::Performance),
            _ => Err("batch performance mode must be standard or performance".to_owned()),
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Standard => "standard",
            Self::Performance => "performance",
        }
    }
}

/// Whether a pipeline may overlap decode/encode work across items.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum BatchParallelismClass {
    ConversionOnly,
    IoBoundRemoval,
    InferenceBound,
}

/// Benchmark-derived caps. No hardware identifier is stored here.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct BatchConcurrencyPolicy {
    #[serde(default)]
    pub schema_version: u8,
    #[serde(default)]
    pub policy_id: String,
    pub io_concurrency: usize,
    pub inference_concurrency: usize,
    /// When false, AI batches stay sequential even in Performance mode.
    pub inference_bound_parallelism: bool,
}

impl BatchConcurrencyPolicy {
    pub const DEFAULT_POLICY_ID: &'static str = "bgd-batch-concurrency-v1";

    pub fn standard() -> Self {
        Self {
            schema_version: 1,
            policy_id: Self::DEFAULT_POLICY_ID.to_owned(),
            io_concurrency: 1,
            inference_concurrency: 1,
            inference_bound_parallelism: false,
        }
    }

    pub fn validate(&self) -> Result<(), String> {
        if self.schema_version != 1 {
            return Err("batch concurrency policy version is unsupported".to_owned());
        }
        if self.policy_id.is_empty() {
            return Err("batch concurrency policy id is required".to_owned());
        }
        if self.io_concurrency == 0 || self.io_concurrency > 4 {
            return Err("batch IO concurrency must be between 1 and 4".to_owned());
        }
        if self.inference_concurrency == 0 || self.inference_concurrency > 1 {
            return Err("batch inference concurrency must be 1".to_owned());
        }
        Ok(())
    }

    pub fn effective_io_concurrency(
        self,
        mode: BatchPerformanceMode,
        class: BatchParallelismClass,
    ) -> usize {
        match mode {
            BatchPerformanceMode::Standard => 1,
            BatchPerformanceMode::Performance => match class {
                BatchParallelismClass::ConversionOnly | BatchParallelismClass::IoBoundRemoval => {
                    self.io_concurrency
                }
                BatchParallelismClass::InferenceBound => {
                    if self.inference_bound_parallelism {
                        self.io_concurrency
                    } else {
                        1
                    }
                }
            },
        }
    }
}
