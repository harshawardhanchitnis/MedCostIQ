import { describe, expect, it, vi } from "vitest";
import type { SSEEvent } from "@/lib/api/client";
import { followJobEvents, formatMegabytes, uploadProblem } from "./client";

describe("upload limits come from the API", () => {
  it("uses the published limit, not a hard-coded one", () => {
    const fiveMb = 5 * 1024 * 1024;
    expect(uploadProblem({ name: "census.csv", size: 6 * 1024 * 1024 }, fiveMb)).toBe(
      "That file is over 5 MB. Split it and upload the parts.",
    );
    expect(uploadProblem({ name: "census.csv", size: fiveMb }, fiveMb)).toBeNull();
    expect(uploadProblem({ name: "census.csv", size: 9 * 1024 * 1024 }, 10 * 1024 * 1024)).toBeNull();
  });

  it("still checks the extension while the limit is loading", () => {
    expect(uploadProblem({ name: "census.xlsx", size: 10 }, null)).toBe("Choose a .csv file.");
    expect(uploadProblem({ name: "census.csv", size: 50 * 1024 * 1024 }, null)).toBeNull();
  });

  it("formats sizes", () => {
    expect(formatMegabytes(5 * 1024 * 1024)).toBe("5 MB");
    expect(formatMegabytes(2.5 * 1024 * 1024)).toBe("2.5 MB");
  });
});

describe("followJobEvents", () => {
  it("opens a new stream after a reconnect event and stops after done", async () => {
    const scripts: SSEEvent[][] = [
      [{ event: "progress", data: '{"status":"RUNNING"}' }, { event: "reconnect", data: "{}" }],
      [{ event: "progress", data: '{"status":"COMPLETED"}' }, { event: "done", data: '{"status":"COMPLETED"}' }],
    ];
    const open = vi.fn(async (_path: string, onEvent: (e: SSEEvent) => void) => {
      for (const e of scripts.shift() ?? []) onEvent(e);
    });
    const seen: string[] = [];
    await followJobEvents("/batch/jobs/1/events", (e) => seen.push(e.event), new AbortController().signal, open);
    expect(open).toHaveBeenCalledTimes(2);
    expect(seen).toEqual(["progress", "progress", "done"]);
  });

  it("gives up after the stream budget", async () => {
    const open = vi.fn(async (_path: string, onEvent: (e: SSEEvent) => void) => onEvent({ event: "reconnect", data: "{}" }));
    await followJobEvents("/x", () => undefined, new AbortController().signal, open, 3);
    expect(open).toHaveBeenCalledTimes(3);
  });
});
