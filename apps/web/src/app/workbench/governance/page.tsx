import type { Metadata } from "next";
import { GovernanceClient } from "./client";

export const metadata: Metadata = {
  title: "Governance",
  description: "Fairness parity, drift and regulatory governance cards.",
};

export default function Page() {
  return <GovernanceClient />;
}
