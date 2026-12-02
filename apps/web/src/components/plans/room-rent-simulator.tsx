"use client";

import { ShieldCheck, TriangleAlert } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Figure, Label, Sheet, SheetHead, ToggleRow } from "@/components/ui/primitives";
import { Segmented, Select, Slider, Switch } from "@/components/ui/radix";
import { useRoomRentSimulation } from "@/lib/api/hooks";
import type { RoomRentRule, RoomRentSimRequest } from "@/lib/api/types";
import { formatCurrency, formatPercent } from "@/lib/format";
import { ROOM_RULE_LABEL, eligibleRoomCap, roomCategories, simulateRoomRent } from "@/lib/india-benefits";
import { IN_SUM_INSURED_TIERS } from "@/lib/market";

export interface RoomRentSimulatorProps {
  initialBill?: number;
  initialSumInsured?: number;
  initialRule?: RoomRentRule;
  initialRoomRent?: number;
  zone?: string;
}

const inr = (v: number) => formatCurrency(v, "IN");
const inrC = (v: number) => formatCurrency(v, "IN", { compact: true });
const ZONES = ["ZONE_1", "ZONE_2", "ZONE_3"] as const;

/** Settles on `value` once it has stopped changing for `ms` (slider drags send one request, not fifty). */
function useDebounced<T>(value: T, ms = 250): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

/**
 * IRDAI room-rent proportionate deduction simulator. Choosing a room above the eligible cap cuts every
 * associated charge (surgeon, OT, nursing, room) by the same ratio, while ICU, medicines, implants and
 * diagnostics stay exempt.
 *
 * The figures come from the API (POST /plans/india/room-rent-sim, debounced). While an answer for the current inputs
 * is on its way the panel shows the parity-tested local preview and says so.
 */
export function RoomRentSimulator({
  initialBill = 400000,
  initialSumInsured = 500000,
  initialRule = "PCT_SI_1",
  initialRoomRent = 10000,
  zone = "ZONE_1",
}: RoomRentSimulatorProps) {
  const [bill, setBill] = useState(initialBill);
  const [si, setSi] = useState(initialSumInsured);
  const [rule, setRule] = useState<RoomRentRule>(initialRule);
  const [room, setRoom] = useState(initialRoomRent);
  const [copay, setCopay] = useState(0);
  const [consumables, setConsumables] = useState(false);
  const [topup, setTopup] = useState(false);

  const request = useMemo<RoomRentSimRequest>(() => {
    const req: RoomRentSimRequest = {
      hospital_bill: bill,
      sum_insured: si,
      room_rent_rule: rule,
      availed_room_rent_per_day: room,
      copay_rate: copay,
      consumables_covered: consumables,
    };
    if (topup) {
      req.topup_sum_insured = 2500000;
      req.topup_deductible = si;
    }
    if ((ZONES as readonly string[]).includes(zone)) req.treatment_zone = zone as (typeof ZONES)[number];
    return req;
  }, [bill, si, rule, room, copay, consumables, topup, zone]);
  const preview = useMemo(() => simulateRoomRent(request, zone), [request, zone]);
  const settled = useDebounced(request);
  const server = useRoomRentSimulation(settled);
  const fromServer = server.data !== undefined && !server.isPlaceholderData && settled === request && !server.isError;
  const r = fromServer && server.data ? server.data : preview;
  const cap = fromServer && server.data?.room_rent_cap_per_day !== undefined ? server.data.room_rent_cap_per_day : eligibleRoomCap(rule, si, null, zone);
  const categories = useMemo(() => roomCategories(zone), [zone]);
  const insurerPays = r.base_payout + r.topup_payout;
  const segments = [
    { key: "base", label: "Base policy pays", value: r.base_payout, color: "var(--series-1)" },
    { key: "topup", label: "Super top-up pays", value: r.topup_payout, color: "var(--series-3)" },
    { key: "oop", label: "You pay", value: r.oop, color: "var(--up)" },
  ].filter((s) => s.value > 0.5);

  return (
    <Sheet data-testid="room-rent-sim" className="@container overflow-hidden">
      <SheetHead
        title="What a bigger hospital room really costs"
        description="Under IRDAI rules, a room above your policy's limit cuts the surgeon, operation theatre, nursing and room charges by the same ratio. ICU, medicines, implants and tests are exempt."
      />
      <div className="grid @3xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div className="space-y-6 p-5 @3xl:border-r @3xl:border-rule">
          <div className="space-y-1">
            <div className="flex items-baseline justify-between gap-2">
              <Label>Total hospital bill</Label>
              <span className="fig text-[15px] font-semibold" data-testid="rr-bill">
                {inr(bill)} <span className="font-normal text-muted">({inrC(bill)})</span>
              </span>
            </div>
            <Slider min={25000} max={3000000} step={25000} value={[bill]} onValueChange={([v]) => setBill(v ?? bill)} thumbLabel="Hospital bill" />
          </div>
          <div className="grid gap-3 @sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label>Sum Insured</Label>
              <Select
                value={String(si)}
                onValueChange={(v) => setSi(Number(v))}
                ariaLabel="Sum insured"
                testId="rr-si"
                options={IN_SUM_INSURED_TIERS.map((t) => ({ value: String(t), label: inrC(t) }))}
              />
            </div>
            <div className="space-y-1.5">
              <Label>Room-rent limit</Label>
              <Select
                value={rule}
                onValueChange={(v) => setRule(v as RoomRentRule)}
                ariaLabel="Room rent rule"
                testId="rr-rule"
                options={(Object.keys(ROOM_RULE_LABEL) as RoomRentRule[]).map((k) => ({ value: k, label: ROOM_RULE_LABEL[k] }))}
              />
            </div>
          </div>
          <div className="space-y-2">
            <div className="flex items-baseline justify-between gap-2">
              <Label>Room you choose, per day</Label>
              <span className="fig text-[15px] font-semibold">{inr(room)}</span>
            </div>
            <Segmented
              ariaLabel="Room category"
              size="sm"
              value={String(categories.find((c) => c.perDay === room)?.perDay ?? "custom")}
              onChange={(v) => {
                if (v !== "custom") setRoom(Number(v));
              }}
              options={categories.map((c) => ({ value: String(c.perDay), label: c.label, testId: `rr-room-${c.key}` }))}
            />
            <Slider min={1000} max={25000} step={500} value={[room]} onValueChange={([v]) => setRoom(v ?? room)} thumbLabel="Room rent per day" />
            <p className="text-sm text-muted">
              Your policy allows <span className="fig font-semibold text-ink">{cap === null ? "any room" : `${inr(cap)} a day`}</span>
            </p>
          </div>
          <div className="space-y-1.5">
            <Label>Co-pay</Label>
            <div>
              <Segmented
                ariaLabel="Co-pay"
                size="sm"
                value={String(copay)}
                onChange={(v) => setCopay(Number(v))}
                options={[
                  { value: "0", label: "None" },
                  { value: "0.1", label: "10%" },
                  { value: "0.2", label: "20%" },
                ]}
              />
            </div>
          </div>
          <div>
            <ToggleRow>
              Consumables rider
              <Switch checked={consumables} onCheckedChange={setConsumables} aria-label="Consumables covered" />
            </ToggleRow>
            <ToggleRow>
              Add a ₹25 L super top-up
              <Switch checked={topup} onCheckedChange={setTopup} aria-label="Add super top-up" data-testid="rr-topup" />
            </ToggleRow>
          </div>
        </div>

        <div className="space-y-6 border-t border-rule bg-sheet-2 p-5 @3xl:border-t-0" aria-busy={!fromServer}>
          <p className="text-[13px] text-muted" data-testid="rr-source" data-source={fromServer ? "server" : "preview"} aria-live="polite">
            {fromServer
              ? "Worked out by the MedCostIQ pricing engine."
              : server.isError
                ? "Preview only: the pricing engine could not be reached, so these figures are the local estimate."
                : "Preview: checking these figures with the pricing engine…"}
          </p>
          <div className="grid grid-cols-2 gap-x-5 gap-y-5">
            <Figure label="Share of charges paid" value={<span data-testid="rr-rho">{formatPercent(r.rho, 1)}</span>} />
            <Figure
              label="Cut for the bigger room"
              tone={r.proportionate_deduction_penalty_inr > 0 ? "bad" : undefined}
              value={<span data-testid="rr-penalty">{inr(r.proportionate_deduction_penalty_inr)}</span>}
            />
            <Figure label="Insurers pay" value={<span data-testid="rr-insurer">{inr(insurerPays)}</span>} />
            <Figure label="You pay" value={<span data-testid="rr-oop" className={r.oop > 0 ? "marked" : undefined}>{inr(r.oop)}</span>} />
          </div>

          <div className="space-y-2">
            <div className="flex h-3.5 w-full gap-[2px]" role="img" aria-label={`Insurers pay ${inr(insurerPays)}, you pay ${inr(r.oop)}`}>
              {segments.map((s) => (
                <div
                  key={s.key}
                  className="h-full first:rounded-l-[3px] last:rounded-r-[3px]"
                  style={{ flexGrow: s.value, flexBasis: 0, background: s.color }}
                />
              ))}
            </div>
            <ul className="flex flex-wrap gap-x-4 gap-y-1 text-[13px] text-ink-2">
              {segments.map((s) => (
                <li key={s.key} className="flex items-center gap-1.5">
                  <span className="size-2.5 rounded-[2px]" style={{ background: s.color }} aria-hidden />
                  {s.label} <span className="fig font-semibold text-ink">{inrC(s.value)}</span>
                </li>
              ))}
            </ul>
          </div>

          <dl className="grid grid-cols-[minmax(0,1fr)_auto] text-sm">
            {(
              [
                ["Charges tied to the room (55%)", r.s_assoc],
                ["Exempt charges (45%)", r.s_exempt],
                ["Consumables not covered", r.consumables_deduction_inr],
                ["Admissible claim", r.admissible],
                ["Co-pay", r.copay_inr],
              ] as const
            ).map(([k, v]) => (
              <div key={k} className="contents">
                <dt className="border-b border-rule py-1.5 text-ink-2">{k}</dt>
                <dd className="fig border-b border-rule py-1.5 text-right">{inr(v)}</dd>
              </div>
            ))}
            <dt className="py-1.5 text-ink-2">Above the Sum Insured</dt>
            <dd className="fig py-1.5 text-right" data-testid="rr-overflow">
              {inr(r.sum_insured_overflow_inr)}
            </dd>
          </dl>

          <ul className="space-y-1.5 text-sm">
            {r.explanation.map((e) => (
              <li key={e} className="flex gap-2">
                {e.includes("exceeds") || e.includes("not covered") ? (
                  <TriangleAlert className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden />
                ) : (
                  <ShieldCheck className="mt-0.5 size-4 shrink-0 text-down" aria-hidden />
                )}
                <span>{e}</span>
              </li>
            ))}
          </ul>
          {r.rho < 1 ? (
            <p className="border-l-[3px] border-up pl-3 text-[15px] font-semibold text-up">
              Picking a room within your limit would save {inr(r.proportionate_deduction_penalty_inr)}.
            </p>
          ) : null}
        </div>
      </div>
    </Sheet>
  );
}
