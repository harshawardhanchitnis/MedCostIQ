import type { Metadata } from "next";
import { ScenariosClient } from "./client";

export const metadata: Metadata = {
  title: "Scenarios & household",
  description: "Saved scenarios and household / family-floater bundler.",
};

export default function Page() {
  return <ScenariosClient />;
}
