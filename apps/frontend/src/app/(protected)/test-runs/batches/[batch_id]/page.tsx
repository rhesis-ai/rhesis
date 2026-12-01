import { createServerApiFactory } from '@/utils/api-client/server-factory';
import { entityErrorView } from '@/utils/entity-error-view';
import { requireSession } from '@/utils/require-session';
import BatchPageClient from './components/BatchPageClient';

interface PageProps {
  params: Promise<{ batch_id: string }>;
}

export default async function TestRunBatchPage({ params }: PageProps) {
  await requireSession();
  const { batch_id: batchId } = await params;
  const apiFactory = await createServerApiFactory();

  let batch;
  try {
    batch = await apiFactory.getTestRunsClient().getBatch(batchId);
  } catch (error) {
    const errorView = entityErrorView(error);
    if (errorView) return errorView;
    throw error;
  }

  return <BatchPageClient batchId={batchId} initialBatch={batch} />;
}
