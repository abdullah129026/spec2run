"use client";

import { useEffect, useState } from "react";
import { pushToGithub } from "@/lib/api";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

interface Props {
  spec: Record<string, unknown>;
  auth: boolean;
  defaultRepo: string;
  onClose: () => void;
}

export default function GithubDialog({ spec, auth, defaultRepo, onClose }: Props) {
  const [repo, setRepo] = useState(defaultRepo);
  const [token, setToken] = useState("");
  const [description, setDescription] = useState("");
  const [isPrivate, setIsPrivate] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<{ repo: string; url: string } | null>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!repo.trim() || !token.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      const r = await pushToGithub(
        spec,
        token.trim(),
        repo.trim(),
        description.trim(),
        isPrivate,
        auth,
      );
      setResult(r);
      setToken(""); // don't linger in memory longer than the request
    } catch (err) {
      setError(err instanceof Error ? err.message : "push failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Push to GitHub"
    >
      <div
        className="w-full max-w-md rounded-lg border border-line-2 bg-surface/95 shadow-xl backdrop-blur-md animate-fade-in p-5"
        onClick={(e) => e.stopPropagation()}
      >
        {result ? (
          <div>
            <p className="text-sm font-medium text-ink">Pushed to GitHub</p>
            <p className="mt-2 font-mono text-xs text-ink-dim">{result.repo}</p>
            <a
              href={result.url}
              target="_blank"
              rel="noreferrer"
              className={buttonVariants({ variant: "primary", className: "mt-3" })}
            >
              Open repository
            </a>
            <Button type="button" variant="outline" onClick={onClose} className="ml-2">
              Close
            </Button>
          </div>
        ) : (
          <form onSubmit={submit}>
            <p className="text-sm font-medium text-ink">Push to GitHub</p>
            <p className="mt-1 text-xs leading-relaxed text-ink-faint">
              Creates a repo under your account and pushes the generated
              service. Your token is sent to the backend for this request
              only — it is never stored or logged.
            </p>

            <label className="mt-4 block">
              <span className="mb-1 block text-xs text-ink-dim">
                Repository name
              </span>
              <Input
                value={repo}
                onChange={(e) => setRepo(e.target.value)}
                pattern="[A-Za-z0-9._-]+"
                title="Letters, numbers, dots, dashes, underscores"
                required
                maxLength={100}
                autoFocus
                className="font-mono text-xs"
              />
            </label>

            <label className="mt-3 block">
              <span className="mb-1 block text-xs text-ink-dim">
                Personal access token{" "}
                <span className="text-ink-faint">(classic, repo scope)</span>
              </span>
              <Input
                type="password"
                value={token}
                onChange={(e) => setToken(e.target.value)}
                required
                autoComplete="off"
                placeholder="ghp_…"
                className="font-mono text-xs"
              />
            </label>

            <label className="mt-3 block">
              <span className="mb-1 block text-xs text-ink-dim">
                Description <span className="text-ink-faint">(optional)</span>
              </span>
              <Input
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                maxLength={300}
                className="text-xs"
              />
            </label>

            <label className="mt-3 flex cursor-pointer items-center gap-2 text-xs text-ink-dim">
              <input
                type="checkbox"
                checked={isPrivate}
                onChange={(e) => setIsPrivate(e.target.checked)}
                className="accent-accent"
              />
              Private repository
            </label>

            {error && (
              <p
                role="alert"
                className="mt-3 rounded-md border border-danger/40 bg-danger/10 p-2 text-xs leading-relaxed text-danger"
              >
                {error}
              </p>
            )}

            <div className="mt-4 flex justify-end gap-2">
              <Button type="button" variant="outline" onClick={onClose}>
                Cancel
              </Button>
              <Button type="submit" loading={busy} disabled={!repo.trim() || !token.trim()}>
                {busy ? "Pushing…" : "Push"}
              </Button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
