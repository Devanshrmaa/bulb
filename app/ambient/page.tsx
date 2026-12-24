import type { Metadata } from "next";
import AmbientSync from "./ambient-sync";

export const metadata: Metadata = {
  title: "Ambient Sync",
  description: "Your screen's colours, on your smart lights.",
};

export default function Page() {
  return <AmbientSync />;
}
