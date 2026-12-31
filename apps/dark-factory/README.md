# dark-factory

> **English (`README.md`)** | [日本語 (`README.ja.md`)](./README.ja.md)

`dark-factory` is a command that will run the work of aerosmith, moody-blues, crazy-diamond, and harvest from one place, with one box for each repository. The command calls such a box a factory.

**This is the first part, and it starts no work.** You can register a box, a server starts with the PC and checks each box once a minute, and `status` shows how it goes. The four [Automations](../../orca/README.md) do not read a box yet, and run as before.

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

2. Register a repository, and name the bot that is in charge of it:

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
| `status [name]` | Shows when the server last ran, the bots in charge of each box, whether the server could read the repository, and each problem with its fix |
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

## What is on the PC

| Path | Who writes it |
|---|---|
| `~/.dark-factory/bin/dark-factory` | `setup` |
| `~/.dark-factory/factories/<name>/config.yaml` | You |
| `~/.dark-factory/state.json` | The server, once a minute: when it ran, the last right settings of each box, and whether it could read the repository |
| `~/.config/systemd/user/dark-factory.service` | `setup` |

- The server keeps nothing in memory from one minute to the next, so you can stop it at any time. systemd starts it again when it dies.
- It opens no port. It only reads from GitHub, through `gh`.
- `setup` turns on [lingering](https://www.freedesktop.org/software/systemd/man/latest/loginctl.html) for your user, so that the server starts with the PC and not when you log in. On WSL2, it starts with the Linux distribution, which Windows starts only when something uses it.
- The log is in `journalctl --user -u dark-factory`.

To remove it all, run `systemctl --user disable --now dark-factory`, then delete `~/.config/systemd/user/dark-factory.service` and `~/.dark-factory`. That deletes the settings of every box.

## Development

The code is in [Blood](https://github.com/anomalyco/blood): `src/core/` decides and touches no file, command, or clock, `src/outside/` talks to files, `gh`, and systemd, and `src/commands/` has the commands.

```bash
./apps/dark-factory/tests/test-dark-factory.sh
```

The tests use a temporary home and stand-ins for `gh` and systemd. Without Blood, as in CI, they check what they can, say `SKIPPED`, and pass.

`DARK_FACTORY_HOME` names another folder than `~/.dark-factory`, and `DARK_FACTORY_SERVICE` another service than `dark-factory`. Set both to try a change on a PC where the real server runs. `setup` then registers a second service, so remove it afterwards.
