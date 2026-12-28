// How aerosmith opens pull requests from tickets, for its README.md and README.ja.md.
import { AI, CARD_H, COLUMNS, FOCUS, FRAMES, FRAME_W, HEAD, MARGIN, PAD, PROGRAM, QUIET, heightOf, level } from "./parts.mjs";

export const file = "orca/automations/aerosmith/assets/flow.svg";
export const height = 960;
export const title = "The flow of aerosmith";
export const description = "The precheck, a program, reads your tickets on Notion every 30 minutes and makes tasks of new bodies and issues. The agent, an AI, labels each task and finds the pull request that caused it. When it cannot decide, it asks you in Orca which pull request caused it, or whether the fix may go in that one, and your answer goes back to it. Features and verification are only recorded. Bugs and improvements go to the queue, a program that makes one bundle per cause and starts the oldest first, two at a time. One worker per bundle, an AI, reproduces the problem on screen, fixes it, and checks again. It opens a draft pull request, or pushes to an open one. After its report, the agent sums up the work and appends the images and the link of the pull request to the end of the ticket's body. With post_fix_comments set, the fixed lines and why they fix it also go in a comment on the pull request.";

export function draw(p) {
  const [left, main, side] = COLUMNS;
  const wide = p.width - MARGIN * 2;
  const [top, outside] = [32, 32 + HEAD];
  const inside = outside + CARD_H + PAD + 60;
  const [row1, row2, row3, row4] = [inside + HEAD, inside + 170, inside + 298, inside + 414];
  const bottom = row4 + heightOf(3) + PAD;
  const lastTop = bottom + 60;
  const last = lastTop + HEAD;
  const both = FRAMES[1] + FRAME_W - MARGIN; // the width of the frame around two columns

  p.frame(MARGIN, top, wide, HEAD + CARD_H + PAD, "Notion", "notion");
  p.frame(MARGIN, inside, both, bottom - inside, "aerosmith", "plane");
  p.frame(FRAMES[2], inside, FRAME_W, bottom - inside, "You", "user");
  p.frame(MARGIN, lastTop, wide, HEAD + CARD_H + PAD, "GitHub", "github");

  const body = p.card(left, outside, "Ticket body", "Images and the PR link", "file-text");
  const tickets = p.card(main, outside, "Your tickets", "", "ticket");
  const precheck = p.card(main, row1, "precheck", ["Looks every 30 min for", "new bodies and issues"], "terminal", PROGRAM);
  const skip = p.card(left, level(row2 + 8, 1), "Only recorded", "Features, verification", "moon", QUIET);
  const agent = p.card(main, row2, "The agent", ["Labels each task, finds", "the PR that caused it"], "sparkles", AI);
  const orca = p.card(side, row2, "Orca", ["Which PR caused it?", "May the fix go in it?"], "message-circle");
  const queue = p.card(main, row3, "Queue", ["One bundle per cause", "Oldest first, 2 at once"], "terminal", PROGRAM);
  const worker = p.card(main, row4, "Worker", ["One per bundle", "Reproduces on screen,", "fixes, checks again"], "sparkles", AI);
  const report = p.card(left, level(row4 + 16, 1), "The agent", "Sums up the work", "sparkles", AI);
  const comment = p.card(left, last, "PR comment", "Fixed lines and why", "message-square-text");
  const pr = p.card(main, last, "PR", "", "git-pull-request", FOCUS);

  // From a ticket to a pull request.
  const center = precheck.center;
  p.work([[center, tickets.bottom], [center, precheck.top - 3]]);
  p.work([[center, precheck.bottom], [center, agent.top - 3]]);
  p.label(center, (precheck.bottom + agent.top) / 2, { text: "Work" });
  p.work([[agent.left, agent.middle], [skip.right + 3, agent.middle]]);
  p.work([[center, agent.bottom], [center, queue.top - 3]]);
  p.label(center, (agent.bottom + queue.top) / 2, { text: "Bugs, improvements" });
  p.work([[center, queue.bottom], [center, worker.top - 3]]);
  const labels = (bottom + lastTop) / 2;
  p.work([[center, worker.bottom], [center, pr.top - 3]]);
  p.label(center + 20, labels, { text: "New draft, or a push to an open one" });

  // The agent and you.
  const asking = (agent.right + orca.left) / 2;
  p.work([[agent.right, agent.middle - 16], [orca.left - 3, agent.middle - 16]]);
  p.label(asking, agent.middle - 16, { text: "Asks" });
  p.work([[orca.left, agent.middle + 16], [agent.right + 3, agent.middle + 16]]);
  p.label(asking, agent.middle + 16, { text: "Reply", person: true });

  // The report.
  const outer = report.left - 13;
  p.work([[worker.left, worker.middle], [report.right + 3, worker.middle]]);
  p.label((worker.left + report.right) / 2, worker.middle, { text: "Report" });
  p.work([[report.left, report.middle], [outer, report.middle], [outer, body.middle], [body.left - 3, body.middle]]);
  p.label(outer, (outside + CARD_H + PAD + inside) / 2, { text: "Append" });
  p.optional([[report.center, report.bottom], [report.center, comment.top - 3]]);
  p.label(report.center, labels, { text: "post_fix_comments" });
}
