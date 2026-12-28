// One request and its reply, from top to bottom in time, for the README.md and README.ja.md of apps/bot-network.
import { AI, COLUMNS, MARGIN, PAD, PROGRAM, QUIET } from "./parts.mjs";

const ROW = 36; // from one message to the next
const FIRST = 32; // from the top of a frame to its first message
const LAST = 26; // from the last message to the bottom of its frame

export const file = "apps/bot-network/assets/exchange.svg";
export const height = 740;
export const title = "One request and its reply";
export const description = "From top to bottom in time. First, research-bot on Orca sends a request to the relay, gets its number, and ends without waiting. Second, assistant-bot on Muse checks its signal URL and gets a wake-up, which says that something may be waiting. It reads the request, does the work, and replies with the answer. Third, the relay wakes research-bot by its webhook, and research-bot reads the answer. Solid lines are requests and replies, and dotted lines are wake-ups.";

export function draw(p) {
  const [left, main, side] = COLUMNS;
  const wide = p.width - MARGIN * 2;
  const asker = p.card(left, 32, "research-bot", "On Orca", "orca", AI);
  const relay = p.card(main, 32, "The relay", "bot-network", "arrow-left-right", PROGRAM);
  const helper = p.card(side, 32, "assistant-bot", "On Muse", "muse", AI);

  const arrow = (kind, from, to, y, text) => {
    p[kind]([[from.center, y], [to.center + Math.sign(from.center - to.center) * 2, y]]);
    p.label((from.center + to.center) / 2, y, { text });
  };
  const message = (...way) => arrow("work", ...way);
  const wakeUp = (...way) => arrow("optional", ...way);

  const ask = asker.bottom + 24;
  const number = ask + FIRST + ROW;
  message(asker, relay, ask + FIRST, "send: the request");
  message(relay, asker, number, "Its number");
  const ends = p.card(left, number + 20, "The run ends", "Without waiting", "moon", QUIET);
  p.frame(MARGIN, ask, wide, ends.bottom + PAD - ask, "1  Ask", "send");

  const answer = ends.bottom + PAD + 16;
  const request = answer + FIRST + ROW * 3;
  wakeUp(helper, relay, answer + FIRST, "Checks the signal URL");
  wakeUp(relay, helper, answer + FIRST + ROW, "Wake-up");
  message(helper, relay, answer + FIRST + ROW * 2, "read");
  message(relay, helper, request, "The request");
  const work = p.card(side, request + 20, "The work", "Does what was asked", "sparkles", AI);
  const reply = work.bottom + 20;
  message(helper, relay, reply, "reply: the answer");
  p.frame(MARGIN, answer, wide, reply + LAST - answer, "2  Answer", "sparkles");

  const back = reply + LAST + 16;
  const last = back + FIRST + ROW * 2;
  wakeUp(relay, asker, back + FIRST, "Wake-up: calls webhook");
  message(asker, relay, back + FIRST + ROW, "read");
  message(relay, asker, last, "The answer");
  p.frame(MARGIN, back, wide, last + LAST - back, "3  Receive", "inbox");

  for (const lane of [asker, relay, helper]) p.lane(lane.center, lane.bottom, last + LAST);
}
