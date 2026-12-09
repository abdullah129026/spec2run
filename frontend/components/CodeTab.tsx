"use client";

import dynamic from "next/dynamic";
import { useEffect, useRef, useState } from "react";
import { Download, FileCode2, FileText, Github, RotateCcw } from "lucide-react";
import { downloadZip, generateCode } from "@/lib/api";
import { effectiveFiles, useSpec2RunStore } from "@/lib/store";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import FeedbackControl from "./FeedbackControl";
import GithubDialog from "./GithubDialog";

// Monaco follows the app theme: the editor is a surface, not a stage.
function useDarkTheme(): boolean {
  const [dark, setDark] = useState(false);
  useEffect(() => {
    const el = document.documentElement;
    const sync = () => setDark(el.classList.contains("dark"));
    sync();
    const obs = new MutationObserver(sync);
    obs.observe(el, { attributes: true, attributeFilter: ["class"] });
    return () => obs.disconnect();
  }, []);
  return dark;
}

const Editor = dynamic(() => import("@monaco-editor/react"), { ssr: false });

function languageFor(path: string): string {
  if (path.endsWith(".py")) return "python";
  if (path.endsWith(".md")) return "markdown";
  if (path.endsWith(".env.example")) return "ini";
  return "plaintext";
}

function iconFor(path: string) {
  const cls = "shrink-0 text-ink-faint";
  return path.endsWith(".py") ? (
    <FileCode2 size={14} className={cls} />
  ) : (
    <FileText size={14} className={cls} />
  );
}

function repoSlug(spec: Record<string, unknown>): string {
  const title = (spec.info as Record<string, unknown> | undefined)?.title;
  const slug = String(title ?? "spec2run-service")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return slug || "spec2run-service";
}

export default function CodeTab() {
  const versions = useSpec2RunStore((s) => s.versions);
  const spec = useSpec2RunStore((s) => s.spec);
  const prompt = useSpec2RunStore((s) => s.prompt);
  const auth = useSpec2RunStore((s) => s.auth);
  const setVersionFiles = useSpec2RunStore((s) => s.setVersionFiles);
  const setEditedFile = useSpec2RunStore((s) => s.setEditedFile);
  const resetEdits = useSpec2RunStore((s) => s.resetEdits);

  const dark = useDarkTheme();
  const version = versions[versions.length - 1];
  const [path, setPath] = useState("app.py");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [retryTick, setRetryTick] = useState(0);
  const [zipBusy, setZipBusy] = useState(false);
  const [zipError, setZipError] = useState<string | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [resetTick, setResetTick] = useState(0);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (!version || version.files || !spec || loading) return;
    setLoading(true);
    setError(null);
    generateCode(spec)
      .then((res) => {
        setVersionFiles(version.id, res.files);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "failed to load code"))
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [version?.id, spec, retryTick]);

  useEffect(
    () => () => {
      if (saveTimer.current) clearTimeout(saveTimer.current);
    },
    [],
  );

  if (!version || !spec) return null;
  const files = effectiveFiles(version);

  function scheduleSave(filePath: string, value: string) {
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => {
      setEditedFile(version.id, filePath, value);
    }, 500);
  }

  async function onDownload() {
    if (zipBusy) return;
    setZipBusy(true);
    setZipError(null);
    try {
      await downloadZip(spec as Record<string, unknown>, auth);
    } catch (e) {
      setZipError(e instanceof Error ? e.message : "download failed");
    } finally {
      setZipBusy(false);
    }
  }

  // What the feedback names as the prompt: the generation prompt when
  // there is one, otherwise the version label (an imported spec has no
  // prompt, but its generated service still deserves the control).
  const reportPrompt = prompt.trim() || version.label;

  const editedCount = Object.keys(version.edits).length;
  const fileNames = files ? Object.keys(files) : [];

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between border-b border-line px-4 py-2">
        <div className="flex items-center gap-2">
          <span className="font-mono text-xs text-ink-dim">{path}</span>
          {version.edits[path] !== undefined && (
            <Badge
              variant="warning"
              title="Edited locally in this editor only — downloads and pushes still render from the spec"
            >
              modified
            </Badge>
          )}
        </div>
        <div className="flex items-center gap-2">
          {editedCount > 0 && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => {
                resetEdits(version.id);
                setResetTick((t) => t + 1);
              }}
              title="Discard all local edits"
            >
              <RotateCcw size={12} />
              Reset
            </Button>
          )}
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={onDownload}
            disabled={zipBusy || !files}
            loading={zipBusy}
          >
            <Download size={12} />
            {zipBusy ? "Zipping…" : "Download ZIP"}
          </Button>
          <Button
            type="button"
            variant="primary"
            size="sm"
            onClick={() => setDialogOpen(true)}
            disabled={!files}
          >
            <Github size={12} />
            Push to GitHub
          </Button>
        </div>
      </div>

      {zipError && (
        <p
          role="alert"
          className="border-b border-line bg-danger/10 px-4 py-2 text-xs text-danger"
        >
          {zipError}
        </p>
      )}

      <div className="flex min-h-0 flex-1">
        <nav
          aria-label="Generated files"
          className="w-52 shrink-0 overflow-y-auto border-r border-line p-2"
        >
          {loading &&
            fileNames.length === 0 &&
            ["app.py", "requirements.txt", "README.md", ".env.example"].map(
              (f) => <Skeleton key={f} className="mb-1 h-8" />,
            )}
          {fileNames.map((f) => (
            <button
              key={f}
              type="button"
              onClick={() => setPath(f)}
              aria-current={path === f}
              className={`flex w-full items-center gap-2 rounded px-2 py-1.5 text-left font-mono text-xs ${
                path === f
                  ? "bg-elevated text-ink"
                  : "text-ink-faint hover:bg-elevated/60 hover:text-ink-dim"
              }`}
            >
              {iconFor(f)}
              <span className="min-w-0 flex-1 truncate">{f}</span>
              {version.edits[f] !== undefined && (
                <span
                  className="h-1.5 w-1.5 shrink-0 rounded-full bg-warn"
                  title="modified"
                />
              )}
            </button>
          ))}
        </nav>

        <div className="min-w-0 flex-1">
          {loading && !files && (
            <div aria-hidden className="flex h-full flex-col gap-2 p-4">
              <Skeleton className="h-4 w-2/3" />
              <Skeleton className="h-4 w-1/2" />
              <Skeleton className="h-4 w-3/4" />
              <Skeleton className="h-4 w-1/3" />
            </div>
          )}
          {error && (
            <div className="flex h-full items-center justify-center p-8" role="alert">
              <div className="max-w-sm rounded-md border border-danger/40 bg-danger/10 p-4 text-center">
                <p className="text-sm font-medium text-danger">
                  Code generation failed
                </p>
                <p className="mt-1 text-xs leading-relaxed text-danger/80">{error}</p>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  className="mt-3"
                  onClick={() => {
                    setError(null);
                    setRetryTick((t) => t + 1);
                  }}
                >
                  Retry
                </Button>
              </div>
            </div>
          )}
          {files && files[path] !== undefined && (
            <Editor
              key={`${path}-${resetTick}`}
              height="100%"
              language={languageFor(path)}
              defaultValue={files[path]}
              onChange={(v) => scheduleSave(path, v ?? "")}
              theme={dark ? "vs-dark" : "vs"}
              options={{
                minimap: { enabled: false },
                fontSize: 13,
                fontFamily: "'JetBrains Mono', ui-monospace, Menlo, monospace",
                padding: { top: 12 },
                scrollBeyondLastLine: false,
                renderLineHighlight: "line",
              }}
              loading={
                <div aria-hidden className="h-full animate-pulse bg-elevated" />
              }
            />
          )}
        </div>
      </div>

      {dialogOpen && (
        <GithubDialog
          spec={spec}
          auth={auth}
          defaultRepo={repoSlug(spec)}
          onClose={() => setDialogOpen(false)}
        />
      )}

      {/* Opt-in tester feedback on the generated service result. Only
          once the code exists, and only with something to report on. */}
      {files && reportPrompt && (
        <FeedbackControl
          prompt={reportPrompt}
          spec={spec as Record<string, unknown>}
        />
      )}
    </div>
  );
}
