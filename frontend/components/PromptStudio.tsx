"use client";

import { useEffect, useState } from "react";
import { Check, Upload } from "lucide-react";
import {
  backendAlive,
  generateSpecEvents,
  patchSpec,
  refineSpec,
  type StageEvent,
} from "@/lib/api";
import { useSpec2RunStore } from "@/lib/store";
import ImportDialog from "./ImportDialog";
import ThemeToggle from "./ThemeToggle";
import { Badge } from "./ui/badge";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Skeleton } from "./ui/skeleton";

const EXAMPLES = [
  "Create an API for a bookstore with books, authors, and orders. Books have title and price. I need JWT auth.",
  "A todo API with lists and items. Items have a title and a done flag.",
  "A blog API with posts and comments. Posts have title, body, and tags.",
];

function friendlyError(e: unknown): string {
  const msg = e instanceof Error ? e.message : "generation failed";
  if (msg.includes("503") || msg.includes("GROQ"))
    return "The model key isn't configured on the backend yet, so generation can't run. Check SPEC2RUN_GROQ_API_KEY and retry.";
  if (msg.includes("422"))
    return `The spec engine couldn't build a usable spec: ${msg}. Try a more concrete description.`;
  if (msg.includes("Failed to fetch"))
    return "Couldn't reach the backend. Make sure the API is running and try again.";
  return msg;
}

export default function PromptStudio() {
  const prompt = useSpec2RunStore((s) => s.prompt);
  const setPrompt = useSpec2RunStore((s) => s.setPrompt);
  const status = useSpec2RunStore((s) => s.status);
  const setStatus = useSpec2RunStore((s) => s.setStatus);
  const error = useSpec2RunStore((s) => s.error);
  const setError = useSpec2RunStore((s) => s.setError);
  const questions = useSpec2RunStore((s) => s.questions);
  const setQuestions = useSpec2RunStore((s) => s.setQuestions);
  const answers = useSpec2RunStore((s) => s.answers);
  const setAnswers = useSpec2RunStore((s) => s.setAnswers);
  const auth = useSpec2RunStore((s) => s.auth);
  const setAuth = useSpec2RunStore((s) => s.setAuth);
  const spec = useSpec2RunStore((s) => s.spec);
  const addVersion = useSpec2RunStore((s) => s.addVersion);
  const resetAll = useSpec2RunStore((s) => s.resetAll);

  const [importOpen, setImportOpen] = useState(false);
  // Latest event per stage, in arrival order (v2 item 4 panel).
  const [stages, setStages] = useState<StageEvent[]>([]);
  const busy = status === "loading";
  // A spec already exists: the textarea edits it ("add reviews to books").
  const patchMode = spec !== null && status === "done";

  // Sandbox pill reflects the real backend, not a hardcoded label.
  const [sandboxLive, setSandboxLive] = useState<boolean | null>(null);
  useEffect(() => {
    let on = true;
    const probe = () => {
      backendAlive().then((v) => {
        if (on) setSandboxLive(v);
      });
    };
    probe();
    // The backend sleeps on a free Render tier and can take 30-60s to
    // cold-start; a one-shot probe would leave the pill stuck on
    // "offline" for the whole visit.
    const id = setInterval(probe, 60000);
    return () => {
      on = false;
      clearInterval(id);
    };
  }, []);

  function handleResult(res: Record<string, unknown>, label: string) {
    if (res.needs_clarification) {
      const qs = Array.isArray(res.questions)
        ? res.questions.filter((q): q is string => typeof q === "string")
        : [];
      setQuestions(qs);
      setStatus("idle");
    } else {
      setPrompt("");
      addVersion(label, res);
      setStatus("done");
    }
  }

  async function generate() {
    const text = prompt.trim();
    if (!text || busy) return;
    setStatus("loading");
    setError(null);
    setQuestions([]);
    try {
      if (patchMode && spec) {
        handleResult(await patchSpec(spec, text, auth), text);
      } else {
        setStages([]);
        handleResult(
          await generateSpecEvents(
            text,
            { auth, database: "postgres", language: "python" },
            (e) =>
              setStages((prev) => [
                ...prev.filter((s) => s.stage !== e.stage),
                e,
              ]),
          ),
          text,
        );
      }
    } catch (e) {
      setError(friendlyError(e));
      setStatus("error");
    }
  }

  async function sendAnswers() {
    if (busy) return;
    setStatus("loading");
    setError(null);
    try {
      let res: Record<string, unknown>;
      if (patchMode && spec) {
        const enriched =
          prompt.trim() +
          "\n\nThe user answered these clarifying questions:\n" +
          questions
            .map((q, i) => `- ${q.trim()}: ${(answers[i] ?? "").trim()}`)
            .filter((line) => line.length > 4)
            .join("\n");
        res = await patchSpec(spec, enriched, auth);
      } else {
        res = await refineSpec(prompt.trim(), questions, answers, auth);
      }
      setQuestions([]);
      handleResult(res, prompt.trim());
    } catch (e) {
      setError(friendlyError(e));
      setStatus("error");
    }
  }

  function retry() {
    // The error panel is shared by generation and clarification rounds.
    // Retrying a failed clarification must resend the answers; calling
    // generate() here would discard them and ask the same questions again.
    if (questions.length > 0) void sendAnswers();
    else void generate();
  }

  return (
    <div className="flex h-full flex-col gap-4 overflow-y-auto p-5">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-semibold">Spec2Run</h1>
          <p className="mt-1 text-sm text-ink-faint">
            {patchMode
              ? "Describe a change to the current API."
              : "Describe the API you want in plain English."}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <ThemeToggle />
          <span
            role="status"
            className="flex shrink-0 items-center gap-1.5 rounded-full border border-line px-2.5 py-1 text-[11px] text-ink-faint"
            title="Whether the backend's live sandbox is reachable right now"
          >
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                sandboxLive ? "bg-ok" : "bg-ink-faint"
              }`}
            />
            {sandboxLive === null
              ? "checking sandbox"
              : sandboxLive
                ? "sandbox live"
                : "sandbox offline"}
          </span>
        </div>
      </div>

      <textarea
        value={prompt}
        onChange={(e) => setPrompt(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            generate();
          }
        }}
        placeholder={
          patchMode
            ? "Add reviews to books…"
            : "Create an API for a bookstore…"
        }
        rows={6}
        disabled={busy}
        aria-label="API description"
        className="w-full rounded-md border border-line bg-surface p-3 text-sm text-ink outline-none placeholder:text-ink-faint focus:border-accent focus:ring-1 focus:ring-accent disabled:opacity-60"
      />

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => setAuth(!auth)}
          aria-pressed={auth}
          className={`flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs transition-colors ${
            auth
              ? "border-accent bg-accent-tint text-accent-deep"
              : "border-line-2 text-ink-dim hover:border-ink-faint hover:text-ink"
          }`}
        >
          {auth && <Check size={12} />}
          JWT auth
        </button>
        <Badge
          variant="secondary"
          title="Postgres is the only database for now"
        >
          Postgres
        </Badge>
        <Badge variant="secondary" title="FastAPI is the only stack for now">
          Python
        </Badge>
      </div>

      <Button
        type="button"
        onClick={generate}
        disabled={!prompt.trim()}
        loading={busy}
        className="w-full"
      >
        {busy ? "Generating…" : patchMode ? "Update API" : "Generate API"}
      </Button>

      {patchMode && (
        <Button
          type="button"
          variant="link"
          size="sm"
          onClick={resetAll}
          className="self-start px-0"
        >
          Start a new API instead
        </Button>
      )}

      {stages.length > 0 && (
        <div
          role="status"
          aria-label="Generation stages"
          className="rounded-md border border-line bg-surface p-3"
        >
          <p className="mb-2 text-xs uppercase tracking-wide text-ink-faint">
            Generation
          </p>
          <ol className="flex flex-col gap-1.5">
            {stages.map((s) => (
              <li key={s.stage} className="text-xs text-ink-dim">
                <span className="font-medium text-ink">{s.stage}</span>{" "}
                {s.status === "started"
                  ? "running…"
                  : s.status === "done"
                    ? "done"
                    : `failed: ${s.error ?? "unknown error"}`}{" "}
                <span className="text-ink-faint">
                  {new Date(s.at * 1000).toLocaleTimeString()}
                </span>
              </li>
            ))}
          </ol>
        </div>
      )}

      {busy && stages.length === 0 && (
        <div aria-hidden className="flex flex-col gap-2">
          <Skeleton className="h-4" />
          <Skeleton className="h-4 w-5/6" />
          <Skeleton className="h-4 w-2/3" />
        </div>
      )}

      {status === "error" && error && (
        <div
          role="alert"
          className="rounded-md border border-danger/40 bg-danger/10 p-3"
        >
          <p className="text-xs leading-relaxed text-danger">{error}</p>
          <Button
            type="button"
            variant="link"
            size="sm"
            onClick={retry}
            className="mt-2 px-0 text-danger"
          >
            Retry
          </Button>
        </div>
      )}

      {questions.length > 0 && (
        <div className="rounded-md border border-warn/40 bg-warn/10 p-3">
          <p className="mb-2 text-xs font-medium text-warn">
            The spec engine needs a little more detail:
          </p>
          <div className="flex flex-col gap-2">
            {questions.map((q, i) => (
              <label key={i} className="block">
                <span className="mb-1 block text-xs text-ink-dim">{q}</span>
                <Input
                  value={answers[i] ?? ""}
                  onChange={(e) => {
                    const next = [...answers];
                    next[i] = e.target.value;
                    setAnswers(next);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") sendAnswers();
                  }}
                  className="h-8 text-xs"
                />
              </label>
            ))}
          </div>
          <Button
            type="button"
            size="sm"
            onClick={sendAnswers}
            disabled={busy || answers.every((a) => !a.trim())}
            className="mt-3"
          >
            Send answers
          </Button>
        </div>
      )}

      <div>
        <p className="mb-2 text-xs uppercase tracking-wide text-ink-faint">
          Try an example
        </p>
        <div className="flex flex-col gap-2">
          {EXAMPLES.map((ex) => (
            <button
              key={ex}
              type="button"
              onClick={() => setPrompt(ex)}
              className="rounded-md border border-line p-3 text-left text-xs leading-relaxed text-ink-dim transition-colors hover:border-line-2 hover:text-ink"
            >
              {ex}
            </button>
          ))}
        </div>
      </div>

      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={() => setImportOpen(true)}
        className="w-full"
      >
        <Upload size={14} />
        or import an OpenAPI file/URL
      </Button>

      {importOpen && <ImportDialog onClose={() => setImportOpen(false)} />}
    </div>
  );
}
