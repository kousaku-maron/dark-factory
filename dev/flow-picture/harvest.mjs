// How harvest links tickets and tracks their status, for its README.md and README.ja.md.
import { AI, CARD_H, COLUMNS, FRAMES, FRAME_W, HEAD, MARGIN, PAD, PROGRAM, QUIET, heightOf, level } from "./parts.mjs";

export const file = "orca/automations/harvest/assets/flow.svg";
export const height = 736;
export const title = "The flow of harvest";
export const description = "The precheck, a program, reads the issues and pull requests on GitHub and the tickets, either on Notion or as GitHub issues, every 15 minutes, links them, and compares them. When there is no difference, or you already know it, there is nothing to do. With fix_status set to auto for the cause, it writes the ticket's status without asking. A new difference goes to the agent, an AI, which looks for a ticket for issues and pull requests that have none. It asks you in Orca about the rest: fix it, link it, or leave it. ledger.py, a program, records your answer, and the next precheck writes the status you chose if the ticket is still as it was when harvest asked. With append_links set, it adds your links to the ticket's body. With hooks set, a hook skill, an AI, does other work, such as creating a ticket, when you choose it or on its own.";

export function draw(p) {
  const [left, main, side] = COLUMNS;
  const wide = p.width - MARGIN * 2;
  const [top, outside] = [32, 32 + HEAD];
  const inside = outside + CARD_H + PAD + 72;
  const [row1, row2] = [inside + 50, inside + 178];
  const bottom = row2 + heightOf(2) + PAD;
  const personTop = bottom + 60;

  p.frame(FRAMES[0], top, FRAME_W, HEAD + CARD_H + PAD, "GitHub", "github");
  p.frame(FRAMES[1], top, p.width - MARGIN - FRAMES[1], HEAD + CARD_H + PAD, "Notion or GitHub issues", "list-todo");
  p.frame(MARGIN, inside, wide, bottom - inside, "harvest", "bee");
  p.frame(MARGIN, personTop, wide, HEAD + heightOf(2) + PAD, "You", "user");

  const items = p.card(left, outside, "Issues and PRs", "", "circle-dot");
  const tickets = p.card(main, outside, "Tickets", "And their status", "ticket");
  const body = p.card(side, outside, "Ticket body", "Your links at its end", "link");
  const none = p.card(left, row1, "Nothing to do", ["No difference, or", "you already know"], "moon", QUIET);
  const precheck = p.card(main, row1, "precheck", ["Looks every 15 min,", "links, and compares"], "terminal", PROGRAM);
  const next = p.card(side, row1, "precheck", ["The next run writes", "what you chose"], "terminal", PROGRAM);
  const hook = p.card(left, row2, "Hook skill", ["Such as creating", "a ticket"], "sparkles", AI);
  const agent = p.card(main, row2, "The agent", ["Looks for the tickets", "issues and PRs lack"], "sparkles", AI);
  const ledger = p.card(side, level(row2 + 8, 1), "ledger.py", "Records your answer", "terminal", PROGRAM);
  const orca = p.card(main, personTop + HEAD, "Orca", ["Fix it, link it,", "or leave it"], "message-circle");

  // What the precheck reads, and what it does with a difference.
  const [read, fix] = [tickets.center - 30, tickets.center + 45];
  const readLane = inside - 49;
  p.work([[items.center, items.bottom], [items.center, readLane], [precheck.left + 24, readLane], [precheck.left + 24, precheck.top - 3]]);
  p.work([[read, tickets.bottom], [read, precheck.top - 3]]);
  p.optional([[fix, precheck.top], [fix, tickets.bottom + 3]]);
  p.label(fix + 6, inside - 20, { text: "fix_status: auto" });
  p.work([[precheck.left, precheck.middle], [none.right + 3, precheck.middle]]);
  p.work([[precheck.center, precheck.bottom], [precheck.center, agent.top - 3]]);
  p.label(precheck.center, (precheck.bottom + agent.top) / 2, { text: "New difference" });

  // Your answer, and what comes of it.
  const labels = (bottom + personTop) / 2;
  const gutter = (tickets.right + next.left) / 2;
  p.work([[agent.center, agent.bottom], [agent.center, orca.top - 3]]);
  p.label(agent.center, labels, { text: "Needs you" });
  p.work([[orca.right, orca.middle], [ledger.center, orca.middle], [ledger.center, ledger.bottom + 3]]);
  p.label(ledger.center, labels, { text: "Answer", person: true });
  p.work([[ledger.center, ledger.top], [ledger.center, next.bottom + 3]]);
  p.work([[next.left, next.middle], [gutter, next.middle], [gutter, tickets.middle], [tickets.right + 3, tickets.middle]]);
  p.label(gutter + 6, inside - 50, { text: "If still as asked" });
  p.optional([[next.center, next.top], [next.center, body.bottom + 3]]);
  p.label(next.center, inside - 20, { text: "append_links" });
  p.optional([[orca.left, orca.middle], [hook.center, orca.middle], [hook.center, hook.bottom + 3]]);
  p.label(hook.center, labels, { text: "hooks" });
}
