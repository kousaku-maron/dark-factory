// How crazy-diamond fixes pull requests, for its README.md and README.ja.md.
import {
  AI, CARD_H, CARD_W, COLUMNS, FOCUS, FRAMES, FRAME_W, HEAD, MARGIN, NOTE_LINE, PAD, PROGRAM, QUIET, middle, right,
} from "./parts.mjs";

export const file = "orca/automations/crazy-diamond/assets/flow.svg";
export const height = 836;
export const title = "The flow of crazy-diamond";
export const description = "The precheck, a program, looks every minute for new conflicts, CI failures, and comments on your open pull requests and those of the authors you list. With verifier_artifacts_dir set, it also reads the findings in the result file of moody-blues. A pull request on hold, and a CI failure while CI still runs, wait. A change goes to the queue, a program that takes a stack from the bottom up. A fixing worker, an AI, takes one pull request, and at most four work at once. It fixes, declines, or asks. It pushes a fix to the pull request and to those stacked on it, and answers a comment with a draft reply. A thumbs-up is posted right away. With replies set to post, a reply is posted without asking. At the round limit, and when the worker cannot decide, you are asked in Orca about designs, reply texts, and going on after a limit. You say to fix it, or to post the reply.";

export function draw(p) {
  const [left, main, side] = COLUMNS;
  const wide = p.width - MARGIN * 2;
  const top = 32;
  const outside = top + HEAD; // the row of what crazy-diamond reads and writes
  const inside = outside + CARD_H + PAD + 72;
  const [precheck, queue, worker] = [inside + 58, inside + 166, inside + 278];
  const tall = CARD_H + NOTE_LINE;
  const bottom = worker + tall + PAD;
  const personTop = bottom + 60;
  const orca = personTop + HEAD;

  p.frame(FRAMES[0], top, FRAME_W, HEAD + CARD_H + PAD, "moody-blues", "disc-3");
  p.frame(FRAMES[1], top, p.width - MARGIN - FRAMES[1], HEAD + CARD_H + PAD, "GitHub", "github");
  p.frame(MARGIN, inside, wide, bottom - inside, "crazy-diamond", "gem");
  p.frame(MARGIN, personTop, wide, HEAD + tall + PAD, "You", "user");

  p.card(left, outside, "Result file", "Findings on a PR", "file-text", QUIET);
  p.card(main, outside, "Your open PRs", "And of authors you list", "git-pull-request", FOCUS);
  p.card(side, outside, "Posted replies", "", "message-square-text");
  p.card(left, precheck, "Not yet", "On hold / CI still runs", "clock", QUIET);
  p.card(main, precheck, "precheck", "Looks every minute", "terminal", PROGRAM);
  p.card(main, queue, "Queue", "Stacks go bottom up", "terminal", PROGRAM);
  p.card(main, worker, "Fixing worker", ["One per PR, 4 at most", "Fixes, declines, or asks"], "sparkles", AI);
  p.card(side, worker, "Draft replies", ["A thumbs-up is posted", "right away"], "file-pen", QUIET);
  p.card(main, orca, "Orca", ["Designs, reply texts,", "going on after a limit"], "message-circle");

  // What wakes the precheck, and what it does with it.
  const center = main + CARD_W / 2;
  const between = (above, below) => (above + CARD_H + below) / 2;
  const findings = (right(left) + main) / 2;
  const findingsLane = precheck - 22;
  p.optional([[right(left), middle(outside)], [findings, middle(outside)], [findings, findingsLane], [main + 40, findingsLane], [main + 40, precheck - 3]]);
  p.label(findings, inside - 20, { text: "verifier_artifacts_dir" });
  p.work([[center, outside + CARD_H], [center, precheck - 3]]);
  p.label(center, inside - 50, { text: "Conflicts / CI failures / Comments" });
  p.work([[main, middle(precheck)], [right(left) + 3, middle(precheck)]]);
  p.work([[center, precheck + CARD_H], [center, queue - 3]]);
  p.label(center, between(precheck, queue), { text: "Change" });
  p.work([[center, queue + CARD_H], [center, worker - 3]]);

  // What the worker does: a push back to the pull request, or a reply.
  const [push, pushLane] = [(right(main) + side) / 2, worker - 28];
  const workerMiddle = worker + tall / 2;
  p.work([[right(main) - 25, worker], [right(main) - 25, pushLane], [push, pushLane], [push, middle(outside)], [right(main) + 3, middle(outside)]]);
  p.label(push, between(precheck, queue), { text: "Push, also up the stack" });
  p.work([[right(main), workerMiddle], [side - 3, workerMiddle]]);
  p.label(push, workerMiddle, { text: "Reply" });
  const post = side + CARD_W / 2;
  p.optional([[post, worker], [post, outside + CARD_H + 3]]);
  p.label(post, middle(queue), { text: "replies: post" });

  // What comes to you, and what you say.
  const labels = (bottom + personTop) / 2;
  const orcaMiddle = orca + tall / 2;
  const [limit, limitLane] = [right(left) + 26, between(precheck, queue)];
  const [ask, fix, send] = [center - 50, center + 45, right(side) + 15];
  p.work([[main + 20, precheck + CARD_H], [main + 20, limitLane], [limit, limitLane], [limit, orcaMiddle], [main - 3, orcaMiddle]]);
  p.label(limit, labels, { text: "Round limit" });
  p.work([[ask, worker + tall], [ask, orca - 3]]);
  p.label(ask, labels, { text: "Cannot decide" });
  p.work([[fix, orca], [fix, worker + tall + 3]]);
  p.label(fix, labels, { text: "Fix it", person: true });
  p.work([[right(main), orcaMiddle], [send, orcaMiddle], [send, middle(outside)], [right(side) + 3, middle(outside)]]);
  p.label(send, labels, { text: "Post it", person: true });
}
