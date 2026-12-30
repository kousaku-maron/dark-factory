import type {
  BotWorkspaceRef,
  CliRepoEntry,
  CliWorktreeEntry,
  HostOption,
  ListHostsOutput,
  PairedEnvironment,
  PairedHostOption,
  ProjectEntry,
  WorkspaceOption,
} from './protocol.ts'
import {
  LOCAL_HOST_ID,
  formatUnknownError,
  hostSelectionRank,
} from './domain.js'
import {
  CLI_QUERY_TIMEOUT_MS,
  parseCliRepos,
  parseCliWorktrees,
  parsePairedEnvironments,
} from './orca-cli.ts'
import type { OrcaJsonRunner } from './orca-cli.ts'

export const API_SCRIPT_REL = 'orca/lib/bot_config_api.py'
export const ENV_HOST_PREFIX = 'env:'
export const REPOSITORY_NAME = 'dark-factory'
export function normalizeHostId(hostId: string | null | undefined): string {
  const trimmed = hostId?.trim() ?? ''
  return trimmed || LOCAL_HOST_ID
}

export function formatEnvHostId(envId: string): string {
  return `${ENV_HOST_PREFIX}${envId}`
}

export function isBotFolderPath(path: string): boolean {
  return path.includes('/.orca/bots/') || path.includes('\\.orca\\bots\\')
}

export function pathBasename(rawPath: string): string {
  const trimmed = rawPath.trim().replace(/[\\/]+$/, '')
  if (!trimmed) {
    return ''
  }
  const idx = Math.max(trimmed.lastIndexOf('/'), trimmed.lastIndexOf('\\'))
  return idx >= 0 ? trimmed.slice(idx + 1) : trimmed
}

export function buildApiScriptPath(basePath: string): string {
  const trimmed = basePath.trim().replace(/\/+$/, '')
  if (!trimmed) {
    return API_SCRIPT_REL
  }
  return `${trimmed}/${API_SCRIPT_REL}`
}

export interface ResolvePairedEnvironmentHostInput {
  env: PairedEnvironment
  repos: readonly CliRepoEntry[]
  worktrees: readonly CliWorktreeEntry[]
  configuredApiScriptPath?: string
}

export function resolvePairedEnvironmentHost(
  input: ResolvePairedEnvironmentHostInput,
): PairedHostOption | null {
  const { env, repos, worktrees } = input
  if (worktrees.length === 0) {
    return null
  }
  const factoryRepos = repos.filter(
    (repo) => repo.displayName === REPOSITORY_NAME && repo.path.trim() !== '',
  )
  const preferredRepo =
    factoryRepos.find((repo) => repo.hiddenAt == null) ?? factoryRepos[0]
  const factoryRepoIds = new Set(factoryRepos.map((repo) => repo.id))

  const isFactoryWs = (ws: CliWorktreeEntry): boolean =>
    ws.repo === REPOSITORY_NAME ||
    ws.displayName === REPOSITORY_NAME ||
    (ws.repoId != null && factoryRepoIds.has(ws.repoId))
  const isBotWs = (ws: CliWorktreeEntry): boolean =>
    ws.botHome === true || isBotFolderPath(ws.path)

  const factoryWs = worktrees.find(isFactoryWs)
  const botWorktrees = worktrees.filter(isBotWs)
  const botFolderWs = botWorktrees[0]
  const runnerWorkspace = factoryWs ?? botFolderWs ?? worktrees[0]
  const botWorkspaces: BotWorkspaceRef[] = botWorktrees.map((ws) => ({
    workspaceId: ws.worktreeId,
    displayName: ws.displayName,
    dirName: pathBasename(ws.path),
  }))

  const configuredPath = input.configuredApiScriptPath?.trim() ?? ''
  const wsWithPath = worktrees.find((ws) => isFactoryWs(ws) && ws.path.trim() !== '')

  let apiScriptPath: string | null = null
  if (configuredPath) {
    apiScriptPath = configuredPath
  } else if (preferredRepo) {
    apiScriptPath = buildApiScriptPath(preferredRepo.path)
  } else if (wsWithPath) {
    apiScriptPath = buildApiScriptPath(wsWithPath.path)
  }

  return {
    hostId: formatEnvHostId(env.id),
    label: env.name.trim() || env.id,
    isLocal: false,
    transport: 'cli-env',
    environmentId: env.id,
    runnerWorkspaceId: runnerWorkspace.worktreeId,
    apiScriptPath,
    hasBotFolder: botWorkspaces.length > 0,
    hasFactory: factoryRepos.length > 0 || factoryWs !== undefined,
    botWorkspaces,
  }
}

export interface DiscoverPairedEnvironmentHostsInput {
  runOrcaJson: OrcaJsonRunner
  configuredApiScriptPath?: string
  queryTimeoutMs?: number
  onWarn?: (message: string) => void
}

export async function discoverPairedEnvironmentHosts(
  input: DiscoverPairedEnvironmentHostsInput,
): Promise<PairedHostOption[]> {
  const timeoutOptions = { timeoutMs: input.queryTimeoutMs ?? CLI_QUERY_TIMEOUT_MS }
  let environments: PairedEnvironment[]
  try {
    const envResult = await input.runOrcaJson(['environment', 'list', '--json'], timeoutOptions)
    environments = parsePairedEnvironments(envResult)
  } catch (err) {
    input.onWarn?.(`Failed to list paired Orca environments: ${formatUnknownError(err)}`)
    return []
  }

  const results = await Promise.all(
    environments.map(async (env): Promise<PairedHostOption | null> => {
      try {
        const [repoResult, worktreeResult] = await Promise.all([
          input.runOrcaJson(['repo', 'list', '--environment', env.id, '--json'], timeoutOptions),
          input.runOrcaJson(
            ['worktree', 'ps', '--environment', env.id, '--limit', '50', '--json'],
            timeoutOptions,
          ),
        ])
        const repos = parseCliRepos(repoResult)
        const worktrees = parseCliWorktrees(worktreeResult)
        return resolvePairedEnvironmentHost({
          env,
          repos,
          worktrees,
          configuredApiScriptPath: input.configuredApiScriptPath,
        })
      } catch (err) {
        input.onWarn?.(
          `Failed to inspect paired Orca environment "${env.name}" (${env.id}): ${formatUnknownError(err)}`,
        )
        return null
      }
    }),
  )

  return results.filter((host): host is PairedHostOption => host !== null)
}

export interface ResolveHostTargetsInput {
  workspaces: readonly WorkspaceOption[]
  projects: readonly ProjectEntry[]
  pairedHosts?: readonly PairedHostOption[]
  configuredApiScriptPath?: string
}

export function resolveHostTargets(input: ResolveHostTargetsInput): ListHostsOutput {
  const workspacesByHost = new Map<string, WorkspaceOption[]>()
  for (const ws of input.workspaces) {
    const hostId = normalizeHostId(ws.hostId)
    const list = workspacesByHost.get(hostId)
    if (list) {
      list.push(ws)
    } else {
      workspacesByHost.set(hostId, [ws])
    }
  }

  const projectsByHost = new Map<string, ProjectEntry[]>()
  for (const project of input.projects) {
    const hostId = normalizeHostId(project.hostId)
    const list = projectsByHost.get(hostId)
    if (list) {
      list.push(project)
    } else {
      projectsByHost.set(hostId, [project])
    }
  }

  const configuredPath = input.configuredApiScriptPath?.trim() ?? ''
  const hosts: HostOption[] = []
  const seenHostIds = new Set<string>()

  for (const [hostId, hostWorkspaces] of workspacesByHost) {
    const hostProjects = projectsByHost.get(hostId) ?? []
    const factoryProjects = hostProjects.filter((p) => p.name === REPOSITORY_NAME)
    const factoryProjectIds = new Set(factoryProjects.map((p) => p.id))
    const isFactoryWs = (ws: WorkspaceOption): boolean =>
      ws.project === REPOSITORY_NAME ||
      ws.name === REPOSITORY_NAME ||
      (ws.projectId != null && factoryProjectIds.has(ws.projectId))

    const factoryWs = hostWorkspaces.find(isFactoryWs)
    const botFolderWorkspaces = hostWorkspaces.filter((ws) => isBotFolderPath(ws.path))
    const botFolderWs = botFolderWorkspaces[0]
    const runnerWorkspace = factoryWs ?? botFolderWs ?? hostWorkspaces[0]
    const botWorkspaces: BotWorkspaceRef[] = botFolderWorkspaces.map((ws) => ({
      workspaceId: ws.id,
      displayName: ws.name,
      dirName: pathBasename(ws.path),
    }))

    const projectWithPath = factoryProjects.find((p) => p.path.trim() !== '')
    const wsWithPath = hostWorkspaces.find((ws) => isFactoryWs(ws) && ws.path.trim() !== '')

    let apiScriptPath: string | null = null
    if (configuredPath) {
      apiScriptPath = configuredPath
    } else if (projectWithPath) {
      apiScriptPath = buildApiScriptPath(projectWithPath.path)
    } else if (wsWithPath) {
      apiScriptPath = buildApiScriptPath(wsWithPath.path)
    }

    seenHostIds.add(hostId)
    hosts.push({
      hostId,
      label: hostId,
      isLocal: hostId === LOCAL_HOST_ID,
      transport: 'host-api',
      runnerWorkspaceId: runnerWorkspace.id,
      apiScriptPath,
      hasBotFolder: botWorkspaces.length > 0,
      hasFactory: factoryProjects.length > 0 || factoryWs !== undefined,
      botWorkspaces,
    })
  }

  for (const paired of input.pairedHosts ?? []) {
    if (seenHostIds.has(paired.hostId)) {
      continue
    }
    seenHostIds.add(paired.hostId)
    hosts.push(paired)
  }

  let selectedHostId: string | null = null
  let bestRank = Number.POSITIVE_INFINITY
  for (const host of hosts) {
    const rank = hostSelectionRank(host)
    if (rank < bestRank) {
      bestRank = rank
      selectedHostId = host.hostId
    }
  }

  return { hosts, selectedHostId }
}
