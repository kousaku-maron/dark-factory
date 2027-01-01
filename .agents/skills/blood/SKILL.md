---
name: blood
description: このリポジトリが固定した版の Blood の公式の説明と道具へ案内する。`.blood` のファイル（apps/dark-factory/、orca/automations/moody-blues/blood/）を読む・書く・直す・レビューするとき、Blood のテストを足すとき、Blood のエラーを読むときに、最初に使う。
---

# Blood

Blood changes between versions, and the compiler ships with the official skill of its own version. Read that one first. This file only leads to it.

## Before you read or change a `.blood` file

Run from the root of the repository:

```bash
toolchain="$(./dev/blood-toolchain.sh)"   # the folder of the version that every `toolchain:` here names
cat "$toolchain/share/skill/SKILL.md"     # read all of it
"$toolchain/blood" guide list             # the topics
"$toolchain/blood" guide testing          # one topic
```

- The links in the official skill start from `$toolchain/share/skill/`. Its `references/traps.md` and `references/errors.md` explain errors, and `examples/` has whole programs.
- Look up a function of the standard library before you write your own: `blood guide std`.
- Use `"$toolchain/blood"`, not a `blood` from `PATH`, which can be another version.

**When `blood-toolchain.sh` exits with 2**, that version is not installed. Run the command it prints. When you cannot install it, say in your report that nothing was compiled or tested. The skill of another version does not stand in for it.

## While you work

Run these in `apps/dark-factory/` or `orca/automations/moody-blues/blood/`:

```bash
"$toolchain/blood" test -k <text>   # the tests whose name has the text
"$toolchain/blood" check            # once, at the end
```

## Before you call it done

Run the tests of the component from the root. They also build the command and try it:

- `apps/dark-factory/`: `./apps/dark-factory/tests/test-dark-factory.sh`, and the others that [its README](../../../apps/dark-factory/README.md#development) lists for what you changed.
- `orca/automations/moody-blues/blood/`: `./orca/automations/moody-blues/tests/test-blood.sh` and `test-moody-blues.sh` beside it.

Without Blood they say `SKIPPED` and pass. Read the output, not only the exit code.

## Only in this repository

- **Tests go where Blood finds them**: `src/<package>/tests/*_tests.blood` in `apps/dark-factory/`, such as `src/core/tests/`, and `tests/*_tests.blood` in the package of moody-blues. `apps/dark-factory/tests/` is only for the shell tests. A `*_tests.blood` there belongs to no package, never runs, and fails nothing.
- **Some correct code is refused**, because Blood compiles it into something else: `?` or `try` in a function that returns `Result` or `Option`, a closure that fails, and `@inline`. The tests above find it with [`check-blood-style.awk`](../../../orca/automations/moody-blues/tests/check-blood-style.awk), whose first lines name the bugs.
- **`blood lint` is no gate here**, though the official skill ends with it. The code has older findings. Leave them out of a change that is about something else.
- **`apps/dark-factory/` is split into packages** that may use only what [its README](../../../apps/dark-factory/README.md#development) lists for each.
