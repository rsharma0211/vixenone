import React from 'react';
import { useAuth } from '@/lib/auth/AuthContext';
import { formatPlanResetDateIst } from '@/lib/plan';
import { TRIAL_COPY } from '@/lib/trialConfig';
import { SupportEmailText } from '@/components/SupportEmailText';

export const PlanBanner: React.FC = () => {
  const { profile } = useAuth();
  const plan = profile?.plan;

  if (!plan || plan.plan === 'internal') {
    return null;
  }

  if (plan.plan === 'paid' && plan.evaluation_limit == null) {
    return null;
  }

  let primaryText: string | null = null;
  let secondaryText: string | null = null;

  if (plan.plan === 'trial') {
    const daysLeft = plan.days_left ?? 0;
    const limit = plan.evaluation_limit ?? 0;
    primaryText = TRIAL_COPY.banner.trialCounts(
      daysLeft,
      plan.evaluations_used,
      limit
    );
    secondaryText = TRIAL_COPY.banner.trialContinue;
  } else if (plan.plan === 'paid' && plan.evaluation_limit != null) {
    const resetsOn = plan.limit_resets_at
      ? formatPlanResetDateIst(plan.limit_resets_at)
      : '';
    primaryText = TRIAL_COPY.banner.paidMonthly(
      plan.evaluations_used,
      plan.evaluation_limit,
      resetsOn
    );
  } else if (plan.plan === 'ended') {
    primaryText = TRIAL_COPY.banner.ended;
  }

  if (!primaryText) {
    return null;
  }

  return (
    <div
      role="status"
      className="mb-6 rounded-lg border border-border bg-surface px-4 py-2.5 text-sm text-text flex flex-wrap items-center justify-between gap-2 print:hidden"
    >
      <span className="font-medium">
        <SupportEmailText text={primaryText} />
      </span>
      {secondaryText && (
        <span className="text-muted">
          <SupportEmailText text={secondaryText} />
        </span>
      )}
    </div>
  );
};
