/**
 * Where a run was started: by `rhesis run --dev` (local) or `rhesis run` (cli), or
 * on the platform. Mirrors the backend.
 */
export const RUN_ORIGIN = {
  LOCAL: 'local',
  CLI: 'cli',
  PLATFORM: 'platform',
} as const;
export type RunOrigin = (typeof RUN_ORIGIN)[keyof typeof RUN_ORIGIN];

/** The runs list's Source filter value for development runs. */
export const DEVELOPMENT_SOURCE = 'development';
