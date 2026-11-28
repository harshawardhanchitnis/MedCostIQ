import type { Metadata } from "next";
import { BatchClient } from "./client";

export const metadata: Metadata = {
  title: "Batch underwriting",
  description: "Actuarial batch census underwriting.",
};

export default function Page() {
  return <BatchClient />;
}
