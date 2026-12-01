import React, { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { AlertCircle, CheckCircle2, Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { TrialEnquiryFields } from '@/components/TrialEnquiryFields';
import { SupportEmailText } from '@/components/SupportEmailText';
import {
  apiClient,
  ApiHttpError,
  ApiValidationError,
  TrialCountry,
  TrialEvaluationArea,
} from '@/lib/api/client';
import { useAuth } from '@/lib/auth/AuthContext';
import { UserRole } from '@/lib/auth/roles';
import { auth } from '@/lib/firebase';
import { TRIAL_COPY, TRIAL_STORAGE_KEYS } from '@/lib/trialConfig';
import {
  INITIAL_TRIAL_FORM_VALUES,
  TRIAL_FIELD_ORDER,
  TrialFieldName,
  TrialFormValues,
  validateTrialField,
  validateTrialForm,
} from '@/lib/trialEnquiry';

type TrialPageState = 'idle' | 'submitting' | 'setup_failed';

type TopError =
  | { kind: 'message'; message: string }
  | { kind: 'email_in_use' };

export const FreeTrialPage: React.FC = () => {
  const navigate = useNavigate();
  const {
    user,
    loading: authLoading,
    signUpWithEmail,
    signInWithGoogle,
    waitForProfileLoad,
    claimTrialLead,
    setProfile,
  } = useAuth();

  const [values, setValues] = useState<TrialFormValues>(INITIAL_TRIAL_FORM_VALUES);
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<TrialFieldName, string>>>({});
  const [topError, setTopError] = useState<TopError | null>(null);
  const [pageState, setPageState] = useState<TrialPageState>('idle');
  const [activeAction, setActiveAction] = useState<'email' | 'google' | 'retry' | null>(null);

  const profileDoneRef = useRef(false);
  const enquiryDoneRef = useRef(false);
  const claimDoneRef = useRef(false);
  const leadIdRef = useRef<string | null>(null);
  const initialAuthChecked = useRef(false);

  const fieldRefs = useRef<Record<TrialFieldName, HTMLElement | null>>({
    full_name: null,
    company_name: null,
    email: null,
    phone: null,
    designation: null,
    country: null,
    evaluation_area: null,
    role: null,
    password: null,
    consent: null,
  });

  useEffect(() => {
    if (authLoading) return;
    if (!initialAuthChecked.current) {
      initialAuthChecked.current = true;
      if (user) {
        navigate('/evaluations', { replace: true });
      }
    }
  }, [user, authLoading, navigate]);

  const focusFirstInvalid = (errors: Partial<Record<TrialFieldName, string>>) => {
    for (const key of TRIAL_FIELD_ORDER) {
      if (errors[key]) {
        const el = fieldRefs.current[key];
        if (el && typeof el.focus === 'function') {
          el.focus();
        }
        break;
      }
    }
  };

  const handleFieldChange = <K extends keyof TrialFormValues>(
    field: K,
    value: TrialFormValues[K]
  ) => {
    const nextValues = { ...values, [field]: value };
    setValues(nextValues);

    if (field === 'country' || field === 'evaluation_area' || field === 'role' || field === 'consent') {
      const errField: TrialFieldName = field;
      const err = validateTrialField(errField, nextValues, { requirePassword: false });
      setFieldErrors((prev) => {
        if (err) return { ...prev, [errField]: err };
        if (!prev[errField]) return prev;
        const next = { ...prev };
        delete next[errField];
        return next;
      });
    }
  };

  const handleFieldBlur = (field: TrialFieldName) => {
    const err = validateTrialField(field, values, {
      requirePassword: field === 'password' ? Boolean(values.password) : true,
    });
    setFieldErrors((prev) => {
      if (err) return { ...prev, [field]: err };
      if (!prev[field]) return prev;
      const next = { ...prev };
      delete next[field];
      return next;
    });
  };

  const runRemainingSetupSteps = async (): Promise<void> => {
    setPageState('submitting');
    setTopError(null);

    if (!profileDoneRef.current) {
      try {
        await waitForProfileLoad();
        const updated = await apiClient.updateMe({
          display_name: values.full_name.trim(),
          role: values.role as UserRole,
        });
        setProfile(updated);
        profileDoneRef.current = true;
      } catch {
        setTopError({ kind: 'message', message: TRIAL_COPY.setupFailedError });
        setPageState('setup_failed');
        setActiveAction(null);
        return;
      }
    }

    if (!enquiryDoneRef.current) {
      try {
        await waitForProfileLoad();
      } catch {
        setTopError({ kind: 'message', message: TRIAL_COPY.setupFailedError });
        setPageState('setup_failed');
        setActiveAction(null);
        return;
      }

      try {
        const res = await apiClient.createTrialEnquiry({
          full_name: values.full_name.trim(),
          company_name: values.company_name.trim(),
          email: values.email.trim().toLowerCase(),
          phone: values.phone.trim(),
          designation: values.designation.trim(),
          country: values.country as TrialCountry,
          evaluation_area: values.evaluation_area as TrialEvaluationArea,
          consent: true,
          website: values.website,
        });
        leadIdRef.current = res.lead_id;
        try {
          sessionStorage.setItem(TRIAL_STORAGE_KEYS.leadId, res.lead_id);
        } catch {
          // Ignore sessionStorage errors in restricted environments
        }
        enquiryDoneRef.current = true;
      } catch (err: unknown) {
        if (err instanceof ApiValidationError) {
          const mapped: Partial<Record<TrialFieldName, string>> = {};
          for (const key of TRIAL_FIELD_ORDER) {
            if (err.fieldErrors[key]) {
              mapped[key] = err.fieldErrors[key];
            }
          }
          if (Object.keys(mapped).length > 0) {
            setFieldErrors(mapped);
            focusFirstInvalid(mapped);
          } else {
            setTopError({ kind: 'message', message: err.message || TRIAL_COPY.genericError });
          }
        } else if (err instanceof ApiHttpError && err.status === 429) {
          setTopError({ kind: 'message', message: err.message });
        } else {
          setTopError({ kind: 'message', message: TRIAL_COPY.genericError });
        }
        setPageState('setup_failed');
        setActiveAction(null);
        return;
      }
    }

    if (!claimDoneRef.current) {
      const leadId = leadIdRef.current;
      if (!leadId) {
        setTopError({ kind: 'message', message: TRIAL_COPY.setupFailedError });
        setPageState('setup_failed');
        setActiveAction(null);
        return;
      }
      try {
        await waitForProfileLoad();
      } catch {
        setTopError({ kind: 'message', message: TRIAL_COPY.setupFailedError });
        setPageState('setup_failed');
        setActiveAction(null);
        return;
      }
      const claimResult = await claimTrialLead(leadId);
      if (!claimResult.ok) {
        setTopError({ kind: 'message', message: TRIAL_COPY.setupFailedError });
        setPageState('setup_failed');
        setActiveAction(null);
        return;
      }
      claimDoneRef.current = true;
    }

    navigate('/evaluations', { replace: true });
  };

  const handleStartFreeTrial = async (e: React.FormEvent) => {
    e.preventDefault();
    if (pageState === 'submitting') return;

    setTopError(null);
    const errors = validateTrialForm(values, { requirePassword: true });
    if (Object.keys(errors).length > 0) {
      setFieldErrors(errors);
      focusFirstInvalid(errors);
      return;
    }

    setFieldErrors({});
    setPageState('submitting');
    setActiveAction('email');

    const trimmedName = values.full_name.trim();
    const trimmedEmail = values.email.trim().toLowerCase();
    const selectedRole = values.role as UserRole;

    try {
      await signUpWithEmail(trimmedEmail, values.password, trimmedName, selectedRole);
      profileDoneRef.current = true;
    } catch (err: any) {
      if (auth.currentUser && auth.currentUser.email?.toLowerCase() === trimmedEmail) {
        profileDoneRef.current = false;
        setTopError({ kind: 'message', message: TRIAL_COPY.setupFailedError });
        setPageState('setup_failed');
        setActiveAction(null);
        return;
      }

      if (err?.code === 'auth/email-already-in-use' || err?.message?.includes('email-already-in-use')) {
        setTopError({ kind: 'email_in_use' });
      } else if (err?.code === 'auth/weak-password' || err?.message?.includes('weak-password')) {
        setTopError({ kind: 'message', message: 'Password must be at least 8 characters.' });
      } else if (err?.code === 'auth/invalid-email' || err?.message?.includes('invalid-email')) {
        setTopError({ kind: 'message', message: 'Please enter a valid work email address.' });
      } else {
        setTopError({
          kind: 'message',
          message: err?.message || 'Unable to create account. Please try again.',
        });
      }
      setPageState('idle');
      setActiveAction(null);
      return;
    }

    await runRemainingSetupSteps();
  };

  const handleGoogleContinue = async () => {
    if (pageState === 'submitting') return;

    setTopError(null);
    const errors = validateTrialForm(values, { requirePassword: false });
    if (Object.keys(errors).length > 0) {
      setFieldErrors(errors);
      focusFirstInvalid(errors);
      return;
    }

    setFieldErrors({});
    setPageState('submitting');
    setActiveAction('google');

    try {
      await signInWithGoogle();
    } catch {
      setTopError({ kind: 'message', message: TRIAL_COPY.googleCancelledError });
      setPageState('idle');
      setActiveAction(null);
      return;
    }

    await runRemainingSetupSteps();
  };

  const handleTryAgain = async () => {
    if (pageState === 'submitting') return;

    if (!enquiryDoneRef.current) {
      const errors = validateTrialForm(values, { requirePassword: false });
      if (Object.keys(errors).length > 0) {
        setFieldErrors(errors);
        focusFirstInvalid(errors);
        return;
      }
      setFieldErrors({});
    }

    setActiveAction('retry');
    await runRemainingSetupSteps();
  };

  const isSubmitting = pageState === 'submitting';

  return (
    <div className="min-h-screen bg-surface flex flex-col items-center justify-center p-4 py-10">
      <div className="w-[540px] max-w-full rounded-lg border border-border bg-background p-6 sm:p-8 space-y-6">
        <div className="flex flex-col items-center gap-3 text-center">
          <Link to="/" className="select-none">
            <img src="/logo.png" alt="VixenOne" className="h-10 w-auto max-w-full object-contain" />
          </Link>
          <h1 className="text-xl font-semibold text-text">{TRIAL_COPY.pageTitle}</h1>
        </div>

        <ul className="rounded-lg border border-border bg-surface p-3.5 space-y-1.5 text-xs text-text">
          {TRIAL_COPY.trialFacts.map((fact) => (
            <li key={fact} className="flex items-start gap-2">
              <CheckCircle2 className="w-3.5 h-3.5 text-status-compliant-text shrink-0 mt-0.5" />
              <span>
                <SupportEmailText text={fact} />
              </span>
            </li>
          ))}
        </ul>

        {topError && (
          <div
            role="alert"
            className="rounded-lg border border-status-noncompliant-text/30 bg-status-noncompliant-bg px-3.5 py-2.5 text-sm text-status-noncompliant-text flex items-start gap-2"
          >
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
            <span>
              {topError.kind === 'email_in_use' ? (
                <>
                  This email already has an account.{' '}
                  <Link to="/sign-in" className="text-navy font-medium underline">
                    Sign in
                  </Link>
                  .
                </>
              ) : (
                <SupportEmailText text={topError.message} />
              )}
            </span>
          </div>
        )}

        <form onSubmit={handleStartFreeTrial} noValidate className="space-y-5">
          <TrialEnquiryFields
            values={values}
            fieldErrors={fieldErrors}
            fieldRefs={fieldRefs}
            disabled={isSubmitting}
            onChange={handleFieldChange}
            onBlur={handleFieldBlur}
          />

          {pageState === 'setup_failed' ? (
            <div className="flex flex-col sm:flex-row gap-3 pt-1">
              <Button
                type="button"
                variant="primary"
                disabled={isSubmitting}
                onClick={handleTryAgain}
                className="flex-1 min-h-[44px] font-medium justify-center"
              >
                {isSubmitting && activeAction === 'retry' ? (
                  <>
                    <Loader2 className="w-4 h-4 mr-2 animate-spin" />
                    {TRIAL_COPY.submittingLabel}
                  </>
                ) : (
                  'Try again'
                )}
              </Button>
              <Button
                type="button"
                variant="secondary"
                disabled={isSubmitting}
                onClick={() => navigate('/evaluations', { replace: true })}
                className="flex-1 min-h-[44px] font-medium justify-center"
              >
                Continue to the app
              </Button>
            </div>
          ) : (
            <div className="space-y-3 pt-1">
              <Button
                type="submit"
                variant="primary"
                disabled={isSubmitting}
                className="w-full min-h-[44px] font-medium justify-center"
              >
                {isSubmitting && activeAction === 'email' ? (
                  <>
                    <Loader2 className="w-4 h-4 mr-2 animate-spin" />
                    {TRIAL_COPY.submittingLabel}
                  </>
                ) : (
                  TRIAL_COPY.submitLabel
                )}
              </Button>

              <div className="relative flex items-center justify-center">
                <div className="absolute inset-0 flex items-center">
                  <span className="w-full border-t border-border" />
                </div>
                <span className="relative bg-background px-3 text-xs text-muted">or</span>
              </div>

              <Button
                type="button"
                variant="secondary"
                disabled={isSubmitting}
                onClick={handleGoogleContinue}
                className="w-full min-h-[44px] font-normal justify-center gap-2.5 text-text"
              >
                {isSubmitting && activeAction === 'google' ? (
                  <Loader2 className="w-4 h-4 animate-spin text-muted" />
                ) : (
                  <svg className="w-4 h-4" viewBox="0 0 24 24">
                    <path
                      fill="var(--google-blue)"
                      d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z"
                    />
                    <path
                      fill="var(--google-green)"
                      d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z"
                    />
                    <path
                      fill="var(--google-yellow)"
                      d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.06H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.94l2.85-2.22.81-.63z"
                    />
                    <path
                      fill="var(--google-red)"
                      d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.06l3.66 2.84c.87-2.6 3.3-4.52 6.16-4.52z"
                    />
                  </svg>
                )}
                <span>{TRIAL_COPY.googleLabel}</span>
              </Button>
            </div>
          )}
        </form>

        <div className="text-center text-xs text-muted pt-1">
          Already have an account?{' '}
          <Link to="/sign-in" className="text-navy font-medium hover:underline">
            Sign in
          </Link>
        </div>
      </div>
    </div>
  );
};
