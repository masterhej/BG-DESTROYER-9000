#![deny(unsafe_op_in_unsafe_fn)]

use bg_avif_case_supervisor::linux::{ParsedCommand, parse_args, run_worker, supervise};
use std::env;
use std::io::{self, Write};

fn main() {
    let args = match env::args_os()
        .skip(1)
        .map(|value| value.into_string().map_err(|_| ()))
        .collect::<Result<Vec<_>, _>>()
    {
        Ok(args) => args,
        Err(()) => fail("supervisor arguments must be valid UTF-8"),
    };
    let result = match parse_args(&args) {
        Ok(ParsedCommand::Worker {
            address_space_bytes,
        }) => run_worker(address_space_bytes),
        Ok(ParsedCommand::Supervise { invocation, limits }) => supervise(
            invocation,
            limits,
            &mut io::stdin().lock(),
            &mut io::stdout().lock(),
        ),
        Err(error) => Err(error),
    };
    if let Err(error) = result {
        fail(&error.to_string());
    }
}

fn fail(message: &str) -> ! {
    let _ = writeln!(io::stderr().lock(), "avif case supervisor: {message}");
    std::process::exit(70);
}
