import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertCircle, Eye, EyeOff } from 'lucide-react';
import { Input } from '@/components/ui/input';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { TrialCountry, TrialEvaluationArea } from '@/lib/api/client';
import { ROLE_LABELS, USER_ROLES, UserRole } from '@/lib/auth/roles';
import { TRIAL_COPY } from '@/lib/trialConfig';
import { TrialFieldName, TrialFormValues } from '@/lib/trialEnquiry';

interface TrialEnquiryFieldsProps {
  values: TrialFormValues;
  fieldErrors: Partial<Record<TrialFieldName, string>>;
  fieldRefs: React.MutableRefObject<Record<TrialFieldName, HTMLElement | null>>;
  disabled?: boolean;
  onChange: <K extends keyof TrialFormValues>(field: K, value: TrialFormValues[K]) => void;
  onBlur: (field: TrialFieldName) => void;
}

export const TrialEnquiryFields: React.FC<TrialEnquiryFieldsProps> = ({
  values,
  fieldErrors,
  fieldRefs,
  disabled = false,
  onChange,
  onBlur,
}) => {
  const [showPassword, setShowPassword] = useState(false);

  const renderError = (name: TrialFieldName, errorId: string) => {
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
    <div className="space-y-4">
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
          value={values.website}
          onChange={(e) => onChange('website', e.target.value)}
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
          disabled={disabled}
          value={values.full_name}
          onChange={(e) => onChange('full_name', e.target.value)}
          onBlur={() => onBlur('full_name')}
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
          disabled={disabled}
          value={values.company_name}
          onChange={(e) => onChange('company_name', e.target.value)}
          onBlur={() => onBlur('company_name')}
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
          disabled={disabled}
          value={values.email}
          onChange={(e) => onChange('email', e.target.value)}
          onBlur={() => onBlur('email')}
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
          disabled={disabled}
          value={values.phone}
          onChange={(e) => onChange('phone', e.target.value)}
          onBlur={() => onBlur('phone')}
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
          disabled={disabled}
          value={values.designation}
          onChange={(e) => onChange('designation', e.target.value)}
          onBlur={() => onBlur('designation')}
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
          value={values.country}
          disabled={disabled}
          onValueChange={(value) => onChange('country', value as TrialCountry)}
        >
          <SelectTrigger
            ref={(el) => {
              fieldRefs.current.country = el;
            }}
            id="trial-country"
            onBlur={() => onBlur('country')}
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
          value={values.evaluation_area}
          disabled={disabled}
          onValueChange={(value) => onChange('evaluation_area', value as TrialEvaluationArea)}
        >
          <SelectTrigger
            ref={(el) => {
              fieldRefs.current.evaluation_area = el;
            }}
            id="trial-evaluation-area"
            onBlur={() => onBlur('evaluation_area')}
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

      <div className="space-y-1.5">
        <label htmlFor="trial-role" className="block text-sm font-medium text-text">
          Role <span className="text-status-noncompliant-text">*</span>
        </label>
        <Select
          value={values.role}
          disabled={disabled}
          onValueChange={(value) => onChange('role', value as UserRole)}
        >
          <SelectTrigger
            ref={(el) => {
              fieldRefs.current.role = el;
            }}
            id="trial-role"
            onBlur={() => onBlur('role')}
            aria-invalid={Boolean(fieldErrors.role)}
            aria-describedby={fieldErrors.role ? 'trial-role-error' : undefined}
            className="min-h-[44px] sm:min-h-[40px]"
          >
            <SelectValue placeholder="Select role" />
          </SelectTrigger>
          <SelectContent>
            {USER_ROLES.map((roleKey) => (
              <SelectItem key={roleKey} value={roleKey}>
                {ROLE_LABELS[roleKey]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {renderError('role', 'trial-role-error')}
      </div>

      <div className="space-y-1.5">
        <label htmlFor="trial-password" className="block text-sm font-medium text-text">
          Password
        </label>
        <div className="relative">
          <Input
            ref={(el) => {
              fieldRefs.current.password = el;
            }}
            id="trial-password"
            name="password"
            type={showPassword ? 'text' : 'password'}
            autoComplete="new-password"
            placeholder="At least 8 characters"
            disabled={disabled}
            value={values.password}
            onChange={(e) => onChange('password', e.target.value)}
            onBlur={() => onBlur('password')}
            aria-invalid={Boolean(fieldErrors.password)}
            aria-describedby={
              fieldErrors.password ? 'trial-password-error' : 'trial-password-hint'
            }
            className="min-h-[44px] sm:min-h-[40px] pr-10"
          />
          <button
            type="button"
            onClick={() => setShowPassword((prev) => !prev)}
            aria-label={showPassword ? 'Hide password' : 'Show password'}
            className="absolute right-2.5 top-1/2 -translate-y-1/2 text-muted hover:text-text focus:outline-none min-h-[32px] min-w-[32px] flex items-center justify-center"
          >
            {showPassword ? (
              <EyeOff className="w-4 h-4" />
            ) : (
              <Eye className="w-4 h-4" />
            )}
          </button>
        </div>
        <p id="trial-password-hint" className="text-xs text-muted">
          {TRIAL_COPY.passwordHint}
        </p>
        {renderError('password', 'trial-password-error')}
      </div>

      <div className="space-y-1 pt-1">
        <div className="flex items-start gap-2.5 min-h-[44px] sm:min-h-0 py-1">
          <Checkbox
            ref={(el) => {
              fieldRefs.current.consent = el;
            }}
            id="trial-consent"
            checked={values.consent}
            disabled={disabled}
            onChange={(e) => onChange('consent', e.target.checked)}
            onBlur={() => onBlur('consent')}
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
  );
};
