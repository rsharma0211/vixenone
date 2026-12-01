import React, { useEffect, useId, useRef, useState } from 'react';
import { AlertCircle, CheckCircle2, Loader2 } from 'lucide-react';
import { apiClient, ApiValidationError } from '@/lib/api/client';
import { formatDateTimeIst } from '@/lib/format';
import type {
  AdminAccountItem,
  AdminPlanAction,
  AdminPlanChangeRequest,
  AdminPlanChangeResponse,
  AdminPlanSnapshot,
} from '@/lib/types';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';

type PreviewedPlanParams =
  | { action: 'mark-paid'; limit: number }
  | { action: 'extend-trial'; days: number }
  | { action: 'end-paid' };

interface FieldErrors {
  action?: string;
  limit?: string;
  days?: string;
}

export interface PlanChangeDialogProps {
  account: AdminAccountItem | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onApplied: (response: AdminPlanChangeResponse) => void;
}

function formatSnapshotSummary(snap: AdminPlanSnapshot): string {
  const parts: string[] = [`Plan: ${snap.plan}`];
  if (snap.plan === 'trial') {
    parts.push(`Trial ends: ${formatDateTimeIst(snap.trial_ends_at)}`);
  }
  if (snap.evaluation_limit != null) {
    parts.push(`Limit: ${snap.evaluations_used}/${snap.evaluation_limit}`);
  } else {
    parts.push(`Used: ${snap.evaluations_used}`);
  }
  return parts.join(' · ');
}

function buildPlanRequest(
  params: PreviewedPlanParams,
  apply: boolean
): AdminPlanChangeRequest {
  if (params.action === 'mark-paid') {
    return {
      action: 'mark-paid',
      limit: params.limit,
      apply,
    };
  }
  if (params.action === 'extend-trial') {
    return {
      action: 'extend-trial',
      days: params.days,
      apply,
    };
  }
  return {
    action: 'end-paid',
    apply,
  };
}

export const PlanChangeDialog: React.FC<PlanChangeDialogProps> = ({
  account,
  open,
  onOpenChange,
  onApplied,
}) => {
  const actionSelectId = useId();
  const actionErrorId = useId();
  const limitInputId = useId();
  const limitErrorId = useId();
  const daysInputId = useId();
  const daysErrorId = useId();

  const actionTriggerRef = useRef<HTMLButtonElement>(null);
  const limitInputRef = useRef<HTMLInputElement>(null);
  const daysInputRef = useRef<HTMLInputElement>(null);

  // Form fields: always empty on open (placeholders only, no default values)
  const [action, setAction] = useState<AdminPlanAction | ''>('');
  const [limitInput, setLimitInput] = useState<string>('');
  const [daysInput, setDaysInput] = useState<string>('');

  // Preview & apply state
  const [previewResult, setPreviewResult] = useState<AdminPlanChangeResponse | null>(null);
  const [previewedParams, setPreviewedParams] = useState<PreviewedPlanParams | null>(null);
  const [appliedForCurrentPreview, setAppliedForCurrentPreview] = useState<boolean>(false);

  const [previewLoading, setPreviewLoading] = useState<boolean>(false);
  const [applyLoading, setApplyLoading] = useState<boolean>(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});

  useEffect(() => {
    if (open) {
      setAction('');
      setLimitInput('');
      setDaysInput('');
      setPreviewResult(null);
      setPreviewedParams(null);
      setAppliedForCurrentPreview(false);
      setPreviewLoading(false);
      setApplyLoading(false);
      setErrorMessage(null);
      setFieldErrors({});
    }
  }, [open, account?.account_id]);

  const invalidatePreview = () => {
    setPreviewResult(null);
    setPreviewedParams(null);
    setAppliedForCurrentPreview(false);
    setErrorMessage(null);
  };

  const handleActionChange = (value: string) => {
    setAction(value as AdminPlanAction);
    setLimitInput('');
    setDaysInput('');
    setFieldErrors({});
    invalidatePreview();
  };

  const handleLimitChange = (value: string) => {
    setLimitInput(value);
    setFieldErrors((prev) => ({ ...prev, limit: undefined }));
    invalidatePreview();
  };

  const handleDaysChange = (value: string) => {
    setDaysInput(value);
    setFieldErrors((prev) => ({ ...prev, days: undefined }));
    invalidatePreview();
  };

  const validateAndBuildParams = (): PreviewedPlanParams | null => {
    const errors: FieldErrors = {};

    if (!action) {
      errors.action = 'Select an action.';
      setFieldErrors(errors);
      actionTriggerRef.current?.focus();
      return null;
    }

    if (action === 'mark-paid') {
      const trimmed = limitInput.trim();
      if (!trimmed || !/^\d+$/.test(trimmed)) {
        errors.limit = 'Enter a whole number of 1 or more.';
      } else {
        const parsed = Number.parseInt(trimmed, 10);
        if (parsed < 1) {
          errors.limit = 'Monthly limit must be at least 1.';
        } else {
          setFieldErrors({});
          return { action: 'mark-paid', limit: parsed };
        }
      }
      setFieldErrors(errors);
      limitInputRef.current?.focus();
      return null;
    }

    if (action === 'extend-trial') {
      const trimmed = daysInput.trim();
      if (!trimmed || !/^\d+$/.test(trimmed)) {
        errors.days = 'Enter a whole number between 1 and 90.';
      } else {
        const parsed = Number.parseInt(trimmed, 10);
        if (parsed < 1 || parsed > 90) {
          errors.days = 'Days must be between 1 and 90.';
        } else {
          setFieldErrors({});
          return { action: 'extend-trial', days: parsed };
        }
      }
      setFieldErrors(errors);
      daysInputRef.current?.focus();
      return null;
    }

    setFieldErrors({});
    return { action: 'end-paid' };
  };

  const handlePreview = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!account || previewLoading || applyLoading) return;

    const params = validateAndBuildParams();
    if (!params) return;

    try {
      setPreviewLoading(true);
      setErrorMessage(null);
      setPreviewResult(null);
      setPreviewedParams(null);
      setAppliedForCurrentPreview(false);

      const response = await apiClient.changeAdminAccountPlan(
        account.account_id,
        buildPlanRequest(params, false)
      );
      setPreviewResult(response);
      setPreviewedParams(params);
      setAppliedForCurrentPreview(false);
    } catch (err: unknown) {
      setPreviewResult(null);
      setPreviewedParams(null);
      if (err instanceof ApiValidationError) {
        setFieldErrors({
          action: err.fieldErrors.action,
          limit: err.fieldErrors.limit,
          days: err.fieldErrors.days,
        });
        setErrorMessage(err.message);
      } else if (err instanceof Error) {
        setErrorMessage(err.message);
      } else {
        setErrorMessage('Failed to preview plan change.');
      }
    } finally {
      setPreviewLoading(false);
    }
  };

  const canConfirm = Boolean(
    account &&
      previewResult &&
      previewedParams &&
      !appliedForCurrentPreview &&
      !previewLoading &&
      !applyLoading
  );

  const handleConfirm = async () => {
    if (!account || !previewedParams || appliedForCurrentPreview || previewLoading || applyLoading) {
      return;
    }

    try {
      setApplyLoading(true);
      setErrorMessage(null);

      // Send exact inputs stored from the successful preview, never re-read form state.
      const response = await apiClient.changeAdminAccountPlan(
        account.account_id,
        buildPlanRequest(previewedParams, true)
      );
      setPreviewResult(response);
      if (response.applied) {
        setAppliedForCurrentPreview(true);
        onApplied(response);
      }
    } catch (err: unknown) {
      if (err instanceof ApiValidationError) {
        setFieldErrors({
          action: err.fieldErrors.action,
          limit: err.fieldErrors.limit,
          days: err.fieldErrors.days,
        });
        setErrorMessage(err.message);
      } else if (err instanceof Error) {
        setErrorMessage(err.message);
      } else {
        setErrorMessage('Failed to apply plan change.');
      }
    } finally {
      setApplyLoading(false);
    }
  };

  const isBusy = previewLoading || applyLoading;

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next && !isBusy) {
          onOpenChange(false);
        }
      }}
    >
      <DialogContent onInteractOutside={(e) => e.preventDefault()}>
        <DialogHeader>
          <DialogTitle>Change account plan</DialogTitle>
          <DialogDescription>
            {account
              ? `${account.company_name || account.user_emails[0] || account.account_id} · Current plan: ${account.plan}`
              : 'Preview the plan change before applying it.'}
          </DialogDescription>
        </DialogHeader>

        {errorMessage && (
          <div
            role="alert"
            className="rounded-lg border border-status-noncompliant-text/30 bg-status-noncompliant-bg px-3 py-2 text-xs text-status-noncompliant-text flex items-center gap-2"
          >
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{errorMessage}</span>
          </div>
        )}

        <form onSubmit={handlePreview} className="space-y-4" noValidate>
          <div className="space-y-1.5">
            <label htmlFor={actionSelectId} className="block text-xs font-medium text-text">
              Action <span className="text-status-noncompliant-text">*</span>
            </label>
            <Select value={action} onValueChange={handleActionChange} disabled={isBusy}>
              <SelectTrigger
                id={actionSelectId}
                ref={actionTriggerRef}
                aria-invalid={Boolean(fieldErrors.action)}
                aria-describedby={fieldErrors.action ? actionErrorId : undefined}
              >
                <SelectValue placeholder="Select an action" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="mark-paid">Mark paid</SelectItem>
                <SelectItem value="extend-trial">Extend trial</SelectItem>
                <SelectItem value="end-paid">End paid</SelectItem>
              </SelectContent>
            </Select>
            {fieldErrors.action && (
              <p
                id={actionErrorId}
                className="text-xs text-status-noncompliant-text flex items-center gap-1"
              >
                <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                <span>{fieldErrors.action}</span>
              </p>
            )}
          </div>

          {action === 'mark-paid' && (
            <div className="space-y-1.5">
              <label htmlFor={limitInputId} className="block text-xs font-medium text-text">
                Monthly evaluation limit <span className="text-status-noncompliant-text">*</span>
              </label>
              <Input
                id={limitInputId}
                ref={limitInputRef}
                type="number"
                min={1}
                step={1}
                inputMode="numeric"
                value={limitInput}
                onChange={(e) => handleLimitChange(e.target.value)}
                placeholder="e.g. 25"
                disabled={isBusy}
                aria-invalid={Boolean(fieldErrors.limit)}
                aria-describedby={fieldErrors.limit ? limitErrorId : undefined}
              />
              {fieldErrors.limit && (
                <p
                  id={limitErrorId}
                  className="text-xs text-status-noncompliant-text flex items-center gap-1"
                >
                  <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                  <span>{fieldErrors.limit}</span>
                </p>
              )}
            </div>
          )}

          {action === 'extend-trial' && (
            <div className="space-y-1.5">
              <label htmlFor={daysInputId} className="block text-xs font-medium text-text">
                Extension days (1–90) <span className="text-status-noncompliant-text">*</span>
              </label>
              <Input
                id={daysInputId}
                ref={daysInputRef}
                type="number"
                min={1}
                max={90}
                step={1}
                inputMode="numeric"
                value={daysInput}
                onChange={(e) => handleDaysChange(e.target.value)}
                placeholder="1–90"
                disabled={isBusy}
                aria-invalid={Boolean(fieldErrors.days)}
                aria-describedby={fieldErrors.days ? daysErrorId : undefined}
              />
              {fieldErrors.days && (
                <p
                  id={daysErrorId}
                  className="text-xs text-status-noncompliant-text flex items-center gap-1"
                >
                  <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                  <span>{fieldErrors.days}</span>
                </p>
              )}
            </div>
          )}

          {previewResult && (
            <div className="rounded-lg border border-border bg-surface p-3 space-y-2 text-xs">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-navy">
                  {appliedForCurrentPreview ? 'Applied change' : 'Preview'}
                </span>
                <span className="text-muted">{previewResult.event_type}</span>
              </div>
              <div className="space-y-1">
                <div>
                  <span className="font-medium text-muted">Before: </span>
                  <span className="text-text">{formatSnapshotSummary(previewResult.before)}</span>
                </div>
                <div>
                  <span className="font-medium text-muted">After: </span>
                  <span className="text-text font-medium">
                    {formatSnapshotSummary(previewResult.after)}
                  </span>
                </div>
              </div>
              {appliedForCurrentPreview && (
                <div className="flex items-center gap-1.5 text-status-compliant-text font-medium pt-1">
                  <CheckCircle2 className="w-4 h-4 shrink-0" />
                  <span>Plan updated. Change an input and preview again to make another update.</span>
                </div>
              )}
            </div>
          )}

          <DialogFooter className="gap-2 sm:gap-2">
            <Button
              type="button"
              variant="secondary"
              onClick={() => onOpenChange(false)}
              disabled={isBusy}
            >
              Close
            </Button>
            <Button type="submit" variant="outline" disabled={isBusy || !action}>
              {previewLoading && <Loader2 className="w-4 h-4 mr-1.5 animate-spin" />}
              Preview
            </Button>
            <Button
              type="button"
              variant="primary"
              onClick={() => void handleConfirm()}
              disabled={!canConfirm}
            >
              {applyLoading && <Loader2 className="w-4 h-4 mr-1.5 animate-spin" />}
              Confirm
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
};

export default PlanChangeDialog;
