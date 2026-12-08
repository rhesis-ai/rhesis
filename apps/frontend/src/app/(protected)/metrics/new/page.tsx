import { redirect } from 'next/navigation';
import { createServerApiFactory } from '@/utils/api-client/server-factory';
import { requireSession } from '@/utils/require-session';
import { Model } from '@/utils/api-client/interfaces/model';
import NewMetricForm from './components/NewMetricForm';
import {
  NEW_METRIC_PARAM,
  type NewMetricInitialTarget,
} from '@/app/(protected)/metrics/new/components/new-metric-target';
import { isTargetShape } from '@/utils/metric-targets';

interface NewMetricPageProps {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}

/**
 * Server component: resolves the required `type` param (redirecting to
 * /metrics when it's missing, same as the old client-side effect) and
 * prefetches the evaluation models the form needs so the page arrives with
 * content already in place -- no client-side spinner on first load. Fails
 * open to "no initial data" so the client falls back to its own fetch.
 */
export default async function NewMetricPage({
  searchParams,
}: NewMetricPageProps) {
  await requireSession();

  const params = await searchParams;
  // First value wins on a repeated `?type=`, matching the `searchParams.get`
  // this replaced.
  const rawType = params.type;
  const type = (Array.isArray(rawType) ? rawType[0] : rawType) ?? null;

  if (!type) {
    redirect('/metrics');
  }

  let initialModels: Model[] | undefined;
  const initialTarget = await targetFromParams(params);

  try {
    const factory = await createServerApiFactory();
    const response = await factory.getModelsClient().getModels({
      sort_by: 'name',
      sort_order: 'asc',
      skip: 0,
      limit: 100,
    });
    initialModels = response.data;
  } catch {
    // Fall back to the client fetch.
  }

  return (
    <NewMetricForm
      type={type}
      initialModels={initialModels}
      initialTarget={initialTarget}
    />
  );
}

function firstParam(value: string | string[] | undefined): string | null {
  return (Array.isArray(value) ? value[0] : value) ?? null;
}

/**
 * The target a new metric starts with, when a link brings one: `saved_target`
 * (a saved target's id, which the metric then follows) or `target` (a target
 * as JSON), as "Evaluate spans like this" sends them.
 */
async function targetFromParams(
  params: Record<string, string | string[] | undefined>
): Promise<NewMetricInitialTarget | undefined> {
  const savedId = firstParam(params[NEW_METRIC_PARAM.SAVED_TARGET]);
  if (savedId) {
    try {
      const factory = await createServerApiFactory();
      const saved = await factory
        .getSavedTargetsClient()
        .getSavedTarget(savedId);
      return {
        target: saved.target,
        savedTarget: { id: saved.id, name: saved.name },
      };
    } catch {
      // An unknown id starts the form as usual.
      return undefined;
    }
  }
  const raw = firstParam(params[NEW_METRIC_PARAM.TARGET]);
  if (!raw) return undefined;
  try {
    const target = JSON.parse(raw);
    return isTargetShape(target) ? { target } : undefined;
  } catch {
    return undefined;
  }
}
