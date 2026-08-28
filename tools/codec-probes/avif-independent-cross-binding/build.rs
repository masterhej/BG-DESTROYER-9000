use std::env;

const ENABLE_VALUE: &str = "qualification-only";
const COMBINED_PROFILE: &str = "combined-candidate-v1";
const LINUX_TARGET: &str = "x86_64-unknown-linux-gnu";

fn main() {
    for name in [
        "BG_DESTROYER_AVIF_INDEPENDENT_CROSS_BINDING",
        "BG_DESTROYER_AVIF_NATIVE",
        "BG_DESTROYER_AVIF_AOM_NATIVE",
        "BG_DESTROYER_AVIF_DECODE_PROFILE",
        "BG_DESTROYER_AVIF_LIBGAV1_NATIVE",
        "HOST",
        "TARGET",
    ] {
        println!("cargo:rerun-if-env-changed={name}");
    }

    require_exact(
        "BG_DESTROYER_AVIF_INDEPENDENT_CROSS_BINDING",
        ENABLE_VALUE,
        "the independent cross-binding probe is disabled",
    );
    require_exact(
        "BG_DESTROYER_AVIF_AOM_NATIVE",
        ENABLE_VALUE,
        "the direct encoder dependency is not explicitly enabled",
    );

    if env::var("CARGO_FEATURE_NATIVE_DIAGNOSTIC").is_ok() {
        require_exact(
            "BG_DESTROYER_AVIF_LIBGAV1_NATIVE",
            ENABLE_VALUE,
            "the independent libgav1 dependency is not explicitly enabled",
        );
    }

    let host = env::var("HOST").expect("Cargo must set HOST");
    let target = env::var("TARGET").expect("Cargo must set TARGET");
    if host != LINUX_TARGET || target != LINUX_TARGET {
        panic!(
            "the independent cross-binding diagnostic has no reviewed native identity for HOST={host} \
             TARGET={target}; expected HOST=TARGET={LINUX_TARGET}"
        );
    }
}

fn require_exact(name: &str, expected: &str, reason: &str) {
    let actual = env::var(name).unwrap_or_default();
    if actual != expected {
        panic!("{reason}; set {name}={expected}, got {actual:?}");
    }
}
