import { spawnSync } from "node:child_process";

const command = process.platform === "win32" ? "pnpm.cmd" : "pnpm";
const environment = { ...process.env };

const result = spawnSync(
  command,
  [
    "--dir",
    "apps/desktop",
    "tauri",
    "build",
    "--bundles",
    "nsis,msi",
    "--config",
    "src-tauri/tauri.windows.offline.conf.json",
    ...process.argv.slice(2),
  ],
  {
    env: environment,
    shell: process.platform === "win32",
    stdio: "inherit",
  },
);

if (result.error) throw result.error;
process.exitCode = result.status ?? 1;
