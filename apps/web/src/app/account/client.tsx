"use client";

import Link from "next/link";
import { useState } from "react";
import { RoleGate } from "@/components/common";
import { ChangePasswordForm } from "@/components/common/auth-forms";
import { Button } from "@/components/ui/button";
import { Note, PageHeader, Section, Sheet } from "@/components/ui/primitives";
import { useAuth } from "@/lib/auth";
import { useMarket, withMarket } from "@/lib/market-context";

export function AccountClient() {
  const { user, logout } = useAuth();
  const { market } = useMarket();
  const [changed, setChanged] = useState(false);

  if (changed) {
    return (
      <div>
        <PageHeader title="Your account" description="Password changed." />
        <Sheet className="max-w-xl p-6" data-testid="password-changed">
          <Note tone="good" title="Your password is changed">
            You have been signed out on every device, including this one. Sign in again with the new password.
          </Note>
          <Button asChild className="mt-5">
            <Link href={withMarket("/login?next=/account", market)}>Sign in</Link>
          </Button>
        </Sheet>
      </div>
    );
  }

  return (
    <div>
      <PageHeader title="Your account" description="Your sign-in details. Roles are changed by an administrator." />
      <RoleGate min="MEMBER" feature="your account page">
        <Section title="Change password" description={user ? `Signed in as ${user.email}.` : undefined}>
          <Sheet className="max-w-2xl p-5 sm:p-6">
            <ChangePasswordForm
              onChanged={() => {
                setChanged(true);
                // the API has already ended every session; this only clears this tab's copy
                void logout().catch(() => undefined);
              }}
            />
          </Sheet>
        </Section>
      </RoleGate>
    </div>
  );
}
