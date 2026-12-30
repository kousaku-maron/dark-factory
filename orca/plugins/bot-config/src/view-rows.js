import {
  DEFAULT_AGENTS,
  cloneModelSpec,
  formatAgentDisplayName,
  formatFallbackSummary,
  isPlainObject,
  validateSettingValue,
} from './domain.js'
import { UI } from './ui-text.js'

function sortAgents(agents) {
  const rank = new Map(DEFAULT_AGENTS.map((name, i) => [name, i]))
  return [...agents].sort((a, b) => {
    const ra = rank.has(a) ? rank.get(a) : Number.POSITIVE_INFINITY
    const rb = rank.has(b) ? rank.get(b) : Number.POSITIVE_INFINITY
    if (ra !== rb) return ra - rb
    return a.localeCompare(b)
  })
}

export function availableAgentsFor(snapshot) {
  const seen = new Set(DEFAULT_AGENTS)
  for (const agent of Object.keys(snapshot?.catalog ?? {})) {
    seen.add(agent)
  }
  for (const agent of Object.keys(snapshot?.globalWorkerModels?.agents ?? {})) {
    seen.add(agent)
  }
  for (const bot of snapshot?.bots ?? []) {
    if (bot.agent) {
      seen.add(bot.agent)
    }
    for (const agent of Object.keys(bot.workerModels?.agents ?? {})) {
      seen.add(agent)
    }
  }
  return sortAgents(seen)
}

export function formatRowModelValue(catalogEntry, spec) {
  if (!spec || !spec.model) {
    return { text: UI.noModelSet, fallbackSummary: null, hasUnknownModel: false }
  }
  let modelLabel = spec.model
  let hasUnknownModel = false
  if (catalogEntry && catalogEntry.ok) {
    const found = catalogEntry.models.find((m) => m.id === spec.model)
    if (found) {
      modelLabel = found.label
    } else {
      hasUnknownModel = true
    }
  } else {
    hasUnknownModel = true
  }
  let effortLabel = null
  if (spec.effort) {
    if (catalogEntry && catalogEntry.ok && catalogEntry.supportsEffort) {
      const model = catalogEntry.models.find((m) => m.id === spec.model)
      const eff = model?.efforts?.find((e) => e.value === spec.effort)
      effortLabel = eff ? eff.label : spec.effort
    } else {
      effortLabel = spec.effort
    }
  }
  const text = effortLabel ? `${modelLabel} / ${effortLabel}` : modelLabel
  const fallbackSummary = formatFallbackSummary(spec, catalogEntry)
  return { text, fallbackSummary, hasUnknownModel }
}

function buildAgentRow(key, target, label, agent, spec, catalog) {
  const catalogEntry = catalog?.[agent]
  const value = formatRowModelValue(catalogEntry, spec)
  return {
    key,
    target,
    label,
    agent,
    agentLabel: formatAgentDisplayName(agent),
    spec: cloneModelSpec(spec),
    valueText: value.text,
    fallbackSummary: value.fallbackSummary,
    hasUnknownModel: value.hasUnknownModel,
  }
}

function buildAgentSectionRows(targetKind, botDir, agentsMap, catalog, allAgents) {
  const configured = sortAgents(
    Object.keys(agentsMap ?? {}).filter((agent) => Boolean(agentsMap[agent]?.model)),
  )
  const rows = configured.map((agent) => {
    const agentLabel = formatAgentDisplayName(agent)
    const target =
      targetKind === 'global'
        ? { kind: 'global', agent }
        : { kind: 'bot', botDir, agent }
    return buildAgentRow(
      targetKind === 'global' ? `global:${agent}` : `bot:${botDir}:${agent}`,
      target,
      UI.workerRowLabel(agentLabel),
      agent,
      agentsMap[agent],
      catalog,
    )
  })
  const configuredSet = new Set(configured)
  const addableAgents = allAgents.filter((agent) => !configuredSet.has(agent))
  return { rows, addableAgents }
}

function buildAutomationScopeOptions(automation, allAgents) {
  const wm = automation.workerModels
  const defaultMap = wm?.default ?? {}
  const byEventMap = wm?.by_event ?? {}
  const scopeOptions = []

  const defaultAddable = allAgents.filter((agent) => !defaultMap[agent]?.model)
  if (defaultAddable.length > 0) {
    scopeOptions.push({
      scope: 'default',
      label: UI.modalScopeDefault,
      addableAgents: defaultAddable,
    })
  }

  if (automation.supportsByEvent) {
    for (const ev of automation.supportedEvents ?? []) {
      const evMap = byEventMap[ev] ?? {}
      const evAddable = allAgents.filter((agent) => !evMap[agent]?.model)
      if (evAddable.length > 0) {
        scopeOptions.push({
          scope: ev,
          label: ev,
          addableAgents: evAddable,
        })
      }
    }
  }
  return scopeOptions
}

function buildAutomationRows(bot, automation, catalog) {
  const wm = automation.workerModels
  const rows = []

  const defaultMap = wm?.default ?? {}
  for (const agent of sortAgents(Object.keys(defaultMap).filter((a) => Boolean(defaultMap[a]?.model)))) {
    const agentLabel = formatAgentDisplayName(agent)
    rows.push(
      buildAgentRow(
        `auto:${bot.dirName}:${automation.name}:default:${agent}`,
        {
          kind: 'automation',
          botDir: bot.dirName,
          automationName: automation.name,
          scope: 'default',
          agent,
        },
        `${UI.automationDefaultLabel} · ${agentLabel}`,
        agent,
        defaultMap[agent],
        catalog,
      ),
    )
  }

  if (automation.supportsByEvent) {
    const byEventMap = wm?.by_event ?? {}
    for (const ev of Object.keys(byEventMap).sort()) {
      const evMap = byEventMap[ev] ?? {}
      for (const agent of sortAgents(Object.keys(evMap).filter((a) => Boolean(evMap[a]?.model)))) {
        const agentLabel = formatAgentDisplayName(agent)
        rows.push(
          buildAgentRow(
            `auto:${bot.dirName}:${automation.name}:event:${ev}:${agent}`,
            {
              kind: 'automation',
              botDir: bot.dirName,
              automationName: automation.name,
              scope: ev,
              agent,
            },
            `${ev} · ${agentLabel}`,
            agent,
            evMap[agent],
            catalog,
          ),
        )
      }
    }
  }

  return rows
}

function optionLabel(field, value) {
  const labels = field.optionLabels ?? {}
  const prefix = field.extraPrefix
  if (prefix && value.startsWith(prefix)) {
    return UI.settingTypedOptionLabel(labels[prefix], prefix, value.slice(prefix.length))
  }
  return labels[value] ?? value
}

function inheritedKeyName(field) {
  return field.inherits.split('.').pop()
}

function buildSettingRow(bot, automation, field, rawValue) {
  const isDefault =
    Array.isArray(automation.settingsExplicitKeys) &&
    !automation.settingsExplicitKeys.includes(field.key)
  let value = rawValue !== undefined ? rawValue : field.default
  const label = field.label ?? field.key
  let valueText = ''
  let options = []
  let notAllowed = false
  let mapEntries = []
  const inherited = Boolean(field.inherits) && isDefault

  if (field.type === 'bool') {
    valueText = ''
  } else if (field.type === 'enum') {
    options = [
      ...(field.options ?? []),
      ...(field.extraPrefix ? [field.extraPrefix] : []),
      ...(field.inherits ? [''] : []),
    ].map((opt) => ({
      value: opt,
      label: opt === '' ? UI.settingInheritOption(inheritedKeyName(field)) : optionLabel(field, opt),
      description: field.optionDescriptions?.[opt] ?? null,
    }))
    notAllowed = !inherited && validateSettingValue(field, value) !== null
    valueText = notAllowed ? String(value) : optionLabel(field, value)
    if (inherited) {
      valueText = UI.settingInheritedValue(inheritedKeyName(field), valueText)
    }
  } else if (field.type === 'number') {
    valueText = value === '' || value === null || value === undefined ? UI.settingEmptyValue : String(value)
  } else if (field.type === 'string') {
    valueText = typeof value === 'string' && value ? value : UI.settingEmptyValue
  } else if (field.type === 'string_list') {
    const items = Array.isArray(value) ? value : []
    valueText = items.length > 0 ? items.join(', ') : UI.settingEmptyList
  } else if (field.type === 'int_map') {
    const mapObj = isPlainObject(value) ? { ...value } : {}
    value = mapObj
    mapEntries = Object.entries(mapObj)
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([key, count]) => ({ key, value: count }))
    valueText =
      mapEntries.length > 0
        ? mapEntries.map((entry) => `${entry.key}: ${entry.value}`).join(', ')
        : UI.settingEmptyList
  }

  return {
    key: `setting:${bot.dirName}:${automation.name}:${field.key}`,
    automationName: automation.name,
    botDir: bot.dirName,
    fieldKey: field.key,
    group: field.group,
    type: field.type,
    label,
    hint: field.hint ?? null,
    value,
    valueText,
    isDefault,
    defaultValue: field.default,
    required: Boolean(field.required),
    options,
    notAllowed,
    inherited,
    mapEntries,
    pattern: field.pattern ?? null,
    itemPattern: field.itemPattern ?? null,
    keyPattern: field.keyPattern ?? null,
    extraPrefix: field.extraPrefix ?? null,
    extraNameLabel: field.extraNameLabel ?? null,
    min: field.min ?? null,
  }
}

function buildAutomationSettingRows(bot, automation) {
  if (!automation.supportsSettings || !Array.isArray(automation.settingsSchema)) {
    return []
  }
  const settings = automation.settings ?? {}
  return automation.settingsSchema.map((field) =>
    buildSettingRow(bot, automation, field, settings[field.key]),
  )
}

export function buildViewSections(snapshot, bot) {
  const allAgents = availableAgentsFor(snapshot)
  const catalog = snapshot?.catalog ?? {}

  const serverData = buildAgentSectionRows(
    'global',
    null,
    snapshot?.globalWorkerModels?.agents ?? {},
    catalog,
    allAgents,
  )
  const server = {
    title: UI.serverSectionTitle,
    rows: serverData.rows,
    addableAgents: serverData.addableAgents,
    canAdd: serverData.addableAgents.length > 0,
    error: snapshot?.globalWorkerModels?.error ?? null,
  }

  let botSection = null
  if (bot) {
    const botData = buildAgentSectionRows(
      'bot',
      bot.dirName,
      bot.workerModels?.agents ?? {},
      catalog,
      allAgents,
    )
    botSection = {
      title: UI.botSectionTitle,
      rows: botData.rows,
      addableAgents: botData.addableAgents,
      canAdd: botData.addableAgents.length > 0,
      error: bot.workerModels?.error ?? null,
    }
  }

  let automations = null
  if (bot && Array.isArray(bot.automations) && bot.automations.length > 0) {
    const supported = []
    const unsupported = []
    for (const auto of bot.automations) {
      const supportsSettings = Boolean(auto.supportsSettings)
      const supportsWorkerModels = Boolean(auto.supportsWorkerModels)
      if (supportsSettings || supportsWorkerModels) {
        const scopeOptions = supportsWorkerModels
          ? buildAutomationScopeOptions(auto, allAgents)
          : []
        supported.push({
          name: auto.name,
          fileName: auto.fileName,
          supportsSettings,
          supportsWorkerModels,
          supportsByEvent: Boolean(auto.supportsByEvent),
          settingRows: buildAutomationSettingRows(bot, auto),
          rows: supportsWorkerModels ? buildAutomationRows(bot, auto, catalog) : [],
          scopeOptions,
          canAdd: scopeOptions.length > 0,
          error: auto.error ?? null,
          settingsError: auto.settingsError ?? null,
        })
      } else {
        unsupported.push({
          name: auto.name,
          fileName: auto.fileName,
          label: UI.automationNoConfig,
        })
      }
    }
    automations = {
      title: UI.automationsSectionTitle,
      supported,
      unsupported,
    }
  }

  return { server, bot: botSection, automations }
}
