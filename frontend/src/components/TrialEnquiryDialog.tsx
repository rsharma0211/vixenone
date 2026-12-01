import React, { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { AlertCircle, CheckCircle2, Loader2 } from 'lucide-react';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import {
  apiClient,
  ApiHttpError,
  ApiValidationError,
  TrialCountry,
  TrialEvaluationArea,
} from '@/lib/api/client';
import { TRIAL_COPY, TRIAL_STORAGE_KEYS } from '@/lib/trialConfig';

interface TrialEnquiryDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

type FieldName =
  | 'full_name'
  | 'company_name'
  | 'email'
  | 'phone'
  | 'designation'
  | 'country'
  | 'evaluation_area'
  | 'consent';

const FIELD_ORDER: FieldName[] = [
  'full_name',
  'company_name',
  'email',
  'phone',
  'designation',
  'country',
  'evaluation_area',
  'consent',
];

const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const PHONE_REGEX = /^[0-9+\-() ]+$/;

export const TrialEnquiryDialog: React.FC<TrialEnquiryDialogProps> = ({
  open,
  onOpenChange,
}) => {
  const navigate = useNavigate();

  const [fullName, setFullName] = useState('');
  const [companyName, setCompanyName] = useState('');
  const [email, setEmail] = useState('');
  const [phone, setPhone] = useState('');
  const [designation, setDesignation] = useState('');
  const [country, setCountry] = useState<TrialCountry | ''>('');
  const [evaluationArea, setEvaluationArea] = useState<TrialEvaluationArea | ''>('');
  const [consent, setConsent] = useState(false);
  const [website, setWebsite] = useState('');

  const [fieldErrors, setFieldErrors] = useState<Partial<Record<FieldName, string>>>({});
  const [topError, setTopError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const submittingRef = useRef(false);

  const fieldRefs = useRef<Record<FieldName, HTMLElement | null>>({
    full_name: null,
    company_name: null,
    email: null,
    phone: null,
    designation: null,
    country: null,
    evaluation_area: null,
    consent: null,
  });

  useEffect(() => {
    if (!open) {
      setTopError(null);
    }
  }, [open]);

  const validateField = (name: FieldName, overrideValue?: unknown): string | undefined => {
    switch (name) {
      case 'full_name': {
        const val = (overrideValue !== undefined ? String(overrideValue) : fullName).trim();
        if (val.length < 2 || val.length > 100) {
          return 'Full name must be between 2 and 100 characters.';
        }
        return undefined;
      }
      case 'company_name': {
        const val = (overrideValue !== undefined ? String(overrideValue) : companyName).trim();
        if (val.length < 2 || val.length > 150) {
          return 'Company name must be between 2 and 150 characters.';
        }
        return undefined;
      }
      case 'email': {
        const val = (overrideValue !== undefined ? String(overrideValue) : email).trim().toLowerCase();
        if (!val || val.length > 254 || !EMAIL_REGEX.test(val)) {
          return 'Please enter a valid business email address.';
        }
        return undefined;
      }
      case 'phone': {
        const val = (overrideValue !== undefined ? String(overrideValue) : phone).trim();
        if (val.length < 7 || val.length > 20 || !PHONE_REGEX.test(val)) {
          return 'Phone number must be 7 to 20 characters using digits, spaces, +, -, (, or ).';
        }
        return undefined;
      }
      case 'designation': {
        const val = (overrideValue !== undefined ? String(overrideValue) : designation).trim();
        if (val.length < 2 || val.length > 100) {
          return 'Designation must be between 2 and 100 characters.';
        }
        return undefined;
      }
      case 'country': {
        const val = overrideValue !== undefined ? String(overrideValue) : country;
        if (!val) {
          return 'Please select your country.';
        }
        return undefined;
      }
      case 'evaluation_area': {
        const val = overrideValue !== undefined ? String(overrideValue) : evaluationArea;
        if (!val) {
          return 'Please select what you want to evaluate.';
        }
        return undefined;
      }
      case 'consent': {
        const val = overrideValue !== undefined ? Boolean(overrideValue) : consent;
        if (!val) {
          return 'Please accept the consent to continue.';
        }
        return undefined;
      }
    }
  };

  const handleBlur = (name: FieldName) => {
    const err = validateField(name);
    setFieldErrors((prev) => {
      if (err) return { ...prev, [name]: err };
      if (!prev[name]) return prev;
      const next = { ...prev };
      delete next[name];
      return next;
    });
  };

  const focusFirstInvalid = (errors: Partial<Record<FieldName, string>>) => {
    for (const key of FIELD_ORDER) {
      if (errors[key]) {
        const el = fieldRefs.current[key];
        if (el && typeof el.focus === 'function') {
          el.focus();
        }
        break;
      }
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submittingRef.current) return;

    setTopError(null);
    const errors: Partial<Record<FieldName, string>> = {};
    for (const key of FIELD_ORDER) {
      const err = validateField(key);
      if (err) errors[key] = err;
    }

    if (Object.keys(errors).length > 0) {
      setFieldErrors(errors);
      focusFirstInvalid(errors);
      return;
    }

    setFieldErrors({});
    submittingRef.current = true;
    setSubmitting(true);

    const trimmedFullName = fullName.trim();
    const trimmedEmail = email.trim().toLowerCase();

    try {
      const res = await apiClient.createTrialEnquiry({
        full_name: trimmedFullName,
        company_name: companyName.trim(),
        email: trimmedEmail,
        phone: phone.trim(),
        designation: designation.trim(),
        country: country as TrialCountry,
        evaluation_area: evaluationArea as TrialEvaluationArea,
        consent: true,
        website,
      });

      try {
        sessionStorage.setItem(TRIAL_STORAGE_KEYS.leadId, res.lead_id);
        sessionStorage.setItem(TRIAL_STORAGE_KEYS.fullName, trimmedFullName);
        sessionStorage.setItem(TRIAL_STORAGE_KEYS.email, trimmedEmail);
      } catch {
        // Ignore sessionStorage errors in restricted environments
      }

      onOpenChange(false);
      navigate(`/sign-up?lead_id=${encodeURIComponent(res.lead_id)}`);
    } catch (err: unknown) {
      if (err instanceof ApiValidationError) {
        const mapped: Partial<Record<FieldName, string>> = {};
        for (const key of FIELD_ORDER) {
          if (err.fieldErrors[key]) {
            mapped[key] = err.fieldErrors[key];
          }
        }
        if (Object.keys(mapped).length > 0) {
          setFieldErrors(mapped);
          focusFirstInvalid(mapped);
        } else {
          setTopError(err.message || TRIAL_COPY.genericError);
        }
      } else if (err instanceof ApiHttpError && err.status === 429) {
        setTopError(err.message);
      } else {
        setTopError(TRIAL_COPY.genericError);
      }
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  };

  const renderError = (name: FieldName, errorId: string) => {
    const message = fieldErrors[name];
    if (!message) return null;
    return (
      <p
        id={errorId}
        className="flex items-center gap-1.5 text-xs text-status-noncompliant-text mt-1"
      >
        <AlertCircle className="w-3.5 h-3.5 shrink-0" />
        <span>{message}</span>
      </p>
    );
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        aria-describedby={undefined}
        className="max-sm:inset-0 max-sm:left-0 max-sm:top-0 max-sm:translate-x-0 max-sm:translate-y-0 max-sm:h-[100dvh] max-sm:max-h-[100dvh] max-sm:w-screen max-sm:max-w-none max-sm:rounded-none max-sm:p-0 flex flex-col gap-0 sm:max-h-[90vh] sm:max-w-[540px] sm:p-0"
      >
        <DialogHeader className="px-6 pt-6 pb-4 border-b border-border shrink-0 text-left">
          <DialogTitle>{TRIAL_COPY.modalTitle}</DialogTitle>
        </DialogHeader>

        <form onSubmit={handleSubmit} noValidate className="flex flex-col flex-1 min-h-0">
          <div className="flex-1 overflow-y-auto px-6 py-4 space-y-4">
            <ul className="rounded-lg border border-border bg-surface p-3.5 space-y-1.5 text-xs text-text">
              {TRIAL_COPY.trialFacts.map((fact) => (
                <li key={fact} className="flex items-start gap-2">
                  <CheckCircle2 className="w-3.5 h-3.5 text-status-compliant-text shrink-0 mt-0.5" />
                  <span>{fact}</span>
                </li>
              ))}
            </ul>

            {topError && (
              <div
                role="alert"
                className="rounded-lg border border-status-noncompliant-text/30 bg-status-noncompliant-bg px-3.5 py-2.5 text-sm text-status-noncompliant-text flex items-start gap-2"
              >
                <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                <span>{topError}</span>
              </div>
            )}

            {/* Honeypot field */}
            <div
              aria-hidden="true"
              className="fixed -left-[9999px] top-0 w-px h-px overflow-hidden"
            >
              <label htmlFor="trial-website">Website</label>
              <input
                id="trial-website"
                name="website"
                type="text"
                tabIndex={-1}
                autoComplete="off"
                value={website}
                onChange={(e) => setWebsite(e.target.value)}
              />
            </div>

            <div className="space-y-1.5">
              <label htmlFor="trial-full-name" className="block text-sm font-medium text-text">
                Full name <span className="text-status-noncompliant-text">*</span>
              </label>
              <Input
                ref={(el) => {
                  fieldRefs.current.full_name = el;
                }}
                id="trial-full-name"
                name="full_name"
                type="text"
                autoComplete="name"
                placeholder="e.g. Priya Sharma"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                onBlur={() => handleBlur('full_name')}
                aria-invalid={Boolean(fieldErrors.full_name)}
                aria-describedby={fieldErrors.full_name ? 'trial-full-name-error' : undefined}
                className="min-h-[44px] sm:min-h-[40px]"
              />
              {renderError('full_name', 'trial-full-name-error')}
            </div>

            <div className="space-y-1.5">
              <label htmlFor="trial-company-name" className="block text-sm font-medium text-text">
                Company name <span className="text-status-noncompliant-text">*</span>
              </label>
              <Input
                ref={(el) => {
                  fieldRefs.current.company_name = el;
                }}
                id="trial-company-name"
                name="company_name"
                type="text"
                autoComplete="organization"
                placeholder="e.g. Northbridge Properties Pvt Ltd"
                value={companyName}
                onChange={(e) => setCompanyName(e.target.value)}
                onBlur={() => handleBlur('company_name')}
                aria-invalid={Boolean(fieldErrors.company_name)}
                aria-describedby={fieldErrors.company_name ? 'trial-company-name-error' : undefined}
                className="min-h-[44px] sm:min-h-[40px]"
              />
              {renderError('company_name', 'trial-company-name-error')}
            </div>

            <div className="space-y-1.5">
              <label htmlFor="trial-email" className="block text-sm font-medium text-text">
                Business email <span className="text-status-noncompliant-text">*</span>
              </label>
              <Input
                ref={(el) => {
                  fieldRefs.current.email = el;
                }}
                id="trial-email"
                name="email"
                type="email"
                autoComplete="email"
                placeholder="e.g. priya@company.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                onBlur={() => handleBlur('email')}
                aria-invalid={Boolean(fieldErrors.email)}
                aria-describedby={fieldErrors.email ? 'trial-email-error' : undefined}
                className="min-h-[44px] sm:min-h-[40px]"
              />
              {renderError('email', 'trial-email-error')}
            </div>

            <div className="space-y-1.5">
              <label htmlFor="trial-phone" className="block text-sm font-medium text-text">
                Phone / WhatsApp number <span className="text-status-noncompliant-text">*</span>
              </label>
              <Input
                ref={(el) => {
                  fieldRefs.current.phone = el;
                }}
                id="trial-phone"
                name="phone"
                type="tel"
                autoComplete="tel"
                placeholder="e.g. +91 98765 43210"
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
                onBlur={() => handleBlur('phone')}
                aria-invalid={Boolean(fieldErrors.phone)}
                aria-describedby={fieldErrors.phone ? 'trial-phone-error' : undefined}
                className="min-h-[44px] sm:min-h-[40px]"
              />
              {renderError('phone', 'trial-phone-error')}
            </div>

            <div className="space-y-1.5">
              <label htmlFor="trial-designation" className="block text-sm font-medium text-text">
                Designation <span className="text-status-noncompliant-text">*</span>
              </label>
              <Input
                ref={(el) => {
                  fieldRefs.current.designation = el;
                }}
                id="trial-designation"
                name="designation"
                type="text"
                autoComplete="organization-title"
                placeholder="e.g. Facilities Manager"
                value={designation}
                onChange={(e) => setDesignation(e.target.value)}
                onBlur={() => handleBlur('designation')}
                aria-invalid={Boolean(fieldErrors.designation)}
                aria-describedby={fieldErrors.designation ? 'trial-designation-error' : undefined}
                className="min-h-[44px] sm:min-h-[40px]"
              />
              {renderError('designation', 'trial-designation-error')}
            </div>

            <div className="space-y-1.5">
              <label htmlFor="trial-country" className="block text-sm font-medium text-text">
                Country <span className="text-status-noncompliant-text">*</span>
              </label>
              <Select
                value={country}
                onValueChange={(value) => {
                  setCountry(value as TrialCountry);
                  const err = validateField('country', value);
                  setFieldErrors((prev) => {
                    if (err) return { ...prev, country: err };
                    const next = { ...prev };
                    delete next.country;
                    return next;
                  });
                }}
              >
                <SelectTrigger
                  ref={(el) => {
                    fieldRefs.current.country = el;
                  }}
                  id="trial-country"
                  onBlur={() => handleBlur('country')}
                  aria-invalid={Boolean(fieldErrors.country)}
                  aria-describedby={fieldErrors.country ? 'trial-country-error' : undefined}
                  className="min-h-[44px] sm:min-h-[40px]"
                >
                  <SelectValue placeholder="Select country" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="india">India</SelectItem>
                  <SelectItem value="uae">UAE</SelectItem>
                  <SelectItem value="other">Other</SelectItem>
                </SelectContent>
              </Select>
              {renderError('country', 'trial-country-error')}
            </div>

            <div className="space-y-1.5">
              <label htmlFor="trial-evaluation-area" className="block text-sm font-medium text-text">
                What do you want to evaluate? <span className="text-status-noncompliant-text">*</span>
              </label>
              <Select
                value={evaluationArea}
                onValueChange={(value) => {
                  setEvaluationArea(value as TrialEvaluationArea);
                  const err = validateField('evaluation_area', value);
                  setFieldErrors((prev) => {
                    if (err) return { ...prev, evaluation_area: err };
                    const next = { ...prev };
                    delete next.evaluation_area;
                    return next;
                  });
                }}
              >
                <SelectTrigger
                  ref={(el) => {
                    fieldRefs.current.evaluation_area = el;
                  }}
                  id="trial-evaluation-area"
                  onBlur={() => handleBlur('evaluation_area')}
                  aria-invalid={Boolean(fieldErrors.evaluation_area)}
                  aria-describedby={
                    fieldErrors.evaluation_area ? 'trial-evaluation-area-error' : undefined
                  }
                  className="min-h-[44px] sm:min-h-[40px]"
                >
                  <SelectValue placeholder="Select area" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="housekeeping">Housekeeping</SelectItem>
                  <SelectItem value="maintenance">Maintenance</SelectItem>
                  <SelectItem value="security">Security</SelectItem>
                  <SelectItem value="other_procurement">Other procurement</SelectItem>
                </SelectContent>
              </Select>
              {renderError('evaluation_area', 'trial-evaluation-area-error')}
            </div>

            <div className="space-y-1 pt-1">
              <div className="flex items-start gap-2.5 min-h-[44px] sm:min-h-0 py-1">
                <Checkbox
                  ref={(el) => {
                    fieldRefs.current.consent = el;
                  }}
                  id="trial-consent"
                  checked={consent}
                  onChange={(e) => {
                    const checked = e.target.checked;
                    setConsent(checked);
                    const err = validateField('consent', checked);
                    setFieldErrors((prev) => {
                      if (err) return { ...prev, consent: err };
                      const next = { ...prev };
                      delete next.consent;
                      return next;
                    });
                  }}
                  onBlur={() => handleBlur('consent')}
                  aria-invalid={Boolean(fieldErrors.consent)}
                  aria-describedby={fieldErrors.consent ? 'trial-consent-error' : undefined}
                  className="mt-1"
                />
                <label htmlFor="trial-consent" className="text-xs text-text leading-relaxed cursor-pointer">
                  {TRIAL_COPY.consentPrefix}{' '}
                  <Link
                    to="/privacy"
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-navy underline hover:text-navy/80"
                  >
                    {TRIAL_COPY.consentLinkText}
                  </Link>
                  . <span className="text-status-noncompliant-text">*</span>
                </label>
              </div>
              {renderError('consent', 'trial-consent-error')}
            </div>
          </div>

          <div className="shrink-0 border-t border-border bg-background px-6 py-4 flex items-center justify-end gap-3">
            <Button
              type="button"
              variant="secondary"
              onClick={() => onOpenChange(false)}
              className="min-h-[44px] sm:min-h-[36px]"
            >
              Cancel
            </Button>
            <Button
              type="submit"
              variant="primary"
              disabled={submitting}
              className="min-h-[44px] sm:min-h-[36px]"
            >
              {submitting ? (
                <>
                  <Loader2 className="w-4 h-4 mr-2 animate-spin" />
                  {TRIAL_COPY.submittingLabel}
                </>
              ) : (
                TRIAL_COPY.submitLabel
              )}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
};
