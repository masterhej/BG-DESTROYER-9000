//! User-initiated update manifest fetch and verification.

use bg_core::{
    Semver, UpdateComparison, UpdateManifest, UpdateManifestError, parse_update_manifest,
};
use reqwest::blocking::Client;
use serde::Serialize;

pub const UPDATE_MANIFEST_URL: &str = "https://raw.githubusercontent.com/masterhej/BG-DESTROYER-9000/main/releases/stable-update-manifest.json";
pub const MAX_UPDATE_MANIFEST_BYTES: usize = 64 * 1024;
pub const UPDATE_SIGNING_PUBLIC_KEY_HEX: &str =
    include_str!("../../../../releases/update-signing-public-key.hex");

#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct UpdateCheckResult {
    pub status: UpdateCheckStatus,
    pub installed_version: String,
    pub offered_version: Option<String>,
    pub channel: Option<String>,
    pub release_notes: Option<String>,
    pub rollback_guidance: Option<String>,
    pub artifact_url: Option<String>,
    pub artifact_sha256: Option<String>,
    pub artifact_size_bytes: Option<u64>,
    pub manifest_url: String,
    pub error: Option<String>,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum UpdateCheckStatus {
    UpToDate,
    UpgradeAvailable,
    DowngradeOffered,
    Error,
}

pub fn current_release_target() -> &'static str {
    if cfg!(all(target_os = "linux", target_arch = "x86_64")) {
        "linux-x64"
    } else if cfg!(all(target_os = "windows", target_arch = "x86_64")) {
        "windows-x64"
    } else if cfg!(all(target_os = "macos", target_arch = "aarch64")) {
        "macos-arm64"
    } else if cfg!(all(target_os = "macos", target_arch = "x86_64")) {
        "macos-x64"
    } else {
        "unsupported"
    }
}

pub fn fetch_signed_update_manifest() -> Result<UpdateManifest, String> {
    let client = Client::builder()
        .https_only(true)
        .timeout(std::time::Duration::from_secs(30))
        .build()
        .map_err(|error| format!("could not create update client: {error}"))?;
    let response = client
        .get(UPDATE_MANIFEST_URL)
        .send()
        .map_err(|error| format!("could not fetch update manifest: {error}"))?;
    if !response.status().is_success() {
        return Err(format!(
            "update manifest request failed with status {}",
            response.status()
        ));
    }
    let bytes = response
        .bytes()
        .map_err(|error| format!("could not read update manifest: {error}"))?;
    if bytes.len() > MAX_UPDATE_MANIFEST_BYTES {
        return Err("update manifest exceeds the allowed size".to_owned());
    }
    let manifest = parse_update_manifest(&bytes).map_err(map_manifest_error)?;
    manifest
        .validate_signed(UPDATE_SIGNING_PUBLIC_KEY_HEX.trim())
        .map_err(map_manifest_error)?;
    Ok(manifest)
}

pub fn evaluate_update_check(installed_version: &str) -> UpdateCheckResult {
    let installed = match Semver::parse(installed_version) {
        Ok(version) => version,
        Err(error) => {
            return UpdateCheckResult {
                status: UpdateCheckStatus::Error,
                installed_version: installed_version.to_owned(),
                offered_version: None,
                channel: None,
                release_notes: None,
                rollback_guidance: None,
                artifact_url: None,
                artifact_sha256: None,
                artifact_size_bytes: None,
                manifest_url: UPDATE_MANIFEST_URL.to_owned(),
                error: Some(error.to_string()),
            };
        }
    };

    let manifest = match fetch_signed_update_manifest() {
        Ok(manifest) => manifest,
        Err(error) => {
            return UpdateCheckResult {
                status: UpdateCheckStatus::Error,
                installed_version: installed_version.to_owned(),
                offered_version: None,
                channel: None,
                release_notes: None,
                rollback_guidance: None,
                artifact_url: None,
                artifact_sha256: None,
                artifact_size_bytes: None,
                manifest_url: UPDATE_MANIFEST_URL.to_owned(),
                error: Some(error),
            };
        }
    };

    let comparison = match manifest.compare_to_installed(&installed) {
        Ok(comparison) => comparison,
        Err(error) => {
            return UpdateCheckResult {
                status: UpdateCheckStatus::Error,
                installed_version: installed_version.to_owned(),
                offered_version: Some(manifest.version),
                channel: Some(manifest.channel),
                release_notes: None,
                rollback_guidance: None,
                artifact_url: None,
                artifact_sha256: None,
                artifact_size_bytes: None,
                manifest_url: UPDATE_MANIFEST_URL.to_owned(),
                error: Some(error.to_string()),
            };
        }
    };

    let target = current_release_target();
    let artifact = manifest.artifact_for_target(target).cloned();
    let offered_version = manifest.version.clone();
    let channel = manifest.channel.clone();
    let release_notes = manifest.release_notes.clone();
    let rollback_guidance = manifest.rollback_guidance.clone();
    let base = UpdateCheckResult {
        installed_version: installed_version.to_owned(),
        offered_version: Some(offered_version),
        channel: Some(channel),
        release_notes: Some(release_notes),
        rollback_guidance: Some(rollback_guidance),
        artifact_url: artifact.as_ref().map(|entry| entry.url.clone()),
        artifact_sha256: artifact.as_ref().map(|entry| entry.sha256.clone()),
        artifact_size_bytes: artifact.map(|entry| entry.size_bytes),
        manifest_url: UPDATE_MANIFEST_URL.to_owned(),
        error: None,
        status: UpdateCheckStatus::UpToDate,
    };

    match comparison {
        UpdateComparison::Same => UpdateCheckResult {
            status: UpdateCheckStatus::UpToDate,
            ..base
        },
        UpdateComparison::Upgrade => UpdateCheckResult {
            status: UpdateCheckStatus::UpgradeAvailable,
            ..base
        },
        UpdateComparison::Downgrade => UpdateCheckResult {
            status: UpdateCheckStatus::DowngradeOffered,
            error: Some(
                "The published manifest is older than this installation; keep your current build."
                    .to_owned(),
            ),
            ..base
        },
    }
}

fn map_manifest_error(error: UpdateManifestError) -> String {
    error.to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn maps_release_target_for_current_platform() {
        let expected = if cfg!(all(target_os = "linux", target_arch = "x86_64")) {
            "linux-x64"
        } else if cfg!(all(target_os = "windows", target_arch = "x86_64")) {
            "windows-x64"
        } else if cfg!(all(target_os = "macos", target_arch = "aarch64")) {
            "macos-arm64"
        } else if cfg!(all(target_os = "macos", target_arch = "x86_64")) {
            "macos-x64"
        } else {
            "unknown"
        };
        assert_eq!(current_release_target(), expected);
    }

    #[test]
    fn embedded_update_public_key_is_valid_ed25519_hex() {
        let trimmed = UPDATE_SIGNING_PUBLIC_KEY_HEX.trim();
        assert_eq!(trimmed.len(), 64);
        assert!(trimmed.bytes().all(|byte| byte.is_ascii_hexdigit()));
        let sample = bg_core::UpdateManifest {
            schema_version: 1,
            channel: "stable".to_owned(),
            version: "0.1.0".to_owned(),
            published_at: "2026-12-18T00:00:00Z".to_owned(),
            release_notes: "Initial release.".to_owned(),
            rollback_guidance: "Reinstall the previous package.".to_owned(),
            artifacts: vec![bg_core::UpdateArtifact {
                target: "linux-x64".to_owned(),
                url: "https://github.com/masterhej/BG-DESTROYER-9000/releases/tag/v0.1.0"
                    .to_owned(),
                sha256: "a".repeat(64),
                size_bytes: 1024,
            }],
            signature: Some("0".repeat(128)),
        };
        assert!(matches!(
            sample.verify_signature(trimmed),
            Err(UpdateManifestError::InvalidSignature)
        ));
    }
}
