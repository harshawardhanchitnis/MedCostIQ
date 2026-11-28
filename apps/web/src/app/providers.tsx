"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MotionConfig } from "framer-motion";
import { useState, type ReactNode } from "react";
import { TooltipProvider } from "@/components/ui/radix";
import { ApiError } from "@/lib/api/client";
import { AuthProvider } from "@/lib/auth";
import { InsightsProvider } from "@/lib/insights";
import { MarketProvider } from "@/lib/market-context";
import { ThemeProvider } from "@/lib/theme";

export function Providers({ children }: { children: ReactNode }) {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 30_000,
            refetchOnWindowFocus: false,
            retry: (count, err) => !(err instanceof ApiError && err.status >= 400 && err.status < 500) && count < 2,
          },
        },
      }),
  );
  return (
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <MarketProvider>
          <AuthProvider>
            <InsightsProvider>
              <MotionConfig reducedMotion="user">
                <TooltipProvider>{children}</TooltipProvider>
              </MotionConfig>
            </InsightsProvider>
          </AuthProvider>
        </MarketProvider>
      </ThemeProvider>
    </QueryClientProvider>
  );
}
