#![cfg(feature = "native-worker")]

use bg_avif_case_worker::{
    EncodeRequest, NativeProgress, ResponseStatus, Stage, read_response, write_describe_request,
    write_encode_attempt,
};
use std::io::{Cursor, Write};
use std::process::{Command, Stdio};

fn run_worker(input: Vec<u8>) -> std::process::Output {
    let mut child = Command::new(env!("CARGO_BIN_EXE_bg-avif-case-worker"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("start qualification case worker");
    let mut stdin = child.stdin.take().expect("worker stdin");
    stdin.write_all(&input).expect("write one request frame");
    drop(stdin);
    child.wait_with_output().expect("wait for worker EOF")
}

#[test]
fn process_emits_one_clean_rejection_after_eof_without_stderr() {
    let options = EncodeRequest {
        worker_limit: 2,
        ..EncodeRequest::frozen(1, 1, 50)
    };
    let mut input = Vec::new();
    write_encode_attempt(&mut input, options, &[0, 0, 0, 0]).expect("write candidate request");

    let output = run_worker(input);
    assert!(output.status.success());
    assert!(output.stderr.is_empty());
    let response = read_response(&mut Cursor::new(output.stdout)).expect("one response frame");
    assert_eq!(response.status, ResponseStatus::Rejected);
    assert_eq!(response.stage, Stage::EncodeOptions);
    assert_eq!(response.native_progress, NativeProgress::NotStarted);
}

#[test]
fn process_converts_protocol_failure_to_one_worker_error_without_stderr() {
    let output = run_worker(Vec::new());
    assert!(output.status.success());
    assert!(output.stderr.is_empty());
    let response = read_response(&mut Cursor::new(output.stdout)).expect("one response frame");
    assert_eq!(response.status, ResponseStatus::WorkerError);
    assert_eq!(response.stage, Stage::Worker);
    assert_eq!(response.native_progress, NativeProgress::Unknown);
    assert_eq!(response.error_code, "protocol-error");
}

#[test]
fn process_description_is_path_free_and_keeps_stderr_empty() {
    let mut input = Vec::new();
    write_describe_request(&mut input).expect("write description request");
    let output = run_worker(input);
    assert!(output.status.success());
    assert!(output.stderr.is_empty());
    let response = read_response(&mut Cursor::new(output.stdout)).expect("one response frame");
    assert_eq!(response.status, ResponseStatus::Described);
    assert_eq!(response.stage, Stage::Worker);
    assert_eq!(response.native_progress, NativeProgress::NotStarted);
    assert!(response.message.contains("qualification-only=true"));
    assert!(!response.message.contains('/'));
}
