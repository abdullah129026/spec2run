"use client";

import { useEffect, useRef, useState } from "react";
import { FileUp, X } from "lucide-react";
import { importSpec } from "@/lib/api";
import { useSpec2RunStore } from "@/lib/store";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

export default function ImportDialog({ onClose }: { onClose: () => void }) {
  const [mode, setMode] = useState<"url" | "paste">("url");
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const addVersion = useSpec2RunStore((s) => s.addVersion);
  const setStatus = useSpec2RunStore((s) => s.setStatus);
  const inputRef = useRef<HTMLInputElement>(null);
  const textRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    (mode === "url" ? inputRef : textRef).current?.focus();
  }, [mode]);

  async function submit() {
    const trimmed = value.trim();
    if (!trimmed || busy) return;
    setBusy(true);
    setError(null);
    try {
      const spec = await importSpec(
        mode === "url" ? { url: trimmed } : { content: trimmed },
      );
      addVersion(mode === "url" ? `Imported from URL` : `Imported document`, spec);
      setStatus("done");
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "import failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      onClick={onClose}
      role="presentation"
    >
      <div
        className="w-full max-w-lg rounded-lg border border-line-2 bg-surface/95 shadow-xl backdrop-blur-md animate-fade-in p-5"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-label="Import OpenAPI document"
      >
        <div className="mb-4 flex items-center justify-between">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-ink">
            <FileUp size={16} className="text-ink-dim" />
            Import an OpenAPI document
          </h2>
          <Button type="button" variant="ghost" size="icon" onClick={onClose} aria-label="Close import dialog" className="h-8 w-8 text-ink-faint hover:text-ink">
            <X size={16} />
          </Button>
        </div>

        <div className="mb-3 flex gap-1 rounded-md bg-elevated p-1 text-xs">
          {(["url", "paste"] as const).map((m) => (
            <button
              key={m}
              type="button"
              onClick={() => setMode(m)}
              className={`flex-1 rounded px-3 py-1.5 transition-colors ${
                mode === m
                  ? "bg-surface text-ink shadow-sm"
                  : "text-ink-faint hover:text-ink-dim"
              }`}
            >
              {m === "url" ? "From URL" : "Paste JSON/YAML"}
            </button>
          ))}
        </div>

        {mode === "url" ? (
          <Input
            ref={inputRef}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") submit();
            }}
            placeholder="https://petstore.swagger.io/v2/swagger.json"
            aria-label="OpenAPI document URL"
            spellCheck={false}
            className="font-mono text-xs"
          />
        ) : (
          <textarea
            ref={textRef}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder='{"openapi": "3.0.0", ...}'
            aria-label="OpenAPI document JSON or YAML"
            rows={8}
            spellCheck={false}
            className="w-full rounded-md border border-line bg-surface p-2.5 font-mono text-xs text-ink outline-none placeholder:text-ink-faint focus:border-accent focus:ring-1 focus:ring-accent"
          />
        )}

        {error && (
          <p
            role="alert"
            className="mt-3 rounded-md border border-danger/40 bg-danger/10 p-2.5 text-xs leading-relaxed text-danger"
          >
            {error}
          </p>
        )}

        <div className="mt-4 flex justify-end gap-2">
          <Button type="button" variant="ghost" size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button type="button" size="sm" onClick={submit} loading={busy} disabled={!value.trim()}>
            {busy ? "Importing…" : "Import spec"}
          </Button>
        </div>
      </div>
    </div>
  );
}
