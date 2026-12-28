// The parts of a hero picture: bots in circles with the logo of their service, the links between them, and a name.
import { ORANGE, WHITE, page } from "./parts.mjs";

const round = (n) => +n.toFixed(2);
const LOGO_SIZES = { orca: 70, grok: 54, muse: 58 }; // in a circle with a radius of 60

// The person a bot belongs to, around 0,0.
const OWNER = '<circle r="20" fill="#000"/><circle r="16" fill="#1c1c1c" stroke="#4a4a4a" stroke-width="1.3"/>'
  + '<g fill="none" stroke="#b4b4b4" stroke-width="1.9" stroke-linecap="round"><circle cy="-3.6" r="4"/><path d="M-7 8.2C-7 1.6 7 1.6 7 8.2"/></g>';

export class Hero {
  width = 1200;
  links = [];
  bots = [];
  words = [];

  constructor(height, packages) {
    this.height = height;
    this.packages = packages;
  }

  // The circles are drawn on the links, so a link goes from center to center.
  link(from, to) {
    this.links.push(`<path d="M${from.x} ${from.y}L${to.x} ${to.y}" stroke="#5a5a5a" stroke-width="1.6"/>`);
  }

  // A link with a message on its way. Draw it after the other links.
  message(from, to) {
    const at = `cx="${(from.x + to.x) / 2}" cy="${(from.y + to.y) / 2}"`;
    this.links.push(`<path d="M${from.x} ${from.y}L${to.x} ${to.y}" stroke="${ORANGE}" stroke-width="2.2"/>`);
    this.links.push(`<circle ${at} r="20" fill="url(#glow)"/><circle ${at} r="5" fill="${ORANGE}"/>`);
  }

  // active: the bot sends or gets the message.
  bot({ x, y, radius, service, active = false }) {
    const size = LOGO_SIZES[service] * radius / 60;
    this.bots.push(`<circle cx="${x}" cy="${y}" r="${radius + 7}" fill="#000"/>`);
    this.bots.push(`<circle cx="${x}" cy="${y}" r="${radius}" fill="url(#bot)" stroke="${active ? WHITE : "#3a3a3a"}" stroke-width="1.6"/>`);
    this.bots.push(this.packages.icon(service, x - size / 2, y - size / 2, size, WHITE));
    this.bots.push(`<g transform="translate(${round(x + radius * 0.78)} ${round(y + radius * 0.74)}) scale(${round(0.75 + radius / 200)})">${OWNER}</g>`);
  }

  name(centerX, baseline, text) {
    const { d, width } = this.packages.outline(text, 68, "semibold", -2.6);
    this.words.push(`<path transform="translate(${round(centerX - width / 2)} ${baseline})" d="${d}" fill="${WHITE}"/>`);
  }

  svg(title, description) {
    const defs = `<radialGradient id="glow"><stop stop-color="${ORANGE}" stop-opacity=".5"/><stop offset="1" stop-color="${ORANGE}" stop-opacity="0"/></radialGradient>
<linearGradient id="bot" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#181818"/><stop offset="1" stop-color="#0a0a0a"/></linearGradient>`;
    const edge = `<rect x=".5" y=".5" width="${this.width - 1}" height="${this.height - 1}" rx="11.5" fill="none" stroke="#fff" stroke-opacity=".14"/>`;
    return page({
      width: this.width, height: this.height, title, description, credits: this.packages.credits(),
      defs, body: [edge, ...this.links, ...this.bots, ...this.words],
    });
  }
}
