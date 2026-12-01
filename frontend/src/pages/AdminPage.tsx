import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { AlertCircle, Download, Loader2, RefreshCw, Search } from 'lucide-react';
import { apiClient } from '@/lib/api/client';
import { formatDateTimeIst } from '@/lib/format';
import type { AdminAccountItem, AdminLeadItem, AdminPlanType } from '@/lib/types';
import { cn } from '@/lib/utils';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { PlanChangeDialog } from '@/components/PlanChangeDialog';

function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

function getPlanBadgeClass(plan: AdminPlanType): string {
  switch (plan) {
    case 'paid':
      return 'bg-status-compliant-bg text-status-compliant-text border-status-compliant-text/20';
    case 'trial':
      return 'bg-status-partial-bg text-status-partial-text border-status-partial-text/20';
    case 'ended':
      return 'bg-status-noncompliant-bg text-status-noncompliant-text border-status-noncompliant-text/20';
    case 'internal':
    default:
      return 'bg-muted-surface text-navy border-border';
  }
}

export const AdminPage: React.FC = () => {
  const [accounts, setAccounts] = useState<AdminAccountItem[]>([]);
  const [accountsLoading, setAccountsLoading] = useState<boolean>(true);
  const [accountsError, setAccountsError] = useState<string | null>(null);
  const [accountSearch, setAccountSearch] = useState<string>('');
  const [downloadingAccountsCsv, setDownloadingAccountsCsv] = useState<boolean>(false);
  const [accountsCsvError, setAccountsCsvError] = useState<string | null>(null);

  const [leads, setLeads] = useState<AdminLeadItem[]>([]);
  const [leadsLoading, setLeadsLoading] = useState<boolean>(true);
  const [leadsError, setLeadsError] = useState<string | null>(null);
  const [leadSearch, setLeadSearch] = useState<string>('');
  const [downloadingLeadsCsv, setDownloadingLeadsCsv] = useState<boolean>(false);
  const [leadsCsvError, setLeadsCsvError] = useState<string | null>(null);

  const [selectedAccount, setSelectedAccount] = useState<AdminAccountItem | null>(null);
  const [planDialogOpen, setPlanDialogOpen] = useState<boolean>(false);

  const loadAccounts = useCallback(async () => {
    try {
      setAccountsLoading(true);
      setAccountsError(null);
      const data = await apiClient.getAdminAccounts();
      setAccounts(data.accounts);
    } catch (err: unknown) {
      setAccountsError(
        err instanceof Error ? err.message : 'Failed to load accounts.'
      );
    } finally {
      setAccountsLoading(false);
    }
  }, []);

  const loadLeads = useCallback(async () => {
    try {
      setLeadsLoading(true);
      setLeadsError(null);
      const data = await apiClient.getAdminLeads();
      setLeads(data.leads);
    } catch (err: unknown) {
      setLeadsError(err instanceof Error ? err.message : 'Failed to load leads.');
    } finally {
      setLeadsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAccounts();
    void loadLeads();
  }, [loadAccounts, loadLeads]);

  const filteredAccounts = useMemo(() => {
    const q = accountSearch.trim().toLowerCase();
    if (!q) return accounts;
    return accounts.filter((acc) => {
      const companyMatch = acc.company_name?.toLowerCase().includes(q) ?? false;
      const emailMatch = acc.user_emails.some((e) => e.toLowerCase().includes(q));
      const userMatch = acc.users.some(
        (u) =>
          u.display_name.toLowerCase().includes(q) ||
          u.email.toLowerCase().includes(q)
      );
      const leadMatch = acc.linked_lead_reference?.toLowerCase().includes(q) ?? false;
      return companyMatch || emailMatch || userMatch || leadMatch;
    });
  }, [accounts, accountSearch]);

  const filteredLeads = useMemo(() => {
    const q = leadSearch.trim().toLowerCase();
    if (!q) return leads;
    return leads.filter(
      (lead) =>
        lead.reference.toLowerCase().includes(q) ||
        lead.full_name.toLowerCase().includes(q) ||
        lead.email.toLowerCase().includes(q) ||
        lead.company_name.toLowerCase().includes(q)
    );
  }, [leads, leadSearch]);

  const handleDownloadAccountsCsv = async () => {
    try {
      setDownloadingAccountsCsv(true);
      setAccountsCsvError(null);
      const { blob, filename } = await apiClient.downloadAdminAccountsCsv();
      triggerBlobDownload(blob, filename);
    } catch (err: unknown) {
      setAccountsCsvError(
        err instanceof Error ? err.message : 'Failed to download accounts CSV.'
      );
    } finally {
      setDownloadingAccountsCsv(false);
    }
  };

  const handleDownloadLeadsCsv = async () => {
    try {
      setDownloadingLeadsCsv(true);
      setLeadsCsvError(null);
      const { blob, filename } = await apiClient.downloadAdminLeadsCsv();
      triggerBlobDownload(blob, filename);
    } catch (err: unknown) {
      setLeadsCsvError(
        err instanceof Error ? err.message : 'Failed to download leads CSV.'
      );
    } finally {
      setDownloadingLeadsCsv(false);
    }
  };

  const handleOpenPlanDialog = (account: AdminAccountItem) => {
    setSelectedAccount(account);
    setPlanDialogOpen(true);
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold text-navy">Admin</h1>
        <p className="text-sm text-muted mt-1">
          Manage customer accounts, plan limits, and trial leads.
        </p>
      </div>

      <Tabs defaultValue="accounts">
        <TabsList>
          <TabsTrigger value="accounts">
            Accounts{!accountsLoading && !accountsError ? ` (${accounts.length})` : ''}
          </TabsTrigger>
          <TabsTrigger value="leads">
            Leads{!leadsLoading && !leadsError ? ` (${leads.length})` : ''}
          </TabsTrigger>
        </TabsList>

        <TabsContent value="accounts" className="space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="relative w-full sm:max-w-sm">
              <Search className="w-4 h-4 text-muted absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <Input
                value={accountSearch}
                onChange={(e) => setAccountSearch(e.target.value)}
                placeholder="Search company, email, or lead ref"
                aria-label="Search accounts"
                className="pl-9"
              />
            </div>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void loadAccounts()}
                disabled={accountsLoading}
              >
                <RefreshCw className={cn('w-4 h-4 mr-1.5', accountsLoading && 'animate-spin')} />
                Refresh
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void handleDownloadAccountsCsv()}
                disabled={downloadingAccountsCsv}
              >
                {downloadingAccountsCsv ? (
                  <Loader2 className="w-4 h-4 mr-1.5 animate-spin" />
                ) : (
                  <Download className="w-4 h-4 mr-1.5" />
                )}
                Download CSV
              </Button>
            </div>
          </div>

          {accountsCsvError && (
            <div
              role="alert"
              className="rounded-lg border border-status-noncompliant-text/30 bg-status-noncompliant-bg px-3 py-2 text-xs text-status-noncompliant-text flex items-center gap-2"
            >
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{accountsCsvError}</span>
            </div>
          )}

          {accountsLoading ? (
            <div className="rounded-lg border border-border bg-surface p-10 flex items-center justify-center">
              <Loader2 className="w-6 h-6 animate-spin text-accent" />
            </div>
          ) : accountsError ? (
            <div
              role="alert"
              className="rounded-lg border border-status-noncompliant-text/30 bg-status-noncompliant-bg p-4 flex items-center justify-between gap-4"
            >
              <div className="flex items-center gap-2 text-sm text-status-noncompliant-text">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>{accountsError}</span>
              </div>
              <Button type="button" variant="secondary" size="sm" onClick={() => void loadAccounts()}>
                Try again
              </Button>
            </div>
          ) : filteredAccounts.length === 0 ? (
            <div className="rounded-lg border border-border bg-surface p-8 text-center text-sm text-muted">
              {accounts.length === 0
                ? 'No accounts found.'
                : 'No accounts match your search.'}
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Company / Users</TableHead>
                  <TableHead>Plan</TableHead>
                  <TableHead>Usage</TableHead>
                  <TableHead>Trial ends / Resets</TableHead>
                  <TableHead>Created</TableHead>
                  <TableHead className="text-right">Action</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filteredAccounts.map((acc) => {
                  const dateLabel =
                    acc.plan === 'trial'
                      ? formatDateTimeIst(acc.trial_ends_at)
                      : acc.plan === 'paid'
                        ? formatDateTimeIst(acc.limit_resets_at)
                        : '—';

                  return (
                    <TableRow key={acc.account_id}>
                      <TableCell className="align-top">
                        <div className="font-medium text-navy">
                          {acc.linked_lead_company_name || acc.company_name || '—'}
                        </div>
                        <div className="mt-1 space-y-0.5 text-xs text-muted">
                          {acc.users.length > 0
                            ? acc.users.map((u) => (
                                <div key={u.user_id} className="flex items-center gap-1.5 flex-wrap">
                                  <span>
                                    {u.display_name ? `${u.display_name} (${u.email})` : u.email}
                                  </span>
                                  {u.is_admin && (
                                    <Badge variant="outline" className="text-[10px] px-1.5 py-0">
                                      Admin
                                    </Badge>
                                  )}
                                </div>
                              ))
                            : acc.user_emails.map((email) => (
                                <div key={email}>{email}</div>
                              ))}
                        </div>
                        {acc.linked_lead_reference && (
                          <div className="mt-1 text-xs text-muted">
                            Lead: {acc.linked_lead_reference}
                            {acc.linked_lead_company_name
                              ? ` (${acc.linked_lead_company_name})`
                              : ''}
                          </div>
                        )}
                      </TableCell>
                      <TableCell className="align-top">
                        <Badge
                          variant="outline"
                          className={cn('capitalize', getPlanBadgeClass(acc.plan))}
                        >
                          {acc.plan}
                        </Badge>
                      </TableCell>
                      <TableCell className="align-top whitespace-nowrap">
                        <div className="text-text">
                          {acc.evaluations_used} /{' '}
                          {acc.evaluation_limit != null ? acc.evaluation_limit : '∞'}
                        </div>
                        <div className="text-xs text-muted">
                          Total: {acc.evaluations_total}
                        </div>
                      </TableCell>
                      <TableCell className="align-top whitespace-nowrap text-xs text-text">
                        {dateLabel}
                      </TableCell>
                      <TableCell className="align-top whitespace-nowrap text-xs text-muted">
                        <div>{formatDateTimeIst(acc.created_at)}</div>
                        {acc.plan_changed_at && (
                          <div className="mt-0.5">
                            Changed: {formatDateTimeIst(acc.plan_changed_at)}
                          </div>
                        )}
                      </TableCell>
                      <TableCell className="align-top text-right whitespace-nowrap">
                        {acc.plan !== 'internal' && (
                          <Button
                            type="button"
                            variant="secondary"
                            size="sm"
                            onClick={() => handleOpenPlanDialog(acc)}
                          >
                            Change plan
                          </Button>
                        )}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </TabsContent>

        <TabsContent value="leads" className="space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="relative w-full sm:max-w-sm">
              <Search className="w-4 h-4 text-muted absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <Input
                value={leadSearch}
                onChange={(e) => setLeadSearch(e.target.value)}
                placeholder="Search reference, name, email, or company"
                aria-label="Search leads"
                className="pl-9"
              />
            </div>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void loadLeads()}
                disabled={leadsLoading}
              >
                <RefreshCw className={cn('w-4 h-4 mr-1.5', leadsLoading && 'animate-spin')} />
                Refresh
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void handleDownloadLeadsCsv()}
                disabled={downloadingLeadsCsv}
              >
                {downloadingLeadsCsv ? (
                  <Loader2 className="w-4 h-4 mr-1.5 animate-spin" />
                ) : (
                  <Download className="w-4 h-4 mr-1.5" />
                )}
                Download CSV
              </Button>
            </div>
          </div>

          {leadsCsvError && (
            <div
              role="alert"
              className="rounded-lg border border-status-noncompliant-text/30 bg-status-noncompliant-bg px-3 py-2 text-xs text-status-noncompliant-text flex items-center gap-2"
            >
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{leadsCsvError}</span>
            </div>
          )}

          {leadsLoading ? (
            <div className="rounded-lg border border-border bg-surface p-10 flex items-center justify-center">
              <Loader2 className="w-6 h-6 animate-spin text-accent" />
            </div>
          ) : leadsError ? (
            <div
              role="alert"
              className="rounded-lg border border-status-noncompliant-text/30 bg-status-noncompliant-bg p-4 flex items-center justify-between gap-4"
            >
              <div className="flex items-center gap-2 text-sm text-status-noncompliant-text">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>{leadsError}</span>
              </div>
              <Button type="button" variant="secondary" size="sm" onClick={() => void loadLeads()}>
                Try again
              </Button>
            </div>
          ) : filteredLeads.length === 0 ? (
            <div className="rounded-lg border border-border bg-surface p-8 text-center text-sm text-muted">
              {leads.length === 0 ? 'No leads found.' : 'No leads match your search.'}
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Reference</TableHead>
                  <TableHead>Contact</TableHead>
                  <TableHead>Company / Area</TableHead>
                  <TableHead>Funnel / Email</TableHead>
                  <TableHead>Linked account</TableHead>
                  <TableHead>IP / Created</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filteredLeads.map((lead) => (
                  <TableRow key={lead.lead_id}>
                    <TableCell className="align-top whitespace-nowrap">
                      <div className="font-medium text-navy">{lead.reference}</div>
                      {lead.repeat_of_reference && (
                        <div className="text-xs text-muted mt-0.5">
                          Repeat of {lead.repeat_of_reference}
                        </div>
                      )}
                    </TableCell>
                    <TableCell className="align-top">
                      <div className="font-medium text-text">{lead.full_name}</div>
                      <div className="text-xs text-muted">{lead.designation}</div>
                      <div className="text-xs text-muted">{lead.email}</div>
                      <div className="text-xs text-muted">{lead.phone}</div>
                    </TableCell>
                    <TableCell className="align-top">
                      <div className="font-medium text-text">{lead.company_name}</div>
                      <div className="text-xs text-muted">
                        {lead.country} · {lead.evaluation_area}
                      </div>
                    </TableCell>
                    <TableCell className="align-top">
                      <div className="text-xs text-text">
                        Stage: {lead.last_funnel_stage || '—'}
                      </div>
                      <div className="text-xs text-muted mt-0.5">
                        Email: {lead.email_status}
                      </div>
                    </TableCell>
                    <TableCell className="align-top">
                      {lead.linked_account_id && lead.linked_account_plan ? (
                        <div className="space-y-1">
                          <Badge
                            variant="outline"
                            className={cn(
                              'capitalize',
                              getPlanBadgeClass(lead.linked_account_plan)
                            )}
                          >
                            {lead.linked_account_plan}
                          </Badge>
                          {lead.linked_account_evaluations_total != null && (
                            <div className="text-xs text-muted">
                              Evaluations: {lead.linked_account_evaluations_total}
                            </div>
                          )}
                        </div>
                      ) : (
                        <span className="text-xs text-muted">Unclaimed</span>
                      )}
                    </TableCell>
                    <TableCell className="align-top whitespace-nowrap text-xs text-muted">
                      <div>{lead.ip || '—'}</div>
                      <div className="mt-0.5">{formatDateTimeIst(lead.created_at)}</div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </TabsContent>
      </Tabs>

      <PlanChangeDialog
        account={selectedAccount}
        open={planDialogOpen}
        onOpenChange={setPlanDialogOpen}
        onApplied={() => {
          void loadAccounts();
        }}
      />
    </div>
  );
};

export default AdminPage;
