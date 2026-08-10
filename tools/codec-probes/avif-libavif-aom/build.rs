use sha2::{Digest, Sha256};
use std::env;
use std::ffi::OsString;
use std::fs::{self, OpenOptions};
use std::io::{self, Read, Write};
#[cfg(unix)]
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};

const ENABLE_VALUE: &str = "qualification-only";
const LIBAVIF_VERSION: &str = "1.4.2";
const AOM_VERSION: &str = "3.14.1";
const LINUX_TARGET: &str = "x86_64-unknown-linux-gnu";
const VERIFIED_SNAPSHOT_NAME: &str = "verified-native-encoder-v2";

const EXPECTED_SNAPSHOT_DIRECTORIES: &[&str] =
    &["include", "include/aom", "include/avif", "lib", "native"];

const FILE_IDENTITIES: &[FileIdentity] = &[
    FileIdentity {
        label: "libavif static archive",
        snapshot_path: "lib/libavif.a",
        bytes: 468_228,
        sha256: "d5833a0d282d5b6c3439b9b834c26de3e0368e84eacaa841d7b5981caac6a9d7",
    },
    FileIdentity {
        label: "libaom static archive",
        snapshot_path: "lib/libaom.a",
        bytes: 7_372_012,
        sha256: "9a1c2a1f763ad7eb9f874895142a514998bd40ca75b5b3dc2820d3a217a901d4",
    },
    FileIdentity {
        label: "dav1d static archive",
        snapshot_path: "lib/libdav1d.a",
        bytes: 2_036_884,
        sha256: "8411d093b320d1c9098b2cc6cdc80f3ff5578b78dc3a5a692bff153658af3df5",
    },
    FileIdentity {
        label: "libavif avif.h",
        snapshot_path: "include/avif/avif.h",
        bytes: 91_559,
        sha256: "43ec2563fcc739a4d5ca18e22f74bc15e76a11f8c9a82bd7e1ee572bff7afc04",
    },
    FileIdentity {
        label: "libaom aom_codec.h",
        snapshot_path: "include/aom/aom_codec.h",
        bytes: 21_326,
        sha256: "2771dcd2e2250a130821b5742cf188109487784b032f1c3500650cf587809f82",
    },
    FileIdentity {
        label: "libaom aom_image.h",
        snapshot_path: "include/aom/aom_image.h",
        bytes: 22_987,
        sha256: "3780cbb28a68b78d78643ea15b217f86f2c87647d78c644ebeedc105d8c77cf5",
    },
    FileIdentity {
        label: "libaom aom_integer.h",
        snapshot_path: "include/aom/aom_integer.h",
        bytes: 2_166,
        sha256: "9af5a90e9cfd1290e2b763647efc7abdb1ad3113382986fcfa300f23176bb106",
    },
    FileIdentity {
        label: "encoder C shim",
        snapshot_path: "native/avif_encode_shim.c",
        bytes: 15_178,
        sha256: "53b2de1485645253b8aa28270721c4e0d81ca1ea47310b032ab1f1ec6162095a",
    },
    FileIdentity {
        label: "encoder C shim header",
        snapshot_path: "native/avif_encode_shim.h",
        bytes: 3_416,
        sha256: "bb289ae01e8bbd9b78d612b9e50401788ecba831943ce548133cf399839cfe5e",
    },
];

const TOOL_IDENTITIES: &[FileIdentity] = &[
    FileIdentity {
        label: "C compiler executable",
        snapshot_path: "gcc",
        bytes: 1_746_288,
        sha256: "968a5cf67c518bbdaa34943da63f469bff2821f0453946375c76fc03f8cf691e",
    },
    FileIdentity {
        label: "static archiver executable",
        snapshot_path: "ar",
        bytes: 55_760,
        sha256: "137630253ba0e8574753b71aee4940d6037df4cfd0fd7aefaf198c9ace6b8aed",
    },
    FileIdentity {
        label: "archive indexer executable",
        snapshot_path: "ranlib",
        bytes: 31_192,
        sha256: "b3ccd88d1c4bbeff5612a8bd0be6fd6bb09c2fcf1f717350fb5f04787c70bc8e",
    },
];

#[derive(Clone, Copy)]
struct FileIdentity {
    label: &'static str,
    snapshot_path: &'static str,
    bytes: u64,
    sha256: &'static str,
}

struct SourceInput {
    identity: &'static FileIdentity,
    path: PathBuf,
}

struct VerifiedInput {
    identity: &'static FileIdentity,
    source: PathBuf,
    bytes: Vec<u8>,
}

#[derive(Debug, Eq, PartialEq)]
struct FileFingerprint {
    bytes: u64,
    #[cfg(unix)]
    device: u64,
    #[cfg(unix)]
    inode: u64,
    #[cfg(unix)]
    mode: u32,
    #[cfg(unix)]
    modified_seconds: i64,
    #[cfg(unix)]
    modified_nanoseconds: i64,
    #[cfg(unix)]
    changed_seconds: i64,
    #[cfg(unix)]
    changed_nanoseconds: i64,
}

fn main() {
    for name in [
        "BG_DESTROYER_AVIF_AOM_NATIVE",
        "BG_DESTROYER_AVIF_AOM_INCLUDE_DIR",
        "BG_DESTROYER_AVIF_AOM_STATIC",
        "BG_DESTROYER_AVIF_LIBAVIF_INCLUDE_DIR",
        "BG_DESTROYER_AVIF_LIBAVIF_STATIC",
        "BG_DESTROYER_AVIF_DAV1D_STATIC",
        "BG_DESTROYER_AVIF_AOM_CC",
        "BG_DESTROYER_AVIF_AOM_AR",
        "BG_DESTROYER_AVIF_AOM_RANLIB",
        "HOST",
        "TARGET",
    ] {
        println!("cargo:rerun-if-env-changed={name}");
    }
    println!("cargo:rerun-if-changed=native/avif_encode_shim.c");
    println!("cargo:rerun-if-changed=native/avif_encode_shim.h");

    let enabled = env::var("BG_DESTROYER_AVIF_AOM_NATIVE").unwrap_or_default();
    if enabled != ENABLE_VALUE {
        panic!(
            "qualification-only native build is disabled; set \
             BG_DESTROYER_AVIF_AOM_NATIVE={ENABLE_VALUE} and provide every explicit native path"
        );
    }

    require_linux_host_and_target();
    reject_ambient_pkg_config();
    reject_ambient_native_build_controls();

    let manifest =
        required_canonical_directory("CARGO_MANIFEST_DIR", env::var_os("CARGO_MANIFEST_DIR"));
    let libavif_include = required_canonical_directory(
        "BG_DESTROYER_AVIF_LIBAVIF_INCLUDE_DIR",
        env::var_os("BG_DESTROYER_AVIF_LIBAVIF_INCLUDE_DIR"),
    );
    let aom_include = required_canonical_directory(
        "BG_DESTROYER_AVIF_AOM_INCLUDE_DIR",
        env::var_os("BG_DESTROYER_AVIF_AOM_INCLUDE_DIR"),
    );
    let libavif_archive = required_canonical_file(
        "BG_DESTROYER_AVIF_LIBAVIF_STATIC",
        env::var_os("BG_DESTROYER_AVIF_LIBAVIF_STATIC"),
        "libavif.a",
    );
    let aom_archive = required_canonical_file(
        "BG_DESTROYER_AVIF_AOM_STATIC",
        env::var_os("BG_DESTROYER_AVIF_AOM_STATIC"),
        "libaom.a",
    );
    let dav1d_archive = required_canonical_file(
        "BG_DESTROYER_AVIF_DAV1D_STATIC",
        env::var_os("BG_DESTROYER_AVIF_DAV1D_STATIC"),
        "libdav1d.a",
    );
    let compiler_path = required_canonical_file(
        "BG_DESTROYER_AVIF_AOM_CC",
        env::var_os("BG_DESTROYER_AVIF_AOM_CC"),
        "gcc",
    );
    let archiver_path = required_canonical_file(
        "BG_DESTROYER_AVIF_AOM_AR",
        env::var_os("BG_DESTROYER_AVIF_AOM_AR"),
        "ar",
    );
    let ranlib_path = required_canonical_file(
        "BG_DESTROYER_AVIF_AOM_RANLIB",
        env::var_os("BG_DESTROYER_AVIF_AOM_RANLIB"),
        "ranlib",
    );

    let verified_tools = vec![
        verify_tool("gcc", compiler_path),
        verify_tool("ar", archiver_path),
        verify_tool("ranlib", ranlib_path),
    ];

    let include_roots = [libavif_include.as_path(), aom_include.as_path()];
    for (relative, expected_root) in [
        ("avif/avif.h", libavif_include.as_path()),
        ("aom/aom_codec.h", aom_include.as_path()),
        ("aom/aom_image.h", aom_include.as_path()),
        ("aom/aom_integer.h", aom_include.as_path()),
    ] {
        reject_header_shadow(relative, expected_root, &include_roots);
    }

    let sources = vec![
        source("lib/libavif.a", libavif_archive),
        source("lib/libaom.a", aom_archive),
        source("lib/libdav1d.a", dav1d_archive),
        source("include/avif/avif.h", libavif_include.join("avif/avif.h")),
        source(
            "include/aom/aom_codec.h",
            aom_include.join("aom/aom_codec.h"),
        ),
        source(
            "include/aom/aom_image.h",
            aom_include.join("aom/aom_image.h"),
        ),
        source(
            "include/aom/aom_integer.h",
            aom_include.join("aom/aom_integer.h"),
        ),
        source(
            "native/avif_encode_shim.c",
            manifest.join("native/avif_encode_shim.c"),
        ),
        source(
            "native/avif_encode_shim.h",
            manifest.join("native/avif_encode_shim.h"),
        ),
    ];
    let verified = sources
        .iter()
        .map(verify_source)
        .collect::<Vec<VerifiedInput>>();
    let snapshot = create_verified_snapshot(&verified);
    reverify_sources(&verified);
    reverify_snapshot(&snapshot, &verified);

    let mut native = cc::Build::new();
    native
        .compiler(&verified_tools[0].source)
        .archiver(&verified_tools[1].source)
        .ranlib(&verified_tools[2].source)
        .file(snapshot.join("native/avif_encode_shim.c"))
        .warnings(true)
        .extra_warnings(true)
        .warnings_into_errors(true)
        .define("BG_EXPECTED_AVIF_VERSION", Some("1040200"))
        .include(snapshot.join("include"));
    native.compile("bg_avif_aom_qualification_shim");

    reverify_sources(&verified_tools);
    reverify_snapshot(&snapshot, &verified);
    emit_reviewed_linux_link_contract(&snapshot.join("lib"));

    println!("cargo:rustc-env=BG_AVIF_LIBAVIF_VERSION={LIBAVIF_VERSION}");
    println!("cargo:rustc-env=BG_AVIF_AOM_VERSION={AOM_VERSION}");
    println!(
        "cargo:rustc-env=BG_AVIF_CC_SHA256={}",
        tool_identity_for("gcc").sha256
    );
    println!(
        "cargo:rustc-env=BG_AVIF_AR_SHA256={}",
        tool_identity_for("ar").sha256
    );
    println!(
        "cargo:rustc-env=BG_AVIF_RANLIB_SHA256={}",
        tool_identity_for("ranlib").sha256
    );
    for (environment, relative) in [
        ("BG_AVIF_LIBAVIF_ARCHIVE_SHA256", "lib/libavif.a"),
        ("BG_AVIF_AOM_ARCHIVE_SHA256", "lib/libaom.a"),
        ("BG_AVIF_DAV1D_ARCHIVE_SHA256", "lib/libdav1d.a"),
        ("BG_AVIF_LIBAVIF_HEADER_SHA256", "include/avif/avif.h"),
        ("BG_AVIF_AOM_CODEC_HEADER_SHA256", "include/aom/aom_codec.h"),
        ("BG_AVIF_AOM_IMAGE_HEADER_SHA256", "include/aom/aom_image.h"),
        (
            "BG_AVIF_AOM_INTEGER_HEADER_SHA256",
            "include/aom/aom_integer.h",
        ),
        ("BG_AVIF_SHIM_C_SHA256", "native/avif_encode_shim.c"),
        ("BG_AVIF_SHIM_HEADER_SHA256", "native/avif_encode_shim.h"),
    ] {
        println!(
            "cargo:rustc-env={environment}={}",
            identity_for(relative).sha256
        );
    }
}

fn require_linux_host_and_target() {
    let host = env::var("HOST").expect("Cargo must set HOST");
    let target = env::var("TARGET").expect("Cargo must set TARGET");
    if host != LINUX_TARGET || target != LINUX_TARGET {
        panic!(
            "no reviewed native identity is recorded for HOST={host} TARGET={target}; \
             this qualification slice permits only a native {LINUX_TARGET} build"
        );
    }
    if env::var("CARGO_CFG_TARGET_ARCH").as_deref() != Ok("x86_64")
        || env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("linux")
        || env::var("CARGO_CFG_TARGET_ENV").as_deref() != Ok("gnu")
    {
        panic!("Cargo target cfg disagrees with the reviewed {LINUX_TARGET} identity");
    }
}

fn reject_ambient_pkg_config() {
    let known = [
        "PKG_CONFIG",
        "PKG_CONFIG_PATH",
        "PKG_CONFIG_LIBDIR",
        "PKG_CONFIG_SYSROOT_DIR",
        "PKG_CONFIG_ALLOW_CROSS",
        "PKG_CONFIG_ALL_STATIC",
        "PKG_CONFIG_ALL_DYNAMIC",
        "PKG_CONFIG_ALLOW_SYSTEM_CFLAGS",
        "PKG_CONFIG_ALLOW_SYSTEM_LIBS",
        "HOST_PKG_CONFIG",
        "TARGET_PKG_CONFIG",
        "AOM_NO_PKG_CONFIG",
        "AOM_STATIC",
        "AOM_DYNAMIC",
    ];
    for name in known {
        println!("cargo:rerun-if-env-changed={name}");
    }
    let mut present = env::vars_os()
        .filter_map(|(name, _)| {
            let text = name.to_string_lossy();
            let upper = text.to_ascii_uppercase();
            (upper.contains("PKG_CONFIG")
                || matches!(
                    upper.as_str(),
                    "AOM_NO_PKG_CONFIG" | "AOM_STATIC" | "AOM_DYNAMIC"
                ))
            .then(|| text.into_owned())
        })
        .collect::<Vec<_>>();
    present.sort();
    present.dedup();
    if !present.is_empty() {
        panic!(
            "ambient pkg-config controls are forbidden even though this probe never executes \
             pkg-config: {}",
            present.join(", ")
        );
    }
}

fn reject_ambient_native_build_controls() {
    let target_underscored = LINUX_TARGET.replace('-', "_");
    let target_upper = target_underscored.to_ascii_uppercase();
    let mut names = vec![
        "CPPFLAGS".to_owned(),
        "CPATH".to_owned(),
        "C_INCLUDE_PATH".to_owned(),
        "CPLUS_INCLUDE_PATH".to_owned(),
        "OBJC_INCLUDE_PATH".to_owned(),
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
            "ambient compiler, archiver, linker, or flag controls are forbidden: {}",
            present.join(", ")
        );
    }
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
    let metadata = fs::symlink_metadata(&path)
        .unwrap_or_else(|error| panic!("inspect {name} {}: {error}", path.display()));
    if metadata.file_type().is_symlink() || !metadata.is_file() {
        panic!(
            "{name} must be a non-symlink regular file: {}",
            path.display()
        );
    }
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

fn require_already_canonical(name: &str, path: &Path) -> PathBuf {
    let canonical = fs::canonicalize(path)
        .unwrap_or_else(|error| panic!("canonicalize {name} {}: {error}", path.display()));
    if canonical != path {
        panic!(
            "{name} must already be canonical and contain no symlink/.. aliases: supplied {}, canonical {}",
            path.display(),
            canonical.display()
        );
    }
    canonical
}

fn reject_header_shadow(relative: &str, expected_root: &Path, roots: &[&Path]) {
    let expected = expected_root.join(relative);
    let mut matches = Vec::new();
    for root in roots {
        let candidate = root.join(relative);
        match fs::symlink_metadata(&candidate) {
            Ok(_) => matches.push(candidate),
            Err(error) if error.kind() == io::ErrorKind::NotFound => {}
            Err(error) => panic!(
                "inspect possible header shadow {}: {error}",
                candidate.display()
            ),
        }
    }
    if matches != [expected.clone()] {
        panic!(
            "header {relative} must resolve only to {}; candidates: {matches:?}",
            expected.display()
        );
    }
}

fn source(relative: &str, path: PathBuf) -> SourceInput {
    SourceInput {
        identity: identity_for(relative),
        path,
    }
}

fn verify_source(source: &SourceInput) -> VerifiedInput {
    println!("cargo:rerun-if-changed={}", source.path.display());
    VerifiedInput {
        identity: source.identity,
        source: source.path.clone(),
        bytes: read_verified_file(source.identity, &source.path),
    }
}

fn verify_tool(name: &str, path: PathBuf) -> VerifiedInput {
    let identity = tool_identity_for(name);
    println!("cargo:rerun-if-changed={}", path.display());
    VerifiedInput {
        identity,
        source: path.clone(),
        bytes: read_verified_file(identity, &path),
    }
}

fn read_verified_file(identity: &FileIdentity, path: &Path) -> Vec<u8> {
    if !path.is_absolute() {
        panic!(
            "{} path must be absolute: {}",
            identity.label,
            path.display()
        );
    }
    let before = regular_file_metadata(identity.label, path);
    require_already_canonical(identity.label, path);

    let mut options = OpenOptions::new();
    options.read(true);
    #[cfg(unix)]
    options.custom_flags(libc::O_NOFOLLOW | libc::O_CLOEXEC);
    let mut file = options.open(path).unwrap_or_else(|error| {
        panic!(
            "open {} {} without following links: {error}",
            identity.label,
            path.display()
        )
    });
    let opened = file.metadata().unwrap_or_else(|error| {
        panic!(
            "inspect opened {} {}: {error}",
            identity.label,
            path.display()
        )
    });
    if !opened.is_file() || fingerprint(&opened) != fingerprint(&before) {
        panic!(
            "{} changed between path inspection and no-follow open: {}",
            identity.label,
            path.display()
        );
    }
    if opened.len() != identity.bytes {
        panic!(
            "{} size mismatch for {}: expected {}, got {}",
            identity.label,
            path.display(),
            identity.bytes,
            opened.len()
        );
    }

    let capacity = usize::try_from(identity.bytes)
        .unwrap_or_else(|_| panic!("{} size does not fit usize", identity.label));
    let mut bytes = Vec::new();
    bytes.try_reserve_exact(capacity).unwrap_or_else(|_| {
        panic!(
            "cannot allocate {} bytes for {} verification",
            identity.bytes, identity.label
        )
    });
    (&mut file)
        .take(identity.bytes.saturating_add(1))
        .read_to_end(&mut bytes)
        .unwrap_or_else(|error| panic!("read {} {}: {error}", identity.label, path.display()));
    let after_open = file.metadata().unwrap_or_else(|error| {
        panic!(
            "reinspect opened {} {}: {error}",
            identity.label,
            path.display()
        )
    });
    let after_path = regular_file_metadata(identity.label, path);
    require_already_canonical(identity.label, path);
    if fingerprint(&opened) != fingerprint(&after_open)
        || fingerprint(&opened) != fingerprint(&after_path)
    {
        panic!(
            "{} changed while it was being verified: {}",
            identity.label,
            path.display()
        );
    }
    if bytes.len() as u64 != identity.bytes {
        panic!(
            "{} bytes read mismatch for {}: expected {}, got {}",
            identity.label,
            path.display(),
            identity.bytes,
            bytes.len()
        );
    }
    let actual_sha256 = sha256_bytes(&bytes);
    if actual_sha256 != identity.sha256 {
        panic!(
            "{} SHA-256 mismatch for {}: expected {}, got {actual_sha256}",
            identity.label,
            path.display(),
            identity.sha256
        );
    }
    bytes
}

fn regular_file_metadata(label: &str, path: &Path) -> fs::Metadata {
    let metadata = fs::symlink_metadata(path)
        .unwrap_or_else(|error| panic!("inspect {label} {}: {error}", path.display()));
    if metadata.file_type().is_symlink() || !metadata.is_file() {
        panic!(
            "{label} must be a non-symlink regular file: {}",
            path.display()
        );
    }
    metadata
}

fn fingerprint(metadata: &fs::Metadata) -> FileFingerprint {
    FileFingerprint {
        bytes: metadata.len(),
        #[cfg(unix)]
        device: metadata.dev(),
        #[cfg(unix)]
        inode: metadata.ino(),
        #[cfg(unix)]
        mode: metadata.mode(),
        #[cfg(unix)]
        modified_seconds: metadata.mtime(),
        #[cfg(unix)]
        modified_nanoseconds: metadata.mtime_nsec(),
        #[cfg(unix)]
        changed_seconds: metadata.ctime(),
        #[cfg(unix)]
        changed_nanoseconds: metadata.ctime_nsec(),
    }
}

fn create_verified_snapshot(inputs: &[VerifiedInput]) -> PathBuf {
    let out_dir = required_canonical_directory("OUT_DIR", env::var_os("OUT_DIR"));
    let snapshot = out_dir.join(VERIFIED_SNAPSHOT_NAME);
    if !snapshot.starts_with(&out_dir) || snapshot == out_dir {
        panic!("refuse unsafe native snapshot path: {}", snapshot.display());
    }
    match fs::symlink_metadata(&snapshot) {
        Ok(metadata) => {
            if metadata.file_type().is_symlink() || !metadata.is_dir() {
                panic!(
                    "verified snapshot path must be a real directory: {}",
                    snapshot.display()
                );
            }
            make_snapshot_writable_for_replacement(&snapshot);
            fs::remove_dir_all(&snapshot).unwrap_or_else(|error| {
                panic!(
                    "replace verified native snapshot {}: {error}",
                    snapshot.display()
                )
            });
        }
        Err(error) if error.kind() == io::ErrorKind::NotFound => {}
        Err(error) => panic!("inspect native snapshot {}: {error}", snapshot.display()),
    }
    fs::create_dir(&snapshot)
        .unwrap_or_else(|error| panic!("create native snapshot {}: {error}", snapshot.display()));
    require_already_canonical("verified native snapshot", &snapshot);

    for input in inputs {
        let destination = snapshot.join(input.identity.snapshot_path);
        let parent = destination
            .parent()
            .expect("snapshot input must have a parent");
        if !parent.starts_with(&snapshot) {
            panic!(
                "refuse unsafe snapshot destination: {}",
                destination.display()
            );
        }
        fs::create_dir_all(parent).unwrap_or_else(|error| {
            panic!("create snapshot directory {}: {error}", parent.display())
        });
        let mut destination_file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&destination)
            .unwrap_or_else(|error| {
                panic!("create snapshot file {}: {error}", destination.display())
            });
        destination_file
            .write_all(&input.bytes)
            .unwrap_or_else(|error| {
                panic!("write snapshot file {}: {error}", destination.display())
            });
        destination_file.sync_all().unwrap_or_else(|error| {
            panic!("sync snapshot file {}: {error}", destination.display())
        });
        drop(destination_file);
        let copied = read_verified_file(input.identity, &destination);
        if copied != input.bytes {
            panic!(
                "verified snapshot bytes differ from source for {}",
                input.identity.label
            );
        }
    }

    verify_closed_snapshot(&snapshot);
    make_snapshot_read_only(&snapshot);
    verify_snapshot_modes(&snapshot);
    snapshot
}

fn make_snapshot_writable_for_replacement(path: &Path) {
    let metadata = fs::symlink_metadata(path)
        .unwrap_or_else(|error| panic!("inspect old snapshot {}: {error}", path.display()));
    if metadata.file_type().is_symlink() {
        panic!("old snapshot may not contain symlinks: {}", path.display());
    }
    if metadata.is_dir() {
        set_mode(path, 0o700);
        for entry in fs::read_dir(path)
            .unwrap_or_else(|error| panic!("read old snapshot {}: {error}", path.display()))
        {
            let entry = entry.unwrap_or_else(|error| {
                panic!("read old snapshot entry in {}: {error}", path.display())
            });
            make_snapshot_writable_for_replacement(&entry.path());
        }
    } else if metadata.is_file() {
        set_mode(path, 0o600);
    } else {
        panic!(
            "old snapshot may contain only directories and regular files: {}",
            path.display()
        );
    }
}

fn make_snapshot_read_only(snapshot: &Path) {
    let mut directories = Vec::new();
    let mut files = Vec::new();
    collect_tree(snapshot, snapshot, &mut directories, &mut files);
    for relative in files {
        set_mode(&snapshot.join(relative), 0o444);
    }
    directories.sort_by_key(|path| std::cmp::Reverse(path.components().count()));
    for relative in directories {
        set_mode(&snapshot.join(relative), 0o555);
    }
    set_mode(snapshot, 0o555);
}

fn verify_snapshot_modes(snapshot: &Path) {
    require_mode(snapshot, 0o555);
    let mut directories = Vec::new();
    let mut files = Vec::new();
    collect_tree(snapshot, snapshot, &mut directories, &mut files);
    for relative in directories {
        require_mode(&snapshot.join(relative), 0o555);
    }
    for relative in files {
        require_mode(&snapshot.join(relative), 0o444);
    }
}

#[cfg(unix)]
fn set_mode(path: &Path, mode: u32) {
    fs::set_permissions(path, fs::Permissions::from_mode(mode))
        .unwrap_or_else(|error| panic!("set mode {mode:o} on {}: {error}", path.display()));
}

#[cfg(not(unix))]
fn set_mode(path: &Path, mode: u32) {
    panic!(
        "reviewed POSIX snapshot modes are unavailable for {} ({mode:o})",
        path.display()
    );
}

#[cfg(unix)]
fn require_mode(path: &Path, expected: u32) {
    let metadata = fs::symlink_metadata(path)
        .unwrap_or_else(|error| panic!("inspect snapshot mode {}: {error}", path.display()));
    let actual = metadata.mode() & 0o7777;
    if actual != expected {
        panic!(
            "snapshot mode mismatch for {}: expected {expected:o}, got {actual:o}",
            path.display()
        );
    }
}

#[cfg(not(unix))]
fn require_mode(path: &Path, expected: u32) {
    panic!(
        "reviewed POSIX snapshot modes are unavailable for {} ({expected:o})",
        path.display()
    );
}

fn verify_closed_snapshot(snapshot: &Path) {
    let mut directories = Vec::new();
    let mut files = Vec::new();
    collect_tree(snapshot, snapshot, &mut directories, &mut files);
    directories.sort();
    files.sort();

    let mut expected_directories = EXPECTED_SNAPSHOT_DIRECTORIES
        .iter()
        .map(PathBuf::from)
        .collect::<Vec<_>>();
    let mut expected_files = FILE_IDENTITIES
        .iter()
        .map(|identity| PathBuf::from(identity.snapshot_path))
        .collect::<Vec<_>>();
    expected_directories.sort();
    expected_files.sort();
    if directories != expected_directories || files != expected_files {
        panic!(
            "verified native snapshot is not closed\nexpected directories: {expected_directories:?}\nactual directories: {directories:?}\nexpected files: {expected_files:?}\nactual files: {files:?}"
        );
    }
}

fn collect_tree(
    root: &Path,
    directory: &Path,
    directories: &mut Vec<PathBuf>,
    files: &mut Vec<PathBuf>,
) {
    for entry in fs::read_dir(directory)
        .unwrap_or_else(|error| panic!("read native snapshot {}: {error}", directory.display()))
    {
        let entry = entry.unwrap_or_else(|error| {
            panic!(
                "read native snapshot entry in {}: {error}",
                directory.display()
            )
        });
        let path = entry.path();
        let relative = path
            .strip_prefix(root)
            .expect("snapshot entry must remain under its root")
            .to_path_buf();
        let file_type = entry
            .file_type()
            .unwrap_or_else(|error| panic!("inspect snapshot entry {}: {error}", path.display()));
        if file_type.is_symlink() {
            panic!(
                "native snapshot may not contain symlinks: {}",
                path.display()
            );
        }
        if file_type.is_dir() {
            directories.push(relative);
            collect_tree(root, &path, directories, files);
        } else if file_type.is_file() {
            files.push(relative);
        } else {
            panic!(
                "native snapshot may contain only directories and regular files: {}",
                path.display()
            );
        }
    }
}

fn reverify_sources(inputs: &[VerifiedInput]) {
    for input in inputs {
        let current = read_verified_file(input.identity, &input.source);
        if current != input.bytes {
            panic!("{} changed after snapshotting", input.identity.label);
        }
    }
}

fn reverify_snapshot(snapshot: &Path, inputs: &[VerifiedInput]) {
    verify_closed_snapshot(snapshot);
    verify_snapshot_modes(snapshot);
    for input in inputs {
        let copied =
            read_verified_file(input.identity, &snapshot.join(input.identity.snapshot_path));
        if copied != input.bytes {
            panic!(
                "verified snapshot bytes drifted for {}",
                input.identity.label
            );
        }
    }
}

fn sha256_bytes(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

fn emit_reviewed_linux_link_contract(lib_dir: &Path) {
    println!("cargo:rustc-link-search=native={}", lib_dir.display());
    println!("cargo:rustc-link-lib=static=avif");
    println!("cargo:rustc-link-lib=static=aom");
    println!("cargo:rustc-link-lib=static=dav1d");
    println!("cargo:rustc-link-lib=dylib=m");
}

fn identity_for(snapshot_path: &str) -> &'static FileIdentity {
    FILE_IDENTITIES
        .iter()
        .find(|identity| identity.snapshot_path == snapshot_path)
        .unwrap_or_else(|| panic!("missing reviewed identity for {snapshot_path}"))
}

fn tool_identity_for(name: &str) -> &'static FileIdentity {
    TOOL_IDENTITIES
        .iter()
        .find(|identity| identity.snapshot_path == name)
        .unwrap_or_else(|| panic!("missing reviewed tool identity for {name}"))
}
