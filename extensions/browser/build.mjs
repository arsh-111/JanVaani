// Bundle the extension into dist/ (load it unpacked) and pack dist/ as a zip the JanVaani app offers for download.
import { build } from "esbuild";
import { cpSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync, existsSync } from "node:fs";
import { join, relative } from "node:path";
import { deflateRawSync } from "node:zlib";

const dist = "dist";
rmSync(dist, { recursive: true, force: true });
mkdirSync(dist);
await build({
  entryPoints: { background: "src/background.ts", content: "src/content.ts", options: "src/options.ts" },
  bundle: true, format: "iife", target: "chrome116", outdir: dist, minify: false, legalComments: "none",
});
cpSync("static", dist, { recursive: true });

// Minimal zip writer (deflate + CRC-32 from Node itself), so packing needs no extra dependency or OS tool.
const crcTable = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});
const crc32 = (buf) => { let c = 0xffffffff; for (const b of buf) c = crcTable[(c ^ b) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
const files = [];
const walk = (dir) => readdirSync(dir).forEach((n) => { const p = join(dir, n); statSync(p).isDirectory() ? walk(p) : files.push(p); });
walk(dist);
const local = [], central = [];
let offset = 0;
for (const path of files) {
  const name = Buffer.from(relative(dist, path).replaceAll("\\", "/"));
  const data = readFileSync(path), packed = deflateRawSync(data), crc = crc32(data);
  const head = Buffer.alloc(30);
  head.writeUInt32LE(0x04034b50, 0); head.writeUInt16LE(20, 4); head.writeUInt16LE(8, 8);
  head.writeUInt32LE(crc, 14); head.writeUInt32LE(packed.length, 18); head.writeUInt32LE(data.length, 22); head.writeUInt16LE(name.length, 26);
  const dir = Buffer.alloc(46);
  dir.writeUInt32LE(0x02014b50, 0); dir.writeUInt16LE(20, 4); dir.writeUInt16LE(20, 6); dir.writeUInt16LE(8, 10);
  dir.writeUInt32LE(crc, 16); dir.writeUInt32LE(packed.length, 20); dir.writeUInt32LE(data.length, 24); dir.writeUInt16LE(name.length, 28);
  dir.writeUInt32LE(offset, 42);
  local.push(head, name, packed); central.push(dir, name);
  offset += head.length + name.length + packed.length;
}
const size = central.reduce((n, b) => n + b.length, 0);
const end = Buffer.alloc(22);
end.writeUInt32LE(0x06054b50, 0); end.writeUInt16LE(files.length, 8); end.writeUInt16LE(files.length, 10);
end.writeUInt32LE(size, 12); end.writeUInt32LE(offset, 16);
const zip = Buffer.concat([...local, ...central, end]);
writeFileSync("janvaani-extension.zip", zip);
if (existsSync("../../frontend/public")) writeFileSync("../../frontend/public/janvaani-extension.zip", zip);
console.log(`built ${files.length} files -> dist/ and janvaani-extension.zip (${(zip.length / 1024).toFixed(0)} KB)`);
