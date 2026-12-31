'use client';

import { clearAllSessionData } from './session';
import { signOut } from 'next-auth/react';

const SIGNED_OUT_URL = '/?session_expired=true&force_logout=true';

// Add a flag to prevent multiple simultaneous logout attempts
let isLoggingOut = false;

/** Signs out, then opens `callbackUrl`: the sign-in page unless told otherwise. */
export async function handleClientSignOut(
  sessionToken?: string,
  callbackUrl: string = SIGNED_OUT_URL
) {
  // Prevent multiple simultaneous logout attempts
  if (isLoggingOut) {
    return;
  }

  isLoggingOut = true;

  try {
    // Clear all session data first (cookies, localStorage, etc.). The
    // backend logout request goes through the /api/backend proxy, which
    // injects Authorization from the httpOnly session cookie, so the
    // backend can revoke refresh tokens without a client-held token.
    await clearAllSessionData(sessionToken);

    // Then call NextAuth signOut with redirect to ensure complete cleanup
    await signOut({
      redirect: true,
      callbackUrl,
    });
  } catch (_error) {
    // Ultimate fallback: force redirect with session expired flags
    window.location.href = callbackUrl;
  } finally {
    // Reset the flag
    isLoggingOut = false;
  }
}
