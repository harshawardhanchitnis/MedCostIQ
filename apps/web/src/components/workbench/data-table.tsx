"use client";

import {
  type ColumnDef,
  type SortingState,
  flexRender,
  getCoreRowModel,
  getFilteredRowModel,
  getPaginationRowModel,
  getSortedRowModel,
  useReactTable,
} from "@tanstack/react-table";
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronLeft, ChevronRight, Search } from "lucide-react";
import { useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/primitives";
import { TBody, TD, TH, THead, TR, Table, TableWrap } from "@/components/ui/table";
import type { Market } from "@/lib/api/types";
import { formatCurrency, formatNumber } from "@/lib/format";

const MONEY_COLS = /(cost|expected|premium|p10|p50|p80|p90|spend|claims|_exp$|amount)/i;

/** Sortable, filterable, paginated table over CSV rows (TanStack Table v8). */
export function CsvTable({ header, rows, market, pageSize = 15 }: { header: string[]; rows: string[][]; market: Market; pageSize?: number }) {
  const [sorting, setSorting] = useState<SortingState>([]);
  const [filter, setFilter] = useState("");
  const data = useMemo(
    () =>
      rows.map((r) => {
        const o: Record<string, string | number> = {};
        header.forEach((h, i) => {
          const raw = r[i] ?? "";
          const n = Number(raw);
          o[h] = raw !== "" && Number.isFinite(n) && !/^0\d/.test(raw) ? n : raw;
        });
        return o;
      }),
    [header, rows],
  );
  const columns = useMemo<ColumnDef<Record<string, string | number>>[]>(
    () =>
      header.map((h) => ({
        accessorKey: h,
        header: h.replace(/_/g, " "),
        cell: (ctx) => {
          const v = ctx.getValue<string | number>();
          if (typeof v === "number" && MONEY_COLS.test(h)) return <span className="fig">{formatCurrency(v, market)}</span>;
          if (typeof v === "number") return <span className="fig">{formatNumber(v, market, Number.isInteger(v) ? 0 : 2)}</span>;
          return v;
        },
      })),
    [header, market],
  );
  const table = useReactTable({
    data,
    columns,
    state: { sorting, globalFilter: filter },
    onSortingChange: setSorting,
    onGlobalFilterChange: setFilter,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    getPaginationRowModel: getPaginationRowModel(),
    initialState: { pagination: { pageSize } },
  });

  return (
    <div className="space-y-4" data-testid="csv-table">
      <div className="relative max-w-xs">
        <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted" aria-hidden />
        <Input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter rows" aria-label="Filter rows" className="pl-9" />
      </div>
      <TableWrap>
        <Table className="text-sm">
          <THead>
            {table.getHeaderGroups().map((hg) => (
              <TR key={hg.id}>
                {hg.headers.map((h) => {
                  const dir = h.column.getIsSorted();
                  const Icon = dir === "asc" ? ArrowUp : dir === "desc" ? ArrowDown : ArrowUpDown;
                  return (
                    <TH key={h.id} aria-sort={dir === "asc" ? "ascending" : dir === "desc" ? "descending" : "none"}>
                      <button type="button" className="inline-flex items-center gap-1 hover:text-ink" onClick={h.column.getToggleSortingHandler()}>
                        {flexRender(h.column.columnDef.header, h.getContext())}
                        <Icon className={dir ? "size-3.5 text-ink" : "size-3 opacity-50"} aria-hidden />
                      </button>
                    </TH>
                  );
                })}
              </TR>
            ))}
          </THead>
          <TBody>
            {table.getRowModel().rows.map((r) => (
              <TR key={r.id}>
                {r.getVisibleCells().map((c) => (
                  <TD key={c.id}>{flexRender(c.column.columnDef.cell, c.getContext())}</TD>
                ))}
              </TR>
            ))}
          </TBody>
        </Table>
      </TableWrap>
      <div className="flex items-center justify-between text-sm">
        <span className="text-muted">
          <span className="fig">{table.getFilteredRowModel().rows.length.toLocaleString()}</span> rows, page{" "}
          <span className="fig">{table.getState().pagination.pageIndex + 1}</span> of <span className="fig">{Math.max(1, table.getPageCount())}</span>
        </span>
        <div className="flex gap-2">
          <Button size="sm" variant="secondary" onClick={() => table.previousPage()} disabled={!table.getCanPreviousPage()} aria-label="Previous page">
            <ChevronLeft />
          </Button>
          <Button size="sm" variant="secondary" onClick={() => table.nextPage()} disabled={!table.getCanNextPage()} aria-label="Next page">
            <ChevronRight />
          </Button>
        </div>
      </div>
    </div>
  );
}
