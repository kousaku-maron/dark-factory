// The hero picture of apps/bot-network/README.md and its README.ja.md.
import { Hero } from "./hero.mjs";

export const file = "apps/bot-network/assets/hero.svg";
export const height = 520;
export const title = "bot-network";
export const description = "Nine bots of Orca, Muse, and Grok Bot, each with its owner, are linked in a network around the name bot-network. A message is on its way between an Orca bot and a Muse bot.";
export const Canvas = Hero;

export function draw(p) {
  const orcaLeft = { x: 170, y: 140, radius: 66, service: "orca" };
  const grokTop = { x: 400, y: 86, radius: 48, service: "grok" };
  const museLeft = { x: 120, y: 382, radius: 52, service: "muse" };
  const grokBottom = { x: 365, y: 424, radius: 60, service: "grok" };
  const orcaBottom = { x: 640, y: 440, radius: 48, service: "orca" };
  const museBottom = { x: 845, y: 410, radius: 64, service: "muse", active: true };
  const grokRight = { x: 1085, y: 352, radius: 54, service: "grok" };
  const orcaRight = { x: 1030, y: 118, radius: 66, service: "orca", active: true };
  const museTop = { x: 770, y: 84, radius: 46, service: "muse" };

  const around = [orcaLeft, grokTop, museTop, orcaRight, grokRight, museBottom, orcaBottom, grokBottom, museLeft];
  around.forEach((bot, i) => p.link(bot, around[(i + 1) % around.length]));
  p.link(grokTop, grokBottom);
  p.message(orcaRight, museBottom);
  around.forEach((bot) => p.bot(bot));
  p.name(600, 282, "bot-network");
}
