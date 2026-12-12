"use client";

import { ChevronLeft, ChevronRight, Search } from "lucide-react";
import { useEffect, useState } from "react";
import { EmptyState, ErrorState, LoadingBlock, RoleGate } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input, PageHeader, Section, Tag } from "@/components/ui/primitives";
import { Select, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/radix";
import { TBody, TD, TH, THead, TR, Table, TableWrap } from "@/components/ui/table";
import { useAdminUsers, useAuditLogs, useUpdateRole, useUpdateStatus } from "@/lib/api/hooks";
import type { Role, User } from "@/lib/api/types";
import { useAuth } from "@/lib/auth";
import { formatDate } from "@/lib/format";

const ROLES: Role[] = ["MEMBER", "ACTUARY", "ADMIN"];
const ROLE_LABEL: Record<Role, string> = { MEMBER: "Member", ACTUARY: "Actuary", ADMIN: "Admin" };
const PAGE = 25;

function useDebounced<T>(value: T, ms = 300): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

function SearchBox({ value, onChange, placeholder, label, testId }: { value: string; onChange: (v: string) => void; placeholder: string; label: string; testId?: string }) {
  return (
    <div className="relative max-w-sm">
      <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted" aria-hidden />
      <Input value={value} onChange={(e) => onChange(e.target.value)} className="pl-9" placeholder={placeholder} aria-label={label} data-testid={testId} />
    </div>
  );
}

/** Active/deactivated tag plus the switch. Deactivating signs the person out everywhere, so it asks once more. */
function StatusCell({ user, isMe }: { user: User; isMe: boolean }) {
  const update = useUpdateStatus();
  const [confirming, setConfirming] = useState(false);
  const active = user.is_active !== false;
  const tag = <Tag tone={active ? "good" : "bad"}>{active ? "Active" : "Deactivated"}</Tag>;
  if (isMe) return tag;
  const label = user.email;
  return (
    <div className="flex flex-wrap items-center gap-2">
      {tag}
      {!active ? (
        <Button size="sm" variant="secondary" disabled={update.isPending} onClick={() => update.mutate({ id: user.id, is_active: true })} aria-label={`Reactivate ${label}`}>
          Reactivate
        </Button>
      ) : confirming ? (
        <>
          <Button
            size="sm"
            variant="danger"
            disabled={update.isPending}
            onClick={() => update.mutate({ id: user.id, is_active: false }, { onSettled: () => setConfirming(false) })}
            aria-label={`Confirm deactivating ${label}`}
          >
            Deactivate and sign out
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setConfirming(false)}>
            Cancel
          </Button>
        </>
      ) : (
        <Button size="sm" variant="secondary" onClick={() => setConfirming(true)} aria-label={`Deactivate ${label}`}>
          Deactivate
        </Button>
      )}
      {update.isError ? <span className="text-[13px] text-up" role="alert">{(update.error as Error).message}</span> : null}
    </div>
  );
}

function Users() {
  const { user: me } = useAuth();
  const [q, setQ] = useState("");
  const dq = useDebounced(q);
  const users = useAdminUsers(dq, true);
  const update = useUpdateRole();
  return (
    <Section
      title="People, roles and status"
      description="Every role or status change is written to the audit log. A deactivated person is signed out at once and cannot sign in until reactivated."
    >
      <SearchBox value={q} onChange={setQ} placeholder="Search by email" label="Search users" testId="user-search" />
      {users.isLoading ? (
        <LoadingBlock rows={4} />
      ) : users.isError ? (
        <ErrorState error={users.error} onRetry={() => void users.refetch()} />
      ) : (users.data ?? []).length === 0 ? (
        <EmptyState title="Nobody matches that search">Try part of the email address instead.</EmptyState>
      ) : (
        <TableWrap>
          <Table data-testid="users-table">
            <THead>
              <TR>
                <TH>Email</TH>
                <TH>Name</TH>
                <TH>Joined</TH>
                <TH>Role</TH>
                <TH>Status</TH>
              </TR>
            </THead>
            <TBody>
              {(users.data ?? []).map((u) => (
                <TR key={u.id}>
                  <TD className="font-semibold">{u.email}</TD>
                  <TD className="text-ink-2">{u.full_name ?? "–"}</TD>
                  <TD className="text-[13px] text-muted">{formatDate(u.created_at)}</TD>
                  <TD className="w-44">
                    {u.id === me?.id ? (
                      <Tag tone="ink">{ROLE_LABEL[u.role]} (you)</Tag>
                    ) : (
                      <Select
                        value={u.role}
                        onValueChange={(v) => update.mutate({ id: u.id, role: v as Role })}
                        ariaLabel={`Role for ${u.email}`}
                        className="h-9"
                        options={ROLES.map((r) => ({ value: r, label: ROLE_LABEL[r] }))}
                      />
                    )}
                  </TD>
                  <TD className="w-[21rem]">
                    <StatusCell user={u} isMe={u.id === me?.id} />
                  </TD>
                </TR>
              ))}
            </TBody>
          </Table>
        </TableWrap>
      )}
      {update.isError ? <ErrorState error={update.error} /> : null}
    </Section>
  );
}

function AuditLog() {
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const dq = useDebounced(q);
  useEffect(() => setOffset(0), [dq]);
  const logs = useAuditLogs({ q: dq || undefined, limit: PAGE, offset }, true);
  const total = logs.data?.total ?? 0;
  return (
    <Section title="Audit log" description="An append-only record of sign-ins, estimates, pricing runs, champion changes, role and status changes.">
      <SearchBox value={q} onChange={setQ} placeholder="Search action, person or item" label="Search audit log" testId="audit-search" />
      {logs.isLoading ? (
        <LoadingBlock rows={6} />
      ) : logs.isError ? (
        <ErrorState error={logs.error} onRetry={() => void logs.refetch()} />
      ) : (logs.data?.items ?? []).length === 0 ? (
        <EmptyState title="No events match that search">Try a shorter word, such as login or batch.</EmptyState>
      ) : (
        <>
          <TableWrap>
            <Table data-testid="audit-table">
              <THead>
                <TR>
                  <TH>When</TH>
                  <TH>Who</TH>
                  <TH>Action</TH>
                  <TH>Item</TH>
                  <TH>IP address</TH>
                </TR>
              </THead>
              <TBody>
                {(logs.data?.items ?? []).map((l) => (
                  <TR key={l.id}>
                    <TD className="text-[13px] text-muted">{formatDate(l.created_at)}</TD>
                    <TD>{l.actor_email ?? "Signed out visitor"}</TD>
                    <TD>
                      <code className="fig rounded-tag bg-ink/[0.07] px-1.5 py-0.5 text-[13px]">{l.action}</code>
                    </TD>
                    <TD className="max-w-[260px] truncate text-[13px] text-ink-2">{[l.resource_type, l.resource_id].filter(Boolean).join(" ") || "–"}</TD>
                    <TD className="fig text-[13px] text-muted">{l.ip ?? "–"}</TD>
                  </TR>
                ))}
              </TBody>
            </Table>
          </TableWrap>
          <div className="flex items-center justify-between text-sm">
            <span className="text-muted">
              <span className="fig">
                {offset + 1}–{Math.min(offset + PAGE, total || offset + PAGE)}
              </span>{" "}
              of <span className="fig">{total.toLocaleString()}</span>
            </span>
            <div className="flex gap-2">
              <Button size="sm" variant="secondary" onClick={() => setOffset((o) => Math.max(0, o - PAGE))} disabled={offset === 0} aria-label="Previous page">
                <ChevronLeft />
              </Button>
              <Button size="sm" variant="secondary" onClick={() => setOffset((o) => o + PAGE)} disabled={offset + PAGE >= total} aria-label="Next page">
                <ChevronRight />
              </Button>
            </div>
          </div>
        </>
      )}
    </Section>
  );
}

export function AdminClient() {
  return (
    <div>
      <PageHeader title="Users and audit log" description="Roles are enforced by the API. Here you change who can do what and review what happened." />
      <RoleGate min="ADMIN" feature="the admin console">
        <Tabs defaultValue="users">
          <TabsList>
            <TabsTrigger value="users">Users</TabsTrigger>
            <TabsTrigger value="audit">Audit log</TabsTrigger>
          </TabsList>
          <TabsContent value="users">
            <Users />
          </TabsContent>
          <TabsContent value="audit">
            <AuditLog />
          </TabsContent>
        </Tabs>
      </RoleGate>
    </div>
  );
}
