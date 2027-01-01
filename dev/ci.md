# CI and Auto-merge

> **English (`ci.md`)** | [日本語 (`ci.ja.md`)](./ci.ja.md)

Read this to find out which tests CI runs, which pull requests merge on their own, or how to run heavy tests on GitHub. To open a pull request, [CONTRIBUTING.md](../CONTRIBUTING.md) is enough.

## Tests on main

`.github/workflows/check.yml` splits the entry points into shards. One job per shard runs `./dev/run-all.sh --shard <k>/<n>`. On `main` it runs every entry point on Ubuntu. `.github/workflows/main-hourly.yml` starts it once an hour when the head of `main` has no run yet, so the merges of an hour share one run. A canceled run does not count. `.github/workflows/main-macos.yml` runs the entry points on macOS once a day, at 03:30 JST. The tests under `orca/` run only on Ubuntu, because the bots run only on Linux.

On Ubuntu, `check.yml` installs the compiler Blood first, so the tests that need it run in full. On macOS they skip that part.

GitHub sometimes delays or drops a scheduled run. The next one makes up for it. To start one by hand:

```bash
gh workflow run check.yml --ref main   # Ubuntu
gh workflow run main-macos.yml         # macOS
```

## Tests in a pull request

A pull request never runs macOS. On Ubuntu it runs `dev/check-repo.sh`, `dev/test-selection-size.sh`, and only the tests that its files need. Some changes also run the same tests in a `bash:3.2` container (`.github/scripts/run-bash32.sh`), because macOS ships Bash 3.2. That container skips the tests under `orca/` and `apps/bot-network/`: the relay's tests start workerd, which does not run there.

`check.yml` has no Blood in a pull request, so the tests that need it skip that part and pass. `.github/workflows/release-dark-factory.yml` runs those of `apps/dark-factory/` with Blood when a pull request changes more there than `.md` files.

`dev/select-tests.sh` decides, for CI and for `./dev/run-all.sh --changed`:

| A pull request that changes | Runs, with the tests of what uses the file | Bash 3.2 |
|---|---|---|
| `orca/automations/<bot>/` | that bot's tests | skipped |
| `orca/automations/<bot>/settings.py` | none of the bot's own: no test there loads it | skipped |
| a module or package in `orca/lib/`, `orca/lib/tests/` | `orca/lib/tests/` | skipped |
| `orca/plugins/<plugin>/` | that plugin's tests | skipped |
| a test in `orca/automations/tests/` or `dev/` | itself | skipped, but runs for `dev/` |
| a script or workflow in `dev/` or `.github/` | nothing more | runs |
| a `README.md` or `README.ja.md`, or a picture in `assets/`, but not a README in a plugin under `plugins/` | nothing more: only the tests that read it | skipped |

These rows do not look for what uses the file:

| A pull request that changes | Runs | Bash 3.2 |
|---|---|---|
| a project skill in `.agents/skills/` or `.claude/skills/` | the tests of the bot its name starts with, as `harvest-status-writes` does, and `plugins/mstack/tests/test-add-formal-verification-oracle.sh` | skipped |
| `apps/pstack-out-of-tree/` | its tests, and `dev/test-check-repo.sh` for `scripts/lib/cleanliness.sh` | runs, except for Markdown |
| `plugins/mstack/`, and Markdown in any other plugin under `plugins/` | the tests of that plugin and `dev/test-marketplace.sh` | runs, except for Markdown |
| `.claude-plugin/marketplace.json` | `dev/test-marketplace.sh` | skipped |
| `apps/bot-network/` | its tests, and `dev/test-auto-merge.sh` for `scripts/deploy.ts`, whose list it compares with the Auto-merge gate's | skipped |
| `apps/dark-factory/`, but not its READMEs | its tests, and `dev/test-release-dark-factory.sh` for `VERSION`, which the script it tests reads | skipped |
| `apps/vscode-extension-review-desk/`, `dev/flow-picture.mjs`, `dev/flow-picture/`, `.github/dependabot.yml`, `.agents/capture/`, any other Markdown file | nothing more: no test reads them | skipped |
| `dev/run-all.sh`, and what CI starts the tests with: `check.yml` in `.github/workflows/`, `run-bash32.sh` and `install-shellcheck.sh` in `.github/scripts/` | every entry point | runs |
| any other file, such as one at the root | every entry point | runs |

A file that no test reaches runs every entry point, or every test under `orca/` when it is there. So does a deleted or renamed file in `dev/`, `.github/`, or `orca/`, except one of a bot or a plugin that is still there, and a README. A test that counts as using everything (see below) reaches every file, so it alone does not count here. Any deleted file also runs `dev/test-auto-merge.sh`, `dev/test-check-repo.sh` when that test has the name of the file, and, under `orca/`, `plugins/mstack/tests/test-add-formal-verification-oracle.sh`. They need the files they name.

### How the users of a file are found

`dev/lib/test-users.awk` finds what uses a file. A bot, a plugin, and a module of `orca/lib/` each count as one. A file uses another when it has its name as a whole word, in code, a path, or a shell call, and users of users count too. A test in `dev/` uses what it opens as `"$ROOT/<path>"`. Markdown, workflows, pictures, and comment lines use nothing. The top of that file has all the rules.

The name of a bot often stands in a message, a label, or a docstring, and that alone is no use of the bot. It counts when the file also has a path to other bots than its own:

- a path into the folder of the bots, such as `"$ROOT/orca/automations/$bot"` or `join(ORCA, "automations", bot)`. Two paths do not count: one into the file's own bot, and `config/automations/`, which holds settings
- a path to a bot beside its own, such as `../<bot>/` or `<bot>/scripts/`

The name and the path may be in two files when one uses the other, as with a module that builds the path from a name it gets. In `orca/automations/tests/` the name alone counts, because those tests are there to run or read the bots.

A file that builds a module name at run time, such as one with `importlib` or `f"{name}.py"`, counts as using everything, and so does a shared test that lists the bots. Write what it really reads in a comment on the line above, or in several such comments in a row, and only that counts:

```python
# test-reads: orca/automations/<bot>/settings.py
spec = importlib.util.spec_from_file_location("settings", path)
```

`dev/test-selection-size.sh` runs in every pull request. It holds the tests that a few common changes run in this repository, and fails when one of them starts to run another. Its message says why each was picked.

The search does not see:

- a name built at run time without one of the signs that `COMPUTED` in that file lists
- a file that lists a folder and reads what it finds, outside the shared tests
- a bot that a file names, when nothing in the file or in what it uses shows the path to the bots. Examples are `dirname(dirname(path))` with no `automations` in it, `"../" + name`, and `DIR=orca/automations` without quotes. Write a comment `test-reads:` there
- a README that a test opens without its folder's name, as a bot's own test would. Check the examples of a bot's README in `orca/automations/tests/test_bot_config_forms.py` instead
- a comment `test-reads:` that names too little
- a use through a symlink, or in a file whose name has a tab, a quote, or a backslash

A test missed that way runs on `main`, on Ubuntu with the next hourly run and on macOS with the next daily run. To see the reason for each picked test, run `./dev/select-tests.sh --branch --why`.

The Bash 3.2 jobs also run when the pull request changes a shell script outside `orca/`, a `.sh` file or one with a bash or sh shebang, wherever it is. They check Bash 3.2, not the BSD tools of macOS: a difference only those tools show fails on `main`.

## When a test fails on main

When a test job on `main` fails or does not finish, on Ubuntu or macOS, the `main-alert` job of its workflow opens the issue "Tests fail on main" (`.github/scripts/main-alert.sh`). The issue names the jobs and links the run and the commits since the last run of that workflow that passed. While that issue is open, it comments on it at each further failure. `check.yml` and `main-macos.yml` share the one issue: when the second of them fails too, the text of the issue gets a link to that run. A failure counts also when `main` has moved on, but not when a newer run of the same workflow passed.

CI never closes an issue. The pull request that fixes the failure closes it, with `Closes #N` in its description. When the work on "Tests fail on main" ends with no such pull request, close the issue by hand, such as when the worker found nothing to fix and you leave it at that. While it stays open, the next failure only adds a comment to it, and aerosmith starts no fix for a comment. Once it is closed, the next failure opens a new issue, within the limits below.

A macOS shard that never got a runner did not fail: GitHub often has no macOS runner free. When that is all that is wrong with a run, `main-alert` does not open the issue "Tests fail on main". It opens another one, "No macOS runner for the tests on main", only when every macOS shard last ran, passed or failed, more than 3 days ago, or when none of the newest 100 runs on `main` ran them all. That issue says when they last ran and links that run, and there is nothing to fix for it. Close it by hand once the macOS tests have run again. When a test fails while it is open, "Tests fail on main" opens beside it. `main-alert` reads this from the jobs of the runs, where such a shard has the `runner_id` 0. Its own job fails when it cannot read them.

## When another workflow fails on main

When `security.yml`, `deploy-bot-network.yml`, or `review-desk.yml` does not pass on `main`, `.github/workflows/main-alert.yml` opens an issue whose title names the workflow, such as "The security workflow fails on main". The issue has only the names of the jobs that did not pass and a link to the run. While it is open, each further failure is a comment on it. Close it with `Closes #N` in the pull request that fixes the failure, or by hand when the fix needs none, such as a new deploy token.

Unlike for the tests, a failed run counts also when a newer one passed. The secret scan reads only the commits of its own push, so a later pass does not mean that the secret is gone.

The alerts of all workflows, the tests included, run one at a time. Up to 100 wait their turn, and GitHub cancels those beyond that.

## Limits on new issues

An alert, of the tests or of another workflow, opens an issue only while CI has opened fewer than these numbers of issues about failures on `main`. Each one counts, whatever its title, closed ones included. `main-alert.sh` knows them by the mark `<!-- main-alert -->` in their text, so an issue that other CI opens does not count.

| Repository variable | Counts the issues of the last | Default |
|------|------|------|
| `CI_ISSUES_PER_HOUR` | hour | 1 |
| `CI_ISSUES_PER_DAY` | 24 hours | 3 |

When one of the limits is reached, the alert comments on the newest of those issues instead, open or closed. The comment says which limit it is, which issue was held back, and what failed. For the tests, it is written once for each limit, title, and workflow, and later runs say it only in their log. For another workflow, each failed run gets a comment of its own, with its commit and a link to it, because a later run does not always report that commit. The next run on `main` that fails after the count is below the limit opens the issue. Comments on an issue that is already open have no limit.

To change a limit, set its variable. To return to the default, delete it.

```bash
gh variable set CI_ISSUES_PER_HOUR --body 2
gh variable set CI_ISSUES_PER_DAY --body 5
gh variable delete CI_ISSUES_PER_DAY
```

A value must be a whole number from 1 to 9999. With any other value, 0 included, the `main-alert` job fails on every run on `main` and names the variable.

## When a TLA+ model falls behind its code

A TLA+ model in `.agents/skills/` proves nothing about code that changed after it. Each Monday at 05:30 JST, `.github/workflows/model-drift.yml` compares every model with its code (`.github/scripts/model-drift.sh`). It uses git only, and no AI. You can also start it by hand:

```bash
gh workflow run model-drift.yml
```

Each skill with a `.tla` file has a `sync.txt` beside it. The first line is the full SHA of the commit at which somebody last confirmed the model. Each other line is a file or a folder that the model covers. A new model needs one too.

- When the covered code differs between that commit and `main`, the run opens the issue `TLA+ model <skill> is behind its code`. The issue lists the commits and says what to do. The run opens none while that issue is open.
- CI never closes the issue. The pull request that brings the model up to date closes it. That pull request moves the commit in `sync.txt` forward, also when the model itself needed no change. Otherwise the next run opens the issue again.
- When the run cannot compare a model, it fails and names the model. Examples are a missing `sync.txt`, a covered file that is gone, and a commit that is not in the history of `main`. The other models still get their issues. A failed run opens no issue about itself.

## Shards

`dev/select-tests.sh` gives each kind of job one shard per budget of cost, up to 10 shards on Ubuntu, 2 on macOS, and 3 for Bash 3.2. All 10 Ubuntu jobs start at once, each asks `dev/select-tests.sh --ubuntu-shard <k>` for its own shard, and a job past the shards the pull request needs runs nothing; only the macOS and Bash 3.2 jobs wait for the Select tests job.

What a job downloads, it downloads before the tests, in steps named `Fetch ...`, and only what its shard needs. So the name of the failed step tells a failed download from a failed test. Blood differs in two ways. Outside a pull request, every Ubuntu shard gets it, needed or not, because the split into shards depends on whether it is there. And the tests of `apps/dark-factory/` then download Blood's `yaml` package themselves. `needs_of` in `dev/select-tests.sh` says what each entry point needs. When a new test needs something else from outside, add it there and give it a step in `check.yml`, and in `main-macos.yml` when macOS runs the test. On your machine the tests still download what is missing themselves.

`cost_of` in `dev/lib/take-turn.sh` holds what each entry point costs and how many parts it splits into: `dev/test-check-repo.sh`, `apps/pstack-out-of-tree/tests/test-pre-tool-use.sh`, `apps/pstack-out-of-tree/tests/test-guardrail-runner.sh`, and the tests under `orca/` read `TEST_PART=<k>/<n>` and run only that part of their cases. `--shard` gives each part, costliest first, to the shard with the least cost so far.

`check-repo (ubuntu-latest)`, the check the `main` ruleset requires, passes when every Ubuntu and Bash 3.2 shard passed. Nothing waits for macOS. Inside a job, the tests use every CPU: `dev/test-check-repo.sh` runs its cases at once, `dev/check-repo.sh` runs shellcheck four files at a time, and the tests under `orca/` run through `dev/lib/unittest_parallel.py`, one process per CPU.

## Run heavy tests and TLA+ on GitHub

Before you open a pull request, let GitHub's machines run the tests your branch needs, and do the same with a TLA+ config that takes long. When a test you run uses the compiler Blood, the run installs it, so that test runs in full. Such a run fails when the `toolchain:` lines of this repository name different versions. The command waits for the run and gives you the result as its exit code, with the log of what failed. Every log is saved in `.cache/remote-run/<run id>/`.

```bash
./dev/remote-run.sh tests --changed                      # what your branch needs
./dev/remote-run.sh tests dev/test-check-repo.sh         # tests you name
./dev/remote-run.sh tla crazy-diamond-dispatch/Base      # one TLA+ config
./dev/remote-run.sh tla bot-network-delivery             # every config of a skill
./dev/remote-run.sh watch <run id>                       # come back to a run
```

- It needs the GitHub CLI (`gh`) 2.97.0 or later, logged in. An older one cannot fetch the logs.
- Commit and push first: it runs the head of a pushed branch, and it never pushes for you. This repository is public, so what you push, the run, and its logs are too.
- `--list` prints the names it takes. It takes nothing else.
- The run goes on when you press Ctrl-C or the wait ends (60 minutes for tests, 420 for TLA+, or `--wait <minutes>`). The command prints how to come back and how to cancel. `--help` lists the exit codes.
- Each TLA+ config has a job of its own, four at a time. GitHub ends a job at 6 hours, so the job stops TLC after 345 minutes. The log then names the rules that were done.
- Two runs of the same commit do not disturb each other. A run counts neither as a required check nor for Auto-merge, and CI still runs on the pull request.
- GitHub's terms allow its machines only for work that belongs to developing this repository. Run nothing else there.

The workflow is `.github/workflows/remote-run.yml`. GitHub runs the copy on your branch, so a branch from before it needs `main` merged first.

## Auto-merge

`.github/workflows/auto-merge.yml` turns on GitHub's Auto-merge for two kinds of pull request and labels them `auto-merge`. GitHub then merges once the checks that the `main` ruleset (`.github/rulesets/main.json`) requires have passed. On any other pull request, and after a push that takes one out of these kinds, it turns Auto-merge off. It runs only in this repository and does nothing for wrappers.

- Dependabot's updates to the npm packages of `apps/vscode-extension-review-desk/`, at any size, and its patch and minor updates to this repository's own actions. These are left for a person:
  - A major update of an action, an update whose size or ecosystem `dependabot/fetch-metadata` could not verify, and every update that touches a file of the `deploy` group below.
  - A major npm update while the ruleset on GitHub does not require the status `crazy-diamond`. Until then nothing but CI has looked at it.
  - An update that the owner pushed to, or a worker of `crazy-diamond` as the owner, when it touches a held file of any group. Every update of an action does.
  - An update that anyone else pushed to. The gate asks GitHub who pushed to the branch, because whoever pushes a commit can write any author into it. A push needs write access to this repository, so no fork can make one.
- The owner's ready pull requests to `main`, at any size, that add, edit, rename, or remove no held file. While the ruleset on GitHub does not require the status `crazy-diamond`, all of them wait for the owner, even one that changes only a README. While it does, any other change merges once CI passes and the status `crazy-diamond` says that its verification and fixes are done, and a problem found later gets an issue and a fix. `HELD` in `.github/scripts/auto-merge-gate.sh` lists the held files in six groups, and the gate's notice names each held file with its group:
  - `hook`: everything under `apps/pstack-out-of-tree/` but its Markdown and `tests/`. `install.sh` links the framework into `~/.config` and wires its hooks into every wrapper, so a merged change runs for every agent on the machine.
  - `mark`: the code that decides the state of a bot's commit status and writes it to GitHub: `orca/lib/commit_status.py`, and the `pr_statuses.py` of `crazy-diamond` and `moody-blues`. A mistake there could let every later pull request merge unverified. The files that only supply the facts, such as `crazy-diamond`'s `outlook.py`, are not held. The group also has `orca/lib/pr_authors.py`, which decides whose pull requests a worker takes, and so whose code runs on the owner's computer, and `aerosmith`'s `issue_trust.py`, which decides whose issues a worker takes, and so whose words it follows. It also has the four files of `sticky-fingers` that read the owner's answer, check that a pull request may be merged, and merge it: `actions.py`, `github.py`, `merge_question.py`, and `readiness.py`. A mistake there could merge what the owner never allowed.
  - `leak`: the code that decides whether a report about a pull request may reach GitHub: `orca/lib/pr_artifact.py`, `orca/lib/repo_visibility.py`, and `orca/lib/report_to.py`. A report says how to reproduce each finding, and what a public repository has shown cannot be taken back. The code that writes the reports to Notion, such as `orca/lib/report_pages.py`, is not held.
  - `deploy`: `.github/workflows/deploy-bot-network.yml`, and everything under `apps/bot-network/` but its tests, its Markdown, the images of its README (`assets/`), `tsconfig.node.json`, and the owner's command (`bots.ts`, `printable.ts`, and `webhook-input.ts` in `scripts/`). A merge to `main` deploys the relay to Cloudflare, so the merge is the owner's approval. An update of an action that this workflow uses changes the file too, so it waits as well.
  - `release`: `apps/dark-factory/VERSION`. A merge to `main` that raises the version there releases `dark-factory` (`.github/workflows/release-dark-factory.yml`), and no other change does, so the merge is the owner's approval.
  - `github`: everything under `.github/`: the gate itself, CI, and the ruleset.

The ruleset requires the status `crazy-diamond`, which the [Automation of that name](../orca/automations/crazy-diamond/README.md#the-commit-status-on-a-pr) writes with the owner's token. Its line in `main.json` names no app, because GitHub Actions does not write it. Nothing applies `main.json` by itself: after a change to it, the owner changes the ruleset on GitHub. Do that for a status only once the Automation writes it on the open pull requests, or none of them can merge. Then the gate has to decide again on each pull request it held for that: add a label other than `no-auto-merge` to it, or push.

Before you take `crazy-diamond` out of the ruleset, turn Auto-merge off by hand on every open pull request that has it on. A change of the ruleset does not start the gate, so such a pull request could merge with nothing but CI having looked at it.

A pull request with the `no-auto-merge` label is never auto-merged. Adding the label to one that already has Auto-merge on turns it off, and removing the label decides again. Create the label once in the repository's labels page before you use it.

When the base of a pull request changes, as for a stacked one whose lower pull request has merged, `.github/workflows/auto-merge-base-change.yml` runs the gate again. A new title or description decides nothing. Its check, `Decide again for the new base / Auto-merge gate`, is not a required one. The required `Auto-merge gate` keeps the result of the last run of `auto-merge.yml`, so when the run for the new base fails, Auto-merge stays as it was: start that run again. The decisions of one pull request take turns, so the last one to run reads the base and the labels as they are then. A newer run of `auto-merge.yml` cancels an older one of its own, but nothing cancels a decision for a new base: its cancelled check would stay on the head, and crazy-diamond and moody-blues count that as a check that did not succeed.

Auto-merge merges with `GITHUB_TOKEN`, and GitHub starts no push workflow for that. The tests need none, because `main-hourly.yml` looks at the head of `main`. The workflows that run on a push to `main`, `security.yml`, `review-desk.yml`, `deploy-bot-network.yml`, and `release-dark-factory.yml`, do not run after such a merge. That seldom delays a deploy of the relay, because Auto-merge never merges a change to what `deploy-bot-network.yml` deploys. `scripts/deploy.ts` skips a commit when `main` has a newer version of the relay, and it does not count the files that Auto-merge may merge. In one case you start it by hand: a run failed before it deployed, and Auto-merge merged the fix, such as a change to only the relay's tests. [Change the relay later](../apps/bot-network/README.md#change-the-relay-later) says how.

A change of the ruleset merges nothing by itself: a pull request that meets the new rules merges with its next check or status.
