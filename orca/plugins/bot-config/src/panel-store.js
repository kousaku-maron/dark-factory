import { findBotInSnapshot, formatUnknownError } from './domain.js'
import {
  contextKey,
  resolveContextAction,
  resolveSelectedBot,
} from './bot-selection.js'
import { buildDeleteRowPayload, buildModalSavePayload } from './model-edit.js'
import {
  apiErrorToPanelError,
  beginModalSave,
  closeModal,
  failModalSave,
} from './request-state.js'
import { buildSettingModalSavePayload } from './setting-edit.js'
import { UI } from './ui-text.js'

const REQUEST_TIMEOUT_MS = 90_000
const orca = window.orca

// Every change to the panel's state is made in this file. Other files read it
// and call the functions below.
export const state = {
  loading: false,
  initialized: false,
  deletingKey: null,
  error: null,
  notice: null,
  hosts: [],
  selectedHostId: '',
  snapshotsByHost: {},
  selectedBotDir: '',
  isBotContext: false,
  modal: null,
  latestContext: null,
  hasContextEvent: false,
  lastHandledContextKey: '',
  hostsLoaded: false,
  loadSeq: 0,
  pendingHostLoad: null,
}

let drawPanel = () => {}

export function onRender(draw) {
  drawPanel = draw
}

export function render() {
  drawPanel()
}

export function activeSnapshot() {
  return state.selectedHostId ? (state.snapshotsByHost[state.selectedHostId] ?? null) : null
}

export function activeBot() {
  return resolveSelectedBot(activeSnapshot(), state.selectedBotDir)
}

export function isBusy() {
  return state.loading || state.deletingKey !== null || Boolean(state.modal?.saving)
}

export function setModal(modal) {
  state.modal = modal
}

export function showModal(modal) {
  state.modal = modal
  render()
}

export function requestCloseModal() {
  if (!state.modal) return
  const next = closeModal(state.modal)
  if (next === state.modal) return
  state.modal = null
  render()
}

export function dismissError() {
  state.error = null
  render()
}

export function dismissNotice() {
  state.notice = null
  render()
}

export function selectBot(dirName) {
  state.selectedBotDir = dirName
  state.modal = null
  state.notice = null
  render()
}

function applySnapshot(hostId, snapshot, botHint) {
  state.snapshotsByHost[hostId] = snapshot
  if (snapshot.bots.length === 0) {
    state.selectedBotDir = ''
    state.isBotContext = false
    return
  }
  if (botHint) {
    const matched = findBotInSnapshot(snapshot, botHint)
    if (matched) {
      state.selectedBotDir = matched.dirName
      state.isBotContext = true
      return
    }
    state.selectedBotDir = snapshot.bots[0].dirName
    state.isBotContext = false
    return
  }
  if (state.latestContext) {
    const action = resolveContextAction(
      state.hosts,
      state.latestContext,
      hostId,
      state.snapshotsByHost,
    )
    if (action.kind === 'reuse-bot') {
      state.selectedBotDir = action.botDir
      state.isBotContext = true
      return
    }
  }
  state.isBotContext = false
  if (!snapshot.bots.some((b) => b.dirName === state.selectedBotDir)) {
    state.selectedBotDir = snapshot.bots[0].dirName
  }
}

async function fetchSnapshotForHost(hostId, options = {}) {
  if (state.loading) {
    state.pendingHostLoad = {
      hostId,
      botHint: options.botHint,
      nonBotSearch: options.nonBotSearch,
    }
    return
  }
  const seq = ++state.loadSeq
  state.loading = true
  state.error = null
  state.notice = null
  state.selectedHostId = hostId
  render()

  try {
    const res = await orca.plugin.request(
      'botConfig.snapshot',
      { hostId },
      { timeoutMs: REQUEST_TIMEOUT_MS },
    )
    if (seq !== state.loadSeq) return
    if (!res.ok) {
      state.error = apiErrorToPanelError(res)
      return
    }
    if (options.nonBotSearch && res.bots.length === 0) {
      state.snapshotsByHost[hostId] = res
      const action = resolveContextAction(
        state.hosts,
        null,
        hostId,
        state.snapshotsByHost,
      )
      if (action.kind === 'fetch-fallback' && action.hostId !== hostId) {
        state.pendingHostLoad = { hostId: action.hostId, nonBotSearch: true }
        return
      }
    }
    applySnapshot(hostId, res, options.botHint)
  } catch (err) {
    if (seq === state.loadSeq) {
      state.error = { kind: 'connection', message: formatUnknownError(err) }
    }
  } finally {
    if (seq === state.loadSeq) {
      state.loading = false
      state.initialized = true
      const next = state.pendingHostLoad
      state.pendingHostLoad = null
      render()
      if (next) {
        void fetchSnapshotForHost(next.hostId, next)
      }
    }
  }
}

export async function handleWorkspaceContext(context) {
  const key = contextKey(context)
  const hadEvent = state.hasContextEvent
  state.latestContext = context
  state.hasContextEvent = true
  if (!state.hostsLoaded) return
  if (hadEvent && key === state.lastHandledContextKey) return
  state.lastHandledContextKey = key

  const action = resolveContextAction(
    state.hosts,
    context,
    state.selectedHostId,
    state.snapshotsByHost,
  )

  if (action.kind === 'reuse-bot') {
    state.isBotContext = true
    if (state.selectedBotDir !== action.botDir) {
      state.selectedBotDir = action.botDir
      state.modal = null
      state.notice = null
    }
    state.error = null
    render()
    return
  }

  if (action.kind === 'fetch-bot') {
    state.isBotContext = true
    state.modal = null
    await fetchSnapshotForHost(action.hostId, { botHint: action.botHint })
    return
  }

  state.isBotContext = false
  if (action.kind === 'keep-current') {
    render()
    return
  }
  if (action.kind === 'fetch-fallback') {
    await fetchSnapshotForHost(action.hostId, { nonBotSearch: true })
    return
  }
  render()
}

async function readInitialWorkspaceContext() {
  if (!orca.host.has('workspace.readContext')) {
    return null
  }
  return orca.host.call('workspace.readContext', {}).catch(() => null)
}

export async function initializePanel() {
  state.loading = true
  state.error = null
  state.notice = null
  render()

  try {
    const [initialContext, hostInfo] = await Promise.all([
      readInitialWorkspaceContext(),
      orca.plugin.request('botConfig.listHosts', undefined, {
        timeoutMs: REQUEST_TIMEOUT_MS,
      }),
    ])
    state.hosts = hostInfo.hosts
    state.hostsLoaded = true

    if (!state.hasContextEvent) {
      state.latestContext = initialContext
      state.hasContextEvent = true
    }
    state.lastHandledContextKey = contextKey(state.latestContext)

    if (hostInfo.hosts.length === 0) {
      state.selectedHostId = ''
      state.error = { kind: 'connection', message: UI.noHostAvailable }
      state.loading = false
      state.initialized = true
      render()
      return
    }

    const action = resolveContextAction(
      hostInfo.hosts,
      state.latestContext,
      '',
      state.snapshotsByHost,
    )
    state.loading = false

    if (action.kind === 'fetch-bot') {
      state.isBotContext = true
      await fetchSnapshotForHost(action.hostId, { botHint: action.botHint })
      return
    }

    state.isBotContext = false
    const targetHostId =
      action.kind === 'fetch-fallback' ? action.hostId : (hostInfo.selectedHostId ?? '')
    if (!targetHostId) {
      state.selectedHostId = ''
      state.error = { kind: 'connection', message: UI.noHostAvailable }
      state.initialized = true
      render()
      return
    }
    await fetchSnapshotForHost(targetHostId, { nonBotSearch: true })
  } catch (err) {
    state.error = { kind: 'connection', message: formatUnknownError(err) }
    state.loading = false
    state.initialized = true
    render()
  }
}

export async function reloadPanel() {
  if (isBusy()) return
  const currentHostId = state.selectedHostId
  if (!currentHostId) {
    await initializePanel()
    return
  }

  state.loading = true
  state.error = null
  state.notice = null
  const seq = ++state.loadSeq
  render()

  try {
    const hostInfo = await orca.plugin.request('botConfig.listHosts', undefined, {
      timeoutMs: REQUEST_TIMEOUT_MS,
    })
    if (seq !== state.loadSeq) return
    state.hosts = hostInfo.hosts
    state.hostsLoaded = true

    let targetHostId = currentHostId
    if (!hostInfo.hosts.some((h) => h.hostId === currentHostId)) {
      const action = resolveContextAction(hostInfo.hosts, null, '', {})
      targetHostId =
        action.kind === 'fetch-fallback' ? action.hostId : (hostInfo.selectedHostId ?? '')
    }
    if (!targetHostId) {
      state.selectedHostId = ''
      state.error = { kind: 'connection', message: UI.noHostAvailable }
      return
    }
    state.selectedHostId = targetHostId
    const res = await orca.plugin.request(
      'botConfig.snapshot',
      { hostId: targetHostId },
      { timeoutMs: REQUEST_TIMEOUT_MS },
    )
    if (seq !== state.loadSeq) return
    if (!res.ok) {
      state.error = apiErrorToPanelError(res)
      return
    }
    applySnapshot(targetHostId, res)
  } catch (err) {
    if (seq === state.loadSeq) {
      state.error = { kind: 'connection', message: formatUnknownError(err) }
    }
  } finally {
    if (seq === state.loadSeq) {
      state.loading = false
      state.initialized = true
      const next = state.pendingHostLoad
      state.pendingHostLoad = null
      render()
      if (next) {
        void fetchSnapshotForHost(next.hostId, next)
      }
    }
  }
}

export async function deleteRow(row) {
  if (isBusy()) return
  const snapshot = activeSnapshot()
  const bot = activeBot()
  const hostId = state.selectedHostId
  if (!snapshot || !hostId) return

  const payload = buildDeleteRowPayload(snapshot, bot, row.target)
  if (!payload) return

  state.deletingKey = row.key
  state.error = null
  state.notice = null
  render()

  try {
    const res = await orca.plugin.request(
      'botConfig.save',
      { hostId, payload },
      { timeoutMs: REQUEST_TIMEOUT_MS },
    )
    if (!res.ok) {
      state.error = apiErrorToPanelError(res)
      return
    }
    applySnapshot(hostId, res.snapshot)
    state.notice = UI.saveSuccess(res.path, res.action)
  } catch (err) {
    state.error = { kind: 'connection', message: formatUnknownError(err) }
  } finally {
    state.deletingKey = null
    render()
  }
}

export async function saveAutomationPatch(busyKey, payload) {
  if (isBusy() || !payload) return
  const hostId = state.selectedHostId
  if (!hostId) return

  state.deletingKey = busyKey
  state.error = null
  state.notice = null
  render()

  try {
    const res = await orca.plugin.request(
      'botConfig.save',
      { hostId, payload },
      { timeoutMs: REQUEST_TIMEOUT_MS },
    )
    if (!res.ok) {
      state.error = apiErrorToPanelError(res)
      return
    }
    applySnapshot(hostId, res.snapshot)
    state.notice = UI.saveSuccess(res.path, res.action)
  } catch (err) {
    state.error = { kind: 'connection', message: formatUnknownError(err) }
  } finally {
    state.deletingKey = null
    render()
  }
}

export async function saveModal() {
  if (!state.modal || state.modal.saving) return
  const snapshot = activeSnapshot()
  const bot = activeBot()
  const hostId = state.selectedHostId
  if (!snapshot || !hostId) return

  const payload = buildModalSavePayload(state.modal, snapshot, bot)
  if (!payload) {
    state.modal = failModalSave(state.modal, {
      kind: 'validation',
      message: UI.noModelSelected,
    })
    render()
    return
  }

  state.modal = beginModalSave(state.modal)
  state.notice = null
  render()

  try {
    const res = await orca.plugin.request(
      'botConfig.save',
      { hostId, payload },
      { timeoutMs: REQUEST_TIMEOUT_MS },
    )
    if (!res.ok) {
      state.modal = failModalSave(state.modal, apiErrorToPanelError(res))
      render()
      return
    }
    applySnapshot(hostId, res.snapshot)
    state.modal = null
    state.error = null
    state.notice = UI.saveSuccess(res.path, res.action)
    render()
  } catch (err) {
    state.modal = failModalSave(state.modal, {
      kind: 'connection',
      message: formatUnknownError(err),
    })
    render()
  }
}

export async function saveSettingModal(overrideValue) {
  if (!state.modal || state.modal.saving || state.modal.modalKind !== 'setting') return
  const snapshot = activeSnapshot()
  const bot = activeBot()
  const hostId = state.selectedHostId
  if (!snapshot || !hostId) return

  const built = buildSettingModalSavePayload(state.modal, snapshot, bot, overrideValue)
  if (!built.payload) {
    state.modal = failModalSave(state.modal, {
      kind: 'validation',
      message: built.error,
    })
    render()
    return
  }

  state.modal = beginModalSave(state.modal)
  state.notice = null
  render()

  try {
    const res = await orca.plugin.request(
      'botConfig.save',
      { hostId, payload: built.payload },
      { timeoutMs: REQUEST_TIMEOUT_MS },
    )
    if (!res.ok) {
      state.modal = failModalSave(state.modal, apiErrorToPanelError(res))
      render()
      return
    }
    applySnapshot(hostId, res.snapshot)
    state.modal = null
    state.error = null
    state.notice = UI.saveSuccess(res.path, res.action)
    render()
  } catch (err) {
    state.modal = failModalSave(state.modal, {
      kind: 'connection',
      message: formatUnknownError(err),
    })
    render()
  }
}
