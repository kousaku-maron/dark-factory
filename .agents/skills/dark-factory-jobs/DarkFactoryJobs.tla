-------------------------- MODULE DarkFactoryJobs --------------------------
(***************************************************************************)
(* How dark-factory hands out jobs and takes reports about them: job next, *)
(* job report, job show, the scan of a station, and the questions to the   *)
(* owner. The model came before the code. SKILL.md maps each action to the *)
(* rule that the code has to follow.                                       *)
(*                                                                         *)
(* Each command reads and writes work.json under one lock, so it is one    *)
(* step here. A scan is two steps, because reports arrive while the        *)
(* station runs. Time is not in the model: a limit such as 15 minutes may  *)
(* pass at any moment.                                                     *)
(***************************************************************************)
EXTENDS Integers, FiniteSets

CONSTANTS
    Jobs,           \* job ids, such as {1, 2}
    SamePr,         \* TRUE: all jobs change one pull request. FALSE: each has its own
    PerJob,         \* how many inputs arrive for each job
    MaxRuns,        \* numbers for runs. RunsSuffice shows that no run is missing
    Limit,          \* runs in a row that end as lost or failed before the owner is asked
    MaxFaults,      \* workers or chats that die, or report `failed`
    MaxWrong,       \* live runs that the server takes for dead
    MaxLate,        \* reports that arrive once more, or late, after their worker ended
    MaxAsks,        \* questions to the owner
    MaxScanDies,    \* scans that die after the station wrote its memory
    MaxGone,        \* inputs that go away by themselves
    \* Rules of the design. Each FALSE removes one.
    DoneSettles,    \* the station settles an input when it gets a `done` with it. FALSE: when it is handed out
    FreshRun,       \* no run number is used twice. FALSE: a job whose record is gone counts from 1 again
    OnePerPr,       \* job next looks whether another job is at work on the pull request
    TakeBackLooks,  \* so does `started` or `working` of a run that was taken for lost
    RunTakesAsked,  \* a run that starts while a question is open also gets the inputs of that question
    ClosedGoesOut,  \* the inputs of a closed question go out again. FALSE: they count as asked, as those of an open one
    ServerCloses,   \* the server writes down that an item was closed. FALSE: only a run of its job does, while it works
    KeepNew,        \* a scan removes only the results and questions that it was given. FALSE: all that are over
    RunSeen,        \* the station remembers the runs whose result it has
    Stops,          \* job next stops at Limit
    ClosesItem,     \* job next closes the item of a question that is over before it removes the record
    LooksAgain,     \* and keeps the record when the owner answered before the item was closed
    LooksForItem,   \* job next waits until the server looked in Orca for a question of the run that was lost or failed
    LeftCounts      \* a question that the owner closed without an answer keeps its inputs back. FALSE: they go out again

VARIABLES
    arrived,        \* inputs that exist outside, such as a failed check
    gone,           \* inputs that existed, and went away before the station settled them
    settled,        \* the memory of the station: inputs that are over
    counted,        \* the memory of the station: runs whose result it has
    offer,          \* the saved answer of the last scan: the inputs of each job, {} when the job is not in it
    scan,           \* the scan under way
    rec,            \* work.json, `runs`: the record of each job
    q,              \* work.json, `questions`: the record of the question of each run. It may be behind the item
    item,           \* the item of that question in Orca, as the owner sees it
    w,              \* the worker or chat of each run, as it is in fact
    nrun, faults, wrong, late, asks, dies,
    bad             \* what went wrong, for the rules below

vars == <<arrived, gone, settled, counted, offer, scan, rec, q, item, w, nrun, faults, wrong, late, asks, dies, bad>>

Runs == 1..MaxRuns
\* An input is <<job, number>>. The answer to the question of run r is the input <<job, 100 + r>>, `answer:<item>`.
Inputs == Jobs \X (1..PerJob)
Ans(r) == <<w[r].j, 100 + r>>

NoRec == [run |-> 0, lab |-> 0, st |-> "none", ins |-> {}, tried |-> {}, fails |-> 0, told |-> FALSE, looked |-> FALSE]
NoWorker == [j |-> 0, lab |-> 0, st |-> "none", got |-> {}, has |-> {}]
NoScan == [on |-> FALSE, fin |-> {}, offers |-> [j \in Jobs |-> {}], over |-> {}]

AtWork(c) == c.st \in {"handed", "working"}
Alive(r) == w[r].st \in {"given", "works"}
PrFree(j) == \A k \in Jobs \ {j} : SamePr => ~AtWork(rec[k])

\* work.json has a record of the question. "open", "answered", "closed", and "left" are what the record says of the item:
\* a worker or job next closed it, or the owner did without an answer. It is "over" when a scan said that all its inputs
\* are settled.
HasRecord(r) == q[r] \in {"open", "answered", "closed", "left", "over"}
\* The question of run r has no record yet, and the record of the run leads to it: the run reports it, or the server looks.
ToCome(r) == w[r].j # 0 /\ rec[w[r].j].run = r
\* The inputs in the questions of job j whose records are in one of these states.
Asked(j, states) == UNION {w[r].has : r \in {s \in Runs : w[s].j = j /\ q[s] \in states}}
\* The states of a record without an answer whose inputs wait for the owner. A run that closes an item takes the inputs of
\* its question over, and they go out again when that run does not settle them. The owner who closes it wants them left alone.
Waiting == {"open"} \cup (IF ClosedGoesOut THEN {} ELSE {"closed"}) \cup (IF LeftCounts THEN {"left"} ELSE {})
\* What a run of job j may still get of the saved answer.
Wanted(j) == IF LeftCounts THEN offer[j] \ Asked(j, {"left"}) ELSE offer[j]

Init ==
    /\ arrived = {} /\ gone = {} /\ settled = {} /\ counted = {}
    /\ offer = [j \in Jobs |-> {}] /\ scan = NoScan
    /\ rec = [j \in Jobs |-> NoRec] /\ q = [r \in Runs |-> "none"]
    /\ item = [r \in Runs |-> "none"] /\ w = [r \in Runs |-> NoWorker]
    /\ nrun = 0 /\ faults = 0 /\ wrong = 0 /\ late = 0 /\ asks = 0 /\ dies = 0 /\ bad = {}

\* A check fails, someone comments, a new commit comes.
Arrive(i) ==
    /\ i \notin arrived \cup gone /\ arrived' = arrived \cup {i}
    /\ UNCHANGED <<gone, settled, counted, offer, scan, rec, q, item, w, nrun, faults, wrong, late, asks, dies, bad>>

\* An input goes away by itself, such as a check of a commit that is no longer the head. It does not come back. After
\* the station settled it, this changes nothing.
GoAway(i) ==
    /\ i \in arrived \ settled /\ Cardinality(gone) < MaxGone
    /\ arrived' = arrived \ {i} /\ gone' = gone \cup {i}
    /\ UNCHANGED <<settled, counted, offer, scan, rec, q, item, w, nrun, faults, wrong, late, asks, dies, bad>>

-----------------------------------------------------------------------------
\* scan: the station gets the finished runs and the questions, writes its memory, and answers with its jobs.
ScanWrites ==
    LET fin == {j \in Jobs : rec[j].st = "done"}
        runs == {rec[j].run : j \in fin}
        known == settled \cup UNION {rec[j].ins : j \in fin}
        open(j) == ({i \in arrived : i[1] = j} \cup {Ans(r) : r \in {s \in Runs : w[s].j = j /\ q[s] = "answered"}}) \ known
    IN
    /\ ~scan.on
    /\ settled' = known /\ counted' = counted \cup runs
    /\ bad' = IF ~RunSeen /\ runs \cap counted # {} THEN bad \cup {"twice"} ELSE bad
    /\ scan' = [on |-> TRUE, fin |-> runs,
                offers |-> [j \in Jobs |-> IF open(j) \subseteq Asked(j, Waiting) THEN {} ELSE open(j)],
                over |-> {r \in Runs : HasRecord(r) /\ IF q[r] = "answered" THEN Ans(r) \in known ELSE w[r].has \subseteq known}]
    /\ UNCHANGED <<arrived, gone, offer, rec, q, item, w, nrun, faults, wrong, late, asks, dies>>

\* The server saves the answer, and removes what the scan was given, under the lock. It only reads Orca, so it marks an
\* unanswered question as over, and job next closes the item. A question whose record got the answer meanwhile stays. One
\* that job next removed meanwhile does not come back.
ScanSaved ==
    LET goes(j) == rec[j].st = "done" /\ (KeepNew => rec[j].run \in scan.fin)
        after(r) == IF q[r] # "answered" THEN "over" ELSE IF KeepNew => Ans(r) \in settled THEN "gone" ELSE "answered"
    IN
    /\ scan.on /\ scan' = NoScan /\ offer' = scan.offers
    /\ rec' = [j \in Jobs |-> IF goes(j) THEN NoRec ELSE rec[j]]
    /\ q' = [r \in Runs |-> IF r \in scan.over /\ HasRecord(r) THEN after(r) ELSE q[r]]
    /\ bad' = IF \E j \in Jobs : goes(j) /\ rec[j].run \notin scan.fin THEN bad \cup {"dropped"} ELSE bad
    /\ UNCHANGED <<arrived, gone, settled, counted, item, w, nrun, faults, wrong, late, asks, dies>>

ScanDies ==
    /\ scan.on /\ dies < MaxScanDies
    /\ dies' = dies + 1 /\ scan' = NoScan
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, rec, q, item, w, nrun, faults, wrong, late, asks, bad>>

\* The server reads the item of a question, and writes down that it has an answer or who closed it without one. So
\* nothing depends on what the run that closed it could still do. Of a question that is over, only the answer matters.
ReadItem(r) ==
    /\ \/ q[r] \in {"open", "over"} /\ item[r] = "answered"
       \/ q[r] = "open" /\ item[r] \in {"closed", "left"} /\ (ServerCloses \/ \E s \in Runs : w[s].j = w[r].j /\ w[s].st = "works")
    /\ q' = [q EXCEPT ![r] = item[r]]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, rec, item, w, nrun, faults, wrong, late, asks, dies, bad>>
ReadItems == \E r \in Runs : ReadItem(r)

\* The server looks in Orca for an item of a run that was lost or failed, because the run may have died between the item and
\* `asking`. Without an answer of Orca this step waits. An item that is there gets the record that `asking` makes.
Look(j) ==
    LET r == rec[j].run IN
    /\ rec[j].st \in {"lost", "failed"} /\ ~rec[j].looked
    /\ IF item[r] = "none" THEN rec' = [rec EXCEPT ![j].looked = TRUE] /\ UNCHANGED q
       ELSE rec' = [rec EXCEPT ![j] = NoRec] /\ q' = [q EXCEPT ![r] = item[r]]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, item, w, nrun, faults, wrong, late, asks, dies, bad>>

-----------------------------------------------------------------------------
\* job next. The saved answer may be older than the records, so the records decide.
IsNew(j) == ~(Wanted(j) \subseteq rec[j].tried)
CanHand(j) ==
    /\ offer[j] # {} /\ ~(offer[j] \subseteq Asked(j, Waiting \cup {"answered"}))
    /\ rec[j].st \in {"none", "lost", "failed"}
    /\ LooksForItem => rec[j].st = "none" \/ rec[j].looked
    /\ Stops => rec[j].fails < Limit \/ IsNew(j)
    /\ OnePerPr => PrFree(j)
ForRun(j) == IF RunTakesAsked THEN Wanted(j) ELSE Wanted(j) \ Asked(j, Waiting)
HandOut(j) ==
    LET r == nrun + 1
        lab == IF FreshRun THEN r ELSE rec[j].lab + 1
        ins == ForRun(j)
        kept == IF IsNew(j) THEN NoRec ELSE rec[j]
    IN
    /\ CanHand(j) /\ nrun < MaxRuns
    /\ nrun' = r
    /\ rec' = [rec EXCEPT ![j] = [run |-> r, lab |-> lab, st |-> "handed", ins |-> ins, tried |-> rec[j].tried \cup ins,
                                  fails |-> kept.fails, told |-> kept.told, looked |-> FALSE]]
    /\ w' = [w EXCEPT ![r] = [j |-> j, lab |-> lab, st |-> "given", got |-> ins, has |-> ins]]
    /\ settled' = IF DoneSettles THEN settled ELSE settled \cup ins
    /\ bad' = IF ins \cap Asked(j, {"left"}) # {} THEN bad \cup {"again"} ELSE bad
    /\ UNCHANGED <<arrived, gone, counted, offer, scan, q, item, faults, wrong, late, asks, dies>>

\* job next writes the reason on the item of a question that is over, and closes it. When that fails, or job next dies
\* before DropRecord, the record is still there and the next job next goes on. An answer may come right before the item is
\* closed: it stays an answer.
CloseItem(r) ==
    /\ ClosesItem /\ q[r] = "over" /\ item[r] = "open" /\ item' = [item EXCEPT ![r] = "closed"]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, rec, q, w, nrun, faults, wrong, late, asks, dies, bad>>

\* Then it, or the server, reads the item once more, and removes the record when the item is closed without an answer.
DropRecord(r) ==
    /\ q[r] = "over" /\ (ClosesItem => item[r] # "open") /\ (LooksAgain => item[r] # "answered")
    /\ q' = [q EXCEPT ![r] = "gone"]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, rec, item, w, nrun, faults, wrong, late, asks, dies, bad>>
EndQuestion == \E r \in Runs : CloseItem(r) \/ DropRecord(r)

\* `more` of job next: the bot sends the new inputs to the worker. It reports them in a later step, Ack.
More(r) ==
    LET j == w[r].j IN
    /\ w[r].st = "works" /\ rec[j].run = r /\ rec[j].st = "working"
    /\ ~(ForRun(j) \subseteq w[r].has)
    /\ w' = [w EXCEPT ![r].has = @ \cup ForRun(j)]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, rec, q, item, nrun, faults, wrong, late, asks, dies, bad>>

-----------------------------------------------------------------------------
\* job report: what `kind` from run r does. ok is exit code 0, otherwise it is 3. `more` is `working --inputs`.
Report(r, kind) ==
    LET j == w[r].j
        c == rec[j]
        mine == c.run # 0 /\ c.lab = w[r].lab
        takes == mine /\ (AtWork(c) \/ c.st = "lost")
        works == [c EXCEPT !.st = "working", !.looked = FALSE, !.fails = IF c.st = "lost" THEN @ - 1 ELSE @]
        yes(d, a) == [ok |-> TRUE, c |-> d, q |-> a]
        same == yes(c, q[r])
        no == [ok |-> FALSE, c |-> c, q |-> q[r]]
    IN
    CASE kind \in {"working", "more"} ->
            IF ~mine \/ ~(AtWork(c) \/ (c.st = "lost" /\ (TakeBackLooks => PrFree(j)))) THEN no
            ELSE IF kind = "working" \/ w[r].has \subseteq c.tried THEN yes([works EXCEPT !.ins = IF kind = "more" THEN @ \cup w[r].has ELSE @], q[r])
            ELSE yes([works EXCEPT !.ins = @ \cup w[r].has, !.tried = @ \cup w[r].has, !.fails = 0, !.told = FALSE], q[r])
      [] kind = "done" ->
            IF takes THEN yes([c EXCEPT !.st = "done", !.ins = w[r].has, !.looked = FALSE], q[r]) ELSE IF mine /\ c.st = "done" THEN same ELSE no
      [] kind = "failed" ->
            IF mine /\ AtWork(c) THEN yes([c EXCEPT !.st = "failed", !.fails = @ + 1], q[r])
            ELSE IF mine /\ c.st = "lost" THEN yes([c EXCEPT !.st = "failed", !.looked = FALSE], q[r])
            ELSE IF mine /\ c.st = "failed" THEN same ELSE no
      [] kind = "asking" ->
            IF q[r] # "none" THEN same ELSE IF takes THEN yes(NoRec, "open") ELSE no

\* Run r reports, and is in the state `then` after exit code 0. After a 3 it stops without writing anything.
Says(r, kind, then) ==
    LET j == w[r].j
        a == Report(r, kind)
    IN
    /\ rec' = [rec EXCEPT ![j] = a.c]
    /\ q' = [q EXCEPT ![r] = a.q]
    /\ w' = [w EXCEPT ![r].st = IF a.ok THEN then ELSE "refused"]
    /\ bad' = IF a.c # rec[j] /\ rec[j].run # r THEN bad \cup {"stale"} ELSE bad

\* `started`
Start(r) ==
    /\ w[r].st = "given" /\ Says(r, "working", "works")
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, item, nrun, faults, wrong, late, asks, dies>>

\* The run closes the item of an older question of its job. The record says so only after ReadItem, and the run may die
\* before that. It may also leave the item open: once all inputs of the question are settled, job next closes it.
Close(r, s) ==
    /\ w[r].st = "works" /\ rec[w[r].j].run = r /\ rec[w[r].j].st = "working"
    /\ s # r /\ w[s].j = w[r].j /\ HasRecord(s) /\ item[s] = "open" /\ item' = [item EXCEPT ![s] = "closed"]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, rec, q, w, nrun, faults, wrong, late, asks, dies, bad>>

\* `working --inputs`, after the worker got what `more` had.
Ack(r) ==
    /\ w[r].st = "works" /\ ~(w[r].has \subseteq rec[w[r].j].ins)
    /\ Says(r, "more", "works")
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, item, nrun, faults, wrong, late, asks, dies>>

\* `working` right before a push or a reply, and then the push. Both are one step: see "Left out" in SKILL.md.
Write(r) ==
    LET j == w[r].j
        a == Report(r, "working")
    IN
    /\ w[r].st = "works"
    /\ rec' = [rec EXCEPT ![j] = a.c]
    /\ w' = [w EXCEPT ![r].st = IF a.ok THEN "works" ELSE "refused"]
    /\ bad' = bad \cup (IF a.ok /\ (rec[j].run # r \/ ~PrFree(j)) THEN {"clash"} ELSE {})
                  \cup (IF a.c # rec[j] /\ rec[j].run # r THEN {"stale"} ELSE {})
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, q, item, nrun, faults, wrong, late, asks, dies>>

Done(r) ==
    /\ w[r].st = "works" /\ item[r] = "none" /\ Says(r, "done", "done")
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, item, nrun, faults, wrong, late, asks, dies>>

\* The run makes the item of its question, right after `working` got a 0, as before a push. It reports the item in a later
\* step, Ask, and may die before that.
MakeItem(r) ==
    LET a == Report(r, "working") IN
    /\ w[r].st = "works" /\ item[r] = "none" /\ asks < MaxAsks /\ asks' = asks + 1
    /\ a.ok /\ rec' = [rec EXCEPT ![w[r].j] = a.c] /\ item' = [item EXCEPT ![r] = "open"]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, q, w, nrun, faults, wrong, late, dies, bad>>

Ask(r) ==
    /\ w[r].st = "works" /\ item[r] # "none" /\ Says(r, "asking", "asked")
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, item, nrun, faults, wrong, late, asks, dies>>

Fail(r) ==
    /\ w[r].st = "works" /\ faults < MaxFaults /\ faults' = faults + 1
    /\ Says(r, "failed", "failed")
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, item, nrun, wrong, late, asks, dies>>

\* A worker or its chat dies, or job next dies before the bot hears of the job.
Die(r) ==
    /\ Alive(r) /\ faults < MaxFaults /\ faults' = faults + 1
    /\ w' = [w EXCEPT ![r].st = "dead"]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, rec, q, item, nrun, wrong, late, asks, dies, bad>>

\* A report of a run that is over arrives once more, or its chat reports for it: a second `done`, a `failed` after
\* `done`, an old `working`.
Again(r) ==
    /\ w[r].st \in {"done", "asked", "failed", "dead"} /\ late < MaxLate /\ late' = late + 1
    /\ \E kind \in {"working", "failed"} \cup (IF w[r].st = "done" THEN {"done"} ELSE IF item[r] # "none" THEN {"asking"} ELSE {}) :
          /\ Report(r, kind).c # rec[w[r].j] \/ Report(r, kind).q # q[r]
          /\ Says(r, kind, w[r].st)
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, item, nrun, faults, wrong, asks, dies>>

-----------------------------------------------------------------------------
\* The server finds no life in a run: 15 minutes without `started`, or what Orca says of the worker or the chat.
Lost(j) ==
    /\ AtWork(rec[j])
    /\ rec' = [rec EXCEPT ![j].st = "lost", ![j].fails = @ + 1]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, q, item, w, nrun, faults, late, asks, dies, bad>>
LostDead(j) == rec[j].run # 0 /\ ~Alive(rec[j].run) /\ Lost(j) /\ UNCHANGED wrong
LostAlive(j) == rec[j].run # 0 /\ Alive(rec[j].run) /\ wrong < MaxWrong /\ Lost(j) /\ wrong' = wrong + 1

\* The question about what no station goes on with, once.
TellOwner(j) ==
    /\ rec[j].st \in {"lost", "failed"} /\ rec[j].fails >= Limit /\ ~rec[j].told
    /\ offer[j] # {} /\ ~IsNew(j)
    /\ rec' = [rec EXCEPT ![j].told = TRUE]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, q, item, w, nrun, faults, wrong, late, asks, dies, bad>>

\* The owner answers an item that they see open, whether or not a record knows it. They never have to.
Answer(r) ==
    /\ item[r] = "open" /\ item' = [item EXCEPT ![r] = "answered"]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, rec, q, w, nrun, faults, wrong, late, asks, dies, bad>>

\* The owner closes it without an answer: leave it as it is.
OwnerCloses(r) ==
    /\ item[r] = "open" /\ item' = [item EXCEPT ![r] = "left"]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, rec, q, w, nrun, faults, wrong, late, asks, dies, bad>>

Next ==
    \/ ScanWrites \/ ScanSaved \/ ScanDies
    \/ ReadItems \/ EndQuestion
    \/ \E i \in Inputs : Arrive(i) \/ GoAway(i)
    \/ \E j \in Jobs : HandOut(j) \/ LostDead(j) \/ LostAlive(j) \/ Look(j) \/ TellOwner(j)
    \/ \E r \in Runs : \/ More(r) \/ Start(r) \/ Ack(r) \/ Write(r) \/ Done(r) \/ MakeItem(r) \/ Ask(r) \/ Fail(r)
                       \/ Die(r) \/ Again(r) \/ Answer(r) \/ OwnerCloses(r) \/ \E s \in Runs : Close(r, s)

\* The server, the bot, and a live worker go on. Inputs, questions, answers, and faults never have to happen.
Fair ==
    /\ WF_vars(ScanWrites) /\ WF_vars(ScanSaved) /\ WF_vars(ReadItems) /\ WF_vars(EndQuestion)
    /\ \A j \in Jobs : WF_vars(HandOut(j)) /\ WF_vars(LostDead(j)) /\ WF_vars(Look(j)) /\ WF_vars(TellOwner(j))
    /\ \A r \in Runs : WF_vars(Start(r)) /\ WF_vars(Done(r)) /\ WF_vars(Ask(r))
Spec == Init /\ [][Next]_vars /\ Fair

-----------------------------------------------------------------------------
TypeOK ==
    /\ \A j \in Jobs : rec[j].st \in {"none", "handed", "working", "done", "lost", "failed"} /\ rec[j].fails \in 0..MaxRuns
    /\ \A r \in Runs : /\ q[r] \in {"none", "open", "answered", "closed", "left", "over", "gone"}
                       /\ item[r] \in {"none", "open", "answered", "closed", "left"}
                       /\ w[r].st \in {"none", "given", "works", "done", "asked", "failed", "dead", "refused"}
\* The bound on runs hides nothing.
RunsSuffice == \A j \in Jobs : CanHand(j) => nrun < MaxRuns

\* A report changes only the record of its own run.
OnlyOwnReport == "stale" \notin bad
\* At most one run is at work on a pull request by the records.
OneOnPr == \A j \in Jobs : AtWork(rec[j]) => PrFree(j)
\* A worker that writes has the only run on the pull request.
WritesAlone == "clash" \notin bad
\* A `done` that was taken stays until a scan was given it.
ResultReaches == "dropped" \notin bad
\* The station counts the result of a run once.
ResultOnce == "twice" \notin bad
\* The record of an answered question goes only after a `done` with the answer.
AnswerKept == \A r \in Runs : item[r] = "answered" /\ ~HasRecord(r) => ToCome(r) \/ Ans(r) \in settled
\* An item that waits for the owner has a record, or the record of its run leads to one, so an answer on it is read.
OpenHasRecord == \A r \in Runs : item[r] = "open" => HasRecord(r) \/ ToCome(r)
\* Once the record says that the owner closed a question without an answer, no new run gets its inputs.
LeftAlone == "again" \notin bad
\* The same inputs go out at most Limit times.
StopsAtLimit == \A r \in Runs : w[r].j # 0 =>
    Cardinality({s \in Runs : w[s].j = w[r].j /\ w[s].got = w[r].got}) <= Limit

\* The input is over, a worker really did it, and the station knows. Or the owner has an open question about it, or closed
\* that question without an answer.
CaredFor(i) ==
    \/ i \in settled /\ \E r \in Runs : w[r].st = "done" /\ i \in w[r].has
    \/ \E r \in Runs : HasRecord(r) /\ item[r] \in {"open", "left"} /\ i \in w[r].has
    \/ rec[i[1]].told /\ rec[i[1]].st \in {"lost", "failed"} /\ i \in rec[i[1]].tried
\* No input and no answer stays without that for ever.
NoWorkLost == []<>(\A i \in arrived \cup {Ans(r) : r \in {s \in Runs : item[s] = "answered"}} : CaredFor(i))
\* A question whose inputs are all settled does not stay with the owner for ever: its item closes and its record goes. It
\* looks at the inputs and not at the mark "over", so it also breaks when nobody sets the mark.
OverEnds == \A r \in Runs : []<>(w[r].has \subseteq settled => item[r] = "answered" \/ (item[r] # "open" /\ ~HasRecord(r)))
=============================================================================
