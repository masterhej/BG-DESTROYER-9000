use std::{env, process::Command};

const EMBEDDED_RUNTIME_VARIABLES: &[(&str, &str)] = &[
    (
        "BG_DESTROYER_ORT_SOURCE_KIND",
        "BG_QUALIFICATION_ORT_SOURCE_KIND",
    ),
    (
        "BG_DESTROYER_ORT_SOURCE_LOCATOR",
        "BG_QUALIFICATION_ORT_SOURCE_LOCATOR",
    ),
    (
        "BG_DESTROYER_ORT_SOURCE_REVISION",
        "BG_QUALIFICATION_ORT_SOURCE_REVISION",
    ),
    (
        "BG_DESTROYER_ORT_SOURCE_SHA256",
        "BG_QUALIFICATION_ORT_SOURCE_SHA256",
    ),
    (
        "BG_DESTROYER_ORT_BUILD_FLAGS",
        "BG_QUALIFICATION_ORT_BUILD_FLAGS",
    ),
    ("BG_DESTROYER_ORT_LINKAGE", "BG_QUALIFICATION_ORT_LINKAGE"),
];

fn main() {
    println!("cargo:rerun-if-env-changed=BG_DESTROYER_BUILD_REVISION");
    for (source, embedded) in EMBEDDED_RUNTIME_VARIABLES {
        println!("cargo:rerun-if-env-changed={source}");
        println!(
            "cargo:rustc-env={embedded}={}",
            env::var(source).unwrap_or_default()
        );
    }

    let target = env::var("TARGET").expect("Cargo must provide TARGET to build scripts");
    let profile = env::var("PROFILE").expect("Cargo must provide PROFILE to build scripts");
    println!("cargo:rustc-env=BG_QUALIFICATION_TARGET_TRIPLE={target}");
    println!("cargo:rustc-env=BG_QUALIFICATION_BUILD_PROFILE={profile}");

    let rustc = env::var_os("RUSTC").expect("Cargo must provide RUSTC to build scripts");
    let output = Command::new(rustc)
        .arg("-vV")
        .output()
        .expect("the configured Rust compiler must report its verbose identity");
    assert!(output.status.success(), "rustc -vV must succeed");
    let version = String::from_utf8(output.stdout)
        .expect("rustc -vV must be UTF-8")
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty())
        .collect::<Vec<_>>()
        .join("; ");
    assert!(!version.is_empty(), "rustc -vV must not be empty");
    println!("cargo:rustc-env=BG_QUALIFICATION_RUSTC_VERSION={version}");
}
