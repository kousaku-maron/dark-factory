---------------------------- MODULE CrazyDiamond ----------------------------
(***************************************************************************)
(* When crazy-diamond starts a worker on one PR, while people push, the    *)
(* base moves, a hold-taker holds and works, agent sessions overlap, and   *)
(* runs crash. One PR, one kind of change (a conflict).                    *)
(*                                                                         *)
(* Code map (orca/automations/crazy-diamond/):                             *)
(*   PLook          precheck.run on a pending.json over 15 minutes old: an *)
(*                  agent can claim it until the run writes                *)
(*   PRead          scripts/precheck.py run and pr_events.plan: one gh     *)
(*                  call reads the head and mergeable; heads.json written; *)
(*                  holds.json is read; a conflict fires only when         *)
(*                  pr_holds.blocked says that the PR is not held; a       *)
(*                  record a worker left because the head moved is queued  *)
(*                  again, or goes when the conflict is gone; an expired   *)
(*                  hold becomes a hold_expired event; it                  *)
(*                  writes seen.json at once when there is nothing to do;  *)
(*                  a processing.json over 60 minutes old (precheck.busy)  *)
(*                  gives its unrouted events to the new pending.json      *)
(*                  (outlook.unrouted_events). An agent that works when    *)
(*                  the run writes (precheck.agent_works) keeps its        *)
(*                  processing.json                                        *)
(*   GiveUp         worker_queue.check_workers and worker_runs.check: a    *)
(*                  record with no dispatch after 15 minutes goes back in  *)
(*                  the queue, and so does one whose worker ended: Orca    *)
(*                  still says so after REPORT_GRACE, or an agent saw it   *)
(*                  (state.py done without --head-sha, without_report).    *)
(*                  After too many of them it goes and the owner is told   *)
(*   WrongEnd       worker_runs.check: after a restart, Orca says of a     *)
(*                  worker that works that it ended; ended_at is set       *)
(*   TakeBack       worker_runs.ask_orca and check: asked again within the *)
(*                  grace, Orca says that it lives; ended_at goes          *)
(*   PWriteSeen     precheck.run: seen.json after pending.json             *)
(*   PCrash         the precheck dies between pending.json and seen.json   *)
(*   Take           scripts/jobs.py take, with which dark-factory starts a *)
(*                  job: it reads GitHub as a precheck does, refuses while *)
(*                  an agent works, and writes pending.json and the PRs    *)
(*                  that next may start (chosen.json)                      *)
(*   Scan           scripts/jobs.py scan: saves what a precheck does, but  *)
(*                  leaves the change of a PR that nobody took unrecorded, *)
(*                  and tells dark-factory which jobs may start            *)
(*   ScanRead, ScanWrite   the same scan while others act between its      *)
(*                  reads and its lock: dark-factory's server runs it, and *)
(*                  take runs in another process. It saves nothing when a  *)
(*                  take came meanwhile (the id of it in chosen.json)      *)
(*   Claim          state.py claim: pending.json -> processing.json, and   *)
(*                  nothing while there is a processing.json               *)
(*   Route          state.py route: a conflict queues the PR's record, and *)
(*                  is then marked routed in processing.json; one for a    *)
(*                  running worker, and a hold_expired, change nothing     *)
(*                  yet, and the agent tells the worker or the owner. A    *)
(*                  conflict for a worker with no dispatch waits, unless   *)
(*                  that worker was given it: then it is marked routed. It *)
(*                  does nothing when the event is not in that file        *)
(*   LeaveOpen      SKILL.md step 2: `route` still says "wait", and the    *)
(*                  agent ends without finish                              *)
(*   Ack            state.py ack-event, after the agent told them: marks   *)
(*                  the event routed, and removes the expired hold. A      *)
(*                  conflict whose record went meanwhile is routed again   *)
(*   Next           state.py next under state.lock; a new run id           *)
(*   NextRead, NextWrite   the same without the lock (UseLock = FALSE)     *)
(*   Start          SKILL.md step 3: orca orchestration worker-start       *)
(*   Finish         state.py finish <generated_at>: deletes the            *)
(*                  processing.json that this session claimed              *)
(*   Done           SKILL.md step 5: state.py done --run, with --moved     *)
(*                  when the worker stopped because the head moved, then   *)
(*                  step 3 again                                           *)
(*   SessionCrash   an agent session dies at any step                      *)
(*   WorkerCrash    a worker dies, or nobody hears its report              *)
(*   WorkerStarted  SKILL.md step 4: the worker runs state.py started with *)
(*                  its run id, and stops when that exits 1                *)
(*   WorkerCheck    SKILL.md step 4: the worker compares the branch with   *)
(*                  the record's head_sha before it starts, and stops when *)
(*                  the head moved                                         *)
(*   WorkerPush     git push (never forced): rejected unless the branch    *)
(*                  is still at the commit the worker built on; a worker   *)
(*                  whose push is rejected stops                           *)
(*   WorkerSkip     the worker finds nothing to do and reports             *)
(*   Hold, HoldWrite, HoldCheck   state.py hold <repo> <target> --for D    *)
(*   HolderPush, HolderRelease (state.py release), HolderCrash             *)
(*   BaseMoves, OtherPush   GitHub: the base moves; someone who took no    *)
(*                  hold pushes to the PR                                  *)
(*   Tick           a minute passes                                        *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS
    Sessions,         \* agent sessions that may act at once
    D,                \* a hold's --for
    MaxTime,          \* the last minute in the model
    MaxMoves,         \* pushes, or moves of the base, by anyone but crazy-diamond's worker
    MaxHolds,         \* hold commands: the first hold plus renewals
    MaxCrashes,       \* agent session and worker crashes, and wrong ends, together
    MaxLost,          \* outlook.MAX_LOST_WORKERS
    MaxMoved,         \* outlook.MAX_MOVED_STOPS
    WrongEnds,        \* TRUE: Orca may say of a worker that works that it ended, as after a restart. It says so for less
                      \* than the 10 minutes of the grace
    PrecheckCrash,    \* TRUE: the precheck may die once between pending.json and seen.json
    SlowRuns,         \* TRUE: minutes may pass in the middle of an agent run, also so many that the precheck gives up
                      \* a start that is still under way. FALSE: the bounded clock
                      \* waits for runs to end, so that the liveness rules see the time a real clock gives
    MaxLong,          \* how often a precheck runs beside an agent: one that did not touch processing.json for 60
                      \* minutes and is not dead, or one that claims a pending.json over 15 minutes old meanwhile
    Factory,          \* TRUE: dark-factory decides what starts, with jobs.py. FALSE: the Automation's precheck does
    MaxSlow,          \* how often others act between the reads of a scan and its lock
    \* The guards in the code. Each config that sets one FALSE shows the rule it keeps.
    UseLock,          \* state.py takes state.lock for next and hold
    CheckHold,        \* precheck and next skip a held PR
    RefuseBusyHold,   \* hold exits 3 when a crazy-diamond worker runs on the PR
    StartCheck,       \* the worker stops when the branch is not at the record's head_sha
    RetryAfterReject, \* TRUE: a worker whose push is rejected pulls and pushes again
    RouteChecksUntil, \* route and ack-event take a hold for the expired one only when its until matches the event's
    WaitForDispatch,  \* an event for a worker that has no dispatch yet stays open, because nobody can tell that worker
    AckAfterTelling,  \* an event is marked routed, and its hold removed, after the owner or the worker was told, not before
    Reconcile,        \* the precheck queues the PR of a lost worker again
    AskAgain,         \* the precheck asks Orca again about a worker it said has ended, before it gives it up
    KeepUnrouted,     \* the precheck hands on the unrouted events of a run that died
    Fence,            \* a worker whose run is no longer the record's stops before it changes anything
    FenceDone,        \* done takes away only the record of its own run
    Requeue,          \* the precheck queues the PR of a worker that stopped at a moved head again
    ReadFirst,        \* it does so only once it has read the new head. FALSE: done queues the PR at once
    CapMoved,         \* the owner is told, and nothing is tried again, after MaxMoved such stops in a row
    KeepWorking,      \* the precheck leaves the processing.json of an agent that works when it writes, and take refuses
    ChosenOnce,       \* next takes a PR out of chosen.json when it starts a worker on it
    ClaimWaits,       \* claim takes nothing while there is a processing.json
    FinishOwn         \* finish deletes only the processing.json that this session claimed

Workers == {1, 2}
Times   == 0..MaxTime
NoHold  == 0   \* holds.json has no entry; a hold's until is at least D >= 1

IdleSess == [pc |-> "idle", ev |-> {}, tell |-> {}, exp |-> 0, snap |-> FALSE, cur |-> FALSE, mine |-> FALSE, dead |-> FALSE]
IdleWorker == [st |-> "off", by |-> 0, expect |-> 0, local |-> 0, moved |-> FALSE, cur |-> FALSE]
NoRecord == [st |-> "none", disp |-> FALSE, ended |-> FALSE, lost |-> 0, moved |-> 0]
NoProc == [on |-> FALSE, owner |-> 0, ev |-> {}]
NoScan == [on |-> FALSE, head |-> 0, conflict |-> FALSE, seen |-> FALSE, held |-> FALSE, moved |-> FALSE, counts |-> FALSE]

Held(u, t) == u # NoHold /\ t < u
MayWake(u, t) == CheckHold => ~Held(u, t)

VARIABLES
    now,       \* the minute
    gh,        \* GitHub: [head, conflict, given (ghost: take handed this conflict to an agent)]; heads are commit numbers
    moves,     \* pushes and base moves by anyone but crazy-diamond's worker
    heads,     \* heads.json: the head
    seen,      \* seen.json: whether the conflict was reported
    pre,       \* the precheck: "idle" | "reading" (it found an old pending.json) | "wrote" (pending.json written,
               \* seen.json not yet)
    preSeen,   \* the seen.json the precheck is about to write
    pcrashed,  \* the precheck has died once
    pending,   \* pending.json: [on, ev]
    proc,      \* processing.json: [on, owner, ev (events not marked routed)]
    sess,      \* each session: [pc, ev (events left to route), tell (the one of them it is telling of), exp (head_sha from next), snap (what a
               \* lockless next read), cur (the run id it got from next is still the record's), mine (it claimed
               \* events, so it ends with finish), dead (a precheck took it for dead, which it is not)]
    rec,       \* workers.json's record for the PR: [st: "none" | "queued" | "running" | "moved" (its worker stopped at a
               \* moved head, which no precheck has read yet), disp (its dispatch is known), ended (Orca said of its worker,
               \* which works, that it ended), lost (workers lost in a row), moved (workers in a row that stopped at a
               \* moved head)]
    cdw,       \* crazy-diamond's workers: [st, by, expect (head_sha), local (built on), moved (it stopped because the head
               \* moved), cur (its run id is still the record's)]. st is "off", "new" (not yet past state.py started),
               \* "check", "work", or "reported"
    hold,      \* holds.json: the hold's until, or NoHold
    holder,    \* the hold-taker: [st, lease (the until it was given), pend (an until written, not checked)]
    nholds,    \* hold commands run
    crashes,   \* crashes and wrong ends
    notes,     \* ghost: how many times the owner was told each until expired
    badPush,   \* ghost: a worker pushed onto a commit other than the record's head_sha
    stops,     \* ghost: how many times done --moved ended a run
    ran,       \* the precheck has read GitHub this minute
    long,      \* how often a precheck ran beside an agent
    fac        \* dark-factory: [job (its last answer says that a job of the PR may start), chosen (the PR is in chosen.json),
               \* scan (what a scan that has not saved yet has read: head, conflict, seen, held, moved (the record waited for
               \* this read); counts (no take came since, so it will save)), slow (how many such scans there were), named
               \* (ghost: a take named the PR, and no worker started since), unnamed (ghost: one started without that), twice
               \* (ghost: take handed over a conflict that an agent had already)]

vars == <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, rec, cdw, hold, holder, nholds, crashes,
          notes, badPush, stops, ran, long, fac>>

Events == [k : {"conflict"}, v : 0..20] \cup [k : {"expiry"}, v : Times]

Init ==
    /\ now = 0
    /\ gh \in [head : {0}, conflict : BOOLEAN, given : {FALSE}]
    /\ moves = 0
    /\ heads = 0
    /\ seen = FALSE
    /\ pre = "idle"
    /\ preSeen = seen
    /\ pcrashed = FALSE
    /\ pending = [on |-> FALSE, ev |-> {}]
    /\ proc = NoProc
    /\ sess = [s \in Sessions |-> IdleSess]
    /\ rec = NoRecord
    /\ cdw = [w \in Workers |-> IdleWorker]
    /\ hold = NoHold
    /\ holder = [st |-> "idle", lease |-> 0, pend |-> 0]
    /\ nholds = 0
    /\ crashes = 0
    /\ notes = [u \in Times |-> 0]
    /\ badPush = FALSE
    /\ stops = 0
    /\ ran = FALSE
    /\ long = 0
    /\ fac = [job |-> FALSE, chosen |-> FALSE, scan |-> NoScan, slow |-> 0, named |-> FALSE, unnamed |-> FALSE, twice |-> FALSE]

----------------------------------------------------------------------------
\* GitHub and the clock

\* The Automation runs the precheck every minute; a busy precheck is a minute it skips.
\* The next precheck takes over the processing.json of a run that died. A scan leaves it to a take, which may have to wait
\* until a hold ends, so there the clock goes on.
Settled == /\ ran /\ pre = "idle" /\ ~pending.on /\ (proc.on => Factory /\ ~sess[proc.owner].mine)
           /\ \A s \in Sessions : sess[s].pc = "idle"
           /\ \A w \in Workers : cdw[w].st # "reported"
\* A scan ends within a minute, the timeout that dark-factory gives it.
Tick == /\ now < MaxTime /\ ~fac.scan.on /\ (ran \/ pending.on \/ proc.on \/ pre # "idle") /\ (SlowRuns \/ Settled)
        /\ now' = now + 1 /\ ran' = FALSE /\ UNCHANGED <<gh, moves, heads, seen, pre, preSeen,
            pcrashed, pending, proc, sess, rec, cdw, hold, holder, nholds, crashes, notes, badPush, stops, long, fac>>

NewHead(c) == gh' = [head |-> gh.head + 1, conflict |-> c, given |-> gh.given /\ c]

\* People and the base stop moving 3 minutes before the model's last minute, so every run can settle.
CanMove == moves < MaxMoves /\ now + 2 < MaxTime

BaseMoves == /\ CanMove /\ moves' = moves + 1 /\ \E c \in BOOLEAN : gh' = [gh EXCEPT !.conflict = c, !.given = @ /\ c]
             /\ UNCHANGED <<now, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, rec, cdw, hold, holder, nholds,
                            crashes, notes, badPush, stops, ran, long, fac>>

OtherPush == /\ CanMove /\ moves' = moves + 1 /\ \E c \in BOOLEAN : NewHead(c)
             /\ UNCHANGED <<now, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, rec, cdw, hold, holder, nholds,
                            crashes, notes, badPush, stops, ran, long, fac>>

----------------------------------------------------------------------------
\* The precheck. It runs only when neither pending.json nor a live run's processing.json exists, except MaxLong times.

AgentWorks == proc.on /\ sess[proc.owner].mine
Busy == pending.on \/ AgentWorks

\* The record gets a new run id or none: every session and worker that has the old one is out.
NoSessCur == [s \in Sessions |-> [sess[s] EXCEPT !.cur = FALSE]]
NoWorkerCur == [w \in Workers |-> [cdw[w] EXCEPT !.cur = FALSE]]

Running(w) == cdw[w].st \in {"check", "work"}

\* What becomes of a record whose worker stopped at a moved head, now that the new head is read. One without a conflict
\* has nothing left, unless an earlier worker was lost: the next one still has to take that one's push up the stack.
\* The code reads GitHub before it takes the lock and leaves a stop that is newer than that to the next precheck, so
\* this is one step with the read.
RereadWith(r, conflict) == IF ~Requeue \/ r.st # "moved" THEN r
                           ELSE IF conflict \/ r.lost > 0 THEN [r EXCEPT !.st = "queued"] ELSE NoRecord
Reread(r) == RereadWith(r, gh.conflict)

\* pending.json is 15 minutes old, and no agent has claimed it. The precheck reads GitHub, and one may claim it now. It
\* surely gets that old when claim refuses it because the agent of processing.json died.
PLook ==
    /\ pre = "idle" /\ pending.on /\ ~AgentWorks /\ (proc.on \/ long < MaxLong) /\ (Factory => fac.job)
    /\ pre' = "reading" /\ long' = IF proc.on THEN long ELSE long + 1
    /\ UNCHANGED <<now, gh, moves, heads, seen, preSeen, pcrashed, pending, proc, sess, rec, cdw, hold, holder, nholds,
                   crashes, notes, badPush, stops, ran, fac>>

\* The agent of processing.json works, and did not touch the file for 60 minutes.
LooksDead == pre = "idle" /\ ~pending.on /\ AgentWorks /\ long < MaxLong

\* The precheck that takes over the processing.json of a run that ended does so 60 minutes after its last sign. A record that
\* had no dispatch then is past its 15 minutes, and the same precheck gives it up. A session may have started that worker
\* since and died, which only the configs with SlowRuns have.
GiveUpFirst == Reconcile /\ ~SlowRuns /\ proc.on /\ ~AgentWorks /\ rec.st = "running" /\ ~rec.disp
               /\ (\A s \in Sessions : ~sess[s].cur) /\ (\A w \in Workers : ~cdw[w].cur)

PRead ==
    /\ ~Factory /\ ((pre = "idle" /\ ~Busy) \/ pre = "reading" \/ LooksDead) /\ ~GiveUpFirst
    /\ long' = IF LooksDead THEN long + 1 ELSE long
    /\ LET began   == KeepWorking /\ pre = "reading" /\ AgentWorks
           fire    == gh.conflict /\ ~seen /\ MayWake(hold, now)
           ns      == IF gh.conflict THEN fire \/ seen ELSE FALSE
           evs     == (IF fire THEN {[k |-> "conflict", v |-> gh.head]} ELSE {})
                      \cup (IF hold # NoHold /\ ~Held(hold, now) THEN {[k |-> "expiry", v |-> hold]} ELSE {})
                      \cup pending.ev \cup (IF KeepUnrouted /\ ~began THEN proc.ev ELSE {})
           wake    == Reread(rec).st = "queued" /\ MayWake(hold, now)
       IN /\ heads' = gh.head /\ rec' = Reread(rec)
          /\ IF evs = {} /\ (~wake \/ began)
             THEN seen' = ns /\ pre' = "idle" /\ pending' = [on |-> FALSE, ev |-> {}] /\ UNCHANGED preSeen
             ELSE /\ pending' = [on |-> TRUE, ev |-> evs]
                  /\ pre' = "wrote" /\ preSeen' = ns /\ UNCHANGED seen
          /\ proc' = IF began THEN proc ELSE NoProc
    /\ sess' = IF LooksDead THEN [sess EXCEPT ![proc.owner].dead = TRUE] ELSE sess
    /\ ran' = TRUE
    /\ UNCHANGED <<now, gh, moves, pcrashed, cdw, hold, holder, nholds, crashes, notes, badPush, stops, fac>>

PWriteSeen == pre = "wrote" /\ seen' = preSeen /\ pre' = "idle" /\ preSeen' = FALSE
              /\ UNCHANGED <<heads, now, gh, moves, pcrashed, pending, proc, sess, rec, cdw,
                             hold, holder, nholds, crashes, notes, badPush, stops, ran, long, fac>>

PCrash == PrecheckCrash /\ ~pcrashed /\ pre = "wrote" /\ pre' = "idle" /\ preSeen' = FALSE /\ pcrashed' = TRUE
          /\ gh' = [gh EXCEPT !.given = FALSE]
          /\ UNCHANGED <<now, moves, heads, seen, pending, proc, sess, rec, cdw, hold,
                         holder, nholds, crashes, notes, badPush, stops, ran, long, fac>>

\* The worker of the record works. Of one that does not, Orca is right to say that it ended.
Works == \E w \in Workers : cdw[w].cur /\ Running(w)

\* The precheck gets the wrong answer, or a later one. Both change only the record. While a right one stands, nothing reads
\* ended_at before GiveUp, so the two answers that GiveUp takes are one step with it.
WrongEnd ==
    /\ WrongEnds /\ crashes < MaxCrashes /\ pre = "idle" /\ ~Busy /\ rec.st = "running" /\ rec.disp /\ Works
    /\ rec' = [rec EXCEPT !.ended = TRUE] /\ crashes' = crashes + 1
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, cdw, hold, holder, nholds,
                   notes, badPush, stops, ran, long, fac>>

TakeBack ==
    /\ AskAgain /\ pre = "idle" /\ ~Busy /\ rec.ended /\ Works
    /\ rec' = [rec EXCEPT !.ended = FALSE]
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, cdw, hold, holder, nholds,
                   crashes, notes, badPush, stops, ran, long, fac>>

\* Nobody is behind the record any more, or, in a slow run, it looks so. A worker that works is not gone, whatever Orca
\* said of it before: the answer that counts is one from after the grace.
Gone == IF rec.disp THEN \A w \in Workers : cdw[w].cur => (~Running(w) /\ (SlowRuns \/ cdw[w].st = "off"))
        ELSE SlowRuns \/ (/\ \A s \in Sessions : ~sess[s].cur
                          /\ \A w \in Workers : ~cdw[w].cur)

LostAgain(r) == IF r.lost + 1 >= MaxLost THEN NoRecord
                ELSE [r EXCEPT !.st = "queued", !.disp = FALSE, !.ended = FALSE, !.lost = @ + 1]

GiveUp ==
    /\ Reconcile /\ pre = "idle" /\ ~Busy /\ rec.st = "running" /\ (Gone \/ (rec.ended /\ ~AskAgain))
    /\ rec' = LostAgain(rec)
    /\ heads' = gh.head  \* the same precheck has read GitHub
    /\ sess' = NoSessCur /\ cdw' = NoWorkerCur
    /\ UNCHANGED <<now, gh, moves, seen, pre, preSeen, pcrashed, pending, proc, hold, holder, nholds, crashes, notes,
                   badPush, stops, ran, long, fac>>

----------------------------------------------------------------------------
\* dark-factory, which takes the place of the precheck: scan says which jobs there are, and take starts them.

\* What a scan or a take reads before the lock: GitHub, seen.json, holds.json, and whether the record waits for a new head.
ReadNow == [on |-> TRUE, head |-> gh.head, conflict |-> gh.conflict, seen |-> seen, held |-> ~MayWake(hold, now),
            moved |-> rec.st = "moved", counts |-> TRUE]
Fires(r)    == r.conflict /\ ~r.seen /\ ~r.held
Conflict(r) == [k |-> "conflict", v |-> r.head]
Expired     == IF hold # NoHold /\ ~Held(hold, now) THEN {[k |-> "expiry", v |-> hold]} ELSE {}
Unrouted    == pending.ev \cup proc.ev  \* outlook.unrouted_events

\* The jobs of the PR that may start (jobs.jobs_of), with the record r and these events: a worker, news for the one that
\* runs, and something to tell the owner.
HasConflict(evs)  == \E e \in evs : e.k = "conflict"
WorkerJob(r, evs) == MayWake(hold, now) /\ (r.st = "queued" \/ (r.st = "none" /\ HasConflict(evs)))
MoreJob(r, evs)   == r.st = "running" /\ r.disp /\ HasConflict(evs)
AnyJob(r, evs)    == WorkerJob(r, evs) \/ MoreJob(r, evs) \/ \E e \in evs : e.k = "expiry"

\* dark-factory hands out every job of the PR that may start, and no job again before an answer to a later question.
Take ==
    /\ Factory /\ fac.job /\ ((pre = "idle" /\ ~Busy) \/ pre = "reading" \/ LooksDead) /\ ~GiveUpFirst
    /\ LET r      == ReadNow
           record == RereadWith(rec, r.conflict)
           all    == (IF Fires(r) THEN {Conflict(r)} ELSE {}) \cup Expired \cup Unrouted
           worker == WorkerJob(record, all)
           takes  == Fires(r) /\ (worker \/ MoreJob(record, all))
       IN IF (KeepWorking /\ pre = "reading" /\ AgentWorks) \/ ~AnyJob(record, all)
          THEN /\ pre = "reading" /\ pre' = "idle"  \* refused
               /\ UNCHANGED <<gh, heads, rec, pending, preSeen, proc, sess, ran, long, fac>>
          ELSE /\ heads' = r.head /\ rec' = record
               /\ pending' = [on |-> TRUE, ev |-> IF takes THEN all ELSE Expired \cup Unrouted] /\ proc' = NoProc
               /\ pre' = "wrote" /\ preSeen' = (r.conflict /\ (takes \/ r.seen))
               /\ sess' = IF LooksDead THEN [sess EXCEPT ![proc.owner].dead = TRUE] ELSE sess
               /\ long' = IF LooksDead THEN long + 1 ELSE long
               /\ ran' = TRUE /\ gh' = [gh EXCEPT !.given = @ \/ takes]
               /\ fac' = [fac EXCEPT !.job = FALSE, !.chosen = worker, !.named = worker, !.scan.counts = FALSE,
                                     !.twice = @ \/ (takes /\ gh.given)]
    /\ UNCHANGED <<now, moves, seen, pcrashed, cdw, hold, holder, nholds, crashes, notes, badPush, stops>>

\* Saves what the scan r has read. A change that no file has as an event yet stays unrecorded. It does not look a second
\* time whether an agent began, and a record whose worker is lost goes back in the queue in the same step. It touches
\* neither pending.json nor processing.json.
Save(r, gone) ==
    /\ LET record == IF gone THEN LostAgain(rec) ELSE IF r.moved THEN RereadWith(rec, r.conflict) ELSE rec
           all    == (IF Fires(r) THEN {Conflict(r)} ELSE {}) \cup Expired \cup Unrouted
       IN /\ heads' = r.head /\ rec' = record
          /\ seen' = (r.conflict /\ (r.seen \/ (Fires(r) /\ Conflict(r) \in Unrouted)))
          /\ fac' = [fac EXCEPT !.scan = NoScan, !.job = AnyJob(record, all)]
    /\ sess' = (IF gone THEN NoSessCur ELSE sess) /\ cdw' = (IF gone THEN NoWorkerCur ELSE cdw) /\ ran' = TRUE
    /\ UNCHANGED <<now, gh, moves, pre, preSeen, pcrashed, pending, proc, hold, holder, nholds, crashes, notes, badPush,
                   stops, long>>

\* While an agent works, a scan saves nothing. To the scan, none works when pending.json is over 15 minutes old or the agent
\* did not touch processing.json for 60 minutes, and the take that follows then counts in long. A scan that nobody meets is one
\* step, and GiveUp is its part about lost workers.
CanScan == Factory /\ pre = "idle" /\ (~Busy \/ long < MaxLong) /\ ~fac.scan.on /\ ~GiveUpFirst
Scan == CanScan /\ Save(ReadNow, FALSE)

ScanRead ==
    /\ CanScan /\ fac.slow < MaxSlow
    /\ fac' = [fac EXCEPT !.scan = ReadNow, !.slow = @ + 1]
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, rec, cdw, hold, holder, nholds,
                   crashes, notes, badPush, stops, ran, long>>

\* One that a take overtook saves nothing, and its answer names no job that may start.
ScanWrite ==
    /\ fac.scan.on /\ pre = "idle"
    /\ IF fac.scan.counts
       THEN \E gone \in (IF Reconcile /\ rec.st = "running" /\ Gone THEN BOOLEAN ELSE {FALSE}) : Save(fac.scan, gone)
       ELSE /\ fac' = [fac EXCEPT !.scan = NoScan, !.job = FALSE]
            /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, rec, cdw, hold, holder,
                           nholds, crashes, notes, badPush, stops, ran, long>>

----------------------------------------------------------------------------
\* Agent sessions

\* What nobody reads any more (a field of a session, a worker, or the hold-taker, and preSeen) goes back to its initial
\* value, and a new worker takes the lowest free slot, so that TLC counts fewer states.
SetPc(s, pc) == sess' = [sess EXCEPT ![s] = IF pc = "idle" THEN IdleSess ELSE [@ EXCEPT !.pc = pc]]
AfterNext(s) == IF sess[s].mine THEN "finish" ELSE "idle"

Claim(s) ==
    /\ sess[s].pc = "idle" /\ pending.on /\ (ClaimWaits => ~proc.on)
    /\ proc' = [on |-> TRUE, owner |-> s, ev |-> pending.ev]
    /\ pending' = [on |-> FALSE, ev |-> {}]
    /\ sess' = [sess EXCEPT ![s].pc = "route", ![s].ev = pending.ev, ![s].mine = TRUE]
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, rec, cdw, hold, holder,
                   nholds, crashes, notes, badPush, stops, ran, long, fac>>

\* Whether route finds the event in processing.json, which keeps the events marked routed. A session finds each event of
\* its own file, also one that another session routed there meanwhile, and routes it again. Its file went when the
\* precheck took the session for dead, and the file of the next session may have the event too, routed already.
InFile(s, e) == IF e \in proc.ev \/ (proc.on /\ proc.owner = s) THEN {TRUE} ELSE IF proc.on THEN BOOLEAN ELSE {FALSE}

\* What an event that somebody is told of leaves behind once it counts as told.
MarkTold(e) ==
    /\ proc' = [proc EXCEPT !.ev = @ \ {e}]
    /\ hold' = IF e.k = "expiry" /\ (RouteChecksUntil => hold = e.v) THEN NoHold ELSE hold
Told(e) == IF e.k = "expiry" THEN [notes EXCEPT ![e.v] = @ + 1] ELSE notes

\* An event for the owner or for a running worker. route writes nothing about it, so to die between route and telling is
\* to die before route, and both are one step. With AckAfterTelling = FALSE this step marks it, and Ack tells.
Telling(e) == IF e.k = "conflict" THEN rec.st = "running" /\ (WaitForDispatch => rec.disp)
              ELSE hold # NoHold /\ (RouteChecksUntil => hold = e.v)

\* A conflict for a worker that is only just starting. The worker was given it when the record had it before `next`, and then
\* Route marks it routed. Otherwise it waits: no step of Route, or LeaveOpen. The record of the model does not say which
\* conflicts it had, so both may happen.
Waits(e) == WaitForDispatch /\ e.k = "conflict" /\ rec.st = "running" /\ ~rec.disp

LeaveOpen(s) ==
    /\ sess[s].pc = "route" /\ sess[s].ev # {} /\ \A e \in sess[s].ev : Waits(e)
    /\ SetPc(s, "idle")
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, rec, cdw, hold, holder, nholds,
                   crashes, notes, badPush, stops, ran, long, fac>>

Route(s) ==
    /\ sess[s].pc = "route"
    /\ IF sess[s].ev = {}
       THEN SetPc(s, "next") /\ UNCHANGED <<rec, hold, notes, proc>>
       ELSE \E e \in sess[s].ev : \E there \in InFile(s, e) :
              IF there /\ Telling(e)
              THEN /\ sess' = [sess EXCEPT ![s].pc = "ack", ![s].tell = {e}] /\ UNCHANGED rec
                   /\ IF AckAfterTelling THEN notes' = Told(e) /\ UNCHANGED <<hold, proc>>
                                         ELSE MarkTold(e) /\ UNCHANGED notes
              ELSE /\ sess' = [sess EXCEPT ![s].ev = @ \ {e}] /\ proc' = [proc EXCEPT !.ev = @ \ {e}]
                   /\ rec' = IF there /\ e.k = "conflict" /\ rec.st = "none" THEN [NoRecord EXCEPT !.st = "queued"] ELSE rec
                   /\ UNCHANGED <<hold, notes>>
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, cdw, holder,
                   nholds, crashes, badPush, stops, ran, long, fac>>

\* The PR has one kind of change, so its record holds the conflict whenever there is one.
Ack(s) ==
    /\ sess[s].pc = "ack"
    /\ \E e \in sess[s].tell : \E there \in InFile(s, e) :
         LET again == AckAfterTelling /\ there /\ e.k = "conflict" /\ rec.st = "none"
         IN /\ sess' = [sess EXCEPT ![s].pc = "route", ![s].tell = {}, ![s].ev = IF again THEN @ ELSE @ \ {e}]
            /\ IF ~AckAfterTelling THEN notes' = Told(e) /\ UNCHANGED <<hold, proc>>
               ELSE UNCHANGED notes /\ IF there /\ ~again THEN MarkTold(e) ELSE UNCHANGED <<hold, proc>>
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, rec, cdw, holder,
                   nholds, crashes, badPush, stops, ran, long, fac>>

Next(s) ==
    /\ UseLock /\ sess[s].pc = "next"
    /\ IF rec.st = "queued" /\ MayWake(hold, now) /\ (Factory => fac.chosen)
       THEN /\ rec' = [rec EXCEPT !.st = "running", !.disp = FALSE]
            /\ sess' = [sess EXCEPT ![s].pc = "start", ![s].exp = heads, ![s].cur = TRUE]
            /\ fac' = IF Factory THEN [fac EXCEPT !.chosen = @ /\ ~ChosenOnce, !.named = FALSE, !.unnamed = @ \/ ~fac.named]
                      ELSE fac
       ELSE UNCHANGED <<rec, fac>> /\ SetPc(s, AfterNext(s))
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, cdw, hold,
                   holder, nholds, crashes, notes, badPush, stops, ran, long>>

NextRead(s) ==
    /\ ~UseLock /\ sess[s].pc = "next"
    /\ sess' = [sess EXCEPT ![s].pc = "nextW", ![s].snap = (rec.st = "queued" /\ MayWake(hold, now)),
                            ![s].exp = heads]
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, rec, cdw, hold,
                   holder, nholds, crashes, notes, badPush, stops, ran, long, fac>>

NextWrite(s) ==
    /\ sess[s].pc = "nextW"
    /\ IF sess[s].snap
       THEN /\ rec' = [rec EXCEPT !.st = "running", !.disp = FALSE] /\ cdw' = NoWorkerCur
            /\ sess' = [NoSessCur EXCEPT ![s].pc = "start", ![s].cur = TRUE]
       ELSE UNCHANGED <<rec, cdw>> /\ SetPc(s, AfterNext(s))
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, hold,
                   holder, nholds, crashes, notes, badPush, stops, ran, long, fac>>

Start(s) ==
    /\ sess[s].pc = "start"
    /\ \E w \in Workers :
         /\ cdw[w].st = "off" /\ \A v \in Workers : v < w => cdw[v].st # "off"
         /\ cdw' = [cdw EXCEPT ![w] = [st |-> "new", by |-> s, expect |-> sess[s].exp, local |-> 0,
                                       moved |-> FALSE, cur |-> sess[s].cur]]
    /\ sess' = [sess EXCEPT ![s] = [@ EXCEPT !.pc = "next", !.exp = 0, !.cur = FALSE]]
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, rec, hold,
                   holder, nholds, crashes, notes, badPush, stops, ran, long, fac>>

Finish(s) ==
    /\ sess[s].pc = "finish"
    /\ proc' = IF FinishOwn /\ proc.owner # s THEN proc ELSE NoProc
    /\ SetPc(s, "idle")
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, rec, cdw, hold,
                   holder, nholds, crashes, notes, badPush, stops, ran, long, fac>>

\* The record after done --moved: the third stop in a row (MaxMoved) goes to the owner.
Stopped(r) == IF CapMoved /\ r.moved + 1 >= MaxMoved THEN NoRecord
              ELSE [r EXCEPT !.st = IF ReadFirst THEN "moved" ELSE "queued", !.disp = FALSE, !.ended = FALSE,
                                 !.moved = @ + 1]

Done(s) ==
    /\ sess[s].pc = "idle"
    /\ \E w \in Workers :
         /\ cdw[w].st = "reported" /\ cdw[w].by = s
         /\ IF cdw[w].cur \/ ~FenceDone
            THEN /\ rec' = IF cdw[w].moved THEN Stopped(rec) ELSE NoRecord
                 /\ stops' = IF cdw[w].moved THEN stops + 1 ELSE stops
                 /\ cdw' = [NoWorkerCur EXCEPT ![w] = IdleWorker]
                 /\ fac' = [fac EXCEPT !.scan.moved = FALSE]  \* a scan that read before this leaves it to a later one
            ELSE UNCHANGED <<rec, stops, fac>> /\ cdw' = [cdw EXCEPT ![w] = IdleWorker]
    /\ SetPc(s, "next")
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, hold, holder, nholds, crashes, notes,
                   badPush, ran, long>>

SessionCrash(s) ==
    /\ crashes < MaxCrashes /\ sess[s].pc # "idle"
    /\ crashes' = crashes + 1
    /\ sess' = [sess EXCEPT ![s] = IdleSess]
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, rec, cdw, hold,
                   holder, nholds, notes, badPush, stops, ran, long, fac>>

----------------------------------------------------------------------------
\* crazy-diamond's workers

\* A worker that reported: whether the head had moved under it is all that done still needs.
Reported(w, moved) == [IdleWorker EXCEPT !.st = "reported", !.by = cdw[w].by, !.moved = moved, !.cur = cdw[w].cur]

\* The start of a worker is only a promise until this step: a run id that is out means that another worker has the PR.
WorkerStarted(w) ==
    /\ cdw[w].st = "new"
    /\ cdw' = [cdw EXCEPT ![w] = IF Fence /\ ~cdw[w].cur THEN Reported(w, FALSE) ELSE [@ EXCEPT !.st = "check"]]
    /\ rec' = IF cdw[w].cur THEN [rec EXCEPT !.disp = TRUE] ELSE rec
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, hold,
                   holder, nholds, crashes, notes, badPush, stops, ran, long, fac>>

WorkerCrash(w) ==
    /\ crashes < MaxCrashes /\ cdw[w].st # "off" /\ crashes' = crashes + 1 /\ cdw' = [cdw EXCEPT ![w] = IdleWorker]
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, rec, hold,
                   holder, nholds, notes, badPush, stops, ran, long, fac>>

WorkerCheck(w) ==
    /\ cdw[w].st = "check"
    /\ cdw' = [cdw EXCEPT ![w] = IF ~StartCheck THEN [@ EXCEPT !.st = "work", !.local = gh.head]
                                 ELSE IF gh.head = @.expect THEN [@ EXCEPT !.st = "work", !.local = gh.head]
                                 ELSE Reported(w, TRUE)]
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, rec, hold,
                   holder, nholds, crashes, notes, badPush, stops, ran, long, fac>>

WorkerPush(w) ==
    /\ cdw[w].st = "work"
    /\ IF gh.head = cdw[w].local
       THEN /\ NewHead(FALSE)
            /\ badPush' = (badPush \/ cdw[w].local # cdw[w].expect)
            /\ cdw' = [cdw EXCEPT ![w] = Reported(w, FALSE)]
       ELSE /\ cdw' = [cdw EXCEPT ![w] = IF RetryAfterReject THEN [@ EXCEPT !.local = gh.head]
                                         ELSE Reported(w, TRUE)]
            /\ UNCHANGED <<gh, badPush>>
    /\ UNCHANGED <<now, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, rec, hold, holder, nholds,
                   crashes, notes, stops, ran, long, fac>>

WorkerSkip(w) ==
    /\ cdw[w].st = "work" /\ ~gh.conflict
    /\ cdw' = [cdw EXCEPT ![w] = Reported(w, FALSE)]
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, rec, hold,
                   holder, nholds, crashes, notes, badPush, stops, ran, long, fac>>

----------------------------------------------------------------------------
\* The hold-taker: a person or another worker whose spec says "hold first, release when done".
\* It works only while the until it was given has not passed.

HoldResult(u) == IF RefuseBusyHold /\ rec.st = "running" THEN [st |-> "waiting", lease |-> 0, pend |-> 0]
                 ELSE [st |-> "working", lease |-> u, pend |-> 0]

CanHold == holder.st \in {"idle", "waiting", "working"} /\ nholds < MaxHolds /\ now + D <= MaxTime

Hold ==
    /\ UseLock /\ CanHold
    /\ nholds' = nholds + 1 /\ hold' = now + D /\ holder' = HoldResult(now + D)
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, rec, cdw,
                   crashes, notes, badPush, stops, ran, long, fac>>

HoldWrite ==
    /\ ~UseLock /\ CanHold
    /\ nholds' = nholds + 1 /\ hold' = now + D /\ holder' = [st |-> "checking", lease |-> holder.lease, pend |-> now + D]
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, rec, cdw,
                   crashes, notes, badPush, stops, ran, long, fac>>

HoldCheck ==
    /\ holder.st = "checking" /\ holder' = HoldResult(holder.pend)
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, rec, cdw,
                   hold, nholds, crashes, notes, badPush, stops, ran, long, fac>>

HolderPush ==
    /\ holder.st = "working" /\ now < holder.lease /\ CanMove
    /\ moves' = moves + 1 /\ \E c \in BOOLEAN : NewHead(c)
    /\ UNCHANGED <<now, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, rec, cdw, hold, holder, nholds, crashes,
                   notes, badPush, stops, ran, long, fac>>

HolderRelease ==
    /\ holder.st = "working" /\ hold' = NoHold /\ holder' = [holder EXCEPT !.st = "done", !.lease = 0]
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, rec, cdw,
                   nholds, crashes, notes, badPush, stops, ran, long, fac>>

HolderCrash ==
    /\ holder.st \in {"working", "waiting"} /\ holder' = [holder EXCEPT !.st = "crashed", !.lease = 0]
    /\ UNCHANGED <<now, gh, moves, heads, seen, pre, preSeen, pcrashed, pending, proc, sess, rec, cdw,
                   hold, nholds, crashes, notes, badPush, stops, ran, long, fac>>

----------------------------------------------------------------------------

Progress ==
    \/ Tick \/ PLook \/ PRead \/ PWriteSeen \/ GiveUp \/ Take \/ Scan \/ ScanRead \/ ScanWrite
    \/ \E s \in Sessions : Claim(s) \/ Route(s) \/ LeaveOpen(s) \/ Ack(s) \/ Next(s) \/ NextRead(s) \/ NextWrite(s)
                           \/ Start(s) \/ Finish(s) \/ Done(s)
    \/ \E w \in Workers : WorkerStarted(w) \/ WorkerCheck(w) \/ WorkerPush(w)

NextStep ==
    \/ Progress
    \/ BaseMoves \/ OtherPush \/ PCrash \/ WrongEnd \/ TakeBack
    \/ \E s \in Sessions : SessionCrash(s)
    \/ \E w \in Workers : WorkerSkip(w) \/ WorkerCrash(w)
    \/ Hold \/ HoldWrite \/ HoldCheck \/ HolderPush \/ HolderRelease \/ HolderCrash

Spec == Init /\ [][NextStep]_vars
        /\ WF_vars(Tick) /\ WF_vars(PLook) /\ WF_vars(PRead) /\ WF_vars(PWriteSeen) /\ WF_vars(GiveUp) /\ WF_vars(HoldCheck)
        /\ \A s \in Sessions : WF_vars(Claim(s) \/ Route(s) \/ LeaveOpen(s) \/ Ack(s) \/ Next(s) \/ NextRead(s) \/ NextWrite(s)
                                       \/ Start(s) \/ Finish(s) \/ Done(s))
        /\ \A w \in Workers : WF_vars(WorkerStarted(w) \/ WorkerCheck(w) \/ WorkerPush(w))

\* With Factory. Its server asks again and again, and a job that may start is handed out.
SpecFactory == Spec /\ WF_vars(Scan) /\ WF_vars(ScanWrite) /\ WF_vars(Take)

----------------------------------------------------------------------------
\* Rules

TypeOK ==
    /\ pre \in {"idle", "reading", "wrote"} /\ long \in 0..MaxLong
    /\ now \in Times /\ rec.st \in {"none", "queued", "running", "moved"} /\ rec.lost < MaxLost
    /\ (rec.ended => rec.st = "running" /\ rec.disp) /\ hold \in {NoHold} \cup Times
    /\ pending.ev \subseteq Events /\ proc.ev \subseteq Events /\ fac.slow \in 0..MaxSlow
    /\ (~Factory => fac.scan = NoScan /\ ~fac.job /\ ~fac.chosen)

\* One crazy-diamond worker at most on the PR at any moment.
OneWorker == Cardinality({w \in Workers : Running(w)}) <= 1

\* No crazy-diamond worker runs while a hold-taker works under an until that has not passed.
NoOverlapWithHold == (holder.st = "working" /\ now < holder.lease) => \A w \in Workers : ~Running(w)

\* A worker pushes only onto the head commit the record gave it, never onto a later commit.
NoPushAfterMove == ~badPush

\* Each worker that stops at a moved head has met a push of its own: none starts on a head already known to be old.
\* The push can be one of crazy-diamond's own: here a change routed right after a worker reported may start the next one on
\* the head from before that worker's push, since no precheck has read the PR in between. The code waits for that precheck,
\* for 5 minutes at most (round_counts.push_unread).
OneStopPerPush == stops <= gh.head

\* The head cannot move under one PR's workers again and again without the owner hearing of it.
RetriesEnd == rec.moved < MaxMoved

\* The owner is told once that a hold expired, and again only when a run died, or was taken for dead, before it recorded that
\* it had told them.
OneNoticePerExpiry == \A u \in Times : notes[u] <= 1 + crashes + long

\* An agent that routes still has the processing.json it claimed, unless a precheck took it for dead.
EventsKept == \A s \in Sessions : (sess[s].pc \in {"route", "ack"} /\ ~sess[s].dead) => proc.on /\ proc.owner = s

\* dark-factory names a PR each time before a worker starts on it.
StartsAreChosen == ~fac.unnamed

\* dark-factory hands a conflict to an agent once. One that went away and came back is another one, and so is the one of a
\* take that died before seen.json.
GivenOnce == ~fac.twice

\* A handoff to a running worker has a dispatch to go to. While a precheck takes a session for dead, the record can change
\* under it, and ack-event then sends it back to route.
HandoffHasAddress ==
    \A s \in Sessions : (long = 0 /\ sess[s].pc = "ack" /\ rec.st = "running" /\ \E e \in sess[s].tell : e.k = "conflict")
        => rec.disp

\* A crashed hold-taker's hold leaves holds.json, and the owner is told.
HoldLeavesAndIsTold == holder.st = "crashed" ~> (hold = NoHold /\ \E u \in Times : notes[u] >= 1)

\* A conflict that stays gets a worker (or a worker that saw someone else working and told the owner).
ConflictNotLeft == <>[](gh.conflict) => <>(\E w \in Workers : Running(w))

\* A conflict whose worker stopped at a moved head gets another worker, unless it is gone.
MovedIsDoneAgain == (rec.st = "moved" /\ gh.conflict) ~> (rec.st = "running" \/ ~gh.conflict)

\* A record does not say "running" forever once its worker or the session that started it is gone.
SlotComesBack == rec.st = "running" ~> rec.st # "running"

=============================================================================
