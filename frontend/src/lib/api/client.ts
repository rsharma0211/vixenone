import { auth } from '@/lib/firebase';
import { UserRole } from '@/lib/auth/roles';
import type {
  EvaluationCriterionResponse,
  EvaluationCriterionUpdateItem,
  EvaluationsListResponse,
  EvaluationDetailResponse,
  EvaluationCreate,
  EvaluationUpdate,
  DocumentResponse,
  RequirementItem,
  ExtractRequirementsRequest,
  AnalysisJobResponse,
  EvaluationResultsResponse,
  ChatTurnRequest,
  ChatTurnResponse,
  AdminAccountsResponse,
  AdminLeadsResponse,
  AdminPlanChangeRequest,
  AdminPlanChangeResponse,
  Schemas,
} from '@/lib/types';

type VendorCreate = Schemas['VendorCreate'];
type VendorUpdate = Schemas['VendorUpdate'];
type VendorResponse = Schemas['VendorResponse'];

export type CompanyResponse = Schemas['CompanyResponse'];
export type CompanyUpdate = Schemas['CompanyUpdate'];
export type LocationResponse = Schemas['LocationResponse'];
export type LocationCreate = Schemas['LocationCreate'];
export type LocationUpdate = Schemas['LocationUpdate'];
export type EvaluationLocationResponse = Schemas['EvaluationLocationResponse'];

const BASE_URL = (
  import.meta.env.PROD ? '' : (import.meta.env.VITE_API_BASE_URL || '')
).replace(/\/$/, '');

export type PlanType = 'trial' | 'paid' | 'internal' | 'ended';

export interface UserPlan {
  plan: PlanType;
  trial_ends_at?: string | null;
  days_left?: number | null;
  evaluations_used: number;
  evaluation_limit?: number | null;
  limit_resets_at?: string | null;
}

export interface UserProfile {
  id?: string;
  uid?: string;
  email: string;
  display_name: string;
  role?: UserRole;
  is_admin?: boolean;
  plan?: UserPlan;
}

export type TrialCountry = 'india' | 'uae' | 'other';
export type TrialEvaluationArea =
  | 'housekeeping'
  | 'maintenance'
  | 'security'
  | 'other_procurement';

export interface TrialEnquiryPayload {
  full_name: string;
  company_name: string;
  email: string;
  phone: string;
  designation: string;
  country: TrialCountry;
  evaluation_area: TrialEvaluationArea;
  consent: boolean;
  website: string;
}

export interface TrialEnquiryResponse {
  lead_id: string;
  reference: string;
}

export interface UserProfileUpdatePayload {
  display_name?: string;
  role?: UserRole;
}

export class ApiHttpError extends Error {
  public status: number;
  public code?: string;
  public detail?: unknown;

  constructor(
    message: string,
    status: number,
    code?: string,
    detail?: unknown
  ) {
    super(message);
    this.name = 'ApiHttpError';
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

export class ApiValidationError extends ApiHttpError {
  public fieldErrors: Record<string, string>;
  public generalErrors: string[];

  constructor(
    message: string,
    fieldErrors: Record<string, string> = {},
    generalErrors: string[] = []
  ) {
    super(message, 422);
    this.name = 'ApiValidationError';
    this.fieldErrors = fieldErrors;
    this.generalErrors = generalErrors;
  }
}

export function extractValidationErrors(data: unknown): {
  fieldErrors: Record<string, string>;
  generalErrors: string[];
} {
  const fieldErrors: Record<string, string> = {};
  const generalErrors: string[] = [];

  if (!data || typeof data !== 'object') {
    return { fieldErrors, generalErrors };
  }

  const payload = data as Record<string, unknown>;
  const detail = payload.detail !== undefined ? payload.detail : data;

  if (typeof detail === 'string') {
    generalErrors.push(detail);
    const lower = detail.toLowerCase();
    if (lower.includes('weight')) fieldErrors['weight'] = detail;
    if (lower.includes('name')) fieldErrors['name'] = detail;
    if (lower.includes('city')) fieldErrors['city'] = detail;
    if (lower.includes('location')) fieldErrors['location_id'] = detail;
    if (lower.includes('guidance')) fieldErrors['guidance'] = detail;
    if (lower.includes('vendor')) fieldErrors['vendor_names'] = detail;
    if (lower.includes('title')) fieldErrors['title'] = detail;
    if (lower.includes('category')) fieldErrors['category'] = detail;
    if (lower.includes('code')) fieldErrors['code'] = detail;
    if (lower.includes('text')) fieldErrors['text'] = detail;
  } else if (Array.isArray(detail)) {
    for (const item of detail) {
      if (typeof item === 'string') {
        generalErrors.push(item);
      } else if (item && typeof item === 'object') {
        const itemObj = item as Record<string, unknown>;
        const msg = String(itemObj.msg || itemObj.message || JSON.stringify(item));
        if (Array.isArray(itemObj.loc) && itemObj.loc.length > 0) {
          const locParts = itemObj.loc.filter((p) => p !== 'body');
          const fieldPath = locParts.join('.');
          if (fieldPath) {
            fieldErrors[fieldPath] = msg;
          }
          const lastPart = locParts[locParts.length - 1];
          if (lastPart && typeof lastPart === 'string') {
            if (!fieldErrors[lastPart]) {
              fieldErrors[lastPart] = msg;
            }
          }
        } else {
          generalErrors.push(msg);
        }
      }
    }
  }

  return { fieldErrors, generalErrors };
}

class ApiClient {
  private async getAuthHeader(): Promise<HeadersInit> {
    const user = auth.currentUser;
    if (user) {
      const token = await user.getIdToken();
      return {
        Authorization: `Bearer ${token}`,
      };
    }
    return {};
  }

  private async handleResponse<T>(response: Response): Promise<T> {
    if (response.status === 204) {
      return undefined as unknown as T;
    }

    if (!response.ok) {
      let errorBody: unknown = null;
      try {
        errorBody = await response.json();
      } catch {
        // Not JSON
      }

      if (response.status === 422) {
        const { fieldErrors, generalErrors } = extractValidationErrors(errorBody);
        const firstMsg =
          generalErrors[0] ||
          Object.values(fieldErrors)[0] ||
          'Validation failed (422)';
        throw new ApiValidationError(firstMsg, fieldErrors, generalErrors);
      }

      const errorObj = errorBody as { detail?: unknown } | null;
      const rawDetail = errorObj?.detail;
      let detailCode: string | undefined;
      let detailMsg: string;
      if (rawDetail && typeof rawDetail === 'object' && !Array.isArray(rawDetail)) {
        const obj = rawDetail as Record<string, unknown>;
        detailCode = typeof obj.code === 'string' ? obj.code : undefined;
        detailMsg =
          typeof obj.message === 'string'
            ? obj.message
            : JSON.stringify(rawDetail);
      } else if (typeof rawDetail === 'string') {
        detailMsg = rawDetail;
      } else {
        detailMsg = `${response.status} ${response.statusText}`;
      }
      throw new ApiHttpError(detailMsg, response.status, detailCode, rawDetail);
    }

    return response.json();
  }

  // --- Profile ---
  async getMe(): Promise<UserProfile> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/me`, {
      method: 'GET',
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
    });
    return this.handleResponse<UserProfile>(response);
  }

  async updateMe(data: UserProfileUpdatePayload): Promise<UserProfile> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/me`, {
      method: 'PUT',
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
      body: JSON.stringify(data),
    });
    return this.handleResponse<UserProfile>(response);
  }

  // --- Company & Locations ---
  async getCompany(): Promise<CompanyResponse> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/company`, {
      method: 'GET',
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
    });
    return this.handleResponse<CompanyResponse>(response);
  }

  async updateCompany(payload: CompanyUpdate): Promise<CompanyResponse> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/company`, {
      method: 'PATCH',
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
      body: JSON.stringify(payload),
    });
    return this.handleResponse<CompanyResponse>(response);
  }

  async addLocation(payload: LocationCreate): Promise<LocationResponse> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/company/locations`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
      body: JSON.stringify(payload),
    });
    return this.handleResponse<LocationResponse>(response);
  }

  async updateLocation(id: string, payload: LocationUpdate): Promise<LocationResponse> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/company/locations/${id}`, {
      method: 'PATCH',
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
      body: JSON.stringify(payload),
    });
    return this.handleResponse<LocationResponse>(response);
  }

  async deleteLocation(id: string): Promise<void> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/company/locations/${id}`, {
      method: 'DELETE',
      headers,
    });
    return this.handleResponse<void>(response);
  }

  // --- Criteria ---
  async getCriteria(): Promise<EvaluationCriterionResponse[]> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/criteria`, {
      method: 'GET',
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
    });
    return this.handleResponse<EvaluationCriterionResponse[]>(response);
  }

  async updateCriteria(
    payload: EvaluationCriterionUpdateItem[]
  ): Promise<EvaluationCriterionResponse[]> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/criteria`, {
      method: 'PUT',
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
      body: JSON.stringify(payload),
    });
    return this.handleResponse<EvaluationCriterionResponse[]>(response);
  }

  // --- Evaluations ---
  async listEvaluations(): Promise<EvaluationsListResponse> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/evaluations`, {
      method: 'GET',
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
    });
    return this.handleResponse<EvaluationsListResponse>(response);
  }

  async createEvaluation(payload: EvaluationCreate): Promise<EvaluationDetailResponse> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/evaluations`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
      body: JSON.stringify(payload),
    });
    return this.handleResponse<EvaluationDetailResponse>(response);
  }

  async getEvaluation(id: string): Promise<EvaluationDetailResponse> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/evaluations/${id}`, {
      method: 'GET',
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
    });
    return this.handleResponse<EvaluationDetailResponse>(response);
  }

  async updateEvaluation(
    id: string,
    payload: EvaluationUpdate
  ): Promise<EvaluationDetailResponse> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/evaluations/${id}`, {
      method: 'PATCH',
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
      body: JSON.stringify(payload),
    });
    return this.handleResponse<EvaluationDetailResponse>(response);
  }

  async deleteEvaluation(id: string): Promise<void> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/evaluations/${id}`, {
      method: 'DELETE',
      headers,
    });
    return this.handleResponse<void>(response);
  }

  // --- Vendors ---
  async addVendor(evaluationId: string, payload: VendorCreate): Promise<VendorResponse> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/evaluations/${evaluationId}/vendors`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
      body: JSON.stringify(payload),
    });
    return this.handleResponse<VendorResponse>(response);
  }

  async renameVendor(
    evaluationId: string,
    vendorId: string,
    payload: VendorUpdate
  ): Promise<VendorResponse> {
    const headers = await this.getAuthHeader();
    const response = await fetch(
      `${BASE_URL}/api/evaluations/${evaluationId}/vendors/${vendorId}`,
      {
        method: 'PATCH',
        headers: {
          'Content-Type': 'application/json',
          ...headers,
        },
        body: JSON.stringify(payload),
      }
    );
    return this.handleResponse<VendorResponse>(response);
  }

  async deleteVendor(evaluationId: string, vendorId: string): Promise<void> {
    const headers = await this.getAuthHeader();
    const response = await fetch(
      `${BASE_URL}/api/evaluations/${evaluationId}/vendors/${vendorId}`,
      {
        method: 'DELETE',
        headers,
      }
    );
    return this.handleResponse<void>(response);
  }

  // --- Documents ---
  async uploadDocument(
    evaluationId: string,
    file: File,
    kind: 'requirements' | 'proposal' | string,
    vendorId?: string | null
  ): Promise<DocumentResponse> {
    const headers = await this.getAuthHeader();
    const formData = new FormData();
    formData.append('file', file);
    formData.append('kind', kind);
    if (vendorId) {
      formData.append('vendor_id', vendorId);
    }

    const response = await fetch(`${BASE_URL}/api/evaluations/${evaluationId}/documents`, {
      method: 'POST',
      headers: {
        ...headers,
      },
      body: formData,
    });
    return this.handleResponse<DocumentResponse>(response);
  }

  async deleteDocument(evaluationId: string, docId: string): Promise<void> {
    const headers = await this.getAuthHeader();
    const response = await fetch(
      `${BASE_URL}/api/evaluations/${evaluationId}/documents/${docId}`,
      {
        method: 'DELETE',
        headers,
      }
    );
    return this.handleResponse<void>(response);
  }

  // --- Requirements ---
  async getRequirements(evaluationId: string): Promise<RequirementItem[]> {
    const headers = await this.getAuthHeader();
    const response = await fetch(
      `${BASE_URL}/api/evaluations/${evaluationId}/requirements`,
      {
        method: 'GET',
        headers: {
          'Content-Type': 'application/json',
          ...headers,
        },
      }
    );
    return this.handleResponse<RequirementItem[]>(response);
  }

  async replaceRequirements(
    evaluationId: string,
    payload: RequirementItem[]
  ): Promise<RequirementItem[]> {
    const headers = await this.getAuthHeader();
    const response = await fetch(
      `${BASE_URL}/api/evaluations/${evaluationId}/requirements`,
      {
        method: 'PUT',
        headers: {
          'Content-Type': 'application/json',
          ...headers,
        },
        body: JSON.stringify(payload),
      }
    );
    return this.handleResponse<RequirementItem[]>(response);
  }

  async extractRequirements(
    evaluationId: string,
    payload?: ExtractRequirementsRequest
  ): Promise<AnalysisJobResponse> {
    const headers = await this.getAuthHeader();
    const response = await fetch(
      `${BASE_URL}/api/evaluations/${evaluationId}/extract`,
      payload !== undefined
        ? {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
              ...headers,
            },
            body: JSON.stringify(payload),
          }
        : {
            method: 'POST',
            headers: {
              ...headers,
            },
          }
    );
    return this.handleResponse<AnalysisJobResponse>(response);
  }

  async analyseEvaluation(
    evaluationId: string,
    payload?: { confirm_rerun?: boolean }
  ): Promise<AnalysisJobResponse> {
    const headers = await this.getAuthHeader();
    const response = await fetch(
      `${BASE_URL}/api/evaluations/${evaluationId}/analyse`,
      payload !== undefined
        ? {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
              ...headers,
            },
            body: JSON.stringify(payload),
          }
        : {
            method: 'POST',
            headers: {
              ...headers,
            },
          }
    );
    return this.handleResponse<AnalysisJobResponse>(response);
  }

  // --- Latest Job ---
  async getLatestJob(evaluationId: string): Promise<AnalysisJobResponse | null> {
    const headers = await this.getAuthHeader();
    const response = await fetch(
      `${BASE_URL}/api/evaluations/${evaluationId}/jobs/latest`,
      {
        method: 'GET',
        headers: {
          'Content-Type': 'application/json',
          ...headers,
        },
      }
    );
    return this.handleResponse<AnalysisJobResponse | null>(response);
  }

  // --- Results ---
  async getResults(evaluationId: string): Promise<EvaluationResultsResponse> {
    const headers = await this.getAuthHeader();
    const response = await fetch(
      `${BASE_URL}/api/evaluations/${evaluationId}/results`,
      {
        method: 'GET',
        headers: {
          'Content-Type': 'application/json',
          ...headers,
        },
      }
    );
    return this.handleResponse<EvaluationResultsResponse>(response);
  }

  // --- Weights ---
  async updateWeights(
    evaluationId: string,
    weights: Record<string, number>
  ): Promise<EvaluationResultsResponse> {
    const headers = await this.getAuthHeader();
    const response = await fetch(
      `${BASE_URL}/api/evaluations/${evaluationId}/weights`,
      {
        method: 'PUT',
        headers: {
          'Content-Type': 'application/json',
          ...headers,
        },
        body: JSON.stringify(weights),
      }
    );
    return this.handleResponse<EvaluationResultsResponse>(response);
  }

  // --- Chat ---
  async chatTurn(payload: ChatTurnRequest): Promise<ChatTurnResponse> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/chat/turn`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
      body: JSON.stringify(payload),
    });
    return this.handleResponse<ChatTurnResponse>(response);
  }

  // --- Trial Enquiries ---
  async createTrialEnquiry(
    payload: TrialEnquiryPayload
  ): Promise<TrialEnquiryResponse> {
    const response = await fetch(`${BASE_URL}/api/trial-enquiries`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload),
    });
    return this.handleResponse<TrialEnquiryResponse>(response);
  }

  async claimTrialEnquiry(leadId: string): Promise<void> {
    const headers = await this.getAuthHeader();
    const response = await fetch(
      `${BASE_URL}/api/trial-enquiries/${encodeURIComponent(leadId)}/claim`,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...headers,
        },
      }
    );
    if (response.status === 204) {
      return;
    }
    await this.handleResponse<void>(response);
    throw new ApiHttpError(
      `Unexpected claim response status (${response.status}).`,
      response.status
    );
  }

  // --- Admin ---
  async getAdminAccounts(): Promise<AdminAccountsResponse> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/admin/accounts`, {
      method: 'GET',
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
    });
    return this.handleResponse<AdminAccountsResponse>(response);
  }

  async getAdminLeads(): Promise<AdminLeadsResponse> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}/api/admin/leads`, {
      method: 'GET',
      headers: {
        'Content-Type': 'application/json',
        ...headers,
      },
    });
    return this.handleResponse<AdminLeadsResponse>(response);
  }

  async changeAdminAccountPlan(
    accountId: string,
    payload: AdminPlanChangeRequest
  ): Promise<AdminPlanChangeResponse> {
    const headers = await this.getAuthHeader();
    const body = buildPlanChangeBody(payload);
    const response = await fetch(
      `${BASE_URL}/api/admin/accounts/${encodeURIComponent(accountId)}/plan`,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...headers,
        },
        body: JSON.stringify(body),
      }
    );
    return this.handleResponse<AdminPlanChangeResponse>(response);
  }

  async downloadAdminAccountsCsv(): Promise<{ blob: Blob; filename: string }> {
    return this.downloadCsv('/api/admin/accounts.csv', 'accounts');
  }

  async downloadAdminLeadsCsv(): Promise<{ blob: Blob; filename: string }> {
    return this.downloadCsv('/api/admin/leads.csv', 'leads');
  }

  private async downloadCsv(
    path: string,
    resource: 'accounts' | 'leads'
  ): Promise<{ blob: Blob; filename: string }> {
    const headers = await this.getAuthHeader();
    const response = await fetch(`${BASE_URL}${path}`, {
      method: 'GET',
      headers: {
        ...headers,
      },
    });
    if (!response.ok) {
      await this.handleResponse<never>(response);
    }
    const blob = await response.blob();
    const fallbackFilename = buildAdminCsvFallbackFilename(resource);
    const filename = parseContentDispositionFilename(
      response.headers.get('Content-Disposition'),
      fallbackFilename
    );
    return { blob, filename };
  }
}

function buildPlanChangeBody(
  payload: AdminPlanChangeRequest
): Record<string, unknown> {
  if (payload.action === 'mark-paid') {
    return {
      action: 'mark-paid',
      limit: payload.limit,
      apply: payload.apply,
    };
  }
  if (payload.action === 'extend-trial') {
    return {
      action: 'extend-trial',
      days: payload.days,
      apply: payload.apply,
    };
  }
  return {
    action: 'end-paid',
    apply: payload.apply,
  };
}

function buildAdminCsvFallbackFilename(
  resource: 'accounts' | 'leads',
  now: Date = new Date()
): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  const timestamp = `${now.getUTCFullYear()}${pad(now.getUTCMonth() + 1)}${pad(now.getUTCDate())}T${pad(now.getUTCHours())}${pad(now.getUTCMinutes())}${pad(now.getUTCSeconds())}Z`;
  return `vixenone-${resource}-${timestamp}.csv`;
}

function parseContentDispositionFilename(
  header: string | null,
  fallback: string
): string {
  if (!header) return fallback;
  const utf8Match = header.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
  if (utf8Match?.[1]) {
    try {
      const decoded = decodeURIComponent(
        utf8Match[1].trim().replace(/^["']|["']$/g, '')
      );
      if (decoded) return decoded;
    } catch {
      // Fall through to standard filename match
    }
  }
  const match = header.match(/filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;\s]+)/i);
  const raw = match?.[1] ?? match?.[2];
  return raw && raw.trim() ? raw.trim() : fallback;
}

export const apiClient = new ApiClient();

