import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const smokeRoot = path.join(repoRoot, "scripts", "packaged-smoke");
const ciWorkflow = readFileSync(
  path.join(repoRoot, ".github", "workflows", "ci.yml"),
  "utf8",
);

const requiredScripts = [
  "linux-appimage.sh",
  "linux-deb.sh",
  "linux-rpm.sh",
  "macos-dmg.sh",
  "macos-dmg-install.sh",
  "windows-installer.ps1",
  "windows-nsis-install.ps1",
  "windows-msi-install.ps1",
  "run-workspace-release-smoke.sh",
  "materialize-golden-fixtures.py",
  "validate-report.py",
  "lib/linux-startup-network.sh",
  "lib/startup-network.ps1",
  "lib/golden-smoke-env.sh",
  "lib/GoldenSmokeEnv.ps1",
  "../ci/dispatch-hosted-evidence.sh",
];

for (const script of requiredScripts) {
  test(`packaged smoke script exists: ${script}`, () => {
    readFileSync(path.join(smokeRoot, script));
  });
}

test("ci native-shell references packaged smoke harnesses", () => {
  for (const fragment of [
    "linux-appimage.sh",
    "linux-deb.sh",
    "linux-rpm.sh",
    "windows-installer.ps1",
    "windows-nsis-install.ps1",
    "windows-msi-install.ps1",
    "macos-dmg.sh",
    "macos-dmg-install.sh",
  ]) {
    assert.match(ciWorkflow, new RegExp(fragment.replaceAll(".", "\\.")));
  }
});

test("ci workflow supports manual dispatch", () => {
  assert.match(ciWorkflow, /workflow_dispatch:/);
});

test("platform harnesses materialize golden corpus smoke inputs", () => {
  for (const script of [
    "linux-appimage.sh",
    "linux-deb.sh",
    "linux-rpm.sh",
    "macos-dmg.sh",
    "run-workspace-release-smoke.sh",
  ]) {
    const contents = readFileSync(path.join(smokeRoot, script), "utf8");
    assert.match(contents, /golden_smoke_prepare/);
    assert.match(contents, /--require-golden/);
  }
  const windowsInstaller = readFileSync(
    path.join(smokeRoot, "windows-installer.ps1"),
    "utf8",
  );
  assert.match(windowsInstaller, /Set-GoldenSmokeEnv/);
});

test("ci native-shell syncs golden corpus materializer", () => {
  assert.match(ciWorkflow, /Sync golden-corpus materializer environment/);
  assert.match(ciWorkflow, /uv sync --frozen/);
});
