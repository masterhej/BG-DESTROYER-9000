const FORBIDDEN_LICENSE_TOKENS = new Set([
  "AGPL-1.0",
  "AGPL-1.0-ONLY",
  "AGPL-1.0-OR-LATER",
  "AGPL-3.0",
  "AGPL-3.0-ONLY",
  "AGPL-3.0-OR-LATER",
  "BUSL-1.1",
  "CC-BY-NC-2.0",
  "CC-BY-NC-3.0",
  "CC-BY-NC-4.0",
  "GPL-2.0",
  "GPL-2.0-ONLY",
  "GPL-2.0-OR-LATER",
  "GPL-3.0",
  "GPL-3.0-ONLY",
  "GPL-3.0-OR-LATER",
  "LGPL-2.0",
  "LGPL-2.1",
  "LGPL-3.0",
  "SSPL-1.0",
  "UNLICENSED",
  "UNKNOWN",
]);

const ALLOWED_LICENSE_TOKENS = new Set([
  "0BSD",
  "APACHE-2.0",
  "BSD-2-CLAUSE",
  "BSD-3-CLAUSE",
  "BSL-1.0",
  "CC0-1.0",
  "CDLA-PERMISSIVE-2.0",
  "ISC",
  "MIT",
  "MIT-0",
  "MPL-2.0",
  "OFL-1.1",
  "UNICODE-3.0",
  "UNLICENSE",
  "ZLIB",
]);

export function normalizeLicenseExpression(expression) {
  return String(expression ?? "")
    .trim()
    .replaceAll(/[()]/g, " ")
    .replaceAll(/\s+/g, " ")
    .toUpperCase();
}

export function licenseTokens(expression) {
  const normalized = normalizeLicenseExpression(expression);
  if (!normalized) {
    return [];
  }
  return normalized
    .replaceAll("/", " OR ")
    .split(/\s+(?:OR|AND)\s+/)
    .map((token) => token.replace(/\s+WITH\s+.+$/, "").trim())
    .filter(Boolean);
}

export function isForbiddenLicenseExpression(expression) {
  const normalized = normalizeLicenseExpression(expression);
  if (!normalized) {
    return { forbidden: true, reason: "missing license expression" };
  }
  if (
    normalized.includes("NONCOMMERCIAL") ||
    normalized.includes("NON-COMMERCIAL") ||
    normalized.includes("PROPRIETARY") ||
    normalized.includes("COMMERCIAL")
  ) {
    return { forbidden: true, reason: "contains noncommercial or proprietary terms" };
  }
  const tokens = licenseTokens(expression);
  if (!tokens.length) {
    return { forbidden: true, reason: "could not parse license expression" };
  }
  for (const token of tokens) {
    if (FORBIDDEN_LICENSE_TOKENS.has(token) || token.includes("-NC-")) {
      return { forbidden: true, reason: `contains forbidden token ${token}` };
    }
  }
  const allowed = tokens.some((token) => ALLOWED_LICENSE_TOKENS.has(token));
  if (!allowed) {
    return {
      forbidden: true,
      reason: `no allowed SPDX token in ${expression}`,
    };
  }
  return { forbidden: false, reason: null };
}

const FIRST_PARTY_ALLOWED_LICENSES = new Set(["AGPL-3.0-ONLY"]);

export function auditCargoPackages(packages) {
  const violations = [];
  for (const pkg of packages) {
    if (pkg.isWorkspaceMember) {
      const normalized = normalizeLicenseExpression(pkg.license);
      if (!FIRST_PARTY_ALLOWED_LICENSES.has(normalized)) {
        violations.push({
          ecosystem: "cargo",
          name: pkg.name,
          version: pkg.version,
          license: pkg.license ?? null,
          reason: `first-party workspace package must declare AGPL-3.0-only (found ${pkg.license ?? "missing"})`,
        });
      }
      continue;
    }
    const result = isForbiddenLicenseExpression(pkg.license);
    if (result.forbidden) {
      violations.push({
        ecosystem: "cargo",
        name: pkg.name,
        version: pkg.version,
        license: pkg.license ?? null,
        reason: result.reason,
      });
    }
  }
  return violations;
}

export function auditPnpmPackages(licenseMap) {
  const violations = [];
  for (const [license, packages] of Object.entries(licenseMap)) {
    const result = isForbiddenLicenseExpression(license);
    if (result.forbidden) {
      for (const pkg of packages) {
        violations.push({
          ecosystem: "pnpm",
          name: pkg.name,
          version: pkg.versions?.[0] ?? null,
          license,
          reason: result.reason,
        });
      }
    }
  }
  return violations;
}
