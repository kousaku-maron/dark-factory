---
name: crazy-diamond-dispatch
description: crazy-diamond が PR に worker を起こすときに、dark-factory の scan と take、人や別の worker の hold、ほかの人の push、重なった agent の実行、落ちた実行との順番で、同じ PR に2人が入ったり、ほかの人の push の上に worker が push したりしないか、head が動いて止まった仕事がやり直されるかを、また、積み重なった PR が下から順に進み、待っている PR がいつか始まるかを、TLA+ のモデルと TLC で確かめる。orca/automations/crazy-diamond/ の precheck.py、jobs.py、state.py、outlook.py、pr_events.py、pr_heads.py、pr_holds.py、worker_queue.py、state_files.py の lock、SKILL.md の worker の手順、orca/lib/ の pr_stack.py と worker_runs.py を変えたときに使う。
---

# crazy-diamond dispatch

Two models, checked by TLC in every order of steps within the bounds of each config in `configs/`:

- `CrazyDiamond.tla` has one PR while crazy-diamond decides whether to start a worker on it. People push, the base moves, a hold-taker holds and works, two agent sessions act at once, a worker that finds the head moved stops and its work is done again, and the precheck, a session, a worker, or the hold-taker dies. What starts is decided by the Automation's precheck, or by dark-factory with `jobs.py` (configs with `Factory = TRUE`).
- `CrazyDiamondStack.tla` (configs `Stack*`) has several PRs, some stacked on others, and decides which one starts. A fix goes up from a lower PR into the ones above, workers die, hang, or stop because someone pushed, and a person holds a PR.

## When to use

Run it when a change touches a function in the coverage record below, the order in which `precheck.run` writes `heads.json`, `pending.json`, and `seen.json`, what `jobs.py` saves in a `scan` or a `take`, the commands of `state.py` that take `state.lock`, `orca/lib/locked_files.py`, `orca/lib/pr_stack.py`, `orca/lib/worker_runs.py`, or step 3 and the worker rules in step 4 of `orca/automations/crazy-diamond/skills/crazy-diamond/SKILL.md`.

## Run

```bash
.agents/skills/crazy-diamond-dispatch/check.sh             # every config, far over an hour
.agents/skills/crazy-diamond-dispatch/check.sh Base NoLock # some configs
TLC_WORKERS=1 .agents/skills/crazy-diamond-dispatch/check.sh NoRefuse   # shortest paths, slower
```

`./dev/remote-run.sh tla crazy-diamond-dispatch` runs every config on GitHub in a little over an hour, which is what `LiveFactory` alone takes. `LiveCrash` takes 20 minutes, `Crash` 13, and each other config at most 5. `Crash` has the most states, 53,807,732.

`check.sh` downloads `tla2tools.jar` 1.7.4 once into `.cache/tla/` (gitignored), checks its SHA-256, and runs TLC. When a rule breaks, `check.sh` prints the path as TLC action names, drops the rule, and reruns until every rule left holds. It then compares every verdict with `expected.tsv`, and exits 0 only when every verdict is the expected one. It needs `java` (JDK 11 or later) and, on the first run, network access. With more than one TLC worker a path is short but not always the shortest; `TLC_WORKERS=1` gives the shortest.

Read every result with the `/statechart` skill, and pass it `view.mjs` as the view. It tells each path in plain words and draws the chart in Mermaid.

## Properties of one PR

| Rule | In one sentence | The harm when it breaks |
|---|---|---|
| `OneWorker` | At most one crazy-diamond worker runs on the PR at any moment | Two workers fix the same branch and push over each other |
| `NoOverlapWithHold` | No crazy-diamond worker runs while a hold-taker works under an end time that has not passed | crazy-diamond's worker and the person or worker who held the PR fix the same branch |
| `NoPushAfterMove` | A worker pushes only onto the head commit that `next` gave it, never onto a commit someone pushed later | A worker builds on someone else's work in progress. A worker may start while people push, so this rule is what keeps it off their commits |
| `OneStopPerPush` | Each worker that stops because the head moved met a push of its own, by a person or by the crazy-diamond worker before it | A worker starts on a head already known to be old, and uses up a try |
| `RetriesEnd` | Work is done again at most `MAX_MOVED_STOPS` times in a row before the owner is asked | Someone who keeps pushing wakes a worker each time, without end |
| `OneNoticePerExpiry` | The owner is told once that a hold ran out, and again only when a run died, or was taken for dead, before its `ack-event` | The same expired hold reaches the owner again and again |
| `EventsKept` | An agent that routes still has the `processing.json` it claimed, unless it did not touch the file for 60 minutes | Its `route` finds nothing, and a second agent wakes for the same events, or nobody handles them |
| `StartsAreChosen` | Where dark-factory decides, it names a PR each time before a worker starts on it | A PR starts again on its own, past the order and the room that dark-factory keeps |
| `GivenOnce` | Where dark-factory decides, an agent gets a conflict once, unless it went away in between, or the `take` died before `seen.json` | A second worker starts on work that the first one has settled |
| `HandoffHasAddress` | An event goes to a running worker only once that worker has a dispatch | Nobody can tell the worker, `ack-event` ends the event all the same, and the work is lost |
| `HoldLeavesAndIsTold` | A hold whose taker died leaves `holds.json`, and the owner is told | The PR stays blocked forever, or it unblocks with no word |
| `ConflictNotLeft` | A conflict that stays gets a worker that is let in by `state.py started` | A conflict waits forever |
| `MovedIsDoneAgain` | A conflict whose worker stopped because the head moved gets another worker, unless the conflict is gone | `seen.json` has the conflict, so nothing would ever raise it again |
| `SlotComesBack` | A record does not say `running` forever once its worker, or the session that started it, is gone | A dead worker takes a slot and its PR until the owner notices |

`HoldLeavesAndIsTold`, `ConflictNotLeft`, `MovedIsDoneAgain`, and `SlotComesBack` assume weak fairness for the precheck, each agent session, each worker, and the clock: a step that can happen eventually does. People, the base, the hold-taker, and crashes get no fairness. A bounded clock would let a long agent run use up the last minutes, so every config that checks one of these four rules sets `SlowRuns = FALSE`: a minute passes only between agent runs. `LongRun` and `NoKeepWorking` set it too. The other configs let minutes pass anywhere.

## Properties of a stack

| Rule | In one sentence | The harm when it breaks |
|---|---|---|
| `InLimit` | At most `max_parallel_workers` records say `running` | The computer or the usage quota runs out |
| `OneWorkerOnABranch` | No two workers work on one branch, also while a fix goes up | Two workers push over each other |
| `BottomFirst` | A worker starts only on a PR that has no PR under it with work coming | The upper PR is fixed on a base that is about to change, and again after it |
| `WayUpIsFree` | A fix that goes up never meets a worker on the PR above | The fix stops halfway, and the owner has to carry it up |
| `QueuedStarts` | A queued PR gets a worker, unless a person holds it | A PR waits forever |
| `FixGoesUp` | A fix reaches every PR above, or the owner is told that it did not, unless a person holds a PR under it | An upper PR lacks a fix, and nobody knows |
| `OneAtATime` | Breaks on purpose: at most one worker runs | While it held, PRs that are not in one stack would wait for each other |

`QueuedStarts` and `FixGoesUp` assume weak fairness for `next`, for each worker that neither died nor hangs, for the precheck that gives up a dead worker, and for the 6 hours of `WAIT_LIMIT`. For `next`, that means that the memory and the CPU of the machine are no longer short once enough workers have ended, or that `worker_longest_wait` lets one start while none of its own runs. It also means that whoever has waited longer starts, or has not asked for 5 minutes. A worker that never ends, on a machine whose memory or CPU stays short for ever, does keep a queued PR waiting, so `StackHang` has no short memory.

## Configs and bounds of one PR

Every config has one PR, one kind of change (a conflict), at most 2 pushes or base moves by people (`MaxMoves`), 2 workers in a row that stop at a moved head before the owner is asked (`MaxMoved`), holds of 2 minutes (`D`), and 6 minutes (0 to 5). `Base` has 5 minutes, and `Crash`, `Renew`, `Overlap`, and the `MaxLong` configs have 5 minutes and 1 move, because a worker may start at any minute, which makes their state spaces the largest. People stop moving the branch 3 minutes before the end, so a run can settle. The `MaxLong` configs are `LongRun`, `LiveLongRun`, `NoKeepWorking`, `NoClaimWaits`, and `NoFinishOwn`: only in them does a precheck run beside an agent that lives (`MaxLong = 1`). All of them but `LiveLongRun`, which has only liveness rules, check `EventsKept`.

The `Factory` configs are `Factory`, `FactorySlowScan`, `LiveFactory`, `NoChosenOnce`, and `NoTakeRefusal`. They have the bounds of `LongRun`, and `scan` and `take` in place of the precheck. In `FactorySlowScan` and `LiveFactory`, the others act once between the reads of a scan and its lock (`MaxSlow = 1`), because dark-factory's server runs `scan` while `job next` runs `take` in another process.

| Config | What it adds | Checks |
|---|---|---|
| `Base` | One agent session, one hold, no crash | every invariant but `EventsKept` |
| `Overlap` | Two agent sessions at once: a new run, and an old run that a worker's report woke | every invariant but `EventsKept` |
| `Crash` | One crash of a session or a worker at any step, or one time that Orca says of a worker that works that it ended (`WrongEnds`), and one precheck crash between `pending.json` and `seen.json` | every invariant but `EventsKept` |
| `Renew` | Two hold commands: a renewal, or a second try after `hold` exited 3 | every invariant but `EventsKept` |
| `Live` | `Base` with `SlowRuns = FALSE` | every liveness rule |
| `LiveCrash` | `Crash` with `SlowRuns = FALSE` | every liveness rule |
| `LongRun` | Two agent sessions, and one precheck that runs beside an agent that lives (`MaxLong`): one that did not touch `processing.json` for 60 minutes, or one that claims a `pending.json` over 15 minutes old while the precheck reads GitHub. `SlowRuns = FALSE`, 1 move, 5 minutes | every invariant |
| `LiveLongRun` | `LongRun` without holds | every liveness rule but `HoldLeavesAndIsTold` |
| `Factory` | `LongRun` with `jobs.py` in place of the precheck, and no scan that others overlap | every invariant |
| `FactorySlowScan` | `Factory` with one scan that others overlap | every invariant; `GivenOnce` and `OneStopPerPush` break, as "What the model found" says |
| `LiveFactory` | `FactorySlowScan` | every liveness rule |

The other configs each take one guard out of the code, and the rule the guard keeps breaks. They prove that each rule can fail.

| Config | The guard taken out | Breaks |
|---|---|---|
| `NoLock` | `state.lock` in `state.py` (`next` and `hold` read and write in two steps), with two sessions | `OneWorker`, `NoOverlapWithHold` |
| `NoHoldCheck` | The hold check in `pr_holds.blocked` | `NoOverlapWithHold` |
| `NoRefuse` | `hold`'s exit 3 when a worker runs on a held PR | `NoOverlapWithHold` |
| `NoStartCheck` | The worker's check that the branch is at `head_sha` | `NoPushAfterMove` |
| `Retry` | The rule not to pull and push again after a rejected push | `NoPushAfterMove` |
| `NoUntilCheck` | The check of `route` and `ack-event` that the expired hold's `until` matches, with two holds | `NoOverlapWithHold` |
| `NoWaitForDispatch` | The `wait` of `route` for a worker that has no dispatch yet, in `Base` | `HandoffHasAddress` |
| `NoAckAfterTelling` | The order "tell, then `ack-event`": an event counts as routed before the owner or the worker is told | `HoldLeavesAndIsTold` |
| `NoReconcile` | `check_workers` in the precheck, which queues the PR of a lost worker again | `ConflictNotLeft`, `SlotComesBack` |
| `NoAskAgain` | The second question to Orca about a worker it said has ended, after the grace (`worker_runs.ask_orca` and `check`), in `Crash` | `OneWorker` |
| `NoKeepUnrouted` | `unrouted_events`, which gives the events of a dead run to the next one | `ConflictNotLeft` |
| `NoFence` | The worker's stop when `state.py started` exits 1 | `OneWorker` |
| `NoFenceDone` | `done`'s check of `--run` | `OneWorker` |
| `NoRequeue` | The precheck's way to queue the PR of a worker that stopped at a moved head again | `MovedIsDoneAgain` |
| `NoReadFirst` | The state `moved`, which keeps the PR from starting before a precheck has read the new head | `OneStopPerPush` |
| `NoCap` | `MAX_MOVED_STOPS` | `RetriesEnd` |
| `NoKeepWorking` | The precheck's second look, before it writes, whether an agent began (`agent_works`), in `LongRun` | `EventsKept` |
| `NoClaimWaits` | `claim`'s refusal while there is a `processing.json`, in `LongRun` | `EventsKept`, `ConflictNotLeft` |
| `NoFinishOwn` | `finish`'s check of `generated_at`, in `LongRun` | `EventsKept`, `ConflictNotLeft` |
| `NoChosenOnce` | `next` takes a PR out of `chosen.json` when it starts a worker on it, in `Factory` | `StartsAreChosen` |
| `NoTakeRefusal` | `take`'s second look, under the lock, whether an agent began, in `Factory` | `EventsKept` |

## Configs and bounds of a stack

Every PR gets work once, or twice in `StackChain` and `StackLimit`. At most one worker dies and one PR is held, except as the table says. In the configs of the first table, the memory may be too short for one more worker at any time and for ever (`ShortMemory`), but not in `StackHang`.

| Config | PRs | Checks |
|---|---|---|
| `StackChain` | 3 PRs, each on the one before, and 2 slots | every rule but `OneAtATime` |
| `StackSiblings` | PRs 2 and 3 on PR 1, PR 4 alone, 2 slots, no hold | every rule; `OneAtATime` breaks |
| `StackLimit` | PR 2 on PR 1, and PR 3 alone, which gets work again and again; 1 slot | every rule but `OneAtATime` |
| `StackCircle` | PRs 1 and 2 on each other, and PR 3 on PR 2, without `WAIT_LIMIT`, which would hide a deadlock | every rule but `WayUpIsFree` and `OneAtATime` |
| `StackMoved` | `StackChain` with one push to the PR of a worker, which stops, and no hold | every rule but `OneAtATime` |
| `StackHang` | `StackChain` with a worker that never ends | all but `WayUpIsFree`, `FixGoesUp`, and `OneAtATime` |

Each of these takes one guard out.

| Config | The guard taken out | Breaks |
|---|---|---|
| `StackNoLowerFirst` | The wait for work on a PR under it (`coming_work`) | `BottomFirst` |
| `StackNoUpperWait` | The wait for a worker on a PR above it | `WayUpIsFree` |
| `StackNoHoldAbove` | The hold on the PR above while a fix goes up | `OneWorkerOnABranch` |
| `StackNoWaitLimit` | `WAIT_LIMIT`, with a worker that never ends | `QueuedStarts` |
| `StackNoCircleRule` | The rule that PRs in a circle are not under each other | `QueuedStarts` |
| `StackNewestFirst` | Oldest first in `next` | `QueuedStarts` |
| `StackNoIdleStart` | `worker_longest_wait`, after which short memory no longer stops a worker while none runs | `QueuedStarts` |
| `StackNoReconcile` | The precheck's way to queue the PR of a dead worker again | `QueuedStarts` |
| `StackNoRetryUp` | The rule that a worker after a lost one goes up even when it pushed nothing | `FixGoesUp` |
| `StackNoKeepLost` | The rule that a record with `lost` stays when its worker stopped at a moved head and none of its events still stands | `FixGoesUp` |

## What the model found

Two rules break with every guard in place, both in `FactorySlowScan`, and the code still has this bug. `scan` of `jobs.py` saves what it read before the lock, and does not look whether a `take` came in between:

- It puts back the old `seen.json` (`GivenOnce`). A `take` records a change, its agent routes the event, and then the scan takes the change out of `seen.json` again. The next scan calls it a new job. An agent tells the running worker of it a second time, or a second worker starts on it after the first one reported.
- It puts back the old `heads.json` (`OneStopPerPush`). Someone pushes, the worker stops, and a `take` reads the new head and queues the PR again. Then the scan saves the head from before the push, and the next worker starts on it, stops for the same push, and uses up a try. This needs more at once: the worker starts and stops during one scan, and dark-factory has an answer that still calls the job ready, from a scan while `pending.json` lay unclaimed for over 15 minutes.

The time for both is short, because dark-factory ends a scan after a minute unless its `timeout` is longer. No second worker runs at the same time (`OneWorker` holds), and none pushes onto the commits of others (`NoPushAfterMove` holds).

Found by the model before the code was written, and fixed in the design:

- A worker that died after its push and before the fix went up left the upper PRs without the fix: the worker that came after it found nothing to push, and so skipped "Propagating to stacked PRs" (`FixGoesUp`). A worker whose record has `lost` now goes up in any case.
- When such a next worker stopped because someone pushed, and the CI failure it had was of the old commit, nothing was left to do again, so the record went, and with it the only sign that a fix still had to go up (`FixGoesUp`). A record with `lost` now stays.
- `heads.json` was written after the lock under which the precheck queues a PR again. `next` of another session could take the lock in between and start the worker on the old head (`OneStopPerPush`). `heads.json` now comes first.

Until `check_workers` and `unrouted_events` came, `LiveCrash` broke `ConflictNotLeft`: a run that died after `next` left a record that said `running` forever, and one that died after its claim lost its events. `NoReconcile` and `NoKeepUnrouted` show both paths.

Until `state.py ack-event` came, `route` itself marked an event as routed and removed an expired hold, so a run that died before it told the owner lost the notice. The model had this under "Left out". `NoAckAfterTelling` shows the path.

Until `route` had `wait`, it sent an event to a running worker that had no dispatch yet, so an agent that ran `ack-event` or `finish` without telling anyone lost it. The model did not tell such a worker from another one. `NoWaitForDispatch` shows the path.

## Code map and coverage

The header of each `.tla` file maps each action to the code. Code that the models cover, in `orca/automations/crazy-diamond/`:

- `scripts/precheck.py`: `run` and the parts of it that `jobs.py` also uses, `read_all`, `settle`, `save`, `find_work`, and `remove_given_up` (the order of `write_heads`, `workers.json`, `pending.json`, and `seen.json`; `startable`), `agent_works`, `busy`
- `scripts/jobs.py`: `find_jobs`, `take`, `_take`, `Work.left`, `Work.save`, `Work.save_seen`, and which jobs of a PR `jobs_of` calls ready
- `scripts/pr_events.py`: `plan` (the deferral of a held PR's conflict), `expired_holds`
- `scripts/pr_heads.py`: `track_heads`
- `scripts/worker_queue.py`: `check_workers`, `queue_again`, `add_event`, `still_stands`, `queue_moved`, `without_run`
- `scripts/outlook.py`: `recording`, `pending_events`, `unrouted_events`, `given_up`, `Outlook.coming_work`, `start_blocker`, and `queue`
- `scripts/pr_holds.py`: `blocked`, `hold_matches`
- `scripts/state_writer.py`: `locked`
- `scripts/state.py`: `claim`, `route` and `destination` (the queue, the running worker, `wait`, and `hold_expired`), `ack_event`, `next_worker` and `ready_prs`, `started`, `done`, `hold`, `release`, `finish`, and `main` (which commands take the lock)
- `skills/crazy-diamond/SKILL.md`: step 2 (`ack-event` only after the owner or the worker was told, and `wait`), step 3 (start one worker per `next`), step 4 (`started` first, the start check, no pull and push again, and "Propagating to stacked PRs"), step 5 (`done`, with `--moved`, then `next`)
- `orca/lib/`: `locked_files.holding`, `pr_stack.below` and `WAIT_LIMIT`, `worker_runs.ask_orca`, `check`, and `without_report`. The stack model also has `machine_gate.ask_for_worker`, as one bit that keeps `next` and the precheck from starting a worker. `CrazyDiamond.tla` leaves that wait out: there it is only a later `next`, which each of its steps may already be

The first line of `sync.txt` is the sync commit: the models describe the covered code at it. Every config last ran with the models as they describe that commit. Move the sync commit forward in each change to a model, and otherwise only after you confirm that the models still describe the code at the new commit. The other lines are the files and folders that `.github/scripts/model-drift.sh` compares each week ([how](../../../dev/ci.md#when-a-tla-model-falls-behind-its-code)); change them when covered code moves.

```bash
sync=.agents/skills/crazy-diamond-dispatch/sync.txt
git log --oneline "$(head -n 1 $sync)..HEAD" -- $(tail -n +2 $sync)
```

Every commit this prints may need the model updated.

## A real bug or a modeling error

When a verdict changes, replay the path against the real code before you trust it. `orca/automations/crazy-diamond/tests/test_crazy_diamond.py` runs the real scripts against a fake `gh`, and `test_stack_order.py` beside it also against a fake `orca`. In a scratch test, take one step per action:

- `BaseMoves`, `OtherPush`, `HolderPush`, and `WorkerPush` are `self.set_prs(pr_node(..., sha=..., mergeable=...))`.
- `Tick` is backdating `until` in `holds.json`, as the `HoldExpiry` tests do.
- `Scan` is `self.run_script("jobs.py", "scan")`, and `Take` the same with `"take", <id>`, as in `test_jobs.py`. `ScanRead` and `ScanWrite` are one scan in which `pr_search.confirm_missing` is patched to run the steps in between.
- `PLook` and `PRead` are one precheck with an old `pending.json`; `Race.precheck_while` in `test_state_writer.py` runs a step between them, and `os.utime` makes a file old.
- `PRead` and `PWriteSeen` are one `self.precheck()`. A crash between them is not reachable from a test; write `pending.json` and leave `seen.json` as it was.
- `Claim`, `Route`, `Ack`, `Next`, `WorkerStarted`, `Done`, and `Finish` are `self.run_script("state.py", "claim" | "route" | "ack-event" | "next" | "started" | "done" | "finish", ...)`.
- `GiveUp` is one `self.precheck()` after `ended_at` and `asked_at`, or `started_at`, in `workers.json` are backdated. `WrongEnd` and `TakeBack` are one each while the fake `orca` says that the worker ended, and then that it lives. The `LostWorkers` tests do both.
- `Hold` and `HolderRelease` are `self.run_script("state.py", "hold" | "release", REPO, target, ...)`.

If the real code does not do what the path says, the model is wrong until you prove otherwise. Fix the model, not the property.

## Changing the model

- Change the model when the code changes. Never weaken a property or a bound to make a rule hold.
- An intended fix turns a `breaks` row into `holds`. Edit `expected.tsv` in the same change, and say which path the fix closes.
- A new guard gets a constant and a config that sets it to `FALSE`, so that `check.sh` shows the rule it keeps breaking.

## Left out

- Of dark-factory: what it does with the answer of a scan. The model lets it hand out every job of the PR that may start, together, at any time after the scan that named it ended, and no job again before an answer to a later question (`core/handed.blood`). That it takes some jobs and leaves others, or a job of another PR, is left to `test_jobs.py`, and so are the order and the room it keeps (`core/plan.blood`). `CrazyDiamondStack.tla` has no dark-factory: a queued PR that `chosen.json` does not name is to the others like one whose `next` comes later, and that it comes at all is up to dark-factory.
- A `take` or a scan reads GitHub and `seen.json` in one step. The code reads GitHub first, and `take` holds the lock while it writes, where the model lets others act between its `pending.json` and its `seen.json`.
- A `take` for a stop or wrong columns alone (`_take_files`), which moves the events that nobody claimed into a `processing.json` that looks abandoned. That it loses none is left to `Stops` in `test_jobs.py`.
- A precheck in a bot that dark-factory runs, as when an agent's `claim` is refused. It deletes `chosen.json` and decides itself. That the two go on from each other's files is left to `BackToThePrecheck` in `test_jobs.py`.
- Only conflicts. CI failures and comments take the same deferral path in `plan`. That a CI failure waits for the other checks of its head, for `WAIT_LIMIT` at most, and that a CI failure or a verifier finding of an old commit goes when its worker stopped at a moved head, are left to the tests. So is that a CI failure on a worker's own push waits for the end of that worker, and that an upper PR waits while GitHub works out whether the lower one has a conflict. `CrazyDiamondStack.tla` has several PRs, but takes the start of a worker as one step and has no round limit, no two PRs from one branch, and no change that waits before it is queued. A PR at its round limit is to the others what a held PR is. The tests cover these.
- A worker that hangs does so before its first push. One that hangs while it works on a PR above lets its hold run out after 30 minutes, and then only git's refusal of its push keeps it off a second worker's branch.
- How long a wrong word of Orca lasts. `CrazyDiamond.tla` lets Orca say of a worker that works that it ended, once, and takes it for granted that Orca says so for less than the 10 minutes of the grace. When the last answer, from after the grace, is still wrong, the worker is given up although it works, and a second one can start. The grace is time on the clock: when the computer stands still for longer than what is left of it, the first answer after that decides. That worker's check of the head, and git's refusal of a push, are what is left.
- A worker that stopped without a report and whose terminal is still open. Orca says that it lives, so only an agent that sees it (`done` without `--head-sha`) ends its record. The models take such a worker for a dead one that is given up in time, and take the agent to be right that it stopped. That a precheck which began before the agent saw the end leaves the record to the next one, because it may have read an older head, is left to `LostWorkers` in `test_stack_order.py`.
- When Orca could say nothing about a worker for 6 hours, `worker_runs.check` gives up a worker that may still be alive, and a second one can start. That worker's check of the head, and git's refusal of a push, are what is left.
- The precheck writes `pending.json` first and removes the old `processing.json` after `seen.json`. The model takes both as one step. After a crash in between, `claim` refuses until a later precheck has put the unrouted events of the old `processing.json` in `pending.json` and removed it.
- `route` that dies after it queued the event and before it marked it `routed` gives the event out twice. The second worker finds nothing to do.
- Holds by branch glob: a glob that matches the PR is the same hold as its number. Matching is left to the tests.
- The worker's `git fetch` and compare, and git's refusal of a push that is not a fast-forward, are one step each.
- What a handoff to a running worker tells it. The model has one kind of change, which any worker on the PR handles, so it only checks that such an event waits for its `ack-event` and is routed again when the record went meanwhile. That a handoff nobody sent comes again, and so do the notices to the owner other than `hold_expired`, is left to `orca/automations/crazy-diamond/tests/test_told_events.py`.
- A worker that ends after the handoff was sent and before it read it. `ack-event` cannot know that, and `done` then takes the event away with the record.
- An agent that could not tell of an event and so does not run `finish`. To the precheck it is a session that died. Only the end of one whose event still waits for a dispatch is a step of its own (`LeaveOpen`).
- Which conflicts the record of a starting worker had before `next`. `route` answers `queue` for those and `wait` for the others, and the model lets either happen to each. That none is lost in the wrong one is left to `WhileAWorkerStarts` in `test_told_events.py`.
- `finish` refuses while an event in `processing.json` is not marked routed. In the model a session runs it only when it has none left.
- The hold-taker stops working when its end time passes. A taker that works on past it, without holding again, can overlap a worker. The model does not cover a hold-taker that never holds.
- How old `pending.json` and `processing.json` are. A precheck runs beside an agent that lives `MaxLong` times, at any moment, and only the `MaxLong` configs have one. An agent that touches `processing.json` while such a precheck reads GitHub is taken as one that touched it before. The code merges the events of an old `pending.json` by key, so a `hold_expired` event can appear twice in one claim; `route` tells the owner once either way.
- A command that cannot get `state.lock` within 10 seconds (`LockBusy`) changes nothing, and the agent runs it again, up to 3 times. An agent that stops after that is a session that dies.
- `route` of an event that is not in `processing.json` exits 1 and changes nothing. When the file is another session's and has the event too, the model lets `route` find it or not. When the file is the session's own, `route` finds the event also after another session routed it, and the PR is queued a second time if its first worker is done. The second worker finds nothing to do.
- The precheck runs every minute it is not busy, and two prechecks never run at once. The agent's manual precheck (step 0 of the crazy-diamond skill) is not modeled.
- Orca items, the agent's messages, `orca orchestration` mail, and GitHub's own `mergeable` delays (`UNKNOWN`) are not in the model. While it is `UNKNOWN`, a record that a worker left at a moved head keeps its conflict, and the next worker looks again.
- That a worker says in its report that the head moved, and that the agent passes `--moved` for it, are steps of the skill. The model takes both as done.
- A worker that stops at a moved head takes back its own unpushed commits, so that the next worker in the same worktree does not push them. The model has no worktrees.
- That `next` starts no worker while a precheck has not read what the last one pushed (`round_counts.push_unread`), for 5 minutes at most. The model lets `next` start one at once, or later, so it has more orders than the code and none less. That the code waits, that what an old read says of the head waits for the next one, and that a CI failure of an earlier commit leaves the queue (`worker_queue.drop_old_failures`), are left to `orca/automations/crazy-diamond/tests/test_old_reads.py`.
- `rounds.json`, the round limits, and `round_counts.py`. A limit only keeps a worker from starting, so it breaks no rule of `CrazyDiamond.tla`. That the rounds stay when a worker ends while the precheck reads GitHub, and that a push by a person resets them, is left to `orca/automations/crazy-diamond/tests/test_old_reads.py`.
- `outlook.json`, which crazy-diamond writes for moody-blues and never reads, so it decides no start of a worker. That it never hides work, also when a process is killed before any of its writes, is left to `KilledAtAnyPoint` in `orca/automations/crazy-diamond/tests/test_outlook.py`.
- `reports.json` and `reports.lock`, for the pages in Notion. They decide no start of a worker. `send_reports.py` takes `state.lock` for one read or write at a time, and no process takes `reports.lock` while it holds `state.lock`.
- The worker that a merged PR gets for the suggestions left on it (`merged_suggestions.py`, the action `open_issues`). It pushes nothing and nobody else works on that branch, so it breaks no rule of the two models. Its record goes through `route`, `next`, `started`, `done`, and `check_workers` like any other, and `worker_queue.live_workers` keeps it although `seen.json` has forgotten the PR. That it is not lost when a precheck dies, counts toward the limit, and comes back when its worker is lost, is left to `orca/automations/crazy-diamond/tests/test_merged_suggestions.py`.
- `issues.json` and `issues.lock`, for the issues that worker decided on. They decide no start of a worker. `suggestion_issues.py` takes `state.lock` for one read or write at a time, never while it talks to GitHub. That a finding gets one issue, also when the script dies before any of its writes, is left to `test_suggestion_issues.py` beside it.
- What a worker writes on GitHub other than a push (the "Replies" rules in step 4) is not in the model. Two workers never post to one PR at once because `OneWorker` holds, and a worker that repeats a post skips it by the reply's hidden mark, which is per comment and needs no dispatch state.
- Bounds of one PR: 2 moves (1 in `Crash`, `Renew`, `Overlap`, and the `MaxLong` configs), 2 sessions, 1 crash of a session or worker, 1 precheck crash, 2 holds, 6 minutes, and 2 lost workers and 2 stops at a moved head in a row instead of 3. Bounds of a stack: 4 PRs, 1 dead worker, 1 hung worker, 1 stop at a moved head, 1 hold.
