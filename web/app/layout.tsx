import type { Metadata } from "next";
import "./globals.css";

const SITE = "https://1hat-triage-rag.vercel.app";
const TITLE = "Emergency care, quoted";
const DESCRIPTION =
  "Ask a question about emergency assessment or triage and get the WHO guidance quoted back, with the document, section and page it came from. Refuses what the corpus does not cover.";
const IMAGE = `${SITE}/og.jpg`;

export const metadata: Metadata = {
  metadataBase: new URL(SITE),
  title: TITLE,
  description: DESCRIPTION,
  openGraph: {
    type: "website",
    url: SITE,
    siteName: TITLE,
    title: TITLE,
    description: DESCRIPTION,
    images: [
      {
        url: IMAGE,
        width: 1200,
        height: 630,
        alt: "The Emergency care, quoted page: a question, a cited answer and the source passages.",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: TITLE,
    description: DESCRIPTION,
    images: [IMAGE],
  },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
