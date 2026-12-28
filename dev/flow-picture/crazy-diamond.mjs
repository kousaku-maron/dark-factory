// How crazy-diamond fixes pull requests, for its README.md and README.ja.md.
import {
  AI, CARD_H, COLUMNS, FOCUS, FRAMES, FRAME_W, HEAD, MARGIN, PAD, PROGRAM, QUIET, heightOf,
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
  const [row1, row2, row3] = [inside + 58, inside + 166, inside + 278];
  const bottom = row3 + heightOf(2) + PAD;
  const personTop = bottom + 60;

  p.frame(FRAMES[0], top, FRAME_W, HEAD + CARD_H + PAD, "moody-blues", "disc-3");
  p.frame(FRAMES[1], top, p.width - MARGIN - FRAMES[1], HEAD + CARD_H + PAD, "GitHub", "github");
  p.frame(MARGIN, inside, wide, bottom - inside, "crazy-diamond", "gem");
  p.frame(MARGIN, personTop, wide, HEAD + heightOf(2) + PAD, "You", "user");

  const result = p.card(left, outside, "Result file", "Findings on a PR", "file-text", QUIET);
  const pr = p.card(main, outside, "Your open PRs", "And of authors you list", "git-pull-request", FOCUS);
  const posted = p.card(side, outside, "Posted replies", "", "message-square-text");
  const wait = p.card(left, row1, "Not yet", "On hold / CI still runs", "clock", QUIET);
  const precheck = p.card(main, row1, "precheck", "Looks every minute", "terminal", PROGRAM);
  const queue = p.card(main, row2, "Queue", "Stacks go bottom up", "terminal", PROGRAM);
  const worker = p.card(main, row3, "Fixing worker", ["One per PR, 4 at most", "Fixes, declines, or asks"], "sparkles", AI);
  const draft = p.card(side, row3, "Draft replies", ["A thumbs-up is posted", "right away"], "file-pen", QUIET);
  const orca = p.card(main, personTop + HEAD, "Orca", ["Designs, reply texts,", "going on after a limit"], "message-circle");

  // What wakes the precheck, and what it does with it.
  const center = precheck.center;
  const findings = (result.right + precheck.left) / 2;
  const findingsLane = precheck.top - 22;
  p.optional([[result.right, result.middle], [findings, result.middle], [findings, findingsLane], [precheck.left + 40, findingsLane], [precheck.left + 40, precheck.top - 3]]);
  p.label(findings, inside - 20, { text: "verifier_artifacts_dir" });
  p.work([[center, pr.bottom], [center, precheck.top - 3]]);
  p.label(center, inside - 50, { text: "Conflicts / CI failures / Comments" });
  p.work([[precheck.left, precheck.middle], [wait.right + 3, precheck.middle]]);
  const changes = (precheck.bottom + queue.top) / 2;
  p.work([[center, precheck.bottom], [center, queue.top - 3]]);
  p.label(center, changes, { text: "Change" });
  p.work([[center, queue.bottom], [center, worker.top - 3]]);

  // What the worker does: a push back to the pull request, or a reply.
  const [push, pushLane] = [(worker.right + draft.left) / 2, worker.top - 28];
  p.work([[worker.right - 25, worker.top], [worker.right - 25, pushLane], [push, pushLane], [push, pr.middle], [pr.right + 3, pr.middle]]);
  p.label(push, changes, { text: "Push, also up the stack" });
  p.work([[worker.right, worker.middle], [draft.left - 3, worker.middle]]);
  p.label(push, worker.middle, { text: "Reply" });
  p.optional([[draft.center, draft.top], [draft.center, posted.bottom + 3]]);
  p.label(draft.center, queue.middle, { text: "replies: post" });

  // What comes to you, and what you say.
  const labels = (bottom + personTop) / 2;
  const limit = wait.right + 26;
  const [ask, fix, send] = [center - 50, center + 45, posted.right + 15];
  p.work([[precheck.left + 20, precheck.bottom], [precheck.left + 20, changes], [limit, changes], [limit, orca.middle], [orca.left - 3, orca.middle]]);
  p.label(limit, labels, { text: "Round limit" });
  p.work([[ask, worker.bottom], [ask, orca.top - 3]]);
  p.label(ask, labels, { text: "Cannot decide" });
  p.work([[fix, orca.top], [fix, worker.bottom + 3]]);
  p.label(fix, labels, { text: "Fix it", person: true });
  p.work([[orca.right, orca.middle], [send, orca.middle], [send, posted.middle], [posted.right + 3, posted.middle]]);
  p.label(send, labels, { text: "Post it", person: true });
}
