"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Info } from "lucide-react";
import { useMemo } from "react";
import { Controller, useForm, type Resolver } from "react-hook-form";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Input, Label } from "@/components/ui/primitives";
import { Select, Switch, Tip } from "@/components/ui/radix";
import type { FeatureSpec, FeatureValue, Inputs, ModeSpec } from "@/lib/api/types";
import { GROUP_LABELS, groupFeatures } from "@/lib/modes";

/** Build a Zod schema from the mode's feature schema (min/max/categories/nullable). */
export function buildSchema(spec: ModeSpec) {
  const shape: Record<string, z.ZodType> = {};
  for (const f of spec.features) {
    if (f.kind === "boolean") {
      shape[f.name] = z.boolean();
    } else if (f.kind === "categorical") {
      const cats = (f.categories ?? []) as [string, ...string[]];
      shape[f.name] = z.enum(cats, { message: `Choose a ${f.label.toLowerCase()}` });
    } else {
      let n = z.number({ message: `Enter a number for ${f.label.toLowerCase()}` });
      if (f.kind === "integer") n = n.int(`${f.label} must be a whole number`);
      if (f.min !== null && f.min !== undefined) n = n.min(f.min, `${f.label} must be ${f.min} or more`);
      if (f.max !== null && f.max !== undefined) n = n.max(f.max, `${f.label} must be ${f.max} or less`);
      shape[f.name] = f.nullable ? n.nullable() : n;
    }
  }
  return z.object(shape);
}

type FormApi = ReturnType<typeof useForm<Inputs>>;

function HelpTip({ feat }: { feat: FeatureSpec }) {
  if (!feat.help) return null;
  return (
    <Tip content={feat.help}>
      <button type="button" className="text-muted hover:text-ink" aria-label={`About ${feat.label}`}>
        <Info className="size-3.5" />
      </button>
    </Tip>
  );
}

function ValueField({ feat, form, error }: { feat: FeatureSpec; form: FormApi; error?: string }) {
  const id = `f-${feat.name}`;
  const label = (
    <Label htmlFor={id} className="flex items-center gap-1">
      {feat.label}
      <HelpTip feat={feat} />
    </Label>
  );

  if (feat.kind === "categorical") {
    const options = (feat.categories ?? []).map((c, i) => ({ value: c, label: feat.category_labels?.[i] ?? c }));
    return (
      <div className="space-y-1.5">
        {label}
        <Controller
          control={form.control}
          name={feat.name}
          render={({ field }) => (
            <Select
              id={id}
              value={String(field.value ?? "")}
              onValueChange={field.onChange}
              options={options}
              ariaLabel={feat.label}
              testId={`field-${feat.name}`}
            />
          )}
        />
        {error ? <p className="text-[13px] font-semibold text-up">{error}</p> : null}
      </div>
    );
  }

  return (
    <div className="space-y-1.5">
      {label}
      <Input
        id={id}
        type="number"
        inputMode="decimal"
        step={feat.kind === "integer" ? 1 : 0.1}
        min={feat.min ?? undefined}
        max={feat.max ?? undefined}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-err` : undefined}
        data-testid={`field-${feat.name}`}
        className="fig"
        {...form.register(feat.name, {
          setValueAs: (v: unknown) => {
            if (v === "" || v === null || v === undefined) return feat.nullable ? null : Number.NaN;
            return typeof v === "number" ? v : Number(v);
          },
        })}
      />
      {error ? (
        <p id={`${id}-err`} className="text-[13px] font-semibold text-up">
          {error}
        </p>
      ) : null}
    </div>
  );
}

function YesNoField({ feat, form }: { feat: FeatureSpec; form: FormApi }) {
  const id = `f-${feat.name}`;
  return (
    <div className="flex min-h-11 items-center justify-between gap-3 border-b border-rule py-1.5">
      <span className="flex items-center gap-1 text-[15px]">
        <label htmlFor={id} className="cursor-pointer">
          {feat.label}
        </label>
        <HelpTip feat={feat} />
      </span>
      <Controller
        control={form.control}
        name={feat.name}
        render={({ field }) => <Switch id={id} checked={Boolean(field.value)} onCheckedChange={field.onChange} data-testid={`field-${feat.name}`} />}
      />
    </div>
  );
}

export function ModeForm({
  spec,
  defaultValues,
  onSubmit,
  submitting,
  submitLabel = "Estimate my cost",
  hideGroups,
}: {
  spec: ModeSpec;
  defaultValues: Inputs;
  onSubmit: (values: Inputs) => void;
  submitting?: boolean;
  submitLabel?: string;
  compact?: boolean;
  hideGroups?: string[];
}) {
  const schema = useMemo(() => buildSchema(spec), [spec]);
  const form = useForm<Inputs>({
    resolver: zodResolver(schema) as unknown as Resolver<Inputs>,
    defaultValues,
    mode: "onBlur",
  });
  const groups = groupFeatures(spec).filter((g) => !hideGroups?.includes(g.group));

  return (
    <form
      noValidate
      onSubmit={form.handleSubmit((v) => onSubmit(v as Inputs))}
      className="@container space-y-7"
      aria-label={`${spec.title} inputs`}
      data-testid="mode-form"
    >
      {groups.map((g) => {
        const values = g.features.filter((f) => f.kind !== "boolean");
        const flags = g.features.filter((f) => f.kind === "boolean");
        return (
          <fieldset key={g.group} className="space-y-3">
            <legend className="mb-3 font-display text-[1.05rem] font-[650] [font-stretch:88%]">{GROUP_LABELS[g.group] ?? g.group}</legend>
            {values.length > 0 ? (
              <div className="grid grid-cols-1 gap-x-4 gap-y-4 @[18rem]:grid-cols-2">
                {values.map((feat) => {
                  const err = form.formState.errors[feat.name]?.message;
                  return <ValueField key={feat.name} feat={feat} form={form} error={typeof err === "string" ? err : undefined} />;
                })}
              </div>
            ) : null}
            {flags.length > 0 ? (
              <div className="grid grid-cols-1 gap-x-6 @[34rem]:grid-cols-2">
                {flags.map((feat) => (
                  <YesNoField key={feat.name} feat={feat} form={form} />
                ))}
              </div>
            ) : null}
          </fieldset>
        );
      })}
      <Button type="submit" className="w-full" size="lg" disabled={submitting} data-testid="estimate-submit">
        {submitting ? "Calculating…" : submitLabel}
      </Button>
    </form>
  );
}

export function normaliseInputs(spec: ModeSpec, values: Record<string, unknown>): Inputs {
  const out: Inputs = {};
  for (const f of spec.features) {
    const v = values[f.name];
    out[f.name] = (v === undefined ? f.default : v) as FeatureValue;
  }
  return out;
}
