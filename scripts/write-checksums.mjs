import { createHash } from "node:crypto";
import { createReadStream, promises as fs } from "node:fs";
import path from "node:path";

const [bundleRoot, outputFile] = process.argv.slice(2);
if (!bundleRoot || !outputFile) {
  console.error("usage: node scripts/write-checksums.mjs BUNDLE_DIRECTORY OUTPUT_FILE");
  process.exit(2);
}

async function filesBelow(directory) {
  const entries = await fs.readdir(directory, { withFileTypes: true });
  const nested = await Promise.all(
    entries.map((entry) => {
      const absolute = path.join(directory, entry.name);
      if (entry.isSymbolicLink()) return [];
      if (entry.isDirectory()) return filesBelow(absolute);
      if (entry.isFile()) return [absolute];
      return [];
    }),
  );
  return nested.flat();
}

function sha256(file) {
  return new Promise((resolve, reject) => {
    const digest = createHash("sha256");
    const stream = createReadStream(file);
    stream.on("error", reject);
    stream.on("data", (chunk) => digest.update(chunk));
    stream.on("end", () => resolve(digest.digest("hex")));
  });
}

const files = (await filesBelow(bundleRoot)).sort();
if (!files.length) throw new Error(`no bundle files found below ${bundleRoot}`);
const lines = [];
for (const file of files) {
  lines.push(`${await sha256(file)}  ${path.relative(bundleRoot, file).replaceAll("\\", "/")}`);
}
await fs.mkdir(path.dirname(outputFile), { recursive: true });
await fs.writeFile(outputFile, `${lines.join("\n")}\n`, "utf8");

