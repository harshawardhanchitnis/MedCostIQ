import type { Metadata } from "next";
import { LoginClient } from "./client";

export const metadata: Metadata = {
  title: "Sign in",
  description: "Sign in to MedCostIQ.",
};

export default function Page() {
  return <LoginClient />;
}
