use std::env;

const ENABLE_VALUE: &str = "qualification-only";
const COMBINED_PROFILE: &str = "combined-candidate-v1";
const LINUX_TARGET: &str = "x86_64-unknown-linux-gnu";

fn main() {
    for name in [
        "CARGO_FEATURE_NATIVE_SUPERVISOR",
        "BG_DESTROYER_AVIF_CASE_SUPERVISOR",
        "BG_DESTROYER_AVIF_CASE_WORKER",
        "BG_DESTROYER_AVIF_NATIVE",
        "BG_DESTROYER_AVIF_AOM_NATIVE",
        "BG_DESTROYER_AVIF_DECODE_PROFILE",
        "HOST",
        "TARGET",
    ] {
        println!("cargo:rerun-if-env-changed={name}");
    }

    if env::var_os("CARGO_FEATURE_NATIVE_SUPERVISOR").is_none() {
        return;
    }

    require_exact("BG_DESTROYER_AVIF_CASE_SUPERVISOR", ENABLE_VALUE);
    require_exact("BG_DESTROYER_AVIF_CASE_WORKER", ENABLE_VALUE);
    require_exact("BG_DESTROYER_AVIF_NATIVE", ENABLE_VALUE);
    require_exact("BG_DESTROYER_AVIF_AOM_NATIVE", ENABLE_VALUE);
    require_exact("BG_DESTROYER_AVIF_DECODE_PROFILE", COMBINED_PROFILE);

    let host = required("HOST");
    let target = required("TARGET");
    if host != LINUX_TARGET || target != LINUX_TARGET {
        panic!(
            "native supervisor requires exact HOST/TARGET {LINUX_TARGET}; got HOST={host:?}, TARGET={target:?}"
        );
    }
}

fn require_exact(name: &str, expected: &str) {
    let actual = required(name);
    if actual != expected {
        panic!("{name} must be exactly {expected:?}; got {actual:?}");
    }
}

fn required(name: &str) -> String {
    env::var(name).unwrap_or_else(|_| panic!("{name} is required for native-supervisor"))
}
