import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmodSync, copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";
import { test } from "node:test";

/** Runs install-packages.ts for a package with a program per platform, where npm ci passes and leaves only `arrived`. */
function install(arrived: string[]) {
  const service = mkdtempSync(join(tmpdir(), "install-packages-"));
  try {
    const write = (path: string, value: unknown) => {
      mkdirSync(join(service, path, ".."), { recursive: true });
      writeFileSync(join(service, path), typeof value === "string" ? value : JSON.stringify(value));
    };
    const program = (os: string) => ({ version: "1.0.0", optional: true, os: [os] });
    write("package-lock.json", {
      packages: {
        "": { devDependencies: { tool: "1.0.0" } },
        "node_modules/tool": { version: "1.0.0", optionalDependencies: { "tool-here": "1.0.0", "tool-elsewhere": "1.0.0" } },
        "node_modules/tool-here": program(process.platform),
        "node_modules/tool-elsewhere": { ...program("another-os"), dependencies: { "only-elsewhere": "1.0.0" } },
        "node_modules/only-elsewhere": { version: "1.0.0", optional: true },
      },
    });
    for (const name of arrived) write(`arrives/${name}/package.json`, { name, version: "1.0.0" });
    write("bin/npm", "#!/bin/sh\nmv arrives node_modules\n");
    chmodSync(join(service, "bin/npm"), 0o755);
    mkdirSync(join(service, "tests"));
    copyFileSync(join(import.meta.dirname, "install-packages.ts"), join(service, "tests/install-packages.ts"));
    const env = { ...process.env, PATH: `${join(service, "bin")}${delimiter}${process.env.PATH}` };
    const { status, stderr } = spawnSync(process.execPath, [join(service, "tests/install-packages.ts")], { encoding: "utf8", env });
    return { status, stderr };
  } finally {
    rmSync(service, { recursive: true, force: true });
  }
}

test("the packages that this machine needs are enough", () => {
  assert.deepEqual(install(["tool", "tool-here"]), { status: 0, stderr: "" });
});

test("an optional package that this machine needs and that did not arrive fails the install, though npm ci passes", () => {
  const { status, stderr } = install(["tool"]);
  assert.equal(status, 1);
  assert.match(stderr, /did not arrive.*\n {2}node_modules\/tool-here@1\.0\.0\n$/);
});
