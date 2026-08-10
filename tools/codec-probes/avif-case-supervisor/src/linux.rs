//! Linux-only worker process control.
//!
//! The small unsafe boundary below is limited to kernel APIs with no caller-owned
//! pointers. Every public entry point validates its scalar arguments before this
//! module starts a process.

use crate::{Invocation, ProcessLimits, SupervisorError};
use bg_avif_case_worker::{
    CaseResponse, ProtocolError, native_worker, read_response, write_decode_request_from_reader,
    write_encode_attempt_from_reader, write_response,
};
use std::env;
use std::fs;
use std::io::{self, Read, Write};
use std::process::{Child, Command, ExitStatus, Stdio};
use std::thread;
use std::time::{Duration, Instant};

const WORKER_MODE: &str = "--worker";
const ADDRESS_SPACE_FLAG: &str = "--address-space-limit";
const POLL_INTERVAL: Duration = Duration::from_millis(5);

/// Runs one descriptor-derived invocation through one fresh, self-executed worker.
///
/// `input` must have exactly the declared payload bytes followed by EOF. The
/// supervisor maps the request through the shared case-worker writers, verifies the
/// complete response frame, and only then writes it to `output`.
pub fn supervise(
    invocation: Invocation,
    limits: ProcessLimits,
    input: &mut impl Read,
    output: &mut impl Write,
) -> Result<(), SupervisorError> {
    let mut child = start_worker(limits)?;
    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| SupervisorError::Sandbox("worker stdout was not captured".to_owned()))?;
    let reader = thread::spawn(move || read_response(&mut io::BufReader::new(stdout)));
    let write_result = {
        let stdin = child
            .stdin
            .as_mut()
            .ok_or_else(|| SupervisorError::Sandbox("worker stdin was not captured".to_owned()))?;
        match invocation {
            Invocation::Decode { input_length } => {
                write_decode_request_from_reader(stdin, input, input_length)
            }
            Invocation::Encode {
                input_length,
                options,
            } => write_encode_attempt_from_reader(stdin, options, input, input_length),
        }
    };
    drop(child.stdin.take());
    if let Err(error) = write_result {
        terminate(&mut child)?;
        let _ = reader.join();
        return Err(SupervisorError::Input(error));
    }

    let response = wait_for_response(&mut child, reader, limits.timeout)?;
    write_response(output, &response).map_err(SupervisorError::Output)?;
    output.flush().map_err(SupervisorError::Spawn)
}

/// Runs the internal candidate-worker mode after installing the Linux boundary.
pub fn run_worker(address_space_bytes: u64) -> Result<(), SupervisorError> {
    install_worker_sandbox(address_space_bytes)?;
    let stdin = io::stdin();
    let stdout = io::stdout();
    native_worker::run_once(&mut stdin.lock(), &mut stdout.lock()).map_err(SupervisorError::Output)
}

/// Parses only the fixed supervisor command surface. It intentionally has no
/// filename, executable, sandbox-helper, environment, or working-directory flag.
pub fn parse_args(args: &[String]) -> Result<ParsedCommand, SupervisorError> {
    match args.first().map(String::as_str) {
        Some(WORKER_MODE) => parse_worker_args(args),
        Some("--decode") => parse_decode_args(args),
        Some("--encode") => parse_encode_args(args),
        _ => Err(SupervisorError::Arguments(
            "expected --worker, --decode, or --encode".to_owned(),
        )),
    }
}

pub enum ParsedCommand {
    Worker {
        address_space_bytes: u64,
    },
    Supervise {
        invocation: Invocation,
        limits: ProcessLimits,
    },
}

fn parse_worker_args(args: &[String]) -> Result<ParsedCommand, SupervisorError> {
    if args.len() != 3 || args[1] != ADDRESS_SPACE_FLAG {
        return Err(SupervisorError::Arguments(
            "worker mode requires only --address-space-limit <bytes>".to_owned(),
        ));
    }
    let address_space_bytes = parse_u64(&args[2], "address-space-limit")?;
    ProcessLimits::new(1, address_space_bytes)?;
    Ok(ParsedCommand::Worker {
        address_space_bytes,
    })
}

fn parse_decode_args(args: &[String]) -> Result<ParsedCommand, SupervisorError> {
    let values = exact_values(
        args,
        &[
            "--decode",
            "--input-length",
            "--timeout-ms",
            ADDRESS_SPACE_FLAG,
        ],
    )?;
    let invocation = Invocation::decode(parse_u64(&values[0], "input-length")?)?;
    let limits = ProcessLimits::new(
        parse_u64(&values[1], "timeout-ms")?,
        parse_u64(&values[2], "address-space-limit")?,
    )?;
    Ok(ParsedCommand::Supervise { invocation, limits })
}

fn parse_encode_args(args: &[String]) -> Result<ParsedCommand, SupervisorError> {
    let values = exact_values(
        args,
        &[
            "--encode",
            "--input-length",
            "--timeout-ms",
            ADDRESS_SPACE_FLAG,
            "--width",
            "--height",
            "--color-quality",
            "--alpha-quality",
            "--bit-depth",
            "--chroma",
            "--range",
            "--alpha-mode",
            "--speed",
            "--worker-limit",
            "--metadata-policy",
        ],
    )?;
    let input_length = parse_u64(&values[0], "input-length")?;
    let limits = ProcessLimits::new(
        parse_u64(&values[1], "timeout-ms")?,
        parse_u64(&values[2], "address-space-limit")?,
    )?;
    let options = bg_avif_case_worker::EncodeRequest {
        width: parse_u32(&values[3], "width")?,
        height: parse_u32(&values[4], "height")?,
        color_quality: parse_i32(&values[5], "color-quality")?,
        alpha_quality: parse_i32(&values[6], "alpha-quality")?,
        bit_depth: parse_i32(&values[7], "bit-depth")?,
        chroma: parse_chroma(&values[8])?,
        range: parse_range(&values[9])?,
        alpha_mode: parse_alpha_mode(&values[10])?,
        speed: parse_i32(&values[11], "speed")?,
        worker_limit: parse_i32(&values[12], "worker-limit")?,
        metadata_policy: parse_metadata_policy(&values[13])?,
    };
    Ok(ParsedCommand::Supervise {
        invocation: Invocation::encode(input_length, options)?,
        limits,
    })
}

fn exact_values(args: &[String], expected: &[&str]) -> Result<Vec<String>, SupervisorError> {
    if args.len() != expected.len() * 2 - 1 {
        return Err(SupervisorError::Arguments(
            "supervisor arguments have an unexpected count".to_owned(),
        ));
    }
    let mut values = Vec::with_capacity(expected.len().saturating_sub(1));
    for (index, flag) in expected.iter().enumerate() {
        let offset = if index == 0 { 0 } else { index * 2 - 1 };
        if args[offset] != *flag {
            return Err(SupervisorError::Arguments(format!(
                "expected canonical argument {flag:?} at position {offset}"
            )));
        }
        if index != 0 {
            values.push(args[offset + 1].clone());
        }
    }
    Ok(values)
}

fn parse_u64(value: &str, label: &str) -> Result<u64, SupervisorError> {
    value.parse::<u64>().map_err(|_| {
        SupervisorError::Arguments(format!("{label} must be an unsigned decimal integer"))
    })
}

fn parse_u32(value: &str, label: &str) -> Result<u32, SupervisorError> {
    value.parse::<u32>().map_err(|_| {
        SupervisorError::Arguments(format!(
            "{label} must be an unsigned 32-bit decimal integer"
        ))
    })
}

fn parse_i32(value: &str, label: &str) -> Result<i32, SupervisorError> {
    value.parse::<i32>().map_err(|_| {
        SupervisorError::Arguments(format!("{label} must be a signed 32-bit decimal integer"))
    })
}

fn parse_chroma(value: &str) -> Result<bg_avif_case_worker::Chroma, SupervisorError> {
    match value {
        "monochrome" => Ok(bg_avif_case_worker::Chroma::Monochrome),
        "yuv420" => Ok(bg_avif_case_worker::Chroma::Yuv420),
        "yuv422" => Ok(bg_avif_case_worker::Chroma::Yuv422),
        "yuv444" => Ok(bg_avif_case_worker::Chroma::Yuv444),
        "unsupported" => Ok(bg_avif_case_worker::Chroma::Unsupported),
        _ => Err(SupervisorError::Arguments(
            "unsupported chroma term".to_owned(),
        )),
    }
}

fn parse_range(value: &str) -> Result<bg_avif_case_worker::PixelRange, SupervisorError> {
    match value {
        "full" => Ok(bg_avif_case_worker::PixelRange::Full),
        "limited" => Ok(bg_avif_case_worker::PixelRange::Limited),
        "unsupported" => Ok(bg_avif_case_worker::PixelRange::Unsupported),
        _ => Err(SupervisorError::Arguments(
            "unsupported range term".to_owned(),
        )),
    }
}

fn parse_alpha_mode(value: &str) -> Result<bg_avif_case_worker::AlphaMode, SupervisorError> {
    match value {
        "straight-unassociated-dirty" => {
            Ok(bg_avif_case_worker::AlphaMode::StraightUnassociatedDirty)
        }
        "premultiplied" => Ok(bg_avif_case_worker::AlphaMode::Premultiplied),
        "unsupported" => Ok(bg_avif_case_worker::AlphaMode::Unsupported),
        _ => Err(SupervisorError::Arguments(
            "unsupported alpha-mode term".to_owned(),
        )),
    }
}

fn parse_metadata_policy(
    value: &str,
) -> Result<bg_avif_case_worker::MetadataPolicy, SupervisorError> {
    match value {
        "strip" => Ok(bg_avif_case_worker::MetadataPolicy::Strip),
        "preserve" => Ok(bg_avif_case_worker::MetadataPolicy::Preserve),
        "unsupported" => Ok(bg_avif_case_worker::MetadataPolicy::Unsupported),
        _ => Err(SupervisorError::Arguments(
            "unsupported metadata-policy term".to_owned(),
        )),
    }
}

fn start_worker(limits: ProcessLimits) -> Result<Child, SupervisorError> {
    Command::new("/proc/self/exe")
        .arg(WORKER_MODE)
        .arg(ADDRESS_SPACE_FLAG)
        .arg(limits.address_space_bytes.to_string())
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .env_clear()
        .current_dir("/")
        .spawn()
        .map_err(SupervisorError::Spawn)
}

fn wait_for_response(
    child: &mut Child,
    reader: thread::JoinHandle<Result<CaseResponse, ProtocolError>>,
    timeout: Duration,
) -> Result<CaseResponse, SupervisorError> {
    let started = Instant::now();
    loop {
        if let Some(status) = child.try_wait().map_err(SupervisorError::Wait)? {
            return finish_response(status, reader);
        }
        if started.elapsed() >= timeout {
            terminate(child)?;
            let _ = reader.join();
            return Err(SupervisorError::TimedOut);
        }
        thread::sleep(POLL_INTERVAL);
    }
}

fn finish_response(
    status: ExitStatus,
    reader: thread::JoinHandle<Result<CaseResponse, ProtocolError>>,
) -> Result<CaseResponse, SupervisorError> {
    if !status.success() {
        let _ = reader.join();
        return Err(SupervisorError::WorkerExited {
            code: status.code(),
        });
    }
    reader
        .join()
        .map_err(|_| SupervisorError::WorkerThreadPanicked)?
        .map_err(SupervisorError::WorkerOutput)
}

fn terminate(child: &mut Child) -> Result<(), SupervisorError> {
    match child.kill() {
        Ok(()) => {}
        Err(error) if error.kind() == io::ErrorKind::InvalidInput => {}
        Err(error) => return Err(SupervisorError::Wait(error)),
    }
    child.wait().map_err(SupervisorError::Wait)?;
    Ok(())
}

fn install_worker_sandbox(address_space_bytes: u64) -> Result<(), SupervisorError> {
    if env::vars_os().next().is_some() {
        return Err(SupervisorError::Sandbox(
            "worker process must start with an empty environment".to_owned(),
        ));
    }
    let parent_before = unsafe { libc::getppid() };
    if parent_before <= 1 {
        return Err(SupervisorError::Sandbox(
            "worker parent disappeared before sandbox installation".to_owned(),
        ));
    }
    let uid = unsafe { libc::getuid() };
    let gid = unsafe { libc::getgid() };
    let pdeath = unsafe {
        libc::prctl(
            libc::PR_SET_PDEATHSIG,
            libc::SIGKILL as libc::c_ulong,
            0,
            0,
            0,
        )
    };
    if pdeath != 0 || unsafe { libc::getppid() } != parent_before {
        return Err(last_os_error(
            "cannot bind worker lifetime to its supervisor",
        ));
    }
    let limit = libc::rlimit {
        rlim_cur: address_space_bytes,
        rlim_max: address_space_bytes,
    };
    if unsafe { libc::setrlimit(libc::RLIMIT_AS, &limit) } != 0 {
        return Err(last_os_error("cannot set candidate address-space limit"));
    }
    if unsafe { libc::unshare(libc::CLONE_NEWUSER | libc::CLONE_NEWNET) } != 0 {
        return Err(last_os_error(
            "cannot create a private user and network namespace",
        ));
    }
    let setgroups = "/proc/self/setgroups";
    if fs::metadata(setgroups).is_ok() {
        fs::write(setgroups, b"deny\n").map_err(|error| {
            SupervisorError::Sandbox(format!("cannot deny sandbox setgroups: {error}"))
        })?;
    }
    fs::write("/proc/self/uid_map", format!("0 {uid} 1\n"))
        .map_err(|error| SupervisorError::Sandbox(format!("cannot map sandbox uid: {error}")))?;
    fs::write("/proc/self/gid_map", format!("0 {gid} 1\n"))
        .map_err(|error| SupervisorError::Sandbox(format!("cannot map sandbox gid: {error}")))?;
    let no_new_privileges =
        unsafe { libc::prctl(libc::PR_SET_NO_NEW_PRIVS, 1 as libc::c_ulong, 0, 0, 0) };
    if no_new_privileges != 0 {
        return Err(last_os_error("cannot prevent worker privilege escalation"));
    }
    Ok(())
}

fn last_os_error(prefix: &str) -> SupervisorError {
    SupervisorError::Sandbox(format!("{prefix}: {}", io::Error::last_os_error()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parser_requires_one_canonical_non_path_command_shape() {
        let parsed = parse_args(&[
            "--decode".to_owned(),
            "--input-length".to_owned(),
            "4".to_owned(),
            "--timeout-ms".to_owned(),
            "10".to_owned(),
            "--address-space-limit".to_owned(),
            "536870912".to_owned(),
        ])
        .unwrap();
        assert!(matches!(parsed, ParsedCommand::Supervise { .. }));
        assert!(parse_args(&["--decode".to_owned(), "--input".to_owned()]).is_err());
        assert!(
            parse_args(&[
                "--worker".to_owned(),
                "--path".to_owned(),
                "/tmp/x".to_owned()
            ])
            .is_err()
        );
    }

    #[test]
    fn parser_preserves_intentionally_unsupported_encode_options() {
        let parsed = parse_args(&[
            "--encode".to_owned(),
            "--input-length".to_owned(),
            "4".to_owned(),
            "--timeout-ms".to_owned(),
            "10".to_owned(),
            "--address-space-limit".to_owned(),
            "536870912".to_owned(),
            "--width".to_owned(),
            "1".to_owned(),
            "--height".to_owned(),
            "1".to_owned(),
            "--color-quality".to_owned(),
            "0".to_owned(),
            "--alpha-quality".to_owned(),
            "100".to_owned(),
            "--bit-depth".to_owned(),
            "8".to_owned(),
            "--chroma".to_owned(),
            "yuv444".to_owned(),
            "--range".to_owned(),
            "full".to_owned(),
            "--alpha-mode".to_owned(),
            "straight-unassociated-dirty".to_owned(),
            "--speed".to_owned(),
            "10".to_owned(),
            "--worker-limit".to_owned(),
            "1".to_owned(),
            "--metadata-policy".to_owned(),
            "strip".to_owned(),
        ])
        .unwrap();
        let ParsedCommand::Supervise {
            invocation: Invocation::Encode { options, .. },
            ..
        } = parsed
        else {
            panic!("encode command must parse");
        };
        assert_eq!(options.color_quality, 0);
    }
}
