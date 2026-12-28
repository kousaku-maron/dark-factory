// The flow of the whole factory, for README.md and README.ja.md at the root.
import { CARD_H, CARD_W, COLUMNS, FOCUS, FRAMES, FRAME_W, HEAD, MARGIN, PAD, QUIET } from "./parts.mjs";

export const file = "orca/assets/flow.svg";
export const height = 768;
export const title = "The flow of dark-factory";
export const description = "aerosmith opens a pull request from a ticket in Notion. moody-blues verifies the pull request and writes the result to the state. crazy-diamond reads the CI results and the comments of the pull request, fixes it, and pushes to it. It also reads the state when it is there. harvest links tickets, pull requests, and issues, and tracks the status of the tickets. The factory sends its proposals to you in Orca, and you answer them there. You look at the tickets, and at the pull request in VS Code. You merge it into main on GitHub. In a repository set up for it, auto-merge merges it.";

export function draw(p) {
  const [notion, factory, github] = COLUMNS;
  const right = (x) => x + CARD_W;
  const middle = (y) => y + CARD_H / 2;
  const [row1, row2, row3, stateRow, row4] = [74, 174, 258, 342, 470];
  const [top, bottom, personTop] = [32, 552, 612];
  const personRow = personTop + HEAD;

  p.frame(FRAMES[0], top, FRAME_W, row1 + CARD_H + PAD - top, "Notion", "notion");
  p.frame(FRAMES[1], top, FRAME_W, bottom - top, "Factory", "factory");
  p.frame(FRAMES[2], top, FRAME_W, bottom - top, "GitHub", "github");
  p.frame(MARGIN, personTop, p.width - MARGIN * 2, HEAD + CARD_H + PAD, "You", "user");

  p.card(notion, row1, "Tickets", "", "ticket");
  p.card(factory, row1, "harvest", "Links and tracks status", "bee");
  p.card(factory, row2, "aerosmith", "Opens PRs", "plane");
  p.card(factory, row3, "moody-blues", "Verifies PRs", "disc-3");
  // The state is a record and not an Automation, so its card is quieter than the others.
  p.card(factory, stateRow, "State", "Verification results", "file-text", QUIET);
  p.card(factory, row4, "crazy-diamond", "Fixes PRs", "gem");
  p.card(github, row1, "Issues", "From CI or people", "circle-dot");
  p.card(github, row2, "PR", "", "git-pull-request", FOCUS);
  p.card(github, row4, "main", "", "git-branch");
  p.card(factory, personRow, "Orca", "Answer Needs you", "message-circle");
  p.card(github, personRow, "VS Code", "Review Desk", "code-xml");

  // harvest reads the issues, the pull requests, and the tickets, and writes to the tickets.
  const center = factory + CARD_W / 2;
  const between = (above, below) => (above + CARD_H + below) / 2;
  const [verify, read, push] = [github + 14, github + 30, github + 46];
  p.work([[github, middle(row1)], [right(factory) + 3, middle(row1)]]);
  p.work([[read, row2], [read, between(row1, row2)], [center, between(row1, row2)], [center, row1 + CARD_H + 3]]);
  p.work([[right(notion) + 3, middle(row1)], [factory - 3, middle(row1)]], true);
  // From a ticket to a pull request, and around the loop of verifying and fixing.
  const start = notion + CARD_W - 60;
  p.work([[start, row1 + CARD_H], [start, middle(row2)], [factory - 3, middle(row2)]]);
  p.work([[right(factory), middle(row2)], [github - 3, middle(row2)]]);
  p.work([[verify, row2 + CARD_H], [verify, middle(row3)], [right(factory) + 3, middle(row3)]]);
  // crazy-diamond reads the pull request itself and pushes to it, so it also works without moody-blues. The two meet
  // only in the state.
  const [readLane, pushLane] = [stateRow + CARD_H + 24, row4 - 22];
  p.work([[read, row2 + CARD_H], [read, readLane], [center, readLane], [center, row4 - 3]]);
  p.label((center + read) / 2, readLane, { text: "CI results / Comments" });
  p.work([[center + 45, row4], [center + 45, pushLane], [push, pushLane], [push, row2 + CARD_H + 3]]);
  const state = center - 45;
  p.work([[state, row3 + CARD_H], [state, stateRow - 3]]);
  p.optional([[state, stateRow + CARD_H], [state, row4 - 3]]);
  // The merge, between crazy-diamond's push and the line to VS Code.
  const viewPr = right(github) + 15;
  const merge = (push + viewPr) / 2;
  p.work([[merge, row2 + CARD_H], [merge, row4 - 3]]);
  p.label(merge, between(row2, row4), { text: "You", person: true }, { text: "auto-merge" });

  // The factory as a whole asks, and the person answers, on two lines side by side.
  const labels = (bottom + personTop) / 2;
  const [proposal, answer] = [center - 45, center + 45];
  p.work([[proposal, bottom], [proposal, personRow - 3]]);
  p.work([[answer, personRow], [answer, bottom + 3]]);
  p.label(proposal, labels, { text: "Proposal" });
  p.label(answer, labels, { text: "Answer", person: true });
  // A person looks at the tickets in Notion itself, so that line ends at the frame and not at a card.
  const viewTickets = notion + 60;
  p.optional([[viewTickets, row1 + CARD_H], [viewTickets, personTop - 3]]);
  p.optional([[right(github), middle(row2)], [viewPr, middle(row2)], [viewPr, middle(personRow)], [right(github) + 3, middle(personRow)]]);
  p.label(viewTickets, labels, { text: "View", person: true });
  p.label(viewPr, labels, { text: "View", person: true });
}
