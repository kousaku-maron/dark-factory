# dark-factory

> **English (`README.md`)** | [日本語 (`README.ja.md`)](./README.ja.md)

`dark-factory` is a command that will run the work of aerosmith, moody-blues, crazy-diamond, and harvest from one place, with one box for each repository. The command calls such a box a factory.

**So far it only looks, and starts no work.** You can register a box, a server checks each box once a minute, and `status` shows how it goes and [which jobs its four stations have](#the-jobs-of-a-box). The four [Automations](../../orca/README.md) do not read a box yet, and run as before.

## Install it

You need:

- Linux or WSL2 on x86-64, with glibc 2.34 or newer, such as Ubuntu 22.04 or Debian 12. macOS does not work yet.
- [`gh`](https://cli.github.com/), logged in with `gh auth login`.

1. Install the command:

   ```bash
   curl -fsSL https://github.com/kousaku-maron/dark-factory/releases/latest/download/install.sh | sh
   ```

   This puts the command into `~/.dark-factory/` and does nothing else. It starts no server and registers nothing. You can run it again at any time.

2. Register a repository, and name the bot that is in charge of it. The ID is `bot:` and then the `id` in `~/.orca/bots/<name>/bot.json`:

   ```bash
   ~/.dark-factory/bin/dark-factory factory add OWNER/my-app --bot bot:abc
   ```

3. Start the server. It runs in this terminal until you press Ctrl+C:

   ```bash
   ~/.dark-factory/bin/dark-factory serve
   ```

4. In another terminal, look at it:

   ```bash
   ~/.dark-factory/bin/dark-factory status
   ```

To let the server start with the PC, [register it with systemd](#start-the-server-with-the-pc).

This is what a box looks like after somebody added a station and misspelled it. The path is shortened here:

```text
Server: version 12, last ran at 2026-12-31 19:37:32, 3 s ago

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

## Update it

```bash
~/.dark-factory/bin/dark-factory update
```

This takes the newest version from [GitHub Releases](https://github.com/kousaku-maron/dark-factory/releases). Your boxes and their settings stay. A server under `serve --supervise` changes to the new version by itself. One that you started by hand goes on with the old version, and `update` tells you to start it again.

**When something goes wrong, the old version stays in place and goes on**, and `update` says why: the download failed, the checksum is wrong, the new version does not run on this PC, or it cannot read the settings of a box.

## Start the server with the PC

`serve --supervise` is for a service manager. It starts the server again when it dies, and waits longer each time when it dies again soon. After 6 times within 15 minutes it gives up and ends, and `status` says why.

With systemd:

1. On WSL2, write `systemd=true` under `[boot]` in `/etc/wsl.conf`, and run `wsl --shutdown` in Windows.

2. Write `~/.config/systemd/user/dark-factory.service`. `PATH` has to name the folder of `gh`, which `command -v gh` shows:

   ```ini
   [Unit]
   Description=dark-factory

   [Service]
   ExecStart=%h/.dark-factory/bin/dark-factory serve --supervise
   Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
   Restart=on-failure

   [Install]
   WantedBy=default.target
   ```

3. Start it now and from now on, and let your services start before you log in:

   ```bash
   systemctl --user daemon-reload
   systemctl --user enable --now dark-factory
   loginctl enable-linger
   ```

- A login of `gh` that exists only as `GH_TOKEN` in your shell does not reach this server.
- The log is in `journalctl --user -u dark-factory`.
- After the server gave up, start it with `systemctl --user restart dark-factory`.
- On WSL2 it starts with the Linux distribution, which Windows starts only when something uses it.

## Commands

| Command | What it does |
|---|---|
| `factory add <OWNER/REPO> --bot <ID>` | Creates the box, named after the repository, with all four stations. It never overwrites a box |
| `factory remove <name>` | Deletes the folder of the box, with its settings |
| `status [name]` | Shows the version of the server and when it last ran, the bots in charge of each box, whether the server could read the repository, the jobs of each box, and each problem with its fix |
| `serve` | Runs the server in this terminal. Ctrl+C stops it. It does not start when another one runs already |
| `serve --supervise` | The same for systemd and the like: starts the server again when it dies, and changes to the new version after an update |
| `update` | Replaces the command with the newest version |
| `check` | Says which settings of a box cannot be read. `update` asks the new version this before it replaces the old one |

The exit code is 0 when the command did it, 1 when it could not, and 2 when you called it in a wrong way. `serve` ends with 3 when another server runs already.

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
| `~/.dark-factory/versions/<version>/` | `install.sh` and `update`: everything that belongs to one version. Old ones stay, and you can delete them |
| `~/.dark-factory/current` | `install.sh` and `update`: a link to the version in use |
| `~/.dark-factory/bin/dark-factory` | `install.sh` and `update`: a link to the command in `current` |
| `~/.dark-factory/factories/<name>/config.yaml` | You |
| `~/.dark-factory/state.json` | The server, once a minute: its version, when it ran, the last right settings of each box, and whether it could read the repository |
| `~/.dark-factory/factories/<name>/jobs.json` | The server, once a minute: the jobs of the box, and what it could not read |
| `~/.dark-factory/server.json`, `gave-up.json`, and the lock files | The server: which one runs, and why `serve --supervise` gave up |
| `~/.config/systemd/user/dark-factory.service` | You, when you want it |

- The server keeps nothing in memory from one minute to the next, so you can stop it at any time.
- It opens no port. It only reads from GitHub, through `gh`, and it only reads the homes of the bots.

To remove it all, stop the server. If you registered it, run `systemctl --user disable --now dark-factory` and delete `~/.config/systemd/user/dark-factory.service`. Then delete `~/.dark-factory`. That deletes the settings of every box.

## Development

The code is in [Blood](https://github.com/anomalyco/blood): `src/core/` decides and touches no file, command, or clock, `src/outside/` talks to files, the homes of the bots, and `gh`, and `src/commands/` has the commands.

To develop it, you need the version of Blood that [`package.blood`](./package.blood) names, in `~/.blood/toolchains/v<version>/`, and Clang 16 or newer.

```bash
./apps/dark-factory/tests/test-install.sh        # install.sh, with a stand-in for the program
./apps/dark-factory/tests/test-dark-factory.sh   # the program
./apps/dark-factory/setup.sh                     # builds this clone and installs it as version "dev"
```

The tests use a temporary home and a stand-in for `gh`. Without Blood, as in the tests of every pull request, they check what they can, say `SKIPPED`, and pass. [`release-dark-factory.yml`](../../.github/workflows/release-dark-factory.yml) runs them with Blood when a pull request changes this folder. When the change reaches `main`, it builds the archive with [`build.sh`](./build.sh) and puts it on GitHub Releases. The number of the run is the version.

`DARK_FACTORY_HOME` names another folder than `~/.dark-factory`. Set it to try a change on a PC where the real server runs. `DARK_FACTORY_RELEASE` names another place than GitHub Releases for `install.sh` and `update`, such as `file:///tmp/release`.
