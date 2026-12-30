import {
  findBotInSnapshot,
  matchHostAndBotForContext,
  pickDefaultHostForNonBot,
} from './domain.js'
import { UI } from './ui-text.js'

export function contextKey(context) {
  if (!context) {
    return '__null__'
  }
  return `${context.workspaceId ?? ''}\0${context.displayName ?? ''}\0${context.branch ?? ''}`
}

export function hostDisplayLabel(hostId, hosts) {
  const found = hosts.find((h) => h.hostId === hostId)
  if (!found) {
    return hostId
  }
  return found.isLocal ? UI.localHostLabel : found.label
}

export function resolveSelectedBot(snapshot, selectedBotDir) {
  if (!snapshot || !Array.isArray(snapshot.bots) || snapshot.bots.length === 0) {
    return null
  }
  return snapshot.bots.find((b) => b.dirName === selectedBotDir) ?? snapshot.bots[0]
}

export function resolveContextAction(
  hosts,
  context,
  currentHostId,
  snapshotsByHost,
) {
  const match = matchHostAndBotForContext(hosts, context, snapshotsByHost)
  if (match.kind === 'bot') {
    const botHint = { dirName: match.dirName, displayName: match.displayName }
    const cached = snapshotsByHost[match.hostId]
    if (match.hostId === currentHostId && cached) {
      const matchedBot = findBotInSnapshot(cached, botHint)
      if (matchedBot) {
        return {
          kind: 'reuse-bot',
          hostId: match.hostId,
          botDir: matchedBot.dirName,
          isBotContext: true,
        }
      }
      return {
        kind: 'keep-current',
        isBotContext: false,
      }
    }
    return {
      kind: 'fetch-bot',
      hostId: match.hostId,
      botHint,
      isBotContext: true,
    }
  }

  const currentSnapshot = currentHostId ? snapshotsByHost[currentHostId] : undefined
  if (currentSnapshot && currentSnapshot.bots.length > 0) {
    return {
      kind: 'keep-current',
      isBotContext: false,
    }
  }

  const fallbackHostId = pickDefaultHostForNonBot(hosts, snapshotsByHost)
  if (!fallbackHostId) {
    return {
      kind: 'none',
      isBotContext: false,
    }
  }
  return {
    kind: 'fetch-fallback',
    hostId: fallbackHostId,
    nonBotSearch: true,
    isBotContext: false,
  }
}
