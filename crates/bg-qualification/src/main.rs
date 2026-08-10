use std::{env, path::PathBuf, process::ExitCode};

use bg_qualification::{export_predictions, write_build_manifest};

fn main() -> ExitCode {
    let arguments = env::args_os()
        .skip(1)
        .map(PathBuf::from)
        .collect::<Vec<_>>();
    if let [command, output] = arguments.as_slice()
        && command.as_os_str() == "describe-build"
    {
        return match write_build_manifest(output) {
            Ok(()) => {
                println!("wrote runner build manifest to {}", output.display());
                ExitCode::SUCCESS
            }
            Err(error) => {
                eprintln!("qualification error: {error}");
                ExitCode::from(2)
            }
        };
    }
    let [
        descriptor,
        model_contract,
        model_artifact,
        corpus_cache,
        output,
    ] = arguments.as_slice()
    else {
        eprintln!(
            "usage:\n  bg-qualification describe-build OUTPUT_JSON\n  bg-qualification RUN_DESCRIPTOR MODEL_CONTRACT MODEL_ARTIFACT CORPUS_CACHE OUTPUT_DIRECTORY"
        );
        return ExitCode::from(2);
    };

    match export_predictions(
        descriptor,
        model_contract,
        model_artifact,
        corpus_cache,
        output,
    ) {
        Ok(report) => {
            println!(
                "qualification {} ({}; {} runtime; {} corpus scope, {}/{} corpus cases selected): {}/{} cases exported to {}",
                report.status,
                report.producer_revision_binding,
                report.runtime_source_binding,
                report.corpus_scope,
                report.total_cases,
                report.corpus_case_count,
                report.succeeded_cases,
                report.total_cases,
                output.display()
            );
            if report.status == "complete" {
                ExitCode::SUCCESS
            } else {
                ExitCode::from(1)
            }
        }
        Err(error) => {
            eprintln!("qualification error: {error}");
            ExitCode::from(2)
        }
    }
}
