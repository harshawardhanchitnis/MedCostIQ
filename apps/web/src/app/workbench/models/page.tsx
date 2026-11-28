import type { Metadata } from "next";
import { ModelsClient } from "./client";

export const metadata: Metadata = {
  title: "Model registry",
  description: "Model registry, benchmark lift and calibration lab.",
};

export default function Page() {
  return <ModelsClient />;
}
