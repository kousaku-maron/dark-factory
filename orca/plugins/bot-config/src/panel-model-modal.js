import { EFFORT_UNSET_VALUE } from './domain.js'
import {
  addModalFallback,
  getModalEffortState,
  getModalFallbackState,
  getModalModelList,
  moveModalFallback,
  removeModalFallback,
  replaceModalFallback,
  selectModalModel,
  setModalAgent,
  setModalEffort,
  setModalMinRemainingPercent,
  setModalScope,
  setModalSearch,
} from './model-edit.js'
import { renderAlert } from './panel-alert.js'
import { el, spinnerEl, svgIcon } from './panel-dom.js'
import {
  activeBot,
  render,
  requestCloseModal,
  saveModal,
  setModal,
  showModal,
  state,
} from './panel-store.js'
import { UI } from './ui-text.js'

function renderModalModelItems(items, saving, snapshot) {
  if (items.length === 0) {
    return el('div', { className: 'model-empty' }, UI.modalNoMatches)
  }
  return el(
    'div',
    { className: 'model-list', role: 'listbox' },
    items.map((item) =>
      el(
        'button',
        {
          type: 'button',
          role: 'option',
          'aria-selected': String(item.selected),
          className: `model-item${item.selected ? ' model-item-selected' : ''}`,
          disabled: saving,
          onClick: () => {
            showModal(selectModalModel(state.modal, snapshot, item.id))
          },
        },
        el(
          'span',
          { className: 'model-item-text' },
          el(
            'span',
            { className: 'model-item-label-row' },
            el('span', { className: 'model-item-label' }, item.label),
            item.isUnknown
              ? el('span', { className: 'badge badge-warning' }, UI.unknownValueBadge)
              : null,
            item.isDefault
              ? el('span', { className: 'badge badge-accent' }, UI.defaultModelBadge)
              : null,
          ),
          item.label !== item.id ? el('span', { className: 'model-item-id' }, item.id) : null,
        ),
        item.selected
          ? el('span', { className: 'model-item-check' }, svgIcon('check', 15))
          : null,
      ),
    ),
  )
}

function updateModalListOnly(snapshot) {
  const container = document.getElementById('modal-list-container')
  if (!container || !state.modal) {
    render()
    return
  }
  const modelList = getModalModelList(state.modal, snapshot)
  container.replaceChildren(renderModalModelItems(modelList.items, state.modal.saving, snapshot))
}

export function renderModelModal(modal, snapshot) {
  const modelList = getModalModelList(modal, snapshot)
  const effortState = getModalEffortState(modal, snapshot)
  const fallbackState = getModalFallbackState(modal, snapshot)
  const catalogEntry = snapshot.catalog[modal.agent]
  const canSave = Boolean(modal.agent && modal.spec.model) && !modal.saving

  const showScopeSelect = modal.mode === 'add' && modal.targetKind === 'automation'
  const showAgentSelect = modal.mode === 'add' && modal.agentOptions.length > 0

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
        className: 'modal-dialog',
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
      el(
        'div',
        { className: 'modal-controls' },
        showScopeSelect
          ? el(
              'div',
              { className: 'field-row' },
              el('label', { className: 'field-label', for: 'modal-scope' }, UI.modalScopeLabel),
              el(
                'select',
                {
                  id: 'modal-scope',
                  className: 'field-select',
                  disabled: modal.saving,
                  value: modal.scope,
                  onChange: (event) => {
                    showModal(setModalScope(state.modal, snapshot, activeBot(), event.target.value))
                  },
                },
                modal.scopeOptions.map((opt) =>
                  el('option', { value: opt.scope }, opt.label),
                ),
              ),
            )
          : null,
        showAgentSelect
          ? el(
              'div',
              { className: 'field-row' },
              el('label', { className: 'field-label', for: 'modal-agent' }, UI.modalAgentLabel),
              el(
                'select',
                {
                  id: 'modal-agent',
                  className: 'field-select',
                  disabled: modal.saving || modal.agentOptions.length <= 1,
                  value: modal.agent,
                  onChange: (event) => {
                    showModal(setModalAgent(state.modal, snapshot, event.target.value))
                  },
                },
                modal.agentOptions.map((opt) =>
                  el('option', { value: opt.value }, opt.label),
                ),
              ),
            )
          : null,
        el(
          'div',
          { className: 'search-wrap' },
          el('span', { className: 'search-icon' }, svgIcon('search', 13)),
          el('input', {
            id: 'modal-search',
            type: 'search',
            className: 'search-input',
            placeholder: UI.modalSearchPlaceholder,
            'aria-label': UI.modalSearchLabel,
            disabled: modal.saving,
            value: modal.searchQuery,
            onInput: (event) => {
              setModal(setModalSearch(state.modal, event.target.value))
              updateModalListOnly(snapshot)
            },
          }),
        ),
        modelList.catalogUnavailable && catalogEntry && !catalogEntry.ok
          ? renderAlert(UI.catalogUnavailable(modal.agent, catalogEntry.error), 'warning', null)
          : null,
      ),
      el(
        'div',
        { className: 'modal-body', id: 'modal-list-container' },
        renderModalModelItems(modelList.items, modal.saving, snapshot),
      ),
      effortState.visible
        ? el(
            'div',
            { className: 'modal-section' },
            el(
              'div',
              { className: 'modal-section-title' },
              UI.modalEffortLabel,
              effortState.hasUnknownCurrent
                ? [' ', el('span', { className: 'badge badge-warning' }, UI.unknownValueBadge)]
                : null,
            ),
            el(
              'div',
              { className: 'effort-bar', role: 'radiogroup', 'aria-label': UI.modalEffortLabel },
              effortState.options.map((opt) => {
                const active = (modal.spec.effort ?? EFFORT_UNSET_VALUE) === opt.value
                return el(
                  'button',
                  {
                    type: 'button',
                    role: 'radio',
                    'aria-checked': String(active),
                    className: `effort-step${active ? ' effort-step-active' : ''}`,
                    disabled: modal.saving,
                    onClick: () => {
                      showModal(setModalEffort(state.modal, opt.value))
                    },
                  },
                  opt.label,
                )
              }),
            ),
          )
        : null,
      fallbackState.visible
        ? el(
            'div',
            { className: 'modal-section' },
            el('div', { className: 'modal-section-title' }, UI.modalFallbackSectionLabel),
            fallbackState.rows.length > 0
              ? el(
                  'div',
                  { className: 'fallback-list' },
                  fallbackState.rows.map((fbRow) =>
                    el(
                      'div',
                      { className: 'fallback-row' },
                      el('span', { className: 'fallback-rank' }, String(fbRow.rank)),
                      el(
                        'select',
                        {
                          className: 'field-select',
                          'aria-label': UI.fallbackModelSelectLabel(fbRow.rank),
                          disabled: modal.saving,
                          value: fbRow.value,
                          onChange: (event) => {
                            showModal(replaceModalFallback(state.modal, fbRow.index, event.target.value))
                          },
                        },
                        fbRow.options.map((opt) =>
                          el('option', { value: opt.value }, opt.label),
                        ),
                      ),
                      fbRow.hasUnknownCurrent
                        ? el('span', { className: 'badge badge-warning' }, UI.unknownValueBadge)
                        : null,
                      fallbackState.rows.length > 1
                        ? el(
                            'div',
                            { className: 'fallback-actions' },
                            el(
                              'button',
                              {
                                type: 'button',
                                className: 'icon-btn icon-btn-xs',
                                title: UI.moveFallbackUpLabel(fbRow.rank),
                                'aria-label': UI.moveFallbackUpLabel(fbRow.rank),
                                disabled: modal.saving || fbRow.index === 0,
                                onClick: () => {
                                  showModal(moveModalFallback(state.modal, fbRow.index, -1))
                                },
                              },
                              svgIcon('up', 12),
                            ),
                            el(
                              'button',
                              {
                                type: 'button',
                                className: 'icon-btn icon-btn-xs',
                                title: UI.moveFallbackDownLabel(fbRow.rank),
                                'aria-label': UI.moveFallbackDownLabel(fbRow.rank),
                                disabled:
                                  modal.saving || fbRow.index === fallbackState.rows.length - 1,
                                onClick: () => {
                                  showModal(moveModalFallback(state.modal, fbRow.index, 1))
                                },
                              },
                              svgIcon('down', 12),
                            ),
                          )
                        : null,
                      el(
                        'button',
                        {
                          type: 'button',
                          className: 'icon-btn icon-btn-xs icon-btn-danger',
                          title: UI.removeFallbackLabel(fbRow.rank),
                          'aria-label': UI.removeFallbackLabel(fbRow.rank),
                          disabled: modal.saving,
                          onClick: () => {
                            showModal(removeModalFallback(state.modal, fbRow.index))
                          },
                        },
                        svgIcon('close', 12),
                      ),
                    ),
                  ),
                )
              : null,
            el(
              'div',
              { className: 'fallback-footer-row' },
              fallbackState.addOptions.length > 0
                ? el(
                    'select',
                    {
                      className: 'field-select',
                      'aria-label': UI.addFallbackLabel,
                      disabled: modal.saving,
                      value: '',
                      onChange: (event) => {
                        if (!event.target.value) return
                        showModal(addModalFallback(state.modal, event.target.value))
                      },
                    },
                    el('option', { value: '' }, UI.addFallbackPlaceholder),
                    fallbackState.addOptions.map((opt) =>
                      el('option', { value: opt.value }, opt.label),
                    ),
                  )
                : null,
              fallbackState.threshold
                ? el(
                    'div',
                    { className: 'threshold-wrap' },
                    el('span', { className: 'threshold-label' }, UI.minRemainingPercentLabel),
                    el(
                      'select',
                      {
                        className: 'field-select',
                        'aria-label': UI.minRemainingPercentLabel,
                        'aria-describedby': 'min-remaining-percent-hint',
                        disabled: modal.saving,
                        value: fallbackState.threshold.value,
                        onChange: (event) => {
                          showModal(setModalMinRemainingPercent(state.modal, event.target.value))
                        },
                      },
                      fallbackState.threshold.options.map((opt) =>
                        el('option', { value: opt.value }, opt.label),
                      ),
                    ),
                    fallbackState.threshold.hasUnknownCurrent
                      ? el('span', { className: 'badge badge-warning' }, UI.unknownValueBadge)
                      : null,
                  )
                : null,
            ),
            fallbackState.threshold
              ? el(
                  'div',
                  { id: 'min-remaining-percent-hint', className: 'field-hint' },
                  UI.minRemainingPercentHint,
                )
              : null,
          )
        : null,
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
            type: 'button',
            className: 'btn btn-primary',
            disabled: !canSave,
            onClick: () => {
              void saveModal()
            },
          },
          modal.saving ? [spinnerEl(true), UI.saving] : UI.saveButton,
        ),
      ),
    ),
  )
}
