import { NextResponse, type NextRequest } from "next/server";

/**
 * Per-request nonce-based Content-Security-Policy for HTML pages.
 *
 * Scripts run only with this response's nonce ('strict-dynamic' lets those scripts load Next's chunks), so an
 * injected <script> or inline handler is blocked; there is no 'unsafe-inline' for scripts. Next reads the nonce from
 * the request's CSP header and stamps it on its own inline scripts; the root layout stamps the theme script.
 * Styles keep 'unsafe-inline': React style attributes and next/font need it, and styles cannot run code.
 */
export function buildCsp(nonce: string, dev: boolean): string {
  return [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${dev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    `connect-src 'self'${dev ? " ws: wss:" : ""}`,
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "object-src 'none'",
  ].join("; ");
}

export function middleware(request: NextRequest) {
  const nonce = btoa(crypto.randomUUID());
  const csp = buildCsp(nonce, process.env.NODE_ENV !== "production");
  const headers = new Headers(request.headers);
  headers.set("x-nonce", nonce);
  headers.set("Content-Security-Policy", csp);
  const response = NextResponse.next({ request: { headers } });
  response.headers.set("Content-Security-Policy", csp);
  return response;
}

export const config = {
  matcher: [
    {
      // pages only: not the API proxy, static assets, the icon or robots.txt, and not prefetches
      source: "/((?!api/|_next/static|_next/image|icon|favicon.ico|robots.txt|templates/).*)",
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
  ],
};
