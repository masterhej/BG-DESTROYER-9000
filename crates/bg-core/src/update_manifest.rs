//! Opt-in update channel manifest types and Ed25519 signature verification.

use ed25519_dalek::{Signature, Verifier, VerifyingKey};
use serde::{Deserialize, Serialize};

use crate::{Semver, SemverError};

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct UpdateManifest {
    pub schema_version: u8,
    pub channel: String,
    pub version: String,
    pub published_at: String,
    pub release_notes: String,
    pub rollback_guidance: String,
    pub artifacts: Vec<UpdateArtifact>,
    pub signature: Option<String>,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct UnsignedUpdateManifest<'a> {
    schema_version: u8,
    channel: &'a str,
    version: &'a str,
    published_at: &'a str,
    release_notes: &'a str,
    rollback_guidance: &'a str,
    artifacts: &'a [UpdateArtifact],
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct UpdateArtifact {
    pub target: String,
    pub url: String,
    pub sha256: String,
    pub size_bytes: u64,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum UpdateComparison {
    Upgrade,
    Same,
    Downgrade,
}

#[derive(Debug, thiserror::Error)]
pub enum UpdateManifestError {
    #[error("update manifest version is unsupported")]
    UnsupportedSchema,
    #[error("update channel is invalid")]
    InvalidChannel,
    #[error("update manifest is missing release metadata")]
    MissingReleaseMetadata,
    #[error("update manifest must include rollback guidance")]
    MissingRollbackGuidance,
    #[error("update manifest must list at least one artifact")]
    MissingArtifacts,
    #[error("update artifact target and url are required")]
    InvalidArtifact,
    #[error("update artifact sha256 is invalid")]
    InvalidArtifactHash,
    #[error("update artifact size must be positive")]
    InvalidArtifactSize,
    #[error("update manifest signature is required")]
    MissingSignature,
    #[error("update manifest signature is invalid")]
    InvalidSignature,
    #[error("update signing public key is invalid")]
    InvalidPublicKey,
    #[error("{0}")]
    Version(#[from] SemverError),
    #[error("update manifest JSON is invalid: {0}")]
    Json(#[from] serde_json::Error),
}

impl UpdateManifest {
    pub fn validate(&self) -> Result<Semver, UpdateManifestError> {
        if self.schema_version != 1 {
            return Err(UpdateManifestError::UnsupportedSchema);
        }
        if self.channel.is_empty() || self.channel.len() > 32 {
            return Err(UpdateManifestError::InvalidChannel);
        }
        if self.published_at.is_empty() || self.release_notes.is_empty() {
            return Err(UpdateManifestError::MissingReleaseMetadata);
        }
        if self.rollback_guidance.is_empty() {
            return Err(UpdateManifestError::MissingRollbackGuidance);
        }
        if self.artifacts.is_empty() {
            return Err(UpdateManifestError::MissingArtifacts);
        }
        for artifact in &self.artifacts {
            if artifact.target.is_empty() || artifact.url.is_empty() {
                return Err(UpdateManifestError::InvalidArtifact);
            }
            if artifact.sha256.len() != 64
                || !artifact.sha256.bytes().all(|byte| byte.is_ascii_hexdigit())
            {
                return Err(UpdateManifestError::InvalidArtifactHash);
            }
            if artifact.size_bytes == 0 {
                return Err(UpdateManifestError::InvalidArtifactSize);
            }
        }
        Semver::parse(&self.version).map_err(UpdateManifestError::from)
    }

    pub fn signing_bytes(&self) -> Result<Vec<u8>, serde_json::Error> {
        let unsigned = UnsignedUpdateManifest {
            schema_version: self.schema_version,
            channel: &self.channel,
            version: &self.version,
            published_at: &self.published_at,
            release_notes: &self.release_notes,
            rollback_guidance: &self.rollback_guidance,
            artifacts: &self.artifacts,
        };
        serde_json::to_vec(&unsigned)
    }

    pub fn verify_signature(&self, public_key_hex: &str) -> Result<(), UpdateManifestError> {
        let signature_hex = self
            .signature
            .as_deref()
            .ok_or(UpdateManifestError::MissingSignature)?;
        let public_key = parse_verifying_key(public_key_hex)?;
        let signature = parse_signature(signature_hex)?;
        public_key
            .verify(&self.signing_bytes()?, &signature)
            .map_err(|_| UpdateManifestError::InvalidSignature)
    }

    pub fn validate_signed(&self, public_key_hex: &str) -> Result<Semver, UpdateManifestError> {
        self.validate()?;
        self.verify_signature(public_key_hex)?;
        Semver::parse(&self.version).map_err(UpdateManifestError::from)
    }

    pub fn compare_to_installed(
        &self,
        installed: &Semver,
    ) -> Result<UpdateComparison, SemverError> {
        let offered = Semver::parse(&self.version)?;
        Ok(match offered.cmp_precedence(installed) {
            std::cmp::Ordering::Greater => UpdateComparison::Upgrade,
            std::cmp::Ordering::Equal => UpdateComparison::Same,
            std::cmp::Ordering::Less => UpdateComparison::Downgrade,
        })
    }

    pub fn artifact_for_target(&self, target: &str) -> Option<&UpdateArtifact> {
        self.artifacts
            .iter()
            .find(|artifact| artifact.target == target)
    }
}

pub fn parse_update_manifest(bytes: &[u8]) -> Result<UpdateManifest, UpdateManifestError> {
    serde_json::from_slice(bytes).map_err(UpdateManifestError::from)
}

fn parse_verifying_key(public_key_hex: &str) -> Result<VerifyingKey, UpdateManifestError> {
    let trimmed = public_key_hex.trim();
    let bytes = decode_hex(trimmed).map_err(|_| UpdateManifestError::InvalidPublicKey)?;
    let array: [u8; 32] = bytes
        .try_into()
        .map_err(|_| UpdateManifestError::InvalidPublicKey)?;
    VerifyingKey::from_bytes(&array).map_err(|_| UpdateManifestError::InvalidPublicKey)
}

fn parse_signature(signature_hex: &str) -> Result<Signature, UpdateManifestError> {
    let bytes =
        decode_hex(signature_hex.trim()).map_err(|_| UpdateManifestError::InvalidSignature)?;
    let array: [u8; 64] = bytes
        .try_into()
        .map_err(|_| UpdateManifestError::InvalidSignature)?;
    Ok(Signature::from_bytes(&array))
}

fn decode_hex(value: &str) -> Result<Vec<u8>, ()> {
    if !value.len().is_multiple_of(2) || value.bytes().any(|byte| !byte.is_ascii_hexdigit()) {
        return Err(());
    }
    (0..value.len())
        .step_by(2)
        .map(|index| u8::from_str_radix(&value[index..index + 2], 16).map_err(|_| ()))
        .collect()
}

#[cfg(test)]
mod tests {
    use ed25519_dalek::{Signer, SigningKey};

    use super::*;

    fn sample_manifest(version: &str) -> UpdateManifest {
        UpdateManifest {
            schema_version: 1,
            channel: "stable".to_owned(),
            version: version.to_owned(),
            published_at: "2026-08-27T00:00:00Z".to_owned(),
            release_notes: "Example release notes.".to_owned(),
            rollback_guidance: "Reinstall the previous signed package from your download folder."
                .to_owned(),
            artifacts: vec![UpdateArtifact {
                target: "linux-x64".to_owned(),
                url: "https://example.invalid/bg-destroyer-9000_0.2.0_amd64.AppImage".to_owned(),
                sha256: "a".repeat(64),
                size_bytes: 1024,
            }],
            signature: None,
        }
    }

    fn test_signing_key() -> SigningKey {
        SigningKey::from_bytes(&[
            0x9d, 0x61, 0xb1, 0x9d, 0xef, 0xfd, 0x5a, 0x60, 0xba, 0x84, 0x4a, 0xf4, 0x92, 0xec,
            0x2c, 0xc4, 0x48, 0x44, 0x99, 0x2f, 0x0d, 0x88, 0x3e, 0xad, 0x2a, 0xee, 0x05, 0x45,
            0x8d, 0x35, 0x22, 0x15,
        ])
    }

    fn sign_manifest(manifest: &mut UpdateManifest, signing_key: &SigningKey) {
        let payload = manifest.signing_bytes().expect("signing bytes");
        let signature = signing_key.sign(&payload);
        manifest.signature = Some(hex::encode(signature.to_bytes()));
    }

    #[test]
    fn rejects_malformed_manifest_versions() {
        let mut manifest = sample_manifest("not-a-version");
        assert!(manifest.validate().is_err());
        manifest.version = "1.0.0".to_owned();
        manifest.validate().expect("valid manifest");
    }

    #[test]
    fn compares_prerelease_versions_against_installed_release() {
        let installed = Semver::parse("1.0.0").expect("installed");
        let beta = sample_manifest("1.1.0-beta.1");
        assert_eq!(
            beta.compare_to_installed(&installed).expect("compare"),
            UpdateComparison::Upgrade
        );
        let downgrade = sample_manifest("0.9.9");
        assert_eq!(
            downgrade.compare_to_installed(&installed).expect("compare"),
            UpdateComparison::Downgrade
        );
    }

    #[test]
    fn signed_manifest_round_trips_verification() {
        let signing_key = test_signing_key();
        let public_key_hex = hex::encode(signing_key.verifying_key().to_bytes());
        let mut manifest = sample_manifest("0.2.0");
        sign_manifest(&mut manifest, &signing_key);
        manifest
            .validate_signed(&public_key_hex)
            .expect("signed manifest");
    }

    #[test]
    fn rejects_tampered_signed_manifest() {
        let signing_key = test_signing_key();
        let public_key_hex = hex::encode(signing_key.verifying_key().to_bytes());
        let mut manifest = sample_manifest("0.2.0");
        sign_manifest(&mut manifest, &signing_key);
        manifest.release_notes.push('!');
        assert!(manifest.verify_signature(&public_key_hex).is_err());
    }
}
