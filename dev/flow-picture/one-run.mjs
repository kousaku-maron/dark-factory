// One run of an Automation, for orca/README.md and orca/README.ja.md.
import { AI, CARD_H, COLUMNS, HEAD, MARGIN, PAD, PROGRAM, QUIET, level } from "./parts.mjs";

export const file = "orca/assets/one-run.svg";
export const height = 628;
export const title = "One run of an Automation";
export const description = "The precheck, a program, runs on a schedule and reads Notion or GitHub. When there is nothing to do, the run ends there and no AI wakes up. When there is work, or an error stopped the precheck, the agent wakes and sorts the work. The queue, a program, picks one that may start, and a worker, an AI, does that work and reports to the agent. When the agent needs you, it asks on the Orca item, and your answer goes back to it.";

export function draw(p) {
  const [left, main, side] = COLUMNS;
  const wide = p.width - MARGIN * 2;
  const [top, row1, row2, row3] = [32, 32 + HEAD, 206, 330];
  const bottom = row3 + CARD_H + PAD;
  const personTop = bottom + 60;

  p.frame(MARGIN, top, wide, bottom - top, "Every Automation", "factory");
  p.frame(MARGIN, personTop, wide, HEAD + CARD_H + PAD, "You", "user");
  const precheck = p.card(main, row1, "precheck", ["Runs on a schedule", "Reads Notion or GitHub"], "terminal", PROGRAM);
  const end = p.card(left, row2, "The run ends", "No AI wakes up", "moon", QUIET);
  const agent = p.card(main, row2, "The agent", "Sorts the work", "sparkles", AI);
  const queue = p.card(side, level(row2, 2), "Queue", ["state.py next picks", "one that may start"], "terminal", PROGRAM);
  const worker = p.card(side, row3, "A worker", "Does that work", "sparkles", AI);
  const orca = p.card(main, personTop + HEAD, "Orca", "Answer Needs you", "message-circle");

  p.work([[precheck.left, precheck.middle], [end.center, precheck.middle], [end.center, end.top - 3]]);
  p.label((end.center + precheck.left) / 2, precheck.middle, { text: "Nothing to do" });
  p.work([[precheck.center, precheck.bottom], [precheck.center, agent.top - 3]]);
  p.label(precheck.center, (precheck.bottom + agent.top) / 2, { text: "Work, or an error" });

  // Around the loop of the agent, the queue, and the worker.
  const report = agent.right - 20;
  p.work([[agent.right, agent.middle], [queue.left - 3, agent.middle]]);
  p.work([[queue.center, queue.bottom], [queue.center, worker.top - 3]]);
  p.label(queue.center, (queue.bottom + worker.top) / 2, { text: "May start" });
  p.work([[worker.left, worker.middle], [report, worker.middle], [report, agent.bottom + 3]]);
  p.label((report + worker.left) / 2, worker.middle, { text: "Report" });

  const labels = (bottom + personTop) / 2;
  const [ask, answer] = [agent.center - 45, agent.center + 45];
  p.work([[ask, agent.bottom], [ask, orca.top - 3]]);
  p.work([[answer, orca.top], [answer, agent.bottom + 3]]);
  p.label(ask, labels, { text: "Needs you" });
  p.label(answer, labels, { text: "Answer", person: true });
}
