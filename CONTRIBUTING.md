# Contributing

> **English (`CONTRIBUTING.md`)** | [日本語 (`CONTRIBUTING.ja.md`)](./CONTRIBUTING.ja.md)

## Run the checks

[`AGENTS.md`](./AGENTS.md) holds the rules. While you work on a change, run only the tests that concern it on your machine. Before you open a pull request, commit, push, and let GitHub run all the checks and tests your branch needs, those in Blood too ([how](./dev/ci.md#run-heavy-tests-and-tla-on-github)):

```bash
./dev/remote-run.sh tests --changed
```

`./dev/run-all.sh --changed` runs the same ones on your machine. It reads what your branch changes since it left `origin/main`, with uncommitted and untracked files, prints the tests it picks and why, and runs them. The choice is the one CI makes for a pull request ([CI](./dev/ci.md#tests-in-a-pull-request)). It does not fetch, so run `git fetch origin main` first when your `origin/main` is old. When it finds no commit shared with `origin/main`, it runs everything.

To run every check and test:

```bash
./dev/run-all.sh
```

This runs the checks in `dev/`, the tests that span the repository in `dev/test-*.sh`, and every component's tests in `<component>/tests/test-*.sh`, such as the framework's in `apps/pstack-out-of-tree/tests/`. The relay's test, `apps/bot-network/tests/test-bot-network.sh`, needs Node.js 22.19 or later and installs its npm packages on the first run. `run-all.sh` does not build or test `apps/vscode-extension-review-desk/`, which has [npm commands of its own](./apps/vscode-extension-review-desk/README.md#development). `.github/workflows/review-desk.yml` runs on every pull request, runs them when that folder changes, and keeps the `.vsix` as an artifact.

### Waiting for a turn

Several runs at once slow each other down until the machine stands still, so costly tests start on your machine only when there is room for them (`orca/lib/machine_gate.py`). Tests that together cost at most 50 CPU seconds in `cost_of` (`dev/lib/take-turn.sh`) always start at once. What happens to costlier ones depends on how you start them:

- **`run-all.sh` never waits.** It starts when no other run is going or waiting and the CPU and the memory have room. Otherwise it runs no test and ends at once with exit code 75, which means neither passed nor failed. It then prints what to do instead: push your branch, which makes it public, and [run the tests on GitHub](./dev/ci.md#run-heavy-tests-and-tla-on-github).
- **A `test-*.sh` that you start directly waits for its turn.** It starts at once when no other run is going. Otherwise it starts 60 seconds or more after the last start, when the CPU and the memory have room, in the order the runs came. While it waits, it says once a minute what it waits for. After 45 minutes it starts as soon as no other run has started for 60 seconds.

A run whose tests take longer than 90 minutes is stopped and fails with exit code 124. CI never waits and never ends with 75, and neither do `--list`, `--plan`, and `--cost`. When the queue itself breaks, the tests run without it, after a warning.

What you start in another way does not wait: `python3 -m unittest`, `dev/lib/unittest_parallel.py`, and the npm commands of `apps/vscode-extension-review-desk/`. In `apps/bot-network/`, `npm test` runs `test-bot-network.sh`, so it waits for its turn. Run a whole test folder through its `test-*.sh`.

To start whatever else runs, and without the 90 minutes:

```bash
DARK_FACTORY_GATE=off ./dev/run-all.sh --changed
```

To see how long runs waited, how many `run-all.sh` refused to start, how many ran at once, and what went wrong:

```bash
python3 orca/lib/machine_gate.py report
```

The locks and the log are in `/tmp/dark-factory-gate-<uid>/` and may be gone after a restart. The report also counts the AI workers that [asked for room](./orca/README.md#is-there-room-for-one-more-worker). The numbers above are in `Limits` at the top of `machine_gate.py`. Every checkout of one user shares the queue, but a checkout from before it existed runs without it.

## What may read what in `orca/`

An Automation reads its own folder and `orca/lib/`. `orca/lib/` reads no Automation other than its `settings.py`, and no Automation reads the code of another (rule 15 in [`AGENTS.md`](./AGENTS.md)). This way you can change or delete one bot without reading the others, and an error in one bot does not break the rest.

Two Automations can still work together through a state file whose path the config names, as moody-blues reads crazy-diamond's `outlook.json` through `crazy_diamond_outlook`. Tests are free to read any part, because they do not ship to a bot; put a test of two Automations in `orca/automations/tests/`.

The settings of an Automation, with their types, defaults, checks, and the Japanese text Bot Config shows, are in its own `settings.py` (rule 16). `orca/lib/automation_settings.py` lists `automations/*/settings.py` and loads what it finds, so a new Automation appears in Bot Config without a change to `orca/lib/` or `orca/plugins/`. The check allows this one listing and no other path into an Automation: it names no Automation, so the shared code treats them all alike, and `settings.py` is the file an Automation writes to be read. A default or a list of choices stays in the Automation's scripts, and `settings.py` imports it. Where it cannot, `orca/automations/tests/test_bot_config_forms.py` fails when the two differ.

The top of `dev/lib/check-automation-deps.pl` says what the check finds and what it misses.

## Create an Automation

```bash
./dev/new-automation.sh <name>
```

This writes `orca/automations/<name>/` from `dev/automation-template/` (rule 17). It is a whole Automation that passes every check and does nothing: its precheck reads the config, finds no work, and wakes no one. You change something that works, and no part is forgotten.

The template holds only what every Automation has. It leaves out the picture in the README, which you draw for each one, and `scripts/state.py`, whose commands depend on what the Automation remembers. `dev/check-repo.sh` fails when an Automation lacks a file of the template. The module that reads the config may have any name.

`TODO(template)` marks the text to replace. `dev/check-repo.sh` only notes it on your machine, and fails on it in CI. `orca/automations/tests/test-new-automation.sh` creates an Automation and runs the checks on it, so a change that the template does not follow fails there.

## Change a drawn picture

The pictures of the flow in `README.md`, `orca/README.md`, `apps/bot-network/README.md`, and the READMEs of the Automations, and the hero picture of `apps/bot-network/README.md`, are drawn by a script. Change the words and the places in the picture's file in `dev/flow-picture/`, and never the SVG. Then run `dev/flow-picture.mjs`, which draws all of them again. The top of that file has the two commands. It writes nothing when a text of a flow does not fit, when its cards or labels overlap, or when its lines cross, and says where. It does not check a hero picture, so look at that one yourself. The English and the Japanese README share one SVG, so change the text that describes the picture in both.

## How long a source file may be

A source file has at most 800 lines (rule 18). An agent changes the file that is already open, so a long file that holds many roles gets longer with every feature, and every change to it touches code that other features use. The limit makes the next feature a file of its own, which you can read, test, and delete without the rest. When the rule came, 95 of 100 source files were shorter than that.

The files that were longer are in `dev/file-size-exceptions.txt`, each with the lines it has now. `dev/check-repo.sh` fails when one of them grows, and also when one shrinks and its number stays, because the room left over would let it grow back. When you make one shorter, write the new number, or delete the entry once the file is within the limit. When a file you need to change is at its limit, move one of its roles to a file of its own, and change the callers in the same pull request.

## Who writes the state of an Automation

One file of an Automation writes what it saves (rule 19). In aerosmith, crazy-diamond, harvest, hierophant-green, moody-blues, and sticky-fingers, it is `scripts/state_writer.py`. The precheck, the agent, and several workers run commands of the same bot at the same time. When each command wrote a file on its own, one could overwrite what another had just saved: `ack-stop` marked a new stop as reported before the owner had heard of it.

`with locked(state) as writer` is the only way to get something that writes, so nobody can forget the lock. Read what a write depends on inside the block, and do nothing there that waits for a network or another process. A command that cannot get the lock for 10 seconds gives up with exit code 1 and changes nothing more. The replies of crazy-diamond have a lock of their own with a longer wait, because its holder talks to GitHub.

To save something new, add a method for its file to the writer. To put another Automation under the rule, move its writes into one file, build it on `orca/lib/locked_files.py`, which has the lock and the atomic write, and add that file to `WRITERS` in `dev/lib/check-state-writers.py`. The top of that file says what the check finds and what it misses.

## Clean up worktrees and branches

To remove git worktrees and local branches whose pull requests are merged or closed:

```bash
./dev/clean-worktrees.sh          # dry-run (default): prints what would be removed or kept
./dev/clean-worktrees.sh --apply  # removes eligible worktrees and local branches
```

It never removes the main worktree, the current worktree, protected branches (`main`, `master`, the remote default branch, and any `--base` branch), locked or missing (prunable) worktrees, detached HEAD worktrees, worktrees with an in-progress git operation, worktrees with staged, unstaged, or untracked changes, branches with an open or missing PR (fork PRs are ignored), or branches whose local commit is not in the latest merged or closed PR's head or the remote branch. It calls `git worktree remove` without `--force` and exits without deleting anything if `gh` fails.

## After you open a pull request

CI runs only the tests your change needs on a pull request, and every test on `main`, once an hour on Ubuntu and once a day on macOS. When a test fails on `main`, it opens the issue "Tests fail on main".

GitHub merges the owner's pull request on its own once the required checks pass, unless it is a draft or touches a held file. While the ruleset on GitHub does not require the status `crazy-diamond`, it merges none of them, and the owner does. To merge one yourself, add the `no-auto-merge` label before you open it. A person merges a pull request that changes a held file.

[`dev/ci.md`](./dev/ci.md) holds the table of tests, the shards, and the conditions of Auto-merge.
