import type { Metadata } from "next";
import { PlansClient } from "./client";

export const metadata: Metadata = {
  title: "Plan optimizer",
  description: "Country-native health plan total-cost-of-ownership optimizer (ACA and IRDAI).",
};

export default function Page() {
  return <PlansClient />;
}
