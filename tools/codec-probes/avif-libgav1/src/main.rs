//! Path-free independent decode handoff executable for AVIF qualification.
//!
//! The parent process must supply exactly one canonical candidate `Encoded`
//! response on stdin. This executable owns no input/output path, descriptor,
//! output directory, receipt, network, or candidate dependency.

use bg_avif_libgav1_probe::native::{
    decode_candidate_encode_response, read_candidate_encode_response, write_independent_join_output,
};
use std::io::{self, Write};

fn main() {
    if let Err(error) = run() {
        let _ = writeln!(io::stderr().lock(), "independent AVIF join: {error}");
        std::process::exit(70);
    }
}

fn run() -> Result<(), Box<dyn std::error::Error>> {
    let mut input = io::stdin().lock();
    let response = read_candidate_encode_response(&mut input)?;
    let output = decode_candidate_encode_response(response)?;
    write_independent_join_output(&mut io::stdout().lock(), &output)?;
    Ok(())
}
