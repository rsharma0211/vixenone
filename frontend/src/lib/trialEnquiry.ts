import { TrialCountry, TrialEvaluationArea } from '@/lib/api/client';
import { USER_ROLES, UserRole } from '@/lib/auth/roles';

export type TrialFieldName =
  | 'full_name'
  | 'company_name'
  | 'email'
  | 'phone'
  | 'designation'
  | 'country'
  | 'evaluation_area'
  | 'role'
  | 'password'
  | 'consent';

export interface TrialFormValues {
  full_name: string;
  company_name: string;
  email: string;
  phone: string;
  designation: string;
  country: TrialCountry | '';
  evaluation_area: TrialEvaluationArea | '';
  role: UserRole | '';
  password: string;
  consent: boolean;
  website: string;
}

export const INITIAL_TRIAL_FORM_VALUES: TrialFormValues = {
  full_name: '',
  company_name: '',
  email: '',
  phone: '',
  designation: '',
  country: '',
  evaluation_area: '',
  role: '',
  password: '',
  consent: false,
  website: '',
};

export const TRIAL_FIELD_ORDER: TrialFieldName[] = [
  'full_name',
  'company_name',
  'email',
  'phone',
  'designation',
  'country',
  'evaluation_area',
  'role',
  'password',
  'consent',
];

const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const PHONE_REGEX = /^[0-9+\-() ]+$/;

export interface TrialValidationOptions {
  requirePassword?: boolean;
}

export function validateTrialField(
  name: TrialFieldName,
  values: TrialFormValues,
  options: TrialValidationOptions = {}
): string | undefined {
  const { requirePassword = true } = options;

  switch (name) {
    case 'full_name': {
      const val = values.full_name.trim();
      if (val.length < 2 || val.length > 100) {
        return 'Full name must be between 2 and 100 characters.';
      }
      return undefined;
    }
    case 'company_name': {
      const val = values.company_name.trim();
      if (val.length < 2 || val.length > 150) {
        return 'Company name must be between 2 and 150 characters.';
      }
      return undefined;
    }
    case 'email': {
      const val = values.email.trim().toLowerCase();
      if (!val || val.length > 254 || !EMAIL_REGEX.test(val)) {
        return 'Please enter a valid business email address.';
      }
      return undefined;
    }
    case 'phone': {
      const val = values.phone.trim();
      if (val.length < 7 || val.length > 20 || !PHONE_REGEX.test(val)) {
        return 'Phone number must be 7 to 20 characters using digits, spaces, +, -, (, or ).';
      }
      return undefined;
    }
    case 'designation': {
      const val = values.designation.trim();
      if (val.length < 2 || val.length > 100) {
        return 'Designation must be between 2 and 100 characters.';
      }
      return undefined;
    }
    case 'country': {
      if (!values.country) {
        return 'Please select your country.';
      }
      return undefined;
    }
    case 'evaluation_area': {
      if (!values.evaluation_area) {
        return 'Please select what you want to evaluate.';
      }
      return undefined;
    }
    case 'role': {
      if (!values.role || !USER_ROLES.includes(values.role as UserRole)) {
        return 'Please select your role.';
      }
      return undefined;
    }
    case 'password': {
      if (!requirePassword) {
        return undefined;
      }
      if (!values.password || values.password.length < 8) {
        return 'Password must be at least 8 characters.';
      }
      return undefined;
    }
    case 'consent': {
      if (!values.consent) {
        return 'Please accept the consent to continue.';
      }
      return undefined;
    }
  }
}

export function validateTrialForm(
  values: TrialFormValues,
  options: TrialValidationOptions = {}
): Partial<Record<TrialFieldName, string>> {
  const errors: Partial<Record<TrialFieldName, string>> = {};
  for (const key of TRIAL_FIELD_ORDER) {
    const err = validateTrialField(key, values, options);
    if (err) {
      errors[key] = err;
    }
  }
  return errors;
}
