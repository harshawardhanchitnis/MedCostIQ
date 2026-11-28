"use client";

import { usePathname } from "next/navigation";
import { createContext, useContext, useMemo, useState, type ReactNode } from "react";

/** Pages where the copilot has consumer context (an estimate or a plan comparison) to talk about. */
export const COPILOT_PATHS = ["/", "/estimator", "/simulator", "/plans", "/scenarios"];

interface CopilotUi {
  open: boolean;
  setOpen: (v: boolean) => void;
  available: boolean;
}

const Ctx = createContext<CopilotUi | null>(null);

export function CopilotUiProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const pathname = usePathname();
  const available = COPILOT_PATHS.includes(pathname);
  const value = useMemo(() => ({ open: open && available, setOpen, available }), [open, available]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useCopilotUi(): CopilotUi {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useCopilotUi must be used inside <CopilotUiProvider>");
  return ctx;
}
