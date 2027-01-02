# dark-factory

> **English (`README.md`)** | [日本語 (`README.ja.md`)](./README.ja.md)

`dark-factory` runs the work of aerosmith, moody-blues, crazy-diamond, harvest, and sticky-fingers from one place, with one box for each repository. The command calls such a box a factory. These five are its stations. Each one says which jobs it has, and `dark-factory` decides [which job starts next](#which-job-starts-next) and hands it to the bot in charge.

**A new box is paused.** It then only shows which jobs there are and in which order it would start them. The [Automations](../../orca/README.md) run as before until you [switch over](#switch-a-box-over). [sticky-fingers](../../orca/automations/sticky-fingers/README.md) has none of its own, so it works only in a box that is not paused.

## Install it

You need:

- One of these:
  - Linux or WSL2 on x86-64, with glibc 2.34 or newer, such as Ubuntu 22.04 or Debian 12.
  - macOS 15 or newer on a Mac with Apple silicon.
- [`gh`](https://cli.github.com/), logged in with `gh auth login`.
- `python3`, `git`, and `orca`, which the [Automations](../../orca/README.md) need too.

To be led through these steps and [the switch](#switch-a-box-over) in the chat of a bot, type [`/dark-factory:setup`](../../plugins/README.md#set-up-dark-factory) there. To do them by hand:

1. Install the command:

   ```bash
   curl -fsSL https://github.com/kousaku-maron/dark-factory/releases/latest/download/install.sh | sh
   ```

   This only puts the command in place. It starts no server and registers nothing, and you can run it again at any time. When `~/.local/bin` is not in your `PATH`, it shows the line to add. To install a certain version, end the line with `| sh -s 0.0.1`.

2. Register a repository, and name the bot that is in charge of it. The ID is `bot:` and then the `id` in `~/.orca/bots/<name>/bot.json`:

   ```bash
   dark-factory factory add OWNER/my-app --bot bot:abc
   ```

3. Start the server. It runs in this terminal until you press Ctrl+C:

   ```bash
   dark-factory serve
   ```

4. In another terminal, look at it:

   ```bash
   dark-factory status
   ```

To let the server start with the PC, [register it with systemd or launchd](#start-the-server-with-the-pc).

This is what a box looks like after somebody added a station and misspelled it. The path is shortened here:

```text
Server: version 0.0.1, last ran at 2026-12-31 19:37:32, 3 s ago

my-app
  repository     OWNER/my-app (can be read)
  aerosmith      bot:abc
  moody-blues    bot:other
  crazy-diamond  bot:abc
  jobs, read 3 s ago: none

Problems:
- ~/.dark-factory/factories/my-app/config.yaml:8:3: there is no station "harvset". Write below `stations:`, indented, one or more of aerosmith, moody-blues, crazy-diamond, harvest, sticky-fingers, each with a colon.
  Fix: write it right and save the file. Until then the server goes on with the last right config.
```

## Update it

```bash
dark-factory update
```

This changes to the newest version on [GitHub Releases](https://github.com/kousaku-maron/dark-factory/releases). When a new one gives you trouble, name the one before, as in `dark-factory update 0.0.1`. No old version stays on the PC, so this downloads it again. **While the version is 0.0.x, each new version can break what worked before**, also the settings of a box. You do not need to pause a box first: it stays as it was, and the jobs that a bot has already taken go on. A server under `serve --supervise` changes to the new version by itself, and `status` then shows that version. One that you started by hand goes on with the old version, and `update` tells you to start it again.

**When something goes wrong, the old version stays in place and goes on**, and `update` says why: the download failed, the checksum is wrong, the new version does not run on this PC, or it cannot read the settings of a box. The last one also happens while a `config.yaml` has a mistake, so write that right first.

## Start the server with the PC

`serve --supervise` is for a service manager. It starts the server again when it dies, and waits longer each time when it dies again soon. After 6 times within 15 minutes it gives up and ends, and `status` says why.

### With systemd, on Linux

1. On WSL2, write `systemd=true` under `[boot]` in `/etc/wsl.conf`, and run `wsl --shutdown` in Windows.

2. Write the service. Run this in a terminal where `gh`, `git`, `python3`, and `orca` work, and `codex` when a source is of the kind `notion`, because the server finds them on the `PATH` of that terminal:

   ```bash
   mkdir -p ~/.config/systemd/user
   cat > ~/.config/systemd/user/dark-factory.service <<UNIT
   [Unit]
   Description=dark-factory

   [Service]
   ExecStart=%h/.dark-factory/bin/dark-factory serve --supervise
   Environment="PATH=$PATH"
   Restart=on-failure

   [Install]
   WantedBy=default.target
   UNIT
   ```

3. Start it now and from now on, and let your services start before you log in:

   ```bash
   systemctl --user daemon-reload
   systemctl --user enable --now dark-factory
   loginctl enable-linger
   ```

- When you later install one of these commands somewhere else, do steps 2 and 3 again, and then `systemctl --user restart dark-factory`.
- When `loginctl` refuses, run `sudo loginctl enable-linger "$USER"`.
- A login of `gh` that exists only as `GH_TOKEN` in your shell does not reach this server.
- The log is in `journalctl --user -u dark-factory`.
- After the server gave up, start it with `systemctl --user restart dark-factory`.
- On WSL2 it starts with the Linux distribution, which Windows starts only when something uses it.

### With launchd, on macOS

1. Write the service. Run this in a terminal where `gh`, `git`, `python3`, and `orca` work, because the server finds them on the `PATH` of that terminal. The last line has to say `OK`:

   ```bash
   mkdir -p ~/Library/LaunchAgents
   cat > ~/Library/LaunchAgents/dark-factory.plist <<PLIST
   <?xml version="1.0" encoding="UTF-8"?>
   <plist version="1.0">
   <dict>
     <key>Label</key>
     <string>dark-factory</string>
     <key>ProgramArguments</key>
     <array>
       <string>$HOME/.dark-factory/bin/dark-factory</string>
       <string>serve</string>
       <string>--supervise</string>
     </array>
     <key>EnvironmentVariables</key>
     <dict>
       <key>PATH</key>
       <string>$PATH</string>
     </dict>
     <key>RunAtLoad</key>
     <true/>
     <key>KeepAlive</key>
     <dict>
       <key>SuccessfulExit</key>
       <false/>
     </dict>
     <key>StandardOutPath</key>
     <string>$HOME/Library/Logs/dark-factory.log</string>
     <key>StandardErrorPath</key>
     <string>$HOME/Library/Logs/dark-factory.log</string>
   </dict>
   </plist>
   PLIST
   plutil -lint ~/Library/LaunchAgents/dark-factory.plist
   ```

2. Start it now and at each login:

   ```bash
   launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/dark-factory.plist
   ```

- It starts when you log in, not before, and it stops while the Mac sleeps.
- When you later install one of these commands somewhere else, run `launchctl bootout "gui/$(id -u)/dark-factory"`, and do both steps again.
- A login of `gh` that exists only as `GH_TOKEN` in your shell does not reach this server.
- The log is in `~/Library/Logs/dark-factory.log`.
- After the server gave up, start it with `launchctl kickstart "gui/$(id -u)/dark-factory"`.

## Commands

| Command | What it does |
|---|---|
| `factory add <OWNER/REPO> --bot <ID>` | Creates the box, named after the repository, with all five stations, and the [settings of the sources](#the-sources) when there are none. It never overwrites a box |
| `factory remove <name>` | Deletes the folder of the box, with its settings |
| `status [name] [--json]` | Shows the version of the server and when it last ran, the installed version and the stations under `current/`, the bots in charge of each box, each bot's station `scripts/` and `skills/` targets and which ones are outdated or outside `current/`, whether the server could read the repository, the jobs of each box, and each problem with its fix. It changes nothing. With `--json` it prints one object (`server`, `installed`, `boxes`, `bots`, `outdated`, and `problems`) for a program |
| `resume <name>` | Lets the box hand out jobs |
| `pause <name>` | Stops that. Jobs that a bot already has go on |
| `hold <OWNER/REPO> <PR> --for <time>` | Hands out no job that changes this pull request [while you work on it](#hold-a-pull-request-while-you-work-on-it) |
| `release <OWNER/REPO> <PR>` | Ends that before the time is over |
| `job next --bot <ID>` | For the bot, not for you: hands it the jobs of its boxes that may start now, each one once, and prints which skills it has to run. It also tells the bot once when a station [took too long](#how-often-and-how-long). It also asks you about [what is stuck](#what-no-station-goes-on-with) and about [CI that stays red](#ci-that-stays-red-on-the-default-branch), and does what you answer. With `--peek` it only looks and changes nothing |
| `job report <job> <state> --run <run>` | For the bot, not for you: records how a job goes. The state is `started`, `working`, `asking`, `done`, or `failed`. `<run>` stands for the one time that the job was handed out, so a late report about an earlier time is refused. `asking` also needs `--item` and `--inputs`, `done` needs `--inputs`, and `failed` needs `--why`. `job next` gives no bot a run yet, so for now every report is refused |
| `job show <job>` | For you: prints as JSON what is recorded about a job in all boxes: how it went, and what the bot asked you about it. It changes nothing. `job next` does not write this record yet, so for now no job is found. To see the jobs that are going on, use `status` |
| `serve` | Runs the server in this terminal. Ctrl+C stops it. It does not start when another one runs already |
| `serve --supervise` | The same for systemd, launchd, and the like: starts the server again when it dies, and changes to the new version after an update |
| `update [version]` | Changes to the newest version, or to the one you name |
| `version` | Shows the installed version |
| `context <name> <station>` | For the stations, not for you: prints as JSON what the settings of the box say to this station, and in which folder of its bot its own files are |
| `doctor [--json]` | Checks that [all is connected right](#check-that-all-is-connected), and shows each problem with its fix. It changes nothing and asks nothing. With `--json` it prints the same for a program |
| `wrapper check [DIR] [--json]` | Checks a `pstack-out-of-tree` wrapper (default `.`) without changing anything: its shim scripts, managed `AGENTS.md` block, `CLAUDE.md` bridge, hook files and gate matchers, git `core.hooksPath`, and playbook links. Uses `PSTACK_OUT_OF_TREE_DIR` or `${XDG_CONFIG_HOME:-~/.config}/pstack-out-of-tree`. Exits with 1 when it finds a problem |
| `wrapper init DIR REPO [--clone URL] [--no-git-init] [--json]` | Creates a new `pstack-out-of-tree` wrapper for `REPO` by running the overlay's `scripts/init-wrapper.sh`, then reports the same read-only check result. Never prompts |
| `wrapper sync [DIR] [--force] [--json]` | Syncs shims, managed `AGENTS.md` block, `CLAUDE.md` bridge, hook files, git `core.hooksPath`, and playbook links via the overlay's `scripts/install.sh --wrapper`, then reports the check result. With `--json` it returns `action`, `ok`, `exit_code`, `skipped`, `output`, `parts`, and `problems`. Never prompts |
| `check` | Says which settings of a box or of the sources cannot be read. `update` asks the new version this before it replaces the old one |

The exit code is 0 when the command did it, 1 when it could not, and 2 when you called it in a wrong way. `job next` also exits with 1 when the bot has nothing to do now, so `job next --peek` works as the precheck of an Automation. `job report` exits with 3 when it refuses a report because the run is not the current one: the bot then stops, and writes, pushes, and answers nothing more. An exit code of 1 or 2 is no reason for the bot to stop its job. `doctor` exits with 1 when it found a problem. `serve` exits with 3 when another server runs already. `hold` exits with 3 when a job that changes the pull request is [already out](#hold-a-pull-request-while-you-work-on-it).

### Check that all is connected

`status` shows how things go, and `doctor` whether they are connected right. Run it after you set up a box or moved something. It also looks at a paused box.

It looks from your terminal, and also at what the server last read, as long as the server runs. The server can have another `PATH` and another login of `gh`, so `gh` may work for you and not for the server. Such a problem says that the server could not read something, and its fix is about the environment of the server. The server tries GitHub again about once a minute, and asks each station again after [its `every`](#how-often-and-how-long), so after you fixed it, `doctor` can still show the old problem for that long. When the server starts again, it asks every station at once. When your terminal and the server have the same problem, it is shown once.

| It looks at | Names of the problems |
|---|---|
| The commands, and the login of `gh` | `gh_missing`, `git_missing`, `python_missing`, `orca_missing`, `gh_not_logged_in`, `github_timed_out`, `github_failed` |
| The server | `server_never_ran`, `server_gave_up`, `server_not_running`, `server_old_version` |
| The settings of the [sources](#the-sources) and of each box, and whether `gh` can read its repository | `config_wrong`, `repository_not_found` |
| What the server that runs could not read last: GitHub, and the jobs of each station | `gh_missing`, `python_missing`, `gh_not_logged_in`, `github_timed_out`, `github_failed`, `repository_not_found`, `jobs_not_read` |
| The bots of each box, and the script and the skill of each station in their homes | `bot_missing`, `script_missing`, `script_link_broken`, `skill_missing`, `skill_link_broken` |
| The Automation of each bot that [asks for work](#switch-a-box-over), and in a box that is not paused the old ones of its stations | `automation_missing`, `automation_off`, `old_automation_on`, `orca_failed` |

`--json` prints one object. `boxes` lists the boxes that it looked at, and `problems` is empty when all is well. The names stay the same. `boxes`, `stations`, and `bot` of a problem say whom it is about, and are empty or `null` when it is about the whole PC:

```json
{"boxes":["my-app"],"problems":[{"name":"automation_off","boxes":["my-app"],"stations":["aerosmith","harvest"],"bot":"bot:abc","what":"The Automation \"Get jobs\", which gets the jobs of bot:abc, is turned off.","fix":"orca automations edit 1a2b --enabled"}]}
```

## The settings of a box

`factory add` writes `~/.dark-factory/factories/<name>/config.yaml`, and you edit it:

```yaml
repository: OWNER/my-app
source: github
bot: "bot:abc"
stations:
  aerosmith:
  moody-blues: {bot: "bot:other"}
  crazy-diamond:
  harvest: {every: 15m, timeout: 10m}
```

| Item | What it is |
|---|---|
| `repository` | The repository on GitHub |
| `source` | The [source](#the-sources) of the kind `github` that the repository is read through |
| `bot` | The bot in charge of every station that names no other |
| `stations` | The stations of the box: `aerosmith`, `moody-blues`, `crazy-diamond`, `harvest`, `sticky-fingers`. A station you leave out does not run |
| `bot` under a station | Another bot that is in charge of it |
| `every` under a station | How often the server asks it for its jobs. `1m` when you write none |
| `timeout` under a station | How long the server waits for its answer. When you write none, `5m` for harvest, `2m` for aerosmith, and `1m` for the others |

`every` and `timeout` take a whole number and `s`, `m`, or `h`, from `1s` to `24h`. The server reads the tickets in Notion that [`tickets`](#tickets-in-notion) names. The items `authors`, `max_workers`, and `reports`, and any other item under a station, [change nothing yet](#the-sources). Any other item at the top counts as a mistake.

The server reads the file again every minute. **When the file has a mistake, the server goes on with the last right settings**, also after a restart, and `status` shows the file, the line, and what to write. A box that never had right settings does not run.

### The sources

`~/.dark-factory/config.yaml` gives each connection to the outside a name, for all boxes on this PC. `factory add` writes one with `github` when there is none. Write no key and no token in it:

```yaml
sources:
  github:
    kind: github
    connection: my-login
  team-notion:
    kind: notion
    connection: "Team Notion"
    every: 30m
    timeout: 5m
```

| Item | What it is |
|---|---|
| `kind` | `github` or `notion` |
| `connection` | One of the accounts that `gh` is logged in with (`gh auth status` lists them), or the name of the connection to Notion in Codex. When you leave it out for `github`, it is the account that `gh` uses now |
| `every`, `timeout` | How often each repository or database is read through it, and how long one such read may take. When you write none, `1m` and `3m` for `github`, and `30m` and `5m` for `notion` |

A mistake in this file stops no box either: each goes on with the last right sources.

The server reads GitHub through the sources of the kind `github`, to see whether it can read the repository and for [`outside/github.json`](#what-is-on-the-pc) of each box:

- Boxes with the same source and the same repository share one read.
- After a read that failed, the server reads again after about a minute, or after `every` when that is shorter, until one works.
- All reads together take at most 2,500 points an hour, half of what GitHub gives a login. When your `every` or the reads after a failure would take more, the server waits longer.
- When a read takes longer than `timeout`, what was read before stays, and `status` tells you to write a longer one. A large repository can need more than `3m`.
- The server asks `gh` for the token of the account at each read, and writes it nowhere.

To find [what is stuck](#what-no-station-goes-on-with), and to do what you choose then, `dark-factory` still asks GitHub with the account that `gh` uses now. The stations still read the settings in the home of their bot. You can already write the items below for later. The server checks `authors`, `max_workers`, `tickets`, and `reports`, and passes all other items below a station on without a check. `dark-factory context my-app harvest` shows what it makes of them:

```yaml
authors: ["@me", "dependabot[bot]"]     # for each station that has none of its own
max_workers: 4                          # the same
tickets:                                # {source: github} for the issues of the repository
  source: team-notion
  database: "00000000-0000-0000-0000-000000000000"
  mapping: {title: Name, status: Status, assignee: Assignee, urls: [PR URL]}
reports:                                # {source: github} for the pull request itself
  source: team-notion
  database: "11111111-1111-1111-1111-111111111111"
stations:
  aerosmith: {max_workers: 1, authors: ["@me", "github-actions[bot]"]}
  sticky-fingers: {wait_minutes: 10}
```

### Tickets in Notion

When `tickets` of a box names a source of the kind `notion`, the server reads that database and writes it to [`outside/tickets.json`](#what-is-on-the-pc) of the box. It needs Codex, logged in and with a connection to Notion. No AI runs for it, and the server never writes to Notion. No station uses the file yet.

| Item under `tickets` | What it is |
|---|---|
| `database` | The ID of the data source, which Notion gives in the settings of the database, under its data sources. It is not the ID in the address of the page |
| `view` | The address of a saved view of it. Then only the rows of this view are read. When you leave it out, all rows are |
| `mapping` | Which column has the `title`, the `status` (of the type Status), the `assignee` (of the type Person), and the `urls`. You may leave out `assignee` and `urls` |

- The database needs a property of the type "Last edited time", which may stay hidden. The server reads the text of a ticket again when that time changed, when it was unreadable, or when it was within 60 seconds before the start of the previous read or later.
- Boxes with the same source, database, and view share one read, also when their `mapping` differs.
- Notion is read apart from GitHub, so a slow Notion does not hold up GitHub. Several databases are read one after the other.
- **The file always has all rows.** When a read does not get them all, the file from before stays, and `status` shows the connection and what to do. The first read of a large database can take longer than `timeout`. The next one then goes on from there, or write a longer `timeout`.

## The jobs of a box

The server asks each station of the box for its jobs, once a minute unless you [set another interval](#the-settings-of-a-box), and `status` shows them:

```text
my-app
  repository     OWNER/my-app (can be read)
  aerosmith      bot:abc
  moody-blues    bot:other
  crazy-diamond  bot:abc
  harvest        bot:abc
  paused: no job is handed out. This is the order it would choose. Start it with: ~/.dark-factory/bin/dark-factory resume my-app
  jobs, read 5 s ago:
    1   crazy-diamond  fix     PR #40      next     11 min
    2   moody-blues    verify  PR #50      next     5 min
    3   aerosmith      repair  issue #105  next     50 min
        crazy-diamond  fix     PR #45      running  15 min
        crazy-diamond  fix     PR #44      asking   2 h     1 question to you
        crazy-diamond  fix     PR #41      waiting  12 min  crazy-diamond fix of PR #40 goes first
        moody-blues    verify  PR #40      waiting  5 min   crazy-diamond fix of PR #40 goes first
        moody-blues    verify  PR #51      waiting  5 min   its checks still run
        harvest        cannot be read, asked 5 s ago, last read 88 s ago

Problems:
- my-app: the jobs of harvest cannot be read: scripts/harvest/jobs.py ended with exit code 1: the settings cannot be read.
  Fix: see what this says: cd ~/.orca/bots/a && python3 scripts/harvest/jobs.py --home ~/.orca/bots/a scan --look
```

| State | What it means |
|---|---|
| `next` | It would start now, in the order of the numbers |
| `running` | A worker, or the bot itself, is at it |
| `asking` | It waits for your answer, which you give where the bot asked |
| `waiting` | It cannot start yet, and the text says why. The reason comes from [the order](#which-job-starts-next) or from the station itself |

The time is since when the job is in this state. Jobs that ended are not in the list.

The server runs `python3 scripts/<station>/jobs.py --home <home of the bot> scan` in the home of the bot in charge, `~/.orca/bots/<name>/`, which it finds by the `id` in `bot.json`. When several boxes have the same station of the same bot, it asks once, and the answer goes to all of them. Each box lists the jobs of its own repository. A job to tell you something about no pull request and no issue, as when the station stopped, is in all of them, whichever repository it names, and goes out once, through a box that is not paused. While all these boxes are paused, it adds `--look`, and then the station writes nothing.

**When a station fails, `status` shows its reason, and none of its jobs start until it answers again.** The other stations go on.

`dark-factory` can also call a station separately for each box, with everything that it has to know. None of the five works like this yet. **When such a station cannot work, `job next` itself tells you the reason and the fix, on an Orca item that needs you.** That covers wrong settings, a stop, a crash, a timeout, and an answer that makes no sense. You hear of it once the failures go on for as long as [an answer counts](#how-often-and-how-long), which, when you set nothing, is 13 minutes for harvest, 7 for aerosmith, and 5 for the others. You hear of the same reason once, also after the server starts again. A new reason comes on the same item once it has lasted as long. When the station works again, the item closes by itself, and a later failure gets a new one. A paused box tells you nothing.

`dark-factory` itself records the jobs of such a station, in `work.json` in the folder of the box. **While that file cannot be read, no job that changes a pull request of the repository of the box starts, whichever station or box it belongs to.** Nobody can tell then which pull requests are at work. `status` shows that as the reason, and the jobs start again once the file can be read.

### How often and how long

The server asks the stations side by side and saves each answer at once, so a slow one holds up no other. It never asks a station of a bot again before the last question has ended, unless the server itself was started again in between. Then the first answer can take as long as the old question still runs. For boxes that share a station of a bot, the shortest `every` and the longest `timeout` that they set count. After a start it asks every station at once. A station whose `timeout` you made longer does not wait for its `every` either: the server asks it within seconds, or once the last question has ended.

**When a station does not answer within its `timeout`, you get an Orca item that needs you, with a longer `timeout` to set.** The bot in charge writes it, because `job next` hands it that message, also when no job may start. You hear of the same `timeout` once. You hear of it again when a new `timeout` is too short too, or when the station was in time for a day in between. A paused box sends no message, and `status` shows the problem in any case. When you set a longer `timeout` before the bot gets the message, you do not hear of the short one.

With a longer `every`, the server also learns later that a job started or ended, so the next job of that station starts later.

An answer counts until the next one must be there: `every`, twice the `timeout`, and 2 minutes after the question. That is 5 minutes for `1m` and `1m`. No job starts from an older answer, but one that waits for room on the PC keeps its place in [the line](#which-job-starts-next).

## Which job starts next

These rules look only at what a station says about a job, never at which station it is:

1. Only one job at a time changes a pull request.
2. In a stack, the jobs that change a pull request go from the bottom up.
3. A job that reads a pull request waits for the jobs that change it or one below it, for at most 6 hours. The same limit holds for a stack.
4. A pull request that waits for you holds up nobody.
5. Of the jobs that are left, the one with the smaller priority number goes first, then the one that has waited longer. The station sets the priority: repair a broken pull request or merge one that you allowed, then verify or ask you about a merge, then sort what is left after a merge, then fix new issues.
6. A job that needs a worker also waits for a free place at its station and for room on the PC.

There is one line for the room on the PC, for all boxes and for the workers that you start by hand with [`machine_gate.py`](../../orca/README.md). The limits are the same as there, and so is what counts as free memory on Linux and on macOS. The memory of a new worker shows only after a while, so each job that was just handed out counts as 3 GB. While a bot has not started a job that it got, `dark-factory` keeps no place in the line for the jobs that are left, because that place would hold up the worker of that job. They line up again once the station shows that the worker started. A station that has only passed the job on to its agent says `running` with a reason, and `running` without one from the start of the worker.

**A job goes out once.** `job next` notes the job before it hands it over, and it does not offer it again until the station shows that the job ended. If the command dies before the bot gets the job, the next call offers the job again. If the bot does not start a job within 15 minutes, it goes back in the line. That takes as much longer as [an answer of the station counts](#how-often-and-how-long), so 20 minutes for `1m` and `1m`, because only a later answer can show that the job did not start. Until a bot has started the last jobs of a station, it gets no more of that station.

`~/.dark-factory/factories/<name>/log.jsonl` has a line for each job that went out, with the reason, and for each that a station refused or that went back in the line.

## Hold a pull request while you work on it

Before you or a worker of yours pushes to a pull request, take a hold, so that no bot gets a job that changes it in the meantime:

```bash
dark-factory hold OWNER/my-app 41 --for 2h
```

The time is a whole number and `s`, `m`, or `h`, from `1s` to `24h`. When you are done, end the hold:

```bash
dark-factory release OWNER/my-app 41
```

- **Only jobs that change this pull request wait.** Jobs that only read it, such as a verification, and the jobs of other pull requests go on, also of those stacked on it. The hold counts in every box of the repository.
- **A job that is already out goes on.** `hold` then names it and exits with 3. The hold counts all the same. Wait until that job ends, and run `hold` again before you start.
- A hold ends by itself when its time is over. To get more time, run `hold` again. The new time counts from then.
- `status` shows each pull request on hold and until when. You are not asked about it as [one that no station goes on with](#what-no-station-goes-on-with). That hour starts anew after the hold.

A hold stops only what `dark-factory` hands out. While the box is paused and the [crazy-diamond](../../orca/automations/crazy-diamond/README.md) Automation runs by itself, take the hold of crazy-diamond instead.

## What no station goes on with

A pull request or an issue can stay open without any station working on it, as when its CI was cancelled. **When that lasts for an hour, `dark-factory` asks you once, on an Orca item that says what is stuck, what it knows of the reason, and what you can choose.** It asks through the bot of the first station of the box. No agent reads your answer: `job next` itself does what you chose.

| It is stuck | What you can choose |
|---|---|
| An open pull request that is no draft and not from a fork, whose CI does not run, and that no station has a job for. Also one whose CI was cancelled, when its jobs only wait for that | Run the CI again, when a run failed or was cancelled. Close it. Leave it |
| An open issue that a station says it gave up, such as one that [aerosmith](../../orca/automations/aerosmith/README.md) stopped, or that a merged pull request fixed only in part | Have that station try again. Close it. Leave it |

You are not asked about a pull request that waits for its turn, is at work, is [on hold](#hold-a-pull-request-while-you-work-on-it), or waits for your answer to a station, or that you already answered a station about. You are not asked about an issue that no station gave up, such as a feature or an investigation.

**Only an answer with the exact words of a choice counts, and your newest words count.** A button writes these words. Within a few minutes, right before `job next` acts, it reads your answer, GitHub, and the last answers of the stations again. It does nothing and closes the item when the state is another one by then: a new commit, another result of the CI, a reopening, or a station that took it up. When GitHub refuses, it asks again on the same item and says why.

**While a station of the box has stopped or cannot be read, your answer waits.** The item then says once which stations it waits for, and the answer is done once every station answers again. Leaving it, or closing the item, needs no station and works at any time.

It does not ask twice about the same state, also after you chose to leave it or closed the item. It asks again after a new commit, a new CI run that fails or is cancelled, a reopening, or when the station gives the issue up again. When it closed the item without doing anything and the same state is back, it asks after another hour.

The server looks every 5 minutes. The hour counts only while every station of the box has answered in time and none has to tell its bot about a stop, also one that names another repository, because nobody can say otherwise what has no station. A paused box asks nothing and does nothing.

A station names what it gave up in `stuck` of its `scan`, with a `version` that changes when it gives the same thing up again, and takes it up again with `jobs.py retry <id>`. One without these two gives nothing up.

## CI that stays red on the default branch

CI on the default branch can fail without an open issue that says so, as when the job that opens it failed, or somebody closed it without a fix. **When that lasts for an hour, `dark-factory` asks you once, on an Orca item for each workflow.** It asks and acts [in the same way as above](#what-no-station-goes-on-with): through the same bot, only on the exact words of a choice, and after it looked at GitHub again. It needs no station for this, so one that has stopped holds up neither the question nor your answer.

| You can choose | When it is offered | What `job next` does |
|---|---|---|
| Run the CI again | The run is less than 30 days old, and its workflow could start | Starts the newest failed run again |
| Open an issue | The repository has issues | Opens one as the user of `gh`, assigned to them, with the failed jobs and a link to the run. An aerosmith that [takes the issues](../../orca/automations/aerosmith/README.md#take-issues-from-github) of `@me` starts to fix it |
| Leave it | Always | Nothing |

**A workflow is red when a job failed on the default branch and has passed in no later run.** Runs of pull requests and of other branches do not count, and neither do skipped or cancelled ones. A run that passed ends every failure before it. A job that never got a runner did not fail, and it does not show that an earlier failure is fixed either, so `dark-factory` then looks at the run before. A job that was cancelled did not fail either when another job of the same run failed, because fail-fast cancels the others then. `dark-factory` looks at the newest 30 runs that failed, and a failure behind 30 runs that only lacked runners is not asked about. While a run after the failure is not over, you are not asked and your answer waits, but the hour goes on.

You are not asked when an open issue already tells of it. It has to have changed since CI began to fail, and to be one of these:

- An issue by a bot account that links a failed run of the same workflow on the default branch, also one from before CI last passed.
- An issue by a bot account that links no run at all. Nothing shows that it is about something else, so an issue that a bot changes all the time, such as a dashboard, stops these questions.
- An issue by somebody who may write to the repository, or by `dark-factory`, that links a failed run since CI last passed.

Everything until the next run that passes is the same failure, also when more commits fail. When you leave it, you are asked again only after CI passed and failed anew. When you chose to run it again or to open an issue, and it is red without an issue an hour later, you are asked again. When CI passes or an issue is there, the item closes by itself.

`dark-factory` knows nothing about the names of workflows or the titles of issues, and the workflows need to know nothing about it.

## Switch a box over

1. Look at `status` for a while. The box is paused, so its order is only what it would do.
2. Turn off the Automations of the stations, so that no job starts twice.
3. Give each bot of the box one Automation that asks for work: its precheck is `~/.dark-factory/bin/dark-factory job next --bot <ID> --peek`, and its agent runs the same command without `--peek` and does what it prints.
4. Run `dark-factory resume <name>`.
5. Run `dark-factory doctor`. It finds an Automation that is missing or still on.

To go back, run `pause <name>`, wait as long as the longest `timeout` of its stations, which is 5 minutes when you set none, and then turn the Automations of the stations on again. A look at the stations that began before the pause can still write their records until it ends.

## What is on the PC

| Path | Who writes it |
|---|---|
| `~/.dark-factory/versions/<version>/` | `install.sh` and `update`: everything that belongs to the installed version. It deletes the one before |
| `~/.dark-factory/current` | `install.sh` and `update`: a link to the folder of the installed version |
| `~/.dark-factory/bin/dark-factory` | `install.sh` and `update`: a link to the command in that version |
| `~/.local/bin/dark-factory` | `install.sh` and `update`: a link to the one above |
| `~/.dark-factory/config.yaml`, `~/.dark-factory/factories/<name>/config.yaml` | You. `factory add` writes the first version |
| `~/.dark-factory/state.json` | The server, after each answer: its version, when it last ran, the last right settings of each box with their sources, and whether it could read the repository |
| `~/.dark-factory/factories/<name>/jobs.json` | The server, each time a station answers or fails to: what it said. `job next`: that the bot was told of a late station |
| `~/.dark-factory/factories/<name>/stuck.json` | The server: what [no station goes on with](#what-no-station-goes-on-with), for how long, and which items you answered |
| `~/.dark-factory/factories/<name>/main_ci.json` | The server: the same for [CI that stays red](#ci-that-stays-red-on-the-default-branch) |
| `~/.dark-factory/factories/<name>/outside/github.json` | The server, as often as the [source](#the-sources) says: every open pull request and issue of the repository, and those that closed within 14 days. No station uses it yet |
| `~/.dark-factory/factories/<name>/outside/github_failed.json` | The server, when it could not read those: why. `github.json` then stays as it was, and `status` shows the reason. It is gone after the next read that works |
| `~/.dark-factory/factories/<name>/outside/tickets.json` | The server, for a box with [tickets in Notion](#tickets-in-notion): every row of the database or view, with the text of its page. Delete `tickets` from the settings, and the server deletes the file |
| `~/.dark-factory/factories/<name>/outside/tickets_failed.json` | The server, when it could not read those: why, as with `github_failed.json` |
| `~/.dark-factory/factories/<name>/questions.json` | `job next`: what it asked you about these two, and on which item |
| `~/.dark-factory/factories/<name>/outages.json` | `job next`: which reasons it told you why [a station cannot work](#the-jobs-of-a-box) |
| `~/.dark-factory/factories/<name>/resumed` | `resume`. `pause` deletes it, and without it the box is paused |
| `~/.dark-factory/factories/<name>/log.jsonl` | `job next` and the server: the jobs that went out, and why |
| `~/.dark-factory/handed.json` | `job next` and the server: the jobs that went out and do not show at their station yet |
| `~/.dark-factory/holds.json` | `hold` and `release`: the pull requests on hold, and until when |
| `/tmp/dark-factory-gate-<user ID>/worker-turn` | The line for workers, which `machine_gate.py` uses too |
| `~/.dark-factory/server.json`, `gave-up.json`, and the lock files | The server: which one runs, and why `serve --supervise` gave up |
| `~/.config/systemd/user/dark-factory.service`, or `~/Library/LaunchAgents/dark-factory.plist` on macOS | You, when you want it |

- The server keeps in memory only when it asked which station, and asks them all after a start, so you can stop it at any time.
- It opens no port. The server only reads: from GitHub through `gh`, from Notion through `codex`, and from Orca. `job next` closes a pull request or an issue, opens an issue, or runs CI again, only when you [chose](#what-no-station-goes-on-with) [that](#ci-that-stays-red-on-the-default-branch). In the homes of the bots, only the `jobs.py` of the stations writes.

To remove it all, stop the server. If you registered it with systemd, run `systemctl --user disable --now dark-factory` and delete `~/.config/systemd/user/dark-factory.service`. If you registered it with launchd, run `launchctl bootout "gui/$(id -u)/dark-factory"` and delete `~/Library/LaunchAgents/dark-factory.plist` and `~/Library/Logs/dark-factory.log`. Then delete `~/.local/bin/dark-factory` and `~/.dark-factory`. That deletes the settings of every box.

## Development

The code is in [Blood](https://github.com/anomalyco/blood), in one package for each of these folders:

| Package | What it does | What it may use |
|---|---|---|
| `src/core/` | Decides. It touches no file, command, or clock, and names no station | Nothing but Blood's `yaml` |
| `src/outside/` | Talks to files, the homes of the bots, `gh`, `orca`, and the Python part that reads Notion. It names no station | `core` |
| `src/stations/<name>/` | Says how one station differs from the others, such as how long it may take to answer | `core` |
| `src/commands/` | Has the commands, and the only list of all stations, `stations.blood` | All of them |

`blood check` fails when a package uses one that its `package.blood` does not list. `src/commands/tests/packages_tests.blood` fails when a `package.blood` lists more than this table allows, when `core` or a station gets a file, a command, or a clock from its caller, and when `core` or `outside` names a station.

Put a test in the `tests/` folder of its package, such as `src/core/tests/`. Blood does not read a `.blood` file outside these packages, and says nothing of it, so `test-dark-factory.sh` fails when there is one. It needs no Blood for that.

You need the version of Blood that [`workspace.blood`](./workspace.blood) names, in `~/.blood/toolchains/v<version>/`, and Clang 16 or newer (on Linux arm64, Clang 18 or newer; on macOS arm64, Apple Clang 17 or newer, which the Command Line Tools of Xcode 16.3 or newer have). The first build downloads Blood's `yaml` package from GitHub, in the version that `package.lock` fixes.

```bash
./apps/dark-factory/setup.sh                     # builds this clone and installs it as a version of its own
./apps/dark-factory/tests/test-install.sh        # install.sh, with a stand-in for the program
./apps/dark-factory/tests/test-server.sh         # serve, serve --supervise, and update
./apps/dark-factory/tests/test-dark-factory.sh   # the boxes, the stations, and the jobs
./apps/dark-factory/tests/test-stuck.sh          # finds what is stuck and CI that stays red, asks, and does what the owner answers
./apps/dark-factory/tests/test-status.sh         # status and status --json, with installed stations and bot links
./apps/dark-factory/tests/test-doctor.sh         # doctor, with one thing after the other wrong
./apps/dark-factory/tests/test-wrapper.sh        # wrapper check, init, and sync against isolated homes
./apps/dark-factory/tests/test-github-read.sh    # what the server reads of GitHub for the stations. Takes three minutes
./apps/dark-factory/tests/test-notion-read.sh    # what the server reads of Notion for the stations. Takes five minutes
```

`setup.sh` is only for this. It puts the command in the same place as `install.sh` does, with a version such as `0.0.1-dev+1a2b3c4` that names the commit. `dark-factory update` changes back to the newest release.

The tests use a temporary home and stand-ins for `gh`, `orca`, `codex`, and the stations. `test-stuck.sh`, `test-github-read.sh`, and `test-notion-read.sh` also need `jq`. Without Blood, as in the tests of every pull request, they check what they can, say `SKIPPED`, and pass. [`release-dark-factory.yml`](../../.github/workflows/release-dark-factory.yml) runs them with Blood when a pull request changes this folder.

`DARK_FACTORY_HOME` names another folder than `~/.dark-factory`. Set it to try a change on a PC where the real server runs. `install.sh` then makes no link in `~/.local/bin`. `DARK_FACTORY_RELEASES` names another place than GitHub Releases for `install.sh` and `update`, such as `file:///tmp/releases`. It needs the same folders, `latest/download/` and `download/v<version>/`.

### Release a version

The file [`VERSION`](./VERSION) is the only place that says the version. For now only its last number goes up, by one for each release.

To release what is in `main`, merge a pull request that raises `VERSION`. The workflow then builds it for Linux and for macOS with [`build.sh`](./build.sh) and makes the tag and the release, such as `v0.0.2`, with a list of the pull requests since the one before. Other changes release nothing. A pull request that lowers the version fails in CI, and a version that is released already is never replaced: the workflow fails.

Both builds must finish before `Publish dark-factory` runs, so if either one fails or is cancelled, neither OS is released. Including waiting for a runner and publishing, a run can take more than 30 minutes (in one measured run, Ubuntu took 21 minutes 07 seconds, and macOS waited 5 minutes 02 seconds and ran for 27 minutes 41 seconds, for 32 minutes 43 seconds before publishing).

### Release a version when a macOS runner is unavailable

When GitHub has no free `macos-15` runner, `Build dark-factory (macos-15)` can be cancelled before it starts (for example, after waiting about 15 minutes). `Publish dark-factory` is then skipped, so the Linux build is not released either.

Do not raise `VERSION`. Take the number `<number>` from the run's address, `.../actions/runs/<number>`, and check that the cancelled job never got a runner (`runner_id` is `0` or `null`):

```bash
gh api repos/kousaku-maron/dark-factory/actions/runs/<number>/jobs --jq '.jobs[] | {name, conclusion, runner_id}'
```

Then rerun the failed jobs of the same run once a runner is available (or click **Re-run failed jobs** on the run's page on GitHub):

```bash
gh run rerun <number> --repo kousaku-maron/dark-factory --failed
```

If both builds pass on the rerun and `Publish dark-factory` then fails with 403 or 404, follow [the 403 or 404 steps](#release-a-version-when-the-workflow-fails-with-403-or-404) using that run.

### Release a version when the workflow fails with 403 or 404

The workflow can take more than 30 minutes after the merge, including waiting for a runner and publishing. When another pull request changes `.github/workflows/` on `main` in that time, the job `Publish dark-factory` can fail with 403 or 404. GitHub lets a token release a commit whose workflow files differ from those on `main` only when the token may change workflows, and the token of a workflow never may. "Create a release" in GitHub's REST API documentation says so. While the files differ, a new try of the job fails too.

Do not raise `VERSION`. Release the files that the failed run built and tested, with your own login of `gh`. GitHub keeps them for 90 days.

1. Check in the failed run that both jobs `Build dark-factory (...)` passed. Take the number of the run from its address, `.../actions/runs/<number>`.
2. Let your `gh` change workflows:

   ```bash
   gh auth refresh -h github.com -s workflow
   ```

3. In a clone of this repository, put the number in the first line and run this. It releases from the commit that the failed run built:

   ```bash
   run=<number>
   repo=kousaku-maron/dark-factory
   work="$(mktemp -d)"
   git fetch --tags origin main
   git worktree add --detach "$work/source" "$(gh run view "$run" --repo "$repo" --json headSha --jq .headSha)"
   gh run download "$run" --repo "$repo" --name dark-factory-ubuntu-24.04 --dir "$work/release"
   gh run download "$run" --repo "$repo" --name dark-factory-macos-15 --dir "$work/release"
   GH_REPO="$repo" RUNNER_TEMP="$work" "$work/source/.github/scripts/release-dark-factory.sh" publish "$work/release"
   git worktree remove "$work/source"
   ```
