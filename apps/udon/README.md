# udon

udon is a queue for AI agent work. It looks at how much room your machine has, and tells you which job starts next and why the others wait. Inspired by [noodle](https://github.com/poteto/noodle) by poteto, and written in Blood.

> **English (`README.md`)** | [日本語 (`README.ja.md`)](./README.ja.md)

## How it works

An **order** is one piece of work for an agent, such as "check pull request 8 of `app`". There is one queue of orders per machine, and the place in the queue is the only priority.

- **Programs that find work put orders in.** A new order goes to the end. An order that is in the queue already keeps its place, however often it is reported.
- **One program takes orders out.** It passes the free memory, and udon answers with the orders from the top that fit, whoever put them in.
- **A person moves an order** forward or back.

An order is `waiting`, then `taken`, then `running`, and is gone from the queue when it ends. A taken order that does not start in time, or whose start failed, waits again in the place it had. The source, which put the order in, can withdraw it.

udon never runs in the background, starts no order itself, and calls nothing outside. It knows no program that uses it. It takes ideas from noodle and none of its code.

## Install

You need [Blood](https://github.com/anomalyco/blood) 0.0.26 in `~/.blood/toolchains/v0.0.26/` and a C compiler. The version is written in [`package.blood`](./package.blood).

```bash
UDON="$(./apps/udon/install.sh)"
```

This builds the command, puts it in `~/.local/share/udon/<hash>/udon`, and prints that path. The hash is of the source, the Blood version, and the kind of machine. So the second run builds nothing, a changed source builds a new command, and an old command is never taken for the new one. `install.sh --path` prints the path without building.

## Commands

`--dir` names the folder that holds the queue. Use the same one for every call on a machine.

### `put`: report the orders of one source

```bash
"$UDON" put --dir ~/.local/state/udon <<'JSON'
{"format":1,"source":"bot-a/check","max_running":2,"orders":[
  {"id":"app#7","run":"w3"},
  {"id":"app#8","kind":"check","title":"Check the login page","why":"app#9 builds on it",
   "starter":"command","content":{"playbook":"check.md","model":"opus"}},
  {"id":"app#9","waits":[{"reason":"stacked","detail":"waits for app#8"}]}]}
JSON
```

`source` names who puts the orders in and does them. It can be any program or person. When several bots on one machine run the same program, give each its own, such as `bot-a/check` and `bot-b/check`. udon does not read the name. Each source has its own `max_running`, and a report and `withdraw` touch only the orders of the source they name. The same `id` from two sources is two orders.

Of an order, only `id` is required, and it is unique within the source. `kind`, `title`, and `why`, the reason for the place in the queue, tell a person what the order is. `starter` names the way to start it, such as `command`, and the program that takes the order knows what that name means. `content` is any JSON that this program needs. udon reads none of the five and gives them back as they are. No field is for a command to run, and udon runs none. Write which pull request or issue to work on, and not a copy of it, because it may change while the order waits.

Each time, report **all** orders of the source that have not ended:

| In the report | What udon does |
|---|---|
| a new order | adds it to the end, in the order given |
| a known order | keeps its place, and changes what the order says |
| `run`, the name of the worker | marks the order as running |
| no `run`, for an order that was running | makes it wait again in its place, because its worker is gone |
| no `run`, for an order that was taken | leaves it taken, because it has not started yet |
| a known order is missing | removes it, because it ended or is not wanted any more |
| `waits`, each with a `reason` and a `detail` | does not start the order, and passes the first reason on |

`max_running` is how many orders of this source may be taken or running at once. Report right after a worker starts or ends. A lost report does no harm, because the next one says everything again.

### `next`: take the orders that start now

```bash
echo '{"format":1,"memory":{"free":8000000000,"pressure":0.0},"start_within":300}' |
  "$UDON" next --dir ~/.local/state/udon
```

```json
{"format":1,"take":[{"ticket":4,"source":"bot-a/check","id":"app#8","kind":"check","title":"Check the login page","why":"app#9 builds on it","starter":"command","content":{"playbook":"check.md","model":"opus"},"tries":1}],"waits":[{"source":"bot-a/check","id":"app#9","reason":"stacked","detail":"waits for app#8"}],"trouble":[]}
```

- `memory` holds the free bytes, and the percentage of time in which programs waited for memory, or `null` for `pressure` where the system does not tell it. With `"memory":null`, memory limits nothing.
- Each order counts as 3 GiB. An order that is taken, or that started less than 60 seconds ago, still counts, because its memory does not show yet. From a pressure of 5% on, nothing starts.
- `ticket` is the number of this take. `back` needs it.
- An order that is not reported with a `run` within `start_within` seconds (1 to 86400) waits again.
- `tries` counts how often the order was taken since it last started. A high number means that its start keeps failing. udon does not hold such an order back: give it a `waits`, or move it.

udon adds two reasons of its own:

| `reason` | Meaning |
|---|---|
| `no_slot` | `max_running` orders of its source are taken or running |
| `no_memory` | there is no room, or the orders above take it |

### `back`, `withdraw`, `move`, and `list`

```bash
"$UDON" back --dir ~/.local/state/udon 4                     # the start of ticket 4 failed
"$UDON" withdraw --dir ~/.local/state/udon bot-a/check 'app#8'     # the source does not want it any more
"$UDON" move --dir ~/.local/state/udon bot-a/check 'app#8' first   # or last, or a place such as 3
"$UDON" list --dir ~/.local/state/udon                       # every order, its place, its state, and why it waits
```

`back` returns an order only while it is taken with that ticket, so a late call never frees an order that was taken again.

`withdraw` answers `"withdrawn":true` when it removed the order. It leaves a running order alone, which ends with the next `put`. Leave the withdrawn order out of the next report too, or it comes back at the end.

## When there is no answer

Exit code 0 means that the line on stdout is the answer, also when nothing may start. Every other exit code means that there is **no answer**. Do not read it as "nothing to do".

| Exit code | Meaning |
|---|---|
| 0 | there is an answer |
| 20 | the input is wrong, such as an empty `source`, or there is no such order to move. Nothing changed. Unknown keys are ignored |
| 21 | a newer udon wrote the queue. It is left as it is |
| 22 | another call held the lock for 10 seconds |
| 23 | a file could not be read or written |
| other | udon itself broke |

A queue file that cannot be read is renamed to `queue.json.broken`, and `trouble` says so. The queue then starts empty, and the next reports fill it again, but the order that a person gave it is lost.

## Develop

```bash
./apps/udon/tests/test-udon.sh
./apps/udon/tests/test-install.sh
```

Without Blood, the first one says `SKIPPED` for the tests that need it. The code avoids three open bugs in how Blood handles errors ([#5452](https://github.com/anomalyco/blood/issues/5452), [#5652](https://github.com/anomalyco/blood/issues/5652), and [#9078](https://github.com/anomalyco/blood/issues/9078)). The rules are at the top of [`src/store.blood`](./src/store.blood), and `test-udon.sh` checks them.
