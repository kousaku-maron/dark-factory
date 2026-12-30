import { UI } from './ui-text.js'

export function apiErrorToPanelError(res) {
  if (res.code === 'conflict') {
    return { kind: 'conflict', message: UI.conflictError }
  }
  if (res.code === 'validation_error') {
    return { kind: 'validation', message: res.error }
  }
  return { kind: 'connection', message: `${res.code}: ${res.error}` }
}

export function beginModalSave(modal) {
  if (!modal || modal.saving) {
    return modal
  }
  return { ...modal, saving: true, error: null }
}

export function failModalSave(modal, error) {
  if (!modal) {
    return null
  }
  return { ...modal, saving: false, error }
}

export function closeModal(modal) {
  if (!modal) {
    return null
  }
  if (modal.saving) {
    return modal
  }
  return null
}
