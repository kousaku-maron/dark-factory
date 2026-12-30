import { openAddAutomationModal, openEditModal } from './model-edit.js'
import {
  buildRemoveListItemPayload,
  buildRemoveMapEntryPayload,
  buildToggleSettingPayload,
  openSettingModal,
} from './setting-edit.js'
import { renderAlert } from './panel-alert.js'
import { agentIconName, el, spinnerEl, svgIcon } from './panel-dom.js'
import {
  activeSnapshot,
  deleteRow,
  isBusy,
  saveAutomationPatch,
  showModal,
  state,
} from './panel-store.js'
import { UI } from './ui-text.js'

function renderSettingRow(row, iconName) {
  const deleting = state.deletingKey === row.key
  const disabled = isBusy()
  return el(
    'div',
    { className: `setting-row${deleting ? ' setting-row-busy' : ''}` },
    el(
      'button',
      {
        type: 'button',
        className: 'setting-row-main',
        disabled,
        onClick: () => {
          const snapshot = activeSnapshot()
          if (!snapshot || isBusy()) return
          showModal(openEditModal(snapshot, row))
        },
      },
      el('span', { className: 'setting-row-icon' }, svgIcon(iconName, 14)),
      el('span', { className: 'setting-row-label' }, row.label),
      el(
        'span',
        { className: 'setting-row-right' },
        el(
          'span',
          { className: 'setting-row-value-wrap' },
          el(
            'span',
            {
              className: `setting-row-value${row.hasUnknownModel ? ' setting-row-value-unknown' : ''}`,
              title: row.valueText,
            },
            row.valueText,
          ),
          row.fallbackSummary
            ? el(
                'span',
                { className: 'setting-row-fallback', title: row.fallbackSummary },
                row.fallbackSummary,
              )
            : null,
        ),
      ),
    ),
    el(
      'span',
      { className: 'setting-row-tail' },
      deleting
        ? spinnerEl(true)
        : [
            el('span', { className: 'setting-row-chevron' }, svgIcon('chevronRight', 13)),
            el(
              'button',
              {
                type: 'button',
                className: 'setting-row-delete',
                title: UI.removeRowLabel(row.label),
                'aria-label': UI.removeRowLabel(row.label),
                disabled,
                onClick: (event) => {
                  event.stopPropagation()
                  void deleteRow(row)
                },
              },
              svgIcon('close', 13),
            ),
          ],
    ),
  )
}

export function renderAgentSection(section, addLabel, onAdd) {
  return el(
    'section',
    { className: 'section' },
    el(
      'div',
      { className: 'section-header' },
      el('h2', { className: 'section-title' }, section.title),
      el(
        'button',
        {
          type: 'button',
          className: 'icon-btn icon-btn-xs',
          title: addLabel,
          'aria-label': addLabel,
          disabled: isBusy() || !section.canAdd,
          onClick: onAdd,
        },
        svgIcon('plus', 14),
      ),
    ),
    section.error ? renderAlert(section.error, 'file', null) : null,
    section.rows.length > 0
      ? el(
          'div',
          { className: 'group-card' },
          section.rows.map((row) => renderSettingRow(row, agentIconName(row.agent))),
        )
      : null,
  )
}

function renderAutomationSettingRow(autoName, row, snapshot, bot) {
  const busy = state.deletingKey === row.key
  const disabled = isBusy()

  if (row.type === 'bool') {
    const checked = Boolean(row.value)
    return el(
      'div',
      { className: `setting-row setting-row-toggle${busy ? ' setting-row-busy' : ''}` },
      el(
        'span',
        { className: 'setting-row-text' },
        el('span', { className: 'setting-row-label' }, row.label),
        row.hint ? el('span', { className: 'field-hint' }, row.hint) : null,
      ),
      el(
        'span',
        { className: 'setting-row-right' },
        busy ? spinnerEl(true) : null,
        el(
          'button',
          {
            type: 'button',
            role: 'switch',
            'aria-checked': String(checked),
            'aria-label': UI.settingToggleLabel(row.label),
            className: `toggle-switch${checked ? ' toggle-switch-on' : ''}`,
            disabled,
            onClick: () => {
              const payload = buildToggleSettingPayload(snapshot, bot, autoName, row.fieldKey, !checked)
              void saveAutomationPatch(row.key, payload)
            },
          },
          el('span', { className: 'toggle-thumb' }),
        ),
      ),
    )
  }

  if (row.type === 'string_list') {
    const items = Array.isArray(row.value) ? row.value : []
    const canDeleteItem = !(row.required && items.length <= 1)
    return [
      el(
        'div',
        { className: 'setting-row setting-row-list-header' },
        el('span', { className: 'setting-row-label' }, row.label),
        el(
          'span',
          { className: 'setting-row-right' },
          items.length === 0 ? el('span', { className: 'setting-row-value' }, UI.settingEmptyList) : null,
          el(
            'button',
            {
              type: 'button',
              className: 'icon-btn icon-btn-xs',
              title: UI.settingAddItemLabel(row.label),
              'aria-label': UI.settingAddItemLabel(row.label),
              disabled,
              onClick: () => {
                if (isBusy()) return
                showModal(openSettingModal(autoName, row, 'add_list_item'))
              },
            },
            svgIcon('plus', 13),
          ),
        ),
      ),
      ...items.map((item, idx) => {
        const itemKey = `${row.key}:${idx}`
        const itemBusy = state.deletingKey === itemKey
        return el(
          'div',
          { className: `setting-row setting-row-list-item${itemBusy ? ' setting-row-busy' : ''}` },
          el('span', { className: 'setting-list-item-text', title: item }, item),
          el(
            'span',
            { className: 'setting-row-tail' },
            itemBusy
              ? spinnerEl(true)
              : canDeleteItem
                ? el(
                    'button',
                    {
                      type: 'button',
                      className: 'setting-row-delete setting-row-delete-list',
                      title: UI.settingRemoveItemLabel(row.label, item),
                      'aria-label': UI.settingRemoveItemLabel(row.label, item),
                      disabled,
                      onClick: () => {
                        const payload = buildRemoveListItemPayload(snapshot, bot, autoName, row.fieldKey, idx)
                        void saveAutomationPatch(itemKey, payload)
                      },
                    },
                    svgIcon('close', 13),
                  )
                : null,
          ),
        )
      }),
    ]
  }

  if (row.type === 'int_map') {
    const entries = Array.isArray(row.mapEntries) ? row.mapEntries : []
    return [
      el(
        'div',
        { className: 'setting-row setting-row-list-header' },
        el('span', { className: 'setting-row-label' }, row.label),
        el(
          'span',
          { className: 'setting-row-right' },
          entries.length === 0 ? el('span', { className: 'setting-row-value' }, UI.settingEmptyList) : null,
          el(
            'button',
            {
              type: 'button',
              className: 'icon-btn icon-btn-xs',
              title: UI.settingAddMapEntryLabel(row.label),
              'aria-label': UI.settingAddMapEntryLabel(row.label),
              disabled,
              onClick: () => {
                if (isBusy()) return
                showModal(openSettingModal(autoName, row, 'add_map_entry'))
              },
            },
            svgIcon('plus', 13),
          ),
        ),
      ),
      ...entries.map((entry) => {
        const entryKey = `${row.key}:${entry.key}`
        const entryBusy = state.deletingKey === entryKey
        return el(
          'div',
          { className: `setting-row setting-row-map-item${entryBusy ? ' setting-row-busy' : ''}` },
          el(
            'button',
            {
              type: 'button',
              className: 'setting-row-main',
              'aria-label': UI.settingEditMapEntryLabel(row.label, entry.key),
              disabled,
              onClick: () => {
                if (isBusy()) return
                showModal(openSettingModal(autoName, row, 'edit_map_entry', entry))
              },
            },
            el('span', { className: 'setting-list-item-text', title: entry.key }, entry.key),
            el(
              'span',
              { className: 'setting-row-right' },
              el('span', { className: 'setting-row-value' }, String(entry.value)),
            ),
          ),
          el(
            'span',
            { className: 'setting-row-tail' },
            entryBusy
              ? spinnerEl(true)
              : [
                  el('span', { className: 'setting-row-chevron' }, svgIcon('chevronRight', 13)),
                  el(
                    'button',
                    {
                      type: 'button',
                      className: 'setting-row-delete',
                      title: UI.settingRemoveMapEntryLabel(row.label, entry.key),
                      'aria-label': UI.settingRemoveMapEntryLabel(row.label, entry.key),
                      disabled,
                      onClick: (event) => {
                        event.stopPropagation()
                        const payload = buildRemoveMapEntryPayload(
                          snapshot,
                          bot,
                          autoName,
                          row.fieldKey,
                          entry.key,
                        )
                        void saveAutomationPatch(entryKey, payload)
                      },
                    },
                    svgIcon('close', 13),
                  ),
                ],
          ),
        )
      }),
    ]
  }

  const mode = row.type === 'enum' ? 'enum' : 'scalar'
  return el(
    'div',
    { className: `setting-row${busy ? ' setting-row-busy' : ''}` },
    el(
      'button',
      {
        type: 'button',
        className: 'setting-row-main',
        disabled,
        onClick: () => {
          if (isBusy()) return
          showModal(openSettingModal(autoName, row, mode))
        },
      },
      el('span', { className: 'setting-row-label' }, row.label),
      el(
        'span',
        { className: 'setting-row-right' },
        row.isDefault
          ? el('span', { className: 'badge setting-row-default-badge' }, UI.settingDefaultHint)
          : null,
        row.notAllowed
          ? el('span', { className: 'badge badge-warning' }, UI.settingNotAllowedBadge)
          : null,
        el(
          'span',
          {
            className: `setting-row-value${row.notAllowed ? ' setting-row-value-unknown' : ''}`,
            title: row.valueText,
          },
          row.valueText,
        ),
      ),
    ),
    el(
      'span',
      { className: 'setting-row-tail' },
      busy
        ? spinnerEl(true)
        : el('span', { className: 'setting-row-chevron' }, svgIcon('chevronRight', 13)),
    ),
  )
}

export function renderAutomationsSection(automations, snapshot, bot) {
  if (!automations) return null
  return el(
    'section',
    { className: 'section' },
    el(
      'div',
      { className: 'section-header' },
      el('h2', { className: 'section-title' }, automations.title),
    ),
    automations.supported.map((auto) => {
      const hasCardRows = auto.settingRows.length > 0 || auto.rows.length > 0
      return el(
        'div',
        { className: 'automation-group' },
        el(
          'div',
          { className: 'automation-header' },
          el('span', { className: 'automation-name' }, auto.name),
          auto.supportsWorkerModels
            ? el(
                'button',
                {
                  type: 'button',
                  className: 'icon-btn icon-btn-xs',
                  title: UI.addAutomationSetting(auto.name),
                  'aria-label': UI.addAutomationSetting(auto.name),
                  disabled: isBusy() || !auto.canAdd,
                  onClick: () => {
                    if (isBusy()) return
                    showModal(openAddAutomationModal(snapshot, bot, auto.name, auto.scopeOptions))
                  },
                },
                svgIcon('plus', 14),
              )
            : null,
        ),
        auto.error ? renderAlert(auto.error, 'file', null) : null,
        auto.settingsError ? renderAlert(auto.settingsError, 'warning', null) : null,
        hasCardRows
          ? el(
              'div',
              { className: 'group-card' },
              auto.settingRows.flatMap((row) => renderAutomationSettingRow(auto.name, row, snapshot, bot)),
              auto.rows.map((row) =>
                renderSettingRow(
                  row,
                  row.target.scope === 'default' ? agentIconName(row.agent) : 'bolt',
                ),
              ),
            )
          : null,
      )
    }),
    automations.unsupported.length > 0
      ? el(
          'div',
          { className: 'group-card' },
          automations.unsupported.map((auto) =>
            el(
              'div',
              { className: 'setting-row setting-row-static' },
              el('span', { className: 'setting-row-icon' }, svgIcon('automation', 13)),
              el('span', { className: 'setting-row-label' }, auto.name),
              el(
                'span',
                { className: 'setting-row-right' },
                el('span', { className: 'setting-row-value' }, auto.label),
              ),
            ),
          ),
        )
      : null,
  )
}
