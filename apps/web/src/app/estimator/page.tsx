import type { Metadata } from "next";
import { EstimatorClient } from "./client";

export const metadata: Metadata = {
  title: "Cost estimator",
  description: "Dual-market actuarial cost estimator with conformal ranges and SHAP explanations.",
};

export default function Page() {
  return <EstimatorClient />;
}
