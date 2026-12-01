export const TRIAL_DAYS = 14;
export const TRIAL_EVALUATION_LIMIT = 5;
export const SUPPORT_EMAIL = 'hello@webitmore.com';

export const TRIAL_STORAGE_KEYS = {
  leadId: 'vixenone_trial_lead_id',
  fullName: 'vixenone_trial_full_name',
  email: 'vixenone_trial_email',
} as const;

export const TRIAL_COPY = {
  heroLine: `Try VixenOne free for ${TRIAL_DAYS} days.`,
  requestTrialCta: 'Request Free Trial',
  modalTitle: 'Request your free trial',
  trialFacts: [
    `${TRIAL_DAYS} days of product access`,
    `Up to ${TRIAL_EVALUATION_LIMIT} evaluations during the trial`,
    'Remote onboarding and guidance',
    `Email support: ${SUPPORT_EMAIL}`,
    'No obligation to purchase',
  ],
  consentPrefix: 'I agree that WebITmore may contact me about this trial request.',
  consentLinkText: 'Read the privacy notice',
  submitLabel: 'Request Free Trial',
  submittingLabel: 'Sending...',
  genericError: `We could not send your request. Try again, or email ${SUPPORT_EMAIL}.`,
  banner: {
    trialCounts: (daysLeft: number, used: number, limit: number) =>
      `Free trial: ${daysLeft} days left · ${used} of ${limit} evaluations used`,
    trialContinue: `To continue after the trial, email ${SUPPORT_EMAIL}.`,
    paidMonthly: (used: number, limit: number, resetsOn: string) =>
      `${used} of ${limit} evaluations used this month · resets on ${resetsOn}`,
    ended: `Your plan has ended. To continue, email ${SUPPORT_EMAIL}.`,
  },
  disabledReasons: {
    trialExpired: 'Free trial ended',
    limitReached: 'Evaluation limit reached',
    planEnded: 'Plan ended',
  },
} as const;
