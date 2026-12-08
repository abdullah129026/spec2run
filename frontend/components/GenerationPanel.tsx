"use client";

import { useState } from "react";
import { useSpec2RunStore } from "@/lib/store";
import CodeTab from "./CodeTab";
import DiffTab from "./DiffTab";
import SwaggerTab from "./SwaggerTab";
import { Skeleton } from "./ui/skeleton";

const TAB_EXAMPLES: Record<string, string> = {
  Swagger: "Create an API for a bookstore with books, authors, and orders.",
  Code: "A todo API with lists and items. Items have a title and a done flag.",
};

const TAB_NOTES: Record<string, string> = {
  Swagger: "The live API reference will appear here.",
  Code: "Editable generated code lands here — files, diffs, ZIP and GitHub push.",
};

export default function GenerationPanel() {
  const [tab, setTab] = useState("Swagger");
  const spec = useSpec2RunStore((s) => s.spec);
  const status = useSpec2RunStore((s) => s.status);
  const error = useSpec2RunStore((s) => s.error);
  const setPrompt = useSpec2RunStore((s) => s.setPrompt);
  const versions = useSpec2RunStore((s) => s.versions);

  // No Logs tab: nothing boots a sandbox from the frontend yet, so the
  // tab rendered a blank panel once a spec existed. It comes back when
  // sandbox logs are actually wired up.
  const tabs = ["Swagger", "Code"];
  if (versions.length > 1) tabs.push("Diff");
  if (!tabs.includes(tab)) setTab("Swagger");

  const hasContent = spec && status === "done";

  return (
    <div className="flex h-full flex-col">
      <div
        role="tablist"
        aria-label="Output views"
        className="flex gap-1 border-b border-line px-4"
      >
        {tabs.map((t) => (
          <button
            key={t}
            type="button"
            onClick={() => setTab(t)}
            aria-selected={tab === t}
            role="tab"
            className={`px-4 py-3 text-sm transition-colors ${
              tab === t
                ? "border-b-2 border-accent text-ink"
                : "text-ink-faint hover:text-ink"
            }`}
          >
            {t}
          </button>
        ))}
      </div>

      {(tab === "Swagger" || tab === "Code") && status === "loading" && (
        <div aria-hidden className="flex flex-col gap-3 p-6">
          <Skeleton className="h-8 w-1/3" />
          <Skeleton className="h-12" />
          <Skeleton className="h-12" />
          <Skeleton className="h-12 w-2/3" />
        </div>
      )}

      {status === "error" && error && tab !== "Diff" && (
        <div className="flex flex-1 items-center justify-center p-8" role="alert">
          <div className="max-w-sm rounded-md border border-danger/40 bg-danger/10 p-4 text-center">
            <p className="text-sm font-medium text-danger">Generation failed</p>
            <p className="mt-1 text-xs leading-relaxed text-danger">{error}</p>
          </div>
        </div>
      )}

      {tab === "Swagger" && hasContent && (
        <div className="min-h-0 flex-1 animate-fade-in">
          <SwaggerTab />
        </div>
      )}

      {tab === "Code" && hasContent && (
        <div className="min-h-0 flex-1 animate-fade-in">
          <CodeTab />
        </div>
      )}

      {tab === "Diff" && hasContent && (
        <div className="min-h-0 flex-1 animate-fade-in">
          <DiffTab />
        </div>
      )}

      {!hasContent && status === "idle" && (
        <div className="flex flex-1 items-center justify-center p-8">
          <div className="max-w-sm animate-fade-up text-center">
            <p className="text-sm leading-relaxed text-ink-faint">
              {TAB_NOTES[tab] ?? TAB_NOTES.Swagger}
            </p>
            <button
              type="button"
              onClick={() => setPrompt(TAB_EXAMPLES[tab] ?? TAB_EXAMPLES.Swagger)}
              className="mt-4 rounded-md border border-line p-3 text-left text-xs leading-relaxed text-ink-dim transition-colors hover:border-line-2 hover:text-ink"
            >
              {TAB_EXAMPLES[tab] ?? TAB_EXAMPLES.Swagger}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
