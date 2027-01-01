# moody-blues

![A purple armored figure fans out a trail of diff cards and points at a red crack splitting one card](./assets/hero.webp)

> **English (`README.md`)** | [日本語 (`README.ja.md`)](./README.ja.md)

An Automation in which an Orca Bot has a worker in a separate context verify your open PRs and stores the findings as immutable JSON artifacts. The worker is told not to change code, push, or post. That is an instruction only: nothing in its environment blocks a write.

Like Moody Blues replaying a scene to uncover what went wrong, it verifies a PR's changes in a separate context and records the failures it finds as artifacts.

- A precheck (no LLM) checks that the `pstack` skills you enabled exist for the resolved Coding Agent, then runs one GitHub GraphQL call on a schedule to inspect your open PRs in the configured repositories, and those of the [other authors you list](#whose-prs).
- On its first run (when `seen.json` does not exist), the precheck records the current `head_sha` of those PRs, at most the 20 most recently updated, as a baseline and wakes no one. Only new PRs or new commits (`head_sha` changes) start verification after that.
- PRs are filtered by baseline `seen.json`, `exclude`, `require_ci_green`, optional `path_globs`, and whether an artifact already exists for the PR's current `head_sha`.
- PRs stacked on each other are verified from the bottom up. PRs that are not in one stack are verified at the same time. See [Which PR is verified next](#which-pr-is-verified-next).
- When a new head only took in the base branch and the PR's own diff is the same byte for byte, the precheck carries the previous result over, with no worker. See [Carrying a result over](#carrying-a-result-over).
- Each matching PR is verified in a separate worker context. By default the worker only reads, by the review prompt that OpenAI publishes for Codex. [Another read-only review](#add-a-read-only-review) is one more folder. You can add three skills of `pstack`, which may run code. See [What verifies a PR](#what-verifies-a-pr).
- Workers never edit files, commit, push, comment on PRs, submit reviews, change labels, or close/merge PRs.
- Results are stored as immutable `1 PR x 1 SHA = 1 JSON` files under `artifacts_dir` (default `state/verifications/`). A new commit (`head_sha`) triggers a fresh verification automatically. The first review runs in `full` mode, and subsequent commits run in `incremental` mode against the latest verified artifact SHA when that commit is still an ancestor.

## The flow in detail

A stack is verified from the bottom up. While a lower pull request is likely to change without a person, the ones above it wait, for six hours at most. With [`crazy_diamond_outlook`](#configuration) set, they also wait while crazy-diamond is about to fix a lower one.

[How to read the pictures](../../README.md#how-the-automations-work) explains the tags and the lines.

![The precheck, a program, looks every minute for commits to verify on your open pull requests, drafts too, and on those of the authors you list. It verifies nothing now when CI is not green, when a pull request below in the stack still changes, or when the commit is already verified. When the commit only took in its base and no finding is undecided, a program carries the last result over to the result file. All others go to a verifying worker, another AI that is told not to edit; at most four work at once. state.py write-artifact, a program, lets findings of P0 and P1 block the merge and makes those of P2 and P3 suggestions, sets the verdict, and saves the result file, one per commit. With report_to set, a program also writes a report, on the pull request or as a page in Notion. The agent, an AI, reads the result after the worker's report and comments pass or fail on the Orca item. It asks nothing, and you read it. With verifier_artifacts_dir set, crazy-diamond reads the result file.](./assets/flow.svg)

## Requirements

- Python 3 (standard library only)
- The GitHub CLI (`gh`), logged in with `gh auth login` as you
- The Orca CLI (`orca`)
- For `report_to: notion` only: Codex with a Notion connector

## Install

Create the bot in Orca first. Then run this with the bot's home and name as `orca bot list` shows it.

```bash
orca/automations/moody-blues/install.sh ~/.orca/bots/<bot> --bot "<bot name>" --set timezone=Asia/Tokyo
```

- Writes `<bot home>/skills/moody-blues/SKILL.md`, pointing to this folder's `skills/moody-blues/SKILL.md`, and links `<bot home>/scripts/moody-blues` to this folder's `scripts/`.
- Copies `config.example.yaml` to `<bot home>/config/automations/moody-blues.yaml` if it does not exist.
- Registers the Automation "Moody Blues" on the bot, disabled, from `automation.json` and `prompt.md`. `--set schedule=<cron>` changes the schedule.
- Rerunning is idempotent. See [the installer](../../README.md#install-an-automation) for options.

## Configuration

Edit `<bot home>/config/automations/moody-blues.yaml`.

| Setting | Default | Meaning |
|---|---|---|
| `repositories` | none (required) | Non-empty list of `OWNER/REPO` repositories to inspect |
| `authors` | `"@me"` (you) | Non-empty list of whose PRs are verified. See [Whose PRs](#whose-prs) |
| `path_globs` | omitted (all PRs match) | Optional non-empty list of globs. A PR matches when any changed file matches at least one glob |
| `exclude.labels` | none | PRs with any of these labels are skipped |
| `exclude.branches` | none | PRs whose head branch matches any of these globs are skipped |
| `exclude.drafts` | `"false"` | `"true"` skips draft PRs |
| `checks` | `codex_review: true`, others `false` | [What verifies a PR](#what-verifies-a-pr) (`codex_review`, `pstack_interrogate`, `pstack_blast_radius`, `pstack_thermos`). At least one must be `true`. If `checks` is present in the YAML, omitted keys default to `false` |
| `require_ci_green` | `true` | Verify only PRs whose latest commit checks all passed |
| `max_parallel_workers` | `4` | Verification workers running at once (`>= 1`), as a safety valve. See [Which PR is verified next](#which-pr-is-verified-next) |
| `state_dir` | `state/moody-blues` | State directory relative to the bot home |
| `artifacts_dir` | `state/verifications` | Directory for immutable verification JSON files, relative to the bot home |
| `crazy_diamond_outlook` | unset (moody-blues works alone) | Path of the `outlook.json` of a [crazy-diamond](../crazy-diamond/README.md#what-moody-blues-reads) that works on the same PRs, relative to the bot home (for example `state/crazy-diamond/outlook.json`). See [Which PR is verified next](#which-pr-is-verified-next) |
| `report_to` | `none` | Where the report of a verification goes: `none`, `github` (on the PR, in private repositories only), or `notion` (a page in Notion). See [The report](#the-report) |
| `notion.link_name` | none | The name of Codex's Notion connector. Required with `report_to: notion` |
| `notion.data_source` | none | The Notion data source of the pages, as `collection://<UUID>` or its UUID. Required with `report_to: notion` |
| `publish_commit_status` | `false` | When `true`, the precheck shows the state of the verification on each PR. See [The commit status on a PR](#the-commit-status-on-a-pr) |
| `commit_status` | `moody-blues` | The name of that commit status, in one line |
| `worker_models` | inherit | Optional `default`-only worker model overrides (same structure as `aerosmith`) |

### What verifies a PR

A check is a read-only review or a skill of `pstack`. A read-only review is a folder in `prompts/`; its key in `checks` is the name of the folder with `_` for `-`.

| Key in `checks` | Name in the results | What the worker does |
|---|---|---|
| `codex_review` | `codex-review` | Reads the diff and the code around it, by the review prompt of Codex. It runs no code and no test, and starts no other agent |
| `pstack_interrogate` | `interrogate` | Runs that skill of `pstack`, which may run code to prove a finding |
| `pstack_blast_radius` | `blast-radius` | The same with that skill |
| `pstack_thermos` | `thermos` | The same with that skill |

**`codex_review` does not need Codex.** It uses only the prompt that OpenAI publishes in the source of Codex, and the worker follows it with the model you set for [workers](#worker-models). A copy of the prompt is in this repository, so there is nothing to install.

It takes much less time than the skills of `pstack`, and it finds less. It reports only what the PR itself broke, and proves nothing by running it. Turn on a skill of `pstack` where a missed problem costs more than the wait. With both kinds on, the worker finishes the read-only reviews without running anything, and then runs the skills under their own rules.

#### The folder of a read-only review

Everything that sets one read-only review apart is in its folder, such as `prompts/codex-review/`. The scripts treat every folder alike; only the default, `codex_review: true`, names one.

- `upstream.md` is an unmodified copy of a public prompt, and `upstream.json` says which file and commit it comes from. `LICENSE` is its license, and `NOTICE` its notice when it has one. The prompt of Codex is under the Apache License 2.0.
- `substitutions.json` lists the texts that are replaced, each with the reason: those only the original tool understands, and the output format when it is not JSON. What the review looks for stays as its author wrote it.
- `review.json` holds what moody-blues adds. All four keys are required:

  | Key | Holds |
  |---|---|
  | `severities` | Each severity in the words of the review, and whether it is `blocking` or `suggestion` here. `{}` for a review that gives none |
  | `without_severity` | `blocking` or `suggestion`, for a finding the review gave no severity |
  | `worker_rules` | Rules for the worker in this review only, such as starting no subagent; may be `[]` |
  | `settings_hint` | The hint that Bot Config shows below the setting, in Japanese |

For Codex, `P0` and `P1` are `blocking`, and `P2`, `P3`, and no priority are `suggestion`.

`scripts/review_prompt.py <review>` makes the replacements and prints the prompt for the worker, with the rules and the severities of `review.json` after it. It refuses a folder that lacks a file, a copy whose sha256 is not the one in `upstream.json`, a text to replace that is not in the copy exactly once, an entry without a reason, and a `review.json` with a wrong key or value. The tests run the same checks on every folder.

To take a newer prompt, replace `upstream.md`, and update `commit` and `sha256` in `upstream.json`.

#### Add a read-only review

1. Add a folder with the files above. Its name is words of lowercase letters and digits, joined by `-`, and does not start with `pstack-`. The setting, its place in Bot Config, and the checks of the worker's input follow from the folder. The setting is off until someone turns it on.
2. **The review must end with JSON.** moody-blues saves [the original](#originals) only as JSON. When the prompt answers in Markdown or prose, change its output part to JSON with `substitutions.json`. Take out in the same way what a worker must not do, such as posting comments.
3. Name the setting in `config.example.yaml` and in the table above.

It fits a review whose findings each have a file. What moody-blues saves of a finding is the same for every review.

### Whose PRs

By default, moody-blues verifies only your own PRs. `authors` lists whose PRs it takes instead: `"@me"` for you, a GitHub login for a person, and a login with `[bot]` for a bot. There are no wildcards.

```yaml
authors:
  - "@me"
  - "dependabot[bot]"
```

- **The code of whoever you list in `authors` can run on this computer.** The skills of `pstack` run the code of a PR to verify it. For a read-only review the worker is told to run none, but nothing blocks it. List only those you would let do that.
- A PR from a fork is verified only when it is your own.
- The open PRs of an author you add later count as new and are verified. The baseline holds only the PRs of the first run.
- The limit of the 20 most recently updated PRs is one limit for all authors together.

### CI green rule

When `require_ci_green` is `true`, only PRs with `ci == "green"` are selected:

- **Zero checks is not green:** if a PR has no commits, no `statusCheckRollup`, or `0` check contexts, `ci_status` returns `"none"`, so the PR is skipped when `require_ci_green: true`.
- `CheckRun`: `status != "COMPLETED"` is `"pending"`. `conclusion` in `{"SUCCESS", "NEUTRAL", "SKIPPED"}` is green; every other conclusion (including `CANCELLED` and `FAILURE`) fails.
- `StatusContext`: `state == "SUCCESS"` is green; `state` in `{"PENDING", "EXPECTED"}` is `"pending"`; every other state fails.
- **Of several runs of one check only the newest counts:** when a later run replaces one that failed or was cancelled, the older one is no failure. GitHub keeps both. A newest run that was cancelled still fails.
- **All checks together:** if any check is pending, status is `"pending"`. Otherwise it is `"failed"` if any check failed, and `"green"` if none did. `precheck.py` reads every check, with further GraphQL calls when a PR has more than 100.
- **A status that an Automation wrote does not count:** a `StatusContext` with `#automation-status=` in its `targetUrl` is left out before these rules, whatever its state. GitHub's `rollup.state` includes it, so `ci_status` does not read `rollup.state`.

Set `require_ci_green: false` to include `"none"`, `"pending"`, and `"failed"` PRs.

### `path_globs` behavior

Patterns support `**/`, `/**`, `**`, `*`, `?`, and character classes `[...]`.

- `**/migrations/**` matches both `migrations/001.sql` and `apps/api/migrations/sub/001.sql`.
- It does not match `apps/api/notmigrations/001.sql` or `apps/api/migrations.sql`.
- When a PR has more than 100 changed files (`files.totalCount > len(files.nodes)`), `precheck.py` fetches the complete file list with `gh api --paginate --slurp repos/<repo>/pulls/<number>/files`.

### Worker models

`worker_models` supports only `default` (no `by_event`), matching `aerosmith`:

```yaml
worker_models:
  default:
    claude:
      model: claude-opus-5-6
      effort: high
    antigravity:
      model: gemini-helium-high
```

Resolution follows `orca/lib/worker_model.py` (`config/automations/moody-blues.yaml` -> `<bot home>/config/worker-models.yaml` -> `<bots_root>/_orca/worker-models.yaml` -> agent default). When `<bot home>/bot.json` is missing and `--agent` is not passed, `worker_model` and `worker_start_args` are omitted.

## Which PR is verified next

Two separate questions decide when a PR gets its worker. `state.py show` prints the answer for each PR under `heads`, in `waiting`, as of the last precheck.

**May it start?** This depends only on the PR and on the PRs of its stack. PR B is stacked on PR A when A's head branch is B's base branch, in one repository. A verification of B is out of date as soon as A changes, because the change comes up into B. So a PR waits while a PR below it, at any depth, is expected to change without a person. Six hours in a row on the same head are the most it waits:

| State of the lower PR | The upper PR |
|---|---|
| Its checks run, or its head is new and has had no check for less than 10 seconds | Waits |
| It is being verified, or is itself next | Waits |
| crazy-diamond has not looked at it, at its new head, or at the findings just saved for it yet, has findings, a comment, a conflict, or a failed check to handle, or is fixing it | Waits |
| Its checks still run, and crazy-diamond would fix a failure | Waits |
| `crazy_diamond_outlook` is set and [cannot be read](#when-the-state-of-crazy-diamond-cannot-be-read) | Waits, also after 6 hours |
| It is verified, and only a person's decision is left | Goes ahead |
| Its checks failed and nobody fixes them, or it has no checks | Goes ahead |
| `exclude` matches it (a draft with `drafts: "true"`, too), `path_globs` does not, or it is in the baseline | Goes ahead |
| crazy-diamond holds it, is at its round limit, or excludes it | Goes ahead |
| The time in its `work_from` has passed: crazy-diamond takes it up from then on, although `outlook.json` was written before | Waits |
| It is merged, closed, of somebody not in `authors`, in another repository, or not among the 20 PRs of the search | Goes ahead |
| Any other state that waits, after 6 hours in a row on the same head | Goes ahead |

moody-blues reads the crazy-diamond states from the file `crazy_diamond_outlook` names, and runs nothing of crazy-diamond. Without the setting, no PR waits for crazy-diamond. Single PRs, separate stacks, and PRs on the same base branch never wait for each other. Neither do PRs stacked on each other in a circle, and a PR from a fork counts as below nothing.

**Is there a free slot?** `max_parallel_workers` is only a safety valve for the computer and the usage quota, never a way to put PRs in order. A PR that may start and finds no free slot stays in line. The next precheck after a worker ends starts the PR that has waited longest, and does not wait for the other workers. One PR never has two workers. A PR with a free slot also waits until [there is room for one more worker](../../README.md#is-there-room-for-one-more-worker).

### When the state of crazy-diamond cannot be read

`crazy_diamond_outlook` is set, and the file is missing, is not JSON, has another shape, or no precheck of crazy-diamond has written it for 90 minutes. Then nobody knows what crazy-diamond will still do:

- A PR with an open PR below it waits until the file can be read. `waiting` says why. The other PRs are verified as usual.
- A PR waits too when it could be [carried over](#carrying-a-result-over) only if somebody decided on its earlier findings. No worker starts on it.
- A file that is gone for a moment does not start the 6 hours of a wait again. After 30 minutes without it, a wait for crazy-diamond starts from zero.
- After 30 minutes in a row, the agent puts a Needs you item on `state/moody-blues/outlook_unreadable.json`, and runs `state.py ack-outlook-unreadable <item>`. You are reminded [once a day](../../README.md#what-still-waits-for-you-comes-back-each-day) until the file can be read. Get crazy-diamond running again, or remove the setting to let moody-blues work alone.

### A worker that ends without a result

The precheck asks Orca every 5 minutes about each worker that `workers.json` says runs. When the worker ended and nobody ran `state.py done` for it within 10 minutes, the slot is free again and the PR goes to the back of the line. The same happens to a PR whose agent died before it recorded a dispatch, after 15 minutes, and to a worker Orca could say nothing about for 6 hours. A saved artifact frees the slot at once. A worker that Orca says is alive keeps its slot, however long it runs; stop it with `orca orchestration worker-stop`. A head whose workers failed twice waits 30 minutes before the third try, and 30 minutes more before each further one.

After a restart, Orca may say that a worker ended which still works. So the precheck keeps asking during those 10 minutes, and once more at their end. When Orca says that the worker is alive, the worker keeps its record. When Orca gives no clear answer at the end, the precheck waits for one, for up to 6 hours.

Each start has its own `run` id. A worker's first step is `state.py started` with that id. When it fails, the PR has another worker, and this one writes nothing. `write-artifact --run` refuses a run that is no longer the PR's worker.

### Carrying a result over

A PR that takes in its base branch gets a new head with nothing new to verify. The precheck saves the artifact for that head itself, without a worker and without a slot, when all of this holds:

- The previous artifact has a `base_sha`, and its `target_sha` is an ancestor of the new head.
- The PR's own diff (`<base>...<head>`, from GitHub) is the same byte for byte at both heads, line numbers included, and names as many files as the PR has.
- For every finding that may still be wrong at the previous head, also one of an older run that no later run saw solved, the newest decision in crazy-diamond's records declines it or asks the owner about it. `fixed` is no such decision, because only a verification can tell. A decision on a suggestion does not cover the same finding raised as `blocking`. Without crazy-diamond, a PR with such findings is never carried over. While its state cannot be read, a PR waits when only this rule is open.

In every other case, also when GitHub does not answer, a worker verifies the head. `needs_worker` in `heads.json` says why. The artifact is the one a worker writes for a clean base-branch merge (`"skills_run": []`), with every earlier finding as `not_checked`, and its [report](#the-report) goes the same way. One run spends at most 15 seconds on comparing and goes on in the next one.

## The commit status on a PR

With `publish_commit_status: true`, the precheck writes a commit status on the head of each PR, under the name in `commit_status`. GitHub then shows there how far the verification is, in one Japanese sentence. The sentence has counts, never the text of a finding. The status opens the PR, and with `report_to: notion` the page of the report once there is one, also when the PR was merged or closed before that.

| State | When |
|---|---|
| `pending` | A worker verifies the head, the PR waits for its turn or for CI, its CI has not passed, or the head is in the baseline |
| `success` | The head is verified, and no finding that blocks the merge stands |
| `failure` | The head is verified, and a finding that blocks the merge stands. One of an earlier run stands until a run sees it solved |
| `error` | Verification cannot start, three or more workers in a row ended without a result, or the saved result cannot be read |

- **No status:** a PR that `exclude` or `path_globs` leaves out gets none. One it already has stays, because GitHub cannot delete a status. A PR with more than 100 changed files gets none until it is known whether `path_globs` takes it.
- **Who writes it, and when:** only the precheck, at the end of a run, and only where GitHub shows another state, sentence, or link. The first run, which records the baseline, writes none. When several PRs have the same head, it gets the worst of their states.
- **Permission:** the `gh` user needs push access to the repository. When GitHub refuses the status, or something else already writes one with that name, the precheck leaves it (exit code `13`), and the agent puts one Needs you item on `state/moody-blues/stop.json`. Verification goes on.
- **A finding you declined:** the head stays `failure`, because the status says what the verification found and not what you decided.
- **With crazy-diamond:** these statuses are no CI to it, so it starts no worker for one that is `failure`.
- **Another name:** when a ruleset requires the status, change the name in the ruleset first and then in `commit_status`.

## Verification artifacts

Each completed verification writes one immutable file:

```text
<artifacts_dir>/<owner>__<repo>__<pr_number>__<sha>.json
```

`repo` must be a valid `OWNER/REPO` with no `.` or `..` segments, `pr_number` must be a positive integer, and `target_sha` must match `^[0-9a-fA-F]{7,64}$` (normalized to lowercase). `artifact_path` resolves real paths and rejects path traversal and symlinks.

```json
{
  "schema_version": 1,
  "repo": "example-org/example-app",
  "pr_number": 42,
  "pr_title": "Sign in with an account of another service",
  "target_sha": "abc1234",
  "base_sha": "9876543",
  "created_at": "2026-12-21T10:00:00Z",
  "review_mode": "incremental",
  "previous_sha": "0123456",
  "skills_run": ["interrogate"],
  "verdict": "fail",
  "production_impact": "None. Sign-in is still switched off.",
  "before_release": "Does sign-in work with the real account service?",
  "spec": {
    "purpose": "People can sign in with an account they already have.",
    "example": {
      "situation": "Someone opens the app for the first time on May 1.",
      "steps": ["They choose the other service and agree there.", "The app opens, and they are signed in."]
    },
    "note": null,
    "exceptions": [{"when": "The link is older than 10 minutes", "what": "The app asks them to start again", "money_loss": null}],
    "decisions": [
      {
        "id": "S1",
        "summary": "A sign-in link works for 10 minutes.",
        "topic": "How long a token works",
        "value": "10 minutes",
        "reason": "Twice the slowest sign-in measured",
        "source": {"kind": "design", "ref": "Design page, section 2", "url": "https://example.com/design", "date": "2026-12-01"}
      }
    ]
  },
  "checked": [{"by": "verifier", "text": "A link older than 10 minutes is refused"}],
  "unchecked": ["Sign-in through the real service"],
  "findings": [
    {
      "id": "F1",
      "skill": "interrogate",
      "severity": "blocking",
      "file": "src/auth.py",
      "line": 88,
      "summary": "A used link signs in again",
      "situation": "Someone opens the same link a second time.",
      "impact": "Anyone who copies the link can sign in as that person.",
      "cause": "Using a link does not mark it as used.",
      "decision_ids": ["S1"],
      "proposed_fix": "Let each link work only once.",
      "failure_path": "POST /callback with a reused nonce bypasses expiry check on line 88"
    }
  ],
  "past_findings": []
}
```

`write-artifact` refuses an artifact that lacks one of these fields or has one over its limit, and names the field. A field with a limit is one line that the reports show. Longer text goes in the field in the last column. The report folds `failure_path`. It does not show the other fields of that column, which stay in the JSON for the next run and for crazy-diamond's questions.

| Field | Holds | At most | Longer text goes in |
|---|---|---|---|
| `pr_title` | The PR's title | | |
| `production_impact` | What it does to production today, the conclusion first | 80 characters | `checked` |
| `before_release` | What a person must check before the release, or `null` | 80 | `unchecked` |
| `spec.purpose` | Who can do what after this PR | 60 | `spec.exceptions`, `spec.decisions` |
| `spec.example` | One typical case: `situation` and 1 to 5 `steps`, or `null` | 60 each | `spec.exceptions` |
| `spec.note` | One more thing the example does not show, or `null` | 80 | `spec.exceptions` |
| `spec.exceptions` | `{"when", "what", "money_loss"}` rows of how it can go differently; may be `[]` | | |
| `spec.exceptions[].money_loss` | When a user of the product loses money by it though it works as designed: who, how much, and how it is put right. The report shows every such row, with the `when` of the row before it, which may then have 60 characters and one line. `null` otherwise | 70 | `what` |
| `spec.decisions` | The choices that shape the behavior, each with `id`, `summary`, `topic`, `value`, `reason`, and `source`; may be `[]` | `summary` 60 | `value`, `reason` |
| `source` | `kind` (`owner`, `design`, `external`, `ai`, or `unknown`) and `ref`, with an optional `url` and `date` (`YYYY-MM-DD`) | | |
| `checked` | `{"by", "text"}` rows; `by` is `verifier` (ran it), `pr_test`, or `code_read`. Not empty when anything in `checks` ran | | |
| `unchecked` | What nobody checked; may be `[]` | | |
| `findings[].severity` | `blocking` or `suggestion`. In the input only for a skill of `pstack`. See [Noise prevention](#noise-prevention) | | |
| `findings[].original_severity` | Only in the input and only for a read-only review, where it is required: the severity in the words of the review, such as `"P1"`, or `null`. It is not saved | | |
| `findings[].summary` | The harm, as a heading | 50 | `failure_path` |
| `findings[].situation` | When it happens | 90 | `failure_path` |
| `findings[].impact` | What people see | 70 | `failure_path` |
| `findings[].cause` | Why it happens | 70 | `failure_path` |
| `findings[].proposed_fix` | How to fix it | 70 | `failure_path` |
| `findings[].title` | The heading instead of `summary`. Only for an earlier finding whose `summary` is over the limit; saved for every finding | 50 | `failure_path` |
| `findings[].decision_ids` | Ids of `spec.decisions` the finding comes from, the closest first; may be `[]` | | |

`write-artifact` adds `base_sha`, the base commit that `state.py next` gave the worker of `--run`, and refuses it in the input. Without `--run`, as after a verification by hand, it is `null`.

The saved fields of a finding are the same for every read-only review and every skill of `pstack`. What only one review has, such as its own severity or a confidence, is in the original.

### Originals

The JSON that a read-only review ended with is saved too, as the review gave it, one file for each review:

```text
state/verification-originals/<owner>__<repo>__<pr_number>__<sha>__<review>.json
```

- It is for a person who wants to see what the review said. No program reads it, and it is not on the PR, in a commit status, in Notion, or in a report. No setting moves the folder.
- It is always JSON. `write-original` refuses Markdown and prose. It checks nothing else: the keys are those of the review.
- The worker saves it before the artifact, also when the review found nothing. `write-artifact` refuses an artifact whose `skills_run` names a read-only review without an original for that commit. It looks only whether the file is there.
- It is never overwritten. When a worker ended between the original and the artifact, the next worker of that commit goes on with the saved original, so that the two agree.
- A skill of `pstack` has none, and neither has a run that ran no review.

### Finding numbers

`write-artifact` sets `findings[].id`, so the input has no `id`. The number belongs to the PR, not to one run: `orca/lib/verification_artifacts.py` walks the PR's saved artifacts from the oldest and gives each finding it has not seen the next number. A finding is the same one when its `skill`, `file`, and `summary` are the same. A number is never given to another finding, and crazy-diamond counts the same way, so finding 2 is the same finding in both reports, however many times the PR is verified. A finding an earlier artifact already has may keep a `summary` over the limit, because other words would make it a new finding. The new artifact's `created_at` is always after the newest saved one, so no number changes later. One artifact cannot hold the same finding twice.

### Past findings

`past_findings` has one entry for each finding an earlier artifact of the PR raised and this one does not. `write-artifact` refuses an artifact that leaves one out, and names it by number and summary. `state.py earlier-findings` prints what there is to write about. The entries play no part in the verdict, the numbers, or what wakes crazy-diamond.

A finding stays as it was raised. The report shows a past finding as the first artifact that raised it has it: the texts, the decision it comes from, the severity, the place, and the reproduction, with the date and commit of that run. No later run changes that part of the report, except to add once what no artifact had saved. What a run saw of it later is in the entry. The first line of the report warns of the ones that block the merge, and only crazy-diamond's [`verification-triage`](../crazy-diamond/README.md#the-published-report) shows it for each finding, next to what was decided. Without crazy-diamond, it is in the JSON only.

| Field | Holds | At most |
|---|---|---|
| `id` | The number of the finding, such as `F1` | |
| `status` | What this run saw: `resolved`, `remains`, or `not_checked` | |
| `checked_by` | `verifier`, `pr_test`, or `code_read`; `null` for `not_checked` | |
| `status_note` | What was done and seen, or why nobody looked | 70 characters |
| `title`, `situation`, `impact`, `cause`, `proposed_fix` | As in `findings`. Only what no earlier artifact has | 50, 90, 70, 70, 70 |
| `decision_ids` | As in `findings`. Only when no earlier artifact has it, and optional | |

- `id`, `status`, `checked_by`, and `status_note` are all an entry needs in every run. A finding saved before one of the texts existed needs that text once, and `write-artifact` names it. The oldest saved text counts, and `write-artifact` refuses other words for it. The same holds for the `title` of a finding raised again.
- With `"skills_run": []` nothing was checked, so `write-artifact` lists the earlier findings itself as `not_checked` and refuses a status.
- `write-artifact` adds `fingerprint`, by which crazy-diamond finds the finding.

`write-artifact` checks the shape only of what it writes. An artifact saved in an older shape still counts as verified, still serves as the previous artifact, and still appears in the history with its findings.

### Full and incremental verification

When `precheck.py` selects a PR, it inspects `artifacts_dir` for the latest valid `schema_version: 1` artifact matching the same `repo` and `pr_number` with a different `target_sha`:

- Candidates are ordered by parsed `created_at` in UTC descending, with filename descending as the deterministic tie-break.
- Corrupt JSON, non-object files, unsupported `schema_version`, invalid `target_sha`, and missing or invalid `created_at` are skipped with a warning on stderr. Artifacts for other repos or PR numbers and symlinks are ignored silently.
- If no previous artifact exists, `pending.json` sets `"review_mode": "full"` and `"previous_sha": null`, and the worker verifies the full PR diff (`base_sha...head_sha`).
- If a previous artifact exists, `pending.json` sets `"review_mode": "incremental"` and `"previous_sha": "<prev_target_sha>"`.
  - If `previous_sha` is missing locally or is not an ancestor of `head_sha` (rebase, force-push, or shallow clone), the worker falls back to `full` verification and records `"review_mode": "full"` and `"previous_sha": null`.
  - When `previous_sha` is an ancestor of `head_sha`, the worker excludes unrelated upstream changes from base-branch merges by intersecting `<previous_sha>..<head_sha>` with the PR's own changed files (`git diff --name-only <base_sha>...<head_sha>`) and inspecting non-merge diffs (`git log --no-merges -p <previous_sha>..<head_sha> -- <pr_files>`).
  - If the update is only a clean base-branch merge with no meaningful new PR-side diff, the worker skips running skills and writes `"skills_run": []`, `"verdict": "pass"`, `"findings": []`, `"review_mode": "incremental"`, and `"previous_sha": "<previous_sha>"`. It does not skip while nobody has decided on a finding of the previous artifact; it checks that finding again.
- In `incremental` mode, `write-artifact` copies `spec` and `production_impact` from the artifact of `previous_sha` when the input leaves them out, so the worker writes them only when they changed. With `"skills_run": []` it copies `checked`, `unchecked`, and `before_release` too, so the report of a base-branch merge keeps the spec. When the previous artifact lacks such a field or holds one that today's checks refuse, it exits `1` and says which keys to write.

`review_mode` and `previous_sha` are optional fields on `schema_version: 1` artifacts. When both are omitted from `write-artifact` input and CLI flags, both keys are omitted from the saved JSON to stay compatible with `crazy-diamond`.

### Noise prevention

`normalize_artifact` enforces four mechanical rules before writing:

1. **Severity of a read-only review:** it follows from `original_severity`, by the table in the [folder of the review](#the-folder-of-a-read-only-review). A word that is not in the table is refused. With `null`, a finding raised again keeps the severity of the last artifact that raised it, and a new one gets `without_severity`. An input with a `severity` is refused, and so is a finding that comes out `"blocking"` without a `failure_path`.
2. **Demotion:** a finding of a `pstack` skill with `severity: "blocking"` whose `failure_path` is missing, `null`, empty, or whitespace-only is automatically demoted to `"suggestion"`.
3. **Verdict recomputation:** `verdict` is always recomputed from the final findings: `"fail"` if at least one finding remains `"blocking"`, otherwise `"pass"`.
4. **Review metadata validation:** `review_mode: "full"` requires `previous_sha` to be absent or `null`; `review_mode: "incremental"` requires a valid `previous_sha` different from `target_sha`. `skills_run: []` is allowed only when `review_mode` is `"incremental"` and `findings` is empty.

Writes use a temp file in `artifacts_dir` with `flush()`, `os.fsync()`, `os.replace()`, and directory fsync. If the file for `(repo, pr_number, target_sha)` already exists, writing fails with exit code `3`.

## Commands

### `pstack` skill availability precheck

When the Coding Agent is known (`claude`, `antigravity`, or `codex`), `precheck.py` verifies before querying PRs that every `pstack` skill enabled under `checks` exists in that agent's environment. A read-only review needs nothing installed, so without a skill of `pstack` there is nothing to check:

| Agent | Paths checked (under `--skills-home`, `MOODY_BLUES_SKILLS_HOME`, or `HOME`) |
|---|---|
| `claude` | `.claude/plugins/**/pstack*/skills/<skill>/SKILL.md`, `.claude/skills/<skill>/SKILL.md` |
| `antigravity` | `.gemini/config/plugins/pstack/skills/<skill>/SKILL.md`, `.gemini/skills/<skill>/SKILL.md` |
| `codex` | `.codex/skills/<skill>/SKILL.md`, `.agents/skills/<skill>/SKILL.md` |

If any enabled skill is missing:

- `precheck.py` does not select PRs for workers, records `state/moody-blues/missing_skills.json`, writes `pending.json` with `"prs": []` and `"missing_skills": {"agent": ..., "skills": [...], "searched": [...]}`, and exits `0`.
- The agent puts a Needs you item on `state/moody-blues/missing_skills.json` asking to install the missing `pstack` skill (`pstack-claude` / `open-pstack`) and rerun, then runs `state.py ack-missing-skills <item>`.
- While the same `(agent, skills)` pair remains marked `reported: true`, `precheck.py` exits `1` so it does not trigger duplicate wakeups, and the owner is reminded [once a day](../../README.md#what-still-waits-for-you-comes-back-each-day). Once the skills are installed, `missing_skills.json` is cleared automatically and normal PR checks resume.

When no `bot.json` exists and `--agent` is omitted, or for an agent outside those three IDs, the skill precheck is skipped.

### `precheck.py`

```bash
cd ~/.orca/bots/<bot>
python3 scripts/moody-blues/precheck.py --home . [--agent ID] [--skills-home DIR] [--dry-run]
```

#### First-run automatic baseline

When `state/moody-blues/seen.json` does not exist, the first run records the current `head_sha` of at most the 20 most recently updated open PRs (including excluded PRs, non-green CI, and PRs that do not match `path_globs`) into `seen.json` with an ISO8601 UTC `baseline_at` timestamp, prints `baseline: recorded <N> PRs; only new PRs or new commits from now on wake the agent`, and exits `1` without waking the agent.

- The `pstack` skill availability check runs before baseline recording. If a required skill is missing, `missing_skills` is reported and `seen.json` is not written until the skill is installed.
- `--dry-run` skips writing or removing state files (`seen.json`, `pending.json`, `missing_skills.json`, `outlook_unreadable.json`, `columns.json`, and `stop.json`).
- On subsequent runs, PRs whose `head_sha` matches `seen.json` are skipped even if `exclude`, `require_ci_green`, or `path_globs` changes. New PRs and existing PRs whose `head_sha` moved are evaluated normally.
- Entries whose `head_sha` moved are pruned from `seen.json`, and closed PRs are pruned when the search returns all open PRs (`issueCount <= 20`). `seen.json` and `baseline_at` are always kept so subsequent runs never re-baseline.
- Like `crazy-diamond`, the single GraphQL call reads at most the 20 most recently updated open PRs (`MAX_PRS = 20`) during both the initial baseline and subsequent runs.

| Exit code | Meaning |
|---|---|
| 0 | Found PRs to verify, a free slot, and room for a worker, or has to tell you about a missing skill or an unreadable `outlook.json`, and wrote `state/moody-blues/pending.json` (with `--dry-run`, it would be written) |
| 1 | Nothing to do, no free slot, no room for a worker, busy (`pending.json` is younger than 15 minutes, or another command holds `state.lock` for over 10 seconds), or baseline recorded |
| 2 | Usage error |
| 10 | Config error (also `report_to: github` with a public repository), invalid `seen.json`, or repository not found / inaccessible |
| 11 | `gh` is not logged in |
| 12 | `gh` missing, failed, or returned a GitHub API error |
| 13 | GitHub refuses the [commit status](#the-commit-status-on-a-pr), or something else writes one with that name. Verification goes on: a run with PRs to verify exits `0` |
| 14 | Nothing to do, and [the columns in Notion are wrong](../../README.md#reports-in-notion). Verification goes on: every other code comes before this one |

When `precheck.py` exits `10` to `13`, the reason is recorded in `state/moody-blues/stop.json`. `automation-precheck.sh` wakes the agent once for each new stop until `state.py ack-stop <since> <item>` marks it reported, and then [once a day](../../README.md#what-still-waits-for-you-comes-back-each-day) while it lasts. `<since>` is the `since` of the stop the agent told you about: when `stop.json` is about another stop by then, the command changes nothing and exits `1`.

What is wrong with the columns is in `state/moody-blues/columns.json`, apart from `stop.json`, so that neither hides the other. The agent puts it on an item linked to that file. `state.py ack-columns <since> <item>` marks it reported, and it comes back each day, in the same way as a stop. `state.py recheck-columns` deletes it, and the next precheck with a report to write has the columns looked at again at once.

### `state.py`

```bash
cd ~/.orca/bots/<bot>
python3 scripts/moody-blues/state.py --home . next
python3 scripts/moody-blues/state.py --home . started <OWNER/REPO#N> --run <run> --dispatch <id> [--item <N>]
python3 scripts/moody-blues/state.py --home . done <OWNER/REPO#N> --run <run>
python3 scripts/moody-blues/state.py --home . ack-stop <since> <item>
python3 scripts/moody-blues/state.py --home . unreported-stop
python3 scripts/moody-blues/state.py --home . ack-columns <since> <item>
python3 scripts/moody-blues/state.py --home . unreported-columns
python3 scripts/moody-blues/state.py --home . recheck-columns
python3 scripts/moody-blues/state.py --home . ack-missing-skills <item>
python3 scripts/moody-blues/state.py --home . reminder-due
python3 scripts/moody-blues/state.py --home . remind
python3 scripts/moody-blues/state.py --home . ack-outlook-unreadable <item>
python3 scripts/moody-blues/state.py --home . show
python3 scripts/moody-blues/state.py --home . blood-trial
python3 scripts/moody-blues/state.py --home . write-original <OWNER/REPO> <PR_NUMBER> <SHA> <review> [--run R] [--input-file PATH]
python3 scripts/moody-blues/state.py --home . write-artifact [--run R] [--input-file PATH] [--review-mode MODE] [--previous-sha SHA]
python3 scripts/moody-blues/state.py --home . list-artifacts [--repo OWNER/REPO] [--pr NUMBER]
python3 scripts/moody-blues/state.py --home . earlier-findings <OWNER/REPO> <PR_NUMBER>
python3 scripts/moody-blues/state.py --home . show-artifact <OWNER/REPO> <PR_NUMBER> <SHA>
```

`next` marks the first PR of `pending.json` running in `workers.json` and prints what its worker needs, or exits `1` when no PR is left, no slot is free, or a worker has to wait for room on the machine. When another worker has only just started, it first waits up to 90 seconds. When `pending.json` has `outlook_unreadable`, it prints only that, until `ack-outlook-unreadable` marks it reported. `started` records the worker's dispatch, and `done` deletes the record. Both exit `1` and change nothing when `<run>` is no longer the PR's worker.

`write-original` saves [the original](#originals) from `--input-file` or stdin and prints its path. It exits `0` on success, `3` when that original already exists, `1` when the input is no JSON, the review has no folder, or `<run>` is no longer the PR's worker, and `2` on usage error.

`write-artifact` reads JSON from `--input-file` or stdin, normalizes and writes it atomically, and prints the final artifact JSON. It exits `0` on success, `3` if the artifact already exists, `1` on validation/path/IO error, and `2` on usage error.

## The report

`report_to` says where the report goes. A program makes it from the saved JSON, without an LLM, and the JSON stays as it is.

**With `none`**, there is no report outside this computer, and `write-artifact` does not call `gh`.

**With `notion`**, each verified commit gets a page in Notion, and nothing of the report goes to GitHub. [Reports in Notion](../../README.md#reports-in-notion) says how to set it up. `write-artifact` and the [carry over](#carrying-a-result-over) only note in `state/moody-blues/reports.json` that a page is due. `write-artifact` notes it also while the config cannot be read, so that the page comes once the config is fixed. The next precheck starts `send_reports.py`, which writes it, and does not wait for it. A page that could not be written holds up neither the commit status nor a merge. The precheck names it on stderr, and a later run tries again.

**With `github`**, `write-artifact` saves the local JSON first and then calls `orca/lib/pr_artifact.py` to `PUT /repos/{owner}/{repo}/pulls/{pr_number}/artifacts/verification-report` via `gh api` with the report below. It asks GitHub first, and publishes only to a repository that GitHub says is private or internal, because anybody can read the report on a public one. A refusal counts as a failure. When one of the `repositories` is public, the precheck stops with exit code `10`. Publishing never deletes or rolls back the local artifact. On success the output JSON adds `"pr_artifact_published": true`. On failure it warns on stderr, keeps the local JSON, adds `"pr_artifact_published": false` and `"pr_artifact_error"`, and still exits `0`.

The report is in Japanese (`orca/lib/verification_text.py`). In order, it shows the result, the impact on production, what to check before the release, every way users of the product lose money by design, what the PR makes possible with one example, the findings, with the ones that block the merge first, every past finding by number [as it was found](#past-findings), and a table of this and every past verification. The first line counts the past findings, and names those that block the merge and remain or were not checked. Such a finding makes the result there a fail even when this verification found nothing new, unless the last check saw it solved. The commit status and the result column in Notion go by the same count, while the table shows the verdict of each verification alone. The money lines are the `spec.exceptions` rows with a `money_loss`, each as its `when` and its `money_loss`; they are no findings, so the verdict and the counts leave them out. In Notion, a page lists the verifications up to its own commit. A crazy-diamond that reads the artifacts publishes [its own report](../crazy-diamond/README.md#the-published-report) on the same commit. The place and the reproduction of each finding are folded. The report does not show the rest of `spec.exceptions` and `spec.decisions`, `checked`, or `unchecked`.

## Enable the Automation

```bash
orca automations edit <id> --enabled
```

The Automation runs with `--results-to none`, so the final message of a run it starts reaches no one, and the run ends with `NO_REPLY`. Updates go on each case's Orca item (looked up via `orca bot item list --link <link>`), and a run with nothing to verify writes nothing.

moody-blues only verifies. Either verdict adds a comment to the PR's item, for a `fail` with the PR's URL and each `blocking` finding, and parks the item as Waiting. When a question to you on the item, such as one from crazy-diamond, is still unanswered, the item stays Needs you with that question. After a `fail`, the agent's last message in its conversation in Orca also says that verification failed.

It never asks what to do about a finding. crazy-diamond decides that when its [`verifier_artifacts_dir`](../crazy-diamond/README.md#configuration) names the folder of the results; without it, the finding waits for you. moody-blues asks you something only when it cannot verify or cannot write the [commit status](#the-commit-status-on-a-pr): the precheck stopped on an error, a [`pstack` skill is missing](#pstack-skill-availability-precheck), or [the state of crazy-diamond cannot be read](#when-the-state-of-crazy-diamond-cannot-be-read).

## Let the factory start the work

`scripts/moody-blues/jobs.py` does the precheck's part for a factory that decides when each job starts. Do not run it beside the Automation; use one or the other. Only `scan --look` may run beside it.

```bash
python3 scripts/moody-blues/jobs.py --home . scan          # all the work there is now, as JSON
python3 scripts/moody-blues/jobs.py --home . scan --look   # the same JSON, and writes nothing in state/
python3 scripts/moody-blues/jobs.py --home . take <id>...  # writes pending.json with these jobs for the next run of the agent
```

- `scan` reads and saves what a precheck does, the artifact of a PR that needs no worker and the commit statuses too.
- No PR waits for the work of crazy-diamond here, because the factory sees the jobs of both. From `crazy_diamond_outlook` it reads only which findings somebody decided on. When it cannot, a worker looks at the PR.
- `take` exits 3 and writes nothing when one of the jobs cannot start any more.
- A precheck stop and wrong columns in Notion are jobs too. After `take` for them alone there is no `pending.json`, so the agent looks at `stop.json` and `columns.json`. Taken together with other jobs, they stay for a later run.
- What `automation-precheck.sh` notes of a crash is no job. When `jobs.py` itself crashes, it exits 1 with the traceback on stderr.

## Tests

```bash
./orca/automations/moody-blues/tests/test-moody-blues.sh
```

Tests run against `tests/fake_gh.py` inside isolated temporary directories and never call GitHub, Codex, or Notion.

What the precheck does is decided by `turns.decide` in `scripts/turns.py`, a function that takes JSON, gives JSON, and touches nothing else. The run also checks every decision its tests led to. With `MOODY_BLUES_DECISIONS=<folder>`, it keeps them in `<folder>/decisions.jsonl`, one `{"facts", "answer"}` per line.

### The same decision in Blood

`blood/` holds the same function written in [Blood](https://github.com/anomalyco/blood), to try the language on real decisions. **The precheck acts only on the answers of `scripts/turns.py`**, and `install.sh` builds nothing. When you change `turns.decide`, change `blood/src/` too.

It needs the version of Blood that `blood/package.blood` names, in `~/.blood/toolchains/v<version>/`, and a C compiler. `blood/build.sh` builds it in `~/.local/share/moody-blues/` when its source or the Python that decides has changed, and prints the path of the command. The command takes the facts on stdin and prints the answer:

```bash
"$(./orca/automations/moody-blues/blood/build.sh)" <facts.json
```

Exit code 0 means that there is an answer, 20 that the facts have another shape than `turns.Facts`, 23 that reading or writing failed, and any other one that it broke.

**On a computer where you have run `blood/build.sh`, the precheck compares the two on every real decision.** There is nothing to set. Once everything else is done, it gives the program the facts of each decision of the run. That takes at most 2 seconds together, and a program that is wrong, crashes, or hangs changes neither the result nor the exit code. With `--dry-run` it compares nothing. This prints for how long and how many decisions were compared, how many answers differed, how often the program failed, and how many decisions were left out because the 2 seconds were over:

```bash
python3 scripts/moody-blues/state.py --home . blood-trial
```

- `state/moody-blues/blood_cases.json` keeps the facts and both answers of what differed or failed. It keeps the first 10 of each kind for each built program, and at most 2 that went wrong in the same way, also when they are about different PRs.
- `state/moody-blues/blood_counts.json` has the numbers, for each built program of its own.
- After a change of `turns.decide`, `orca/lib/pr_stack.py`, or `blood/src/`, the program built before is not asked any more, and nothing is compared until you run `blood/build.sh` again. The command says so, and lists what an earlier program got wrong apart from the current one.
- To end the trial, delete `~/.local/share/moody-blues/`.

Where Blood is installed, `test-moody-blues.sh` also gives it every decision of the run and fails on any other answer. `tests/test-blood.sh` runs the rest of its tests. Without Blood, both say `SKIPPED` and pass.
