import { gunzipSync } from 'node:zlib'
import type { ApiErrorResult } from './protocol.ts'
import { formatUnknownError } from './domain.js'

export const FRAME_BEGIN = '<<<ORCA_BOT_CONFIG_BEGIN>>>'
export const FRAME_END = '<<<ORCA_BOT_CONFIG_END>>>'
export const POLL_INTERVAL_MS = 150
export const COMMAND_TIMEOUT_MS = 75_000
const FALLBACK_RESOLVER_PY =
  'import base64,gzip,json,os,runpy,sys; ' + // test-reads: nothing
  'link=os.path.join(os.environ.get("HOME") or os.path.expanduser("~"),".config","pstack-out-of-tree"); ' +
  'real=os.path.realpath(link) if os.path.exists(link) else ""; ' +
  'drv,rest=os.path.splitdrive(real); ' +
  'parts=[p for p in rest.split(os.sep) if p]; ' +
  'root=drv+(os.sep if rest.startswith(os.sep) else ""); ' +
  'found=next((os.path.join(root,*parts[:i],"orca","lib","bot_config_api.py") for i in range(len(parts),-1,-1) if real and os.path.isfile(os.path.join(root,*parts[:i],"orca","lib","bot_config_api.py"))),None); ' +
  'sys.argv=[found]+sys.argv[1:] if found else sys.argv; ' +
  'runpy.run_path(found,run_name="__main__") if found else (' + // test-reads: orca/lib/bot_config_api.py
  'print("<<<ORCA_BOT_CONFIG_"+"BEGIN>>>"),' +
  'print(base64.encodebytes(gzip.compress(json.dumps({"ok":False,"code":"api_script_not_found","error":"Could not resolve orca/lib/bot_config_api.py from "+link+". Set apiScriptPath in plugin settings."},ensure_ascii=False,separators=(",",":")).encode("utf-8"),compresslevel=6,mtime=0)).decode("ascii"),end=""),' +
  'print("<<<ORCA_BOT_CONFIG_"+"END>>>"),' +
  'sys.exit(1))'

const ANSI_OSC_RE = /\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g
const ANSI_CSI_RE = /\x1b\[[0-?]*[ -/]*[@-~]/g
const ANSI_SINGLE_RE = /\x1b[@-Z\\-_]/g
const CONTROL_OR_SPACE_RE = /[\x00-\x20\x7f]+/g
const BASE64_RE = /^[A-Za-z0-9+/]*={0,2}$/

export function encodeUtf8Base64(text: string): string {
  const bytes = new TextEncoder().encode(text)
  let binary = ''
  for (let i = 0; i < bytes.length; i++) {
    binary += String.fromCharCode(bytes[i])
  }
  return btoa(binary)
}

export function shellQuote(value: string): string {
  return `'${value.replace(/'/g, "'\\''")}'`
}

export function shellQuotePath(value: string): string {
  if (value === '~') {
    return '"$HOME"'
  }
  if (value.startsWith('~/')) {
    return `"$HOME"/${shellQuote(value.slice(2))}`
  }
  return shellQuote(value)
}

export interface BuildApiCommandArgs {
  apiScriptPath: string | null
  subcommand: 'snapshot' | 'preview' | 'save'
  botsRoot?: string
  payloadJson?: string
}

export function buildApiCommand(args: BuildApiCommandArgs): string {
  const trimmedScript = args.apiScriptPath?.trim() ?? ''
  const parts = trimmedScript
    ? ['python3', shellQuotePath(trimmedScript), args.subcommand, '--framed']
    : ['python3', '-c', shellQuote(FALLBACK_RESOLVER_PY), args.subcommand, '--framed']
  const trimmedRoot = args.botsRoot?.trim() ?? ''
  if (trimmedRoot) {
    parts.push('--bots-root', shellQuotePath(trimmedRoot))
  }
  if (args.payloadJson !== undefined) {
    parts.push('--payload-b64', shellQuote(encodeUtf8Base64(args.payloadJson)))
  }
  return parts.join(' ')
}

export type FramedParseResult =
  | { status: 'pending' }
  | { status: 'ok'; data: unknown }
  | { status: 'error'; message: string }

export function stripAnsi(text: string): string {
  return text
    .replace(ANSI_OSC_RE, '')
    .replace(ANSI_CSI_RE, '')
    .replace(ANSI_SINGLE_RE, '')
    .replace(/\r/g, '')
}

export function extractFramedPayload(rawOutput: string): FramedParseResult {
  const cleaned = stripAnsi(rawOutput)
  const beginIdx = cleaned.indexOf(FRAME_BEGIN)
  if (beginIdx === -1) {
    if (cleaned.indexOf(FRAME_END) !== -1) {
      return {
        status: 'error',
        message: 'bot_config_api.py output was truncated (BEGIN marker missing before END marker).',
      }
    }
    return { status: 'pending' }
  }
  const contentStart = beginIdx + FRAME_BEGIN.length
  const endIdx = cleaned.indexOf(FRAME_END, contentStart)
  if (endIdx === -1) {
    return { status: 'pending' }
  }
  const compact = cleaned.slice(contentStart, endIdx).replace(CONTROL_OR_SPACE_RE, '')
  if (!compact || compact.length % 4 !== 0 || !BASE64_RE.test(compact)) {
    return { status: 'error', message: 'Invalid base64 payload between frame markers.' }
  }
  let jsonText: string
  try {
    const compressed = Buffer.from(compact, 'base64')
    const decompressed = gunzipSync(compressed)
    jsonText = new TextDecoder('utf-8', { fatal: true }).decode(decompressed)
  } catch (err) {
    return {
      status: 'error',
      message: `Failed to decode framed gzip/base64 payload: ${formatUnknownError(err)}`,
    }
  }
  try {
    return { status: 'ok', data: JSON.parse(jsonText) as unknown }
  } catch (err) {
    return { status: 'error', message: `Failed to parse framed JSON payload: ${formatUnknownError(err)}` }
  }
}

export function parseApiResult<T extends { ok: true }>(raw: unknown): T | ApiErrorResult {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    return { ok: false, code: 'invalid_response', error: 'Response payload is not a JSON object.' }
  }
  const record = raw as Record<string, unknown>
  if (record.ok === true) {
    return raw as T
  }
  if (record.ok === false) {
    const code = typeof record.code === 'string' && record.code ? record.code : 'api_error'
    const error = typeof record.error === 'string' && record.error ? record.error : 'Unknown API error.'
    const out: ApiErrorResult = { ok: false, code, error }
    if (typeof record.expectedSha256 === 'string' || record.expectedSha256 === null) {
      out.expectedSha256 = record.expectedSha256
    }
    if (typeof record.currentSha256 === 'string' || record.currentSha256 === null) {
      out.currentSha256 = record.currentSha256
    }
    if (typeof record.path === 'string') {
      out.path = record.path
    }
    return out
  }
  return { ok: false, code: 'invalid_response', error: 'Response payload is missing boolean ok field.' }
}

export interface SerialQueue {
  run<T>(task: () => Promise<T>): Promise<T>
}

export function createSerialQueue(): SerialQueue {
  let tail: Promise<void> = Promise.resolve()
  return {
    run<T>(task: () => Promise<T>): Promise<T> {
      const next = tail.then(task, task)
      tail = next.then(
        () => undefined,
        () => undefined,
      )
      return next
    },
  }
}

export interface TerminalReadPage {
  lines: string[]
  truncated: boolean
  limited?: boolean
  oldestCursor?: string | null
  nextCursor?: string | null
  latestCursor?: string | null
}

export interface FramedCommandDeps {
  createTerminal: (params: { workspaceId: string; title: string; command: string }) => Promise<{ terminalId: string }>
  readTerminal: (params: { terminalId: string; maxLines: number; cursor?: string }) => Promise<TerminalReadPage>
  closeTerminal: (params: { terminalId: string }) => Promise<unknown>
  sleep: (ms: number) => Promise<void>
  now: () => number
}

export interface FramedCommandOptions {
  pollIntervalMs?: number
  timeoutMs?: number
  signal?: AbortSignal
  title?: string
}

function formatTimeoutError(timeoutMs: number, output: string): Error {
  const tail = stripAnsi(output).trim().slice(-600)
  return new Error(
    tail
      ? `Timed out waiting for bot_config_api.py response (${timeoutMs}ms). Output tail:\n${tail}`
      : `Timed out waiting for bot_config_api.py response (${timeoutMs}ms).`,
  )
}

export async function runFramedCommand(
  deps: FramedCommandDeps,
  command: string,
  workspaceId: string,
  options: FramedCommandOptions = {},
): Promise<unknown> {
  const pollIntervalMs = options.pollIntervalMs ?? POLL_INTERVAL_MS
  const timeoutMs = options.timeoutMs ?? COMMAND_TIMEOUT_MS
  const title = options.title ?? 'Bot Config'
  const signal = options.signal

  if (signal?.aborted) {
    throw new Error('Request was cancelled before opening a terminal.')
  }

  const { terminalId } = await deps.createTerminal({ workspaceId, title, command })
  let lastOutput = ''
  let cursor: string | null = null
  let bufferedLines: string[] = []
  let restartedFromOldest = false
  const deadline = deps.now() + timeoutMs

  try {
    while (true) {
      if (signal?.aborted) {
        throw new Error('Request was cancelled while waiting for bot_config_api.py.')
      }
      const prevCursor = cursor
      const page = await deps.readTerminal({
        terminalId,
        maxLines: 2000,
        ...(prevCursor !== null ? { cursor: prevCursor } : {}),
      })

      if (
        prevCursor === null &&
        !restartedFromOldest &&
        page.limited === true &&
        typeof page.oldestCursor === 'string'
      ) {
        const quick = extractFramedPayload(page.lines.join('\n'))
        if (quick.status === 'ok') {
          return quick.data
        }
        restartedFromOldest = true
        cursor = page.oldestCursor
        bufferedLines = []
        if (deps.now() >= deadline) {
          throw formatTimeoutError(timeoutMs, page.lines.join('\n'))
        }
        continue
      }

      bufferedLines = prevCursor === null ? page.lines : bufferedLines.concat(page.lines)
      if (typeof page.nextCursor === 'string') {
        cursor = page.nextCursor
      }

      lastOutput = bufferedLines.join('\n')
      const parsed = extractFramedPayload(lastOutput)
      if (parsed.status === 'ok') {
        return parsed.data
      }

      const morePagesAvailable =
        page.limited === true &&
        typeof page.nextCursor === 'string' &&
        page.nextCursor !== prevCursor &&
        (typeof page.latestCursor !== 'string' || page.nextCursor !== page.latestCursor) &&
        page.lines.length > 0

      if (!morePagesAvailable && parsed.status === 'error') {
        throw new Error(parsed.message)
      }
      if (deps.now() >= deadline) {
        throw formatTimeoutError(timeoutMs, lastOutput)
      }
      if (morePagesAvailable) {
        continue
      }
      await deps.sleep(pollIntervalMs)
    }
  } finally {
    await deps.closeTerminal({ terminalId }).catch(() => undefined)
  }
}
