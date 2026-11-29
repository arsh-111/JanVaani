import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readdirSync, readFileSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const root = resolve(__dirname, "..");
const script = join(root, "docker", "security-headers.sh");
const hasSh = spawnSync("sh", ["-c", "true"]).status === 0;

/** Runs the nginx header generator with the given environment and returns the two snippets. */
function generate(env: Record<string, string>) {
  const out = mkdtempSync(join(tmpdir(), "jw-headers-"));
  const r = spawnSync("sh", [script], { env: { ...process.env, APP_ENV: "", SECURITY_CSP_MODE: "", ...env, OUT_DIR: out } });
  expect(r.status).toBe(0);
  return { app: readFileSync(join(out, "security.conf"), "utf-8"), pdf: readFileSync(join(out, "security-pdf.conf"), "utf-8") };
}
const header = (conf: string, name: string) => conf.match(new RegExp(`add_header ${name} "([^"]*)" always;`))?.[1];

describe.skipIf(!hasSh)("security headers (nginx snippet generator)", () => {
  it("development: all headers, CSP report-only, no HSTS", () => {
    const { app } = generate({ APP_ENV: "development" });
    expect(header(app, "X-Content-Type-Options")).toBe("nosniff");
    expect(header(app, "Referrer-Policy")).toBe("no-referrer");
    expect(header(app, "X-Frame-Options")).toBe("DENY");
    expect(header(app, "Permissions-Policy")).toBe("microphone=(self), camera=(), geolocation=(), payment=()");
    expect(header(app, "Cross-Origin-Opener-Policy")).toBe("same-origin");
    expect(header(app, "Strict-Transport-Security")).toBeUndefined();
    expect(header(app, "Content-Security-Policy")).toBeUndefined();
    const csp = header(app, "Content-Security-Policy-Report-Only")!;
    for (const d of ["default-src 'self'", "script-src 'self';", "style-src 'self';", "font-src 'self'", "object-src 'none'",
      "frame-ancestors 'none'", "media-src 'self' blob: data:", "connect-src 'self' ws://$http_host wss://$http_host",
      "frame-src 'self'", "base-uri 'self'", "form-action 'self'", "img-src 'self' data: blob:", "report-uri /api/csp-report"])
      expect(csp).toContain(d);
    expect(csp).not.toContain("unsafe-inline");
    expect(csp).not.toContain("unsafe-eval");
  });

  it("production: CSP enforced and HSTS on", () => {
    const { app, pdf } = generate({ APP_ENV: "production" });
    expect(header(app, "Content-Security-Policy")).toContain("default-src 'self'");
    expect(header(app, "Content-Security-Policy-Report-Only")).toBeUndefined();
    expect(header(app, "Strict-Transport-Security")).toBe("max-age=31536000; includeSubDomains");
    expect(header(pdf, "Strict-Transport-Security")).toBe("max-age=31536000; includeSubDomains");
  });

  it("SECURITY_CSP_MODE switch: off / report-only / enforce", () => {
    expect(generate({ SECURITY_CSP_MODE: "off" }).app).not.toContain("Content-Security-Policy");
    expect(header(generate({ APP_ENV: "production", SECURITY_CSP_MODE: "report-only" }).app, "Content-Security-Policy-Report-Only")).toBeTruthy();
    expect(header(generate({ SECURITY_CSP_MODE: "enforce" }).app, "Content-Security-Policy")).toBeTruthy();
  });

  it("PDFs may only be framed by our own preview", () => {
    const { pdf } = generate({ SECURITY_CSP_MODE: "enforce" });
    expect(header(pdf, "X-Frame-Options")).toBe("SAMEORIGIN");
    expect(header(pdf, "Content-Security-Policy")).toBe("frame-ancestors 'self'; report-uri /api/csp-report");
    expect(header(pdf, "X-Content-Type-Options")).toBe("nosniff");
  });
});

describe("no tokens in proxy logs", () => {
  it("nginx logs paths without query strings", () => {
    const conf = readFileSync(join(root, "nginx.conf"), "utf-8");
    expect(conf).toMatch(/access_log \S+ JanVaani_safe;/);
    const fmt = conf.slice(conf.indexOf("log_format JanVaani_safe"), conf.indexOf(";", conf.indexOf("log_format JanVaani_safe")));
    expect(fmt).toContain("$JanVaani_log_path");
    expect(fmt).not.toMatch(/\$request[^_]|\$request_uri|\$args|\$query_string|\$http_referer/);
  });
});

describe("no external font or script requests", () => {
  const external = /fonts\.googleapis|fonts\.gstatic|googleapis\.com|gstatic\.com/;
  const files = (dir: string): string[] => readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    return statSync(p).isDirectory() ? files(p) : [p];
  });
  it("source and index.html", () => {
    expect(readFileSync(join(root, "index.html"), "utf-8")).not.toMatch(external);
    for (const f of files(join(root, "src")).filter((p) => /\.(tsx?|css)$/.test(p) && !p.endsWith(".test.ts")))
      expect(readFileSync(f, "utf-8")).not.toMatch(external);
  });
  it.skipIf(!existsSync(join(root, "dist")))("built output (dist)", () => {
    for (const f of files(join(root, "dist")).filter((p) => /\.(html|js|css)$/.test(p)))
      expect(readFileSync(f, "utf-8")).not.toMatch(external);
  });
});
