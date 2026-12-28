// One run of an Automation, for orca/README.md and orca/README.ja.md.
import { AI, CARD_H, CARD_W, COLUMNS, HEAD, MARGIN, NOTE_LINE, PAD, PROGRAM, QUIET, middle, right } from "./parts.mjs";

export const file = "orca/assets/one-run.svg";
export const height = 628;
export const title = "One run of an Automation";
export const description = "The precheck, a program, runs on a schedule and reads Notion or GitHub. When there is nothing to do, the run ends there and no AI wakes up. When there is work, or an error stopped the precheck, the agent wakes and sorts the work. The queue, a program, picks one that may start, and a worker, an AI, does that work and reports to the agent. When the agent needs you, it asks on the Orca item, and your answer goes back to it.";

export function draw(p) {
  const [end, main, side] = COLUMNS;
  const wide = p.width - MARGIN * 2;
  const [top, precheck, agent, worker] = [32, 32 + HEAD, 206, 330];
  const queue = agent - NOTE_LINE / 2; // its card has one more line, so this puts it level with the agent
  const bottom = worker + CARD_H + PAD;
  const personTop = bottom + 60;
  const orca = personTop + HEAD;

  p.frame(MARGIN, top, wide, bottom - top, "Every Automation", "factory");
  p.frame(MARGIN, personTop, wide, HEAD + CARD_H + PAD, "You", "user");
  p.card(main, precheck, "precheck", ["Runs on a schedule", "Reads Notion or GitHub"], "terminal", PROGRAM);
  p.card(end, agent, "The run ends", "No AI wakes up", "moon", QUIET);
  p.card(main, agent, "The agent", "Sorts the work", "sparkles", AI);
  p.card(side, queue, "Queue", ["state.py next picks", "one that may start"], "terminal", PROGRAM);
  p.card(side, worker, "A worker", "Does that work", "sparkles", AI);
  p.card(main, orca, "Orca", "Answer Needs you", "message-circle");

  const center = main + CARD_W / 2;
  const precheckBottom = precheck + CARD_H + NOTE_LINE;
  const precheckMiddle = middle(precheck) + NOTE_LINE / 2;
  const ends = end + CARD_W / 2;
  p.work([[main, precheckMiddle], [ends, precheckMiddle], [ends, agent - 3]]);
  p.label((ends + main) / 2, precheckMiddle, { text: "Nothing to do" });
  p.work([[center, precheckBottom], [center, agent - 3]]);
  p.label(center, (precheckBottom + agent) / 2, { text: "Work, or an error" });

  // Around the loop of the agent, the queue, and the worker.
  const start = side + CARD_W / 2;
  const report = main + CARD_W - 20;
  p.work([[right(main), middle(agent)], [side - 3, middle(agent)]]);
  p.work([[start, queue + CARD_H + NOTE_LINE], [start, worker - 3]]);
  p.label(start, (queue + CARD_H + NOTE_LINE + worker) / 2, { text: "May start" });
  p.work([[side, middle(worker)], [report, middle(worker)], [report, agent + CARD_H + 3]]);
  p.label((report + side) / 2, middle(worker), { text: "Report" });

  const labels = (bottom + personTop) / 2;
  const [ask, answer] = [center - 45, center + 45];
  p.work([[ask, agent + CARD_H], [ask, orca - 3]]);
  p.work([[answer, orca], [answer, agent + CARD_H + 3]]);
  p.label(ask, labels, { text: "Needs you" });
  p.label(answer, labels, { text: "Answer", person: true });
}
