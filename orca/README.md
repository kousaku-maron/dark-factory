# orca

> **English (`README.md`)** | [日本語 (`README.ja.md`)](./README.ja.md)

Parts that go into an Orca bot. Read this when you own a bot and want to choose an Automation, install it, and enable it.

| Automation | What it does | Runs by default every |
|---|---|---|
| [`aerosmith`](./automations/aerosmith/README.md) | Opens PRs, as drafts or ready for review, from the Notion tickets assigned to you or from [GitHub issues](./automations/aerosmith/README.md#take-issues-from-github) | 30 minutes |
| [`moody-blues`](./automations/moody-blues/README.md) | Has a worker in a separate context, told not to change code, verify your open PRs, and records what it finds | minute |
| [`crazy-diamond`](./automations/crazy-diamond/README.md) | Watches your open PRs and has workers handle new conflicts, CI failures, and comments | minute |
| [`harvest`](./automations/harvest/README.md) | Links tickets, PRs, and issues, and tracks the status of the tickets. It fixes a wrong status on its own only for the causes you set, and asks you about the others | 15 minutes |
| [`sticky-fingers`](./automations/sticky-fingers/README.md) | Asks you once about each PR that waits only for your approval, and merges the commit you say yes to | never on its own: only [`dark-factory`](../apps/dark-factory/README.md) starts it |
| [`hierophant-green`](./automations/hierophant-green/README.md) | Answers for you, until a deadline, the messages that need an answer in the Slack threads you register | minute |

Each one but sticky-fingers starts with a precheck that uses no LLM. The agent wakes only when there is something to do.

The other folders:

- [`plugins/bot-config/`](./plugins/bot-config/README.md) is a plugin that changes the models of workers, and the settings of Automations, inside Orca.
- [`lib/`](./lib/) holds the code that the Automations share, and the installer, `install.py`. The top of each file says how to use it.

## Install an automation

1. Create the bot in Orca.
2. Get what the Automation's README lists under its requirements.
3. Run `install.sh` at the root of this checkout, with the bot's home and the bot's name as `orca bot list` shows it.

   ```bash
   orca/automations/<name>/install.sh ~/.orca/bots/<bot> --bot "<bot name>" --set timezone=Asia/Tokyo
   ```

4. Replace the values in `~/.orca/bots/<bot>/config/automations/<name>.yaml` with your own.
5. Run the precheck by hand and check that it does not stop on an error. The Automation's README has the command, and says how to make the first record.
6. Enable it. `orca automations list` shows the `<id>`.

   ```bash
   orca automations edit <id> --enabled
   ```

`install.sh` does the following. Running it again gives the same result.

- It writes `skills/<skill>/SKILL.md` into the bot. This is a real file, not a link, because Orca offers a bot only real files. It tells the agent to read the skill in this checkout.
- It links `scripts/<name>` to the `scripts/` of this checkout.
- It copies `config.example.yaml` when the bot has no config yet.
- It creates the Automation, disabled. When the bot has one of the same name, it uses that one and prints each setting that differs from `automation.json`.

It never replaces a file you wrote. It stops before it changes anything when an input is missing, the bot does not exist, or the bot has two Automations of that name.

| Option | Does |
|---|---|
| `--set <input>=<value>` | Gives an input, such as `timezone` or `schedule`. In a terminal, it asks for each input that has no default. Anywhere else, it stops and names the `--set` to add |
| `--name "<name>"` | Uses the Automation of this name, such as one you made by hand. Pass it on every later install too |
| `--update` | Changes the settings of the Automation in use that differ from `automation.json`. An input you do not pass keeps its saved value. It never enables or disables the Automation |
| `--dry-run` | Prints what it would do, and changes nothing |

## Where the results arrive

A run of an Automation writes what it has to tell you only on an Orca item. Nothing arrives in the chat. When it needs a decision, the item becomes Needs you, and you answer on the item.

`aerosmith`, `moody-blues`, `crazy-diamond`, and `harvest` also tell you, on an item, when the precheck stops on a wrong setting or a failed connection, and again [once a day](#what-still-waits-for-you-comes-back-each-day) until it is fixed. The precheck exits with `0` to wake the agent, `1` when there is nothing to do, and `10` or above when something is wrong.

When the Python of a precheck crashes, because a script does not load, an exception was not caught, or something killed it, every Automation tells you once too. The item links `state/<name>/crashes/`, with one file per crash. A crash counts as the same one while the error has the same type and comes from the same lines, and you hear of it again after a week without it, or when it comes back after you answered that the cause is fixed. A precheck that runs out of its time limit does not reach you this way: `orca automations runs --id <id>` lists it as skipped.

### What still waits for you comes back each day

While something waits for you, the Automation writes to the same item again, 24 hours after it last told you, and sets it to Needs you. It adds no new item, and the questions on the item stay open with their choices.

| What waits | Automations | Until |
|---|---|---|
| The precheck stopped on a wrong setting or a failed connection | all five | it is fixed |
| Wrong columns in Notion | moody-blues, crazy-diamond | they are fixed |
| Missing skills | moody-blues | they are installed |
| The state of crazy-diamond cannot be read | moody-blues | it can be read, or `crazy_diamond_outlook` is removed |
| A question about a PR that reached a round limit, or whose workers were lost | crazy-diamond | you answer, the counts are reset or another worker starts on it, or the PR is closed |
| A question about tasks that stopped at a limit, or whose workers were lost | aerosmith | you answer, or the task is open again |

A question is over once you choose one of its answers on the item. When you answer it in a comment of your own words, Orca keeps the question open, and the agent that reads the comment ends the reminders. The reminder is not exact to the minute: it comes with the next run after the 24 hours.

## How the Automations work

The pictures in the README of every Automation read the same way. A card with the tag `Program` or `AI` does work. A card without a tag is something that is read or written, or where the flow stops. What you do is in the frame `You`, and an orange dot marks your answers. A dotted line works only when you set it up, and its label is the name of the setting. The numbers in the pictures are the numbers below.

1. [aerosmith opens pull requests from tickets](./automations/aerosmith/README.md#the-flow-in-detail)
2. [moody-blues verifies pull requests](./automations/moody-blues/README.md#the-flow-in-detail)
3. [crazy-diamond fixes pull requests](./automations/crazy-diamond/README.md#the-flow-in-detail)
4. [Verifying and fixing repeat](#verifying-and-fixing-repeat)
5. [harvest links tickets, pull requests, and issues, and tracks their status](./automations/harvest/README.md#the-flow-in-detail)

### One run

Every Automation but sticky-fingers starts with its precheck, on a schedule. The precheck is a program that uses no AI by default, and the run ends there when there is nothing to do. A worker's report or your answer wakes the agent again. harvest, hierophant-green, and sticky-fingers have no workers, and their agents do the work themselves. The precheck of hierophant-green reads Slack, not Notion or GitHub.

![The precheck, a program, runs on a schedule and reads Notion or GitHub. When there is nothing to do, the run ends there and no AI wakes up. When there is work, or an error stopped the precheck, the agent wakes and sorts the work. The queue, a program, picks one that may start, and a worker, an AI, does that work and reports to the agent. When the agent needs you, it asks on the Orca item, and your answer goes back to it.](./assets/one-run.svg)

### Is there room for one more worker

aerosmith, moody-blues, and crazy-diamond start a worker only when the memory and the CPU of the machine have room for it, however many workers other Automations, other bots, or you have started. `max_parallel_workers` stays the most that one Automation runs at once.

- **There is room** when at least 3 GB are free: enough for one worker and one run of the tests. On Linux, programs must also wait for memory less than 5% of the time. The CPU must have room as well: a load average below 4 per CPU over the last 5 minutes. A short peak keeps nobody waiting, and neither does one run of the tests.
- **One at a time.** After a start, the next worker on the machine waits 60 seconds, because the memory of a new one shows only after a while. A precheck that wakes an agent to start a worker keeps the turn for it, for 2 minutes at most, and that worker starts even when the memory got short in the meantime. The agents of all three Automations wait up to 90 seconds for their turn, so one run can start several workers, a minute apart.
- **Higher priority comes first, and ties go to whoever has waited longest**, whether an Automation or a chat. `--priority` is an integer where smaller numbers go first (for example: `10` for open pull requests and `main` CI failures, `20` for urgent issues or urgent direct requests, `30` for normal planned work and the default, and `40` for lower-priority work). Entries without a priority count as `30`. One that was told to wait gets its place at its first ask, and has it until it is allowed to start. The others wait for it only for 5 minutes after it last asked, so a machine with room does not stand still for one that asks every half hour. When that one asks again and there is room, it still comes before those that began to wait later. After 2 hours without an ask, it has lost the place.
- **Without room, the work stays in the queue** and wakes no agent. The first precheck that finds room starts it. No worker that runs is stopped.
- **An Automation none of whose workers run** waits for room for 30 minutes at most, or it would never start on a machine that never has any. Then it starts one worker all the same, whoever else waits. Each Automation has its own 30 minutes, which count only while none of its workers run, and start again when it has not asked for 2 hours.
- **When the memory cannot be read, or this check itself fails**, workers start as if there were room, up to `max_parallel_workers`. The precheck says so. When only the load of the CPU cannot be read, the memory alone decides.

Before you start a worker by hand or from a chat, ask in the same way. The command prints one line with the reason, and exits 0 when a worker may start and 1 when it has to wait. After a 0, the next worker waits 60 seconds. `--who` takes any name of your own, the same each time, and gives you a place in the line of the Automations. `--priority` sets your integer priority (smaller goes first, default `30`). After a 1, ask again within 5 minutes, or others may start before you. Under a name, you also wait for room for 30 minutes at most, and `--running` turns that off when one of your workers already runs. All that ask without a name share one place. With `--look` it only answers.

```bash
python3 orca/lib/machine_gate.py worker --who my-chat --priority 30  # in this repository
python3 orca/lib/machine_gate.py worker --who my-chat --look
python3 orca/lib/machine_gate.py report                                # how many started, how often one had to wait, and why
```

`DARK_FACTORY_GATE=off` in the environment turns the check off. The numbers are in `Limits` at the top of [`machine_gate.py`](./lib/machine_gate.py).

### Verifying and fixing repeat

When crazy-diamond pushes, the new commit goes back to CI and verification. By default, it pushes to one pull request at most 2 times for moody-blues findings, 5 for comments from bots, 10 each for conflicts, CI failures, and comments from people, and 20 in all. The count starts again from 0 when someone else pushes. moody-blues tells you about a `pass` and a `fail` on the Orca item, and asks nothing. With the dotted arrow set up, crazy-diamond fixes the findings and asks you about the ones it cannot decide. Without it, you decide what to do about them.

![A new commit on the pull request goes to CI. When CI passes, a worker of moody-blues, an AI, verifies the commit and saves pass or fail in the result file. You read the result, mark the pull request ready, and merge it. When CI fails, crazy-diamond, a program, checks its push count. Under the limit, a worker, an AI, fixes the failure and pushes, and the new commit goes around again. At the limit, you reset the count or take over. With verifier_artifacts_dir set, the findings in the result file also go to crazy-diamond.](./assets/verify-and-fix.svg)

## Reports in Notion

moody-blues and crazy-diamond write a report about each pull request they work on: what a verification found, and what was decided about each finding. `report_to` in the config of each says where it goes.

| `report_to` | Where the report goes |
|---|---|
| `none` (default) | Nowhere. It stays in the bot's home |
| `github` | On the pull request, only in a private or internal repository. The precheck stops with a config error when one of its `repositories` is public. When GitHub does not say whether a repository is, nothing of the report goes there |
| `notion` | A page in Notion for each pull request and commit. GitHub gets nothing of the report. The commit status, when you turn it on, shows a state and counts, and opens the page |

To set up `notion`:

1. Connect Notion in Codex. The bot writes through that connector, without running a model.
2. Choose a page in Notion that only the people who may read the reports can see. Everybody who can see the page can read them.
3. Let a program make the database on that page and write the config. [`/dark-factory:setup`](../plugins/README.md#set-up-dark-factory) asks you for the page and runs it. To run it yourself, name the config of each bot that is to write there, and the name of Codex's Notion connector:

   ```bash
   python3 orca/lib/setup_report_database.py make --home ~/.orca/bots/<bot> --link "Example" --page <URL of the page> \
     ~/.orca/bots/<bot>/config/automations/moody-blues.yaml ~/.orca/bots/<bot>/config/automations/crazy-diamond.yaml
   ```

   It makes one database for all of them, and none when a config names one already. When it cannot tell whether Notion made the database, it makes no second one, ends with the error `unknown`, and says what to look for in Notion. After `unknown`, do not run the same command again: look in Notion first. When the database is there, run `use` with its URL, as the next paragraph says. Only when you have made sure that it is not there, run `make` with `--not-in-notion`. When it stops before the config is written for any other reason, put right what the error says and run the same command again, with `--not-in-notion` if you used that. Leave `--not-in-notion` out only when the error says to, when the error is `busy` or `conflict`, or when the command ended without an answer: a database may be there by then, and it goes on with that one. When you deleted that database in Notion, run it with `--not-in-notion`: it makes another one.

To use a database that you have, first look at Share on it in Notion: everybody who can see the database can read the reports. Then run `use` with `--database <URL of the database>` in place of `make` and `--page`. It changes nothing in the database. It writes the config when the columns are right, and lists the differences when they are not.

The database has these columns. Their names are Japanese, and [`report_page_text.py`](./lib/report_page_text.py) has each one and the options of the two selects:

| Column | Type | Holds |
|---|---|---|
| `TITLE` | Title | The number and title of the pull request |
| `REPOSITORY` | Text | `OWNER/REPO` |
| `PR_URL` | URL | The URL of the pull request |
| `COMMIT` | Text | The commit the report is about |
| `KIND` | Select | `VERIFICATION` (moody-blues) or `TRIAGE` (crazy-diamond) |
| `RESULT` | Select | `PASSED` or `FAILED` (moody-blues); `WAITS_FOR_OWNER`, `UNDECIDED`, or `DECIDED` (crazy-diamond) |
| `BLOCKING` | Number | How many findings block the merge |

The config then has this. `data_source` is the URL that Notion gives for the data source of that database, or its UUID.

```yaml
report_to: notion
notion:
  link_name: "Example"   # the name of Codex's Notion connector
  data_source: "collection://00000000-0000-0000-0000-000000000000"
```

- **A page is overwritten when its report changes**, so do not write on it. The report is made by a program from the JSON in the bot's home, which stays the source.
- **Writing a page holds nothing up.** The precheck starts a process of its own for it and does not wait. That process ends after 120 seconds, and the next run writes what is left. Until the page is there, the commit status opens the pull request.
- **A pull request that is merged or closed before its page is there** gets the link too. A later precheck changes the link of its commit status, once, and leaves the state and the text as they are. When GitHub refuses that with 403, 404, or 422, the link stays the pull request.
- **When Notion fails**, the commit status is written all the same, and the report does not go to GitHub instead. The precheck names the report and the error on stderr, and a run at least 10 minutes later tries again, also when the report already has a page. Notion may still carry out what the failed run asked for: a new page, or an older text on the page there is. What comes even later stays as a second page, or as the older text until the report changes again.
- **When the columns differ from the list above**, moody-blues or crazy-diamond tells you, as a Needs you item in Orca that says what to change, and again [once a day](#what-still-waits-for-you-comes-back-each-day). A column can be missing or have another type, and a select can lack an option that this bot writes. Until the columns are right, it writes no page, and everything else goes on. It looks at them again every 10 minutes and then writes all the pages that wait. It never changes the columns itself. Further columns and options are fine. Each bot tells you on its own, also when both use the same database.
- **What this does not prevent:** in a public repository, the diff of a fix still lets a reader infer what was wrong. And that the AI keeps a finding out of its commit messages, pull request descriptions, and replies is only an instruction, not a lock.

## Worker models

A worker uses the first model that is set in this order:

1. `worker_models` in the Automation's config (`aerosmith`, `moody-blues`, and `crazy-diamond` only)
2. `~/.orca/bots/<bot>/config/worker-models.yaml`
3. `~/.orca/bots/_orca/worker-models.yaml`, for every bot
4. With none of them, the default model of the bot's agent

The files in 2 and 3 list coding agent IDs:

```yaml
antigravity:
  model: gemini-helium-xhigh
  fallbacks:
    - claude-opus-5-5-high
    - claude-sonnet-5-5-high
  min_remaining_percent: 5

claude:
  model: claude-opus-5-6
  effort: high
```

- The entry that is found is used as a whole. It takes no field from an entry later in the order.
- `model` is required. To pass no `effort`, leave the line out.
- Only `antigravity` takes `fallbacks` and `min_remaining_percent` (default `5`). When the weekly or the 5-hour quota, whichever has less left, falls below this percentage, the next model is used. When all of them are below it, the one with the most left is used. When the quota cannot be read, `model` stays.
- A broken file is an error, also when an earlier entry would win.

To see the model a bot really uses, run this. It does not include 1.

```bash
python3 orca/lib/worker_model.py --home ~/.orca/bots/<bot>
```

## Update and remove

A pull of this checkout brings new skill text and scripts at once. When the `description` of a skill changed, run `install.sh` again. When `prompt.md` or `automation.json` changed, run it with `--update`.

To stop an Automation, run `orca automations edit <id> --disabled`. To remove it, run `orca automations remove <id>`. The config and state files stay in the bot's home.

## Write an automation

Run `./dev/new-automation.sh <name>`. It creates `orca/automations/<name>/`, an Automation that works and finds nothing to do, and prints what to do next. `prompt.md` is the Automation's prompt, and `settings.py` holds the settings the [Bot Config panel](./plugins/bot-config/README.md) shows.

| Key of `automation.json` | Required | Meaning |
|---|---|---|
| `name` | yes | The folder's name |
| `displayName` | yes | The Automation's name on the bot. The installer finds an existing Automation by it |
| `trigger` | yes | Exactly one of `schedule` (a 5-field cron expression, or an RRULE such as `FREQ=DAILY;BYHOUR=9;BYMINUTE=0`) or `on` (a list of event rules such as `"github.pr_opened in={repository} from=me"`). A preset such as `hourly` is refused |
| `timezone` | no | The IANA timezone of the schedule. Without it, Orca uses the host's clock |
| `precheck` | no | `command`, and `timeoutSeconds` (Orca's default is 60, at most 600) |
| `runsIn` | no | `new` (default), `chat`, or `chat:<id>` |
| `resultsTo` | no | `chat` (default), `thread`, `none`, or `channel:<channel>` |
| `inputs` | no | What the installer asks for: `description`, and `default` when there is one |

`displayName`, `trigger`, `timezone`, and `precheck.command` may hold `{home}` (the bot's home), `{bot}` (the bot's name), and `{<input>}`. Every input must be used, and every placeholder must be an input, `{home}`, or `{bot}`. For an example, see [`harvest/automation.json`](./automations/harvest/automation.json).

Run the tests with `./orca/lib/tests/test-orca-lib.sh`. They check every `automation.json` and never call the real Orca.
