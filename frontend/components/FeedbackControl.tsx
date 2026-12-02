"use client";

import { useState } from "react";
import {
  submitFeedback,
  type FeedbackOutcome,
  type FeedbackStage,
} from "@/lib/api";

// Opt-in tester feedback on a generated service result (Spec2Run v2
// item 2). Sends only outcome, prompt, stage reached, an optional
// failure note, and fixture consent to POST /feedback. No personal
// data is collected: there are no name or email fields, and the note
// is the only free text. The spec rides along only when the tester
// consents, so a consented failure can become an eval fixture.

const OUTCOMES: { value: FeedbackOutcome; label: string }[] = [
  { value: "worked", label: "Worked" },
  { value: "broke", label: "Broke" },
  { value: "wrong_output", label: "Wrong output" },
];

const STAGES: { value: FeedbackStage; label: string }[] = [
  { value: "spec", label: "Writing the spec" },
  { value: "validate", label: "Validating the spec" },
  { value: "render", label: "Generating the code" },
  { value: "boot", label: "Booting the service" },
  { value: "smoke", label: "Smoke tests" },
];

interface Props {
  prompt: string;
  spec: Record<string, unknown>;
}

export default function FeedbackControl({ prompt, spec }: Props) {
  const [outcome, setOutcome] = useState<FeedbackOutcome | null>(null);
  const [stage, setStage] = useState<FeedbackStage | "">("");
  const [note, setNote] = useState("");
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState(false);

  // A failure without a stage says nothing about where the tester got
  // stuck, and the backend refuses it, so the stage is required here
  // too. A worked result needs no stage.
  const needsStage = outcome !== null && outcome !== "worked";
  const canSend =
    outcome !== null && !busy && (!needsStage || stage !== "");

  function reset() {
    setOutcome(null);
    setStage("");
    setNote("");
    setConsent(false);
    setError(null);
    setSent(false);
  }

  async function onSend() {
    if (!canSend || !outcome) return;
    setBusy(true);
    setError(null);
    try {
      await submitFeedback({
        outcome,
        prompt,
        stage: needsStage ? (stage as FeedbackStage) : undefined,
        failure_note: note.trim() || undefined,
        consent_fixture: consent,
        spec: consent && needsStage ? spec : undefined,
      });
      setSent(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : "feedback failed to send");
    } finally {
      setBusy(false);
    }
  }

  if (sent) {
    return (
      <div className="border-t border-zinc-800 px-4 py-3">
        <p className="text-xs text-zinc-300">
          Thanks, feedback recorded.
          <button
            type="button"
            onClick={reset}
            className="ml-2 text-xs font-medium text-indigo-400 underline underline-offset-2 hover:text-indigo-300"
          >
            Send another
          </button>
        </p>
      </div>
    );
  }

  return (
    <div className="border-t border-zinc-800 px-4 py-3">
      <p className="text-xs font-medium text-zinc-300">
        Did this service work for you?
      </p>

      <div className="mt-2 flex flex-wrap gap-2" role="group" aria-label="Outcome">
        {OUTCOMES.map((o) => (
          <button
            key={o.value}
            type="button"
            onClick={() => setOutcome(o.value)}
            aria-pressed={outcome === o.value}
            className={`rounded-md border px-2.5 py-1.5 text-xs ${
              outcome === o.value
                ? "border-indigo-500 bg-indigo-600/20 text-zinc-100"
                : "border-zinc-700 text-zinc-400 hover:border-zinc-500 hover:text-zinc-200"
            }`}
          >
            {o.label}
          </button>
        ))}
      </div>

      {outcome && (
        <div className="mt-3">
          {needsStage && (
            <label className="block">
              <span className="mb-1 block text-xs text-zinc-400">
                Where did it get stuck?
              </span>
              <select
                value={stage}
                onChange={(e) => setStage(e.target.value as FeedbackStage | "")}
                required
                className="w-full max-w-xs rounded-md border border-zinc-800 bg-zinc-900 p-2 text-xs text-zinc-200 outline-none focus:border-indigo-600"
              >
                <option value="" disabled>
                  Pick a stage
                </option>
                {STAGES.map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </select>
            </label>
          )}

          <label className="mt-3 block">
            <span className="mb-1 block text-xs text-zinc-400">
              What happened?{" "}
              <span className="text-zinc-600">(optional)</span>
            </span>
            <textarea
              value={note}
              onChange={(e) => setNote(e.target.value)}
              maxLength={2000}
              rows={2}
              placeholder={
                needsStage
                  ? "e.g. the service returned 500 on boot"
                  : "Anything worth noting"
              }
              className="w-full max-w-md rounded-md border border-zinc-800 bg-zinc-900 p-2 text-xs text-zinc-200 outline-none focus:border-indigo-600"
            />
          </label>

          {needsStage && (
            <label className="mt-3 flex cursor-pointer items-center gap-2 text-xs text-zinc-400">
              <input
                type="checkbox"
                checked={consent}
                onChange={(e) => setConsent(e.target.checked)}
                className="accent-indigo-600"
              />
              Allow this failure to become a test case (shares the spec,
              nothing about you)
            </label>
          )}

          <p className="mt-3 text-[11px] leading-relaxed text-zinc-600">
            No personal data is collected. The note above is the only free
            text.
          </p>

          {error && (
            <p
              role="alert"
              className="mt-2 rounded-md border border-red-900/60 bg-red-950/30 p-2 text-xs leading-relaxed text-red-400"
            >
              {error}
            </p>
          )}

          <div className="mt-3 flex gap-2">
            <button
              type="button"
              onClick={onSend}
              disabled={!canSend}
              className="rounded-md bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-40"
            >
              {busy ? "Sending…" : "Send feedback"}
            </button>
            <button
              type="button"
              onClick={reset}
              className="rounded-md border border-zinc-700 px-3 py-1.5 text-xs text-zinc-300 hover:border-zinc-500"
            >
              Cancel
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
