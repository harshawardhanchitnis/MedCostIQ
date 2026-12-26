import { describe, expect, it } from "vitest";
import { safeNextPath } from "./utils";

describe("safeNextPath", () => {
  it.each([
    ["/estimator", "/estimator"],
    ["/plans?market=IN&tier=GOLD", "/plans?market=IN&tier=GOLD"],
    ["/workbench/batch#jobs", "/workbench/batch#jobs"],
    ["/a/../scenarios", "/scenarios"],
  ])("keeps the on-site path %j", (raw, expected) => {
    expect(safeNextPath(raw)).toBe(expected);
  });

  it.each([
    null,
    "",
    "estimator",
    "https://example.org/x",
    "//example.org/x",
    "/\\example.org/x",
    "/\\/example.org",
    "\\\\example.org",
    "/\t/example.org",
    "/\n/example.org",
    "javascript:alert(1)",
    "/..//example.org",
    "/%2e%2e//example.org/x",
    "/./%2E%2E//example.org/x?y=1",
  ])("falls back for %j, which could leave the site", (raw) => {
    expect(safeNextPath(raw)).toBe("/estimator");
    expect(safeNextPath(raw, "/plans")).toBe("/plans");
  });
});
