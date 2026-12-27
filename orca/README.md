# orca

> **English (`README.md`)** | [日本語 (`README.ja.md`)](./README.ja.md)

Parts that go into an Orca bot. Read this when you own a bot and want to choose an Automation, install it, and enable it.

| Automation | What it does | Runs by default every |
|---|---|---|
| [`aerosmith`](./automations/aerosmith/README.md) | Opens draft PRs from the Notion tickets assigned to you | 30 minutes |
| [`moody-blues`](./automations/moody-blues/README.md) | Has a worker in a separate context, told not to change code, verify your open PRs, and records proven failures | minute |
| [`crazy-diamond`](./automations/crazy-diamond/README.md) | Watches your open PRs and has workers handle new conflicts, CI failures, and comments | minute |
| [`harvest`](./automations/harvest/README.md) | Links tickets, PRs, and issues, and tracks the status of the tickets. It fixes a wrong status on its own only for the causes you set, and asks you about the others | 15 minutes |
| [`hierophant-green`](./automations/hierophant-green/README.md) | Answers for you, until a deadline, the messages that need an answer in the Slack threads you register | minute |

Each one starts with a precheck that uses no LLM. The agent wakes only when there is something to do.

The other folders:

- [`plugins/bot-config/`](./plugins/bot-config/README.md) is a plugin that changes the models of workers, and the settings of Automations, inside Orca.
- [`lib/`](./lib/) holds the Python that the Automations share, and the installer, `install.py`. The top of each file says how to use it.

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

`aerosmith`, `moody-blues`, `crazy-diamond`, and `harvest` also tell you once, on an item, when the precheck stops on a wrong setting or a failed connection. The precheck exits with `0` to wake the agent, `1` when there is nothing to do, and `10` or above when an error stopped it.

## How the Automations work

Colors and shapes mean the same in the README of every Automation. A dotted arrow works only when you set it up. The numbers in the figures are the numbers below.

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

1. [aerosmith opens pull requests from tickets](./automations/aerosmith/README.md#the-flow-in-detail)
2. [moody-blues verifies pull requests](./automations/moody-blues/README.md#the-flow-in-detail)
3. [crazy-diamond fixes pull requests](./automations/crazy-diamond/README.md#the-flow-in-detail)
4. [Verifying and fixing repeat](#verifying-and-fixing-repeat)
5. [harvest links tickets, pull requests, and issues, and tracks their status](./automations/harvest/README.md#the-flow-in-detail)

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

### Verifying and fixing repeat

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
