import { hostDisplayLabel } from './bot-selection.js'
import { openAddBotModal, openAddServerModal } from './model-edit.js'
import { buildViewSections } from './view-rows.js'
import { renderAlert } from './panel-alert.js'
import { el, svgIcon } from './panel-dom.js'
import { renderModelModal } from './panel-model-modal.js'
import {
  renderAgentSection,
  renderAutomationsSection,
} from './panel-sections.js'
import { renderSettingModal } from './panel-setting-modal.js'
import {
  activeBot,
  activeSnapshot,
  dismissError,
  dismissNotice,
  handleWorkspaceContext,
  initializePanel,
  isBusy,
  onRender,
  reloadPanel,
  render,
  requestCloseModal,
  selectBot,
  showModal,
  state,
} from './panel-store.js'
import { UI } from './ui-text.js'

const orca = window.orca
const rootEl = document.getElementById('app')

function renderHeader(snapshot, bot) {
  const hostLabel = state.selectedHostId
    ? hostDisplayLabel(state.selectedHostId, state.hosts)
    : ''
  const title = bot ? bot.name : UI.title

  const showSwitcher = Boolean(snapshot && !state.isBotContext && snapshot.bots.length > 0 && bot)

  return el(
    'header',
    { className: 'header-card' },
    el(
      'div',
      { className: 'header-main' },
      el('div', { className: 'header-avatar' }, svgIcon('bot', 16)),
      el(
        'div',
        { className: 'header-info' },
        el(
          'div',
          { className: 'header-title-row' },
          el('h1', { className: 'header-title' }, title),
          bot?.agent ? el('span', { className: 'badge' }, bot.agent) : null,
        ),
        hostLabel ? el('div', { className: 'header-meta' }, hostLabel) : null,
      ),
      el(
        'button',
        {
          type: 'button',
          className: 'icon-btn',
          title: UI.reload,
          'aria-label': UI.reload,
          disabled: isBusy(),
          onClick: () => {
            void reloadPanel()
          },
        },
        svgIcon('refresh', 14, state.loading ? 'spin' : ''),
      ),
    ),
    showSwitcher
      ? el(
          'select',
          {
            className: 'bot-switcher',
            'aria-label': UI.botSelectLabel,
            disabled: isBusy(),
            value: bot.dirName,
            onChange: (event) => selectBot(event.target.value),
          },
          snapshot.bots.map((item) =>
            el(
              'option',
              { value: item.dirName },
              item.agent ? `${item.name} (${item.agent})` : item.name,
            ),
          ),
        )
      : null,
  )
}

function renderSkeleton() {
  return el(
    'div',
    { className: 'skeleton-stack', 'aria-label': UI.loadingSnapshot },
    el('div', { className: 'skeleton-heading' }),
    el('div', { className: 'skeleton-card' }),
    el('div', { className: 'skeleton-heading' }),
    el('div', { className: 'skeleton-card' }),
  )
}

function renderModal(snapshot) {
  const modal = state.modal
  if (!modal || !snapshot) return null
  if (modal.modalKind === 'setting') {
    return renderSettingModal(modal)
  }
  return renderModelModal(modal, snapshot)
}

function drawPanel() {
  if (!rootEl) return
  const snapshot = activeSnapshot()
  const bot = activeBot()

  const searchInputActive = document.activeElement?.id === 'modal-search'
  const searchSelectionStart = searchInputActive ? document.activeElement.selectionStart : null
  const searchSelectionEnd = searchInputActive ? document.activeElement.selectionEnd : null

  const nodes = [renderHeader(snapshot, bot)]

  if (state.error) {
    nodes.push(renderAlert(state.error, state.error.kind, dismissError))
  }

  if (state.notice) {
    nodes.push(renderAlert(state.notice, 'notice', dismissNotice))
  }

  if (!snapshot) {
    if (!state.initialized || state.loading) {
      nodes.push(renderSkeleton())
    } else {
      nodes.push(
        el(
          'div',
          { className: 'empty-card' },
          svgIcon('bot', 22),
          el('div', null, UI.emptySnapshot),
          el(
            'button',
            {
              type: 'button',
              className: 'btn btn-secondary btn-xs',
              disabled: isBusy(),
              onClick: () => {
                void reloadPanel()
              },
            },
            UI.reload,
          ),
        ),
      )
    }
  } else {
    const sections = buildViewSections(snapshot, bot)
    const sectionNodes = [
      renderAgentSection(sections.server, UI.addServerSetting, () => {
        if (isBusy()) return
        showModal(openAddServerModal(snapshot, sections.server.addableAgents))
      }),
    ]
    if (sections.bot && bot) {
      sectionNodes.push(
        renderAgentSection(sections.bot, UI.addBotSetting, () => {
          if (isBusy()) return
          showModal(openAddBotModal(snapshot, bot, sections.bot.addableAgents))
        }),
      )
    } else {
      sectionNodes.push(el('div', { className: 'empty-card' }, UI.emptyBots))
    }
    if (sections.automations) {
      sectionNodes.push(renderAutomationsSection(sections.automations, snapshot, bot))
    }
    nodes.push(el('div', { className: 'sections' }, sectionNodes))
  }

  const modalNode = renderModal(snapshot)
  if (modalNode) {
    nodes.push(modalNode)
  }

  rootEl.replaceChildren(...nodes)

  if (searchInputActive) {
    const nextSearch = document.getElementById('modal-search')
    if (nextSearch) {
      nextSearch.focus()
      if (searchSelectionStart !== null && searchSelectionEnd !== null) {
        nextSearch.setSelectionRange(searchSelectionStart, searchSelectionEnd)
      }
    }
  } else if (state.modal?.mode === 'enum') {
    document.getElementById('setting-modal-input')?.focus()
  }
}

document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && state.modal) {
    event.preventDefault()
    requestCloseModal()
  }
})

orca.on('theme', (theme) => {
  if (theme && (theme.colorScheme === 'light' || theme.colorScheme === 'dark')) {
    document.documentElement.dataset.theme = theme.colorScheme
  }
})

orca.on('workspace.changed', ({ context }) => {
  void handleWorkspaceContext(context)
})

onRender(drawPanel)
render()
void initializePanel()
