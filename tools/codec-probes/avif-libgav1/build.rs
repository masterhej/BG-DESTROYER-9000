use sha2::{Digest, Sha256};
use std::collections::BTreeSet;
use std::env;
use std::ffi::OsString;
use std::fs::{self, File};
use std::io::Read;
use std::path::{Path, PathBuf};

const ENABLE_VALUE: &str = "qualification-only";
const LINUX_TARGET: &str = "x86_64-unknown-linux-gnu";
const REPORT_FILE_NAME: &str = "libgav1-source-build-report.992f59b93bef93c6e4d34d845e95accdd334b5db2dc7f7e693209b4d2f5bbc12.json";
const REPORT_SHA256: &str = "992f59b93bef93c6e4d34d845e95accdd334b5db2dc7f7e693209b4d2f5bbc12";
const REPORT_BYTES: u64 = 14_148;
const STATIC_SHA256: &str = "4a4266850c91506845d15b8d9407ca855dfbc2d3cdd9319cc35f02bf4170cf4b";
const STATIC_BYTES: u64 = 2_501_492;

const REQUIRED_HEADERS: &[Identity] = &[
    Identity {
        path: "gav1/decoder.h",
        bytes: 6_130,
        sha256: "7ebd7b9aeca1dbd2ccbc7e5ffc8b5be8a66b6cccad3e1dca59882545ce7b2d19",
    },
    Identity {
        path: "gav1/decoder_buffer.h",
        bytes: 12_806,
        sha256: "01e7368d7ce5d4305c777a8b762ffdca6bd2c8f6cf6f93a6ec48bb0651bcb344",
    },
    Identity {
        path: "gav1/decoder_settings.h",
        bytes: 6_286,
        sha256: "69ec8a05070e38fba90f477f17a0f0106b7d8732cb6c6758baf2ada077c4dbc0",
    },
    Identity {
        path: "gav1/frame_buffer.h",
        bytes: 8_385,
        sha256: "caffa212d5520d951f0cef7ead42c0e8d6adf4370bd6db98234a67e2d65722cf",
    },
    Identity {
        path: "gav1/status_code.h",
        bytes: 4_332,
        sha256: "7f696367ce0f25c939b7c9507c5abf304f1c9b2f6ac14e3d81b692a147642cac",
    },
    Identity {
        path: "gav1/symbol_visibility.h",
        bytes: 3_106,
        sha256: "34ae8c06c3e8e27c6d192a0591d62ad523bfce7bc4191768fc5e5c9cc325f752",
    },
    Identity {
        path: "gav1/version.h",
        bytes: 2_411,
        sha256: "7a72c45f86d61fb4d56a8f22432b79c429f6b8efe6fd2604c143d4d7ef1feaad",
    },
];

const REQUIRED_TOOLS: &[(&str, &str, u64, &str)] = &[
    (
        "BG_DESTROYER_AVIF_LIBGAV1_CC",
        "gcc",
        1_746_288,
        "968a5cf67c518bbdaa34943da63f469bff2821f0453946375c76fc03f8cf691e",
    ),
    (
        "BG_DESTROYER_AVIF_LIBGAV1_AR",
        "ar",
        55_760,
        "137630253ba0e8574753b71aee4940d6037df4cfd0fd7aefaf198c9ace6b8aed",
    ),
    (
        "BG_DESTROYER_AVIF_LIBGAV1_RANLIB",
        "ranlib",
        31_192,
        "b3ccd88d1c4bbeff5612a8bd0be6fd6bb09c2fcf1f717350fb5f04787c70bc8e",
    ),
];

#[derive(Clone, Copy)]
struct Identity {
    path: &'static str,
    bytes: u64,
    sha256: &'static str,
}

struct VerifiedFile {
    label: &'static str,
    path: PathBuf,
    bytes: u64,
    sha256: &'static str,
}

fn main() {
    println!("cargo:rustc-check-cfg=cfg(bg_libgav1_native)");
    for name in [
        "BG_DESTROYER_AVIF_LIBGAV1_NATIVE",
        "BG_DESTROYER_AVIF_LIBGAV1_REPORT",
        "BG_DESTROYER_AVIF_LIBGAV1_STATIC",
        "BG_DESTROYER_AVIF_LIBGAV1_INCLUDE_DIR",
        "BG_DESTROYER_AVIF_LIBGAV1_CC",
        "BG_DESTROYER_AVIF_LIBGAV1_AR",
        "BG_DESTROYER_AVIF_LIBGAV1_RANLIB",
        "HOST",
        "TARGET",
    ] {
        println!("cargo:rerun-if-env-changed={name}");
    }
    println!("cargo:rerun-if-changed=native/libgav1_shim.c");
    println!("cargo:rerun-if-changed=native/libgav1_shim.h");
    if env::var_os("CARGO_FEATURE_NATIVE_PROBE").is_none() {
        return;
    }

    if env::var("BG_DESTROYER_AVIF_LIBGAV1_NATIVE").as_deref() != Ok(ENABLE_VALUE) {
        panic!(
            "qualification-only native libgav1 build is disabled; set BG_DESTROYER_AVIF_LIBGAV1_NATIVE={ENABLE_VALUE} and supply sealed source-build inputs"
        );
    }
    require_linux_host_and_target();
    reject_ambient_build_controls();

    let report = required_canonical_file(
        "BG_DESTROYER_AVIF_LIBGAV1_REPORT",
        env::var_os("BG_DESTROYER_AVIF_LIBGAV1_REPORT"),
        REPORT_FILE_NAME,
    );
    verify_identity(
        "sealed libgav1 source-build report",
        &report,
        REPORT_BYTES,
        REPORT_SHA256,
    );
    let root = report_root(&report);
    let archive = required_canonical_file(
        "BG_DESTROYER_AVIF_LIBGAV1_STATIC",
        env::var_os("BG_DESTROYER_AVIF_LIBGAV1_STATIC"),
        "libgav1.a",
    );
    let expected_archive = root.join("clean-1/artifacts/libgav1-static/libgav1.a");
    if archive != expected_archive {
        panic!(
            "BG_DESTROYER_AVIF_LIBGAV1_STATIC must be the clean-1 archive recorded beside the sealed report: expected {}, got {}",
            expected_archive.display(),
            archive.display()
        );
    }
    verify_identity(
        "sealed libgav1 static archive",
        &archive,
        STATIC_BYTES,
        STATIC_SHA256,
    );

    let include_root = required_canonical_directory(
        "BG_DESTROYER_AVIF_LIBGAV1_INCLUDE_DIR",
        env::var_os("BG_DESTROYER_AVIF_LIBGAV1_INCLUDE_DIR"),
    );
    let expected_include = root.join("clean-1/artifacts/libgav1-public-headers");
    if include_root != expected_include {
        panic!(
            "BG_DESTROYER_AVIF_LIBGAV1_INCLUDE_DIR must be the clean-1 header snapshot beside the sealed report: expected {}, got {}",
            expected_include.display(),
            include_root.display()
        );
    }
    let mut verified = vec![
        VerifiedFile {
            label: "sealed libgav1 source-build report",
            path: report,
            bytes: REPORT_BYTES,
            sha256: REPORT_SHA256,
        },
        VerifiedFile {
            label: "sealed libgav1 static archive",
            path: archive.clone(),
            bytes: STATIC_BYTES,
            sha256: STATIC_SHA256,
        },
    ];
    verified.extend(verify_header_snapshot(&include_root));

    let mut tools = Vec::with_capacity(REQUIRED_TOOLS.len());
    for (name, file_name, bytes, sha256) in REQUIRED_TOOLS {
        let path = required_canonical_file(name, env::var_os(name), file_name);
        verify_identity(name, &path, *bytes, sha256);
        verified.push(VerifiedFile {
            label: name,
            path: path.clone(),
            bytes: *bytes,
            sha256,
        });
        tools.push(path);
    }

    let manifest =
        required_canonical_directory("CARGO_MANIFEST_DIR", env::var_os("CARGO_MANIFEST_DIR"));
    let shim_c = manifest.join("native/libgav1_shim.c");
    let shim_h = manifest.join("native/libgav1_shim.h");
    require_regular_file("native/libgav1_shim.c", &shim_c);
    require_regular_file("native/libgav1_shim.h", &shim_h);
    let mut native = cc::Build::new();
    native
        .compiler(&tools[0])
        .archiver(&tools[1])
        .ranlib(&tools[2])
        .file(&shim_c)
        .include(&include_root)
        .warnings(true)
        .extra_warnings(true)
        .warnings_into_errors(true)
        .define("BG_LIBGAV1_EXPECTED_MAX_BITDEPTH", Some("8"));
    native.compile("bg_libgav1_qualification_shim");

    for file in &verified {
        verify_identity(file.label, &file.path, file.bytes, file.sha256);
    }
    require_regular_file("native/libgav1_shim.c", &shim_c);
    require_regular_file("native/libgav1_shim.h", &shim_h);
    println!("cargo:rustc-cfg=bg_libgav1_native");
    println!("cargo:rustc-env=BG_LIBGAV1_SOURCE_REPORT_SHA256={REPORT_SHA256}");
    println!("cargo:rustc-env=BG_LIBGAV1_STATIC_SHA256={STATIC_SHA256}");
    println!(
        "cargo:rustc-link-search=native={}",
        archive.parent().expect("archive parent").display()
    );
    println!("cargo:rustc-link-lib=static=gav1");
    println!("cargo:rustc-link-lib=dylib=stdc++");
    println!("cargo:rustc-link-lib=dylib=pthread");
}

fn require_linux_host_and_target() {
    let host = env::var("HOST").expect("Cargo must set HOST");
    let target = env::var("TARGET").expect("Cargo must set TARGET");
    if host != LINUX_TARGET || target != LINUX_TARGET {
        panic!(
            "no reviewed native libgav1 identity is recorded for HOST={host} TARGET={target}; only {LINUX_TARGET} is permitted"
        );
    }
    if env::var("CARGO_CFG_TARGET_ARCH").as_deref() != Ok("x86_64")
        || env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("linux")
        || env::var("CARGO_CFG_TARGET_ENV").as_deref() != Ok("gnu")
    {
        panic!("Cargo target cfg disagrees with the reviewed {LINUX_TARGET} identity");
    }
}

fn reject_ambient_build_controls() {
    let target_underscored = LINUX_TARGET.replace('-', "_");
    let target_upper = target_underscored.to_ascii_uppercase();
    let mut names = vec![
        "CPPFLAGS".to_owned(),
        "CPATH".to_owned(),
        "C_INCLUDE_PATH".to_owned(),
        "CPLUS_INCLUDE_PATH".to_owned(),
        "COMPILER_PATH".to_owned(),
        "GCC_EXEC_PREFIX".to_owned(),
        "LD".to_owned(),
        "LDFLAGS".to_owned(),
        "LIBRARY_PATH".to_owned(),
        "RUSTFLAGS".to_owned(),
        "CARGO_ENCODED_RUSTFLAGS".to_owned(),
        "CARGO_BUILD_RUSTFLAGS".to_owned(),
        "RUSTC_WRAPPER".to_owned(),
        "CRATE_CC_NO_DEFAULTS".to_owned(),
        "CC_ENABLE_DEBUG_OUTPUT".to_owned(),
        "CC_SHELL_ESCAPED_FLAGS".to_owned(),
        "CC_FORCE_DISABLE".to_owned(),
        "PKG_CONFIG".to_owned(),
        "PKG_CONFIG_PATH".to_owned(),
        "PKG_CONFIG_LIBDIR".to_owned(),
        "PKG_CONFIG_SYSROOT_DIR".to_owned(),
        format!("CARGO_TARGET_{target_upper}_LINKER"),
        format!("CARGO_TARGET_{target_upper}_RUSTFLAGS"),
    ];
    for base in ["CC", "CFLAGS", "AR", "ARFLAGS", "RANLIB", "RANLIBFLAGS"] {
        names.push(base.to_owned());
        names.push(format!("HOST_{base}"));
        names.push(format!("TARGET_{base}"));
        names.push(format!("{base}_{LINUX_TARGET}"));
        names.push(format!("{base}_{target_underscored}"));
    }
    names.sort();
    names.dedup();
    for name in &names {
        println!("cargo:rerun-if-env-changed={name}");
    }
    let present = names
        .into_iter()
        .filter(|name| env::var_os(name).is_some_and(|value| !value.is_empty()))
        .collect::<Vec<_>>();
    if !present.is_empty() {
        panic!(
            "ambient compiler, linker, pkg-config, or flag controls are forbidden: {}",
            present.join(", ")
        );
    }
}

fn report_root(report: &Path) -> PathBuf {
    let evidence = report.parent().expect("report must have evidence parent");
    if evidence.file_name().and_then(|value| value.to_str()) != Some("evidence") {
        panic!(
            "sealed report must live in an evidence directory: {}",
            report.display()
        );
    }
    let root = require_already_canonical(
        "source-build output root",
        evidence
            .parent()
            .expect("evidence must have output-root parent"),
    );
    if root.join("evidence") != evidence {
        panic!("sealed report parent relationship changed while validating inputs");
    }
    root
}

fn verify_header_snapshot(root: &Path) -> Vec<VerifiedFile> {
    let expected = REQUIRED_HEADERS
        .iter()
        .map(|identity| identity.path)
        .collect::<BTreeSet<_>>();
    let actual = collect_regular_relative_paths(root);
    if actual != expected {
        panic!(
            "libgav1 header snapshot must contain exactly the sealed public headers; expected {:?}, got {:?}",
            expected, actual
        );
    }
    REQUIRED_HEADERS
        .iter()
        .map(|identity| {
            let path = root.join(identity.path);
            verify_identity(identity.path, &path, identity.bytes, identity.sha256);
            VerifiedFile {
                label: identity.path,
                path,
                bytes: identity.bytes,
                sha256: identity.sha256,
            }
        })
        .collect()
}

fn collect_regular_relative_paths(root: &Path) -> BTreeSet<&'static str> {
    let gav1 = root.join("gav1");
    let metadata = fs::symlink_metadata(&gav1)
        .unwrap_or_else(|error| panic!("inspect {}: {error}", gav1.display()));
    if metadata.file_type().is_symlink() || !metadata.is_dir() {
        panic!(
            "header snapshot gav1 child must be a real directory: {}",
            gav1.display()
        );
    }
    let root_entries = fs::read_dir(root)
        .unwrap_or_else(|error| panic!("read {}: {error}", root.display()))
        .map(|entry| entry.unwrap_or_else(|error| panic!("read header entry: {error}")))
        .collect::<Vec<_>>();
    if root_entries.len() != 1 || root_entries[0].file_name() != "gav1" {
        panic!("header snapshot root must contain only the gav1 directory");
    }
    let actual_names = fs::read_dir(&gav1)
        .unwrap_or_else(|error| panic!("read {}: {error}", gav1.display()))
        .map(|entry| entry.unwrap_or_else(|error| panic!("read header entry: {error}")))
        .map(|entry| {
            let metadata = fs::symlink_metadata(entry.path())
                .unwrap_or_else(|error| panic!("inspect {}: {error}", entry.path().display()));
            if metadata.file_type().is_symlink() || !metadata.is_file() {
                panic!(
                    "header snapshot entry must be a real regular file: {}",
                    entry.path().display()
                );
            }
            entry
                .file_name()
                .into_string()
                .unwrap_or_else(|_| panic!("header name must be UTF-8: {}", entry.path().display()))
        })
        .collect::<BTreeSet<_>>();
    let expected_names = REQUIRED_HEADERS
        .iter()
        .map(|identity| {
            identity
                .path
                .strip_prefix("gav1/")
                .expect("constant header path")
                .to_owned()
        })
        .collect::<BTreeSet<_>>();
    if actual_names != expected_names {
        panic!(
            "header snapshot gav1 child has unexpected entries: expected {:?}, got {:?}",
            expected_names, actual_names
        );
    }
    REQUIRED_HEADERS
        .iter()
        .map(|identity| identity.path)
        .collect()
}

fn required_canonical_directory(name: &str, value: Option<OsString>) -> PathBuf {
    let path = required_absolute_path(name, value);
    let metadata = fs::symlink_metadata(&path)
        .unwrap_or_else(|error| panic!("inspect {name} {}: {error}", path.display()));
    if metadata.file_type().is_symlink() || !metadata.is_dir() {
        panic!(
            "{name} must be a real directory, not a symlink: {}",
            path.display()
        );
    }
    require_already_canonical(name, &path)
}

fn required_canonical_file(name: &str, value: Option<OsString>, expected_name: &str) -> PathBuf {
    let path = required_absolute_path(name, value);
    if path.file_name().and_then(|value| value.to_str()) != Some(expected_name) {
        panic!("{name} must name {expected_name}, not {}", path.display());
    }
    require_regular_file(name, &path);
    require_already_canonical(name, &path)
}

fn required_absolute_path(name: &str, value: Option<OsString>) -> PathBuf {
    let path = value
        .filter(|value| !value.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| panic!("{name} is required"));
    if !path.is_absolute() {
        panic!("{name} must be absolute: {}", path.display());
    }
    path
}

fn require_regular_file(label: &str, path: &Path) {
    let metadata = fs::symlink_metadata(path)
        .unwrap_or_else(|error| panic!("inspect {label} {}: {error}", path.display()));
    if metadata.file_type().is_symlink() || !metadata.is_file() {
        panic!(
            "{label} must be a non-symlink regular file: {}",
            path.display()
        );
    }
}

fn require_already_canonical(name: &str, path: &Path) -> PathBuf {
    let canonical = fs::canonicalize(path)
        .unwrap_or_else(|error| panic!("canonicalize {name} {}: {error}", path.display()));
    if canonical != path {
        panic!(
            "{name} must already be canonical and contain no symlink or parent aliases: supplied {}, canonical {}",
            path.display(),
            canonical.display()
        );
    }
    canonical
}

fn verify_identity(label: &str, path: &Path, expected_bytes: u64, expected_sha256: &str) {
    require_regular_file(label, path);
    let metadata = fs::metadata(path)
        .unwrap_or_else(|error| panic!("inspect {label} {}: {error}", path.display()));
    if metadata.len() != expected_bytes {
        panic!(
            "{label} byte size mismatch for {}: expected {expected_bytes}, got {}",
            path.display(),
            metadata.len()
        );
    }
    let actual = sha256_file(path);
    if actual != expected_sha256 {
        panic!(
            "{label} SHA-256 mismatch for {}: expected {expected_sha256}, got {actual}",
            path.display()
        );
    }
}

fn sha256_file(path: &Path) -> String {
    let mut file =
        File::open(path).unwrap_or_else(|error| panic!("open {}: {error}", path.display()));
    let mut hasher = Sha256::new();
    let mut buffer = [0u8; 64 * 1024];
    loop {
        let count = file
            .read(&mut buffer)
            .unwrap_or_else(|error| panic!("read {}: {error}", path.display()));
        if count == 0 {
            break;
        }
        hasher.update(&buffer[..count]);
    }
    format!("{:x}", hasher.finalize())
}
