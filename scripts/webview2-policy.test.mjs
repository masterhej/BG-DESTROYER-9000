import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const tauriDir = path.resolve(__dirname, "../apps/desktop/src-tauri");

async function readJson(relativePath) {
  return JSON.parse(await readFile(path.join(tauriDir, relativePath), "utf8"));
}

test("default Windows installer uses the online bootstrapper", async () => {
  const config = await readJson("tauri.windows.conf.json");
  assert.equal(config.bundle.windows.webviewInstallMode.type, "downloadBootstrapper");
});

test("offline Windows installer is separately labeled and embeds WebView2", async () => {
  const config = await readJson("tauri.windows.offline.conf.json");
  assert.match(config.productName, /Offline WebView2/);
  assert.equal(config.bundle.windows.webviewInstallMode.type, "offlineInstaller");
});
