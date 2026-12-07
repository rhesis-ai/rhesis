export const dynamic = 'force-dynamic';

import * as React from 'react';
import { createServerApiFactory } from '@/utils/api-client/server-factory';
import { entityErrorView } from '@/utils/entity-error-view';
import { requireSession } from '@/utils/require-session';
import SessionDetailClient from './components/SessionDetailClient';

interface PageProps {
  params: Promise<{ identifier: string }>;
}

/** The page every link a coding agent gives points at. */
export default async function SessionDetailPage({ params }: PageProps) {
  await requireSession();

  const { identifier } = await params;
  const client = (await createServerApiFactory()).getDevSessionsClient();
  let page;
  try {
    page = await client.getPage(identifier);
  } catch (error) {
    const errorView = entityErrorView(error);
    if (errorView) return errorView;
    throw error;
  }

  return (
    <SessionDetailClient
      sessionId={identifier}
      initialPage={JSON.parse(JSON.stringify(page))}
    />
  );
}
