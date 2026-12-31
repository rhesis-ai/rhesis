'use client';

import { useSearchParams } from 'next/navigation';
import AuthPageShell from '@/components/auth/AuthPageShell';
import OAuthConsent, { readAuthorizeRequest } from './components/OAuthConsent';

/**
 * OAuth consent page, advertised as the authorization endpoint. It sits
 * outside the app shell; `proxy.ts` still sends signed-out visitors to sign
 * in and back here with the full query string.
 */
export default function OAuthAuthorizePage() {
  const searchParams = useSearchParams();
  return (
    <AuthPageShell focused>
      <OAuthConsent request={readAuthorizeRequest(searchParams)} />
    </AuthPageShell>
  );
}
