import type { Metadata } from "next";
import { RegisterClient } from "./client";

export const metadata: Metadata = {
  title: "Create account",
  description: "Create a MedCostIQ account.",
};

export default function Page() {
  return <RegisterClient />;
}
