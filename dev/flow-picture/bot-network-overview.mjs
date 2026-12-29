// The parts of bot-network and what goes between them, for its README.md and README.ja.md.
import { AI, CARD_H, COLUMNS, HEAD, MARGIN, PAD, PROGRAM, heightOf } from "./parts.mjs";

export const file = "apps/bot-network/assets/overview.svg";
export const height = 590;
export const title = "The parts of bot-network";
export const description = "From your terminal, you add and stop bots on the relay with the bot-network command. The relay, a program, runs in your Cloudflare account. Requests and replies go both ways between the relay and each bot: research-bot on Orca and assistant-bot on Muse. The two bots have no line between them. For a wake-up, the relay calls the webhook of the Orca bot, and the Muse bot checks its signal URL on the relay.";

export function draw(p) {
  const [left, main, side] = COLUMNS;
  const wide = p.width - MARGIN * 2;
  const top = 32;
  const cloudTop = top + HEAD + CARD_H + PAD + 60;
  const cloudBottom = cloudTop + HEAD + heightOf(2) + PAD;
  const botsTop = cloudBottom + 76;

  p.frame(MARGIN, top, wide, HEAD + CARD_H + PAD, "You", "user");
  p.frame(MARGIN, cloudTop, wide, cloudBottom - cloudTop, "Your Cloudflare account", "cloud");
  p.frame(MARGIN, botsTop, wide, HEAD + CARD_H + PAD, "Bots", "bot");
  const terminal = p.card(main, top + HEAD, "Your terminal", "bot-network command", "terminal");
  const relay = p.card(main, cloudTop + HEAD, "The relay", ["Holds the messages", "and wakes the bots"], "arrow-left-right", PROGRAM);
  const orca = p.card(left, botsTop + HEAD, "research-bot", "On Orca", "orca", AI);
  const muse = p.card(side, botsTop + HEAD, "assistant-bot", "On Muse", "muse", AI);

  p.work([[terminal.center, terminal.bottom], [terminal.center, relay.top - 3]]);
  p.label(terminal.center, cloudTop - 30, { text: "Adds and stops bots", person: true });

  // Each bot has its messages on the outer line, and its wake-up on the inner one.
  const lane = cloudBottom + 38;
  const [orcaMessages, museMessages] = [orca.center - 30, muse.center + 30];
  const [orcaWake, museWake] = [orca.center + 60, muse.center - 60];
  p.work([[relay.left - 3, relay.middle], [orcaMessages, relay.middle], [orcaMessages, orca.top - 3]], true);
  p.work([[relay.right + 3, relay.middle], [museMessages, relay.middle], [museMessages, muse.top - 3]], true);
  p.label(orcaMessages, lane, { text: "Requests and replies" });
  p.label(museMessages, lane, { text: "Requests and replies" });
  p.optional([[relay.center - 20, relay.bottom], [relay.center - 20, lane], [orcaWake, lane], [orcaWake, orca.top - 3]]);
  p.optional([[museWake, muse.top], [museWake, lane], [relay.center + 20, lane], [relay.center + 20, relay.bottom + 3]]);
  p.label((orcaWake + relay.center - 20) / 2, lane, { text: "Calls the webhook" });
  p.label((museWake + relay.center + 20) / 2, lane, { text: "Checks the signal URL" });
}
