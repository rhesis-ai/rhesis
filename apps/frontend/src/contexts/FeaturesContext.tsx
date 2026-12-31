'use client';

/**
 * Central client-side feature gating primitive.
 *
 * `FeaturesProvider` fetches the current user's enabled features from
 * `GET /features` once on mount and exposes them via `useFeature` and
 * `<FeatureGate>`. Semantics are deliberately fail-closed:
 *
 * - During the initial fetch, `useFeature` returns `false` so gated UI
 *   never flashes before being hidden.
 * - On fetch error, every feature is treated as disabled. The error is
 *   surfaced via `useFeaturesState` for diagnostics or toast handling.
 *
 * Call sites always reference the `FeatureName` constant rather than
 * magic strings -- TypeScript catches typos that would otherwise fail
 * silently at runtime.
 */

import {
  DEFAULT_ENDPOINT_TIMEOUT_SECONDS,
  DEFAULT_MAX_TIMEOUT_SECONDS,
} from '@/constants/endpoint-timeout';
import {
  DEFAULT_MODEL_LABEL,
  type ModelPurpose,
} from '@/constants/model-types';
import { FeatureName } from '@/constants/features';
import { featureKeys } from '@/constants/query-keys';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type {
  DefaultModels,
  LicenseInfo,
  FeaturesResponse,
  Plan,
} from '@/utils/api-client/features-client';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useSession } from 'next-auth/react';
import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  type ReactNode,
} from 'react';
import {
  isAuthenticated,
  useHasOrganization,
  useUserScope,
} from '@/hooks/useIsAuthenticated';

interface FeaturesState {
  license: LicenseInfo | null;
  plan: Plan | null;
  enabled: ReadonlySet<string>;
  warnings: Readonly<Record<string, string>>;
  limits: Readonly<Record<string, number | null>>;
  isLocalMode: boolean;
  rhesisKeyEnabled: boolean;
  embeddingsEnabled: boolean;
  codeRunnerEnabled: boolean;
  /** `null` means unknown (loading, fetch error, or an older backend). */
  modelsReady: boolean | null;
  /** Empty means unknown. */
  defaultModels: DefaultModels;
  /** `null` means unknown; read it through `useMaxEndpointTimeoutSeconds`. */
  maxEndpointTimeoutSeconds: number | null;
  /** `null` means unknown; read it through `useDefaultEndpointTimeoutSeconds`. */
  defaultEndpointTimeoutSeconds: Readonly<Record<string, number>> | null;
  loading: boolean;
  error: Error | null;
}

const DEFAULT_STATE: FeaturesState = {
  license: null,
  plan: null,
  enabled: new Set<string>(),
  warnings: {},
  limits: {},
  isLocalMode: false,
  rhesisKeyEnabled: false,
  embeddingsEnabled: false,
  codeRunnerEnabled: false,
  modelsReady: null,
  defaultModels: {},
  maxEndpointTimeoutSeconds: null,
  defaultEndpointTimeoutSeconds: null,
  loading: true,
  error: null,
};

const FeaturesContext = createContext<FeaturesState>(DEFAULT_STATE);

export function FeaturesProvider({
  children,
  initialFeatures = null,
}: {
  children: ReactNode;
  /**
   * Server-fetched `GET /features` result (see `(protected)/layout.tsx`),
   * seeded as this query's `initialData` so `loading` is already `false` on
   * the very first client render instead of flashing "no features enabled"
   * for one round trip. `null` (no session server-side, or the fetch failed)
   * falls back to the normal client-side fetch.
   */
  initialFeatures?: FeaturesResponse | null;
}) {
  const { status } = useSession();
  const userScope = useUserScope();
  const hasOrganization = useHasOrganization();

  const { data, isLoading, error } = useQuery({
    queryKey: featureKeys.all(userScope),
    queryFn: () => new ApiClientFactory().getFeaturesClient().getFeatures(),
    // `!!userScope` closes the gap where `status` flips to 'authenticated'
    // before `userScope` reflects the real user id — without it the query
    // could run (and cache) under the `''` scope key.
    // A new account has no organization until onboarding, and this endpoint
    // answers 403 until then.
    enabled: isAuthenticated(status) && !!userScope && hasOrganization,
    staleTime: 5 * 60_000,
    ...(initialFeatures ? { initialData: initialFeatures } : {}),
  });

  const value = useMemo<FeaturesState>(() => {
    // Fail-closed while the session is still resolving or the query is idle/
    // in-flight. A disabled react-query (enabled: false) reports isLoading=false
    // with data=undefined, so we must gate on the auth status explicitly --
    // otherwise the idle state would be mistaken for "loaded, no features" and
    // gated UI (and downstream RBAC permissions) would flash permissive.
    if (!isAuthenticated(status) || isLoading) return DEFAULT_STATE;
    if (error)
      return {
        license: null,
        plan: null,
        enabled: new Set<string>(),
        warnings: {},
        limits: {},
        isLocalMode: false,
        rhesisKeyEnabled: false,
        embeddingsEnabled: false,
        codeRunnerEnabled: false,
        modelsReady: null,
        defaultModels: {},
        maxEndpointTimeoutSeconds: null,
        defaultEndpointTimeoutSeconds: null,
        loading: false,
        error: error instanceof Error ? error : new Error(String(error)),
      };
    if (!data) return DEFAULT_STATE;
    return {
      license: data.license,
      // `?? null` rather than a fabricated default: a response predating this
      // field is "unknown", not "free". Guessing would either prompt a paying
      // org to upgrade or style them as a tier they do not have.
      plan: data.plan ?? null,
      enabled: new Set<string>(data.enabled),
      warnings: data.warnings ?? {},
      limits: data.limits ?? {},
      isLocalMode: data.is_local ?? false,
      rhesisKeyEnabled: data.rhesis_key_enabled ?? false,
      embeddingsEnabled: data.embeddings_enabled ?? false,
      codeRunnerEnabled: data.code_runner_enabled ?? false,
      modelsReady: data.models_ready ?? null,
      defaultModels: data.default_models ?? {},
      maxEndpointTimeoutSeconds: data.max_endpoint_timeout_seconds ?? null,
      defaultEndpointTimeoutSeconds:
        data.default_endpoint_timeout_seconds ?? null,
      loading: false,
      error: null,
    };
  }, [data, isLoading, error, status]);

  return (
    <FeaturesContext.Provider value={value}>
      {children}
    </FeaturesContext.Provider>
  );
}

/**
 * Returns true iff the feature is enabled for the current user's org.
 * Fail-closed: returns false while loading or on fetch error.
 */
export function useFeature(name: FeatureName): boolean {
  const { enabled, loading } = useContext(FeaturesContext);
  if (loading) return false;
  return enabled.has(name);
}

/**
 * Returns the warning message for a feature, or null if the feature
 * is fully operational. Use this to show a banner when a feature is
 * licensed but its backing infrastructure is not yet configured.
 */
export function useFeatureWarning(name: FeatureName): string | null {
  const { warnings, loading } = useContext(FeaturesContext);
  if (loading) return null;
  return warnings[name] ?? null;
}

/**
 * Full state accessor for advanced consumers (error toasts, loading
 * spinners).
 *
 * For a plan, use `usePlan()` below rather than reading `license` from here.
 * Deriving anything displayable from `license.edition` is how a hardcoded
 * tier-name comparison gets reintroduced.
 */
export function useFeaturesState(): FeaturesState {
  return useContext(FeaturesContext);
}

/**
 * The org's plan, or `null` while loading, on error, or on a backend that
 * predates the field.
 *
 * **The single source for displaying a plan.** Pair it with `PlanBadge`, which
 * resolves styling from the plan's booleans — never from `name`. `null` means
 * "unknown", so render nothing rather than guessing a tier.
 *
 * Reads from `GET /features` because that response is server-seeded in the
 * protected layout, so the plan is known on first paint. It previously came
 * from `GET /usage`, which is client-fetched and left every plan surface blank
 * for a round trip on each cold load.
 */
export function usePlan(): Plan | null {
  return useContext(FeaturesContext).plan;
}

/**
 * Whether this deployment runs in local/self-hosted mode.
 *
 * Single source of truth for local-only UI (e.g. greying Polyphemus in the
 * provider picker) -- derived from the backend's `BACKEND_ENV` via
 * `GET /features`. Fail-closed: `false` while loading or on error.
 */
export function useIsLocalMode(): boolean {
  return useContext(FeaturesContext).isLocalMode;
}

/**
 * Whether the Rhesis platform API key option is enabled (ENABLE_RHESIS_KEY).
 *
 * Controls the platform key UI and endpoints independently of deployment type.
 * Fail-closed: `false` while loading or on error.
 */
export function useRhesisKeyEnabled(): boolean {
  return useContext(FeaturesContext).rhesisKeyEnabled;
}

/**
 * Whether embedding generation and its UI are on (EMBEDDINGS_ENABLED).
 * Fail-closed: `false` while loading or on error.
 */
export function useEmbeddingsEnabled(): boolean {
  return useContext(FeaturesContext).embeddingsEnabled;
}

/**
 * Whether this install can run metrics written as code (CODE_RUNNER_URL).
 * Fail-closed: `false` while loading or on error.
 */
export function useCodeRunnerEnabled(): boolean {
  return useContext(FeaturesContext).codeRunnerEnabled;
}

/**
 * Whether the user's default generation and evaluation models can be built.
 * `null` means unknown; treat it as ready, because a wrong `false` locks the
 * user out of the app.
 */
export function useModelsReady(): boolean | null {
  return useContext(FeaturesContext).modelsReady;
}

/** What to call the default model for a purpose: "Default model · openai/gpt-4o". */
export function useDefaultModelLabel(purpose?: ModelPurpose): string {
  const { defaultModels } = useContext(FeaturesContext);
  const name = purpose && defaultModels[purpose];
  return name ? `${DEFAULT_MODEL_LABEL} · ${name}` : DEFAULT_MODEL_LABEL;
}

/**
 * Longest `timeout_seconds` an endpoint may set, from the server's
 * MAX_ENDPOINT_TIMEOUT. Falls back to the default ceiling while loading or on
 * an older backend; the backend still validates on save.
 */
export function useMaxEndpointTimeoutSeconds(): number {
  return (
    useContext(FeaturesContext).maxEndpointTimeoutSeconds ??
    DEFAULT_MAX_TIMEOUT_SECONDS
  );
}

/**
 * The timeout an endpoint of this connection type gets when it sets none, from
 * the server. Falls back to the built-in defaults while loading or on an older
 * backend.
 */
export function useDefaultEndpointTimeoutSeconds(
  connectionType: string
): number {
  const fromServer = useContext(FeaturesContext).defaultEndpointTimeoutSeconds;
  return (
    fromServer?.[connectionType] ??
    DEFAULT_ENDPOINT_TIMEOUT_SECONDS[connectionType] ??
    DEFAULT_ENDPOINT_TIMEOUT_SECONDS.REST
  );
}

/**
 * Returns a callback that refetches `GET /features`. Call it after anything
 * that changes model readiness; the response is otherwise cached for five
 * minutes.
 */
export function useRefreshFeatures(): () => Promise<void> {
  const queryClient = useQueryClient();
  const userScope = useUserScope();

  return useCallback(async () => {
    if (!userScope) return;
    await queryClient.invalidateQueries({
      queryKey: featureKeys.all(userScope),
    });
  }, [queryClient, userScope]);
}

/**
 * Per-resource quota limits from the current org's tier, keyed by
 * resource name (e.g. `"seats"`, `"projects"`). `null` means unlimited.
 * Empty while loading or on error.
 */
export function useLimits(): Readonly<Record<string, number | null>> {
  return useContext(FeaturesContext).limits;
}

/**
 * Declarative conditional renderer. Renders `children` when `feature`
 * is enabled, `fallback` otherwise.
 */
export function FeatureGate({
  feature,
  fallback = null,
  children,
}: {
  feature: FeatureName;
  fallback?: ReactNode;
  children: ReactNode;
}) {
  const enabled = useFeature(feature);
  return <>{enabled ? children : fallback}</>;
}
