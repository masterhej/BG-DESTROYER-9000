use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};
use std::env;
use std::ffi::OsString;
use std::fs::{self, OpenOptions};
use std::io::{self, Read, Write};
#[cfg(unix)]
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};

const ENABLE_VALUE: &str = "qualification-only";
const DECODER_ONLY_PROFILE: &str = "decoder-only-v1";
const COMBINED_PROFILE: &str = "combined-candidate-v1";
const LIBAVIF_VERSION: &str = "1.4.2";
const DAV1D_VERSION: &str = "1.5.3";
const AOM_VERSION: &str = "3.14.1";
const LINUX_TARGET: &str = "x86_64-unknown-linux-gnu";
const VERIFIED_SNAPSHOT_NAME: &str = "verified-native-decoder-v2";

const DECODER_ONLY_LIBAVIF: FileIdentity = FileIdentity {
    label: "decoder-only libavif static archive",
    snapshot_path: "lib/libavif.a",
    bytes: 447_034,
    sha256: "72e4b44c1b95fbdcc459f9d98a169828037805d3a4835a467d0c06dddfdd98b0",
};

const COMBINED_LIBAVIF: FileIdentity = FileIdentity {
    label: "combined-candidate libavif static archive",
    snapshot_path: "lib/libavif.a",
    bytes: 468_228,
    sha256: "d5833a0d282d5b6c3439b9b834c26de3e0368e84eacaa841d7b5981caac6a9d7",
};

const COMMON_IDENTITIES: &[FileIdentity] = &[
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
        label: "libavif avif_cxx.h",
        snapshot_path: "include/avif/avif_cxx.h",
        bytes: 1_446,
        sha256: "588682afa247f3f39204569c0b9580337e4b9407d2fbba281340e80bb772d718",
    },
    FileIdentity {
        label: "dav1d common.h",
        snapshot_path: "include/dav1d/common.h",
        bytes: 3_258,
        sha256: "62bcebef397d127de595d24164730a026670a3428303f809aed59f7aa26175a6",
    },
    FileIdentity {
        label: "dav1d data.h",
        snapshot_path: "include/dav1d/data.h",
        bytes: 4_488,
        sha256: "283e79ba35c3f90083d68f729a82a3d3625945c0776de5e87b4c081f0296a529",
    },
    FileIdentity {
        label: "dav1d dav1d.h",
        snapshot_path: "include/dav1d/dav1d.h",
        bytes: 12_659,
        sha256: "dbc211a0f5480d8c38877dc18380fbd7cd6bb8375ac49a599e0c6e5f5e3ae15e",
    },
    FileIdentity {
        label: "dav1d headers.h",
        snapshot_path: "include/dav1d/headers.h",
        bytes: 14_339,
        sha256: "3349f02ca7ebc5a09d9a623f83b820769903f86313638a9277b930cdd8071fe8",
    },
    FileIdentity {
        label: "dav1d picture.h",
        snapshot_path: "include/dav1d/picture.h",
        bytes: 6_013,
        sha256: "66680595e5c6686395073ce55a5dc123369daa7d2f2a0c6df9a13ce8cfb57e17",
    },
    FileIdentity {
        label: "dav1d version.h",
        snapshot_path: "include/dav1d/version.h",
        bytes: 1_890,
        sha256: "ee63fe5d8bba3a84ed9e57360ea593dbd81c7e9b731e2e02ca2724f813b89fdd",
    },
    FileIdentity {
        label: "decoder C shim",
        snapshot_path: "native/avif_shim.c",
        bytes: 9_927,
        sha256: "3c5ac7b2d6e9ae548dcc85156d3870444533688e7228334cbbb1745957ac50c9",
    },
    FileIdentity {
        label: "decoder C shim header",
        snapshot_path: "native/avif_shim.h",
        bytes: 2_552,
        sha256: "9c561678f008393b6033d38f68149f4d57c2abc1aba789a7ccd850c6b1631ce1",
    },
];

const AOM_IDENTITIES: &[FileIdentity] = &[
    FileIdentity {
        label: "libaom static archive",
        snapshot_path: "lib/libaom.a",
        bytes: 7_372_012,
        sha256: "9a1c2a1f763ad7eb9f874895142a514998bd40ca75b5b3dc2820d3a217a901d4",
    },
    FileIdentity {
        label: "libaom aom.h",
        snapshot_path: "include/aom/aom.h",
        bytes: 3_874,
        sha256: "b25cc7277ade68ba9c43903c0139b8aad081a301d085f48390439ce6ebe76982",
    },
    FileIdentity {
        label: "libaom aom_codec.h",
        snapshot_path: "include/aom/aom_codec.h",
        bytes: 21_326,
        sha256: "2771dcd2e2250a130821b5742cf188109487784b032f1c3500650cf587809f82",
    },
    FileIdentity {
        label: "libaom aom_encoder.h",
        snapshot_path: "include/aom/aom_encoder.h",
        bytes: 42_971,
        sha256: "34a6d979603210ee8bf8294a195dcb88973c6f7a9f35f26ae4ce87432f208101",
    },
    FileIdentity {
        label: "libaom aom_ext_ratectrl.h",
        snapshot_path: "include/aom/aom_ext_ratectrl.h",
        bytes: 21_346,
        sha256: "09b15d7e82d923395138ab15e9f75ba75f367be4df6450676774ddcca189edda",
    },
    FileIdentity {
        label: "libaom aom_external_partition.h",
        snapshot_path: "include/aom/aom_external_partition.h",
        bytes: 17_889,
        sha256: "72ca704022a62957beb25026d919a639cfdf5049fe3fae813980691d529bdc5f",
    },
    FileIdentity {
        label: "libaom aom_frame_buffer.h",
        snapshot_path: "include/aom/aom_frame_buffer.h",
        bytes: 3_327,
        sha256: "33393bcc818b2d0c22526515b875d14a74417d29b4e8580b760469c265007ee2",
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
        label: "libaom aom_tpl.h",
        snapshot_path: "include/aom/aom_tpl.h",
        bytes: 3_033,
        sha256: "d2208af44329448424947d8ebd17f0f7f0a06ecc09560de0d94fb727846bf18c",
    },
    FileIdentity {
        label: "libaom aomcx.h",
        snapshot_path: "include/aom/aomcx.h",
        bytes: 81_279,
        sha256: "08c695dbeb795743eeaaf99c5923cc60986e773620cce14c67f2c22677f58dda",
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

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum Profile {
    DecoderOnly,
    CombinedCandidate,
}

impl Profile {
    fn parse(value: &str) -> Self {
        match value {
            DECODER_ONLY_PROFILE => Self::DecoderOnly,
            COMBINED_PROFILE => Self::CombinedCandidate,
            _ => panic!(
                "BG_DESTROYER_AVIF_DECODE_PROFILE must be exactly {DECODER_ONLY_PROFILE} or \
                 {COMBINED_PROFILE}; got {value:?}"
            ),
        }
    }

    const fn name(self) -> &'static str {
        match self {
            Self::DecoderOnly => DECODER_ONLY_PROFILE,
            Self::CombinedCandidate => COMBINED_PROFILE,
        }
    }

    const fn libavif_identity(self) -> &'static FileIdentity {
        match self {
            Self::DecoderOnly => &DECODER_ONLY_LIBAVIF,
            Self::CombinedCandidate => &COMBINED_LIBAVIF,
        }
    }

    const fn includes_aom(self) -> bool {
        matches!(self, Self::CombinedCandidate)
    }
}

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
        "BG_DESTROYER_AVIF_NATIVE",
        "BG_DESTROYER_AVIF_DECODE_PROFILE",
        "BG_DESTROYER_AVIF_LIBAVIF_INCLUDE_DIR",
        "BG_DESTROYER_AVIF_DAV1D_INCLUDE_DIR",
        "BG_DESTROYER_AVIF_AOM_INCLUDE_DIR",
        "BG_DESTROYER_AVIF_LIBAVIF_STATIC",
        "BG_DESTROYER_AVIF_DAV1D_STATIC",
        "BG_DESTROYER_AVIF_AOM_STATIC",
        "BG_DESTROYER_AVIF_DECODE_CC",
        "BG_DESTROYER_AVIF_DECODE_AR",
        "BG_DESTROYER_AVIF_DECODE_RANLIB",
        "HOST",
        "TARGET",
    ] {
        println!("cargo:rerun-if-env-changed={name}");
    }
    println!("cargo:rerun-if-changed=native/avif_shim.c");
    println!("cargo:rerun-if-changed=native/avif_shim.h");

    let enabled = env::var("BG_DESTROYER_AVIF_NATIVE").unwrap_or_default();
    if enabled != ENABLE_VALUE {
        panic!(
            "qualification-only native build is disabled; set \
             BG_DESTROYER_AVIF_NATIVE={ENABLE_VALUE}, select an explicit decode profile, and \
             provide every reviewed native input"
        );
    }

    require_linux_host_and_target();
    reject_ambient_pkg_config();
    reject_ambient_native_build_controls();

    let profile = Profile::parse(
        &env::var("BG_DESTROYER_AVIF_DECODE_PROFILE")
            .unwrap_or_else(|_| panic!("BG_DESTROYER_AVIF_DECODE_PROFILE is required")),
    );
    reject_irrelevant_profile_inputs(profile);

    let manifest =
        required_canonical_directory("CARGO_MANIFEST_DIR", env::var_os("CARGO_MANIFEST_DIR"));
    let libavif_include = required_canonical_directory(
        "BG_DESTROYER_AVIF_LIBAVIF_INCLUDE_DIR",
        env::var_os("BG_DESTROYER_AVIF_LIBAVIF_INCLUDE_DIR"),
    );
    let dav1d_include = required_canonical_directory(
        "BG_DESTROYER_AVIF_DAV1D_INCLUDE_DIR",
        env::var_os("BG_DESTROYER_AVIF_DAV1D_INCLUDE_DIR"),
    );
    let aom_include = profile.includes_aom().then(|| {
        required_canonical_directory(
            "BG_DESTROYER_AVIF_AOM_INCLUDE_DIR",
            env::var_os("BG_DESTROYER_AVIF_AOM_INCLUDE_DIR"),
        )
    });
    let libavif_archive = required_canonical_file(
        "BG_DESTROYER_AVIF_LIBAVIF_STATIC",
        env::var_os("BG_DESTROYER_AVIF_LIBAVIF_STATIC"),
        "libavif.a",
    );
    let dav1d_archive = required_canonical_file(
        "BG_DESTROYER_AVIF_DAV1D_STATIC",
        env::var_os("BG_DESTROYER_AVIF_DAV1D_STATIC"),
        "libdav1d.a",
    );
    let aom_archive = profile.includes_aom().then(|| {
        required_canonical_file(
            "BG_DESTROYER_AVIF_AOM_STATIC",
            env::var_os("BG_DESTROYER_AVIF_AOM_STATIC"),
            "libaom.a",
        )
    });
    let compiler_path = required_canonical_file(
        "BG_DESTROYER_AVIF_DECODE_CC",
        env::var_os("BG_DESTROYER_AVIF_DECODE_CC"),
        "gcc",
    );
    let archiver_path = required_canonical_file(
        "BG_DESTROYER_AVIF_DECODE_AR",
        env::var_os("BG_DESTROYER_AVIF_DECODE_AR"),
        "ar",
    );
    let ranlib_path = required_canonical_file(
        "BG_DESTROYER_AVIF_DECODE_RANLIB",
        env::var_os("BG_DESTROYER_AVIF_DECODE_RANLIB"),
        "ranlib",
    );

    let verified_tools = vec![
        verify_tool("gcc", compiler_path),
        verify_tool("ar", archiver_path),
        verify_tool("ranlib", ranlib_path),
    ];

    let identities = profile_identities(profile);
    let mut include_roots = vec![libavif_include.as_path(), dav1d_include.as_path()];
    if let Some(root) = aom_include.as_deref() {
        include_roots.push(root);
    }
    include_roots.sort();
    include_roots.dedup();
    verify_closed_include_roots(&include_roots, &identities);
    for identity in identities
        .iter()
        .filter(|identity| identity.snapshot_path.starts_with("include/"))
    {
        reject_header_shadow(identity.snapshot_path, &include_roots);
    }

    let mut sources = vec![
        SourceInput {
            identity: profile.libavif_identity(),
            path: libavif_archive,
        },
        source("lib/libdav1d.a", dav1d_archive, &identities),
    ];
    sources.extend(header_sources(
        "include/avif/",
        &libavif_include,
        &identities,
    ));
    sources.extend(header_sources(
        "include/dav1d/",
        &dav1d_include,
        &identities,
    ));
    sources.push(source(
        "native/avif_shim.c",
        manifest.join("native/avif_shim.c"),
        &identities,
    ));
    sources.push(source(
        "native/avif_shim.h",
        manifest.join("native/avif_shim.h"),
        &identities,
    ));
    if let (Some(root), Some(archive)) = (aom_include.as_ref(), aom_archive) {
        sources.push(source("lib/libaom.a", archive, &identities));
        sources.extend(header_sources("include/aom/", root, &identities));
    }
    sources.sort_by_key(|source| source.identity.snapshot_path);
    if sources.len() != identities.len() {
        panic!(
            "reviewed source count disagrees with profile {}: expected {}, got {}",
            profile.name(),
            identities.len(),
            sources.len()
        );
    }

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
        .file(snapshot.join("native/avif_shim.c"))
        .warnings(true)
        .extra_warnings(true)
        .warnings_into_errors(true)
        .define("BG_EXPECTED_AVIF_VERSION", Some("1040200"))
        .include(snapshot.join("include"));
    native.compile("bg_avif_qualification_shim");

    reverify_sources(&verified_tools);
    reverify_sources(&verified);
    reverify_snapshot(&snapshot, &verified);
    emit_reviewed_linux_link_contract(profile, &snapshot.join("lib"));
    emit_embedded_identities(profile, &identities);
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

fn reject_irrelevant_profile_inputs(profile: Profile) {
    if profile.includes_aom() {
        return;
    }
    let present = [
        "BG_DESTROYER_AVIF_AOM_INCLUDE_DIR",
        "BG_DESTROYER_AVIF_AOM_STATIC",
    ]
    .into_iter()
    .filter(|name| env::var_os(name).is_some())
    .collect::<Vec<_>>();
    if !present.is_empty() {
        panic!(
            "profile {} forbids combined-stack inputs: {}",
            profile.name(),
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

fn profile_identities(profile: Profile) -> Vec<&'static FileIdentity> {
    let mut identities = vec![profile.libavif_identity()];
    identities.extend(COMMON_IDENTITIES);
    if profile.includes_aom() {
        identities.extend(AOM_IDENTITIES);
    }
    identities.sort_by_key(|identity| identity.snapshot_path);
    let mut paths = identities
        .iter()
        .map(|identity| identity.snapshot_path)
        .collect::<Vec<_>>();
    paths.dedup();
    if paths.len() != identities.len() {
        panic!("profile {} contains duplicate input paths", profile.name());
    }
    identities
}

fn verify_closed_include_roots(roots: &[&Path], identities: &[&FileIdentity]) {
    let mut expected_by_root: BTreeMap<PathBuf, BTreeSet<PathBuf>> = BTreeMap::new();
    for identity in identities
        .iter()
        .filter(|identity| identity.snapshot_path.starts_with("include/"))
    {
        let relative = Path::new(identity.snapshot_path)
            .strip_prefix("include")
            .expect("header identity must be under include");
        let root = roots
            .iter()
            .find(|root| root.join(relative).exists())
            .unwrap_or_else(|| {
                panic!(
                    "no explicit include root contains reviewed header {}",
                    identity.snapshot_path
                )
            });
        expected_by_root
            .entry((*root).to_path_buf())
            .or_default()
            .insert(relative.to_path_buf());
    }
    for root in roots {
        let expected = expected_by_root.get(*root).unwrap_or_else(|| {
            panic!(
                "explicit include root contributes no reviewed header: {}",
                root.display()
            )
        });
        let mut directories = Vec::new();
        let mut files = Vec::new();
        collect_tree(root, root, &mut directories, &mut files);
        files.sort();
        let expected_files = expected.iter().cloned().collect::<Vec<_>>();
        if files != expected_files {
            panic!(
                "include root is not a closed reviewed tree: {}\nexpected files: {expected_files:?}\nactual files: {files:?}",
                root.display()
            );
        }
        let expected_directories = expected_parent_directories(&expected_files);
        directories.sort();
        if directories != expected_directories {
            panic!(
                "include root has unreviewed directories: {}\nexpected: {expected_directories:?}\nactual: {directories:?}",
                root.display()
            );
        }
    }
}

fn reject_header_shadow(relative: &str, roots: &[&Path]) {
    let relative = Path::new(relative)
        .strip_prefix("include")
        .expect("reviewed header must be under include");
    let matches = roots
        .iter()
        .filter_map(|root| {
            let candidate = root.join(relative);
            match fs::symlink_metadata(&candidate) {
                Ok(_) => Some(candidate),
                Err(error) if error.kind() == io::ErrorKind::NotFound => None,
                Err(error) => panic!(
                    "inspect possible header shadow {}: {error}",
                    candidate.display()
                ),
            }
        })
        .collect::<Vec<_>>();
    if matches.len() != 1 {
        panic!(
            "header {} must resolve from exactly one explicit root: {matches:?}",
            relative.display()
        );
    }
}

fn source(snapshot_path: &str, path: PathBuf, identities: &[&'static FileIdentity]) -> SourceInput {
    let identity = identities
        .iter()
        .copied()
        .find(|identity| identity.snapshot_path == snapshot_path)
        .unwrap_or_else(|| panic!("missing reviewed identity for {snapshot_path}"));
    SourceInput { identity, path }
}

fn header_sources(
    prefix: &str,
    root: &Path,
    identities: &[&'static FileIdentity],
) -> Vec<SourceInput> {
    identities
        .iter()
        .copied()
        .filter(|identity| identity.snapshot_path.starts_with(prefix))
        .map(|identity| {
            let relative = Path::new(identity.snapshot_path)
                .strip_prefix("include")
                .expect("header identity must be under include");
            SourceInput {
                identity,
                path: root.join(relative),
            }
        })
        .collect()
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

    verify_closed_snapshot(&snapshot, inputs);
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

fn verify_closed_snapshot(snapshot: &Path, inputs: &[VerifiedInput]) {
    let mut directories = Vec::new();
    let mut files = Vec::new();
    collect_tree(snapshot, snapshot, &mut directories, &mut files);
    directories.sort();
    files.sort();

    let mut expected_files = inputs
        .iter()
        .map(|input| PathBuf::from(input.identity.snapshot_path))
        .collect::<Vec<_>>();
    expected_files.sort();
    let expected_directories = expected_parent_directories(&expected_files);
    if directories != expected_directories || files != expected_files {
        panic!(
            "verified native snapshot is not closed\nexpected directories: {expected_directories:?}\nactual directories: {directories:?}\nexpected files: {expected_files:?}\nactual files: {files:?}"
        );
    }
}

fn expected_parent_directories(files: &[PathBuf]) -> Vec<PathBuf> {
    let mut directories = BTreeSet::new();
    for file in files {
        let mut parent = file.parent();
        while let Some(path) = parent {
            if path.as_os_str().is_empty() {
                break;
            }
            directories.insert(path.to_path_buf());
            parent = path.parent();
        }
    }
    directories.into_iter().collect()
}

fn collect_tree(
    root: &Path,
    directory: &Path,
    directories: &mut Vec<PathBuf>,
    files: &mut Vec<PathBuf>,
) {
    for entry in fs::read_dir(directory)
        .unwrap_or_else(|error| panic!("read native tree {}: {error}", directory.display()))
    {
        let entry = entry.unwrap_or_else(|error| {
            panic!("read native tree entry in {}: {error}", directory.display())
        });
        let path = entry.path();
        let relative = path
            .strip_prefix(root)
            .expect("tree entry must remain under its root")
            .to_path_buf();
        let file_type = entry.file_type().unwrap_or_else(|error| {
            panic!("inspect native tree entry {}: {error}", path.display())
        });
        if file_type.is_symlink() {
            panic!("native tree may not contain symlinks: {}", path.display());
        }
        if file_type.is_dir() {
            directories.push(relative);
            collect_tree(root, &path, directories, files);
        } else if file_type.is_file() {
            files.push(relative);
        } else {
            panic!(
                "native tree may contain only directories and regular files: {}",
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
    verify_closed_snapshot(snapshot, inputs);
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

fn source_input_set_sha256(profile: Profile, identities: &[&FileIdentity]) -> String {
    let mut digest = Sha256::new();
    digest.update(b"bg-destroyer-avif-decoder-native-input-set-v1\0");
    digest.update(profile.name().as_bytes());
    digest.update([0]);
    for identity in identities {
        digest.update(identity.snapshot_path.as_bytes());
        digest.update([0]);
        digest.update(identity.bytes.to_be_bytes());
        digest.update([0]);
        digest.update(identity.sha256.as_bytes());
        digest.update([0]);
    }
    format!("{:x}", digest.finalize())
}

fn emit_reviewed_linux_link_contract(profile: Profile, lib_dir: &Path) {
    println!("cargo:rustc-link-search=native={}", lib_dir.display());
    println!("cargo:rustc-link-lib=static=avif");
    if profile.includes_aom() {
        println!("cargo:rustc-link-lib=static=aom");
    }
    println!("cargo:rustc-link-lib=static=dav1d");
    if profile.includes_aom() {
        println!("cargo:rustc-link-lib=dylib=m");
    } else {
        println!("cargo:rustc-link-lib=dylib=pthread");
        println!("cargo:rustc-link-lib=dylib=dl");
    }
}

fn emit_embedded_identities(profile: Profile, identities: &[&'static FileIdentity]) {
    println!("cargo:rustc-env=BG_AVIF_DECODE_PROFILE={}", profile.name());
    println!("cargo:rustc-env=BG_AVIF_LIBAVIF_VERSION={LIBAVIF_VERSION}");
    println!("cargo:rustc-env=BG_AVIF_DAV1D_VERSION={DAV1D_VERSION}");
    println!(
        "cargo:rustc-env=BG_AVIF_AOM_VERSION={}",
        if profile.includes_aom() {
            AOM_VERSION
        } else {
            ""
        }
    );
    println!(
        "cargo:rustc-env=BG_AVIF_SOURCE_INPUT_SET_SHA256={}",
        source_input_set_sha256(profile, identities)
    );
    println!(
        "cargo:rustc-env=BG_AVIF_LIBAVIF_ARCHIVE_SHA256={}",
        profile.libavif_identity().sha256
    );
    println!(
        "cargo:rustc-env=BG_AVIF_DAV1D_ARCHIVE_SHA256={}",
        identity_for("lib/libdav1d.a", identities).sha256
    );
    println!(
        "cargo:rustc-env=BG_AVIF_AOM_ARCHIVE_SHA256={}",
        identities
            .iter()
            .find(|identity| identity.snapshot_path == "lib/libaom.a")
            .map_or("", |identity| identity.sha256)
    );
    println!(
        "cargo:rustc-env=BG_AVIF_SHIM_C_SHA256={}",
        identity_for("native/avif_shim.c", identities).sha256
    );
    println!(
        "cargo:rustc-env=BG_AVIF_SHIM_HEADER_SHA256={}",
        identity_for("native/avif_shim.h", identities).sha256
    );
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
}

fn identity_for(
    snapshot_path: &str,
    identities: &[&'static FileIdentity],
) -> &'static FileIdentity {
    identities
        .iter()
        .copied()
        .find(|identity| identity.snapshot_path == snapshot_path)
        .unwrap_or_else(|| panic!("missing reviewed identity for {snapshot_path}"))
}

fn tool_identity_for(name: &str) -> &'static FileIdentity {
    TOOL_IDENTITIES
        .iter()
        .find(|identity| identity.snapshot_path == name)
        .unwrap_or_else(|| panic!("missing reviewed tool identity for {name}"))
}
