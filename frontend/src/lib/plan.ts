import { ApiHttpError, UserPlan } from '@/lib/api/client';
import { TRIAL_COPY } from '@/lib/trialConfig';

const PLAN_ERROR_CODES = new Set([
  'trial_evaluation_limit',
  'trial_expired',
  'plan_evaluation_limit',
  'plan_ended',
]);

export function extractPlanError(err: unknown): { code: string; message: string } | null {
  if (!(err instanceof ApiHttpError)) {
    return null;
  }

  if (err.code && PLAN_ERROR_CODES.has(err.code)) {
    return { code: err.code, message: err.message };
  }

  if (err.detail && typeof err.detail === 'object' && !Array.isArray(err.detail)) {
    const detail = err.detail as Record<string, unknown>;
    if (typeof detail.code === 'string' && PLAN_ERROR_CODES.has(detail.code)) {
      const message =
        typeof detail.message === 'string' ? detail.message : err.message;
      return { code: detail.code, message };
    }
  }

  return null;
}

export function getNewEvaluationDisabledReason(plan?: UserPlan | null): string | null {
  if (!plan) return null;

  if (plan.plan === 'ended') {
    return TRIAL_COPY.disabledReasons.planEnded;
  }

  if (plan.plan === 'trial' && plan.days_left === 0) {
    return TRIAL_COPY.disabledReasons.trialExpired;
  }

  if (
    (plan.plan === 'trial' || plan.plan === 'paid') &&
    plan.evaluation_limit != null &&
    plan.evaluations_used >= plan.evaluation_limit
  ) {
    return TRIAL_COPY.disabledReasons.limitReached;
  }

  return null;
}

export function formatPlanResetDateIst(isoDate: string): string {
  const date = new Date(isoDate);
  if (Number.isNaN(date.getTime())) {
    return isoDate;
  }
  const parts = new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  }).formatToParts(date);
  const day = parts.find((p) => p.type === 'day')?.value ?? '';
  const month = parts.find((p) => p.type === 'month')?.value ?? '';
  const year = parts.find((p) => p.type === 'year')?.value ?? '';
  return `${day} ${month} ${year}`.trim();
}
