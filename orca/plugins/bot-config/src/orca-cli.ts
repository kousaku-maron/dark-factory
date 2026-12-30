import type {
  CliRepoEntry,
  CliWorktreeEntry,
  PairedEnvironment,
} from './protocol.ts'
import type { FramedCommandDeps, TerminalReadPage } from './framed-command.ts'

export const CLI_QUERY_TIMEOUT_MS = 15_000
export const CLI_TERMINAL_TIMEOUT_MS = 20_000
export const DEFAULT_ORCA_CLI_PATHS = [
  '/opt/homebrew/bin/orca',
  '/usr/local/bin/orca',
  '/Applications/Orca.app/Contents/Resources/bin/orca',
] as const

export type OrcaJsonRunner = (args: string[], options?: { timeoutMs?: number }) => Promise<unknown>

export function getOrcaCliCandidates(env: { ORCA_CLI_COMMAND?: string; HOME?: string }): string[] {
  const raw: string[] = []
  const override = env.ORCA_CLI_COMMAND?.trim() ?? ''
  if (override) {
    raw.push(override)
  }
  raw.push('orca', DEFAULT_ORCA_CLI_PATHS[0], DEFAULT_ORCA_CLI_PATHS[1])
  const trimmedHome = env.HOME?.trim() ?? ''
  if (trimmedHome) {
    const base = trimmedHome.replace(/\/+$/, '')
    raw.push(`${base}/.local/bin/orca`)
  }
  raw.push(DEFAULT_ORCA_CLI_PATHS[2])

  const seen = new Set<string>()
  const out: string[] = []
  for (const candidate of raw) {
    if (!seen.has(candidate)) {
      seen.add(candidate)
      out.push(candidate)
    }
  }
  return out
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function createCodedError(message: string, code: string): Error & { code: string } {
  return Object.assign(new Error(message), { code })
}

export function parseOrcaCliEnvelope(raw: unknown): unknown {
  if (!isPlainObject(raw)) {
    throw new Error('Orca CLI output is not a JSON object.')
  }
  if (raw.ok === true) {
    return raw.result
  }
  if (raw.ok === false) {
    const errObj = isPlainObject(raw.error) ? raw.error : null
    const code =
      errObj && typeof errObj.code === 'string' && errObj.code.trim() !== ''
        ? errObj.code
        : 'cli_error'
    const message =
      errObj && typeof errObj.message === 'string' && errObj.message.trim() !== ''
        ? errObj.message
        : 'Orca CLI command failed.'
    throw createCodedError(message, code)
  }
  throw new Error('Orca CLI output is missing boolean ok field.')
}

export function parsePairedEnvironments(result: unknown): PairedEnvironment[] {
  if (!isPlainObject(result) || !Array.isArray(result.environments)) {
    throw new Error('Orca CLI environment list result is missing environments array.')
  }
  const environments: PairedEnvironment[] = []
  for (const entry of result.environments) {
    if (!isPlainObject(entry) || typeof entry.id !== 'string') {
      continue
    }
    const id = entry.id.trim()
    if (!id) {
      continue
    }
    const name =
      typeof entry.name === 'string' && entry.name.trim() !== '' ? entry.name.trim() : id
    environments.push({ id, name })
  }
  return environments
}

export function parseCliRepos(result: unknown): CliRepoEntry[] {
  if (!isPlainObject(result) || !Array.isArray(result.repos)) {
    throw new Error('Orca CLI repo list result is missing repos array.')
  }
  const repos: CliRepoEntry[] = []
  for (const entry of result.repos) {
    if (
      !isPlainObject(entry) ||
      typeof entry.id !== 'string' ||
      entry.id.trim() === '' ||
      typeof entry.path !== 'string' ||
      typeof entry.displayName !== 'string'
    ) {
      continue
    }
    const repo: CliRepoEntry = {
      id: entry.id,
      path: entry.path,
      displayName: entry.displayName,
    }
    if (typeof entry.hiddenAt === 'number' || entry.hiddenAt === null) {
      repo.hiddenAt = entry.hiddenAt
    }
    repos.push(repo)
  }
  return repos
}

export function parseCliWorktrees(result: unknown): CliWorktreeEntry[] {
  if (!isPlainObject(result) || !Array.isArray(result.worktrees)) {
    throw new Error('Orca CLI worktree ps result is missing worktrees array.')
  }
  const worktrees: CliWorktreeEntry[] = []
  for (const entry of result.worktrees) {
    if (
      !isPlainObject(entry) ||
      typeof entry.worktreeId !== 'string' ||
      entry.worktreeId.trim() === '' ||
      typeof entry.path !== 'string' ||
      typeof entry.displayName !== 'string'
    ) {
      continue
    }
    const worktree: CliWorktreeEntry = {
      worktreeId: entry.worktreeId,
      path: entry.path,
      repo: typeof entry.repo === 'string' ? entry.repo : null,
      displayName: entry.displayName,
    }
    if (typeof entry.repoId === 'string' || entry.repoId === null) {
      worktree.repoId = entry.repoId
    }
    if (typeof entry.botHome === 'boolean') {
      worktree.botHome = entry.botHome
    }
    worktrees.push(worktree)
  }
  return worktrees
}

export function parseCliTerminalHandle(result: unknown): string {
  if (!isPlainObject(result) || !isPlainObject(result.terminal)) {
    throw new Error('Orca CLI terminal create result is missing terminal object.')
  }
  const handle = result.terminal.handle
  if (typeof handle !== 'string' || handle.trim() === '') {
    throw new Error('Orca CLI terminal create result is missing terminal handle.')
  }
  return handle
}

function parseOptionalCursor(value: unknown, fieldName: string): string | null | undefined {
  if (value === undefined) {
    return undefined
  }
  if (value === null) {
    return null
  }
  if (typeof value !== 'string' || value.trim() === '') {
    throw new Error(`Orca CLI terminal read result has invalid terminal.${fieldName}.`)
  }
  return value
}

export function parseCliTerminalRead(result: unknown): TerminalReadPage {
  if (!isPlainObject(result) || !isPlainObject(result.terminal)) {
    throw new Error('Orca CLI terminal read result is missing terminal object.')
  }
  const { tail, truncated, limited, oldestCursor, nextCursor, latestCursor } = result.terminal
  if (!Array.isArray(tail)) {
    throw new Error('Orca CLI terminal read result is missing terminal.tail array.')
  }
  const lines: string[] = []
  for (const line of tail) {
    if (typeof line !== 'string') {
      throw new Error('Orca CLI terminal read result contains a non-string line in terminal.tail.')
    }
    lines.push(line)
  }
  if (truncated !== undefined && typeof truncated !== 'boolean') {
    throw new Error('Orca CLI terminal read result has non-boolean terminal.truncated.')
  }
  if (limited !== undefined && typeof limited !== 'boolean') {
    throw new Error('Orca CLI terminal read result has non-boolean terminal.limited.')
  }
  const page: TerminalReadPage = { lines, truncated: truncated ?? false }
  if (limited !== undefined) {
    page.limited = limited
  }
  const parsedOldest = parseOptionalCursor(oldestCursor, 'oldestCursor')
  if (parsedOldest !== undefined) {
    page.oldestCursor = parsedOldest
  }
  const parsedNext = parseOptionalCursor(nextCursor, 'nextCursor')
  if (parsedNext !== undefined) {
    page.nextCursor = parsedNext
  }
  const parsedLatest = parseOptionalCursor(latestCursor, 'latestCursor')
  if (parsedLatest !== undefined) {
    page.latestCursor = parsedLatest
  }
  return page
}

export interface CreateCliEnvTerminalDepsParams {
  runOrcaJson: OrcaJsonRunner
  environmentId: string
  sleep: (ms: number) => Promise<void>
  now: () => number
  terminalTimeoutMs?: number
}

export function createCliEnvTerminalDeps(params: CreateCliEnvTerminalDepsParams): FramedCommandDeps {
  const timeoutOptions = { timeoutMs: params.terminalTimeoutMs ?? CLI_TERMINAL_TIMEOUT_MS }
  return {
    createTerminal: async ({ workspaceId, title, command }) => {
      const result = await params.runOrcaJson(
        [
          'terminal',
          'create',
          '--environment',
          params.environmentId,
          '--worktree',
          workspaceId,
          '--title',
          title,
          '--command',
          command,
          '--json',
        ],
        timeoutOptions,
      )
      return { terminalId: parseCliTerminalHandle(result) }
    },
    readTerminal: async ({ terminalId, maxLines, cursor }) => {
      const args = [
        'terminal',
        'read',
        '--environment',
        params.environmentId,
        '--terminal',
        terminalId,
      ]
      if (cursor !== undefined) {
        args.push('--cursor', cursor)
      }
      args.push('--limit', String(maxLines), '--json')
      const result = await params.runOrcaJson(args, timeoutOptions)
      return parseCliTerminalRead(result)
    },
    closeTerminal: async ({ terminalId }) => {
      return params.runOrcaJson(
        [
          'terminal',
          'close',
          '--environment',
          params.environmentId,
          '--terminal',
          terminalId,
          '--tab',
          '--json',
        ],
        timeoutOptions,
      )
    },
    sleep: params.sleep,
    now: params.now,
  }
}
