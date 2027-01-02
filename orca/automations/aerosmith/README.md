# aerosmith

![A radar-guided propeller plane drops a ticket card by parachute onto one glowing laptop](./assets/hero.webp)

> **English (`README.md`)** | [日本語 (`README.ja.md`)](./README.ja.md)

An Automation in which an Orca Bot takes the work on the tickets of a Notion kanban board, those assigned to you or [everybody's](#take-the-tickets-of-everybody), and does it. Another bot can take the open issues of a GitHub repository instead ([Take issues from GitHub](#take-issues-from-github)); the rest of this page is about tickets.

Like the stand Aerosmith, whose carbon dioxide radar finds its targets, it finds the tickets that are yours.

- A precheck (no LLM) reads the whole list of your tickets on a schedule, with each ticket's last edit time. It reads the body only of a ticket that is new or was edited since, and turns each GitHub issue of the configured repository that the body or a URL property names into a task. A new ticket also gets a task for its body. A task added to an existing ticket, such as an issue linked when its PR merged, is found the same way.
- The Automation's agent wakes only when there is work to do. It follows `skills/aerosmith/SKILL.md`: it gives each task one label ([Labels](#labels)) and a goal, the PR that caused it ([Goals](#goals)), puts the open tasks of one goal in a bundle, and has a worker settle the bundle in one PR, reproducing, fixing, and recording before and after as each task's label says.
- At most `max_parallel_workers` bundle workers (default 2) run at once. Each worker's `/capture` starts a browser, so the limit keeps the machine responsive. Bundles over the limit wait as queued and start oldest first when a worker frees up. A bundle also waits until [there is room for one more worker](../../README.md#is-there-room-for-one-more-worker).
- A worker opens one draft PR for each bundle, or one that is ready for review for a [`repair`](#labels) task. When it adds to an open PR, it puts commits on that PR's branch and adds to its description. It never merges or force-pushes, and it never changes a ticket's status.
- The PR's description closes (`Closes #N`) every issue the PR fixes completely, so the issue closes when the PR lands on the default branch. When a worker reports, `state.py done` checks this on GitHub, and the agent adds a line that is missing.
- An Orca item is created only for a ticket whose bundle starts, for a ticket with a question for you, and for a precheck stop. It asks, for example, when it cannot tell a task's goal, when the goal PR closed without merging, and before it adds to an open PR that someone else wrote or that the config says to ask about. The agent never asks the owner how to classify a task.
- For each bundle a worker settles, except one of a [`repair`](#labels) task, the agent adds one heading at the end of the body of each of its tickets that names the bundle's tasks, with before-and-after images or videos and the PR link. It never changes the original body.

The bot connects to Notion through Codex's Notion connector, without running a model (`../../lib/codex_connector`). It can call only `notion.fetch`, `notion.query-data-sources`, `notion.notion-get-version-changes`, `notion.notion-update-page`, and `notion.notion-create-file-upload`. The only write is an append (`insert_content`) to the end of the body of a ticket while a bundle holding a task of it has a running worker, at most once per run of that bundle for each ticket. Images and videos (20 MiB each at most; any other file is refused) are uploaded to Notion with `notion-create-file-upload` and placed in the append. An append that contains tags that move pages or databases (such as `<page>`) is also refused.

## The flow in detail

When the pull request that caused the problem is your own draft, aerosmith adds the fix to it without asking. It asks you first about one in review, one that is approved, or one of someone else's. With [`jev.enabled`](#configuration) set, the precheck sends the title and body of new tickets to an outside AI service to label them.

[How to read the pictures](../../README.md#how-the-automations-work) explains the tags and the lines.

![The precheck, a program, reads your tickets on Notion every 30 minutes and makes tasks of new bodies and issues. The agent, an AI, labels each task and finds the pull request that caused it. When it cannot decide, it asks you in Orca which pull request caused it, or whether the fix may go in that one, and your answer goes back to it. Features and verification are only recorded. Bugs and improvements go to the queue, a program that makes one bundle per cause and starts the oldest first, two at a time. One worker per bundle, an AI, reproduces the problem on screen, fixes it, and checks again. It opens a draft pull request, or pushes to an open one. After its report, the agent sums up the work and appends the images and the link of the pull request to the end of the ticket's body. With post_fix_comments set, the fixed lines and why they fix it also go in a comment on the pull request.](./assets/flow.svg)

## Tickets, tasks, and bundles

| Unit | What it is | Id |
|---|---|---|
| Ticket | A Notion page you track. aerosmith holds its tasks | The page's 32-hex id |
| Task | One piece of work: the ticket's body, or one issue of `repository` named in the body or in a `notion.url_properties` property | `<ticket>#body`, or `OWNER/REPO#N` (lowercase) |
| Goal | The PR that caused a task (the goal PR), or, when none did, the task's ticket. A body task's goal is its ticket. A [`repair`](#labels) task is its own goal | `pr#N`, the ticket's id, or the task's id |
| Bundle | The tasks of one goal that one worker settles in one PR. It may hold tasks of several tickets | `<goal>-b<n>` |

- An issue is one task even when several tickets name it; the first ticket that names it holds it. An issue of another repository and a PR URL never become tasks.
- An issue that is closed or deleted before it joins a bundle becomes `closed` and is never worked on. One that closes after that still goes to the worker, also when its bundle was only waiting.
- `state.py route` puts a goal's open tasks in a new bundle when the goal has no open bundle, or in its queued bundle. When a bundle of the goal runs or its PR is open, `merge` in the config says, by the PR's state, whether new tasks join it or the agent asks you first ([Adding to an open PR](#adding-to-an-open-pr)). Once that PR merges or closes, new tasks go to a new bundle and a new PR.
- When two bundles have the same PR, as when a `repair` task's open PR caused another issue, the second waits until the first one's worker is done.
- A task with no goal yet waits (`awaiting_target`) while the agent asks you for it. Only that task waits.
- The precheck follows each bundle's PR. When it merges, its tasks are merged. When it closes without merging, its tasks stop and the agent says so on the ticket's item; `state.py reopen-task <task>` opens one again.
- A worker reports which tasks its PR holds. With a PR, the tasks it left out open again for a later bundle, and one that two workers did not finish stops. Without a PR, the bundle and its tasks stop, but those the report lists as left. A worker that did no work on a task (`left`, or `retarget` below) is not one of the two, but a task that three workers listed as left stops, until `state.py reopen-task` opens it again. A task the worker found under the wrong goal (`retarget` in the report) opens again with no goal, and the agent asks you for it.
- A ticket that is no longer assigned to the person in `notion.assignee_user_id`, or is in a status in `notion.exclude_statuses`, is left alone. Its tasks are neither labeled nor routed.

The precheck stores this in `state/aerosmith/state.json`, which the baseline creates.

### Goals

An issue is fixed in the PR of its goal, so issues that follow up on one change land together, apart from the other work on the same ticket.

| Goal | Where its tasks go |
|---|---|
| An open goal PR | That PR itself (`join_target`), under `merge` for its state, the same as [Adding to an open PR](#adding-to-an-open-pr). When someone other than the `gh` user wrote it, the agent always asks first |
| A merged goal PR | A new PR on the branch the goal PR landed on: its base while that branch exists, else the base of the PR that branch was the head of, down the stack, else the default branch. Never a PR stacked on the goal PR |
| A goal PR closed without merging | Nowhere. The agent asks you for another goal |
| A ticket | A new PR on the default branch, one bundle per ticket |
| The task itself, for a [`repair`](#labels) task | A new PR on the default branch, for that task alone |

How the goal is found, in order:

1. The precheck (no LLM) gathers candidates for each issue: the PRs its body and comments name (`#N`, `OWNER/REPO#N`, or a URL), and the PRs that mention it (cross-references in its timeline). It leaves out the PRs that close the issue (closing keywords and Development links) and aerosmith's own PRs.
2. The agent reads the candidates and picks the one that caused the issue (`--source candidates`).
3. With no candidate that did, the agent follows the git history of the files the issue names to the PRs that changed them (`--source inferred`), or decides there is no goal PR (the ticket).
4. When it cannot tell, it asks you on the ticket's item (`--source owner`).

Except for a `repair` task, the worker confirms the goal with `git blame` before it fixes anything, and writes the goal PR and the agent's evidence in the PR description.

A deadline, such as fixing something before a change that enables it ships, is kept by merge order. When the issue says so, the agent records the PRs the fix must merge before (`before`). The worker states it at the top of the PR description, and if one of those PRs merges first, the agent says so once on the ticket's item (`order_broken`).

A change of a different kind of risk, such as a migration, goes in the same PR as its own commit.

### Adding to an open PR

| PR state of the goal's open bundle, or of the open goal PR | Default | `auto` | `ask` |
|---|---|---|---|
| `draft` (also a running bundle with no PR yet) | `auto` | Running worker: the agent hands it the tasks. Worker done: the bundle is queued again, and a new worker adds the tasks to the same PR | The agent asks on the ticket's item whether to put the tasks in that PR or a new one |
| `review` (open, not a draft, not approved) | `ask` | Same as above | Same as above |
| `approved` | `ask` | Same as above | Same as above |

While a bundle's worker is being started, the tasks that join the bundle, with `auto` or after your answer, wait until that worker is recorded.

`auto` applies only to a PR the `gh` user wrote; for anyone else's, the agent asks. The agent asks once per PR and records your answer with `state.py answer <goal> merge|new`; the next run follows it. `new` for an open goal PR makes a new PR on its head branch. While it waits for the answer, it does not wake for that goal. If the PR merges or closes first, the tasks go to a new bundle.

### How a change is found

1. Each run reads every one of your tickets, 100 per request, with its `last_edited_time` property, to the millisecond.
2. A ticket whose edit time equals the one recorded is not read further. Nor is one whose edit time equals the one recorded right after aerosmith's own last append to it.
3. Any other ticket has its body read. Its issues are read from the whole body and its URL properties; each one that is not a task yet becomes one.
4. The ticket's fingerprint, its body without aerosmith's own sections and its URL properties, is recorded for later runs. A status or assignee edit adds no task.

## Labels

Each task gets one of the `labels` in the config, and that label's `action` decides what happens. There are four default labels.

| Label | Meaning | action | Behavior |
|---|---|---|---|
| `bug` | Defect | `fix` | Opens the task for a bundle; a worker reproduces it twice with `/capture`, fixes it, confirms the fix, and puts it in the bundle's PR |
| `improvement` | Improvement | `improve` | Opens the task for a bundle; a worker records the current behavior, changes it, records the result, and puts it in the bundle's PR |
| `feature` | New feature | `skip` | Record only. No item and no write to Notion |
| `verification` | Verification (work whose goal is not a code change) | `skip` | Same as above |

You can change the label names, descriptions, and `action`s in the config. The comments in `config.example.yaml` show how.

No default label has the `action` `repair`, except with `source: github`. Give it to a label of your own for work that no screen shows, such as a failing test. A `repair` task differs from the others in these ways:

- It is its own goal, so it gets a bundle and a new PR on the default branch. The agent looks for no PR that caused it, and asks you neither for one nor before it adds to the task's own open PR. It records no PRs that the fix must merge before; the worker writes a deadline that the issue names in the PR.
- The worker records how the command the issue names fails, fixes the cause, and runs the same command until it passes. Both outputs go in the PR. It records nothing on screen, and the agent appends nothing to the ticket.
- The worker runs a command from the issue only when it names a test or a script in the repository. It runs none that publishes, deploys, deletes, or installs something. It reports any other command without running it.
- When the failure shows only on another system or in CI, the log of the CI run is the evidence, and the PR says that the run after the merge has to confirm the fix.
- When there is nothing to fix, the worker opens no PR. The task stops, and the agent asks you on the ticket's item whether to try again.

With `jev.enabled` set to `true`, the precheck has Jev (typesafe's judging model) pick the label of a new ticket's body task. A task with a `skip` label is recorded and stops there, so the agent does not wake for it. When Jev returns an error, times out, or answers with a label the config does not have, the precheck leaves that task and the rest of that run's body tasks unlabeled, and the agent picks one of the same labels. Issue tasks, and every task with `jev.enabled` set to `false` (the default), are labeled by the agent.

With Jev on, each new ticket's title and body are sent to typesafe.

Put the API key in `jev.api_key_file` (default `~/.config/typesafe/api-key`). If Jev is on and the key is missing, the precheck stops with exit code 15.

## Requirements

- Python 3 (standard library only)
- Codex CLI, logged in under the `CODEX_HOME` the bot uses, with Notion connected.
- The Orca CLI (`orca`) and the GitHub CLI (`gh`), logged in as you. The precheck reads issues, their comments and timelines, PRs, and branches with `gh`, and treats a PR whose author is the `gh` user as yours. The workers push, open PRs, and edit their descriptions as you, and with `post_fix_comments` on, `state.py done` comments on PRs as you.
- A "Last edited time" property (type `last_edited_time`) on the ticket database. It may stay hidden in every view. Without it the precheck stops with exit code 16, and the agent asks you to add it.

## Install

Create the bot in Orca first. Then run this with the bot's home and the bot's name as `orca bot list` shows it.

```bash
orca/automations/aerosmith/install.sh ~/.orca/bots/<bot> --bot "<bot name>" --set timezone=Asia/Tokyo
```

- Writes `<bot home>/skills/aerosmith/SKILL.md`, which sends the agent to this folder's `skills/aerosmith/SKILL.md` and the files beside it, and links `<bot home>/scripts/aerosmith` to this folder's `scripts/`.
- Copies `config.example.yaml` to `<bot home>/config/automations/aerosmith.yaml` if that file does not exist.
- Registers the Automation "Work Notion tickets" on the bot, disabled, from `automation.json` and `prompt.md`: every 30 minutes in the timezone you give, a 120-second precheck (the precheck starts Codex several times), and `--results-to none`. `--set schedule=<cron>` changes the schedule.
- Gives the same result however many times it runs. It never writes where a file other than its link already exists, and it reuses the bot's Automation of the same name instead of adding one. [The installer](../../README.md#install-an-automation) lists its options.

## Configuration

Edit `<bot home>/config/automations/aerosmith.yaml`. The comments in `config.example.yaml` explain each key.

Check the Codex connector's name and workspace with this command.

```bash
cd ~/.orca/bots/<bot>
python3 scripts/aerosmith/notion_codex_adapter.py --home . raw links notion
```

After you check them, record the baseline.

```bash
python3 scripts/aerosmith/precheck.py --home . --baseline
```

The baseline records every ticket that matches the config now, with its body and the issues it names, as "do not process". The bot then works only on tickets that appear after it, and on issues added to any ticket after it.

- A baseline ticket's body and its issues at the baseline are never worked on. An issue added to it later is.
- A ticket that `include` and `exclude` filtered out does not go into the baseline. If it matches the filters later, the bot picks it up as new.
- You can run it any number of times. Each run adds the matching tickets not yet recorded, and the issues that a recorded ticket has gained and the bot has not taken yet. It does not change a task the bot already has. Use it also when you decide not to process a batch of tickets assigned at once.
- It reads the body of every matching ticket, so run it by hand: it can take longer than the Automation's 120 seconds.

While there is no `state.json`, the precheck picks up nothing and stops with exit code 14.

After you record the baseline, run the precheck by hand.

```bash
python3 scripts/aerosmith/precheck.py --home .
```

| Exit code | Meaning |
|---|---|
| 0 | Wrote `state/aerosmith/pending.json` |
| 1 | Nothing to do, a run is in progress, the state changed while the precheck read, or another command holds `state.lock` for over 10 seconds |
| 10 | Config error |
| 11 | Codex has no Notion connector, or its name or workspace differs |
| 12 | The data source lacks a property, or a property has the wrong type |
| 13 | The adapter, Codex, or `gh` failed, or Notion said there are more tickets than it returned and gave no cursor to read them |
| 14 | No baseline yet (run `--baseline` first) |
| 15 | `jev.enabled` is `true` but `jev.api_key_file` holds no API key |
| 16 | The data source has no `last_edited_time` property. Add one; the precheck starts on its own once it is there |

When it stops with 10 or above, the reason stays in `state/aerosmith/stop.json`. While it is stopped, the precheck writes nothing to `state.json` and starts no new work. `state.py next` does not look at the stop, so when a running worker finishes, the agent still starts the next waiting bundle.

`scripts/state_writer.py` writes every file in `state/aerosmith/`, each under `state.lock`. A command that cannot get `state.lock` for 10 seconds exits 1 with `another process holds <the lock>` and changes nothing. Run it again. After an `append` that ends this way, the text is on the ticket, so do not append it again.

The precheck does not hold the lock while it reads Notion and GitHub. When the agent changes `state.json` or claims `pending.json` in that time, the precheck writes nothing of what it found, and the next run finds it again.

An agent counts as dead an hour after it claimed or last ran `state.py ack-event`. The questions, handoffs, changes, and events it had not told yet are not lost, because each counts as told only once the agent says so, after it told it:

- The next precheck gives the changes and events of that agent's `processing.json` that have no `ack-event` to the next agent, before the new ones.
- A question to you comes again in later runs until `state.py ask-target` (which PR caused an issue), `ack-ask` (whether tasks may go into an open PR), or `ack-idle` (tasks that three workers did not touch).
- The tasks for a running worker stay open until `state.py ack-handoff`. When the worker ends before it got them, they go to the next one. When it did get them and reports on them, `state.py take-handed` puts them in the bundle before the work is appended to the tickets.

An agent that dies after it told something and before it said so leaves it to the next one, so you may be told of it twice.

### Settings

| Setting | Default | Meaning |
|---|---|---|
| `merge.draft`, `merge.review`, `merge.approved` | `auto`, `ask`, `ask` | Whether a new task joins the goal's open bundle, or the open goal PR, by itself (`auto`) or after you answer (`ask`), by its PR's state ([Adding to an open PR](#adding-to-an-open-pr)) |
| `post_fix_comments` | `false` | When a bundle adds to a PR that was already open, comment on it once per issue it fixes, with a link to the lines that fix it and the reason. The run that opens a PR posts none |
| `max_parallel_workers` | 2 | How many bundle workers run at once. While the limit is reached, bundles wait as queued and start oldest first on the next run after a worker finishes, but a bundle [that the factory chose](#let-the-factory-start-the-work) starts before older ones. `workers` in `pending.json` shows how many are running, how many are waiting, and how many have a free slot now, or 0 while they wait for room on the machine. The workers start one at a time |
| `notion.assignee_user_id` | none | Take only the tickets assigned to this person, a Notion user ID. Needs `notion.assignee_property`, the name of the person property. Without it, the bot takes the tickets of everybody and nobody, and does not read `notion.assignee_property` ([Take the tickets of everybody](#take-the-tickets-of-everybody)) |
| `notion.url_properties` | none | Properties whose values are read for issue URLs, besides the body |
| `notion.include` | none | A list of values per property name. Picks up only tickets that have one of the listed values in every property given |
| `notion.exclude` | none | A list of values per property name. Never picks up a ticket that has one of the listed values in any property given |
| `worker_models` | none | Optional `default` mapping of agent ID to `model` and optional `effort` for bundle workers ([Worker models](#worker-models)) |

In `include` and `exclude`, the value `""` means empty. For example, `Priority: [""]` under `exclude` skips tickets with no priority. When a property name is not in the data source, the precheck stops with exit code 12.

### Take the tickets of everybody

Without `notion.assignee_user_id`, the bot takes every ticket that passes `exclude_statuses`, `include`, and `exclude`. When you take the setting out of a bot that runs, first record the tickets there now, or it starts on all the old ones at once:

1. Turn the Automation off, so that no precheck runs with the new config before the baseline.

   ```bash
   orca automations edit <id> --disabled
   ```

2. Take `assignee_user_id` out of the config, or empty it in Bot Config. `assignee_property` may stay.
3. Record the tickets that the new config adds, and the issues now on the tickets that the bot already has. When it prints `busy`, the agent is at work: run it again later.

   ```bash
   cd ~/.orca/bots/<bot>
   python3 scripts/aerosmith/precheck.py --home . --baseline
   ```

4. Once it prints `baseline: recorded <N> tickets`, turn the Automation on.

   ```bash
   orca automations edit <id> --enabled
   ```

The baseline does not change a task that the bot already has. When it took a ticket before, and the ticket then left your hands with work open, that work goes on. To keep it from that, run `state.py stop-task <task> '<reason>'` before step 4; `state.py show` lists the tasks.

`state.py next` starts a run of a bundle, and `state.py started` records the run's worker. The worker calls it too, before it does anything. A run that gets no worker in 15 minutes is given up, and the next precheck queues its bundle again. `started` takes one worker per run and refuses one of a run that was given up, and a refused worker changes nothing. `state.py done <bundle> --run <run> --report <file>` ends the run it names, and refuses a run that the bundle is no longer at, so that running it again never ends the run of a later worker.

### A worker that ends without a report

The precheck asks Orca about the worker of each running bundle. When the worker ended and nobody ran `state.py done` for it within 10 minutes, the precheck gives its run up and queues the bundle again, in its old place. When the bundle has a PR, its tasks open again instead, and `state.py route` treats them as new tasks: they go back in the queue for that PR, or in a new bundle when the PR merged or closed, or the agent asks you first ([Adding to an open PR](#adding-to-an-open-pr)). The tasks of a ticket that is no longer one to work on wait. A worker that is gone counts as a try of each task it had. A task that two workers did not finish stops, and the agent puts it on the ticket's Orca item as Needs you (`worker_lost`). `state.py reopen-task <task>` opens it again.

After a restart, Orca may say that a worker ended which still works. So only an answer from after those 10 minutes counts. A worker that Orca says is alive keeps its bundle, however long it runs. So does one about which Orca gives no clear answer, because a second worker would do the same work.

A worker that stopped without a report may leave its terminal open, and Orca then says that it is alive. When you or the agent see this, run `state.py done <bundle> --run <run> --dispatch <dispatch>` with that worker's dispatch, and the next precheck gives the run up. To stop the bundle and its tasks for good, run `state.py stop <bundle> '<reason>'`.

A report that comes after its run was given up changes nothing. The agent puts it on the item.

## Take issues from GitHub

With `source: github` in its config, a bot takes the open issues of `repository` itself and opens a PR for each. It uses no Notion and no Codex. Use a new bot for this: a bot cannot change its source later, and only one bot of a computer may take the issues of a repository.

1. Create the bot in Orca, and write this as `<bot home>/config/automations/aerosmith.yaml`:

   ```yaml
   source: github
   repository: "example-org/example-app"
   issues:
     authors:
       - "@me"
   max_parallel_workers: 1
   ```

2. Install the Automation, see which issues the bot will take, and which it will not and why, run the precheck once by hand, and enable the Automation with the id that the install printed:

   ```bash
   orca/automations/aerosmith/install.sh ~/.orca/bots/<bot> --bot "<bot name>" --name "Work GitHub issues" --set timezone=Asia/Tokyo
   cd ~/.orca/bots/<bot>
   python3 scripts/aerosmith/issues.py list --home .
   python3 scripts/aerosmith/precheck.py --home .
   orca automations edit <id> --enabled
   ```

There is no baseline: the bot takes in every open issue that the list shows as one to take, and works on them one at a time with `max_parallel_workers: 1`. The agent first gives each issue a label. By default it does not fix an issue that it labels `feature` or `verification`: it only records it, and does not tell you. To have such issues fixed, give the label another `action` in `labels` before the bot takes them in. A later change does not bring back an issue that is already recorded.

Once the bot has recorded or stopped an issue, the list shows it as one that is not taken, with its label or the reason why it stopped.

| Setting | Default | Meaning |
|---|---|---|
| `source` | `notion` | `github` takes the issues of `repository`. `codex`, `notion`, `jev`, and `adapter` are then config errors |
| `issues.authors` | `"@me"` alone | Whose issues are taken: `"@me"` (the `gh` user), a GitHub login, or a bot's login with `[bot]` |
| `issues.assignee` | none | Take only the issues assigned to this account: one, written like those of `issues.authors`. Without it, it does not matter who is assigned |
| `merge.*` | `auto` | When a worker fixed only a part, the next one goes on in the same PR without a question |
| `labels` | the four of [Labels](#labels) and `maintenance` | `maintenance` has the `action` `repair`: a defect that no screen shows. `feature` and `verification` have `skip`: the issue is only recorded. When you write `labels`, only the labels you write are used |

Bot Config shows these settings in place of the ones of Notion. Choosing `github` there in a bot that has not run yet, such as one with the example config, turns `codex`, `notion`, `jev`, and `adapter` into comments. To choose `notion`, first write `codex` and `notion` in the file.

The other settings are as above. An issue is taken when it is open, its author is listed, it is assigned to the account in `issues.assignee` if you set one (to others too is fine), and no open PR of anybody else closes it or says `Part of #N`. While one of these does not hold, the bot leaves the issue alone, also when it already waits for a worker; a worker at work is told.

In a public repository, leave `issues.authors` at `"@me"` alone, because anybody can open an issue there, and a listed bot may pass on their words.

- **Whose text is followed.** The agent and the workers read only issues and comments by listed authors. Later changes to them are not checked, because only people with write access to the repository can change what somebody else wrote. A listed bot must not copy text of other people into its issues.
- **An issue of a listed bot**, such as one CI opens when a test fails, goes through the same steps as a person's: it gets a label, it must be assigned when you set `issues.assignee`, and its PR closes it (`Closes #N`).
- **The PR is ready for review, not a draft**, so the repository's own auto-merge may merge it with nobody reading it.
- **When the fix did not hold**, the issue gets one more PR once somebody opens it again after the merge.
- **The bot stops and asks you** on an Orca item when an issue came back twice, two workers did not finish it, three workers did no work on it, or three starts got no worker. `state.py reopen-task` tries again. It writes nothing on the issue.
- **To keep an issue for yourself**, take the account in `issues.assignee` off it. If you set none, stop the issue by hand in the bot's home, after a precheck has taken it in and before a worker starts on it. `state.py reopen-task` gives it back to the bot.

  ```bash
  python3 scripts/aerosmith/state.py stop-task example-org/example-app#12 "I fix it myself"
  # When it is in a bundle already. `state.py show` has the bundle's id.
  python3 scripts/aerosmith/state.py stop example-org/example-app#12-b1 "I fix it myself"
  ```

## Worker models

`worker_models` configures the model and optional reasoning effort passed to `orca orchestration worker-start` through `worker_model` and `worker_start_args` in `pending.json` and `state.py next`. Only `default` is allowed under `worker_models`.

```yaml
worker_models:
  default:
    claude:
      model: claude-opus-5-6
      effort: high
    antigravity:
      model: gemini-helium-xhigh
```

For the selected agent, resolution uses set-level replacement (`effort` is never merged across layers) in this order:

1. `worker_models.default.<agent>` in `<bot home>/config/automations/aerosmith.yaml`
2. `<bot home>/config/worker-models.yaml`
3. `<bots_root>/_orca/worker-models.yaml` (`ORCA_BOTS_ROOT` if set, otherwise the parent of `<bot home>`)
4. Agent default (no `--model` or `--effort`)

Omit `worker_models` or an agent entry to inherit the lower layers. Omit `effort` when the model does not take one, as with `antigravity` above. Both `precheck.py` and `state.py next` accept `--agent <agent>` to select or override the agent; otherwise they read `<bot home>/bot.json`. When `<bot home>/bot.json` is absent and `--agent` is not passed, `worker_model` and `worker_start_args` are omitted from their JSON output.

## Enable the Automation

Once the precheck runs by hand as [Configuration](#configuration) shows, enable the Automation the install registered. The install printed its id, and `orca automations list` shows it too.

```bash
orca automations edit <id> --enabled
```

`automation-precheck.sh` wakes the agent only when there is work to do, when it has newly stopped, or when [a reminder is due](../../README.md#what-still-waits-for-you-comes-back-each-day). The agent puts the stop reason on an item linked to `state/aerosmith/stop.json`. For exit code 14 (no baseline yet) it asks whether to record the baseline; for exit code 16 it asks you to add the last edited time property. While it stays stopped for the same reason, it wakes the agent once a day. So it does for the question about tasks that stopped at a limit, until you answer or open the task again. `owner-questions.json` has those questions.

`--results-to none` keeps run results out of the bot's home and chat, so the agent's final message reaches no one and it ends every run with `NO_REPLY`. It writes to you only on Orca items, one per ticket. It finds a ticket's item again with `orca bot item list --link <ticket URL>` before it adds one, so a new run on the same ticket writes to the same item. A worker's result, with its PR link, is a comment on the ticket's item. When you have something to check or decide (a question a worker could not settle, a stop), the item turns Needs you with a question and options. A run with nothing for you writes nothing.

## Let the factory start the work

`scripts/aerosmith/jobs.py` does the precheck's part for a factory that decides when each job starts. Do not run it beside the Automation; use one or the other.

```bash
python3 scripts/aerosmith/jobs.py --home . scan          # reads and records what the precheck does, and prints every job as JSON
python3 scripts/aerosmith/jobs.py --home . scan --look   # the same JSON, and writes nothing in state/
python3 scripts/aerosmith/jobs.py --home . take <id>...  # writes pending.json for these jobs; the agent goes on as always
python3 scripts/aerosmith/jobs.py --home . retry <id>    # opens an issue of `stuck` again
```

- `scan` never writes `pending.json` and does not look at the load of the machine. Changes and events that it finds once stay in `state.json` (`untold`) until `take` hands them to an agent, or until the precheck does when you turn the Automation back on.
- With `source: github`, `scan` reads in full only the issues that changed since it last read them, so that a run in which nothing changed asks GitHub a few times, however many issues are open. An issue counts as changed when its own time of last update changes, when a pull request that it is linked to does, or when another open pull request of the repository says that it works on it. What changes none of these, such as a pull request of another repository that names the issue, is found within 10 minutes when `scan` runs every minute. The precheck reads every issue in full each time.
- `take` exits 3, says why, and changes nothing when one of the jobs cannot start any more: an agent is at work, no worker slot is free, or the job is gone. With `source: github` it first reads the issues of the jobs from GitHub, and also exits 3 when GitHub gives no complete answer (changing nothing) or when one of them is no longer one to work on (dropping only that issue's saved read from `issue_reads` so the next `scan` reads it again, without writing `pending.json` or changing ticket, task, or bundle state).
- A precheck stop is a job too. After `take` for it there is no `pending.json`, so the agent puts `stop.json` on its Orca item. The daily reminder of questions is a job as well. Taken together with other jobs, it goes out at the start of the same run.
- `take` writes the ids of the bundles of the chosen repairs in `first` of `pending.json`, also of a bundle that the agent has yet to make. `state.py next` starts these first. After them, the agent also starts the other queued bundles, oldest first, as long as a slot is free and the machine has room. The precheck leaves `first` empty.
- With `source: github`, `scan` also prints `stuck`: the issues that are still to be worked on, but that the bot stopped without asking you, or whose PR merged and fixed only a part. Each has an `id`, the `reason`, and a `version` that changes when the issue gets stuck again after a `retry`, or when somebody closes the issue and opens it again. An issue that the bot asks you about itself and an issue that it only recorded are not there. While the precheck is stopped, `stuck` is missing.
- `retry` does what `state.py reopen-task` does, also for an issue whose PR merged, and also while an agent is at work. The next `scan` then shows the issue as a job. It exits 3 and changes nothing when the issue is not in `stuck` any more.

## Replace the adapter

Set `adapter` to an executable's path (relative to the bot's home is fine) to use it instead of the bundled Codex adapter. It is called as `<adapter> --home DIR <op>`, with JSON input on stdin and JSON output on stdout.

| op | Input | Output |
|---|---|---|
| `accounts` | none | `{"accounts": [{"name", "workspace"}]}` |
| `schema` | none | `{"properties": {name: type}}` |
| `query` | `{"edited_property"}` | `{"tickets": [ticket]}` (every one assigned to `notion.assignee_user_id`, if set, and not in an excluded status; the precheck applies `include` and `exclude`) |
| `get` | `{"ids": [...]}` | `{"tickets": [ticket + "in_data_source"]}`; a missing page is `{"id", "missing": true}` |
| `fetch` | `{"id"}` | `{"text"}` (the whole page) |
| `bodies` | `{"ids": [...]}` | `{"bodies": {id: body}}` |
| `history` | `{"id", "since"?}` | `{"text"}` (change history) |
| `append` | `{"id", "heading", "text", "files"?, "bundle"?, "run"?}` (`bundle` and the `run` of its worker go together) | `{"ok": true, "files": number uploaded}` (adds a heading, text, and images or videos at the end of the body, and records the ticket's edit time after it in the ticket's `own_writes`) |

A ticket is `{"id", "url", "title", "status", "assignees", "properties", "edited_at", "urls"}`. `id` is 32 hex digits, and `assignees` is an array of user UUIDs. `properties` holds the values of the properties named in `include` and `exclude`, as `{name: [values]}` (`[]` when empty). `edited_at` is the last edit time (ISO 8601, milliseconds), and `urls` the values of `notion.url_properties`. A failure is exit code 1 with `{"error": {"kind", "message"}}`, and a refusal is exit code 3 with `kind: "refused"`. `kind: "account"` becomes precheck exit code 11, and any other kind becomes 13.

## Tests

```bash
./orca/automations/aerosmith/tests/test-aerosmith.sh
```

They use no real Codex, Notion, GitHub, or Jev. `tests/fake_codex.py` stands in for Codex's app-server, `tests/fake_gh.py` for `gh`, and a small HTTP server inside the tests for Jev and for Notion's upload endpoint.
