# dark-factory

> **English (`README.md`)** | [日本語 (`README.ja.md`)](./README.ja.md)

`dark-factory` is a command that will run the work of aerosmith, moody-blues, crazy-diamond, and harvest from one place, with one box for each repository. The command calls such a box a factory.

**So far it only looks, and starts no work.** You can register a box, a server starts with the PC and checks each box once a minute, and `status` shows how it goes and [which jobs its four stations have](#the-jobs-of-a-box). The four [Automations](../../orca/README.md) do not read a box yet, and run as before.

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
- ~/.dark-factory/factories/my-app/config.yaml:7:3: there is no station "harvset". Write below `stations:`, indented, one or more of aerosmith, moody-blues, crazy-diamond, harvest, each with a colon.
  Fix: write it right and save the file. Until then the server goes on with the last right config.
```

Run `setup.sh` again after you pull a change, or whenever something is missing. It puts everything back in place and restarts the server.

## Commands

| Command | What it does |
|---|---|
| `factory add <OWNER/REPO> --bot <ID>` | Creates the box, named after the repository, with all four stations. It never overwrites a box |
| `factory remove <name>` | Deletes the folder of the box, with its settings |
| `status [name]` | Shows when the server last ran, the bots in charge of each box, whether the server could read the repository, the jobs of each box, and each problem with its fix |
| `setup` | Installs the running program, registers the service, and starts it. `setup.sh` builds the program and then calls this |
| `serve` | The server. systemd runs it, not you |

The exit code is 0 when the command did it, 1 when it could not, and 2 when you called it in a wrong way.

## The settings of a box

`factory add` writes `~/.dark-factory/factories/<name>/config.yaml`, and you edit it:

```yaml
repository: OWNER/my-app
bot: "bot:abc"
stations:
  aerosmith:
  moody-blues: {bot: "bot:other"}
  crazy-diamond:
```

| Item | What it is |
|---|---|
| `repository` | The repository on GitHub |
| `bot` | The bot in charge of every station that names no other |
| `stations` | The stations of the box: `aerosmith`, `moody-blues`, `crazy-diamond`, `harvest`. A station you leave out does not run. `bot` under a station puts another bot in charge of it |

There are no other items yet, and one that the server does not know counts as a mistake.

The server reads the file again every minute. **When the file has a mistake, the server goes on with the last right settings**, also after a restart, and `status` shows the file, the line, and what to write. A box that never had right settings does not run.

## The jobs of a box

`status` lists the jobs that the four stations have for the repository of the box now:

```text
my-app
  repository     OWNER/my-app (can be read)
  aerosmith      bot:abc
  moody-blues    bot:other
  crazy-diamond  bot:abc
  harvest        bot:abc
  jobs, read 4 s ago:
    aerosmith      repair  issue #5  running  25 min
    aerosmith      repair  issue #6  waiting  25 min  queued for a worker
    moody-blues    verify  PR #41    running  2 h
    moody-blues    verify  PR #42    waiting  2 h     its checks still run
    crazy-diamond  fix     PR #44    asking   2 h     1 question to you
    crazy-diamond  fix     PR #42    waiting  2 h     queued for a worker
    harvest        settle  issue #9  waiting  -       issue left open
```

| State | What it means |
|---|---|
| `running` | A worker, or the bot itself, is at it. The time is how long |
| `asking` | It waits for your answer, which you give where the bot asked |
| `waiting` | Nobody is at it. The text says what it waits for, as far as the station saves it |

A `-` stands where the station does not save since when. Jobs that ended are not in the list. That includes a repair of aerosmith whose pull request is open, because crazy-diamond and moody-blues go on with that one. The list says nothing about which job comes next.

The server reads this from the files in which the Automations keep their state, in the home of the bot in charge, `~/.orca/bots/<name>/`. It finds the home by the `id` in `bot.json`, asks neither GitHub nor Notion, and writes and locks nothing there.

- **When a file is missing or has a shape that the server does not know, `status` says that the jobs of that station cannot be read, with the path of the file.** The other stations go on. A station whose jobs cannot be read never counts as one without jobs.
- crazy-diamond takes its `outlook.json` away while it works, so this can show up for a minute or two and go away by itself.
- crazy-diamond does not save why a queued pull request may not start yet, for example that it waits for the one below it in a stack. Such a job only says `queued for a worker`.
- harvest has jobs that name only a ticket. When its bot looks after several repositories, nothing says which of them such a job belongs to. `status` then shows only how many there are.

## What is on the PC

| Path | Who writes it |
|---|---|
| `~/.dark-factory/bin/dark-factory` | `setup` |
| `~/.dark-factory/factories/<name>/config.yaml` | You |
| `~/.dark-factory/state.json` | The server, once a minute: when it ran, the last right settings of each box, and whether it could read the repository |
| `~/.dark-factory/factories/<name>/jobs.json` | The server, once a minute: the jobs of the box, and what it could not read |
| `~/.config/systemd/user/dark-factory.service` | `setup` |

- The server keeps nothing in memory from one minute to the next, so you can stop it at any time. systemd starts it again when it dies.
- It opens no port. It only reads from GitHub, through `gh`, and it only reads the homes of the bots.
- `setup` turns on [lingering](https://www.freedesktop.org/software/systemd/man/latest/loginctl.html) for your user, so that the server starts with the PC and not when you log in. On WSL2, it starts with the Linux distribution, which Windows starts only when something uses it.
- The log is in `journalctl --user -u dark-factory`.

To remove it all, run `systemctl --user disable --now dark-factory`, then delete `~/.config/systemd/user/dark-factory.service` and `~/.dark-factory`. That deletes the settings of every box.

## Development

The code is in [Blood](https://github.com/anomalyco/blood): `src/core/` decides and touches no file, command, or clock, `src/outside/` talks to files, the homes of the bots, `gh`, and systemd, and `src/commands/` has the commands.

```bash
./apps/dark-factory/tests/test-dark-factory.sh
```

The tests use a temporary home and stand-ins for `gh` and systemd. Without Blood, as in CI, they check what they can, say `SKIPPED`, and pass.

`DARK_FACTORY_HOME` names another folder than `~/.dark-factory`, and `DARK_FACTORY_SERVICE` another service than `dark-factory`. Set both to try a change on a PC where the real server runs. `setup` then registers a second service, so remove it afterwards.
