import { NextRequest } from "next/server";
import { describe, expect, it } from "vitest";
import robots from "./app/robots";
import { buildCsp, config, middleware } from "./middleware";

function scriptSrc(csp: string): string {
  return csp.split(";").map((d) => d.trim()).find((d) => d.startsWith("script-src")) ?? "";
}

describe("CSP middleware", () => {
  it("sets a per-request nonce CSP without 'unsafe-inline' for scripts", () => {
    const a = middleware(new NextRequest("http://localhost:3000/estimator"));
    const b = middleware(new NextRequest("http://localhost:3000/estimator"));
    const csp = a.headers.get("content-security-policy") ?? "";
    expect(scriptSrc(csp)).toMatch(/^script-src 'self' 'nonce-[A-Za-z0-9+/=]+' 'strict-dynamic'/);
    expect(scriptSrc(csp)).not.toContain("unsafe-inline");
    expect(csp).toContain("frame-ancestors 'none'");
    expect(csp).toContain("object-src 'none'");
    expect(csp).not.toBe(b.headers.get("content-security-policy"));
    // the nonce is forwarded to the app (request header override) so Next and the layout can stamp scripts
    expect(a.headers.get("x-middleware-request-x-nonce")).toBe(/'nonce-([^']+)'/.exec(csp)?.[1]);
  });

  it("allows eval only in development", () => {
    expect(scriptSrc(buildCsp("n", true))).toContain("'unsafe-eval'");
    expect(scriptSrc(buildCsp("n", false))).not.toContain("'unsafe-eval'");
  });

  it("does not run on the API proxy or static assets", () => {
    const re = new RegExp(`^${config.matcher[0]?.source ?? ""}$`);
    expect(re.test("/estimator")).toBe(true);
    expect(re.test("/")).toBe(true);
    expect(re.test("/api/v1/auth/login")).toBe(false);
    expect(re.test("/_next/static/chunks/main.js")).toBe(false);
    expect(re.test("/robots.txt")).toBe(false);
  });
});

describe("robots.txt", () => {
  it("keeps crawlers off the API proxy and signed-in areas", () => {
    const rules = robots().rules;
    const rule = Array.isArray(rules) ? rules[0] : rules;
    expect(rule?.disallow).toEqual(expect.arrayContaining(["/api/", "/admin", "/workbench"]));
  });
});
