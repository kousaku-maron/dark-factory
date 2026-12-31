#!/usr/bin/env bash
set -euo pipefail

# Tests the decision of moody-blues in Blood on its own: that src/ has none of the shapes of code that Blood compiles into
# something else, that build.sh builds only what is not built yet (with a stand-in for Blood), and, where Blood is
# installed, the tests in blood/tests/. test-moody-blues.sh compares what it decides with scripts/turns.py.
#
#   ./orca/automations/moody-blues/tests/test-blood.sh

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
. "$SCRIPT_DIR/../../../../dev/lib/system-bash.sh"
PACKAGE="$(CDPATH='' cd -- "$SCRIPT_DIR/../blood" && pwd)"
BLOOD="$("$PACKAGE/build.sh" --blood)" # before HOME is another one
SANDBOX="$(mktemp -d)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
export HOME="$SANDBOX/home" XDG_CACHE_HOME="$SANDBOX/cache" TMPDIR="$SANDBOX/tmp"
mkdir -p "$HOME" "$TMPDIR"
unset MOODY_BLUES_BLOOD MOODY_BLUES_BUILT

fail() { echo "FAIL: $*" >&2; exit 1; }
equal() { [[ "$2" == "$3" ]] || fail "$1: expected '$3', got '$2'"; }

style() { awk -f "$SCRIPT_DIR/check-blood-style.awk" "$@"; }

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
flags question-in-impl '#5452' <<'BLOOD'
impl<T> Box<T> {
    fn half(r: Result<u64, Bad>) -> Result<u64, Bad> {
        let n = r?
        .Ok(n / 2)
    }
}
BLOOD
flags one-line-in-impl '#5452' <<'BLOOD'
impl Halve for Pair {
    fn half(r: Result<u64, Bad>) -> Result<u64, Bad> { .Ok(r? / 2) }
    fn first(p: Self) -> Self fails { Bad } { parse(p)? }
}
BLOOD
flags try-after-a-block-in-impl '#5452' <<'BLOOD'
impl Halve for Pair {
    pub fn half(
        text: str,
    ) -> Option<u64> needs { std.sys.Fs } {
        if text.is_empty() {
            return .None
        }
        let n = try { std.num.parse_u64(text) ?? 0 } catch { _ => 0 }
        .Some(n / 2)
    }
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
fn again(xs: Vec<u64>) -> Option<u64> { .Some(xs.first() ?? 0) }
fn keep<T: ?Discard>(
    x: T,
) -> T { x }
impl std.Json for Pair {
    fn from_json(text: str) -> Self fails { Bad } {
        let n = parse(text)?
        Pair { n }
    }
    fn maybe(p: Self) -> Option<u64> {
        .Some(p.n)
    }
    fn first(p: Self) -> Option<u64> { .Some(p.n) }
    fn from_json_at(
        text: str,
    ) -> Self fails { Bad } { Pair.from_json(text)? }
    fn keep<T: ?Discard>(p: Self, x: T) -> Option<T> { .Some(x) }
}
impl<T: ?Discard> std.Json for Box<T> {
    fn absent() -> Self fails { Bad } { fail Bad {} }
}
BLOOD
style "$SANDBOX/good.blood" || fail "the style check flags good code"
style "$PACKAGE"/src/*.blood || fail "src/ has a shape that Blood compiles into something else"
echo "test-blood: src/ has no shape that Blood miscompiles."

COPY="$SANDBOX/orca/automations/moody-blues/blood" # build.sh reads the Python that decides too
TURNS="$COPY/../scripts/turns.py"
PR_STACK="$COPY/../../../lib/pr_stack.py"
mkdir -p "$COPY/src" "$COPY/tests" "$(dirname -- "$TURNS")" "$SANDBOX/orca/lib"
cp "$PACKAGE/build.sh" "$PACKAGE/package.blood" "$COPY/"
cp "$PACKAGE/../scripts/turns.py" "$TURNS"
cp "$PACKAGE/../../../lib/pr_stack.py" "$PR_STACK"
echo "// the source" >"$COPY/src/decide.blood"
BUILT="$HOME/.local/share/moody-blues"
CALLS="$SANDBOX/calls"
export CALLS
: >"$CALLS"

# blood VERSION [SAYS]: puts a stand-in where the toolchain of VERSION belongs, which says that it is SAYS.
blood() {
  local dir="$HOME/.blood/toolchains/v$1"
  mkdir -p "$dir"
  cat >"$dir/blood" <<FAKE
#!/bin/sh
if [ "\$1" = --version ]; then echo "blood ${2:-$1} (stand-in)"; exit 0; fi
[ "\$1 \$2" = "build -o" ] || exit 9
echo build >>"\$CALLS"
[ -z "\${SLOW:-}" ] || sleep 1
echo half >"\$3"
[ -z "\${BROKEN:-}" ] || exit 1
printf '#!/bin/sh\necho decided\n' >"\$3"
FAKE
  chmod +x "$dir/blood"
}
builds() { wc -l <"$CALLS" | tr -d ' '; }
set_version() { sed "s/toolchain: \".*\"/toolchain: \"$1\"/" "$COPY/package.blood" >"$SANDBOX/new" && mv "$SANDBOX/new" "$COPY/package.blood"; }
# exits CODE COMMAND...: keeps what it says in $SANDBOX/said.
exits() {
  local want="$1" got=0
  shift
  "$@" >"$SANDBOX/out" 2>"$SANDBOX/said" || got=$?
  equal "the exit code" "$got" "$want"
  equal "stdout of a failure" "$(cat "$SANDBOX/out")" ""
}

set_version 1.2.3

exits 2 "$COPY/build.sh"
grep -q "needs Blood 1.2.3 .* found none" "$SANDBOX/said" || fail "a missing Blood: $(cat "$SANDBOX/said")"
blood 1.2.3 1.2.4
exits 2 "$COPY/build.sh"
grep -q "needs Blood 1.2.3 .* found 1.2.4" "$SANDBOX/said" || fail "another Blood: $(cat "$SANDBOX/said")"
blood 1.2.3
BROKEN=1 exits 3 "$COPY/build.sh"
[[ ! -e "$BUILT" ]] || fail "a failed build left $(find "$BUILT")"
equal "what is left in the temporary folder" "$(ls "$TMPDIR")" ""

: >"$CALLS"
equal "the Blood of --blood" "$("$COPY/build.sh" --blood)" "$HOME/.blood/toolchains/v1.2.3/blood"
equal "the builds of --blood" "$(builds)" 0
target="$("$COPY/build.sh" --target)"
equal "the builds of --target" "$(builds)" 0
[[ ! -e "$BUILT" ]] || fail "--target left $(find "$BUILT")"
path="$("$COPY/build.sh")"
equal "the path of --target" "$target" "$path"
equal "--target after the build" "$("$COPY/build.sh" --target)" "$path"
equal "the built command" "$("$path")" decided
equal "the path of a second call" "$("$COPY/build.sh")" "$path"
echo "// a test" >"$COPY/tests/decide.blood"
equal "the path after a changed test" "$("$COPY/build.sh")" "$path"
equal "the builds of one source" "$(builds)" 1

echo "// changed" >>"$COPY/src/decide.blood"
changed="$("$COPY/build.sh")"
[[ "$changed" != "$path" ]] || fail "a changed source has the path of the old one"
equal "the builds after a changed source" "$(builds)" 2
[[ -x "$path" && -x "$changed" ]] || fail "a command is gone"

for python in "$TURNS" "$PR_STACK"; do
  before="$("$COPY/build.sh" --target)"
  echo "# changed" >>"$python"
  after="$("$COPY/build.sh" --target)"
  [[ "$after" != "$before" ]] || fail "a changed ${python##*/} has the path of the old one"
done
changed="$("$COPY/build.sh")"
equal "the path of a build after changed Python" "$changed" "$after"
equal "the builds after changed Python" "$(builds)" 3

blood 1.2.4
set_version 1.2.4
newer="$("$COPY/build.sh")"
[[ "$newer" != "$changed" ]] || fail "another toolchain has the path of the old one"
equal "the builds after another toolchain" "$(builds)" 4

echo "// changed again" >>"$COPY/src/decide.blood"
SLOW=1 "$COPY/build.sh" >"$SANDBOX/one" &
SLOW=1 "$COPY/build.sh" >"$SANDBOX/two"
wait $!
equal "the paths of two calls at once" "$(cat "$SANDBOX/one")" "$(cat "$SANDBOX/two")"
path="$(cat "$SANDBOX/one")"
equal "the command after two calls at once" "$("$path")" decided
equal "the files after two calls at once" "$(ls "$(dirname -- "$path")")" decide
equal "what is left in the temporary folder" "$(ls "$TMPDIR")" ""

elsewhere="$(MOODY_BLUES_BUILT="$SANDBOX/else where" MOODY_BLUES_BLOOD="$HOME/.blood/toolchains/v1.2.4/blood" "$COPY/build.sh")"
[[ "$elsewhere" == "$SANDBOX/else where/"*/decide && -x "$elsewhere" ]] || fail "MOODY_BLUES_BUILT is not used: $elsewhere"
exits 1 "$COPY/build.sh" --bloods
echo "test-blood: build.sh passed."

if [[ ! -x "$BLOOD" ]]; then
  echo "test-blood: SKIPPED blood/tests/: there is no Blood at $BLOOD."
  exit 0
fi
mkdir "$SANDBOX/package"
cp -R "$PACKAGE/package.blood" "$PACKAGE/src" "$PACKAGE/tests" "$SANDBOX/package/"
(cd "$SANDBOX/package" && "$BLOOD" test --engine native)
echo "test-blood: all passed."
