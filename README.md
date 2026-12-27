# dark-factory

> **English (`README.md`)** | [日本語 (`README.ja.md`)](./README.ja.md)

[![check](https://github.com/kousaku-maron/dark-factory/actions/workflows/check.yml/badge.svg)](https://github.com/kousaku-maron/dark-factory/actions/workflows/check.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)

**AI turns your tickets into pull requests, verifies them, and fixes them. You look at each pull request that arrives and decide whether to merge it.**

Inside the factory, Orca bots look at your tickets and pull requests on a schedule and start an AI worker when there is something to do. No person works on the line. You look at pull requests through a window, answer what the bots ask, and choose what ships.

You can install one part and use it alone. Every Automation is off right after you install it.

## The flow

```mermaid
%%{init: {"layout": "dagre", "look": "classic", "flowchart": {"nodeSpacing": 24, "rankSpacing": 36, "wrappingWidth": 400, "minNodeWidth": 40}}}%%
flowchart TB
  ticket[("Tickets<br/>Notion")]:::data
  aero[["1. aerosmith<br/>opens PRs"]]:::part
  pr[("Your open PRs<br/>GitHub")]:::data
  moody[["2. moody-blues<br/>verifies PRs"]]:::part
  crazy[["3. crazy-diamond<br/>fixes PRs"]]:::part
  harvest[["5. harvest<br/>compares with tickets"]]:::part
  you(["You<br/>review PRs<br/>answer Needs you<br/>decide what to merge"]):::you
  main[("main")]:::data
  ticket <-->|"every 30 min"| aero
  aero -->|"draft PR"| pr
  pr -->|"commits that<br/>pass CI"| moody
  moody -.->|"results"| crazy
  pr -->|"conflicts,<br/>CI failures,<br/>comments"| crazy
  crazy -->|"push"| pr
  ticket <-->|"every 15 min"| harvest
  pr --> harvest
  aero -->|"Needs you"| you
  moody -->|"pass or fail"| you
  crazy -->|"Needs you"| you
  harvest -->|"Needs you"| you
  you ==>|"merge"| main
  classDef data fill:#1a7f37,stroke:#4ac26b,color:#ffffff
  classDef part fill:#57606a,stroke:#afb8c1,color:#ffffff
  classDef you fill:#bc4c00,stroke:#ffb77c,color:#ffffff
```

This is the whole line. The four Automations meet through tickets and pull requests, and each runs on its own schedule. "Needs you" is where a bot asks for a decision and hands you an Orca item.

A dotted arrow works only when you set it up. To pass moody-blues findings to crazy-diamond, set crazy-diamond's [`verifier_artifacts_dir`](./orca/automations/crazy-diamond/README.md#configuration) to the folder where moody-blues puts its results.

The figures below show each number in detail. Colors and shapes mean the same in every figure.

```mermaid
%%{init: {"layout": "dagre", "look": "classic", "flowchart": {"nodeSpacing": 24, "rankSpacing": 36, "wrappingWidth": 400, "minNodeWidth": 40}}}%%
flowchart LR
  p["Program"]:::prog
  a{{"AI"}}:::ai
  y(["You"]):::you
  d[("What is read<br/>or written")]:::data
  b[["Automation<br/>(details below)"]]:::part
  p -->|"by default"| a
  a -.->|"only when set up"| d
  classDef prog fill:#0969da,stroke:#54aeff,color:#ffffff
  classDef ai fill:#8250df,stroke:#c297ff,color:#ffffff
  classDef you fill:#bc4c00,stroke:#ffb77c,color:#ffffff
  classDef data fill:#1a7f37,stroke:#4ac26b,color:#ffffff
  classDef part fill:#57606a,stroke:#afb8c1,color:#ffffff
```

### One run

Every Automation starts with its precheck, on a schedule. The precheck is a program that uses no AI by default, and the run ends there when there is nothing to do. A worker's report or your answer wakes the agent again. harvest has no workers, and its agent does the work itself.

```mermaid
%%{init: {"layout": "dagre", "look": "classic", "flowchart": {"nodeSpacing": 24, "rankSpacing": 36, "wrappingWidth": 400, "minNodeWidth": 40}}}%%
flowchart TB
  pre["precheck, on a schedule<br/>reads Notion or GitHub<br/>and decides"]:::prog
  agent{{"The agent<br/>sorts the work"}}:::ai
  next["state.py next<br/>picks one that may start"]:::prog
  worker{{"A worker<br/>does that work"}}:::ai
  you(["You<br/>answer on the Orca item"]):::you
  none["The run ends here<br/>No AI wakes up"]:::prog
  pre -->|"there is work, or an<br/>error stopped it"| agent
  pre -->|"nothing to do"| none
  next -->|"may start"| worker
  worker -->|"report"| agent
  agent --> next
  agent -->|"Needs you"| you
  you -->|"answer"| agent
  classDef prog fill:#0969da,stroke:#54aeff,color:#ffffff
  classDef ai fill:#8250df,stroke:#c297ff,color:#ffffff
  classDef you fill:#bc4c00,stroke:#ffb77c,color:#ffffff
```

### 1. aerosmith opens pull requests from tickets

When the pull request that caused the problem is your own draft, aerosmith adds the fix to it without asking. It asks you first about one in review, one that is approved, or one of someone else's. With [`jev.enabled`](./orca/automations/aerosmith/README.md#configuration) set, the precheck sends the title and body of new tickets to an outside AI service to label them.

```mermaid
%%{init: {"layout": "dagre", "look": "classic", "flowchart": {"nodeSpacing": 24, "rankSpacing": 36, "wrappingWidth": 400, "minNodeWidth": 40}}}%%
flowchart TB
  ticket[("Your tickets<br/>Notion")]:::data
  pr[("PR<br/>GitHub")]:::data
  worker{{"One worker per bundle<br/>reproduces it on screen<br/>fixes it, and checks again"}}:::ai
  pre["precheck, every 30 min<br/>makes tasks of new<br/>bodies and issues"]:::prog
  queue["Queue<br/>one bundle per cause<br/>oldest first, two at a time"]:::prog
  you(["You<br/>which PR caused it<br/>may the fix go in it"]):::you
  agent{{"The agent<br/>labels each task<br/>finds the PR that caused it"}}:::ai
  lines[("Comment on the PR<br/>the fixed lines and why")]:::data
  body[("End of the ticket's body<br/>images and the PR link")]:::data
  report{{"The agent<br/>sums up the work"}}:::ai
  skip["Only recorded"]:::prog
  agent -->|"cannot decide"| you
  agent -->|"bugs,<br/>improvements"| queue
  worker -->|"report"| report
  agent -->|"features,<br/>verification"| skip
  ticket --> pre
  worker -->|"opens a draft PR, or<br/>pushes to an open one"| pr
  report -.->|"post_fix_comments"| lines
  pre -->|"there is work"| agent
  report -->|"append"| body
  queue --> worker
  you -->|"answer"| agent
  classDef data fill:#1a7f37,stroke:#4ac26b,color:#ffffff
  classDef ai fill:#8250df,stroke:#c297ff,color:#ffffff
  classDef prog fill:#0969da,stroke:#54aeff,color:#ffffff
  classDef you fill:#bc4c00,stroke:#ffb77c,color:#ffffff
```

### 2. moody-blues verifies pull requests

A stack is verified from the bottom up. While a lower pull request is likely to change without a person, the ones above it wait, for six hours at most. With [`crazy_diamond_outlook`](./orca/automations/moody-blues/README.md#configuration) set, they also wait while crazy-diamond is about to fix a lower one.

```mermaid
%%{init: {"layout": "dagre", "look": "classic", "flowchart": {"nodeSpacing": 24, "rankSpacing": 36, "wrappingWidth": 400, "minNodeWidth": 40}}}%%
flowchart TB
  pr[("Your open PRs<br/>drafts too")]:::data
  file[("Result file<br/>one per commit")]:::data
  report[("Report on the PR<br/>GitHub")]:::data
  wait["No verification now"]:::prog
  agent{{"The agent<br/>reads the result"}}:::ai
  ok[("Comment on the item<br/>asks nothing")]:::data
  pre["precheck, every minute<br/>picks commits to verify"]:::prog
  carry["Carry the last result over"]:::prog
  you(["You<br/>read the result"]):::you
  crazy[["3. crazy-diamond"]]:::part
  worker{{"Verifying worker<br/>up to four at a time<br/>another AI, told not to edit"}}:::ai
  save["state.py write-artifact<br/>makes unproven findings<br/>suggestions, sets verdict"]:::prog
  pre -->|"all others"| worker
  worker --> save
  file -.->|"verifier_artifacts_dir"| crazy
  carry --> file
  agent -->|"pass or fail"| ok
  ok --> you
  pre -->|"only took in its base,<br/>no undecided findings"| carry
  save -->|"worker's report"| agent
  pre -->|"CI not green, a PR<br/>below still changes,<br/>or already verified"| wait
  save --> file
  pr --> pre
  save -.->|"publish_pr_artifact"| report
  classDef data fill:#1a7f37,stroke:#4ac26b,color:#ffffff
  classDef prog fill:#0969da,stroke:#54aeff,color:#ffffff
  classDef ai fill:#8250df,stroke:#c297ff,color:#ffffff
  classDef you fill:#bc4c00,stroke:#ffb77c,color:#ffffff
  classDef part fill:#57606a,stroke:#afb8c1,color:#ffffff
```

### 3. crazy-diamond fixes pull requests

Replies are drafts by default. crazy-diamond asks you whether to post a reply that says why it will not fix something. A reply that says it fixed something stays a draft, and you send it. The kinds of reply you set to `post` in [`replies`](./orca/automations/crazy-diamond/README.md#configuration) are posted without asking. With `publish_pr_artifact`, it also writes a report on the pull request.

```mermaid
%%{init: {"layout": "dagre", "look": "classic", "flowchart": {"nodeSpacing": 24, "rankSpacing": 36, "wrappingWidth": 400, "minNodeWidth": 40}}}%%
flowchart TB
  pr[("Your open PRs<br/>GitHub")]:::data
  file[("Result file<br/>written by moody-blues")]:::data
  out[("Posted replies")]:::data
  pre["precheck, every minute<br/>looks for new changes"]:::prog
  worker{{"Fixing worker<br/>one per PR<br/>fixes, declines, or asks"}}:::ai
  reply[("Draft replies<br/>a reaction to agreement")]:::data
  you(["You<br/>design, reply texts,<br/>going on after a limit"]):::you
  push[("Push to the PR's branch<br/>and to PRs stacked on it")]:::data
  queue["Queue<br/>a stack goes bottom up<br/>up to four at a time"]:::prog
  wait["Not yet"]:::prog
  worker -->|"answers a comment"| reply
  reply -.->|"replies: post"| out
  pre -->|"on hold, or a<br/>CI failure while<br/>CI still runs"| wait
  worker -->|"fixed"| push
  pre -->|"round limit"| you
  worker -->|"cannot decide"| you
  you -->|"you say to post it"| out
  pre -->|"a change"| queue
  file -.->|"findings<br/>verifier_artifacts_dir"| pre
  pr -->|"conflicts, CI failures,<br/>comments"| pre
  you -->|"you say to fix it"| worker
  queue --> worker
  classDef data fill:#1a7f37,stroke:#4ac26b,color:#ffffff
  classDef prog fill:#0969da,stroke:#54aeff,color:#ffffff
  classDef ai fill:#8250df,stroke:#c297ff,color:#ffffff
  classDef you fill:#bc4c00,stroke:#ffb77c,color:#ffffff
```

### 4. Verifying and fixing repeat

When crazy-diamond pushes, the new commit goes back to CI and verification. By default, it pushes to one pull request at most 2 times for moody-blues findings, 5 for comments from bots, 10 each for conflicts, CI failures, and comments from people, and 20 in all. The count starts again from 0 when someone else pushes. moody-blues tells you about a `pass` and a `fail` on the Orca item, and asks nothing. With the dotted arrow set up, crazy-diamond fixes the findings and asks you about the ones it cannot decide. Without it, you decide what to do about them.

```mermaid
%%{init: {"layout": "dagre", "look": "classic", "flowchart": {"nodeSpacing": 24, "rankSpacing": 36, "wrappingWidth": 400, "minNodeWidth": 40}}}%%
flowchart TB
  commit[("New commit on the PR")]:::data
  moody{{"2. moody-blues<br/>verifies it"}}:::ai
  file[("Result file")]:::data
  count["3. crazy-diamond<br/>checks its push count"]:::prog
  ship(["You<br/>read the result<br/>mark it ready and merge"]):::you
  ci["CI"]:::prog
  limit(["You<br/>reset the count,<br/>or take over"]):::you
  fix{{"3. crazy-diamond<br/>a worker fixes it"}}:::ai
  file -->|"pass or fail"| ship
  commit --> ci
  count -->|"at the limit"| limit
  ci -->|"failed"| count
  ci -->|"passed"| moody
  fix -->|"push"| commit
  moody --> file
  count -->|"under the limit"| fix
  limit -->|"reset"| count
  file -.->|"findings"| count
  classDef data fill:#1a7f37,stroke:#4ac26b,color:#ffffff
  classDef ai fill:#8250df,stroke:#c297ff,color:#ffffff
  classDef prog fill:#0969da,stroke:#54aeff,color:#ffffff
  classDef you fill:#bc4c00,stroke:#ffb77c,color:#ffffff
```

### 5. harvest compares tickets and pull requests

The status is written by the next precheck after your answer is recorded, and only if the ticket is still as it was when harvest asked. When you set a cause to `auto` in [`fix_status`](./orca/automations/harvest/README.md#configuration), harvest fixes new differences with that cause without asking. Besides hooks that run when you pick them, `hooks` can hold ones that run without asking.

```mermaid
%%{init: {"layout": "dagre", "look": "classic", "flowchart": {"nodeSpacing": 24, "rankSpacing": 36, "wrappingWidth": 400, "minNodeWidth": 40}}}%%
flowchart TB
  src[("Tickets on Notion<br/>issues, PRs on GitHub")]:::data
  agent{{"The agent<br/>looks for a ticket for<br/>issues and PRs<br/>that have none"}}:::ai
  you(["You<br/>fix it, link it,<br/>or leave it"]):::you
  links[("Links in the ticket's body<br/>Notion")]:::data
  ledger["ledger.py<br/>records your answer"]:::prog
  none["Nothing to do"]:::prog
  status[("The ticket's status<br/>Notion")]:::data
  hook{{"A hook skill<br/>such as creating a ticket"}}:::ai
  pre["precheck, every 15 min<br/>links and compares them"]:::prog
  again["The next precheck<br/>writes what you chose"]:::prog
  you -->|"answer"| ledger
  you -.->|"hooks"| hook
  again -->|"if still as asked"| status
  src --> pre
  pre -.->|"fix_status: auto"| status
  pre -->|"a new difference"| agent
  agent -->|"Needs you"| you
  pre -->|"no difference, or<br/>you already know"| none
  ledger --> again
  again -.->|"append_links"| links
  classDef data fill:#1a7f37,stroke:#4ac26b,color:#ffffff
  classDef ai fill:#8250df,stroke:#c297ff,color:#ffffff
  classDef you fill:#bc4c00,stroke:#ffb77c,color:#ffffff
  classDef prog fill:#0969da,stroke:#54aeff,color:#ffffff
```

## The parts

**The line**: Automations that you install into an Orca bot.

| Part | What it does | What it writes outside |
|---|---|---|
| [`aerosmith`](./orca/automations/aerosmith/README.md) | Opens draft pull requests from the Notion tickets assigned to you | GitHub branches and pull requests, and text at the end of a ticket's body |
| [`moody-blues`](./orca/automations/moody-blues/README.md) | Has another AI verify your open pull requests, and keeps the results | Nothing by default. A report on the pull request when you turn it on |
| [`crazy-diamond`](./orca/automations/crazy-diamond/README.md) | Fixes conflicts, CI failures, and comments, and pushes | The branches of the pull request and of yours stacked on it, draft replies, and reactions. Comments and a report when you turn them on |
| [`harvest`](./orca/automations/harvest/README.md) | Finds where tickets disagree with issues and pull requests | A ticket's status and links, only when you allow it |

**The window and the control panel**: tools for looking at pull requests and changing settings.

| Part | What it does |
|---|---|
| [Review Desk](./apps/vscode-extension-review-desk/README.md) | Lists your open pull requests that have a worktree on the machine and opens them in VS Code, where you read the changes and write notes for the AI to fix. You reply and merge on GitHub |
| `capture`, `pr-summary`, and `add-pr-supplements` in [`mstack`](./plugins/README.md) | Records the screen as evidence, lists your pull requests with the status of each, and writes supplements for reviewers |
| [`bot-config`](./orca/plugins/bot-config/README.md) | Changes the models of workers, for every bot or for one, and the settings of Automations, inside Orca |

**When you work with an AI yourself**: [`pstack-out-of-tree`](#pstack-out-of-tree) lets you use pstack in a repository that holds no pstack setup.

**Other tools**: these are not connected to the line.

| Part | What it does |
|---|---|
| [`hierophant-green`](./orca/automations/hierophant-green/README.md) | Answers in the Slack threads you register, as you, until a deadline. It does not ask before it posts |
| [`bot-network`](./apps/bot-network/README.md) | A small Cloudflare Worker through which bots of different vendors send each other requests and replies |
| `openai-image`, `nano-banana`, `x-read`, and `add-formal-verification-oracle` in [`mstack`](./plugins/README.md) | Make images, read posts on X, and use a TLA+ model as a test oracle |

## What you decide

- **Merging.** No Automation holds code that merges a pull request, and the workers of aerosmith, moody-blues, and crazy-diamond are told not to. An instruction is not a lock, though. To make sure, use a GitHub ruleset.
- **Marking a draft ready.** aerosmith opens its pull requests as drafts. crazy-diamond is told never to mark one ready and never to resolve a review thread.
- **The questions that arrive as Needs you.**
  - `aerosmith`: a ticket when it cannot tell which pull request caused the problem, and whether to add to an open pull request.
  - `moody-blues`: only what keeps it from verifying, such as a missing skill or a wrong setting. It never asks about a finding.
  - `crazy-diamond`: a comment or finding that sets the direction, a CI failure that the pull request did not cause, whether to post a drafted reply, the limit on rounds of fixes, and a worker that stopped. Only you can decline a `blocking` finding.
  - `harvest`: each disagreement that you have not set to be fixed on its own.

Once you enable them, the bots do these without asking: open a draft pull request, push to the branch of your own pull request, write draft replies, add text to a ticket, and react to a comment in which a person agrees.

## Start

You need Linux or WSL2, Orca and a bot you made in it, `gh` signed in with `gh auth login`, and Python 3. aerosmith and harvest read Notion, so they also need Codex with Notion connected. moody-blues verifies with [pstack](https://github.com/michael-denyer/pstack-claude), and aerosmith's workers record the screen with `capture` from [`mstack`](./plugins/README.md#install).

Clone this repository first:

```bash
git clone https://github.com/kousaku-maron/dark-factory.git
```

Install the parts that write the least first, so that you can watch what each one does before you add the next:

1. `moody-blues` writes nothing to GitHub by default.
2. `crazy-diamond` pushes to the branches of your pull requests.
3. `harvest` asks before it writes a status, with the settings of the example config.
4. `aerosmith` opens pull requests.

For each one, [install it with `install.sh`](./orca/README.md#install-an-automation), run its precheck by hand, and then enable it. The first run only records the tickets or pull requests that exist now. aerosmith waits until you make [that first record](./orca/automations/aerosmith/README.md#configuration) yourself.

## pstack-out-of-tree

[`pstack-out-of-tree`](./apps/pstack-out-of-tree/README.md) lets you use [pstack](https://github.com/michael-denyer/pstack-claude) in a repository that holds no pstack setup. You make a private wrapper repository and clone the target repository inside it. Your `AGENTS.md`, playbooks, hooks, and checks live in the wrapper, so they stay out of the target repository's commits.

It has two parts:

- **The shared code.** The gate, the guardrail runner, and the playbooks. They live in one checkout, and every wrapper uses the same ones through the link `~/.config/pstack-out-of-tree`. A pull reaches every wrapper.
- **The template.** `wrapper-template/` is copied when you make a wrapper, and the copy then belongs to that wrapper. A change to the template reaches only the managed parts of a wrapper, when you run `install.sh --wrapper` again.

The gate runs the checks before `git push` and `gh pr create`. It asks a person before `gh pr merge`, an MCP merge tool, or a force push. It reads commands as text, so [some paths get past it](./apps/pstack-out-of-tree/README.md#pull-request-and-issue-text). A merge through `gh api` is one.

It works only for agents you start inside a wrapper. By default, the Automations start their workers outside a wrapper, so it does not cover those workers.

To install it, you need git and Node.js, and a clone of this repository. Then follow its [Quick Start](./apps/pstack-out-of-tree/README.md#quick-start).

## Development and related projects

To work on this repository itself, read [CONTRIBUTING.md](./CONTRIBUTING.md).

[posaune0423/pstack-orca](https://github.com/posaune0423/pstack-orca) packages pstack skills and Orca bot templates for Orca. Read it to see how a finished bot is laid out before you write one under `orca/`.
