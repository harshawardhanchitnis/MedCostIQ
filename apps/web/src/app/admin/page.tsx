import type { Metadata } from "next";
import { AdminClient } from "./client";

export const metadata: Metadata = {
  title: "Admin",
  description: "User role management and audit trail.",
};

export default function Page() {
  return <AdminClient />;
}
