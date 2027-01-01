---
name: dark-factory-jobs
description: dark-factory が仕事を渡して報告を受け取る決まりで、仕事が消えないか、古い回の報告が新しい回を終わらせないか、同じ PR に2人が入らないかを、落ちた worker・二重や遅れた報告・質問と答え・途中で増えた inputs・重なった scan との全部の順番について、TLA+ のモデルと TLC で確かめる。apps/dark-factory/ の job next、job report、work.json、質問の記録、scan の答えの保存、落ちた仕事の戻し方を作るときと変えたときに使う。
---

# dark-factory jobs

`DarkFactoryJobs.tla` models how dark-factory hands out jobs (`job next`), takes reports about them (`job report`), and gives the results to the `scan` of a station. Workers die, reports come twice or late, live workers are taken for dead, questions wait for the owner, and inputs arrive at any time. TLC checks every order of these steps within the bounds of each config in `configs/`.

The model came before the code. `job report`, the rules for `work.json`, the scan that gets the results, and the server's look at lost runs and at the items of questions are in `apps/dark-factory/` now. For the rest, the table "What the code has to do" is the specification. "Code map and coverage" says which part has code.

## Run

```bash
./dev/remote-run.sh tla dark-factory-jobs                        # every config, on GitHub, for pushed commits
.agents/skills/dark-factory-jobs/check.sh                        # every config, here
.agents/skills/dark-factory-jobs/check.sh Base TakesBackBlind    # some configs
```

`check.sh` works as the one in `harvest-status-writes` does: it prints the shortest path of each broken rule and compares every verdict with `expected.tsv`. TLC gets one worker, 1 GB, and `nice`. Read a result with the `/statechart` skill.

## Rules

| Rule | In one sentence | The harm when it breaks |
|---|---|---|
| `NoWorkLost` | Every input, and every answer of the owner, ends with a worker that did it and a station that knows, or with a question that the owner has not answered or closed without an answer | A job disappears, and nobody hears of it |
| `OnlyOwnReport` | A report changes only the record of its own run | A late `done` of an old run ends a new run that has not finished |
| `OneOnPr` | At most one run is `handed` or `working` on a pull request | Two workers get the same pull request |
| `WritesAlone` | A worker that gets exit code 0 right before a push has the only run on the pull request | Two workers push over each other |
| `ResultReaches` | A `done` that was taken stays in `work.json` until a scan was given it | The result is thrown away, and the work is done again |
| `ResultOnce` | The station counts the result of a run once | One failure counts as two |
| `AnswerKept` | The record of an answered question goes only after a `done` with the answer | The owner's answer is thrown away |
| `OpenHasRecord` | An item that waits for the owner has a record in `work.json`, or the record of its run is still there and leads to it | The owner answers, nobody reads it, and nobody can tell |
| `LeftAlone` | Once the record says that the owner closed a question without an answer, no new run gets its inputs | The owner is asked the same thing again |
| `OverEnds` | A question whose inputs are all settled ends, unless the owner answered it: its item closes, and its record goes | The owner is asked about work that is over |
| `StopsAtLimit` | The same inputs go out at most 3 times before the owner is asked | A job that always fails runs for ever |
| `RunsSuffice` | The config has enough run numbers | None: it shows that the bound on runs hides no path |

`NoWorkLost` and `OverEnds` assume weak fairness for the server, for `job next`, and for a live worker: each does a step that it can do. Inputs, questions, answers, and faults never have to happen. An input that goes away by itself, such as a check of an old commit, needs nobody any more.

## Configs and bounds

`Limit` is 3 everywhere, as in the design.

| Config | Jobs | Inputs for each job | Dead or failed runs | Live runs taken for lost | Late reports | Questions | Dead scans | Inputs that go away |
|---|---|---|---|---|---|---|---|---|
| `Base` | 1 | 2 | 1 | 1 | 1 | 1 | 1 | 1 |
| `Longer` | 1 | 2 | 2 | 1 | 2 | 2 | 1 | 0 |
| `TwoJobs` | 2 on one pull request | 1 | 1 | 1 | 1 | 1 | 0 | 1 |
| `TwoJobsLonger` | 2 on one pull request | 2 | 0 | 1 | 0 | 1 | 0 | 0 |
| `Stops` | 1 | 2 | 4 | 0 | 1 | 0 | 0 | 0 |

Every rule holds in these. The largest is `Longer`: give it an hour or more on GitHub. `TwoJobsLonger` takes about 28 minutes. With a dead run as well, it did not finish in 12 minutes. `Base` has 1,592,485 states and `TwoJobs` has 1,106,211, and each takes about 6 minutes. Each other config takes less than a minute.

Each of the others takes one rule out of the design, to prove that the model notices. `AskedLeftOut` takes out two: it also counts the inputs of a closed question as asked, as the design did when the model found that hole. Now that they go out again, `NoWorkLost` holds without the rule of `AskedLeftOut` too.

| Config | The rule taken out | Breaks |
|---|---|---|
| `SettlesAtHandOut` | The station settles an input only when it gets a `done` with it. The stations of today settle it when they hand it out | `NoWorkLost` |
| `CountsFromOne` | No run number is used twice | `OnlyOwnReport`, `WritesAlone` |
| `NoPrCheck` | `job next` starts no job on a pull request where another one is at work | `OneOnPr`, `WritesAlone` |
| `TakesBackBlind` | A run that was taken for lost goes on only while no other job has its pull request | `OneOnPr`, `WritesAlone` |
| `AskedLeftOut` | A run that starts while a question is open also gets the inputs of that question | `NoWorkLost` |
| `ClosedStaysAsked` | The inputs of a closed question go out again when the run that closed it does not settle them | `NoWorkLost` |
| `WorkerCloses` | The server writes down that an item was closed. Without the rule, only a run of the job does, and it may die first | `NoWorkLost` |
| `DropsAllResults` | A scan removes only the results and the questions that it was given | `ResultReaches`, `AnswerKept`, `StopsAtLimit` |
| `HandsOutUnseen` | The job of a run that was lost or failed goes out again only after the server looked in Orca for a question of that run | `OpenHasRecord`, `AnswerKept`, `NoWorkLost`, `OverEnds` |
| `AsksAgain` | The inputs of a question that the owner closed without an answer stay back | `LeftAlone` |
| `LeavesItemOpen` | `job next` closes the item of a question that is over before it removes the record | `OpenHasRecord`, `AnswerKept`, `NoWorkLost`, `OverEnds` |
| `ClosesBlind` | `job next` keeps the record when the owner answered before the item was closed | `AnswerKept`, `NoWorkLost` |
| `CountsTwice` | The station remembers the runs whose result it has | `ResultOnce` |
| `NoLimit` | `job next` stops after 3 lost or failed runs | `StopsAtLimit` |

`DropsAllResults` leaves out `NoWorkLost`, `OverEnds`, and `RunsSuffice`: work that is done again and again uses up the run numbers.

## What the model found in the design

- **A lost run could come back beside another job.** The design took a late `started` or `working` of a lost run as long as the same job had no newer run. Job A is taken for lost, job B gets the pull request, and then A reports `working`. Both are at work and both may push (`TakesBackBlind`). Such a report now gets exit code 3 while another job is at work on the pull request.
- **Inputs of an open question could stay for ever.** The design did not say which inputs a new run gets while a question about the same job is open. Suppose that it gets only the new ones, closes the old question, and reports `done`. The old inputs stay hidden behind a question that nobody can answer (`AskedLeftOut`). The new run now gets all inputs of the job.
- **Inputs of a closed question could stay for ever.** The design counted them as asked, as those of an open question. Suppose that a run closes the question and dies, and the new input that it was started for goes away by itself. What is left is only in the closed question, so no worker gets it, and the owner has nothing to answer (`ClosedStaysAsked`). Only an open question, and one whose answer is not settled, now keep their inputs back.
- **A closed item could stay open in the record.** The design did not say who writes down that a run closed an item. Suppose that the run does it, and dies after it closed the item. The record still says open, so the inputs of the question wait for the owner, who sees only a closed item. When the new input goes away by itself as well, no worker gets the rest (`WorkerCloses`). The model had missed this, because it closed the item and changed the record in one step. Now the server reads the item and corrects the record.
- **A question could lose its record while its item was open.** The run that gets all inputs should close the older question, but it may forget. Once it had done everything, the server removed only the record, and the owner still saw an open item. An answer there reached nobody (`LeavesItemOpen`). Now `job next` closes the item first, and an answer that came before that keeps the record (`ClosesBlind`).
- **A question could be open while no record knew it.** A worker makes the item first and reports `asking` with its number after that. When it died in between, the job went out again, and an answer on the item reached nobody (`HandsOutUnseen`). The model had missed this, because it made the item and the record in one step. Now each item links its run, and the server looks for it before the job goes out again.
- **The owner was asked again what they wanted left alone.** The model let only a worker or `job next` close an item, and the inputs of each closed question went out again. An owner who closes an item without an answer wants nothing done (`AsksAgain`). Now the record says who closed it.

## What the code has to do

Each row is one action of the model. `job next` and `job report` each read and write `work.json` under one lock, and so does the server when it saves the answer of a scan.

| Action | What it stands for |
|---|---|
| `ScanWrites` | A scan starts: it gets the `done` records and the questions as they are now. The station settles the inputs of each `done` and answers with the inputs of each job that are not settled. While a question is open, a job is in the answer only when it has an input that is not in the question. A closed question keeps nothing back. Whether a question is open, closed, or answered is what its record says |
| `ScanSaved` | The server saves the answer. It removes the `done` records that this scan was given, and the questions whose answer is settled. It only reads Orca, so it marks an unanswered question whose inputs are all settled as over, and leaves its record and its item to `job next`. A question that was answered during the scan stays, and one that `job next` removed during the scan does not come back |
| `ScanDies` | The station wrote its memory, and the answer was never saved. The same results come again |
| `ReadItem` | The server reads the item of each question in Orca, and corrects the record. An item with an answer makes the question answered, also one that is marked as over. An item that a run closed without an answer makes it closed, and one that the owner closed makes it left. Who closed it is in the event of the item that did. When no event says it, or Orca closed the item by itself, it counts as closed by a run: the owner may then be asked twice, which they see, and the other way round work would end that nobody misses. The server does this whether or not the run that closed the item still lives |
| `Look` | The server finds a run that is lost or failed, and lists the items of its bot that link `<folder of the box>/work.json#<run>`, also the closed ones. An item with a question gets the record that `asking` makes, and the run is over. Without one, the record says so, and the job may go out again. While Orca gives no answer, nothing is written, and the job waits |
| `HandOut` | `job next` hands out a job, with a new run number. It looks at the records, because the answer of the scan may be older: no `handed`, `working`, or `done` record of the job, no other job at work on the pull request, and an input that is in no open question of the job and in no answered one whose answer is not settled. A question that a run closed does not count. The inputs of one that the owner closed without an answer stay back for good, and the new run does not get them either. An input that no earlier run of the record had sets the count of failures to 0 |
| `CloseItem` | `job next` takes a question that is marked as over and reads its item again. With an answer, the item and the record stay, and the next scan after `ReadItem` gets the answer. Without one, it writes the reason on the item and closes it. When that fails, the record stays, and the next `job next` tries again |
| `DropRecord` | `job next` reads the item once more after it closed it, because an answer may have come in between. It removes the record only when the item is closed without an answer. An answer from before the item was closed still counts, and the record stays for it. When `job next` dies between the two actions, the server does this one the next time that it reads the item |
| `More`, `Ack` | `more` of `job next`: the worker gets the new inputs, and a later `working --inputs` writes them down and sets the count to 0. In between, `more` shows them again. `done` names the inputs that the worker handled, so one that it never got comes back |
| `Start`, `Write` | `started`, and `working` right before a push or a reply. They bring a lost run back, and take its failure off the count, when the record is still that of the run and no other job is at work on the pull request |
| `MakeItem` | A run asks the owner: it reports `working`, and after a 0 it makes the item, with the link that `Look` needs. Without that `working`, a run that was taken for lost could make an item that nobody looks for any more |
| `Done`, `Ask`, `Fail` | `done`, `asking`, `failed`. A lost run may still report each of them. A run that made an item reports `asking` or `failed`, and never `done` |
| `Again` | A report of a run that is over. The same one again gets 0 and changes nothing. Any other one gets 3, so the first end of a run stays. After a run was taken for lost, its first report counts. After `Look` found its item, `asking` gets 0 and any other report 3 |
| `Close` | A run closes the item of an older question of its job. It does not write that in the record: `ReadItem` does, and from then on the inputs of the question go out again when the run does not settle them. The record stays until the inputs are settled. When the run leaves the item open, `CloseItem` closes it then |
| `GoAway` | No command: an input is no longer there when the next scan looks |
| `LostDead`, `LostAlive` | The server takes a run for lost, rightly or wrongly |
| `TellOwner` | After 3 lost or failed runs, the owner gets one question |

A worker that gets a 3 stops and writes nothing.

## Code map and coverage

The table shows which functions stand for which actions, as of the commit on the first line of `sync.txt`. The paths start in `apps/dark-factory/src/`, and `lib/station.py` is in `apps/dark-factory/`.

The code of the three scan actions is for the stations that are called for each box (`per_box` in their traits). No station in `commands/stations.blood` is one yet, so only tests run this code. The server already runs `watch_work` for every box, but only tests put a job into `work.json`, so it finds none there.

| Action | Code |
|---|---|
| `Start`, `Write`, `Ack`, `Done`, `Ask`, `Fail`, `Again` | `Work.report` in `core/work.blood`. `ReportOrder.parse` in `core/report.blood` reads the arguments. `job_report` in `commands/report.blood` holds the lock and returns the exit code. For a lost run that comes back, `Work.report` looks for another job on the pull request in `work.json`. Before it, `job_report` looks with `at_work_on` in `core/plan.blood`, which also sees the jobs of the stations of today |
| `ScanWrites` | `Home.tell` in `outside/calls.blood` reads `work.json` once. From that, `Station.call` in `core/calls.blood` makes what the station is told, and `Work.heard_by` in `core/record.blood` notes what may go afterward. `Home.scan_box` in `outside/calls.blood` runs the scan. `Finished.new` in `lib/station.py` gives the station the runs that it has not counted yet. The station is told whether the item of a question is open and what the owner said, and shows an answer as the input `answer:<item>`. It also names a job whose inputs are all in an open question: `Work.standing` keeps that one back, and not the answer of the scan |
| `ScanSaved` | `save_scan` in `commands/visit.blood`, under the lock. `BoxJobs.with` in `core/job.blood` takes in the answer, and `Work.let_go` in `core/record.blood` removes the results and questions that the scan was given. A question with an answer in the record stays until a `done` has the answer. A question without one whose inputs are all settled stays too, with no inputs, and that marks it as over. See `CloseItem` |
| `ScanDies` | `scan_once` in `commands/visit.blood`. After a scan that failed it saves only the failure, and `work.json` stays as it is. `save_scan` writes the answer before `work.json`. When the server dies in between, the answer is saved and the same results still come again. `Work.standing` holds their jobs back until then |
| `HandOut` | Each time the boxes are read, `Job.with_record` in `core/record.blood` looks whether the job is at work in any box, and asks `Work.standing` in `core/work.blood` whether it may go out. `Pass.pr_obstacle` in `core/plan.blood` looks for another job on the pull request, also among the runs in `work.json`. Under the same lock, `give_out` in `commands/job.blood` then writes the run with `Work.give` in `core/handout.blood`, which calls `Work.hand_out` in `core/work.blood`, and with `new_run` in `outside/work_files.blood`. For the jobs of today, `hand_out` in `commands/job.blood` works with `handed.json` (`settle` in `core/handed.blood`) |
| `More` | `more_of` in `core/handout.blood`. A job without a worker gets them only in the chat that started it |
| `LostDead`, `LostAlive` | `JobRun.state_at` in `core/work.blood` for a run that did not start in 15 minutes. For one that did, `watch_work` in `commands/watch_work.blood` asks Orca about its worker or chat, `signs_after` in `core/lost.blood` keeps since when it ended or Orca says nothing, and `Work.learn` there writes that it is lost. `record_news` in `commands/watch_work.blood` holds the lock |
| `ReadItem` | `watch_work` in `commands/watch_work.blood` reads the item of each question in Orca, and `Work.learn` in `core/lost.blood` writes down whether it is open and what the owner said, also on a closed item. `Work.standing` then keeps the inputs of a question back only while it is open or has an answer. `closed_by_owner` in `core/lost.blood` tells who closed the item, and `Work.wanted` in `core/work.blood` leaves out the inputs that the owner wants left alone |
| `Look` | `left_by` in `commands/watch_work.blood` asks Orca for the items that link a lost or failed run, with `questions_with` in `outside/orca.blood`, and `Work.take_over` in `core/lost.blood` writes them down as if the run had reported `asking`. Until Orca answers, `Work.standing` gives `Unknown`, and the job does not go out |
| `CloseItem` | `close_questions` in `commands/end_question.blood`, which `tend` in `commands/stuck.blood` calls in `job next`. It reads the item again right before it closes it, and leaves one with an answer open |
| `DropRecord` | `Work.learn_of_item` in `core/lost.blood`, when the item of a question that is over was read as closed without an answer |
| `MakeItem` | The run makes the item in Orca itself. `Handout.text` in `core/handout.blood` tells it to report `working` first, and to link the item to its run as `Home.question_link` in `outside/work_files.blood` writes the link |
| `Close` | None. The run closes the item in Orca itself, and the record says so after `ReadItem` |
| `TellOwner` | None. After 3 lost or failed runs, `Job.with_record` shows the job as blocked, and nobody asks the owner |

The other lines of `sync.txt` are the files that hold this code. When one of them changes, the weekly check ([how](../../../dev/ci.md#when-a-tla-model-falls-behind-its-code)) opens an issue. A change to any other file opens none, so `sync.txt` names no folder: most files in those folders have nothing to do with the jobs, such as the watch over CI.

A pull request that puts code for an action into a file that is not in `sync.txt` adds the file there, and leaves the first line as it is. A path that is not on `main` makes the check fail, so add none before its file exists.

In the pull request for an issue of the check:

1. Compare each row of "What the code has to do" with the code.
2. Correct the table above.
3. Correct the files in `sync.txt`.
4. Move the sync commit forward. When the change was only to something in "Left out", such as the order of jobs, this is all there is to do.

```bash
sync=.agents/skills/dark-factory-jobs/sync.txt
git log --oneline "$(head -n 1 $sync)..HEAD" -- $(tail -n +2 $sync)
```

When a verdict changes, replay the path with the real commands before you trust it. Change the model when the code changes, and never weaken a rule or a bound to make a rule hold. A new guard gets a constant and a config that sets it to `FALSE`.

## Left out

- **The seconds between the last `working` and the push.** `Write` takes both as one step. In the code, the server can take the run for lost and hand out the next one in between, and then two workers push. What is left is the push itself: it must be refused when the head of the pull request has moved. A reply has no such check, so it can come twice.
- **The seconds between that `working` and the item.** `MakeItem` takes both as one step. When the server takes the run for lost, looks, and hands out the next one in between, the item is open and no record knows it. The same happens when a worker makes the item without the `working`, or without the link. The job itself comes back.
- Whether an item that the owner answered is closed after a run handled the answer. In the model it waits for nobody from the answer on.
- A `work.json` that cannot be read. In the model a command always knows who is at work. In the code, `Pass.pr_obstacle` then starts no job that changes a pull request of the repository of that box, from any station or box, until the file can be read.
- An item that the owner opens again. In the code the record follows the item, so the question is open again.
- The record of a question that the owner closed without an answer stays until a run settles its inputs. When they go away by themselves, as those of a merged pull request, nothing removes it. The same holds for an open question and its item.
- Time: 15 minutes to start, 10 minutes of grace, 60 minutes until a quiet chat counts as ended, 6 hours in which Orca says nothing, 10 minutes after `failed`, and the age at which an answer is too old. In the model each may pass at any moment.
- What the owner chooses after 3 lost or failed runs.
- The order of jobs, `below`, jobs that only read a pull request, the limit on workers, paused boxes, settings, notes, and `hold`.
- Two scans of one station at once. The server starts the next one after the last one ended.
- An input that goes away in a job that fails 4 times or more. A new input sets the count of failures to 0. When it then goes away, the older inputs alone go out again, a fourth time in all, so `StopsAtLimit` breaks when `Stops` has an input that goes away.
- Bounds: 2 jobs, 2 inputs for each job, and the faults in the table. A rule that holds under a config holds only within its bounds.
