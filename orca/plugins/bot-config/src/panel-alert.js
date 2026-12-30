import { el, svgIcon } from './panel-dom.js'
import { isBusy, reloadPanel, setModal } from './panel-store.js'
import { UI } from './ui-text.js'

export function renderAlert(alert, kind, onDismiss) {
  const title =
    kind === 'conflict'
      ? UI.conflictTitle
      : kind === 'validation'
        ? UI.validationErrorTitle
        : kind === 'file'
          ? UI.fileErrorTitle
          : kind === 'warning'
            ? ''
            : kind === 'notice'
              ? ''
              : UI.connectionErrorTitle
  const variant =
    kind === 'warning' ? 'alert-warning' : kind === 'notice' ? 'alert-notice' : 'alert-danger'
  return el(
    'div',
    { className: `alert ${variant}`, role: kind === 'notice' ? 'status' : 'alert' },
    el(
      'div',
      { className: 'alert-body' },
      title ? el('div', { className: 'alert-title' }, title) : null,
      el('div', { className: 'alert-message' }, typeof alert === 'string' ? alert : alert.message),
      kind === 'conflict'
        ? el(
            'div',
            { className: 'alert-actions' },
            el(
              'button',
              {
                type: 'button',
                className: 'btn btn-secondary btn-xs',
                disabled: isBusy(),
                onClick: () => {
                  setModal(null)
                  void reloadPanel()
                },
              },
              UI.reload,
            ),
          )
        : null,
    ),
    onDismiss
      ? el(
          'button',
          {
            type: 'button',
            className: 'icon-btn icon-btn-xs',
            'aria-label': UI.dismiss,
            onClick: onDismiss,
          },
          svgIcon('close', 13),
        )
      : null,
  )
}
