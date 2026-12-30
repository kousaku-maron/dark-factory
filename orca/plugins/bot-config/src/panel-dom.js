const SVG_NS = 'http://www.w3.org/2000/svg'

const ICONS = {
  bot: [
    'M12 8V4H8',
    'M4 11a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z',
    'M2 14h2',
    'M20 14h2',
    'M9 13v2',
    'M15 13v2',
  ],
  refresh: [
    'M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8',
    'M3 3v5h5',
    'M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16',
    'M16 16h5v5',
  ],
  plus: ['M12 5v14', 'M5 12h14'],
  close: ['M18 6 6 18', 'm6 6 12 12'],
  chevronRight: ['m9 18 6-6-6-6'],
  check: ['M20 6 9 17l-5-5'],
  search: ['M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16z', 'm21 21-4.3-4.3'],
  up: ['m18 15-6-6-6 6'],
  down: ['m6 9 6 6 6-6'],
  worker: [
    'M12 3a3 3 0 0 0-3 3v1h6V6a3 3 0 0 0-3-3z',
    'M5 11a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2z',
    'm9 15 2 2 4-4',
  ],
  claude: [
    'M12 3v18',
    'M3 12h18',
    'm5.6 5.6 12.8 12.8',
    'm18.4 5.6-12.8 12.8',
  ],
  codex: [
    'm7 8-4 4 4 4',
    'm17 8 4 4-4 4',
    'm14 4-4 16',
  ],
  antigravity: [
    'm12 3 2.4 6.6L21 12l-6.6 2.4L12 21l-2.4-6.6L3 12l6.6-2.4z',
  ],
  automation: [
    'M12 2v4',
    'M12 18v4',
    'm4.93 4.93 2.83 2.83',
    'm16.24 16.24 2.83 2.83',
    'M2 12h4',
    'M18 12h4',
    'm4.93 19.07 2.83-2.83',
    'm16.24 7.76 2.83-2.83',
  ],
  bolt: ['M13 2 3 14h9l-1 8 10-12h-9l1-8z'],
}

export function svgIcon(name, size = 15, className = '') {
  const svg = document.createElementNS(SVG_NS, 'svg')
  svg.setAttribute('width', String(size))
  svg.setAttribute('height', String(size))
  svg.setAttribute('viewBox', '0 0 24 24')
  svg.setAttribute('fill', 'none')
  svg.setAttribute('stroke', 'currentColor')
  svg.setAttribute('stroke-width', '1.85')
  svg.setAttribute('stroke-linecap', 'round')
  svg.setAttribute('stroke-linejoin', 'round')
  svg.setAttribute('aria-hidden', 'true')
  if (className) {
    svg.setAttribute('class', className)
  }
  const paths = ICONS[name] ?? ICONS.worker
  for (const d of paths) {
    const path = document.createElementNS(SVG_NS, 'path')
    path.setAttribute('d', d)
    svg.appendChild(path)
  }
  return svg
}

export function agentIconName(agent) {
  if (agent === 'claude') return 'claude'
  if (agent === 'codex') return 'codex'
  if (agent === 'antigravity') return 'antigravity'
  return 'worker'
}

export function el(tag, attrs, ...children) {
  const node = document.createElement(tag)
  let deferredValue
  if (attrs) {
    for (const [key, value] of Object.entries(attrs)) {
      if (value === undefined || value === null || value === false) continue
      if (key === 'className') {
        node.className = value
      } else if (key === 'disabled') {
        node.disabled = Boolean(value)
      } else if (key === 'checked') {
        node.checked = Boolean(value)
      } else if (key === 'value') {
        deferredValue = String(value)
      } else if (key.startsWith('on') && typeof value === 'function') {
        node.addEventListener(key.slice(2).toLowerCase(), value)
      } else {
        node.setAttribute(key, String(value))
      }
    }
  }
  for (const child of children.flat()) {
    if (child === undefined || child === null || child === false) continue
    node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child)
  }
  if (deferredValue !== undefined) {
    node.value = deferredValue
  }
  return node
}

export function spinnerEl(small = false) {
  return el('span', {
    className: small ? 'spinner spinner-sm' : 'spinner',
    'aria-hidden': 'true',
  })
}
