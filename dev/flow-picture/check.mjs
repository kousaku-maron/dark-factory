// Finds what makes a picture hard to read: boxes that overlap or leave the picture, a line that runs through a card or
// a heading, two lines that cross or run on each other, and a label that is not on exactly one line.

const overlap = (a, b) => a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;

// The straight pieces of a line as boxes without a width.
function pieces(points) {
  return points.slice(1).map((to, i) => {
    const from = points[i];
    return {
      x: Math.min(from[0], to[0]), y: Math.min(from[1], to[1]),
      width: Math.abs(from[0] - to[0]), height: Math.abs(from[1] - to[1]),
    };
  });
}

const touches = (route, box) => pieces(route).some((piece) => overlap(piece, box));
const crosses = (one, other) => pieces(one).some((a) => pieces(other).some((b) =>
  a.x <= b.x + b.width && b.x <= a.x + a.width && a.y <= b.y + b.height && b.y <= a.y + a.height));
const at = (route) => `the line from ${route[0].join(",")} to ${route.at(-1).join(",")}`;

// What is wrong in the picture, one sentence each.
export function problems({ width, height, boxes, routes }) {
  const found = [];
  const solid = boxes.filter((box) => box.kind !== "frame");
  for (const box of boxes) {
    if (box.x < 0 || box.y < 0 || box.x + box.width > width || box.y + box.height > height) {
      found.push(`The ${box.kind} "${box.name}" leaves the picture`);
    }
  }
  solid.forEach((a, i) => solid.slice(i + 1).forEach((b) => {
    if (overlap(a, b)) found.push(`The ${a.kind} "${a.name}" overlaps the ${b.kind} "${b.name}"`);
  }));
  for (const box of solid) {
    const on = routes.filter((route) => touches(route, box));
    if (box.kind === "label" && on.length !== 1) found.push(`The label "${box.name}" is on ${on.length} lines`);
    if (box.kind !== "label") on.forEach((route) => found.push(`The ${box.kind} "${box.name}" is under ${at(route)}`));
  }
  routes.forEach((a, i) => routes.slice(i + 1).forEach((b) => {
    if (crosses(a, b)) found.push(`Two lines meet: ${at(a)}, and ${at(b)}`);
  }));
  return found;
}
