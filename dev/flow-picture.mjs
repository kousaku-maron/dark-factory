// Draws orca/assets/flow.svg, the picture of the flow that README.md and README.ja.md share.
// The words and the places of the cards and lines are in draw(). To draw it again, from the root:
//   npm install --prefix /tmp/flow-picture --ignore-scripts fontkit@2.0.4 geist@1.10.0 lucide-static@1.96.0 simple-icons@16.42.0
//   node dev/flow-picture.mjs /tmp/flow-picture
//
// Every letter becomes its outline, so the picture looks the same on every machine and no font is committed.
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const packages = process.argv[2];
if (!packages) throw new Error("Usage: node dev/flow-picture.mjs <folder of the npm packages>");
const MODULES = path.resolve(packages, "node_modules");
const OUT = path.join(path.dirname(fileURLToPath(import.meta.url)), "../orca/assets/flow.svg");
const fontkit = createRequire(path.join(MODULES, "x.js"))("fontkit");

const TITLE = "The flow of dark-factory";
const DESCRIPTION = "aerosmith opens a pull request from a ticket in Notion. moody-blues verifies the pull request and writes the result to the state. crazy-diamond reads the CI results and the comments of the pull request, fixes it, and pushes to it. It also reads the state when it is there. harvest links tickets, pull requests, and issues, and tracks the status of the tickets. The factory sends its proposals to you in Orca, and you answer them there. You look at the tickets, and at the pull request in VS Code. You merge it into main on GitHub. In a repository set up for it, auto-merge merges it.";

// --- Letters ---

const face = (name) => fontkit.openSync(path.join(MODULES, `geist/dist/fonts/geist-sans/Geist-${name}.ttf`));
const FACES = { medium: face("Medium"), regular: face("Regular") };
const COMMANDS = { moveTo: "M", lineTo: "L", quadraticCurveTo: "Q", bezierCurveTo: "C", closePath: "Z" };
const round = (n) => +n.toFixed(2);

// The path of a text that starts at 0,0 on its baseline, and its width.
function outline(text, size, faceName) {
  const font = FACES[faceName];
  const scale = size / font.unitsPerEm;
  const { glyphs, positions } = font.layout(text);
  let x = 0;
  let d = "";
  glyphs.forEach((glyph, i) => {
    const at = positions[i];
    for (const { command, args } of glyph.path.commands) {
      d += COMMANDS[command] + args.map((v, j) =>
        round(j % 2 ? -(v + at.yOffset) * scale : x + (v + at.xOffset) * scale)).join(" ");
    }
    x += at.xAdvance * scale;
  });
  return { d, width: x };
}

// --- Icons ---

const BRANDS = ["github", "notion"];
// Lucide has no bee. This one is drawn on the same 24 grid: feelers, two wings, and a striped body with a sting.
const BEE = '<path d="M10.4 8.6 9 5.2"/><path d="M13.6 8.6 15 5.2"/><path d="M8 12.2a4 4 0 0 1 8 0v3.3c0 2.9-1.8 4.9-4 6.3-2.2-1.4-4-3.4-4-6.3z"/><path d="M8 13.2h8"/><path d="M8.2 17h7.6"/><path d="M8 13C4.6 14.2 1.8 12.9 2 10.2 2.2 7.4 5.9 7 8.7 10"/><path d="M16 13c3.4 1.2 6.2-.1 6-2.8-.2-2.8-3.9-3.2-6.7-.2"/>';

function icon(name, x, y, size, color) {
  const file = path.join(MODULES, BRANDS.includes(name) ? "simple-icons" : "lucide-static", `icons/${name}.svg`);
  const shapes = name === "bee" ? BEE : fs.readFileSync(file, "utf8")
    .replace(/<!--[\s\S]*?-->/g, "").replace(/<title>.*?<\/title>/, "")
    .replace(/^[\s\S]*?<svg[^>]*>/, "").replace(/<\/svg>\s*$/, "").replace(/\s+/g, " ").trim();
  const paint = BRANDS.includes(name) ? `fill="${color}"`
    : `fill="none" stroke="${color}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"`;
  return `<g transform="translate(${round(x)} ${round(y)}) scale(${round(size / 24)})" ${paint}>${shapes}</g>`;
}

// --- Parts of the picture ---

const WHITE = "#ededed";
const GRAY = "#8f8f8f";
const BLACK = "#0a0a0a";
const ORANGE = "#ff9233";
const WIDTH = 850;
const HEIGHT = 768;
const CARD_W = 180;
const CARD_H = 56;
const SMALL = 11.5;

class Picture {
  frames = [];
  lines = [];
  cards = [];

  text(layer, x, y, text, size, faceName, color) {
    layer.push(`<path transform="translate(${round(x)} ${round(y)})" d="${outline(text, size, faceName).d}" fill="${color}"/>`);
  }

  frame(x, y, width, height, label, iconName) {
    this.frames.push(`<rect x="${x + 0.5}" y="${y + 0.5}" width="${width - 1}" height="${height - 1}" rx="14" fill="#fff" fill-opacity=".018" stroke="#fff" stroke-opacity=".11"/>`);
    this.frames.push(icon(iconName, x + 26, y + 14, 14, GRAY));
    this.text(this.frames, x + 48, y + 25.2, label, SMALL, "regular", GRAY);
  }

  card(x, y, name, note, iconName, { border = "#242424", fill = "#0c0c0c", color = WHITE } = {}) {
    const middle = y + CARD_H / 2;
    this.cards.push(`<rect x="${x + 0.5}" y="${y + 0.5}" width="${CARD_W - 1}" height="${CARD_H - 1}" rx="8" fill="${fill}" stroke="${border}"/>`);
    this.cards.push(icon(iconName, x + 16, middle - 9, 18, color));
    this.text(this.cards, x + 46, middle + (note ? -3.5 : 4.6), name, 13, "medium", color);
    if (note) this.text(this.cards, x + 46, middle + 14, note, SMALL, "regular", GRAY);
  }

  // A line through points, level or upright, with rounded corners.
  line(points, color, dash = "") {
    const step = (from, to) => [Math.sign(to[0] - from[0]) * 9, Math.sign(to[1] - from[1]) * 9];
    let d = `M${points[0].join(" ")}`;
    points.forEach((p, i) => {
      if (i === 0) return;
      if (p[0] !== points[i - 1][0] && p[1] !== points[i - 1][1]) throw new Error(`A slanted line: ${points.join(" / ")}`);
      if (i === points.length - 1) { d += `L${p.join(" ")}`; return; }
      const before = step(p, points[i - 1]);
      const after = step(p, points[i + 1]);
      d += `L${p[0] + before[0]} ${p[1] + before[1]}Q${p.join(" ")} ${p[0] + after[0]} ${p[1] + after[1]}`;
    });
    this.lines.push(`<path d="${d}" fill="none" stroke="${color}" stroke-width="1.25"${dash}/>`);
  }

  arrow(tip, from, color) {
    const angle = Math.atan2(tip[1] - from[1], tip[0] - from[0]) * 180 / Math.PI;
    this.lines.push(`<path d="M-4 -3L0 0L-4 3" transform="translate(${tip.join(" ")}) rotate(${angle})" fill="none" stroke="${color}" stroke-width="1.25" stroke-linecap="round" stroke-linejoin="round"/>`);
  }

  // Solid: the flow does not go on without it. The arrow is at the end, or at both ends.
  work(points, bothEnds = false) {
    const color = "#b4b4b4";
    this.line(points, color);
    this.arrow(points.at(-1), points.at(-2), color);
    if (bothEnds) this.arrow(points[0], points[1], color);
  }

  // Dotted: the flow goes on without it.
  optional(points) {
    const color = "#7a7a7a";
    this.line(points, color, ' stroke-dasharray="2 4"');
    this.arrow(points.at(-1), points.at(-2), color);
  }

  // A label on a line, made of one or two sides. The orange dot marks the side that a person does. Two sides mean
  // that either of them does it, and make the label white.
  label(centerX, centerY, ...sides) {
    const either = sides.length > 1;
    const faceName = either ? "medium" : "regular";
    const [pad, gap, height] = [11, 8, 24];
    const dot = (side) => (side.person ? 11 : 0);
    const widths = sides.map((side) => dot(side) + outline(side.text, SMALL, faceName).width);
    const width = Math.round(pad * 2 + widths.reduce((a, b) => a + gap * 2 + b));
    const left = Math.round(centerX - width / 2);
    const y = Math.round(centerY - height / 2);
    this.cards.push(`<rect x="${left + 0.5}" y="${y + 0.5}" width="${width - 1}" height="${height - 1}" rx="${(height - 1) / 2}" fill="${either ? WHITE : "#111"}" stroke="${either ? WHITE : "#2a2a2a"}"/>`);
    let x = left + pad;
    sides.forEach((side, i) => {
      if (i > 0) {
        this.cards.push(`<path d="M${round(x + gap + 2.5)} ${y + 6.5}L${round(x + gap - 2.5)} ${y + height - 6.5}" stroke="${BLACK}" stroke-opacity=".35" stroke-linecap="round"/>`);
        x += gap * 2;
      }
      if (side.person) this.cards.push(`<circle cx="${round(x + 3)}" cy="${y + height / 2}" r="3" fill="${ORANGE}"/>`);
      this.text(this.cards, x + dot(side), y + height / 2 + 4.2, side.text, SMALL, faceName, either ? BLACK : "#b8b8b8");
      x += widths[i];
    });
  }

  svg() {
    const lucide = fs.readFileSync(path.join(MODULES, "lucide-static/LICENSE"), "utf8").split("\n---")[0].trim();
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${WIDTH} ${HEIGHT}" width="${WIDTH}" height="${HEIGHT}" role="img" aria-labelledby="flow-title flow-desc">
<!-- Made by dev/flow-picture.mjs. Change that file, not this one.
Letters: outlines of Geist (SIL Open Font License 1.1).
Notion and GitHub marks: Simple Icons (CC0 1.0). The bee is drawn for this picture. The other icons: Lucide.

${lucide}
-->
<title id="flow-title">${TITLE}</title>
<desc id="flow-desc">${DESCRIPTION}</desc>
<defs>
<pattern id="dots" width="20" height="20" patternUnits="userSpaceOnUse"><circle cx="10" cy="10" r=".8" fill="#fff" fill-opacity=".17"/></pattern>
<radialGradient id="fade" cx=".5" cy=".45" r=".72"><stop offset=".35" stop-color="#fff"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></radialGradient>
<mask id="soft"><rect width="${WIDTH}" height="${HEIGHT}" fill="url(#fade)"/></mask>
<linearGradient id="edge" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#fff" stop-opacity=".16"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>
</defs>
<rect width="${WIDTH}" height="${HEIGHT}" rx="12" fill="#000"/>
<rect width="${WIDTH}" height="${HEIGHT}" fill="url(#dots)" mask="url(#soft)"/>
<rect x=".5" y=".5" width="${WIDTH - 1}" height="${HEIGHT - 1}" rx="11.5" fill="none" stroke="url(#edge)"/>
${[...this.frames, ...this.lines, ...this.cards].join("\n")}
</svg>
`;
  }
}

function draw() {
  const p = new Picture();
  const margin = 38;
  const pad = 26; // between a frame and its cards
  const frameW = CARD_W + pad * 2;
  const frames = [margin, (WIDTH - frameW) / 2, WIDTH - margin - frameW];
  const [notion, factory, github] = frames.map((x) => x + pad);
  const right = (x) => x + CARD_W;
  const [row1, row2, row3, stateRow, row4] = [74, 174, 258, 342, 470];
  const middle = (y) => y + CARD_H / 2;
  const [top, bottom, personTop] = [32, 552, 612];
  const personRow = personTop + 42;

  p.frame(frames[0], top, frameW, row1 + CARD_H + pad - top, "Notion", "notion");
  p.frame(frames[1], top, frameW, bottom - top, "Factory", "factory");
  p.frame(frames[2], top, frameW, bottom - top, "GitHub", "github");
  p.frame(margin, personTop, WIDTH - margin * 2, 42 + CARD_H + pad, "You", "user");

  p.card(notion, row1, "Tickets", "", "ticket");
  p.card(factory, row1, "harvest", "Links and tracks status", "bee");
  p.card(factory, row2, "aerosmith", "Opens PRs", "plane");
  p.card(factory, row3, "moody-blues", "Verifies PRs", "disc-3");
  // The state is a record and not an Automation, so its card is quieter than the others.
  p.card(factory, stateRow, "State", "Verification results", "file-text", { border: "#1d1d1d", fill: "#050505", color: GRAY });
  p.card(factory, row4, "crazy-diamond", "Fixes PRs", "gem");
  p.card(github, row1, "Issues", "From CI or people", "circle-dot");
  p.card(github, row2, "PR", "", "git-pull-request", { border: "#fafafa" });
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
  return p.svg();
}

fs.mkdirSync(path.dirname(OUT), { recursive: true });
fs.writeFileSync(OUT, draw());
