'use client';

import { useEffect, useRef, useState } from 'react';
import { Alert, Button } from '@mui/material';
import { useRouter, useSearchParams } from 'next/navigation';
import { useNotifications } from '@/components/common/NotificationContext';
import { PageLayout } from '@/components/layout/PageLayout';
import { PAGE_HEADERS } from '@/constants/page-headers';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { getErrorMessage } from '@/utils/entity-error-handler';
import { connectReturnPath } from '@/utils/tool-connect-return';
import ToolsLoading from '../(list)/loading';

const TOOLS_PATH = '/tools';

/** Where a provider sends the browser after the user approved Rhesis, or did not. */
export default function ToolConnectPage() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const { show } = useNotifications();
  const [error, setError] = useState<string | null>(null);
  // The code works once, and React runs effects twice in development.
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;

    const state = searchParams.get('state');
    const code = searchParams.get('code');
    if (!state || !code) {
      setError('The connection was not approved.');
      return;
    }
    new ApiClientFactory()
      .getToolsClient()
      .finishConnect({ state, code, iss: searchParams.get('iss') ?? undefined })
      .then(tool => {
        show(`${tool.name} is connected`, { severity: 'success' });
        router.replace(connectReturnPath(state) ?? TOOLS_PATH);
      })
      .catch(err => {
        setError(getErrorMessage(err) || 'Failed to connect the tool.');
      });
  }, [searchParams, router, show]);

  // The page this ends on, still loading, so nothing jumps on the way there.
  if (!error) return <ToolsLoading />;

  const returnPath = connectReturnPath(searchParams.get('state'));
  return (
    <PageLayout {...PAGE_HEADERS.tools} breadcrumbs={[]}>
      <Alert
        severity="error"
        action={
          <Button
            color="inherit"
            onClick={() => router.replace(returnPath ?? TOOLS_PATH)}
          >
            {returnPath ? 'Back to the task' : 'Back to Tools'}
          </Button>
        }
      >
        {error}
      </Alert>
    </PageLayout>
  );
}
