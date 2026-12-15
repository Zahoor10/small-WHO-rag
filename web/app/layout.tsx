import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Emergency care, quoted",
  description:
    "Retrieval over WHO emergency-care and triage guidance, with page-level citations.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
