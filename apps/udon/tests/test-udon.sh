#!/usr/bin/env bash
set -euo pipefail

# Tests udon: the shapes of code to avoid, the rules of the queue, and the real command. The last two need Blood of the
# version that package.blood names, at ~/.blood/toolchains/v<version>/blood or at $UDON_BLOOD, and are skipped without.
#
#   ./apps/udon/tests/test-udon.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../dev/lib/system-bash.sh"
UDON_DIR="$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)"
VERSION="$(sed -n 's/^ *toolchain: "\(.*\)"$/\1/p' "$UDON_DIR/package.blood")"
BLOOD="${UDON_BLOOD:-$HOME/.blood/toolchains/v$VERSION/blood}"
SANDBOX="$(mktemp -d)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home" XDG_CACHE_HOME="$SANDBOX/cache" TMPDIR="$SANDBOX" UDON_HOME="$SANDBOX/built"
mkdir -p "$HOME"

fail() { echo "FAIL: $*" >&2; exit 1; }

style() { awk -f "$SCRIPT_DIR/check-style.awk" "$@"; }

# flags NAME EXPECTED: the code on stdin is found once, with EXPECTED in the message.
flags() {
  cat >"$SANDBOX/$1.blood"
  if style "$SANDBOX/$1.blood" >"$SANDBOX/found"; then fail "the style check passes $1"; fi
  [[ "$(wc -l <"$SANDBOX/found")" -eq 1 ]] || fail "the style check finds $1 more than once: $(cat "$SANDBOX/found")"
  grep -qF -- "$2" "$SANDBOX/found" || fail "the style check gives $1 another reason: $(cat "$SANDBOX/found")"
}

flags question-in-result '#5452' <<'BLOOD'
pub fn half(r: Result<u64, Bad>) -> Result<u64, Bad> {
    let n = r?
    .Ok(n / 2)
}
BLOOD
flags try-in-option '#5452' <<'BLOOD'
priv fn half(
    text: str,
) -> Option<u64> needs { std.sys.Fs } {
    let n = try { std.num.parse_u64(text) ?? 0 } catch { _ => 0 }
    .Some(n / 2)
}
BLOOD
flags failing-closure '#9078' <<'BLOOD'
fn work(mut d: Depth) fails { Bad } {
    nested(mut d) { => fail .Bad }
}
BLOOD
flags inline '#9078' <<'BLOOD'
@inline
fn twice(n: u64) -> u64 { n * 2 }
BLOOD
flags result-closure '#5652' <<'BLOOD'
fn work(x: Result<u64, Bad>) -> u64 fails { Bad } {
    let r = forward(x) { o =>
        let v = o?
        Result<u64, Bad>.Ok(v + 1)
    }
    r ?? 0
}
BLOOD
cat >"$SANDBOX/good.blood" <<'BLOOD'
/// Does it fail? `try` and `?` in a comment, and "@inline", are no code.
fn work(xs: Vec<u64>) -> u64 needs { std.sys.Fs } fails { Bad } {
    let few = xs.filter { x => x > 1 }
    let why = "is it? {"
    let n = first(few)? catch { e => fail e }
    n
}
fn maybe(xs: Vec<u64>) -> Option<u64> { .Some(xs.first() ?? 0) }
fn after(text: str) -> u64 fails { Bad } { parse(text)? }
BLOOD
style "$SANDBOX/good.blood" || fail "the style check flags good code"
style "$UDON_DIR"/src/*.blood || fail "src/ has a shape that Blood $VERSION compiles into something else"
echo "test-udon: the style check passed."

if [[ ! -x "$BLOOD" ]]; then
  echo "test-udon: SKIPPED the Blood tests and the command tests: Blood $VERSION is not at $BLOOD."
  exit 0
fi

files() { (cd "$UDON_DIR" && find . | LC_ALL=C sort); }
files >"$SANDBOX/files-before"
UDON="$(UDON_BLOOD="$BLOOD" "$UDON_DIR/install.sh")"
(cd "$UDON_DIR" && "$BLOOD" test --engine native)
UDON="$UDON" python3 -B "$SCRIPT_DIR/test_udon.py"
files | diff "$SANDBOX/files-before" - || fail "the build or the tests wrote into the repository"
echo "test-udon: all passed."
