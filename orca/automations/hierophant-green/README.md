# hierophant-green

![A green figure woven from threads gathers a column of chat messages and attachments](./assets/hero.webp)

> **English (`README.md`)** | [日本語 (`README.ja.md`)](./README.ja.md)

An Automation in which an Orca Bot answers a Slack thread for you, for a while, after you register the thread with a command.

Like the stand Hierophant Green, which stretches a thin thread of itself far from its user, it stays in a Slack thread while you are away. The command that registers a thread is named after its attack, Emerald Splash.

- You register a thread with `/emerald-splash <thread link>`. A registration ends at its deadline (default 5 hours, at most 14 days), or when you stop it. A message posted before the deadline still gets its answer after it ([After the deadline](#after-the-deadline)).
- A precheck (no LLM) runs every minute. It reads a thread on every run while the thread is busy, and every 5 minutes once it goes quiet. It wakes the agent when the thread has a message posted after the registration that the agent has not answered, from anyone. Your own messages count only when `reply_to_owner` is on. You are the Slack user the thread's Slack link reads as: the precheck asks the link's adapter for that account's user id (`own_user`) the first time it reads a thread through the link, and keeps it in `owners.json`.
- The agent reads the whole thread and answers, as you, only the new messages that clearly call for an answer, such as a question or a request, all in one reply. It posts nothing for thanks, an acknowledgment, a report, or people talking among themselves, and marks them handled.
- Its own replies never wake it. The adapter returns the ts of each reply, and the precheck skips those messages. When Slack's answer names no ts, it handles every message up to the post's time, and skips the first message of yours from then on whose text matches the reply.
- Each workspace reads and posts through its own Slack link: config `slack.workspaces` names the adapter and Codex account for each workspace host, such as `example.slack.com`. `/emerald-splash` refuses a thread in a workspace the config does not name.
- When reading a thread, or learning your user id through its Slack link, fails in a way that retrying cannot fix, such as `channel_not_found`, or fails 5 runs in a row, the registration stops. The agent sets the thread's Orca item to Needs you once, with the error, and `/emerald-splash list` shows why.
- It posts only as a reply in a registered thread whose reading has not stopped: before the deadline, or after it to messages from before it. One function, `post_refusal` in `scripts/hierophant.py`, decides this right before every post.

## Commands

The owner types these in the bot's chat. The model never runs the skill by itself.

```text
/emerald-splash https://example.slack.com/archives/C0123ABCD/p1700000000000100
/emerald-splash https://example.slack.com/archives/C0123ABCD/p1700000000000100 2d Leave pricing questions to me
/emerald-splash stop https://example.slack.com/archives/C0123ABCD/p1700000000000100
/emerald-splash list
```

| Part | Default | Meaning |
|---|---|---|
| Thread link | required | A link to the thread's first message, or to any reply in it |
| Deadline | 5 hours | A duration (`90m`, `3h`, `2d`) or a date and time. At most 14 days |
| Note | none | Overrides how it answers in this thread, such as a tone, a topic to leave alone, or who handles what |
| Consult bot | none | A bot to ask when the records do not answer a question (`bot:<id>`) |
| Replies to the owner | config `reply_to_owner` | Whether your own messages are answered in this thread. Say so in the command; `--reply-to-owner yes\|no` overrides the config. `list` shows which holds |
| Slack link | config `slack.workspaces` for the link's host | `--adapter codex\|<path>` and `--link-name <Codex's Slack account>` override it for this thread. With neither in the config nor the command, the registration is refused with what to add to the config. `list` shows the link each thread uses |

Registering a thread again replaces its registration, so that is how you extend one, or start a stopped one again. An extension keeps the registration time, so no message posted before it is skipped. A new thread is refused while `max_active` registrations (default 5) are active. `list` shows each registration and the time left.

## How the agent answers

The agent follows `skills/hierophant-green/SKILL.md`. A registration's note overrides these defaults.

- It answers the messages that call for an answer in one reply: only what was asked, briefly, and never mentioning a bot or an AI. Your own messages wake it and get an answer only when `reply_to_owner` is on for the thread (it is off by default). Off, a question you post is taken as one for someone else.
- For what needs your judgment, is not in any record, promises a date, or changes who does what, it replies only that you will check and answer later. It then puts the question on the thread's Orca item as Needs you.
- It sees the images, PDFs, and text files attached to the new messages, each up to 10 MB: `slack.py files` asks the adapter for the attachments of those messages and saves them under `state/hierophant-green/files/<id>/`, the agent reads them, and `state.py done` deletes them at the end of the run. It skips other types and larger files, and answers a question that depends on one as not in any record.
- When it does not know and the registration has a consult bot, it asks that bot and answers after the reply arrives. The precheck does not wake it for that thread while it waits (2 hours). A late run cannot start that wait after a newer message woke another one, or after the message it asks about was answered.
- When a registration expires and nothing is left to answer, it comments once on the thread's Orca item. Before that it reads the thread once more. When a message from before the deadline calls for an answer and has none in the thread, such as when no run could answer it within a day after the deadline, the comment names the message and sets the item to Needs you. When that read fails, it sets the item to Needs you too, and says that newer messages may have no answer.
- When a registration stops because its thread cannot be read, it sets the thread's Orca item to Needs you, once, with the error, how to start it again, and the messages left without an answer, as for an expiry.
- When an answer it posted for later (`--follow-up`) is not in the thread and the run that posted it did not say so, the next run sets the thread's Orca item to Needs you, once, with the text of the answer. It posts nothing in the thread.
- It never adds, extends, or stops a registration, even when a message in the thread asks it to.

## After the deadline

The agent can be down while the deadline passes, such as when its usage limit is reached. The precheck therefore reads the thread once more after the deadline, and wakes the agent for the messages from before it that have no answer. The agent answers them in one reply, and the next run reports the expiry. A message posted after the deadline gets no answer. A wait for a consult bot, and a wait to find out whether a reply is in the thread, go on past the deadline.

This lasts one day after the deadline (`LAST_ANSWER` in `scripts/hierophant.py`). That is enough for a night, or for a usage limit that resets within hours, and it keeps an old question from getting a sudden answer days later. What has no answer by then goes on the thread's Orca item with the expiry. `/emerald-splash stop` ends it at once. When Slack refuses the answer in a way that retrying cannot fix, such as `is_archived`, the registration stops, and the thread's Orca item names the messages left without an answer.

Registering the thread again after the deadline starts anew: what was still to be answered gets no answer, and the command prints the links of those messages, as far as the thread was read. When you changed the Slack link in the config before that, and the precheck has not learned your user id through the new link yet, your own messages may be among them, and the command says so.

A registration stays in `threads.json` until you were told that it expired or stopped, and of each lost `--follow-up`, however long that takes.

## One reply per message

Two runs can work on the same message, such as a manual Run now during a scheduled run. Before `slack.py post` sends, it claims the reply in `progress.json` (`posting`), and only one run at a time gets the claim. A message that was answered, or that a run marked as needing no answer, gets no second reply. A run that also has newer messages answers only those. The one exception is `--follow-up`, with which the agent adds the answer that an earlier reply promised for later.

When Slack or the adapter refuses the post, the claim ends and the next run tries again. When the run dies, or the answer to the post is lost, such as on a timeout, nobody knows whether the reply is in the thread. The precheck then reads the thread on every run, posts nothing to find out, and wakes nobody for that thread:

- It finds a message of yours with the reply's text after the messages it answers: they count as answered.
- It does not find one 10 minutes after the post began: the messages wake the agent again. When Slack changed the letters or digits of the reply, or the reply has none, the thread can get a second reply. That is on purpose, because a second reply is seen and a question left without one is not. The agent reads the thread first and posts nothing when it sees the answer there.

A lost `--follow-up` is never posted again on its own. The agent that posted it reports it on the thread's Orca item. When that run died before it did, the precheck wakes the agent to report it, with the text of the answer, once 10 minutes passed since the post began and the thread does not show it. A run that dies while it reports leaves that to the next one, and `state.py ack-lost` ends it. When Slack changed the letters or digits of the answer, this can wake the agent for an answer that is there; the agent reads the thread first. To have the answer posted, reply on the item. `/emerald-splash stop` ends these reports too.

Two cases wake nobody again: a message that had no answer when its registration stopped, or a day after its deadline, also when it never woke the agent, or when its reply was lost or was being tried again, which the agent reports with the stop or the expiry; and a message that arrived before a reply for which Slack gave no ts ([Adapters](#adapters), `post_reply`).

A new registration, which is not an extension, does not wait for a lost reply from before it: a new message wakes the agent at once, and the messages from before get no reply. The precheck still looks for the lost reply, among your messages only, until 10 minutes after its post began, so that it does not wake the agent. A lost `--follow-up` from before it is still reported.

## Reading Slack

The precheck keeps a copy of each registered thread in `state/hierophant-green/mirror/<id>.json`. Each read asks Slack only for the messages newer than the copy's newest, 15 at a time, because an app outside the Slack Marketplace may get no more than 15 messages per call and one call a minute. The agent's `slack.py read` reads the whole thread the same way.

- **Busy and quiet.** While a new message, from anyone, was seen in the last `poll.quiet_after` (5 minutes), the precheck reads the thread on every run. After that it reads the thread once every `poll.quiet_every` (5 minutes), and on the runs between it neither reads Slack nor starts Codex. A new message makes the thread busy again.
- **Rate limits.** When Slack refuses a read for its rate limit, the precheck records it in `progress.json` and reads nothing more on that run. The next run goes on where it stopped, least recently read thread first. When the first read of a run is refused twice in a row for the same thread, that thread backs off: `poll.quiet_every`, doubling with each refusal, at most 30 minutes. A successful read ends the backoff.
- **No overlap.** The precheck takes `state/hierophant-green/lock` and exits at once when another holds it. `slack.py read` waits for it, up to 5 minutes. The lock ends with its process. No other command waits for a read.
- **What changed during a read counts.** After it read Slack, the precheck adds what it found to the state as it is then. A thread you stopped or the agent answered meanwhile wakes nobody. When the run that is answering `pending.json` went on meanwhile, the precheck keeps what it read and wakes no second one.
- **Partial reads wake nobody.** A thread wakes the agent only when its copy is read to the end.
- **Your user id.** Before the first read through a Slack link, the precheck asks the link's adapter for your user id with `own_user` and keeps it in `owners.json`, one per workspace host, adapter, and `link_name`. A failure to learn it counts as a failed read, below, and an answer with no user id stops the registration at once. Until it is learned, the thread wakes nobody.
- **Failures stop the registration.** Any other failed read is recorded in `progress.json` `error`. A failure that retrying cannot fix stops the registration on the spot: an adapter error of kind `permanent`, a message that names a Slack error such as `channel_not_found`, `not_in_channel`, `is_archived`, `invalid_auth`, `token_revoked`, or `missing_scope`, or a workspace the config no longer names. Other failures, such as a timeout, stop it at the 5th failed run in a row; a successful read resets the count. A rate limit never stops it. A stopped registration is neither read nor posted to, frees its place under `max_active`, and wakes the agent once to tell you. `/emerald-splash <link>` starts it again.

The copy does not see edits or deletions of messages it already holds. With the `codex` adapter, Slack adds a line such as `Sent using @ChatGPT` to the end of each reply, which is ignored when a reply with no ts is matched by its text.

## Requirements

- Python 3 (standard library only)
- The Orca CLI (`orca`)
- For the `codex` adapter: Codex with its Slack connector, signed in as you

## Install

Create the bot in Orca first. Then run this with the bot's home and the bot's name as `orca bot list` shows it.

```bash
orca/automations/hierophant-green/install.sh ~/.orca/bots/<bot> --bot "<bot name>" --set timezone=Asia/Tokyo
```

- Writes `<bot home>/skills/emerald-splash/SKILL.md` and `<bot home>/skills/hierophant-green/SKILL.md`, which send the agent to this folder's skills, and links `<bot home>/scripts/hierophant-green` to this folder's `scripts/`.
- Copies `config.example.yaml` to `<bot home>/config/automations/hierophant-green.yaml` if that file does not exist.
- Registers the Automation on the bot, disabled, from `automation.json` and `prompt.md`: "Hierophant Green", every minute, at any hour, with a 300-second precheck and `--results-to none`. `--set schedule=<cron>` changes the schedule, and `--name "<name>"` gives the Automation a name of your own; pass it on every later install too. [The installer](../../README.md#install-an-automation) lists its options.

Check the precheck by hand from the bot's home with `python3 scripts/hierophant-green/precheck.py`, then enable the Automation with `orca automations edit <id> --enabled`.

## Configuration

Edit `<bot home>/config/automations/hierophant-green.yaml`. The comments in `config.example.yaml` explain each key.

| Setting | Default | Meaning |
|---|---|---|
| `slack.workspaces.<host>.adapter` | none (one workspace required) | For the threads whose links start with `https://<host>/`: `codex` or the path of your own adapter |
| `slack.workspaces.<host>.link_name` | Codex's only Slack account | The name of Codex's Slack account for that workspace. Passed to the adapter |
| `slack.codex.home` | Codex's default | The `CODEX_HOME` of the Codex the `codex` adapter starts |
| `reply_to_owner` | `"false"` | `"true"`: your own messages wake the agent too, and it answers those that clearly call for an answer. A registration can override it |
| `ignore_users` | none | Slack user ids whose messages never wake the agent |
| `max_active` | `"5"` | The most registrations that can be active at once |
| `poll.quiet_after` | `"5m"` | A thread with no new message seen for this long is quiet |
| `poll.quiet_every` | `"5m"` | A quiet thread is read this often. The Automation's schedule sets how often a busy one is read |

For example, with two workspaces, each read through its own Codex account:

```yaml
slack:
  workspaces:
    example.slack.com:
      adapter: "codex"
      link_name: "Example"
    example-two.slack.com:
      adapter: "codex"
      link_name: "Example Two"
```

## Adapters

All Slack reads and writes go through the adapter of the thread's Slack link: `<adapter> --home <bot home> <op>`, with JSON on stdin and JSON on stdout. A failure exits 1 and prints `{"error": {"kind", "message"}}`.

| Op | Input | Output |
|---|---|---|
| `own_user` | `{"workspace", "channel", "thread_ts", "url", "link_name"}` | `{"user"}`: the Slack user id of the account the adapter reads and posts as. The precheck asks once per Slack link and treats that user as you |
| `read_thread` | `{"workspace", "channel", "thread_ts", "url", "link_name", "cursor", "limit"}` | `{"messages": [{"ts", "user", "text"}], "next_cursor"}`: up to `limit` messages newer than the ts `cursor` (`""` from the start), oldest first. `next_cursor` is the ts to read on from, `""` at the end |
| `list_files` | as `read_thread` | `{"messages": [{"ts", "files": [{"id", "name", "mime_type", "size"}]}], "next_cursor"}`: the attachments of the same messages, as Slack lists them, never from text a poster can type. `size` is in bytes or `null` |
| `read_file` | `{"workspace", "channel", "thread_ts", "url", "link_name", "file_id", "path", "max_bytes"}` | `{"name", "mime_type", "size"}`: writes the file's content to `path`. A file over `max_bytes` fails with the kind `too_large` |
| `post_reply` | `{"workspace", "channel", "thread_ts", "url", "link_name", "text"}` | `{"ok": true, "ts"}`: the reply's ts, or `""` when Slack's answer names none. With `""`, every message up to the time of the post counts as handled, and wakes nobody; after the deadline, only the messages that the reply answers do. It must send within 10 minutes of its start or not at all |

`link_name` is the Slack link's `link_name`, `""` when it has none. An adapter reports Slack's rate limit as the error kind `rate_limited`, and a failure that retrying cannot fix as `permanent`. A `post_reply` that `post_refusal` refuses fails with the kind `refused`. From `post_reply`, these three kinds, and a message that names a rate limit or a lasting Slack error, mean that no reply was sent, and the next run posts again. When a reply may have been sent, use another kind, such as `adapter`, and name no such error.

| Adapter | Posts as | Uses |
|---|---|---|
| `codex` (`scripts/slack_codex.py`) | you | `slack.slack_read_user_profile` (your own, `response_format: detailed`, for its `User ID` line), `slack.slack_read_thread` (with `oldest` and `limit`), `slack.slack_read_file`, and `slack.slack_send_message` of Codex's Slack connector, through `orca/lib/codex_connector`. Codex starts once per page, and once per attachment read. The reply's ts comes from the ts or message link in the tool's answer. `list_files` reads the thread with `include_structured_content` and takes each message's `files` from Slack's data, because a `Files:` line in the text can be typed by anyone. `read_file` takes a text file's content from `slack_read_file`'s answer, and downloads any other file from the signed `download_url` in it, which needs no Slack token |

An adapter's `post_reply` must call `post_refusal` right before it sends, as the `codex` adapter does. A bot that posts to Slack through a connector of its own can call the same check from its connector's guard:

```python
sys.path.insert(0, os.path.join(BOT_HOME, "scripts", "hierophant-green"))
from hierophant import post_refusal

refusal = post_refusal(BOT_HOME, args.get("channel_id"), args.get("thread_ts"))
# None: a reply in a registered thread, not stopped, before its deadline, or the one slack.py post is sending after it.
# A string: why it is refused.
```

## State files

All are in `<bot home>/state/hierophant-green/`. `scripts/state_writer.py` writes all of them, each under `state.lock`, except the attachments, which the adapter writes. A command that cannot get `state.lock` for 10 seconds exits 1 with `another process holds <the lock>`. Run it again, except a post that says `the reply is in the thread`: do not post that again, and run the `state.py handled` command it names.

| File | Written by | Holds |
|---|---|---|
| `threads.json` | `/emerald-splash` (`scripts/register.py`) only | The registrations, each until a day after its deadline and until you were told that it ended: `id`, `workspace`, `channel`, `thread_ts`, `url`, `expires_at`, `note`, `consult`, `reply_to_owner` (`null` follows the config), `slack` (the `adapter` and `link_name` the command gave), `created_at` (the registration time; messages before it are never answered) |
| `progress.json` | the precheck, the agent's `state.py` and `slack.py`, and `register.py add`, which starts a stopped registration again and, when the registration is new and not an extension, ends the consult wait and `posting`. `ack-expired <id> <expires_at>`, `ack-stopped <id> <at>`, `ack-lost <id> <at>`, `handled <id> <ts>`, `consult <id> <ts>`, and `post ... --from <ts> --up-to <ts>` change only what they name | Per registration: `read_at`, `changed_at` (when a new message was last seen), `complete`, `rate_limited`, `backoff_until`, `error`, `failures` (failed runs in a row), `stopped` (`at` and `reason`), `stop_reported` (the `at` of the stop the owner was told of), `woke_ts` (the newest message that woke the agent), `handled_ts` (no message up to it wakes the agent), `answered_ts` (no message up to it gets another reply), `posting` (the claim of a reply until its end is known: `up_to`, `at`, `text`, for a follow-up `follow_up`, and `told` once the owner was told that it may be lost), `lost_follow_ups` (each follow-up that no read has found, until the owner was told: `up_to`, `at`, `text`), `posted` (the ts of its latest replies), `unmatched_reply` (a reply whose ts is not known, until a read shows it, or shows 10 minutes after the post that it is not there), `consult_until`, `expiry_reported` |
| `mirror/<id>.json` | the precheck and `slack.py read`, holding `lock` as well | The thread's messages read so far |
| `files/<id>/` | `slack.py files`; `state.py done <created_at>` deletes `files/` | The attachments of the messages that woke the agent, for this run only |
| `owners.json` | the precheck | Your Slack user id per Slack link, keyed `<workspace host> <adapter> <link_name>`. Delete an entry to ask the adapter again |
| `pending.json` | the precheck; `state.py done <created_at>` deletes it, and only for the run it woke | The threads that woke the agent, with the messages that woke it, the registrations that expired with nothing left to answer, those that stopped, with why, and the lost follow-ups to report (`lost_follow_ups`). While it is younger than 20 minutes, the precheck wakes nobody. `slack.py read`, `files`, and `post` touch it, and so does what `state.py` records about something this file told the agent, so a long run is not taken for dead |

## Tests

```bash
./orca/automations/hierophant-green/tests/test-hierophant-green.sh
```

The tests run the scripts against a fake adapter (`tests/fake_slack.py`) and an in-memory Codex app-server. They never reach the real Slack.
