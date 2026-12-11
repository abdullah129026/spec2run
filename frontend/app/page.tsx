"use client";

import GenerationPanel from "@/components/GenerationPanel";
import PromptStudio from "@/components/PromptStudio";

export default function Home() {
  return (
    <main className="flex h-screen flex-col md:flex-row">
      <section className="h-[52%] w-full shrink-0 border-b border-line md:h-auto md:w-[420px] md:border-b-0 md:border-r">
        <PromptStudio />
      </section>
      <section className="min-h-0 min-w-0 flex-1">
        <GenerationPanel />
      </section>
    </main>
  );
}
