'use client';

import * as React from 'react';
import { useSession } from 'next-auth/react';
import OrganizationDetailsStep from './OrganizationDetailsStep';
import InviteTeamStep from './InviteTeamStep';
import FinishStep from './FinishStep';
import WelcomeVideoStep from './WelcomeVideoStep';
import OnboardingShell from './OnboardingShell';
import {
  finishButtonLabel,
  getOnboardingSteps,
  type OnboardingStatus,
} from './onboarding-steps';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { safeRandomUUID } from '@/utils/uuid';
import { OrganizationCreate } from '@/utils/api-client/organizations-client';
import { ProjectCreate } from '@/utils/api-client/interfaces/project';
import { UUID } from 'crypto';
import { UserUpdate } from '@/utils/api-client/interfaces/user';
import { useNotifications } from '@/components/common/NotificationContext';
import { writeActiveProjectId } from '@/utils/active-project';
import { useCreateProject } from '@/hooks/useEndpoints';
import { useCreateUser } from '@/hooks/useUsers';
import { parseQuotaError } from '@/utils/quota';
import {
  EMPTY_PROFILE_ANSWERS,
  toProfileUpdate,
  type ProfileAnswers,
} from '@/constants/user-profile';
import VisuallyHidden from '@/components/common/VisuallyHidden';
import { goToReturnTo, RETURN_TO_PARAM } from '@/utils/return-to';

interface FormData extends ProfileAnswers {
  firstName: string;
  lastName: string;
  organizationName: string;
  projectName: string;
  website: string;
  invites: { id: string; email: string }[];
}

interface OnboardingPageClientProps {
  userId: UUID;
  videoUrl?: string;
}

export default function OnboardingPageClient({
  userId,
  videoUrl,
}: OnboardingPageClientProps) {
  const notifications = useNotifications();
  const { update: updateSession } = useSession();
  const [activeStep, setActiveStep] = React.useState(0);
  const steps = getOnboardingSteps(Boolean(videoUrl));
  const [isSubmitting, setIsSubmitting] = React.useState(false);
  const [onboardingStatus, setOnboardingStatus] =
    React.useState<OnboardingStatus>('idle');
  const [formData, setFormData] = React.useState<FormData>({
    firstName: '',
    lastName: '',
    organizationName: '',
    projectName: '',
    website: '',
    ...EMPTY_PROFILE_ANSWERS,
    invites: [{ id: safeRandomUUID(), email: '' }],
  });

  const organizationsClient = new ApiClientFactory().getOrganizationsClient();
  const usersClient = new ApiClientFactory().getUsersClient();
  const createUser = useCreateUser();
  const createProject = useCreateProject();

  const completingRef = React.useRef(false);

  const handleNext = () => {
    setActiveStep(prev => Math.min(prev + 1, steps.length - 1));
  };

  const handleBack = () => {
    setActiveStep(prev => Math.max(prev - 1, 0));
  };

  const handleComplete = async () => {
    if (completingRef.current || isSubmitting) {
      return;
    }

    completingRef.current = true;

    try {
      setIsSubmitting(true);

      if (!userId) {
        throw new Error('Invalid user ID');
      }

      setOnboardingStatus('creating_organization');
      const organizationData: OrganizationCreate = {
        name: formData.organizationName,
        website: formData.website || undefined,
        owner_id: userId,
        user_id: userId,
        is_active: true,
        is_domain_verified: false,
      };

      let organization;
      try {
        organization =
          await organizationsClient.createOrganization(organizationData);
      } catch (orgError: unknown) {
        completingRef.current = false;
        setIsSubmitting(false);
        notifications.show(
          orgError instanceof Error
            ? orgError.message
            : 'Failed to create organization. Please try again.',
          { severity: 'error' }
        );
        return;
      }

      setOnboardingStatus('updating_user');
      const userUpdate: UserUpdate = {
        given_name: formData.firstName,
        family_name: formData.lastName,
        name: `${formData.firstName} ${formData.lastName}`,
        organization_id: organization.id as UUID,
      };

      let response;
      try {
        response = await usersClient.updateUser(userId, userUpdate);
      } catch (userError: unknown) {
        completingRef.current = false;
        setIsSubmitting(false);
        notifications.show(
          userError instanceof Error
            ? userError.message
            : 'Failed to update user. Please try again.',
          { severity: 'error' }
        );
        return;
      }

      if ('session_token' in response) {
        const activeSessionToken = response.session_token;
        // Onboarding attached the user to an org, so the backend minted a
        // fresh ACCESS token. Update only the access token in the session;
        // the refresh token is unchanged and must be preserved (a full
        // re-signIn would drop it). Awaiting the update also rewrites the
        // httpOnly session cookie, so the follow-up calls below — which go
        // through the /api/backend proxy like every client request — carry
        // the new org-scoped token.
        await updateSession({ session_token: activeSessionToken });

        const authenticatedFactory = new ApiClientFactory();
        const authenticatedUsersClient = authenticatedFactory.getUsersClient();
        const authenticatedOrganizationsClient =
          authenticatedFactory.getOrganizationsClient();

        try {
          const validEmails = formData.invites
            .filter(invite => invite.email.trim())
            .map(invite => invite.email.trim());

          if (validEmails.length > 0) {
            const invitationResults: Array<{
              email: string;
              success: boolean;
              error?: string;
            }> = [];

            // Send invitations sequentially so the backend quota gate
            // sees each new seat before checking the next one.
            for (let i = 0; i < validEmails.length; i++) {
              const email = validEmails[i];
              const userData = {
                email: email,
                organization_id: organization.id as UUID,
                is_active: true,
                send_invite: true,
              };

              try {
                await createUser(userData);
                invitationResults.push({ email, success: true });
              } catch (error: unknown) {
                if (parseQuotaError(error)) {
                  invitationResults.push({
                    email,
                    success: false,
                    error: 'Seat limit reached',
                  });
                  for (const remaining of validEmails.slice(i + 1)) {
                    invitationResults.push({
                      email: remaining,
                      success: false,
                      error: 'Seat limit reached',
                    });
                  }
                  break;
                }

                let errorMessage = 'Unknown error';
                if (error instanceof Error) {
                  errorMessage = error.message;
                } else if (
                  typeof error === 'object' &&
                  error !== null &&
                  'detail' in error
                ) {
                  errorMessage = String((error as { detail: unknown }).detail);
                } else if (typeof error === 'string') {
                  errorMessage = error;
                }

                invitationResults.push({
                  email,
                  success: false,
                  error: errorMessage,
                });
              }
            }

            const successCount = invitationResults.filter(
              r => r.success
            ).length;
            const failedCount = validEmails.length - successCount;

            if (successCount > 0 && failedCount === 0) {
              notifications.show(
                `Successfully invited ${successCount} team member${successCount === 1 ? '' : 's'}!`,
                { severity: 'success' }
              );
            } else if (successCount > 0 && failedCount > 0) {
              notifications.show(
                `Successfully invited ${successCount} team member${successCount === 1 ? '' : 's'}. ${failedCount} invitation${failedCount === 1 ? '' : 's'} could not be sent.`,
                { severity: 'warning' }
              );

              const failedInvitations = invitationResults.filter(
                result => !result.success
              );
              failedInvitations.forEach(failed => {
                notifications.show(
                  `Failed to invite ${failed.email}: ${failed.error}`,
                  { severity: 'error' }
                );
              });
            } else if (failedCount > 0) {
              notifications.show(
                `Failed to send all ${failedCount} invitation${failedCount === 1 ? '' : 's'}. Please try again.`,
                { severity: 'error' }
              );
            }
          }
        } catch (error: unknown) {
          const errorMessage =
            error instanceof Error
              ? error.message
              : 'Unknown error occurred while sending invitations';
          notifications.show(`Warning: ${errorMessage}`, {
            severity: 'warning',
          });
        }

        try {
          setOnboardingStatus('loading_initial_data');
          const initDataResponse =
            await authenticatedOrganizationsClient.loadInitialData(
              organization.id
            );

          if (initDataResponse.status !== 'success') {
            throw new Error('Failed to initialize organization data');
          }

          setOnboardingStatus('creating_project');
          const projectData: ProjectCreate = {
            name: formData.projectName.trim(),
            user_id: userId,
            owner_id: userId,
            organization_id: organization.id as UUID,
            is_active: true,
            icon: 'SmartToy',
          };

          const createdProject = await createProject(projectData);

          writeActiveProjectId(String(createdProject.id));
          await authenticatedUsersClient.updateUserSettings({
            default_project: {
              project_id: createdProject.id as UUID,
              name: createdProject.name,
            },
            onboarding: { profile: toProfileUpdate(formData) },
          });

          setOnboardingStatus('completed');
          notifications.show('Onboarding completed successfully!', {
            severity: 'success',
          });
          await new Promise(resolve => setTimeout(resolve, 1000));
          goToReturnTo(
            new URLSearchParams(window.location.search).get(RETURN_TO_PARAM)
          );
          return;
        } catch (initError: unknown) {
          completingRef.current = false;
          setIsSubmitting(false);
          setOnboardingStatus('idle');
          notifications.show(
            initError instanceof Error
              ? initError.message
              : 'Failed to set up organization. Please contact support.',
            { severity: 'error' }
          );
          return;
        }
      } else {
        throw new Error('Invalid response from user update');
      }
    } catch (error: unknown) {
      completingRef.current = false;
      setIsSubmitting(false);
      setOnboardingStatus('idle');
      notifications.show(
        error instanceof Error
          ? error.message
          : 'Failed to complete onboarding. Please try again.',
        { severity: 'error' }
      );
    }
  };

  const updateFormData = (data: Partial<FormData>) => {
    setFormData(prev => ({
      ...prev,
      ...data,
    }));
  };

  const renderStep = () => {
    switch (activeStep) {
      case 0:
        return (
          <OrganizationDetailsStep
            formData={formData}
            updateFormData={updateFormData}
            onNext={handleNext}
          />
        );
      case 1:
        return (
          <InviteTeamStep
            formData={formData}
            updateFormData={updateFormData}
            onNext={handleNext}
            onBack={handleBack}
          />
        );
      case 2:
        return (
          <FinishStep
            formData={formData}
            onBack={handleBack}
            {...(videoUrl
              ? { onNext: handleNext }
              : {
                  onNext: handleComplete,
                  finishLabel: finishButtonLabel(onboardingStatus),
                  isSubmitting,
                  disabled: onboardingStatus === 'completed',
                })}
          />
        );
      case 3:
        if (!videoUrl) return null;
        return (
          <WelcomeVideoStep
            onComplete={handleComplete}
            onBack={handleBack}
            isSubmitting={isSubmitting}
            onboardingStatus={onboardingStatus}
            videoUrl={videoUrl}
          />
        );
      default:
        return null;
    }
  };

  return (
    <OnboardingShell activeStep={activeStep} steps={steps}>
      {/* The steps have no visible page title (WCAG 1.3.1). */}
      <VisuallyHidden component="h1">Set up your organization</VisuallyHidden>
      {renderStep()}
    </OnboardingShell>
  );
}
