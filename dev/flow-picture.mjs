// Draws the pictures of the READMEs. English and Japanese READMEs share each one. To draw all of them again, from the root:
//   npm install --prefix /tmp/flow-picture --ignore-scripts fontkit@2.0.4 geist@1.10.0 lucide-static@1.96.0 simple-icons@16.42.0 @lobehub/icons-static-svg@1.107.0
//   node dev/flow-picture.mjs /tmp/flow-picture
//
// Each picture has a file in dev/flow-picture/ with its words and the places of its cards and lines. To add one, add
// its file there and to PICTURES. parts.mjs holds what they are drawn with, logos.mjs the logos, and hero.mjs the parts of
// a hero picture. check.mjs stops a picture of a flow that is hard to read, such as one with a line through a card,
// before it is written.
//
// Every letter becomes its outline, so the pictures look the same on every machine and no font is committed.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import * as aerosmith from "./flow-picture/aerosmith.mjs";
import * as botNetworkExchange from "./flow-picture/bot-network-exchange.mjs";
import * as botNetworkHero from "./flow-picture/bot-network-hero.mjs";
import * as botNetworkOverview from "./flow-picture/bot-network-overview.mjs";
import * as crazyDiamond from "./flow-picture/crazy-diamond.mjs";
import * as flow from "./flow-picture/flow.mjs";
import * as harvest from "./flow-picture/harvest.mjs";
import * as moodyBlues from "./flow-picture/moody-blues.mjs";
import * as oneRun from "./flow-picture/one-run.mjs";
import { Packages, Picture } from "./flow-picture/parts.mjs";
import * as verifyAndFix from "./flow-picture/verify-and-fix.mjs";

const PICTURES = [flow, oneRun, verifyAndFix, aerosmith, moodyBlues, crazyDiamond, harvest, botNetworkHero, botNetworkOverview, botNetworkExchange];
const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");

const folder = process.argv[2];
if (!folder) throw new Error("Usage: node dev/flow-picture.mjs <folder of the npm packages>");

// Draw all before writing any, so that a problem in one changes no file.
const drawn = PICTURES.map(({ file, height, title, description, draw, Canvas = Picture }) => {
  const picture = new Canvas(height, new Packages(folder));
  draw(picture);
  return [path.join(ROOT, file), picture.svg(title, description)];
});
for (const [file, svg] of drawn) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, svg);
}
