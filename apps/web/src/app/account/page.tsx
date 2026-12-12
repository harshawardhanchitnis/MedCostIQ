import type { Metadata } from "next";
import { AccountClient } from "./client";

export const metadata: Metadata = {
  title: "Your account",
  description: "Change your MedCostIQ password.",
};

export default function Page() {
  return <AccountClient />;
}
