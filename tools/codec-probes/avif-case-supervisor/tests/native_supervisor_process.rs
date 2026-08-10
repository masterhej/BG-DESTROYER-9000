#![cfg(feature = "native-supervisor")]

use bg_avif_case_worker::{NativeProgress, ResponseStatus, Stage, read_response};
use std::io::{Cursor, Write};
use std::process::{Command, Stdio};

fn run_supervisor(input: &[u8]) -> std::process::Output {
    let mut child = Command::new(env!("CARGO_BIN_EXE_bg-avif-case-supervisor"))
        .args([
            "--encode",
            "--input-length",
            "4",
            "--timeout-ms",
            "30000",
            "--address-space-limit",
            "536870912",
            "--width",
            "1",
            "--height",
            "1",
            "--color-quality",
            "0",
            "--alpha-quality",
            "100",
            "--bit-depth",
            "8",
            "--chroma",
            "yuv444",
            "--range",
            "full",
            "--alpha-mode",
            "straight-unassociated-dirty",
            "--speed",
            "10",
            "--worker-limit",
            "1",
            "--metadata-policy",
            "strip",
        ])
        .env(
            "BG_DESTROYER_SUPERVISOR_TEST_AMBIENT",
            "must-not-reach-worker",
        )
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("start supervisor");
    let mut stdin = child.stdin.take().expect("supervisor stdin");
    stdin.write_all(input).expect("write exact fixture bytes");
    drop(stdin);
    child.wait_with_output().expect("wait for supervisor")
}

#[test]
fn fresh_empty_environment_network_namespaced_worker_returns_a_typed_rejection() {
    let output = run_supervisor(&[1, 2, 3, 4]);
    assert!(output.status.success());
    assert!(output.stderr.is_empty());
    let response = read_response(&mut Cursor::new(output.stdout)).expect("validated response");
    assert_eq!(response.status, ResponseStatus::Rejected);
    assert_eq!(response.stage, Stage::EncodeOptions);
    assert_eq!(response.native_progress, NativeProgress::NotStarted);
    assert_eq!(response.error_code, "quality-out-of-range");
}

#[test]
fn trailing_fixture_bytes_are_a_supervisor_failure_not_a_candidate_rejection() {
    let output = run_supervisor(&[1, 2, 3, 4, 5]);
    assert!(!output.status.success());
    assert!(output.stdout.is_empty());
    assert!(String::from_utf8_lossy(&output.stderr).contains("invalid supervisor input"));
}
