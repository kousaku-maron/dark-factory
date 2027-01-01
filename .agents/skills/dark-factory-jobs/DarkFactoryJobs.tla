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
    KeepNew,        \* a scan removes only the results and questions that it was given. FALSE: all that are over
    RunSeen,        \* the station remembers the runs whose result it has
    Stops           \* job next stops at Limit

VARIABLES
    arrived,        \* inputs that exist outside, such as a failed check
    gone,           \* inputs that existed, and went away before the station settled them
    settled,        \* the memory of the station: inputs that are over
    counted,        \* the memory of the station: runs whose result it has
    offer,          \* the saved answer of the last scan: the inputs of each job, {} when the job is not in it
    scan,           \* the scan under way
    rec,            \* work.json, `runs`: the record of each job
    q,              \* work.json, `questions`: the question of each run
    w,              \* the worker or chat of each run, as it is in fact
    nrun, faults, wrong, late, asks, dies,
    bad             \* what went wrong, for the rules below

vars == <<arrived, gone, settled, counted, offer, scan, rec, q, w, nrun, faults, wrong, late, asks, dies, bad>>

Runs == 1..MaxRuns
\* An input is <<job, number>>. The answer to the question of run r is the input <<job, 100 + r>>, `answer:<item>`.
Inputs == Jobs \X (1..PerJob)
Ans(r) == <<w[r].j, 100 + r>>

NoRec == [run |-> 0, lab |-> 0, st |-> "none", ins |-> {}, tried |-> {}, fails |-> 0, told |-> FALSE]
NoWorker == [j |-> 0, lab |-> 0, st |-> "none", got |-> {}, has |-> {}]
NoScan == [on |-> FALSE, fin |-> {}, offers |-> [j \in Jobs |-> {}], over |-> {}]

AtWork(c) == c.st \in {"handed", "working"}
Alive(r) == w[r].st \in {"given", "works"}
PrFree(j) == \A k \in Jobs \ {j} : SamePr => ~AtWork(rec[k])

\* The inputs in the questions of job j that are in one of these states.
Asked(j, states) == UNION {w[r].has : r \in {s \in Runs : w[s].j = j /\ q[s] \in states}}
\* The states of a question without an answer whose inputs wait for the owner. A run that closes a question takes its
\* inputs over, and they go out again when that run does not settle them.
Waiting == IF ClosedGoesOut THEN {"open"} ELSE {"open", "closed"}

Init ==
    /\ arrived = {} /\ gone = {} /\ settled = {} /\ counted = {}
    /\ offer = [j \in Jobs |-> {}] /\ scan = NoScan
    /\ rec = [j \in Jobs |-> NoRec] /\ q = [r \in Runs |-> "none"] /\ w = [r \in Runs |-> NoWorker]
    /\ nrun = 0 /\ faults = 0 /\ wrong = 0 /\ late = 0 /\ asks = 0 /\ dies = 0 /\ bad = {}

\* A check fails, someone comments, a new commit comes.
Arrive(i) ==
    /\ i \notin arrived \cup gone /\ arrived' = arrived \cup {i}
    /\ UNCHANGED <<gone, settled, counted, offer, scan, rec, q, w, nrun, faults, wrong, late, asks, dies, bad>>

\* An input goes away by itself, such as a check of a commit that is no longer the head. It does not come back. After
\* the station settled it, this changes nothing.
GoAway(i) ==
    /\ i \in arrived \ settled /\ Cardinality(gone) < MaxGone
    /\ arrived' = arrived \ {i} /\ gone' = gone \cup {i}
    /\ UNCHANGED <<settled, counted, offer, scan, rec, q, w, nrun, faults, wrong, late, asks, dies, bad>>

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
                over |-> {r \in Runs : \/ q[r] \in {"open", "closed"} /\ w[r].has \subseteq known
                                       \/ q[r] = "answered" /\ Ans(r) \in known}]
    /\ UNCHANGED <<arrived, gone, offer, rec, q, w, nrun, faults, wrong, late, asks, dies>>

\* The server saves the answer, and removes what the scan was given, under the lock. A question that got its answer
\* meanwhile stays.
ScanSaved ==
    LET goes(j) == rec[j].st = "done" /\ (KeepNew => rec[j].run \in scan.fin)
        ends(r) == r \in scan.over /\ (q[r] = "answered" /\ KeepNew => Ans(r) \in settled)
    IN
    /\ scan.on /\ scan' = NoScan /\ offer' = scan.offers
    /\ rec' = [j \in Jobs |-> IF goes(j) THEN NoRec ELSE rec[j]]
    /\ q' = [r \in Runs |-> IF ~ends(r) THEN q[r] ELSE IF q[r] = "answered" THEN "used" ELSE "gone"]
    /\ bad' = IF \E j \in Jobs : goes(j) /\ rec[j].run \notin scan.fin THEN bad \cup {"dropped"} ELSE bad
    /\ UNCHANGED <<arrived, gone, settled, counted, w, nrun, faults, wrong, late, asks, dies>>

ScanDies ==
    /\ scan.on /\ dies < MaxScanDies
    /\ dies' = dies + 1 /\ scan' = NoScan
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, rec, q, w, nrun, faults, wrong, late, asks, bad>>

-----------------------------------------------------------------------------
\* job next. The saved answer may be older than the records, so the records decide.
IsNew(j) == ~(offer[j] \subseteq rec[j].tried)
CanHand(j) ==
    /\ offer[j] # {} /\ ~(offer[j] \subseteq Asked(j, Waiting \cup {"answered"}))
    /\ rec[j].st \in {"none", "lost", "failed"}
    /\ Stops => rec[j].fails < Limit \/ IsNew(j)
    /\ OnePerPr => PrFree(j)
ForRun(j) == IF RunTakesAsked THEN offer[j] ELSE offer[j] \ Asked(j, Waiting)
HandOut(j) ==
    LET r == nrun + 1
        lab == IF FreshRun THEN r ELSE rec[j].lab + 1
        ins == ForRun(j)
        kept == IF IsNew(j) THEN NoRec ELSE rec[j]
    IN
    /\ CanHand(j) /\ nrun < MaxRuns
    /\ nrun' = r
    /\ rec' = [rec EXCEPT ![j] = [run |-> r, lab |-> lab, st |-> "handed", ins |-> ins, tried |-> rec[j].tried \cup ins,
                                  fails |-> kept.fails, told |-> kept.told]]
    /\ w' = [w EXCEPT ![r] = [j |-> j, lab |-> lab, st |-> "given", got |-> ins, has |-> ins]]
    /\ settled' = IF DoneSettles THEN settled ELSE settled \cup ins
    /\ UNCHANGED <<arrived, gone, counted, offer, scan, q, faults, wrong, late, asks, dies, bad>>

\* `more` of job next: the bot sends the new inputs to the worker. It reports them in a later step, Ack.
More(r) ==
    LET j == w[r].j IN
    /\ w[r].st = "works" /\ rec[j].run = r /\ rec[j].st = "working"
    /\ ~(ForRun(j) \subseteq w[r].has)
    /\ w' = [w EXCEPT ![r].has = @ \cup ForRun(j)]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, rec, q, nrun, faults, wrong, late, asks, dies, bad>>

-----------------------------------------------------------------------------
\* job report: what `kind` from run r does. ok is exit code 0, otherwise it is 3. `more` is `working --inputs`.
Report(r, kind) ==
    LET j == w[r].j
        c == rec[j]
        mine == c.run # 0 /\ c.lab = w[r].lab
        takes == mine /\ (AtWork(c) \/ c.st = "lost")
        works == [c EXCEPT !.st = "working", !.fails = IF c.st = "lost" THEN @ - 1 ELSE @]
        yes(d, a) == [ok |-> TRUE, c |-> d, q |-> a]
        same == yes(c, q[r])
        no == [ok |-> FALSE, c |-> c, q |-> q[r]]
    IN
    CASE kind \in {"working", "more"} ->
            IF ~mine \/ ~(AtWork(c) \/ (c.st = "lost" /\ (TakeBackLooks => PrFree(j)))) THEN no
            ELSE IF kind = "working" \/ w[r].has \subseteq c.tried THEN yes([works EXCEPT !.ins = IF kind = "more" THEN @ \cup w[r].has ELSE @], q[r])
            ELSE yes([works EXCEPT !.ins = @ \cup w[r].has, !.tried = @ \cup w[r].has, !.fails = 0, !.told = FALSE], q[r])
      [] kind = "done" ->
            IF takes THEN yes([c EXCEPT !.st = "done", !.ins = w[r].has], q[r]) ELSE IF mine /\ c.st = "done" THEN same ELSE no
      [] kind = "failed" ->
            IF mine /\ AtWork(c) THEN yes([c EXCEPT !.st = "failed", !.fails = @ + 1], q[r])
            ELSE IF mine /\ c.st = "lost" THEN yes([c EXCEPT !.st = "failed"], q[r])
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
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, nrun, faults, wrong, late, asks, dies>>

\* The run closes the item of an older question of its job. It may also leave it open.
Close(r, s) ==
    /\ w[r].st = "works" /\ rec[w[r].j].run = r /\ rec[w[r].j].st = "working"
    /\ s # r /\ w[s].j = w[r].j /\ q[s] = "open" /\ q' = [q EXCEPT ![s] = "closed"]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, rec, w, nrun, faults, wrong, late, asks, dies, bad>>

\* `working --inputs`, after the worker got what `more` had.
Ack(r) ==
    /\ w[r].st = "works" /\ ~(w[r].has \subseteq rec[w[r].j].ins)
    /\ Says(r, "more", "works")
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, nrun, faults, wrong, late, asks, dies>>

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
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, q, nrun, faults, wrong, late, asks, dies>>

Done(r) ==
    /\ w[r].st = "works" /\ Says(r, "done", "done")
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, nrun, faults, wrong, late, asks, dies>>

Ask(r) ==
    /\ w[r].st = "works" /\ asks < MaxAsks /\ asks' = asks + 1
    /\ Says(r, "asking", "asked")
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, nrun, faults, wrong, late, dies>>

Fail(r) ==
    /\ w[r].st = "works" /\ faults < MaxFaults /\ faults' = faults + 1
    /\ Says(r, "failed", "failed")
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, nrun, wrong, late, asks, dies>>

\* A worker or its chat dies, or job next dies before the bot hears of the job.
Die(r) ==
    /\ Alive(r) /\ faults < MaxFaults /\ faults' = faults + 1
    /\ w' = [w EXCEPT ![r].st = "dead"]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, rec, q, nrun, wrong, late, asks, dies, bad>>

\* A report of a run that is over arrives once more, or its chat reports for it: a second `done`, a `failed` after
\* `done`, an old `working`.
Again(r) ==
    /\ w[r].st \in {"done", "asked", "failed", "dead"} /\ late < MaxLate /\ late' = late + 1
    /\ \E kind \in {"working", "failed"} \cup (IF w[r].st = "done" THEN {"done"} ELSE IF w[r].st = "asked" THEN {"asking"} ELSE {}) :
          /\ Report(r, kind).c # rec[w[r].j] \/ Report(r, kind).q # q[r]
          /\ Says(r, kind, w[r].st)
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, nrun, faults, wrong, asks, dies>>

-----------------------------------------------------------------------------
\* The server finds no life in a run: 15 minutes without `started`, or what Orca says of the worker or the chat.
Lost(j) ==
    /\ AtWork(rec[j])
    /\ rec' = [rec EXCEPT ![j].st = "lost", ![j].fails = @ + 1]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, q, w, nrun, faults, late, asks, dies, bad>>
LostDead(j) == rec[j].run # 0 /\ ~Alive(rec[j].run) /\ Lost(j) /\ UNCHANGED wrong
LostAlive(j) == rec[j].run # 0 /\ Alive(rec[j].run) /\ wrong < MaxWrong /\ Lost(j) /\ wrong' = wrong + 1

\* The question about what no station goes on with, once.
TellOwner(j) ==
    /\ rec[j].st \in {"lost", "failed"} /\ rec[j].fails >= Limit /\ ~rec[j].told
    /\ offer[j] # {} /\ ~IsNew(j)
    /\ rec' = [rec EXCEPT ![j].told = TRUE]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, q, w, nrun, faults, wrong, late, asks, dies, bad>>

\* The owner answers the item of a question, and the server reads it. They never have to.
Answer(r) ==
    /\ q[r] = "open" /\ q' = [q EXCEPT ![r] = "answered"]
    /\ UNCHANGED <<arrived, gone, settled, counted, offer, scan, rec, w, nrun, faults, wrong, late, asks, dies, bad>>

Next ==
    \/ ScanWrites \/ ScanSaved \/ ScanDies
    \/ \E i \in Inputs : Arrive(i) \/ GoAway(i)
    \/ \E j \in Jobs : HandOut(j) \/ LostDead(j) \/ LostAlive(j) \/ TellOwner(j)
    \/ \E r \in Runs : \/ More(r) \/ Start(r) \/ Ack(r) \/ Write(r) \/ Done(r) \/ Ask(r) \/ Fail(r)
                       \/ Die(r) \/ Again(r) \/ Answer(r) \/ \E s \in Runs : Close(r, s)

\* The server, the bot, and a live worker go on. Inputs, questions, answers, and faults never have to happen.
Fair ==
    /\ WF_vars(ScanWrites) /\ WF_vars(ScanSaved)
    /\ \A j \in Jobs : WF_vars(HandOut(j)) /\ WF_vars(LostDead(j)) /\ WF_vars(TellOwner(j))
    /\ \A r \in Runs : WF_vars(Start(r)) /\ WF_vars(Done(r))
Spec == Init /\ [][Next]_vars /\ Fair

-----------------------------------------------------------------------------
TypeOK ==
    /\ \A j \in Jobs : rec[j].st \in {"none", "handed", "working", "done", "lost", "failed"} /\ rec[j].fails \in 0..MaxRuns
    /\ \A r \in Runs : /\ q[r] \in {"none", "open", "closed", "answered", "used", "gone"}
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
AnswerKept == \A r \in Runs : q[r] = "used" => Ans(r) \in settled
\* The same inputs go out at most Limit times.
StopsAtLimit == \A r \in Runs : w[r].j # 0 =>
    Cardinality({s \in Runs : w[s].j = w[r].j /\ w[s].got = w[r].got}) <= Limit

\* The input is over, a worker really did it, and the station knows. Or the owner has an open question about it.
CaredFor(i) ==
    \/ i \in settled /\ \E r \in Runs : w[r].st = "done" /\ i \in w[r].has
    \/ \E r \in Runs : q[r] = "open" /\ i \in w[r].has
    \/ rec[i[1]].told /\ rec[i[1]].st \in {"lost", "failed"} /\ i \in rec[i[1]].tried
\* No input and no answer stays without that for ever.
NoWorkLost == []<>(\A i \in arrived \cup {Ans(r) : r \in {s \in Runs : q[s] = "answered"}} : CaredFor(i))
=============================================================================
