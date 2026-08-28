//! Strict semantic-version parsing and comparison for the opt-in update channel.

use std::cmp::Ordering;

use thiserror::Error;

#[derive(Debug, Error, PartialEq, Eq)]
pub enum SemverError {
    #[error("semantic version must not be empty")]
    Empty,
    #[error("semantic version contains invalid characters")]
    InvalidCharacters,
    #[error("semantic version numeric field is invalid")]
    InvalidNumericField,
    #[error("semantic version prerelease identifier is invalid")]
    InvalidPrerelease,
    #[error("semantic version build metadata is invalid")]
    InvalidBuildMetadata,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Semver {
    pub major: u64,
    pub minor: u64,
    pub patch: u64,
    pub prerelease: Vec<PrereleaseIdentifier>,
    pub build: Vec<String>,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub enum PrereleaseIdentifier {
    Numeric(u64),
    AlphaNumeric(String),
}

impl Semver {
    pub fn parse(input: &str) -> Result<Self, SemverError> {
        let trimmed = input.trim();
        if trimmed.is_empty() {
            return Err(SemverError::Empty);
        }
        let (core, build) = match trimmed.split_once('+') {
            Some((core, build)) => (core, Some(build)),
            None => (trimmed, None),
        };
        let (version, prerelease) = match core.split_once('-') {
            Some((version, prerelease)) => (version, Some(prerelease)),
            None => (core, None),
        };
        if version.is_empty()
            || !version
                .bytes()
                .all(|byte| byte.is_ascii_digit() || byte == b'.')
        {
            return Err(SemverError::InvalidCharacters);
        }
        let mut parts = version.split('.');
        let major = parse_numeric_field(parts.next().ok_or(SemverError::InvalidNumericField)?)?;
        let minor = parse_numeric_field(parts.next().ok_or(SemverError::InvalidNumericField)?)?;
        let patch = parse_numeric_field(parts.next().ok_or(SemverError::InvalidNumericField)?)?;
        if parts.next().is_some() {
            return Err(SemverError::InvalidNumericField);
        }
        let prerelease = match prerelease {
            Some(value) => parse_prerelease(value)?,
            None => Vec::new(),
        };
        let build = match build {
            Some(value) => parse_build_metadata(value)?,
            None => Vec::new(),
        };
        Ok(Self {
            major,
            minor,
            patch,
            prerelease,
            build,
        })
    }

    pub fn cmp_precedence(&self, other: &Self) -> Ordering {
        match self.major.cmp(&other.major) {
            Ordering::Equal => {}
            ordering => return ordering,
        }
        match self.minor.cmp(&other.minor) {
            Ordering::Equal => {}
            ordering => return ordering,
        }
        match self.patch.cmp(&other.patch) {
            Ordering::Equal => {}
            ordering => return ordering,
        }
        match (self.prerelease.is_empty(), other.prerelease.is_empty()) {
            (true, true) => Ordering::Equal,
            (true, false) => Ordering::Greater,
            (false, true) => Ordering::Less,
            (false, false) => compare_prerelease(&self.prerelease, &other.prerelease),
        }
    }
}

fn parse_numeric_field(value: &str) -> Result<u64, SemverError> {
    if value.is_empty() || !value.bytes().all(|byte| byte.is_ascii_digit()) {
        return Err(SemverError::InvalidNumericField);
    }
    value
        .parse::<u64>()
        .map_err(|_| SemverError::InvalidNumericField)
}

fn parse_prerelease(value: &str) -> Result<Vec<PrereleaseIdentifier>, SemverError> {
    if value.is_empty() {
        return Err(SemverError::InvalidPrerelease);
    }
    value.split('.').map(parse_prerelease_identifier).collect()
}

fn parse_prerelease_identifier(value: &str) -> Result<PrereleaseIdentifier, SemverError> {
    if value.is_empty() || !is_identifier(value) {
        return Err(SemverError::InvalidPrerelease);
    }
    if value.bytes().all(|byte| byte.is_ascii_digit()) {
        if value.len() > 1 && value.starts_with('0') {
            return Err(SemverError::InvalidPrerelease);
        }
        return Ok(PrereleaseIdentifier::Numeric(
            value
                .parse::<u64>()
                .map_err(|_| SemverError::InvalidPrerelease)?,
        ));
    }
    Ok(PrereleaseIdentifier::AlphaNumeric(value.to_owned()))
}

fn parse_build_metadata(value: &str) -> Result<Vec<String>, SemverError> {
    if value.is_empty() {
        return Err(SemverError::InvalidBuildMetadata);
    }
    value
        .split('.')
        .map(|part| {
            if part.is_empty() || !is_identifier(part) {
                Err(SemverError::InvalidBuildMetadata)
            } else {
                Ok(part.to_owned())
            }
        })
        .collect()
}

fn is_identifier(value: &str) -> bool {
    value
        .bytes()
        .all(|byte| byte.is_ascii_alphanumeric() || byte == b'-')
}

fn compare_prerelease(left: &[PrereleaseIdentifier], right: &[PrereleaseIdentifier]) -> Ordering {
    let shared = left.len().min(right.len());
    for index in 0..shared {
        let ordering = match (&left[index], &right[index]) {
            (PrereleaseIdentifier::Numeric(lhs), PrereleaseIdentifier::Numeric(rhs)) => {
                lhs.cmp(rhs)
            }
            (PrereleaseIdentifier::Numeric(_), PrereleaseIdentifier::AlphaNumeric(_)) => {
                Ordering::Less
            }
            (PrereleaseIdentifier::AlphaNumeric(_), PrereleaseIdentifier::Numeric(_)) => {
                Ordering::Greater
            }
            (PrereleaseIdentifier::AlphaNumeric(lhs), PrereleaseIdentifier::AlphaNumeric(rhs)) => {
                lhs.cmp(rhs)
            }
        };
        if ordering != Ordering::Equal {
            return ordering;
        }
    }
    left.len().cmp(&right.len())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_release_versions() {
        let version = Semver::parse("1.2.3").expect("release version");
        assert_eq!(version.major, 1);
        assert_eq!(version.minor, 2);
        assert_eq!(version.patch, 3);
        assert!(version.prerelease.is_empty());
        assert!(version.build.is_empty());
    }

    #[test]
    fn rejects_malformed_core_fields() {
        assert_eq!(Semver::parse("1.2"), Err(SemverError::InvalidNumericField));
        assert_eq!(
            Semver::parse("1.2.3.4"),
            Err(SemverError::InvalidNumericField)
        );
        assert_eq!(Semver::parse("v1.2.3"), Err(SemverError::InvalidCharacters));
    }

    #[test]
    fn prerelease_orders_before_release() {
        let release = Semver::parse("1.0.0").expect("release");
        let beta = Semver::parse("1.0.0-beta.2").expect("beta");
        assert_eq!(beta.cmp_precedence(&release), Ordering::Less);
    }

    #[test]
    fn prerelease_identifiers_compare_numerically_then_lexically() {
        let alpha2 = Semver::parse("1.0.0-alpha.2").expect("alpha.2");
        let alpha10 = Semver::parse("1.0.0-alpha.10").expect("alpha.10");
        let beta = Semver::parse("1.0.0-beta").expect("beta");
        assert_eq!(alpha2.cmp_precedence(&alpha10), Ordering::Less);
        assert_eq!(alpha10.cmp_precedence(&beta), Ordering::Less);
    }

    #[test]
    fn build_metadata_does_not_affect_precedence() {
        let left = Semver::parse("1.0.0+build.1").expect("left");
        let right = Semver::parse("1.0.0+build.2").expect("right");
        assert_eq!(left.cmp_precedence(&right), Ordering::Equal);
    }

    #[test]
    fn rejects_invalid_prerelease_and_build_metadata() {
        assert_eq!(Semver::parse("1.0.0-"), Err(SemverError::InvalidPrerelease));
        assert_eq!(
            Semver::parse("1.0.0-alpha.01"),
            Err(SemverError::InvalidPrerelease)
        );
        assert_eq!(
            Semver::parse("1.0.0+"),
            Err(SemverError::InvalidBuildMetadata)
        );
        assert_eq!(
            Semver::parse("1.0.0+build..1"),
            Err(SemverError::InvalidBuildMetadata)
        );
    }
}
