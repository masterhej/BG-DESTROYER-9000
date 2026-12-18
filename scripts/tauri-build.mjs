import { spawnSync } from "node:child_process";
import {
  chmodSync,
  closeSync,
  existsSync,
  mkdtempSync,
  openSync,
  readdirSync,
  readSync,
  renameSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

const command = process.platform === "win32" ? "pnpm.cmd" : "pnpm";
const environment = { ...process.env };
const tauriArgs = process.argv.slice(2);

// linuxdeploy's embedded strip predates ELF RELR support. Cargo already strips
// the release executable, so ask linuxdeploy to preserve copied libraries.
if (process.platform === "linux") environment.NO_STRIP = "1";

const result = spawnSync(
  command,
  ["--dir", "apps/desktop", "tauri", "build", ...tauriArgs],
  {
    env: environment,
    shell: process.platform === "win32",
    stdio: "inherit",
  },
);

if (result.error) throw result.error;
if ((result.status ?? 1) !== 0) {
  process.exitCode = result.status ?? 1;
  process.exit();
}

// linuxdeploy bundles Ubuntu's libwayland-*.so*, which conflicts with host Mesa
// libEGL on newer distros (e.g. Arch/Fedora) and causes WebKitWebProcess to
// abort with EGL_BAD_PARAMETER. Repack generated AppImages without libwayland-*
// so host Mesa and host libwayland always match.
if (process.platform === "linux") {
  stripBundledWaylandFromAppImages(tauriArgs, environment);
}

function resolveTargetTriple(args) {
  for (let i = 0; i < args.length; i += 1) {
    if (args[i] === "--target" && args[i + 1]) return args[i + 1];
    if (args[i].startsWith("--target=")) return args[i].slice("--target=".length);
  }
  return null;
}

function stripBundledWaylandFromAppImages(args, env) {
  const mksquashfsCheck = spawnSync("mksquashfs", ["-version"], {
    stdio: "ignore",
  });
  if (mksquashfsCheck.status !== 0) return;

  const targetRoot = env.CARGO_TARGET_DIR
    ? path.resolve(env.CARGO_TARGET_DIR)
    : path.resolve("target");
  const triple = resolveTargetTriple(args);
  const appImageDir = triple
    ? path.join(targetRoot, triple, "release", "bundle", "appimage")
    : path.join(targetRoot, "release", "bundle", "appimage");
  if (!existsSync(appImageDir)) return;

  for (const entry of readdirSync(appImageDir)) {
    if (!entry.endsWith(".AppImage")) continue;
    const appImagePath = path.join(appImageDir, entry);
    repackWithoutWayland(appImagePath);
  }
}

function repackWithoutWayland(appImagePath) {
  const offsetResult = spawnSync(appImagePath, ["--appimage-offset"], {
    encoding: "utf8",
  });
  if (offsetResult.status !== 0) return;
  const offset = Number.parseInt(offsetResult.stdout.trim(), 10);
  if (!Number.isFinite(offset) || offset <= 0) return;

  const workDir = mkdtempSync(path.join(tmpdir(), "bgd-appimage-wayland-"));
  try {
    const extract = spawnSync(appImagePath, ["--appimage-extract"], {
      cwd: workDir,
      stdio: "inherit",
    });
    if (extract.status !== 0) return;

    const libDir = path.join(workDir, "squashfs-root", "usr", "lib");
    if (!existsSync(libDir)) return;
    let removed = 0;
    for (const file of readdirSync(libDir)) {
      if (file.startsWith("libwayland-") && file.includes(".so")) {
        rmSync(path.join(libDir, file), { force: true });
        removed += 1;
      }
    }
    if (removed === 0) return;

    const payloadPath = path.join(workDir, "payload.sqfs");
    const pack = spawnSync(
      "mksquashfs",
      [
        path.join(workDir, "squashfs-root"),
        payloadPath,
        "-root-owned",
        "-noappend",
        "-comp",
        "zstd",
        "-quiet",
      ],
      { stdio: "inherit" },
    );
    if (pack.status !== 0) {
      throw new Error(`mksquashfs failed with status ${pack.status}`);
    }

    const runtimeHeader = Buffer.alloc(offset);
    const fd = openSync(appImagePath, "r");
    try {
      const read = readSync(fd, runtimeHeader, 0, offset, 0);
      if (read !== offset) {
        throw new Error(`short read on AppImage runtime header (${read}/${offset})`);
      }
    } finally {
      closeSync(fd);
    }

    const tempOut = `${appImagePath}.tmp`;
    writeFileSync(tempOut, runtimeHeader);
    const append = spawnSync(
      "sh",
      ["-c", 'cat "$1" >> "$2"', "_", payloadPath, tempOut],
      { stdio: "inherit" },
    );
    if (append.status !== 0) {
      rmSync(tempOut, { force: true });
      throw new Error(`failed to append squashfs payload (${append.status})`);
    }
    chmodSync(tempOut, 0o755);
    renameSync(tempOut, appImagePath);
    console.log(
      `Stripped ${removed} bundled libwayland library file(s) from ${path.basename(appImagePath)}`,
    );
  } finally {
    rmSync(workDir, { recursive: true, force: true });
  }
}
