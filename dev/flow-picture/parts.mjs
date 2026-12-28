// The letters, the icons, and the page of every picture, and the frames, cards, lines, and labels of a flow.
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { problems } from "./check.mjs";
import { LOGOS, logo, logoCredits } from "./logos.mjs";

const COMMANDS = { moveTo: "M", lineTo: "L", quadraticCurveTo: "Q", bezierCurveTo: "C", closePath: "Z" };
const round = (n) => +n.toFixed(2);
const BRAND_NAMES = { notion: "Notion", github: "GitHub" };
const BRANDS = Object.keys(BRAND_NAMES);
// Lucide has no bee. This one is drawn on the same 24 grid: feelers, two wings, and a striped body with a sting.
const BEE = '<path d="M10.4 8.6 9 5.2"/><path d="M13.6 8.6 15 5.2"/><path d="M8 12.2a4 4 0 0 1 8 0v3.3c0 2.9-1.8 4.9-4 6.3-2.2-1.4-4-3.4-4-6.3z"/><path d="M8 13.2h8"/><path d="M8.2 17h7.6"/><path d="M8 13C4.6 14.2 1.8 12.9 2 10.2 2.2 7.4 5.9 7 8.7 10"/><path d="M16 13c3.4 1.2 6.2-.1 6-2.8-.2-2.8-3.9-3.2-6.7-.2"/>';

// The npm packages that hold the letters and the icons.
export class Packages {
  constructor(folder) {
    this.modules = path.resolve(folder, "node_modules");
    const fontkit = createRequire(path.join(this.modules, "x.js"))("fontkit");
    const face = (name) => fontkit.openSync(path.join(this.modules, `geist/dist/fonts/geist-sans/Geist-${name}.ttf`));
    this.faces = { semibold: face("SemiBold"), medium: face("Medium"), regular: face("Regular") };
    this.used = new Set(); // the icons drawn so far
  }

  // The path of a text that starts at 0,0 on its baseline, and its width. spacing: more room after each letter.
  outline(text, size, faceName, spacing = 0) {
    const font = this.faces[faceName];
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
      x += at.xAdvance * scale + spacing;
    });
    return { d, width: x };
  }

  icon(name, x, y, size, color) {
    this.used.add(name);
    if (LOGOS[name]) return logo(this.modules, name, x, y, size, color);
    const file = path.join(this.modules, BRANDS.includes(name) ? "simple-icons" : "lucide-static", `icons/${name}.svg`);
    const shapes = name === "bee" ? BEE : fs.readFileSync(file, "utf8")
      .replace(/<!--[\s\S]*?-->/g, "").replace(/<title>.*?<\/title>/, "")
      .replace(/^[\s\S]*?<svg[^>]*>/, "").replace(/<\/svg>\s*$/, "").replace(/\s+/g, " ").trim();
    const paint = BRANDS.includes(name) ? `fill="${color}"`
      : `fill="none" stroke="${color}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"`;
    return `<g transform="translate(${round(x)} ${round(y)}) scale(${round(size / 24)})" ${paint}>${shapes}</g>`;
  }

  // Who made the letters, the icons, and the logos.
  credits() {
    const used = [...this.used];
    const marks = BRANDS.filter((name) => this.used.has(name)).map((name) => BRAND_NAMES[name]);
    const icons = [];
    if (marks.length) icons.push(`${marks.join(" and ")} mark${marks.length > 1 ? "s" : ""}: Simple Icons (CC0 1.0).`);
    if (this.used.has("bee")) icons.push("The bee is drawn for this picture.");
    const licenses = [];
    if (used.some((name) => name !== "bee" && !BRANDS.includes(name) && !LOGOS[name])) {
      icons.push(`${icons.length ? "The other icons" : "Icons"}: Lucide.`);
      licenses.push(fs.readFileSync(path.join(this.modules, "lucide-static/LICENSE"), "utf8").split("\n---")[0].trim());
    }
    const logos = logoCredits(used.filter((name) => LOGOS[name]));
    if (logos) licenses.push(logos);
    return ["Letters: outlines of Geist (SIL Open Font License 1.1).", icons.join(" ")].filter(Boolean).join("\n")
      + licenses.map((text) => `\n\n${text}`).join("");
  }
}

// The whole SVG: the black page with its dots, and the body on it. defs: what the body refers to.
export function page({ width, height, title, description, credits, defs, body }) {
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" role="img" aria-labelledby="flow-title flow-desc">
<!-- Made by dev/flow-picture.mjs. Change that file, not this one.
${credits}
-->
<title id="flow-title">${title}</title>
<desc id="flow-desc">${description}</desc>
<defs>
<pattern id="dots" width="20" height="20" patternUnits="userSpaceOnUse"><circle cx="10" cy="10" r=".8" fill="#fff" fill-opacity=".17"/></pattern>
<radialGradient id="fade" cx=".5" cy=".45" r=".72"><stop offset=".35" stop-color="#fff"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></radialGradient>
<mask id="soft"><rect width="${width}" height="${height}" fill="url(#fade)"/></mask>
${defs}
</defs>
<rect width="${width}" height="${height}" rx="12" fill="#000"/>
<rect width="${width}" height="${height}" fill="url(#dots)" mask="url(#soft)"/>
${body.join("\n")}
</svg>
`;
}

// --- Parts of the picture ---

export const WHITE = "#ededed";
const GRAY = "#8f8f8f";
const BLACK = "#0a0a0a";
export const ORANGE = "#ff9233";
const WIDTH = 850;
const SMALL = 11.5;
const NOTE_LINE = 16;
export const CARD_W = 180;
export const CARD_H = 56; // with one note at most; each further line of the note adds NOTE_LINE
export const MARGIN = 38; // between the edge of the picture and its frames
export const PAD = 26; // between a frame and its cards
export const HEAD = 42; // from the top of a frame to its first card
export const FRAME_W = CARD_W + PAD * 2;
export const FRAMES = [MARGIN, (WIDTH - FRAME_W) / 2, WIDTH - MARGIN - FRAME_W]; // the left edges of three columns
export const COLUMNS = FRAMES.map((x) => x + PAD); // the left edges of their cards

// The top of a card with this many lines of notes that is level with a card with one line at y.
export const level = (y, lines) => y - (lines - 1) * NOTE_LINE / 2;
export const heightOf = (lines) => CARD_H + (lines - 1) * NOTE_LINE;

// How a card looks. What does no work, such as a file or an end, is quiet. The tag says what does the work.
export const QUIET = { border: "#1d1d1d", fill: "#050505", color: GRAY };
export const FOCUS = { border: "#fafafa" };
export const PROGRAM = { tag: "Program" };
export const AI = { tag: "AI" };

export class Picture {
  width = WIDTH;
  frames = [];
  lines = [];
  cards = [];
  // For check.mjs: where the boxes and the lines are. tooWide has what does not fit in its card.
  boxes = [];
  routes = [];
  tooWide = [];

  constructor(height, packages) {
    this.height = height;
    this.packages = packages;
  }

  box(kind, name, x, y, width, height) {
    this.boxes.push({ kind, name, x, y, width, height });
  }

  text(layer, x, y, text, size, faceName, color) {
    layer.push(`<path transform="translate(${round(x)} ${round(y)})" d="${this.packages.outline(text, size, faceName).d}" fill="${color}"/>`);
  }

  frame(x, y, width, height, label, iconName) {
    this.frames.push(`<rect x="${x + 0.5}" y="${y + 0.5}" width="${width - 1}" height="${height - 1}" rx="14" fill="#fff" fill-opacity=".018" stroke="#fff" stroke-opacity=".11"/>`);
    this.frames.push(this.packages.icon(iconName, x + 26, y + 14, 14, GRAY));
    this.text(this.frames, x + 48, y + 25.2, label, SMALL, "regular", GRAY);
    this.box("frame", label, x, y, width, height);
    this.box("heading", label, x + 26, y + 14, 22 + this.packages.outline(label, SMALL, "regular").width, 14);
  }

  // note: one line, or a list of lines. tag: a word at the right of the name. Returns the sides and the centers of the
  // card, which the lines start and end at.
  card(x, y, name, note, iconName, { border = "#242424", fill = "#0c0c0c", color = WHITE, tag = "" } = {}) {
    const notes = [note].flat().filter(Boolean);
    const height = heightOf(Math.max(notes.length, 1));
    const more = height - CARD_H;
    const center = y + height / 2;
    const nameY = center + (notes.length ? -3.5 - more / 2 : 4.6);
    this.cards.push(`<rect x="${x + 0.5}" y="${y + 0.5}" width="${CARD_W - 1}" height="${height - 1}" rx="8" fill="${fill}" stroke="${border}"/>`);
    this.cards.push(this.packages.icon(iconName, x + 16, center - 9, 18, color));
    this.text(this.cards, x + 46, nameY, name, 13, "medium", color);
    notes.forEach((line, i) => this.text(this.cards, x + 46, center + 14 - more / 2 + i * NOTE_LINE, line, SMALL, "regular", GRAY));
    const tagWidth = this.packages.outline(tag, SMALL, "regular").width;
    if (tag) this.text(this.cards, x + CARD_W - 14 - tagWidth, nameY, tag, SMALL, "regular", GRAY);

    const room = CARD_W - 46 - 10;
    const nameWidth = this.packages.outline(name, 13, "medium").width + (tag ? 12 + tagWidth + 4 : 0);
    for (const [text, width] of [[name, nameWidth], ...notes.map((line) => [line, this.packages.outline(line, SMALL, "regular").width])]) {
      if (width > room) this.tooWide.push(`"${text}" is ${Math.ceil(width - room)} too wide for its card`);
    }
    this.box("card", name, x, y, CARD_W, height);
    return { left: x, right: x + CARD_W, top: y, bottom: y + height, center: x + CARD_W / 2, middle: center };
  }

  // A line through points, level or upright, with rounded corners.
  line(points, color, dash = "") {
    this.routes.push(points);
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

  // Dotted: the flow goes on without it. In the picture of an Automation, it works only when you set it up. The
  // pictures of bot-network are the exception: there it is a wake-up.
  optional(points) {
    const color = "#7a7a7a";
    this.line(points, color, ' stroke-dasharray="2 4"');
    this.arrow(points.at(-1), points.at(-2), color);
  }

  // The time of a part, downward from its card. Messages go from one lane to another.
  lane(x, top, bottom) {
    this.frames.push(`<path d="M${x} ${top}V${bottom}" stroke="#fff" stroke-opacity=".16"/>`);
  }

  // A label on a line, made of one or two sides. The orange dot marks the side that a person does. Two sides mean
  // that either of them does it, and make the label white.
  label(centerX, centerY, ...sides) {
    const either = sides.length > 1;
    const faceName = either ? "medium" : "regular";
    const [pad, gap, height] = [11, 8, 24];
    const dot = (side) => (side.person ? 11 : 0);
    const widths = sides.map((side) => dot(side) + this.packages.outline(side.text, SMALL, faceName).width);
    const width = Math.round(pad * 2 + widths.reduce((a, b) => a + gap * 2 + b));
    const left = Math.round(centerX - width / 2);
    const y = Math.round(centerY - height / 2);
    this.cards.push(`<rect x="${left + 0.5}" y="${y + 0.5}" width="${width - 1}" height="${height - 1}" rx="${(height - 1) / 2}" fill="${either ? WHITE : "#111"}" stroke="${either ? WHITE : "#2a2a2a"}"/>`);
    this.box("label", sides.map((side) => side.text).join(" / "), left, y, width, height);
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

  svg(title, description) {
    const found = [...this.tooWide, ...problems(this)];
    if (found.length) throw new Error(`${title}:\n  ${found.join("\n  ")}`);
    const defs = '<linearGradient id="edge" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#fff" stop-opacity=".16"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>';
    const edge = `<rect x=".5" y=".5" width="${this.width - 1}" height="${this.height - 1}" rx="11.5" fill="none" stroke="url(#edge)"/>`;
    return page({
      width: this.width, height: this.height, title, description, credits: this.packages.credits(),
      defs, body: [edge, ...this.frames, ...this.lines, ...this.cards],
    });
  }
}
