import {
  EFFORT_UNSET_VALUE,
  addFallbackModel,
  buildAddFallbackOptions,
  buildAutomationPayload,
  buildBotPayload,
  buildEffortOptions,
  buildFallbackRowOptions,
  buildGlobalPayload,
  buildMinRemainingPercentOptions,
  cloneAgentMap,
  cloneModelSpec,
  defaultSpecForAgent,
  formatAgentDisplayName,
  moveFallbackModel,
  nextSpecForModelChange,
  normalizeModelSpec,
  removeFallbackModel,
  replaceFallbackModel,
  setMinRemainingPercent,
  supportsFallbacks,
} from './domain.js'
import { UI } from './ui-text.js'

export function cloneAutomationModels(source) {
  const byEvent = {}
  if (source?.by_event) {
    for (const ev of Object.keys(source.by_event)) {
      byEvent[ev] = cloneAgentMap(source.by_event[ev])
    }
  }
  return {
    default: source ? cloneAgentMap(source.default) : {},
    by_event: byEvent,
  }
}

export function buildDeleteRowPayload(snapshot, bot, target) {
  if (target.kind === 'global') {
    const next = cloneAgentMap(snapshot.globalWorkerModels.agents)
    delete next[target.agent]
    return buildGlobalPayload(snapshot.globalWorkerModels.sha256, next)
  }

  if (target.kind === 'bot') {
    if (!bot || bot.dirName !== target.botDir) {
      return null
    }
    const next = cloneAgentMap(bot.workerModels.agents)
    delete next[target.agent]
    return buildBotPayload(bot.dirName, bot.workerModels.sha256, next)
  }

  if (target.kind === 'automation') {
    if (!bot || bot.dirName !== target.botDir) {
      return null
    }
    const auto = bot.automations.find((a) => a.name === target.automationName)
    if (!auto) {
      return null
    }
    const draft = cloneAutomationModels(auto.workerModels)
    if (target.scope === 'default') {
      delete draft.default[target.agent]
    } else if (draft.by_event && draft.by_event[target.scope]) {
      delete draft.by_event[target.scope][target.agent]
      if (Object.keys(draft.by_event[target.scope]).length === 0) {
        delete draft.by_event[target.scope]
      }
    }
    return buildAutomationPayload(
      bot.dirName,
      auto.name,
      auto.sha256,
      auto.supportsByEvent,
      draft,
    )
  }

  return null
}

function initialSpecFor(snapshot, agent) {
  const spec = defaultSpecForAgent(snapshot?.catalog?.[agent])
  return spec ? cloneModelSpec(spec) : { model: '', effort: null }
}

export function openEditModal(snapshot, row) {
  const target = row.target
  const title =
    target.kind === 'automation'
      ? `${target.automationName}: ${row.label}`
      : row.label
  return {
    mode: 'edit',
    title,
    targetKind: target.kind,
    botDir: target.kind === 'global' ? null : target.botDir,
    automationName: target.kind === 'automation' ? target.automationName : null,
    scope: target.kind === 'automation' ? target.scope : 'default',
    scopeOptions: [],
    agent: target.agent,
    agentOptions: [],
    spec: cloneModelSpec(row.spec),
    searchQuery: '',
    saving: false,
    error: null,
  }
}

export function openAddServerModal(snapshot, addableAgents) {
  if (!addableAgents || addableAgents.length === 0) {
    return null
  }
  const agent = addableAgents[0]
  return {
    mode: 'add',
    title: UI.modalTitleAddServer,
    targetKind: 'global',
    botDir: null,
    automationName: null,
    scope: 'default',
    scopeOptions: [],
    agent,
    agentOptions: addableAgents.map((a) => ({ value: a, label: formatAgentDisplayName(a) })),
    spec: initialSpecFor(snapshot, agent),
    searchQuery: '',
    saving: false,
    error: null,
  }
}

export function openAddBotModal(snapshot, bot, addableAgents) {
  if (!bot || !addableAgents || addableAgents.length === 0) {
    return null
  }
  const agent =
    bot.agent && addableAgents.includes(bot.agent) ? bot.agent : addableAgents[0]
  return {
    mode: 'add',
    title: UI.modalTitleAddBot,
    targetKind: 'bot',
    botDir: bot.dirName,
    automationName: null,
    scope: 'default',
    scopeOptions: [],
    agent,
    agentOptions: addableAgents.map((a) => ({ value: a, label: formatAgentDisplayName(a) })),
    spec: initialSpecFor(snapshot, agent),
    searchQuery: '',
    saving: false,
    error: null,
  }
}

export function openAddAutomationModal(snapshot, bot, automationName, scopeOptions) {
  if (!bot || !scopeOptions || scopeOptions.length === 0) {
    return null
  }
  const preferredScope = scopeOptions[0]
  const agent =
    bot.agent && preferredScope.addableAgents.includes(bot.agent)
      ? bot.agent
      : preferredScope.addableAgents[0]
  return {
    mode: 'add',
    title: UI.modalTitleAddAutomation(automationName),
    targetKind: 'automation',
    botDir: bot.dirName,
    automationName,
    scope: preferredScope.scope,
    scopeOptions,
    agent,
    agentOptions: preferredScope.addableAgents.map((a) => ({
      value: a,
      label: formatAgentDisplayName(a),
    })),
    spec: initialSpecFor(snapshot, agent),
    searchQuery: '',
    saving: false,
    error: null,
  }
}

export function setModalSearch(modal, searchQuery) {
  if (!modal || modal.saving) {
    return modal
  }
  return { ...modal, searchQuery }
}

export function setModalAgent(modal, snapshot, agent) {
  if (!modal || modal.saving || modal.mode !== 'add') {
    return modal
  }
  if (!modal.agentOptions.some((opt) => opt.value === agent) || agent === modal.agent) {
    return modal
  }
  return {
    ...modal,
    agent,
    spec: initialSpecFor(snapshot, agent),
    searchQuery: '',
    error: null,
  }
}

export function setModalScope(modal, snapshot, bot, scope) {
  if (!modal || modal.saving || modal.mode !== 'add' || modal.targetKind !== 'automation') {
    return modal
  }
  const option = modal.scopeOptions.find((opt) => opt.scope === scope)
  if (!option || scope === modal.scope) {
    return modal
  }
  const agent =
    bot?.agent && option.addableAgents.includes(bot.agent)
      ? bot.agent
      : option.addableAgents[0]
  return {
    ...modal,
    scope,
    agent,
    agentOptions: option.addableAgents.map((a) => ({
      value: a,
      label: formatAgentDisplayName(a),
    })),
    spec: initialSpecFor(snapshot, agent),
    searchQuery: '',
    error: null,
  }
}

export function selectModalModel(modal, snapshot, modelId) {
  if (!modal || modal.saving || !modelId) {
    return modal
  }
  return {
    ...modal,
    spec: nextSpecForModelChange(snapshot, modal.agent, modal.spec, modelId),
    error: null,
  }
}

export function setModalEffort(modal, effortValue) {
  if (!modal || modal.saving) {
    return modal
  }
  const nextEffort = effortValue === EFFORT_UNSET_VALUE ? null : effortValue
  return {
    ...modal,
    spec: normalizeModelSpec(modal.agent, { ...modal.spec, effort: nextEffort }),
    error: null,
  }
}

export function addModalFallback(modal, modelId) {
  if (!modal || modal.saving || !modelId) {
    return modal
  }
  return {
    ...modal,
    spec: addFallbackModel(modal.agent, modal.spec, modelId),
    error: null,
  }
}

export function replaceModalFallback(modal, index, modelId) {
  if (!modal || modal.saving || !modelId) {
    return modal
  }
  return {
    ...modal,
    spec: replaceFallbackModel(modal.agent, modal.spec, index, modelId),
    error: null,
  }
}

export function removeModalFallback(modal, index) {
  if (!modal || modal.saving) {
    return modal
  }
  return {
    ...modal,
    spec: removeFallbackModel(modal.agent, modal.spec, index),
    error: null,
  }
}

export function moveModalFallback(modal, index, delta) {
  if (!modal || modal.saving) {
    return modal
  }
  return {
    ...modal,
    spec: moveFallbackModel(modal.agent, modal.spec, index, delta),
    error: null,
  }
}

export function setModalMinRemainingPercent(modal, rawValue) {
  if (!modal || modal.saving) {
    return modal
  }
  const parsed = Number(rawValue)
  if (!Number.isInteger(parsed)) {
    return modal
  }
  return {
    ...modal,
    spec: setMinRemainingPercent(modal.agent, modal.spec, parsed),
    error: null,
  }
}

export function getModalModelList(modal, snapshot) {
  const entry = snapshot?.catalog?.[modal.agent]
  const currentModel = modal.spec.model || ''
  const query = (modal.searchQuery ?? '').trim().toLowerCase()
  const items = []

  const matchesQuery = (id, label) => {
    if (!query) return true
    return id.toLowerCase().includes(query) || label.toLowerCase().includes(query)
  }

  if (!entry || !entry.ok) {
    if (currentModel) {
      items.push({
        id: currentModel,
        label: currentModel,
        isDefault: false,
        isUnknown: true,
        selected: true,
      })
    }
    return {
      items: items.filter((item) => matchesQuery(item.id, item.label)),
      catalogUnavailable: true,
      catalogError: entry && !entry.ok ? entry.error : UI.noModelSet,
    }
  }

  const inCatalog = entry.models.some((m) => m.id === currentModel)
  if (currentModel && !inCatalog) {
    const unknownItem = {
      id: currentModel,
      label: currentModel,
      isDefault: false,
      isUnknown: true,
      selected: true,
    }
    if (matchesQuery(unknownItem.id, unknownItem.label)) {
      items.push(unknownItem)
    }
  }

  for (const model of entry.models) {
    if (!matchesQuery(model.id, model.label)) {
      continue
    }
    items.push({
      id: model.id,
      label: model.label,
      isDefault: Boolean(model.isDefault),
      isUnknown: false,
      selected: model.id === currentModel,
    })
  }

  return {
    items,
    catalogUnavailable: false,
    catalogError: null,
  }
}

export function getModalEffortState(modal, snapshot) {
  const entry = snapshot?.catalog?.[modal.agent]
  return buildEffortOptions(entry, modal.spec.model, modal.spec.effort, {
    formatCurrentValue: UI.currentValueOption,
    effortUnsetLabel: UI.effortUnset,
  })
}

export function getModalFallbackState(modal, snapshot) {
  if (!supportsFallbacks(modal.agent) || !modal.spec.model) {
    return { visible: false, rows: [], addOptions: [], threshold: null }
  }
  const entry = snapshot?.catalog?.[modal.agent]
  const labels = {
    formatCurrentValue: UI.currentValueOption,
    defaultModelSuffix: UI.defaultModelSuffix,
  }
  const fallbacks = modal.spec.fallbacks ?? []
  const rows = fallbacks.map((modelId, index) => {
    const state = buildFallbackRowOptions(entry, modal.spec, index, labels)
    return {
      index,
      rank: index + 1,
      value: modelId,
      options: state.options,
      hasUnknownCurrent: state.hasUnknownCurrent,
    }
  })
  const addOptions = buildAddFallbackOptions(entry, modal.spec, labels)
  const threshold =
    rows.length > 0
      ? buildMinRemainingPercentOptions(modal.spec.minRemainingPercent, {
          formatCurrentValue: UI.currentValueOption,
          defaultPercentLabel: UI.minRemainingPercentDefaultOption,
          percentLabel: UI.minRemainingPercentOption,
        })
      : null
  return {
    visible: rows.length > 0 || addOptions.length > 0,
    rows,
    addOptions,
    threshold,
  }
}

export function buildModalSavePayload(modal, snapshot, bot) {
  if (!modal || !modal.agent || !modal.spec.model) {
    return null
  }
  const normalized = normalizeModelSpec(modal.agent, modal.spec)

  if (modal.targetKind === 'global') {
    const next = cloneAgentMap(snapshot.globalWorkerModels.agents)
    next[modal.agent] = normalized
    return buildGlobalPayload(snapshot.globalWorkerModels.sha256, next)
  }

  if (modal.targetKind === 'bot') {
    if (!bot || bot.dirName !== modal.botDir) {
      return null
    }
    const next = cloneAgentMap(bot.workerModels.agents)
    next[modal.agent] = normalized
    return buildBotPayload(bot.dirName, bot.workerModels.sha256, next)
  }

  if (modal.targetKind === 'automation') {
    if (!bot || bot.dirName !== modal.botDir) {
      return null
    }
    const auto = bot.automations.find((a) => a.name === modal.automationName)
    if (!auto) {
      return null
    }
    const draft = cloneAutomationModels(auto.workerModels)
    if (modal.scope === 'default') {
      draft.default[modal.agent] = normalized
    } else {
      if (!draft.by_event) {
        draft.by_event = {}
      }
      if (!draft.by_event[modal.scope]) {
        draft.by_event[modal.scope] = {}
      }
      draft.by_event[modal.scope][modal.agent] = normalized
    }
    return buildAutomationPayload(
      bot.dirName,
      auto.name,
      auto.sha256,
      auto.supportsByEvent,
      draft,
    )
  }

  return null
}
