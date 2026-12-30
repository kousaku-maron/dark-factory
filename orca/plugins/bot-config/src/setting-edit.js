import {
  buildAutomationSettingsPayload,
  isPlainObject,
  normalizeLogin,
  validateSettingValue,
} from './domain.js'
import { UI } from './ui-text.js'

export function buildToggleSettingPayload(snapshot, bot, automationName, fieldKey, nextValue) {
  if (!bot) return null
  const auto = bot.automations.find((a) => a.name === automationName)
  if (!auto || !auto.supportsSettings) return null
  return buildAutomationSettingsPayload(bot.dirName, auto.name, auto.sha256, {
    [fieldKey]: Boolean(nextValue),
  })
}

export function buildRemoveListItemPayload(snapshot, bot, automationName, fieldKey, index) {
  if (!bot) return null
  const auto = bot.automations.find((a) => a.name === automationName)
  if (!auto || !auto.supportsSettings) return null
  const field = (auto.settingsSchema ?? []).find((f) => f.key === fieldKey)
  if (!field || field.type !== 'string_list') return null
  const current = Array.isArray(auto.settings?.[fieldKey]) ? auto.settings[fieldKey] : []
  if (!Number.isInteger(index) || index < 0 || index >= current.length) return null
  const next = current.filter((_, i) => i !== index)
  if (field.required && next.length === 0) {
    return null
  }
  return buildAutomationSettingsPayload(bot.dirName, auto.name, auto.sha256, {
    [fieldKey]: next,
  })
}

export function buildRemoveMapEntryPayload(snapshot, bot, automationName, fieldKey, entryKey) {
  if (!bot) return null
  const auto = bot.automations.find((a) => a.name === automationName)
  if (!auto || !auto.supportsSettings) return null
  const field = (auto.settingsSchema ?? []).find((f) => f.key === fieldKey)
  if (!field || field.type !== 'int_map') return null
  const current = isPlainObject(auto.settings?.[fieldKey]) ? { ...auto.settings[fieldKey] } : {}
  if (!Object.prototype.hasOwnProperty.call(current, entryKey)) return null
  delete current[entryKey]
  return buildAutomationSettingsPayload(bot.dirName, auto.name, auto.sha256, {
    [fieldKey]: current,
  })
}

export function openSettingModal(automationName, row, mode, mapEntry) {
  let title = `${automationName}: ${row.label}`
  let mapKey = ''
  let initialValue = ''
  if (mode === 'add_list_item') {
    initialValue = ''
  } else if (mode === 'add_map_entry') {
    title = `${automationName}: ${UI.settingAddMapEntryTitle(row.label)}`
    mapKey = ''
    initialValue = ''
  } else if (mode === 'edit_map_entry') {
    mapKey = mapEntry?.key ?? ''
    title = `${automationName}: ${row.label} (${mapKey})`
    initialValue =
      mapEntry?.value === null || mapEntry?.value === undefined ? '' : String(mapEntry.value)
  } else if (!row.notAllowed && !row.inherited) {
    initialValue = row.value === null || row.value === undefined ? '' : String(row.value)
  }
  return {
    modalKind: 'setting',
    mode,
    title,
    botDir: row.botDir,
    automationName,
    fieldKey: row.fieldKey,
    fieldType: row.type,
    required: row.required,
    options: row.options ?? [],
    pattern: row.pattern ?? null,
    itemPattern: row.itemPattern ?? null,
    keyPattern: row.keyPattern ?? null,
    extraPrefix: row.extraPrefix ?? null,
    extraNameLabel: row.extraNameLabel ?? null,
    notAllowedValue: row.notAllowed ? row.valueText : null,
    min: row.min ?? null,
    mapKey,
    value: initialValue,
    saving: false,
    error: null,
  }
}

export function isPrefixedValue(modal) {
  return Boolean(modal.extraPrefix) && modal.value.startsWith(modal.extraPrefix)
}

export function isSettingOptionSelected(modal, option) {
  if (option.value === '' && modal.notAllowedValue !== null) return false
  return option.value === modal.extraPrefix ? isPrefixedValue(modal) : option.value === modal.value
}

export function setSettingModalMapKey(modal, mapKey) {
  if (!modal || modal.saving || modal.modalKind !== 'setting') {
    return modal
  }
  return {
    ...modal,
    mapKey: String(mapKey),
    error: null,
  }
}

export function setSettingModalValue(modal, value) {
  if (!modal || modal.saving || modal.modalKind !== 'setting') {
    return modal
  }
  return {
    ...modal,
    value: String(value),
    error: null,
  }
}

function matchesFullPattern(pattern, value) {
  if (!pattern) return true
  const anchored = pattern.startsWith('^') && pattern.endsWith('$') ? pattern : `^(?:${pattern})$`
  return new RegExp(anchored).test(value)
}

function parseNumberInput(rawInput, min) {
  const trimmed = rawInput.trim()
  if (!trimmed || !/^-?\d+$/.test(trimmed)) {
    return { error: UI.settingInvalidNumberError }
  }
  const num = Number(trimmed)
  if (!Number.isInteger(num)) {
    return { error: UI.settingInvalidNumberError }
  }
  if (min !== undefined && min !== null && num < min) {
    return { error: UI.settingMinNumberError(min) }
  }
  return { value: num }
}

export function buildSettingModalSavePayload(modal, snapshot, bot, overrideValue) {
  if (!modal || modal.modalKind !== 'setting' || !bot || bot.dirName !== modal.botDir) {
    return { error: UI.connectionErrorTitle }
  }
  const auto = bot.automations.find((a) => a.name === modal.automationName)
  if (!auto || !auto.supportsSettings) {
    return { error: UI.connectionErrorTitle }
  }
  const field = (auto.settingsSchema ?? []).find((f) => f.key === modal.fieldKey)
  if (!field) {
    return { error: UI.connectionErrorTitle }
  }
  const rawInput = overrideValue !== undefined ? String(overrideValue) : modal.value

  if (modal.mode === 'enum') {
    let value = rawInput
    const prefixed = Boolean(field.extraPrefix) && rawInput.startsWith(field.extraPrefix)
    if (prefixed) {
      const name = rawInput.slice(field.extraPrefix.length).trim()
      if (!name) {
        return { error: UI.settingRequiredError }
      }
      value = field.extraPrefix + name
    }
    const err = validateSettingValue(field, value)
    if (err) {
      return { error: prefixed ? UI.settingPatternError(field.extraPattern) : err }
    }
    return {
      payload: buildAutomationSettingsPayload(bot.dirName, auto.name, auto.sha256, {
        [field.key]: value,
      }),
    }
  }

  if (modal.mode === 'add_list_item') {
    const trimmed = rawInput.trim()
    if (!trimmed) {
      return { error: UI.settingRequiredError }
    }
    const current = Array.isArray(auto.settings?.[field.key]) ? auto.settings[field.key] : []
    if (current.includes(trimmed)) {
      return { error: UI.settingDuplicateError }
    }
    const next = [...current, trimmed]
    const err = validateSettingValue(field, next)
    if (err) {
      return {
        error: field.itemPattern ? UI.settingPatternError(field.itemPattern) : err,
      }
    }
    return {
      payload: buildAutomationSettingsPayload(bot.dirName, auto.name, auto.sha256, {
        [field.key]: next,
      }),
    }
  }

  if (modal.mode === 'add_map_entry') {
    const trimmedKey = (modal.mapKey ?? '').trim()
    if (!trimmedKey) {
      return { error: UI.settingRequiredError }
    }
    if (field.keyPattern && !matchesFullPattern(field.keyPattern, trimmedKey)) {
      return { error: UI.settingPatternError(field.keyPattern) }
    }
    const normalizedKey = normalizeLogin(trimmedKey)
    const current = isPlainObject(auto.settings?.[field.key]) ? { ...auto.settings[field.key] } : {}
    const existingNormalized = new Set(
      Object.keys(current).map((existing) => normalizeLogin(existing)),
    )
    if (existingNormalized.has(normalizedKey)) {
      return { error: UI.settingDuplicateError }
    }
    const parsedNum = parseNumberInput(rawInput, field.min)
    if (parsedNum.error) {
      return { error: parsedNum.error }
    }
    const next = { ...current, [normalizedKey]: parsedNum.value }
    const err = validateSettingValue(field, next)
    if (err) {
      return { error: err }
    }
    return {
      payload: buildAutomationSettingsPayload(bot.dirName, auto.name, auto.sha256, {
        [field.key]: next,
      }),
    }
  }

  if (modal.mode === 'edit_map_entry') {
    const key = modal.mapKey
    if (!key) {
      return { error: UI.settingRequiredError }
    }
    const parsedNum = parseNumberInput(rawInput, field.min)
    if (parsedNum.error) {
      return { error: parsedNum.error }
    }
    const current = isPlainObject(auto.settings?.[field.key]) ? { ...auto.settings[field.key] } : {}
    const next = { ...current, [key]: parsedNum.value }
    const err = validateSettingValue(field, next)
    if (err) {
      return { error: err }
    }
    return {
      payload: buildAutomationSettingsPayload(bot.dirName, auto.name, auto.sha256, {
        [field.key]: next,
      }),
    }
  }

  if (field.type === 'number') {
    const parsedNum = parseNumberInput(rawInput, field.min)
    if (parsedNum.error) {
      return { error: parsedNum.error }
    }
    return {
      payload: buildAutomationSettingsPayload(bot.dirName, auto.name, auto.sha256, {
        [field.key]: parsedNum.value,
      }),
    }
  }

  if (field.type === 'string') {
    const value = rawInput
    if (field.required && !value.trim()) {
      return { error: UI.settingRequiredError }
    }
    const err = validateSettingValue(field, value)
    if (err) {
      return {
        error: field.pattern ? UI.settingPatternError(field.pattern) : err,
      }
    }
    return {
      payload: buildAutomationSettingsPayload(bot.dirName, auto.name, auto.sha256, {
        [field.key]: value,
      }),
    }
  }

  return { error: UI.connectionErrorTitle }
}
