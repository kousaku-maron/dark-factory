# dark-factory

> **English (`README.md`)** | [日本語 (`README.ja.md`)](./README.ja.md)

`dark-factory` runs the work of aerosmith, moody-blues, crazy-diamond, harvest, and sticky-fingers from one place, with one box for each repository. The command calls such a box a factory. These five are its stations. Each one says which jobs it has, and `dark-factory` decides [which job starts next](#which-job-starts-next) and hands it to the bot in charge.

**A new box is paused.** It then only shows which jobs there are and in which order it would start them. The [Automations](../../orca/README.md) run as before until you [switch over](#switch-a-box-over). [sticky-fingers](../../orca/automations/sticky-fingers/README.md) has none of its own, so it works only in a box that is not paused.

## Set it up

You need:

- Linux or WSL2 with systemd. On WSL2, `/etc/wsl.conf` needs `systemd=true` under `[boot]`. macOS does not work yet.
- [`gh`](https://cli.github.com/), logged in with `gh auth login`. A login that exists only as `GH_TOKEN` in your shell does not reach the server.
- The version of [Blood](https://github.com/anomalyco/blood) that [`package.blood`](./package.blood) names, in `~/.blood/toolchains/v<version>/`, and Clang 16 or newer.

1. From a clone of this repository, build the command and start the server:

   ```bash
   ./apps/dark-factory/setup.sh
   ```

   The first build downloads Blood's `yaml` package from GitHub, in the version that `package.lock` fixes.

2. Register a repository, and name the bot that is in charge of it. The ID is `bot:` and then the `id` in `~/.orca/bots/<name>/bot.json`:

   ```bash
   ~/.dark-factory/bin/dark-factory factory add OWNER/my-app --bot bot:abc
   ```

3. After a minute, look at it:

   ```bash
   ~/.dark-factory/bin/dark-factory status
   ```

This is what a box looks like after somebody added a station and misspelled it. The path is shortened here:

```text
Server: last ran at 2026-12-31 19:37:32, 3 s ago

my-app
  repository     OWNER/my-app (can be read)
  aerosmith      bot:abc
  moody-blues    bot:other
  crazy-diamond  bot:abc
  jobs, read 3 s ago: none

Problems:
- ~/.dark-factory/factories/my-app/config.yaml:7:3: there is no station "harvset". Write below `stations:`, indented, one or more of aerosmith, moody-blues, crazy-diamond, harvest, sticky-fingers, each with a colon.
  Fix: write it right and save the file. Until then the server goes on with the last right config.
```

Run `setup.sh` again after you pull a change, or whenever something is missing. It puts everything back in place and restarts the server. You do not need to pause a factory first: it stays as it was, and the jobs that a bot has already taken go on. Afterwards, check that the new server runs. When `setup.sh` ends without an error, note the time to the second, as `date` shows it. Wait two minutes, then look at `status`: the time the server last ran must be later than the time you noted. If it is not, the new server does not run, and `journalctl --user -u dark-factory` shows why.

## Commands

| Command | What it does |
|---|---|
| `factory add <OWNER/REPO> --bot <ID>` | Creates the box, named after the repository, with all five stations. It never overwrites a box |
| `factory remove <name>` | Deletes the folder of the box, with its settings |
| `status [name]` | Shows when the server last ran, the bots in charge of each box, whether the server could read the repository, the jobs of each box, and each problem with its fix |
| `resume <name>` | Lets the box hand out jobs |
| `pause <name>` | Stops that. Jobs that a bot already has go on |
| `job next --bot <ID>` | For the bot, not for you: hands it the jobs of its boxes that may start now, each one once, and prints which skills it has to run. It also tells the bot once when a station [took too long](#how-often-and-how-long). It also asks you about [what is stuck](#what-no-station-goes-on-with) and about [CI that stays red](#ci-that-stays-red-on-the-default-branch), and does what you answer. With `--peek` it only looks and changes nothing |
| `setup` | Installs the running program, registers the service, and starts it. `setup.sh` builds the program and then calls this |
| `serve` | The server. systemd runs it, not you |

The exit code is 0 when the command did it, 1 when it could not, and 2 when you called it in a wrong way. `job next` also exits with 1 when the bot has nothing to do now, so `job next --peek` works as the precheck of an Automation.

## The settings of a box

`factory add` writes `~/.dark-factory/factories/<name>/config.yaml`, and you edit it:

```yaml
repository: OWNER/my-app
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
| `bot` | The bot in charge of every station that names no other |
| `stations` | The stations of the box: `aerosmith`, `moody-blues`, `crazy-diamond`, `harvest`, `sticky-fingers`. A station you leave out does not run |
| `bot` under a station | Another bot that is in charge of it |
| `every` under a station | How often the server asks it for its jobs. `1m` when you write none |
| `timeout` under a station | How long the server waits for its answer. When you write none, `5m` for harvest, `2m` for aerosmith, and `1m` for the others |

`every` and `timeout` take a whole number and `s`, `m`, or `h`, from `1s` to `24h`. There are no other items yet, and one that the server does not know counts as a mistake.

The server reads the file again every minute. **When the file has a mistake, the server goes on with the last right settings**, also after a restart, and `status` shows the file, the line, and what to write. A box that never had right settings does not run.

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

### How often and how long

The server asks the stations side by side and saves each answer at once, so a slow one holds up no other. It never asks a station of a bot again before the last question has ended. For boxes that share a station of a bot, the shortest `every` and the longest `timeout` that they set count. After a start it asks every station at once. A station whose `timeout` you made longer does not wait for its `every` either: the server asks it within seconds, or once the last question has ended.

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

There is one line for the room on the PC, for all boxes and for the workers that you start by hand with [`machine_gate.py`](../../orca/README.md). The limits are the same as there. The memory of a new worker shows only after a while, so each job that was just handed out counts as 3 GB. While a bot has not started a job that it got, `dark-factory` keeps no place in the line for the jobs that are left, because that place would hold up the worker of that job. They line up again once the station shows that the worker started. A station that has only passed the job on to its agent says `running` with a reason, and `running` without one from the start of the worker.

**A job goes out once.** `job next` notes the job before it hands it over, and it does not offer it again until the station shows that the job ended. If the command dies before the bot gets the job, the next call offers the job again. If the bot does not start a job within 15 minutes, it goes back in the line. That takes as much longer as [an answer of the station counts](#how-often-and-how-long), so 20 minutes for `1m` and `1m`, because only a later answer can show that the job did not start. Until a bot has started the last jobs of a station, it gets no more of that station.

`~/.dark-factory/factories/<name>/log.jsonl` has a line for each job that went out, with the reason, and for each that a station refused or that went back in the line.

## What no station goes on with

A pull request or an issue can stay open without any station working on it, as when its CI was cancelled. **When that lasts for an hour, `dark-factory` asks you once, on an Orca item that says what is stuck, what it knows of the reason, and what you can choose.** It asks through the bot of the first station of the box. No agent reads your answer: `job next` itself does what you chose.

| It is stuck | What you can choose |
|---|---|
| An open pull request that is no draft and not from a fork, whose CI does not run, and that no station has a job for. Also one whose CI was cancelled, when its jobs only wait for that | Run the CI again, when a run failed or was cancelled. Close it. Leave it |
| An open issue that a station says it gave up, such as one that [aerosmith](../../orca/automations/aerosmith/README.md) stopped, or that a merged pull request fixed only in part | Have that station try again. Close it. Leave it |

You are not asked about a pull request that waits for its turn, is at work, or waits for your answer to a station, or that you already answered a station about. You are not asked about an issue that no station gave up, such as a feature or an investigation.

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

**A workflow is red when a job failed on the default branch and has passed in no later run.** Runs of pull requests and of other branches do not count, and neither do skipped or cancelled ones. A run that passed ends every failure before it. A job that never got a runner did not fail, and it does not show that an earlier failure is fixed either, so `dark-factory` then looks at the run before. It looks at the newest 30 runs that failed, and a failure behind 30 runs that only lacked runners is not asked about. While a run after the failure is not over, you are not asked and your answer waits, but the hour goes on.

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
4. Run `~/.dark-factory/bin/dark-factory resume <name>`.

To go back, run `pause <name>`, wait as long as the longest `timeout` of its stations, which is 5 minutes when you set none, and then turn the Automations of the stations on again. A look at the stations that began before the pause can still write their records until it ends.

## What is on the PC

| Path | Who writes it |
|---|---|
| `~/.dark-factory/bin/dark-factory` | `setup` |
| `~/.dark-factory/factories/<name>/config.yaml` | You |
| `~/.dark-factory/state.json` | The server, after each answer: when it last ran, the last right settings of each box, and whether it could read the repository |
| `~/.dark-factory/factories/<name>/jobs.json` | The server, each time a station answers or fails to: what it said. `job next`: that the bot was told of a late station |
| `~/.dark-factory/factories/<name>/stuck.json` | The server: what [no station goes on with](#what-no-station-goes-on-with), for how long, and which items you answered |
| `~/.dark-factory/factories/<name>/main_ci.json` | The server: the same for [CI that stays red](#ci-that-stays-red-on-the-default-branch) |
| `~/.dark-factory/factories/<name>/questions.json` | `job next`: what it asked you about these two, and on which item |
| `~/.dark-factory/factories/<name>/resumed` | `resume`. `pause` deletes it, and without it the box is paused |
| `~/.dark-factory/factories/<name>/log.jsonl` | `job next` and the server: the jobs that went out, and why |
| `~/.dark-factory/handed.json` | `job next` and the server: the jobs that went out and do not show at their station yet |
| `/tmp/dark-factory-gate-<user ID>/worker-turn` | The line for workers, which `machine_gate.py` uses too |
| `~/.config/systemd/user/dark-factory.service` | `setup` |

- The server keeps in memory only when it asked which station, and asks them all after a start, so you can stop it at any time. systemd starts it again when it dies.
- It opens no port. The server only reads from GitHub, through `gh`, and from Orca. `job next` closes a pull request or an issue, opens an issue, or runs CI again, only when you [chose](#what-no-station-goes-on-with) [that](#ci-that-stays-red-on-the-default-branch). In the homes of the bots, only the `jobs.py` of the stations writes.
- The server finds `python3`, `gh`, `git`, and `orca` on the `PATH` that you had when you ran `setup`.
- `setup` turns on [lingering](https://www.freedesktop.org/software/systemd/man/latest/loginctl.html) for your user, so that the server starts with the PC and not when you log in. On WSL2, it starts with the Linux distribution, which Windows starts only when something uses it.
- The log is in `journalctl --user -u dark-factory`.

To remove it all, run `systemctl --user disable --now dark-factory`, then delete `~/.config/systemd/user/dark-factory.service` and `~/.dark-factory`. That deletes the settings of every box.

## Development

The code is in [Blood](https://github.com/anomalyco/blood): `src/core/` decides and touches no file, command, or clock, `src/outside/` talks to files, the homes of the bots, `gh`, `orca`, and systemd, and `src/commands/` has the commands.

```bash
./apps/dark-factory/tests/test-dark-factory.sh
./apps/dark-factory/tests/test-stuck.sh   # finds what is stuck and CI that stays red, asks, and does what the owner answers
```

The tests use a temporary home and stand-ins for `gh`, `orca`, systemd, and the stations. `test-stuck.sh` also needs `jq`. Without Blood, as in CI, they check what they can, say `SKIPPED`, and pass.

`DARK_FACTORY_HOME` names another folder than `~/.dark-factory`, and `DARK_FACTORY_SERVICE` another service than `dark-factory`. Set both to try a change on a PC where the real server runs. `setup` then registers a second service, so remove it afterwards.
