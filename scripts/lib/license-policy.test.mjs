import test from "node:test";
import assert from "node:assert/strict";
import {
  auditCargoPackages,
  auditPnpmPackages,
  isForbiddenLicenseExpression,
} from "./license-policy.mjs";

test("allows common permissive SPDX expressions", () => {
  assert.equal(isForbiddenLicenseExpression("MIT").forbidden, false);
  assert.equal(isForbiddenLicenseExpression("MIT OR Apache-2.0").forbidden, false);
  assert.equal(isForbiddenLicenseExpression("Apache-2.0 WITH LLVM-exception").forbidden, false);
});

test("rejects unknown and noncommercial licenses", () => {
  assert.equal(isForbiddenLicenseExpression("UNKNOWN").forbidden, true);
  assert.equal(isForbiddenLicenseExpression("CC-BY-NC-4.0").forbidden, true);
  assert.equal(isForbiddenLicenseExpression("AGPL-3.0-only").forbidden, true);
});

test("audits cargo and pnpm package lists", () => {
  const cargoViolations = auditCargoPackages([
    { name: "bg-core", version: "0.2.0", license: "AGPL-3.0-only", isWorkspaceMember: true },
    { name: "ok", version: "1.0.0", license: "MIT" },
    { name: "bad", version: "1.0.0", license: "UNKNOWN" },
    { name: "bad-dep", version: "1.0.0", license: "AGPL-3.0-only" },
  ]);
  assert.equal(cargoViolations.length, 2);
  assert.equal(cargoViolations[0].name, "bad");
  assert.equal(cargoViolations[1].name, "bad-dep");

  const pnpmViolations = auditPnpmPackages({
    MIT: [{ name: "react", versions: ["19.0.0"] }],
    "CC-BY-NC-4.0": [{ name: "blocked", versions: ["1.0.0"] }],
  });
  assert.equal(pnpmViolations.length, 1);
  assert.equal(pnpmViolations[0].name, "blocked");
});
