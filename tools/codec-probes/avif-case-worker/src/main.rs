#![forbid(unsafe_code)]

use std::io::{self, Write};

fn main() {
    let stdin = io::stdin();
    let stdout = io::stdout();
    let result =
        bg_avif_case_worker::native_worker::run_once(&mut stdin.lock(), &mut stdout.lock());
    if let Err(error) = result {
        let _ = writeln!(io::stderr().lock(), "case-worker I/O failure: {error}");
        std::process::exit(70);
    }
}
