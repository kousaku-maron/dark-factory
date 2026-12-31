# sticky-fingers

> **English (`README.md`)** | [日本語 (`README.ja.md`)](./README.ja.md)

A station of [`dark-factory`](../../../apps/dark-factory/README.md) that asks you, once, about each pull request that waits for nothing but your approval, and merges the commit you say yes to.

A pull request can pass CI and every verification and still stay open, because auto-merge is off for it and nobody hears of it. This station finds such pull requests and puts the question on an Orca item.

- **It merges only what you allowed.** The code reads your answer from the Orca item each time, so neither an agent nor a saved file can say yes for you. [How it decides](#when-it-merges)
- It looks only at what GitHub says about the pull requests of the repositories in its config.
- It changes no code and writes nothing on a pull request.
- It runs only through `dark-factory`. It has no schedule of its own.

## Which pull requests it asks about

Every open pull request for which all of this holds:

- It is no draft, and auto-merge is off.
- It has no conflict, and GitHub would merge it now. So all required checks passed, and no required review is missing.
- In a repository that requires no check, every check of the commit passed.
- It has been so for `wait_minutes`. What turns auto-merge on gets that time to do it.
- It is not stacked on another open pull request. In a stack, the bottom one comes first.

A check that is not required and failed, or still runs, does not hold the question back. The question names it.

While GitHub still computes whether a pull request can be merged, the station looks again a minute later.

## The question

Each pull request gets one Orca item, which becomes Needs you. It has the link, what changes, how it is now and after the merge, what to watch out for, the full commit, and the branch it merges into. The item itself is not linked to the pull request in Orca, because the other stations put their own questions on an item that is. There are two choices:

| Your answer | What happens |
|---|---|
| `マージする` (merge) | The next job merges that commit, usually within two minutes, and closes the item |
| `まだマージしない` (not yet) | Nothing, until there is a new commit, or you close the pull request and open it again. Then it asks again |

It never asks twice about the same commit while the pull request stays open. When you close the pull request and open it again, it asks once more, after the usual `wait_minutes`, whatever you answered before. An answer from before the reopening merges nothing.

When you answer in other words, the bot replies on the item, and nothing is merged.

When the pull request is merged or closed in another way, the station closes the item.

## When it merges

Right before a merge, `scripts/actions.py` checks all of this:

1. The newest question on the item is about this commit of this repository, was asked since the pull request was opened again last, and your newest comment after it is exactly `マージする`. A later comment, such as "wait", takes a yes back.
2. The pull request still has that commit and still merges into the branch that the item showed last before your answer.
3. It can still be merged, by the same rules as for the question.

It then names the commit in the call to GitHub, which refuses when another one landed in the meantime.

When something is not so, it merges nothing and says why on the item. That uses up your answer. After a new commit or a reopening, once the pull request can be merged, it asks again. When the same commit can be merged again while the pull request stayed open, for example because a failed check ran again, it does not ask a second time: write `マージする` on the item, and it tries once more. When the pull request merges into another branch now, the item says which one, and your next `マージする` counts for that branch.

A check that is not required does not stop the merge, also when it failed only after your answer.

When the agent dies halfway, the next one looks at the item and at GitHub again. So no question is asked twice, no pull request is merged twice, and an answer that was used up stays so.

## Requirements

- [`dark-factory`](../../../apps/dark-factory/README.md), with a box for the repository
- `gh`, logged in as someone who may merge there
- Python 3 (standard library only)
- The Orca CLI (`orca`)

## Install

Create the bot in Orca first, then pass its name as `orca bot list` shows it and its home directory.

```bash
orca/automations/sticky-fingers/install.sh ~/.orca/bots/<bot> --bot "<bot name>" --set timezone=Asia/Tokyo
```

1. Write your repositories into the config, and check it. It exits with `1` and says that the config is right, or with `10` and what is wrong:

   ```bash
   python3 ~/.orca/bots/<bot>/scripts/sticky-fingers/precheck.py --home ~/.orca/bots/<bot>
   ```

2. Add `sticky-fingers:` below `stations:` in the [settings of the box](../../../apps/dark-factory/README.md#the-settings-of-a-box). `status` then shows its jobs.

**Leave the Automation "Sticky Fingers" disabled.** The installer registers one for every folder here. This one never finds work, because `dark-factory` starts it.

## Configuration

Edit `<bot home>/config/automations/sticky-fingers.yaml`, or use Bot Config.

| Setting | Default | Meaning |
|---|---|---|
| `repositories` | none (required) | List of `OWNER/REPO` it reads and merges in |
| `wait_minutes` | `10` | How long a pull request could be merged before it asks |
| `merge_method` | `merge` | `merge`, `squash`, or `rebase`. The repository has to allow it |

## The jobs

`dark-factory` starts them, and the agent does them without a worker.

| Job | Priority | When |
|---|---|---|
| `tell` | 0 | The config or the login of `gh` is wrong |
| `merge` | 1 | You answered that the commit shall be merged. It waits for other jobs that change the pull request |
| `ask` | 2 | A pull request waits for your approval alone. It waits for jobs that change the pull request |
| `close` | 3 | The pull request is merged or closed, and its item is open |

A job that an agent could not finish starts again after 10 minutes. When GitHub cannot be reached, `dark-factory status` shows it until the next look works.

`state/sticky-fingers/ledger.json` holds which commits you were asked about. Your answers are only on the items. When the file is lost, the station finds the open items again and does not repeat their questions.

## Tests

```bash
./orca/automations/sticky-fingers/tests/test-sticky-fingers.sh
```

They run against a fake `gh` and a fake `orca`, and never merge anything real.
