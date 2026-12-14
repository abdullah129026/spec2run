const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export interface GenerateOptions {
  auth: boolean;
  database: "postgres";
  language: "python";
}

async function postJson(path: string, body: unknown): Promise<Record<string, unknown>> {
  const r = await fetch(`${API_URL}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) {
    const detail = await r.json().catch(() => ({}));
    const msg =
      typeof detail.detail === "string" ? detail.detail : `request failed: ${r.status}`;
    // Keep the HTTP status in the message: friendlyError branches on 503
    // and 422, and without it those branches could never fire.
    throw new Error(`${r.status}: ${msg}`);
  }
  return r.json();
}

// Liveness probe for the sandbox status pill. Never rejects.
export async function backendAlive(): Promise<boolean> {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), 10000);
  try {
    const r = await fetch(`${API_URL}/health`, { signal: ctrl.signal });
    return r.ok;
  } catch {
    return false;
  } finally {
    clearTimeout(t);
  }
}

export function generateSpec(
  prompt: string,
  options: GenerateOptions,
): Promise<Record<string, unknown>> {
  return postJson("/specs/generate", {
    prompt,
    auth: options.auth,
    database: options.database,
    language: options.language,
  });
}

export interface StageEvent {
  stage: string;
  status: "started" | "done" | "failed";
  at: number;
  error?: string;
  http_status?: number;
}

// Staged generation (v2 item 4): POST /specs/generate/events streams
// a `stage` event as spec/validate/render start and settle, then one
// `result` event. Returns the spec (or the clarification payload),
// same shape generateSpec returns, so callers do not branch.
export async function generateSpecEvents(
  prompt: string,
  options: GenerateOptions,
  onStage: (e: StageEvent) => void,
): Promise<Record<string, unknown>> {
  const r = await fetch(`${API_URL}/specs/generate/events`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      prompt,
      auth: options.auth,
      database: options.database,
      language: options.language,
    }),
  });
  if (!r.ok || !r.body) {
    const detail = await r.json().catch(() => ({}));
    const msg =
      typeof detail.detail === "string" ? detail.detail : `request failed: ${r.status}`;
    throw new Error(`${r.status}: ${msg}`);
  }
  const reader = r.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      const event = block.match(/^event: (.+)$/m)?.[1];
      const data = block.match(/^data: (.+)$/m)?.[1];
      if (!event || !data) continue;
      const payload = JSON.parse(data) as Record<string, unknown>;
      if (event === "stage") {
        const stage = payload as unknown as StageEvent;
        onStage(stage);
        if (stage.status === "failed") {
          throw new Error(
            `${stage.http_status ?? 500}: ${stage.stage} stage failed: ${stage.error ?? "unknown error"}`,
          );
        }
      } else if (event === "result") {
        return (payload.spec as Record<string, unknown>) ?? payload;
      }
    }
  }
  throw new Error("generation stream closed without a result");
}

export function refineSpec(
  prompt: string,
  questions: string[],
  answers: string[],
  auth: boolean,
): Promise<Record<string, unknown>> {
  return postJson("/specs/refine", { prompt, questions, answers, auth });
}

export function importSpec(payload: {
  url?: string;
  content?: string;
}): Promise<Record<string, unknown>> {
  return postJson("/specs/import", payload);
}

export async function generateCode(
  spec: Record<string, unknown>,
): Promise<{ files: Record<string, string> }> {
  // postJson surfaces the backend's detail (e.g. the exact validation
  // problem) instead of a bare status, which is what CodeTab shows.
  const res = await postJson("/generate/code", { spec });
  return res as unknown as { files: Record<string, string> };
}

export interface SpecChange {
  path: string;
  old_value: unknown;
  new_value: unknown;
}

export interface DiffResult {
  spec_changes: SpecChange[];
  file_diffs: Record<string, string>;
}

export function patchSpec(
  spec: Record<string, unknown>,
  prompt: string,
  auth: boolean,
): Promise<Record<string, unknown>> {
  return postJson("/specs/patch", { spec, prompt, auth });
}

export async function diffVersions(
  oldSpec: Record<string, unknown>,
  newSpec: Record<string, unknown>,
): Promise<DiffResult> {
  const r = await postJson("/generate/diff", {
    old_spec: oldSpec,
    new_spec: newSpec,
  });
  return r as unknown as DiffResult;
}

export async function downloadZip(
  spec: Record<string, unknown>,
  auth: boolean,
): Promise<void> {
  const r = await fetch(`${API_URL}/generate/zip`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ spec, auth }),
  });
  if (!r.ok) {
    const detail = await r.json().catch(() => ({}));
    throw new Error(
      typeof detail.detail === "string"
        ? detail.detail
        : `zip download failed: ${r.status}`,
    );
  }
  const blob = await r.blob();
  const name =
    r.headers
      .get("Content-Disposition")
      ?.match(/filename="([^"]+)"/)?.[1] ?? "spec2run-service.zip";
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export interface GithubPushResult {
  repo: string;
  url: string;
}

export type FeedbackOutcome = "worked" | "broke" | "wrong_output";
export type FeedbackStage = "spec" | "validate" | "render" | "boot" | "smoke";

export interface FeedbackPayload {
  outcome: FeedbackOutcome;
  prompt: string;
  stage?: FeedbackStage;
  failure_note?: string;
  consent_fixture?: boolean;
  // Sent only with fixture consent, so a consented failure can become
  // an eval fixture. Never sent otherwise.
  spec?: Record<string, unknown>;
}

export function submitFeedback(
  payload: FeedbackPayload,
): Promise<{ id: string }> {
  return postJson("/feedback", payload) as unknown as Promise<{ id: string }>;
}

export function pushToGithub(
  spec: Record<string, unknown>,
  token: string,
  repo: string,
  description: string,
  isPrivate: boolean,
  auth: boolean,
): Promise<GithubPushResult> {
  return postJson("/generate/github", {
    spec,
    token,
    repo,
    description,
    private: isPrivate,
    auth,
  }) as unknown as Promise<GithubPushResult>;
}
