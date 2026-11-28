"use client";

import { BookOpenText, Search } from "lucide-react";
import { useEffect, useState } from "react";
import { EmptyState, ErrorState, LoadingBlock } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/primitives";
import { Dialog, DialogContent, DialogTrigger, Segmented, Select } from "@/components/ui/radix";
import { TBody, TD, TH, THead, TR, Table, TableWrap } from "@/components/ui/table";
import { useProcedures, useSpecialties } from "@/lib/api/hooks";
import { formatCurrency } from "@/lib/format";

type Zone = "ZONE_1" | "ZONE_2" | "ZONE_3";

/** Ayushman Bharat PM-JAY HBP 2022 procedure reference (public package rates by city tier). */
export function ProcedureModal({ defaultZone = "ZONE_1" }: { defaultZone?: Zone }) {
  const [q, setQ] = useState("");
  const [debounced, setDebounced] = useState("");
  const [zone, setZone] = useState<Zone>(defaultZone);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const t = setTimeout(() => setDebounced(q), 250);
    return () => clearTimeout(t);
  }, [q]);

  const [specialty, setSpecialty] = useState("ALL");
  const specialties = useSpecialties(open);
  const procedures = useProcedures(
    { q: debounced || undefined, city_tier: zone, specialty: specialty === "ALL" ? undefined : specialty, limit: 30 },
    open,
  );
  const tierKey = zone === "ZONE_1" ? "tier1_public_inr" : zone === "ZONE_2" ? "tier2_public_inr" : "tier3_public_inr";

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="outline" data-testid="pmjay-open">
          <BookOpenText /> Look up procedure prices
        </Button>
      </DialogTrigger>
      <DialogContent
        title="PM-JAY procedure prices"
        description="Government package rates (Ayushman Bharat PM-JAY HBP 2022) by city tier, next to a typical Tier-1 private hospital price. Use them to sanity-check a hospital stay."
        className="max-w-4xl"
      >
        <div className="flex flex-col gap-3 md:flex-row md:items-center">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted" aria-hidden />
            <Input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Search, e.g. angioplasty, knee, cataract"
              className="pl-9"
              aria-label="Search procedures"
            />
          </div>
          <Select
            value={specialty}
            onValueChange={setSpecialty}
            ariaLabel="Specialty"
            className="md:w-52"
            options={[{ value: "ALL", label: "All specialties" }, ...(specialties.data ?? []).map((s) => ({ value: s, label: s }))]}
          />
          <Segmented
            ariaLabel="City tier"
            value={zone}
            onChange={setZone}
            size="sm"
            options={[
              { value: "ZONE_1", label: "Tier 1" },
              { value: "ZONE_2", label: "Tier 2" },
              { value: "ZONE_3", label: "Tier 3" },
            ]}
          />
        </div>
        {procedures.isLoading ? (
          <LoadingBlock rows={5} />
        ) : procedures.isError ? (
          <ErrorState error={procedures.error} onRetry={() => void procedures.refetch()} />
        ) : (procedures.data ?? []).length === 0 ? (
          <EmptyState title="No procedures match">Try a shorter word, or pick All specialties.</EmptyState>
        ) : (
          <TableWrap className="max-h-[55vh] overflow-y-auto">
            <Table>
              <THead className="sticky top-0 bg-sheet">
                <TR>
                  <TH>Procedure</TH>
                  <TH>Specialty</TH>
                  <TH className="text-right">Government rate</TH>
                  <TH className="text-right">Typical private</TH>
                </TR>
              </THead>
              <TBody>
                {(procedures.data ?? []).map((p) => {
                  const pub = p[tierKey];
                  const priv = p.est_private_inr ?? pub * p.est_private_multiplier;
                  return (
                    <TR key={p.hbp_code}>
                      <TD className="max-w-[320px] whitespace-normal">
                        {p.procedure_name}
                        <span className="fig block text-[12px] text-muted">{p.hbp_code}</span>
                      </TD>
                      <TD className="text-[13px] text-muted">{p.specialty}</TD>
                      <TD className="fig text-right">{formatCurrency(pub, "IN")}</TD>
                      <TD className="fig text-right">
                        {formatCurrency(priv, "IN")}
                        <span className="block text-[12px] text-muted">{p.est_private_multiplier.toFixed(1)} times</span>
                      </TD>
                    </TR>
                  );
                })}
              </TBody>
            </Table>
          </TableWrap>
        )}
      </DialogContent>
    </Dialog>
  );
}
