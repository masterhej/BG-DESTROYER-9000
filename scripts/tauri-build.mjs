import { spawnSync } from "node:child_process";

const command = process.platform === "win32" ? "pnpm.cmd" : "pnpm";
const environment = { ...process.env };

// linuxdeploy's embedded strip predates ELF RELR support. Cargo already strips
// the release executable, so ask linuxdeploy to preserve copied libraries.
if (process.platform === "linux") environment.NO_STRIP = "1";

const result = spawnSync(
  command,
  ["--dir", "apps/desktop", "tauri", "build", ...process.argv.slice(2)],
  {
    env: environment,
    shell: process.platform === "win32",
    stdio: "inherit",
  },
);

if (result.error) throw result.error;
process.exitCode = result.status ?? 1;
