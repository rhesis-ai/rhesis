import { requireSession } from '@/utils/require-session';
import SavedTargetView from '@/app/(protected)/metrics/targets/[id]/SavedTargetView';

interface PageProps {
  params: Promise<{ id: string }>;
}

/** A saved target: what it picks, the metrics that use it, and its matches. */
export default async function SavedTargetPage({ params }: PageProps) {
  await requireSession();
  const { id } = await params;
  return <SavedTargetView id={id} />;
}
