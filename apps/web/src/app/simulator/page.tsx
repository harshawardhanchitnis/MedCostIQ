import type { Metadata } from "next";
import { SimulatorClient } from "./client";

export const metadata: Metadata = {
  title: "What-if simulator",
  description: "Counterfactual what-if lab for lifestyle, chronic-condition and care-choice levers.",
};

export default function Page() {
  return <SimulatorClient />;
}
