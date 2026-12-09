"use client";

import { useEffect, useMemo, useState } from "react";
import { FileDiff } from "lucide-react";
import { diffVersions, type DiffResult } from "@/lib/api";
import { useSpec2RunStore } from "@/lib/store";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";

function compact(v: unknown): string {
  const s = JSON.stringify(v);
  return s === undefined ? "—" : s.length > 120 ? s.slice(0, 120) + "…" : s;
}

function countDiff(diff: string): { added: number; removed: number } {
  let added = 0;
  let removed = 0;
  for (const line of diff.split("\n")) {
    if (line.startsWith("+++") || line.startsWith("---")) continue;
    if (line.startsWith("+")) added++;
    else if (line.startsWith("-")) removed++;
  }
  return { added, removed };
}

function DiffLine({ line }: { line: string }) {
  let cls = "text-ink-faint";
  if (line.startsWith("+++") || line.startsWith("---")) cls = "text-ink-faint";
  else if (line.startsWith("@@")) cls = "text-accent-deep";
  else if (line.startsWith("+")) cls = "bg-ok/10 text-ok";
  else if (line.startsWith("-")) cls = "bg-danger/10 text-danger";
  // Header lines are shown in full: stripping their marker turned
  // "+++ b/app.py" into "++ b/app.py". Only content lines drop the
  // +/- marker, which the gutter already shows.
  const isHeader =
    line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@");
  return (
    <div className={`whitespace-pre px-4 ${cls}`}>
      <span className="select-none opacity-40">
        {line.startsWith("+") && !line.startsWith("+++")
          ? "+"
          : line.startsWith("-") && !line.startsWith("---")
            ? "−"
            : " "}
      </span>{" "}
      {isHeader ? line : line.replace(/^[+-]/, "")}
    </div>
  );
}

export default function DiffTab() {
  const versions = useSpec2RunStore((s) => s.versions);
  const latest = versions[versions.length - 1];
  const [baseIdx, setBaseIdx] = useState(versions.length - 2);
  const [diff, setDiff] = useState<DiffResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [retryTick, setRetryTick] = useState(0);

  const base = versions[baseIdx];

  useEffect(() => {
    if (!base || !latest || base.id === latest.id) return;
    setLoading(true);
    setError(null);
    setDiff(null);
    diffVersions(base.spec, latest.spec)
      .then(setDiff)
      .catch((e) =>
        setError(e instanceof Error ? e.message : "failed to compute the diff"),
      )
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [base?.id, latest?.id, retryTick]);

  const fileEntries = useMemo(
    () =>
      diff
        ? Object.entries(diff.file_diffs).map(([path, d]) => ({
            path,
            diff: d,
            ...countDiff(d),
          }))
        : [],
    [diff],
  );

  if (versions.length < 2) return null;

  const empty =
    diff &&
    diff.spec_changes.length === 0 &&
    Object.keys(diff.file_diffs).length === 0;

  return (
    <div className="flex h-full flex-col overflow-y-auto">
      <div className="flex items-center gap-2 border-b border-line px-4 py-2.5">
        <span className="text-xs text-ink-faint">Compare</span>
        <select
          value={baseIdx}
          onChange={(e) => setBaseIdx(Number(e.target.value))}
          aria-label="Base version"
          className="rounded-md border border-line bg-surface px-2 py-1 font-mono text-xs text-ink outline-none focus:border-accent"
        >
          {versions.slice(0, -1).map((v, i) => (
            <option key={v.id} value={i}>
              v{v.id} — {v.label}
            </option>
          ))}
        </select>
        <span className="text-xs text-ink-faint">←</span>
        <span className="rounded-md border border-accent/40 bg-accent-tint px-2 py-1 font-mono text-xs text-accent-deep">
          v{latest.id} — {latest.label}
        </span>
      </div>

      {loading && (
        <div aria-hidden className="flex flex-col gap-3 p-6">
          <Skeleton className="h-6 w-1/4" />
          <Skeleton className="h-24" />
          <Skeleton className="h-24" />
        </div>
      )}

      {error && (
        <div className="flex flex-1 items-center justify-center p-8" role="alert">
          <div className="max-w-sm rounded-md border border-danger/40 bg-danger/10 p-4 text-center">
            <p className="text-sm font-medium text-danger">Diff failed</p>
            <p className="mt-1 text-xs leading-relaxed text-danger/80">{error}</p>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              className="mt-3"
              onClick={() => setRetryTick((t) => t + 1)}
            >
              Retry
            </Button>
          </div>
        </div>
      )}

      {!loading && !error && empty && (
        <div className="flex flex-1 items-center justify-center p-8">
          <p className="max-w-sm text-center text-sm text-ink-faint">
            No changes between v{base?.id} and v{latest.id} — the specs and
            rendered files are identical.
          </p>
        </div>
      )}

      {!loading && !error && diff && !empty && (
        <div className="p-4">
          {diff.spec_changes.length > 0 && (
            <section aria-label="Spec changes">
              <h2 className="mb-2 text-xs font-medium uppercase tracking-wide text-ink-faint">
                Spec changes ({diff.spec_changes.length})
              </h2>
              <ul className="mb-6 overflow-hidden rounded-md border border-line">
                {diff.spec_changes.map((c, i) => {
                  const kind =
                    c.old_value === null
                      ? "added"
                      : c.new_value === null
                        ? "removed"
                        : "changed";
                  const color =
                    kind === "added"
                      ? "text-ok"
                      : kind === "removed"
                        ? "text-danger"
                        : "text-warn";
                  return (
                    <li
                      key={i}
                      className="border-b border-line/60 px-3 py-2 last:border-0"
                    >
                      <span className={`mr-2 text-[10px] font-medium uppercase ${color}`}>
                        {kind}
                      </span>
                      <code className="font-mono text-xs text-ink">
                        {c.path}
                      </code>
                      <div className="mt-1 font-mono text-[11px] leading-relaxed">
                        {c.old_value !== null && (
                          <span className="text-danger/80">
                            − {compact(c.old_value)}
                          </span>
                        )}
                        {c.new_value !== null && (
                          <span className="block text-ok/80">
                            + {compact(c.new_value)}
                          </span>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ul>
            </section>
          )}

          <section aria-label="File changes">
            <h2 className="mb-2 text-xs font-medium uppercase tracking-wide text-ink-faint">
              Files changed ({fileEntries.length})
            </h2>
            <div className="flex flex-col gap-4">
              {fileEntries.map(({ path, diff: d, added, removed }) => (
                <div
                  key={path}
                  className="overflow-hidden rounded-md border border-line"
                >
                  <div className="flex items-center gap-2 border-b border-line bg-elevated px-3 py-2">
                    <FileDiff size={14} className="shrink-0 text-ink-faint" />
                    <code className="font-mono text-xs text-ink">{path}</code>
                    <span className="ml-auto font-mono text-[11px]">
                      <span className="text-ok">+{added}</span>{" "}
                      <span className="text-danger">−{removed}</span>
                    </span>
                  </div>
                  <div className="overflow-x-auto py-2 font-mono text-[12px] leading-5">
                    {d.split("\n").map((line, i) => (
                      <DiffLine key={i} line={line} />
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
