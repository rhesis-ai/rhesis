'use client';

import * as React from 'react';
import { Alert, AlertTitle, Button, CircularProgress } from '@mui/material';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useQueryClient } from '@tanstack/react-query';
import { useCan } from '@/components/common/Can';
import { useNotifications } from '@/components/common/NotificationContext';
import { Capability } from '@/constants/capabilities';
import {
  CLOUD_LINK_RESULT_PARAM,
  CloudLinkResult,
  LINK_INTENT_CLOUD,
  LINK_INTENT_PARAM,
} from '@/constants/oauth';
import { modelKeys, platformKeyKeys } from '@/constants/query-keys';
import { usePlatformKey } from '@/hooks/usePlatformKey';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { navigateTo } from '@/utils/browser-navigation';
import { errorStatus, oauthErrorMessage } from '@/utils/oauth-errors';

const LINKED_MESSAGE =
  "Signed in to Rhesis cloud. This instance can now use your account's models.";
const FAILED_MESSAGE =
  'Could not sign in to Rhesis cloud. Try again from the Models page.';
const NOT_AVAILABLE_MESSAGE =
  'Signing in to Rhesis cloud is turned off on this instance.';
const START_FALLBACK =
  'Could not reach Rhesis cloud. Check your connection and try again.';

/**
 * Tells the user once how the cloud sign-in went, then drops the
 * `cloud_link` param so a reload does not repeat it.
 */
function useCloudLinkResultNotice() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const queryClient = useQueryClient();
  const { show } = useNotifications();
  const result = searchParams.get(CLOUD_LINK_RESULT_PARAM);
  const handled = React.useRef<string | null>(null);

  React.useEffect(() => {
    if (!result || handled.current === result) return;
    handled.current = result;

    if (result === CloudLinkResult.LINKED) {
      show(LINKED_MESSAGE, { severity: 'success' });
      void queryClient.invalidateQueries({ queryKey: platformKeyKeys.all() });
      void queryClient.invalidateQueries({ queryKey: modelKeys.all() });
    } else {
      show(FAILED_MESSAGE, { severity: 'error' });
    }

    const rest = new URLSearchParams(searchParams.toString());
    rest.delete(CLOUD_LINK_RESULT_PARAM);
    const query = rest.toString();
    router.replace(query ? `${pathname}?${query}` : pathname, {
      scroll: false,
    });
  }, [result, searchParams, router, pathname, queryClient, show]);
}

/**
 * Offers "Sign in to Rhesis cloud" on a local instance that has no working
 * platform key, or when the URL asks for it with `?link=cloud`. Never
 * navigates on its own: the user presses the button.
 */
export default function CloudLinkPrompt() {
  useCloudLinkResultNotice();
  const searchParams = useSearchParams();
  const canManage = useCan(Capability.Platform.MANAGE);
  const { query, rhesisKeyEnabled } = usePlatformKey(canManage);
  const [starting, setStarting] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const status = query.data;
  const asked = searchParams.get(LINK_INTENT_PARAM) === LINK_INTENT_CLOUD;
  const keyWorks = !!status?.configured && status.valid !== false;

  // `status` is only there when the /platform routes answered, so the start
  // route exists too.
  if (!rhesisKeyEnabled || !canManage || !status) return null;
  if (keyWorks && !asked) return null;

  const start = async () => {
    setStarting(true);
    setError(null);
    try {
      const { authorize_url } = await new ApiClientFactory()
        .getOAuthClient()
        .startCloudLink();
      if (!navigateTo(authorize_url)) {
        setError(START_FALLBACK);
        setStarting(false);
      }
    } catch (err) {
      setError(
        errorStatus(err) === 404
          ? NOT_AVAILABLE_MESSAGE
          : oauthErrorMessage(err, START_FALLBACK)
      );
      setStarting(false);
    }
  };

  return (
    <Alert
      severity={error ? 'error' : 'info'}
      sx={{ mb: 3 }}
      action={
        <Button
          color="inherit"
          variant="outlined"
          size="small"
          onClick={start}
          disabled={starting}
          startIcon={
            starting ? (
              <CircularProgress size="1em" color="inherit" aria-hidden />
            ) : undefined
          }
        >
          Sign in to Rhesis cloud
        </Button>
      }
    >
      <AlertTitle>
        {keyWorks
          ? 'Connect this instance to Rhesis cloud again'
          : 'The Rhesis models need a Rhesis cloud account'}
      </AlertTitle>
      {error ??
        (keyWorks
          ? 'This instance already has a working platform key. Sign in to Rhesis cloud to replace it with a new one.'
          : "This instance has no working platform key. Sign in to Rhesis cloud and it will use your account's models.")}
    </Alert>
  );
}
