// How verifying and fixing repeat, for orca/README.md and orca/README.ja.md.
import { AI, COLUMNS, FOCUS, FRAMES, FRAME_W, HEAD, MARGIN, PAD, PROGRAM, QUIET, heightOf } from "./parts.mjs";

export const file = "orca/assets/verify-and-fix.svg";
export const height = 568;
export const title = "Verifying and fixing repeat";
export const description = "A new commit on the pull request goes to CI. When CI passes, a worker of moody-blues, an AI, verifies the commit and saves pass or fail in the result file. You read the result, mark the pull request ready, and merge it. When CI fails, crazy-diamond, a program, checks its push count. Under the limit, a worker, an AI, fixes the failure and pushes, and the new commit goes around again. At the limit, you reset the count or take over. With verifier_artifacts_dir set, the findings in the result file also go to crazy-diamond.";

export function draw(p) {
  const [left, main, side] = COLUMNS;
  const [top, row1, row2] = [32, 32 + HEAD, 194];
  const bottom = row2 + heightOf(1) + PAD;
  const findingsLane = bottom + 30;
  const personTop = findingsLane + 90;

  p.frame(FRAMES[0], top, FRAME_W, bottom - top, "3. crazy-diamond", "gem");
  p.frame(FRAMES[1], top, FRAME_W, bottom - top, "GitHub", "github");
  p.frame(FRAMES[2], top, FRAME_W, bottom - top, "2. moody-blues", "disc-3");
  p.frame(MARGIN, personTop, p.width - MARGIN * 2, HEAD + heightOf(2) + PAD, "You", "user");

  const fixer = p.card(left, row1, "Worker", "Fixes it", "sparkles", AI);
  const count = p.card(left, row2, "Pushes", "Per cause, 20 in all", "terminal", PROGRAM);
  const pr = p.card(main, row1, "PR", "New commit", "git-pull-request", FOCUS);
  const ci = p.card(main, row2, "CI", "Checks the commit", "terminal", PROGRAM);
  const verifier = p.card(side, row1, "Worker", "Verifies it", "sparkles", AI);
  const result = p.card(side, row2, "Result file", "Pass or fail", "file-text", QUIET);
  const orca = p.card(left, personTop + HEAD, "Orca", ["Reset the count,", "or take over"], "message-circle");
  const merge = p.card(side, personTop + HEAD, "Merge", ["Read the result, mark", "it ready, and merge"], "git-merge");

  // The loop.
  const gutter = (ci.right + verifier.left) / 2;
  const between = (row1 + heightOf(1) + row2) / 2;
  p.work([[pr.center, pr.bottom], [pr.center, ci.top - 3]]);
  p.work([[ci.right, ci.middle], [gutter, ci.middle], [gutter, verifier.middle], [verifier.left - 3, verifier.middle]]);
  p.label(gutter, between, { text: "Passed" });
  p.work([[verifier.center, verifier.bottom], [verifier.center, result.top - 3]]);
  p.work([[ci.left, ci.middle], [count.right + 3, ci.middle]]);
  p.label((ci.left + count.right) / 2, ci.middle, { text: "Failed" });
  p.work([[count.center, count.top], [count.center, fixer.bottom + 3]]);
  p.label(count.center, between, { text: "Under the limit" });
  p.work([[fixer.right, fixer.middle], [pr.left - 3, fixer.middle]]);
  p.label((fixer.right + pr.left) / 2, fixer.middle, { text: "Push" });
  p.optional([[result.left + 40, result.bottom], [result.left + 40, findingsLane], [count.right - 12, findingsLane], [count.right - 12, count.bottom + 3]]);
  p.label(ci.center, findingsLane, { text: "verifier_artifacts_dir" });

  // What comes to you, and what you do.
  const labels = personTop - 34;
  const [limit, reset] = [count.left + 70, count.left + 150];
  p.work([[limit, count.bottom], [limit, orca.top - 3]]);
  p.label(limit, labels, { text: "At the limit" });
  p.work([[reset, orca.top], [reset, count.bottom + 3]]);
  p.label(reset, labels, { text: "Reset", person: true });
  p.work([[result.center, result.bottom], [result.center, merge.top - 3]]);
  p.label(result.center, labels, { text: "Pass or fail" });
}
