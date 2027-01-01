// Plain-English chart labels for CrazyDiamond.tla, for the /statechart skill.
export const title = "crazy-diamond starting a worker on one PR";

const running = (v) => Object.values(v.cdw).filter((w) => w.st === "check" || w.st === "work").length;
const holdText = (v) => {
  if (v.hold === 0) return "no hold";
  return v.now < v.hold ? `held until minute ${v.hold}` : `hold expired at minute ${v.hold}`;
};
const holderText = (v) => ({ idle: "", waiting: ", hold-taker waiting", working: ", hold-taker working",
  checking: ", hold-taker checking", crashed: ", hold-taker gone", done: ", hold-taker done" })[v.holder.st];

export const state = (v) => {
  const n = running(v);
  return `minute ${v.now}: PR ${v.gh.conflict ? "conflicts" : "merges"}, record ${v.rec.st}, `
    + `${n} worker${n === 1 ? "" : "s"}, ${holdText(v)}${holderText(v)}`;
};

// A session finds each event of its own processing.json. Without that file, an event that nothing came of was not there,
// or was routed already.
const routeText = (from, to) => {
  if (Object.keys(from.sess).some((id) => from.sess[id].pc === "route" && to.sess[id].pc === "ack"))
    return "the agent routes an event, and tells the owner or the running worker of it";
  const s = Object.keys(from.sess).find((id) => to.sess[id].ev.length < from.sess[id].ev.length);
  if (s === undefined) return "the agent has no event left to route";
  const own = from.proc.on && String(from.proc.owner) === s;
  const changed = to.proc.ev.length < from.proc.ev.length || to.rec.st !== from.rec.st || to.hold !== from.hold;
  if (own && to.rec.st === "running" && !to.rec.disp) return "the agent routes a conflict that the starting worker was given";
  return own || changed ? "the agent routes an event"
    : "the agent routes an event after its processing.json went, and nothing changes";
};

export const step = (action, from, to) => {
  const name = action.split("(")[0];
  switch (name) {
    case "Tick": return "a minute passes";
    case "BaseMoves": return "the base branch moves";
    case "OtherPush": return "someone without a hold pushes to the PR";
    case "PLook": return "the precheck, or take, finds an old pending.json and reads GitHub";
    case "Scan": return "dark-factory scans, and saves what it read";
    case "ScanRead": return "a scan of dark-factory reads GitHub and seen.json";
    case "ScanWrite": return from.seen && !to.seen ? "that scan saves what it read, and forgets that the conflict was given out"
      : "that scan saves what it read";
    case "Take": return to.pre === "idle" ? "take refuses, and writes nothing" : "take writes pending.json for the chosen jobs";
    case "PRead": return from.rec.st === "moved" && to.rec.st !== "moved"
      ? `the precheck reads the new head and ${to.rec.st === "queued" ? "queues the PR again" : "drops its record"}`
      : "the precheck reads GitHub and writes heads.json";
    case "PWriteSeen": return "the precheck, or take, writes seen.json";
    case "PCrash": return "the precheck, or take, dies before seen.json";
    case "Claim": return "an agent run claims pending.json";
    case "Route": return routeText(from, to);
    case "LeaveOpen": return "the agent ends without finish, because the PR's worker has no dispatch yet";
    case "Ack": return "state.py ack-event records that they were told";
    case "Next": case "NextWrite": return to.rec.st === "running" && from.rec.st !== "running"
      ? "state.py next marks the PR running" : "state.py next starts nothing";
    case "NextRead": return "state.py next reads the state (no lock)";
    case "Start": return "the agent starts a worker";
    case "Finish": return to.proc.on ? "the agent run finishes, and leaves another run's processing.json"
      : "the agent run finishes";
    case "Done": return to.rec.st === "moved" ? "a worker reports that the head moved, and its record waits for the precheck"
      : "a worker reports and its record is deleted";
    case "SessionCrash": return "an agent session dies";
    case "GiveUp": return running(from) > 0 && from.rec.ended ? "the precheck gives up a worker that works"
      : to.rec.st === "queued" ? "the precheck queues the PR of a lost worker again"
      : "the precheck gives up after too many lost workers";
    case "WrongEnd": return "Orca says that the worker ended, although it works";
    case "TakeBack": return "Orca is asked again and says that the worker lives";
    case "WorkerStarted": return "the worker runs state.py started";
    case "WorkerCrash": return "the worker dies";
    case "WorkerCheck": return "the worker compares the branch with head_sha";
    case "WorkerPush": return to.gh.head === from.gh.head ? "the worker's push is rejected" : "the worker pushes";
    case "WorkerSkip": return "the worker finds nothing to do";
    case "Hold": case "HoldCheck": return to.holder.st === "waiting" ? "hold exits 3: a worker is running" : "hold succeeds";
    case "HoldWrite": return "hold writes holds.json (no lock)";
    case "HolderPush": return "the hold-taker pushes";
    case "HolderRelease": return "the hold-taker releases";
    case "HolderCrash": return "the hold-taker dies";
    default: return name;
  }
};
