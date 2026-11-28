import type { Inputs, ModeSpec } from "@/lib/api/types";
import { defaultInputs } from "@/lib/modes";

export function buildModeDefaults(spec: ModeSpec): Inputs {
  return defaultInputs(spec);
}
