import { spawnSync } from "node:child_process";
import { auditCargoPackages, auditPnpmPackages } from "./lib/license-policy.mjs";

function run(command, args, options = {}) {
  const result = spawnSync(command, args, {
    encoding: "utf8",
    stdio: ["ignore", "pipe", "pipe"],
    maxBuffer: 64 * 1024 * 1024,
    ...options,
  });
  if (result.status !== 0) {
    throw new Error(
      `${command} ${args.join(" ")} failed: ${result.stderr || result.stdout}`,
    );
  }
  return result.stdout;
}

function cargoPackages() {
  const metadata = JSON.parse(run("cargo", ["metadata", "--format-version=1", "--locked"]));
  const workspaceMembers = new Set(metadata.workspace_members ?? []);
  return metadata.packages.map((pkg) => ({
    name: pkg.name,
    version: pkg.version,
    license: pkg.license,
    isWorkspaceMember: workspaceMembers.has(pkg.id),
  }));
}

function pnpmLicenseMap() {
  const command = process.platform === "win32" ? "pnpm.cmd" : "pnpm";
  return JSON.parse(
    run(command, ["licenses", "list", "--json"], {
      cwd: process.cwd(),
      shell: process.platform === "win32",
    }),
  );
}

function main() {
  const violations = [
    ...auditCargoPackages(cargoPackages()),
    ...auditPnpmPackages(pnpmLicenseMap()),
  ];
  if (violations.length) {
    console.error("release license audit failed:");
    for (const violation of violations) {
      console.error(
        `- ${violation.ecosystem} ${violation.name}@${violation.version ?? "?"} (${violation.license}): ${violation.reason}`,
      );
    }
    process.exit(1);
  }
  console.log("release license audit passed");
}

main();
