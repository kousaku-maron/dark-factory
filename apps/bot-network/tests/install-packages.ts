// Installs the npm packages that the relay's tests need, unless all of them are there already:
//
//   node apps/bot-network/tests/install-packages.ts
//
// npm ci passes when an optional package did not arrive, and then the type checker or workerd does not start, because
// the program for each platform is an optional package. So this fails when one that this machine needs is missing.
import { spawnSync } from "node:child_process";
import { existsSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

type Package = {
  version?: string;
  os?: string[];
  cpu?: string[];
  libc?: string[];
  dependencies?: Record<string, string>;
  devDependencies?: Record<string, string>;
  optionalDependencies?: Record<string, string>;
  peerDependencies?: Record<string, string>;
};

const SERVICE = join(import.meta.dirname, "..");
const LOCKFILE = join(SERVICE, "package-lock.json");
// npm writes this file at the end of an install, so an interrupted one is repeated.
const INSTALLED = join(SERVICE, "node_modules/.package-lock.json");

const allows = (list: string[] | undefined, value: string) =>
  list === undefined || (!list.includes(`!${value}`) && (list.includes(value) || list.every((entry) => entry.startsWith("!"))));

function runsHere({ os, cpu, libc }: Package): boolean {
  if (!allows(os, process.platform) || !allows(cpu, process.arch)) return false;
  if (libc === undefined) return true;
  const { header } = process.report.getReport() as unknown as { header: { glibcVersionRuntime?: string } };
  return allows(libc, header.glibcVersionRuntime === undefined ? "musl" : "glibc");
}

/** The packages of the lockfile that this machine needs and that are not in node_modules, as "<path>@<version>". */
function missing(): string[] {
  const { packages } = JSON.parse(readFileSync(LOCKFILE, "utf8")) as { packages: Record<string, Package> };
  // Where Node finds <name> from the package at <path>: in its own node_modules, or in one further up.
  const find = (path: string, name: string): string | undefined => {
    const own = `${path === "" ? "" : `${path}/`}node_modules/${name}`;
    if (packages[own] !== undefined) return own;
    return path === "" ? undefined : find(path.slice(0, Math.max(0, path.lastIndexOf("/node_modules/"))), name);
  };
  // A Set visits what is added during the loop. What only a package for another platform uses is never reached.
  const needed = new Set([""]);
  for (const path of needed) {
    const { dependencies, devDependencies, optionalDependencies, peerDependencies } = packages[path]!;
    for (const name of Object.keys({ ...dependencies, ...devDependencies, ...optionalDependencies, ...peerDependencies })) {
      const found = find(path, name);
      if (found !== undefined && runsHere(packages[found]!)) needed.add(found);
    }
  }
  needed.delete("");
  return [...needed].filter((path) => {
    const manifest = join(SERVICE, path, "package.json");
    return !existsSync(manifest) || (JSON.parse(readFileSync(manifest, "utf8")) as Package).version !== packages[path]!.version;
  }).map((path) => `${path}@${packages[path]!.version}`);
}

const upToDate = existsSync(INSTALLED) && statSync(INSTALLED).mtimeMs >= statSync(LOCKFILE).mtimeMs;
if (!upToDate || missing().length > 0) {
  const { status } = spawnSync("npm", ["ci", "--ignore-scripts", "--workspaces=false", "--no-audit", "--no-fund"], { cwd: SERVICE, stdio: "inherit" });
  if (status !== 0) process.exit(status ?? 1);
  const left = missing();
  if (left.length > 0) {
    console.error(`install-packages: npm ci passed, but these packages did not arrive. Their download may have failed:\n  ${left.join("\n  ")}`);
    process.exit(1);
  }
}
