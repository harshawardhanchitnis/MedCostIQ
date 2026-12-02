import type { MetadataRoute } from "next";

/** /robots.txt: public pages may be crawled; the API proxy and signed-in areas may not. */
export default function robots(): MetadataRoute.Robots {
  return {
    rules: [
      {
        userAgent: "*",
        allow: "/",
        disallow: ["/api/", "/admin", "/workbench", "/scenarios", "/login", "/register"],
      },
    ],
  };
}
