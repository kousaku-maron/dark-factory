# dark-factory

> **English (`README.md`)** | [日本語 (`README.ja.md`)](./README.ja.md)

[![check](https://github.com/kousaku-maron/dark-factory/actions/workflows/check.yml/badge.svg)](https://github.com/kousaku-maron/dark-factory/actions/workflows/check.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)

**AI turns your tickets into pull requests, verifies them, and fixes them. You look at each pull request that arrives. Either you merge it, or the auto-merge you set up in the repository does.**

Inside the factory, Orca bots look at your tickets and pull requests on a schedule and start an AI worker when there is something to do. No person works on the line. You look at pull requests through a window and answer what the bots ask.

You can install one part and use it alone. Every Automation is off right after you install it.

## The flow

![Four frames: Notion, the factory, GitHub, and you. From tickets in Notion, aerosmith in the factory opens pull requests on GitHub. moody-blues verifies a pull request and writes the result to the state. crazy-diamond reads the CI results and the comments of the pull request, fixes it, and pushes to it. It also reads the state when it is there. harvest links tickets, pull requests, and issues, and tracks the status of the tickets. CI or people open the issues. The factory sends its proposals to you in Orca, and you answer them there. You look at the tickets, and at the pull request in Review Desk in VS Code. Either you or auto-merge merges the pull request into main.](./orca/assets/flow.svg)

The flow does not go on without what a solid line shows. It goes on without what a dotted line shows: your look at the tickets and pull requests, and crazy-diamond's look at the state. Each of the four Automations runs on its own schedule.

- **Proposals and answers.** aerosmith, crazy-diamond, and harvest make proposals and wait for your answer. moody-blues only tells you the result of a verification, and never asks about a finding. It asks you something only when it cannot verify, or cannot write the commit status you turned on. A proposal arrives on an Orca item as "Needs you", and that case does not go on until you answer.
- **Merging.** The settings of the repository decide who merges. With auto-merge set up, GitHub merges a pull request that meets the conditions. No Automation merges one itself. aerosmith opens the pull request for a ticket's defect or improvement as a draft, so you mark it ready before it can merge. It opens the pull request for a [`repair`](./orca/automations/aerosmith/README.md#labels) task, or for an issue it took from GitHub, ready for review. With auto-merge set up, a pull request that is ready may merge with nobody reading it.
- **How harvest links and tracks status.** harvest links tickets, pull requests, and issues, and tracks the status of the tickets. It fixes a wrong status without asking only for a cause you set to `auto` in [`fix_status`](./orca/automations/harvest/README.md#configuration). It asks you about the others.
- **The way from an issue.** harvest looks for the ticket that fits an issue and links the two. It makes a new ticket when you have set up a [hook](./orca/automations/harvest/README.md#hooks) for that and answer that it should. You can also have it do so without asking. aerosmith takes the issues that a ticket names. When you set `source: github`, it takes [the open issues of a repository](./orca/automations/aerosmith/README.md#take-issues-from-github) itself, and no tickets.
- **What the two read from a pull request.** crazy-diamond reads CI failures, reviews and comments, and conflicts with the base branch. It fixes them and pushes to the pull request. moody-blues also reads the CI results. By default, it verifies only a pull request whose checks have all passed.
- **moody-blues and crazy-diamond.** Neither calls the other, and each works alone. moody-blues writes its results to a record (State). crazy-diamond reads that record only when its [`verifier_artifacts_dir`](./orca/automations/crazy-diamond/README.md#configuration) names the folder.

The READMEs of [aerosmith](./orca/automations/aerosmith/README.md#the-flow-in-detail), [moody-blues](./orca/automations/moody-blues/README.md#the-flow-in-detail), [crazy-diamond](./orca/automations/crazy-diamond/README.md#the-flow-in-detail), and [harvest](./orca/automations/harvest/README.md#the-flow-in-detail) have figures of their flow in detail. [How the Automations work](./orca/README.md#how-the-automations-work) shows one run, and how verifying and fixing repeat.

## The parts

**The line**: Automations that you install into an Orca bot.

| Part | What it does | What it writes outside |
|---|---|---|
| [`aerosmith`](./orca/automations/aerosmith/README.md) | Opens pull requests, as drafts or ready for review, from the Notion tickets assigned to you or from [GitHub issues](./orca/automations/aerosmith/README.md#take-issues-from-github) | GitHub branches and pull requests, and text at the end of a ticket's body |
| [`moody-blues`](./orca/automations/moody-blues/README.md) | Has another AI verify your open pull requests, and keeps the results | Nothing by default. A report, on the pull request or [in Notion](./orca/README.md#reports-in-notion), and a commit status when you turn them on |
| [`crazy-diamond`](./orca/automations/crazy-diamond/README.md) | Fixes conflicts, CI failures, and comments, and pushes | The branches of the pull request and of yours stacked on it, draft replies, and reactions. Comments, a report, and a commit status when you turn them on |
| [`harvest`](./orca/automations/harvest/README.md) | Links tickets, pull requests, and issues, and tracks the status of the tickets. It fixes a wrong status on its own only for the causes you set, and asks you about the others | A ticket's status and links, only when you allow it |

**Running the line from one place**: [`dark-factory`](./apps/dark-factory/README.md) is a command and a server that hand out the work of the four Automations above, with one box for each repository. It chooses the job that starts next and hands it to the bot in charge. It is not an Automation, so you do not install it into a bot. A new box starts paused, and until you start it, the four Automations run as before. Before you start it, [turn the four Automations off](./apps/dark-factory/README.md#switch-a-box-over), so that no job starts twice. [`/dark-factory:setup`](./plugins/README.md#set-up-dark-factory) in the chat of a bot does all this with you.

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
| [`sticky-fingers`](./orca/automations/sticky-fingers/README.md) | Asks you once about each pull request that waits only for your approval, and merges the commit you say yes to. It runs only through `dark-factory` |
| [`hierophant-green`](./orca/automations/hierophant-green/README.md) | Answers in the Slack threads you register, as you, until a deadline. It does not ask before it posts |
| [`bot-network`](./apps/bot-network/README.md) | A small Cloudflare Worker through which bots of different vendors send each other requests and replies |
| `openai-image`, `nano-banana`, `x-read`, and `add-formal-verification-oracle` in [`mstack`](./plugins/README.md) | Make images, read posts on X, and use a TLA+ model as a test oracle |

## What you decide

- **Merging.** In a repository without auto-merge, you merge. Of the Automations, only sticky-fingers holds code that merges a pull request, and it merges only the commit for which you picked "merge" on the Orca item. The workers of aerosmith, moody-blues, and crazy-diamond are told not to merge. An instruction is not a lock, though. To make sure, use a GitHub ruleset.
- **Marking a draft ready.** You mark aerosmith's drafts ready. Its pull requests for `repair` tasks and for issues it took from GitHub are ready from the start, so with auto-merge set up they may merge before you look. crazy-diamond is told never to mark one ready and never to resolve a review thread.
- **The questions that arrive as Needs you.**
  - `aerosmith`: a ticket when it cannot tell which pull request caused the problem, and whether to add to an open pull request.
  - `moody-blues`: only what keeps it from verifying, such as a missing skill or a wrong setting, and a commit status it cannot write. It never asks about a finding.
  - `crazy-diamond`: a comment or finding that sets the direction, a CI failure that the pull request did not cause, whether to post a drafted reply, the limit on rounds of fixes, a worker that stopped, and a commit status it cannot write. Only you can decline a `blocking` finding.
  - `harvest`: each disagreement that you have not set to be fixed on its own.
  - `sticky-fingers`: whether to merge a pull request whose checks passed and for which auto-merge is off.

Once you enable them, the bots do these without asking: open a pull request, as a draft or ready for review, push to the branch of your own pull request or of an author you list, write draft replies, add text to a ticket, and react to a comment in which a person agrees.

## Start

You need Linux or WSL2, Orca and a bot you made in it, `gh` signed in with `gh auth login`, and Python 3. aerosmith and harvest also need Codex with Notion connected, but only when you use them with Notion tickets. With GitHub issues alone, these two need neither Notion nor Codex. The skills that you can add to moody-blues' verification are from [pstack](https://github.com/michael-denyer/pstack-claude), and aerosmith's workers record the screen with `capture` from [`mstack`](./plugins/README.md#install).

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
