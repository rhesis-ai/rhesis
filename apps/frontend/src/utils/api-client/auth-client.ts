import { EMAIL_NOT_VERIFIED } from '@/constants/auth';

/** The account is locked until the user opens the link we emailed them. */
export class EmailNotVerifiedError extends Error {}

export interface TermsStatus {
  terms_accepted: boolean;
  has_prior_acceptance: boolean;
}

export async function fetchTermsStatus(): Promise<TermsStatus> {
  const response = await fetch('/api/backend/auth/terms-status', {
    credentials: 'include',
  });
  if (!response.ok) {
    throw new Error(`Failed to fetch terms status (${response.status})`);
  }
  const data = await response.json();
  return {
    terms_accepted: Boolean(data.terms_accepted),
    has_prior_acceptance: Boolean(data.has_prior_acceptance),
  };
}

export async function acceptTerms(): Promise<void> {
  const response = await fetch('/api/backend/auth/accept-terms', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    credentials: 'include',
  });

  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    if (data.detail === EMAIL_NOT_VERIFIED) throw new EmailNotVerifiedError();
    throw new Error('Failed to record terms acceptance');
  }
}

export interface ChangePasswordParams {
  current_password?: string;
  new_password: string;
}

export interface ChangePasswordResponse {
  success: boolean;
  message: string;
  session_token: string;
  auth_code?: string;
}

export async function changePassword(
  params: ChangePasswordParams
): Promise<ChangePasswordResponse> {
  const response = await fetch('/api/backend/auth/change-password', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'include',
    body: JSON.stringify(params),
  });

  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(data.detail || 'Password change failed');
  }

  return response.json();
}
