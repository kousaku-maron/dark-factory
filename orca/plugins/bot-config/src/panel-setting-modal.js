import {
  isPrefixedValue,
  isSettingOptionSelected,
  setSettingModalMapKey,
  setSettingModalValue,
} from './setting-edit.js'
import { renderAlert } from './panel-alert.js'
import { el, spinnerEl, svgIcon } from './panel-dom.js'
import {
  render,
  requestCloseModal,
  saveSettingModal,
  setModal,
  state,
} from './panel-store.js'
import { UI } from './ui-text.js'

function renderPrefixedInput(modal) {
  return el(
    'div',
    { className: 'field-stack' },
    el('label', { className: 'field-label', for: 'setting-modal-input' }, modal.extraNameLabel),
    el(
      'div',
      { className: 'setting-prefixed-input' },
      el('span', { className: 'setting-input-prefix' }, modal.extraPrefix),
      el('input', {
        id: 'setting-modal-input',
        type: 'text',
        className: 'setting-text-input',
        disabled: modal.saving,
        value: modal.value.slice(modal.extraPrefix.length),
        onInput: (event) => {
          setModal(setSettingModalValue(state.modal, modal.extraPrefix + event.target.value))
        },
      }),
    ),
  )
}

export function renderSettingModal(modal) {
  const isEnum = modal.mode === 'enum'
  const isPrefixed = isEnum && isPrefixedValue(modal)
  const isAddItem = modal.mode === 'add_list_item'
  const isAddMapEntry = modal.mode === 'add_map_entry'
  const isEditMapEntry = modal.mode === 'edit_map_entry'
  const isMapModal = isAddMapEntry || isEditMapEntry
  const isNumber = isMapModal || (!isAddItem && modal.fieldType === 'number')
  const submitLabel =
    isAddItem || isAddMapEntry ? UI.settingAddItemButton : UI.saveButton

  return el(
    'div',
    {
      className: 'modal-backdrop',
      onClick: (event) => {
        if (event.target === event.currentTarget) {
          requestCloseModal()
        }
      },
    },
    el(
      'div',
      {
        className: 'modal-dialog modal-dialog-compact',
        role: 'dialog',
        'aria-modal': 'true',
        'aria-label': modal.title,
      },
      el(
        'div',
        { className: 'modal-header' },
        el('h2', { className: 'modal-title' }, modal.title),
        el(
          'button',
          {
            type: 'button',
            className: 'icon-btn icon-btn-xs',
            'aria-label': UI.modalCloseLabel,
            disabled: modal.saving,
            onClick: () => requestCloseModal(),
          },
          svgIcon('close', 14),
        ),
      ),
      isEnum
        ? el(
            'div',
            { className: 'modal-body' },
            modal.notAllowedValue !== null
              ? el(
                  'div',
                  { className: 'modal-notice' },
                  renderAlert(UI.settingNotAllowedNotice(modal.notAllowedValue), 'warning', null),
                )
              : null,
            el(
              'div',
              { className: 'model-list', role: 'listbox' },
              modal.options.map((opt) => {
                const isPrefix = opt.value === modal.extraPrefix
                const selected = isSettingOptionSelected(modal, opt)
                return el(
                  'button',
                  {
                    type: 'button',
                    role: 'option',
                    'aria-selected': String(selected),
                    className: `model-item${selected ? ' model-item-selected' : ''}`,
                    disabled: modal.saving,
                    onClick: () => {
                      if (!isPrefix) {
                        void saveSettingModal(opt.value)
                        return
                      }
                      if (!selected) {
                        setModal(setSettingModalValue(state.modal, opt.value))
                      }
                      render()
                    },
                  },
                  el(
                    'span',
                    { className: 'model-item-text' },
                    el('span', { className: 'model-item-label' }, opt.label),
                    opt.description
                      ? el('span', { className: 'model-item-description' }, opt.description)
                      : opt.label !== opt.value
                        ? el('span', { className: 'model-item-id' }, opt.value)
                        : null,
                  ),
                  selected
                    ? el('span', { className: 'model-item-check' }, modal.saving ? spinnerEl(true) : svgIcon('check', 15))
                    : null,
                )
              }),
            ),
          )
        : null,
      !isEnum || isPrefixed
        ? el(
            'form',
            {
              className: 'modal-form',
              onSubmit: (event) => {
                event.preventDefault()
                void saveSettingModal()
              },
            },
            el(
              'div',
              { className: 'modal-controls modal-controls-plain' },
              isAddMapEntry
                ? el(
                    'div',
                    { className: 'field-stack' },
                    el('label', { className: 'field-label', for: 'setting-modal-key-input' }, UI.settingMapKeyLabel),
                    el('input', {
                      id: 'setting-modal-key-input',
                      type: 'text',
                      className: 'setting-text-input',
                      placeholder: UI.settingMapKeyPlaceholder,
                      disabled: modal.saving,
                      value: modal.mapKey,
                      onInput: (event) => {
                        setModal(setSettingModalMapKey(state.modal, event.target.value))
                      },
                    }),
                    el('div', { className: 'field-hint' }, UI.settingMapKeyHint),
                  )
                : null,
              isEditMapEntry
                ? el(
                    'div',
                    { className: 'field-stack' },
                    el('span', { className: 'field-label' }, UI.settingMapKeyLabel),
                    el('div', { className: 'field-readonly' }, modal.mapKey),
                  )
                : null,
              isPrefixed
                ? renderPrefixedInput(modal)
                : isMapModal
                ? el(
                    'div',
                    { className: 'field-stack' },
                    el('label', { className: 'field-label', for: 'setting-modal-input' }, UI.settingMapValueLabel),
                    el('input', {
                      id: 'setting-modal-input',
                      type: 'number',
                      className: 'setting-text-input',
                      min: modal.min !== null ? String(modal.min) : undefined,
                      step: '1',
                      placeholder: UI.settingMapValuePlaceholder,
                      disabled: modal.saving,
                      value: modal.value,
                      onInput: (event) => {
                        setModal(setSettingModalValue(state.modal, event.target.value))
                      },
                    }),
                  )
                : el('input', {
                    id: 'setting-modal-input',
                    type: isNumber ? 'number' : 'text',
                    className: 'setting-text-input',
                    min: isNumber && modal.min !== null ? String(modal.min) : undefined,
                    step: isNumber ? '1' : undefined,
                    placeholder: isAddItem ? UI.settingListItemPlaceholder : UI.settingValuePlaceholder,
                    disabled: modal.saving,
                    value: modal.value,
                    onInput: (event) => {
                      setModal(setSettingModalValue(state.modal, event.target.value))
                    },
                  }),
            ),
            modal.error
              ? el('div', { className: 'modal-error' }, renderAlert(modal.error, modal.error.kind, null))
              : null,
            el(
              'div',
              { className: 'modal-footer' },
              el(
                'button',
                {
                  type: 'button',
                  className: 'btn btn-ghost',
                  disabled: modal.saving,
                  onClick: () => requestCloseModal(),
                },
                UI.cancelButton,
              ),
              el(
                'button',
                {
                  type: 'submit',
                  className: 'btn btn-primary',
                  disabled: modal.saving,
                },
                modal.saving ? [spinnerEl(true), UI.saving] : submitLabel,
              ),
            ),
          )
        : null,
      isEnum && !isPrefixed && modal.error
        ? el('div', { className: 'modal-error' }, renderAlert(modal.error, modal.error.kind, null))
        : null,
    ),
  )
}
