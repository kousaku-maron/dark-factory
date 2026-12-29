// How moody-blues verifies pull requests, for its README.md and README.ja.md.
import { AI, COLUMNS, FOCUS, FRAMES, FRAME_W, HEAD, MARGIN, PAD, PROGRAM, QUIET, heightOf, level } from "./parts.mjs";

export const file = "orca/automations/moody-blues/assets/flow.svg";
export const height = 860;
export const title = "The flow of moody-blues";
export const description = "The precheck, a program, looks every minute for commits to verify on your open pull requests, drafts too, and on those of the authors you list. It verifies nothing now when CI is not green, when a pull request below in the stack still changes, or when the commit is already verified. When the commit only took in its base and no finding is undecided, a program carries the last result over to the result file. All others go to a verifying worker, another AI that is told not to edit; at most four work at once. state.py write-artifact, a program, lets findings of P0 and P1 block the merge and makes those of P2 and P3 suggestions, sets the verdict, and saves the result file, one per commit. With report_to set, a program also writes a report, on the pull request or as a page in Notion. The agent, an AI, reads the result after the worker's report and comments pass or fail on the Orca item. It asks nothing, and you read it. With verifier_artifacts_dir set, crazy-diamond reads the result file.";

export function draw(p) {
  const [left, main, side] = COLUMNS;
  const wide = p.width - MARGIN * 2;
  const [top, outside] = [32, 32 + HEAD];
  const inside = outside + heightOf(2) + PAD + 36;
  const [row1, row2, row3] = [inside + 58, inside + 186, inside + 322];
  const bottom = row3 + heightOf(2) + PAD;
  const lastTop = bottom + 60;
  const last = lastTop + HEAD;

  p.frame(MARGIN, top, wide, HEAD + heightOf(2) + PAD, "GitHub", "github");
  p.frame(MARGIN, inside, wide, bottom - inside, "moody-blues", "disc-3");
  p.frame(FRAMES[0], lastTop, FRAME_W, HEAD + heightOf(2) + PAD, "3. crazy-diamond", "gem");
  p.frame(FRAMES[1], lastTop, p.width - MARGIN - FRAMES[1], HEAD + heightOf(2) + PAD, "You", "user");

  const pr = p.card(main, outside, "Your open PRs", ["Drafts too", "And of authors you list"], "git-pull-request", FOCUS);
  const report = p.card(side, outside, "PR report", "Or a page in Notion", "message-square-text");
  const carry = p.card(left, level(row1, 2), "Carry over", ["Took in only its base,", "no undecided finding"], "terminal", PROGRAM);
  const precheck = p.card(main, level(row1, 2), "precheck", ["Looks every minute", "for new commits"], "terminal", PROGRAM);
  const wait = p.card(side, level(row1, 3), "Not now", ["CI is not green, a PR", "below still changes, or", "already verified"], "clock", QUIET);
  const worker = p.card(main, level(row2, 2), "Worker", ["Another AI, 4 at most", "Told not to edit"], "sparkles", AI);
  const result = p.card(left, row3, "Result file", "One per commit", "file-text", QUIET);
  const verdict = p.card(main, level(row3, 3), "Verdict", ["state.py write-artifact", "P0, P1: block merging", "P2, P3: suggestions"], "terminal", PROGRAM);
  const agent = p.card(side, row3, "The agent", "Reads the result", "sparkles", AI);
  const crazy = p.card(left, level(last + 8, 1), "Findings", "Fixed, declined, asked", "list-checks");
  const orca = p.card(main, last, "Orca", ["A comment to read,", "with no question"], "message-circle");

  // What the precheck does with a commit.
  p.work([[pr.center, pr.bottom], [pr.center, precheck.top - 3]]);
  p.work([[precheck.left, precheck.middle], [carry.right + 3, precheck.middle]]);
  p.work([[precheck.right, precheck.middle], [wait.left - 3, precheck.middle]]);
  p.work([[precheck.center, precheck.bottom], [precheck.center, worker.top - 3]]);
  p.label(precheck.center, (precheck.bottom + worker.top) / 2, { text: "All others" });

  // The result, and who gets it.
  const reportLane = verdict.top - 24;
  const outer = report.right + 15;
  p.work([[worker.center, worker.bottom], [worker.center, verdict.top - 3]]);
  p.work([[carry.center, carry.bottom], [carry.center, result.top - 3]]);
  p.work([[verdict.left, verdict.middle], [result.right + 3, verdict.middle]]);
  p.optional([[verdict.right - 25, verdict.top], [verdict.right - 25, reportLane], [outer, reportLane], [outer, report.middle], [report.right + 3, report.middle]]);
  p.label(agent.center, reportLane, { text: "report_to" });
  p.work([[verdict.right, verdict.middle], [agent.left - 3, verdict.middle]]);
  p.label((verdict.right + agent.left) / 2, verdict.middle, { text: "Report" });

  const labels = (bottom + lastTop) / 2;
  const findings = result.center + 50;
  p.optional([[findings, result.bottom], [findings, crazy.top - 3]]);
  p.label(findings, labels, { text: "verifier_artifacts_dir" });
  p.work([[agent.center, agent.bottom], [agent.center, orca.middle], [orca.right + 3, orca.middle]]);
  p.label(agent.center, labels, { text: "Pass or fail" });
}
