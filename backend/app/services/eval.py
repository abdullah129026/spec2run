"""Eval harness: does Spec2Run actually work? Measured, not claimed.

Corpus: backend/eval/prompts.jsonl (50 prompts). Per prompt the pipeline
runs: spec -> validate -> render -> boot a sandbox -> smoke-test every
endpoint, including the auth flow when the spec asks for it. Results go
to docs/EVAL.md as a markdown table, failures listed with reasons.

Each failure is classified by stage and kind (the failure taxonomy:
llm_error, invalid_document, invalid_openapi, render_error, boot_error,
smoke_failure), so a report says where a prompt died, not just that it
died. With --runs-dir each run is stored as JSON, and --compare diffs a
new run against a stored one like a regression report.

Runs on demand (``python -m app.services.eval`` from backend/), not per
push, to spare Groq quota. Without SPEC2RUN_GROQ_API_KEY the LLM stage
can't run; the runner then measures validate -> render -> boot -> smoke
over the fixture specs in backend/eval/fixtures/ and marks the other
prompts "needs LLM". The report says exactly which mode ran.
"""

import argparse
import json
import os
import sys
import time
from datetime import date

from app.services import sandbox as sandbox_svc
from app.services.codegen import render_service
from app.services.validate import validate_openapi


def load_corpus(path: str) -> list[dict]:
    items = []
    with open(path) as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if line:
                try:
                    items.append(json.loads(line))
                except json.JSONDecodeError as e:
                    raise ValueError(f"{path}:{lineno}: bad JSON: {e}")
    return items


def load_fixtures(directory: str) -> dict[str, dict]:
    out = {}
    if not os.path.isdir(directory):
        return out
    for name in sorted(os.listdir(directory)):
        if name.endswith(".json"):
            with open(os.path.join(directory, name)) as f:
                out[name[:-5]] = json.load(f)
    return out


def spec_match_problems(spec: dict, rendered: dict, expect: dict) -> list[str]:
    """Where the rendered service diverges from what the prompt asked for."""
    problems = []
    if expect.get("needs_clarification"):
        return problems
    got_entities = {e["plural"].lower() for e in rendered["entities"]}
    for want in expect.get("entities", []):
        if want.lower() not in got_entities:
            problems.append(f"expected entity {want!r} missing from service")
    if bool(expect.get("auth")) != bool(rendered["auth"]):
        problems.append(
            f"auth mismatch: prompt wants {expect.get('auth')}, service has {rendered['auth']}"
        )
    return problems


def _sample_value(prop: dict):
    """A value the generated service will accept for this property.

    Enum picks its first value; numbers clamp into [minimum, maximum];
    strings pad/truncate into [minLength, maxLength]. Without this the
    smoke test would fail services that correctly enforce the spec.
    """
    if prop.get("format") == "date-time":
        return "2026-01-01T00:00:00Z"
    enum = prop.get("enum")
    if isinstance(enum, list) and enum:
        return enum[0]
    otype = prop.get("type")
    if otype in ("integer", "number"):
        value = 1 if otype == "integer" else 1.5
        lo, hi = prop.get("minimum"), prop.get("maximum")
        if isinstance(lo, (int, float)) and value < lo:
            value = lo
        if isinstance(hi, (int, float)) and value > hi:
            value = hi
        return int(value) if otype == "integer" else value
    if otype == "string":
        value = "smoke"
        lo, hi = prop.get("minLength"), prop.get("maxLength")
        if isinstance(lo, int) and len(value) < lo:
            value = value + "x" * (lo - len(value))
        if isinstance(hi, int) and len(value) > hi:
            value = value[:hi]
        return value
    return {
        "boolean": True,
        "array": [],
        "object": {},
    }.get(otype, "smoke")


def _order_by_fk(entities: list[dict]) -> list[dict]:
    """Parents before children so FK columns point at rows that exist."""
    by_plural = {e["plural"]: e for e in entities}
    seen, out = set(), []

    def visit(e):
        if e["plural"] in seen:
            return
        seen.add(e["plural"])
        for f in e["fields"]:
            target = f.get("fk")
            if target and target in by_plural:
                visit(by_plural[target])
        for m in e.get("m2m", []):
            if m["target_plural"] in by_plural:
                visit(by_plural[m["target_plural"]])
        out.append(e)

    for e in entities:
        visit(e)
    return out


def smoke_test(sb: sandbox_svc.Sandbox, spec: dict, rendered: dict) -> list[str]:
    """Exercise the booted service through the sandbox proxy.

    Returns a list of failures; empty means the service works.
    """
    failures = []

    def call(method, path, json_body=None, headers=None, raw_body=None):
        h = dict(headers or {})
        if json_body is not None:
            body = json.dumps(json_body).encode()
            h["content-type"] = "application/json"
        else:
            body = raw_body or b""
        try:
            return sandbox_svc.proxy(sb, method, path.lstrip("/"), "", h, body)
        except sandbox_svc.SandboxError as e:
            failures.append(f"{method} {path}: proxy failed: {e}")
            return None

    def check(cond, msg):
        if not cond:
            failures.append(msg)

    r = call("GET", "/health")
    if r is None:
        return failures
    check(r.status_code == 200, f"GET /health -> {r.status_code}")

    headers = {}
    if rendered["auth"]:
        r = call("POST", "/auth/register",
                 {"username": "evaluser", "password": "evalpass123"})
        check(r is not None and r.status_code == 201,
              f"POST /auth/register -> {r.status_code if r else 'no response'}")
        r = call("POST", "/auth/login", raw_body=b"username=evaluser&password=evalpass123",
                 headers={"content-type": "application/x-www-form-urlencoded"})
        token = None
        if r is not None and r.status_code == 200:
            try:
                token = r.json()["access_token"]
            except (ValueError, KeyError):
                pass
        check(token, "POST /auth/login did not return an access_token")
        if token:
            headers = {"authorization": f"Bearer {token}"}
        if rendered["entities"]:
            r = call("GET", f"/{rendered['entities'][0]['plural']}")
            check(r is not None and r.status_code == 401,
                  "protected route without token should be 401, "
                  f"got {r.status_code if r else 'no response'}")
        else:
            # An auth spec with no schemas has no route to probe: record
            # the failure instead of crashing on entities[0] and killing
            # the whole eval run.
            failures.append(
                "auth requested but service has no entities to protect")

    schemas = (spec.get("components") or {}).get("schemas") or {}
    created: dict[str, int] = {}  # plural -> id of a row we made
    for e in _order_by_fk(rendered["entities"]):
        plural = e["plural"]
        props = (schemas.get(e["name"]) or {}).get("properties") or {}
        body = {}
        m2m_props = {f["name"] for f in e["fields"] if f.get("m2m")}
        for fname, prop in props.items():
            if fname == "id" or fname in m2m_props:
                continue
            fk_target = next(
                (f["fk"] for f in e["fields"]
                 if f["name"] == fname and f.get("fk")), None)
            if fk_target and fk_target in created:
                body[fname] = created[fk_target]
            else:
                body[fname] = _sample_value(prop)
        linked = {}
        for m in e.get("m2m", []):
            if m["target_plural"] in created:
                body[m["payload"]] = [created[m["target_plural"]]]
                linked[m["payload"]] = created[m["target_plural"]]

        r = call("POST", f"/{plural}", body, headers)
        if r is None or r.status_code != 201:
            failures.append(
                f"POST /{plural} -> {r.status_code if r else 'no response'}")
            continue
        try:
            row_id = r.json()["id"]
        except (ValueError, KeyError):
            failures.append(f"POST /{plural} returned no id")
            continue
        created[plural] = row_id
        for payload, target_id in linked.items():
            check(r.json().get(payload) == [target_id],
                  f"POST /{plural} did not link {payload}=[{target_id}]")

        r = call("GET", f"/{plural}", headers=headers)
        # A generated service may return a wrapped object ({"items": [...]})
        # or a non-JSON body instead of a list; either is a smoke failure,
        # not a crash of the whole eval run (row.get on a dict key raises
        # AttributeError, a bad body raises ValueError out of r.json()).
        rows = None
        if r is not None and r.status_code == 200:
            try:
                rows = r.json()
            except ValueError:
                rows = None
        check(isinstance(rows, list)
              and any(isinstance(row, dict)
                      and row.get("id") == row_id for row in rows),
              f"GET /{plural} missing the created row")
        r = call("GET", f"/{plural}/{row_id}", headers=headers)
        check(r is not None and r.status_code == 200,
              f"GET /{plural}/{row_id} -> {r.status_code if r else 'no response'}")
        r = call("PUT", f"/{plural}/{row_id}", body, headers)
        check(r is not None and r.status_code == 200,
              f"PUT /{plural}/{row_id} -> {r.status_code if r else 'no response'}")
        r = call("DELETE", f"/{plural}/{row_id}", headers=headers)
        check(r is not None and r.status_code == 204,
              f"DELETE /{plural}/{row_id} -> {r.status_code if r else 'no response'}")
        r = call("GET", f"/{plural}/{row_id}", headers=headers)
        check(r is not None and r.status_code == 404,
              f"GET /{plural}/{row_id} after delete -> "
              f"{r.status_code if r else 'no response'} (want 404)")

    return failures


def run_eval(
    corpus_path: str,
    fixtures_dir: str | None = None,
    generate_spec=None,
    only: list[str] | None = None,
    database: str = "auto",
) -> dict:
    """Run the corpus. generate_spec(prompt, expect) -> spec, or
    (spec, model) to record which model produced it, enables the LLM
    stage; without it (and without fixtures) a prompt is skipped."""
    corpus = load_corpus(corpus_path)
    fixtures = load_fixtures(fixtures_dir) if fixtures_dir else {}
    mode = "llm" if generate_spec else "fixtures"
    items = []
    for entry in corpus:
        pid = entry["id"]
        if only and pid not in only:
            continue
        items.append(_run_one(entry, fixtures.get(pid), generate_spec, database))
    measured = [i for i in items if i["result"] != "skipped"]
    return {
        "ran_at": date.today().isoformat(),
        "mode": mode,
        "total": len(items),
        "passed": sum(1 for i in measured if i["result"] == "passed"),
        "failed": sum(1 for i in measured if i["result"] == "failed"),
        "skipped": sum(1 for i in items if i["result"] == "skipped"),
        "spec_match_issues": sum(len(i["spec_match"]) for i in measured),
        "items": items,
    }


def _run_one(entry: dict, fixture: dict | None, generate_spec, database: str) -> dict:
    pid, expect = entry["id"], entry.get("expect", {})
    item = {"id": pid, "result": "skipped", "stages": {},
            "spec_match": [], "failures": [], "ms": 0, "model": None,
            "failure_stage": None, "failure_kind": None}
    started = time.time()

    def fail(stage, kind, msg):
        # The first failure names the stage and kind; later stages never
        # run after a failure, so this stays the one taxonomy entry.
        item["stages"][stage] = "failed"
        item["failures"].append(msg)
        item["result"] = "failed"
        if item["failure_stage"] is None:
            item["failure_stage"] = stage
            item["failure_kind"] = kind

    # spec stage: LLM or fixture
    if generate_spec:
        try:
            generated = generate_spec(entry["prompt"], expect)
            # (spec, model) records provenance per prompt (v2 item 8);
            # a bare spec stays accepted for fixture-style callers.
            if isinstance(generated, tuple):
                spec, item["model"] = generated
            else:
                spec = generated
        except Exception as e:  # LLM outage is a measured failure, not a crash
            fail("spec", "llm_error", f"generate_spec raised: {e}")
            return item
    elif fixture is not None:
        spec = fixture
    else:
        item["failures"].append("no fixture; needs SPEC2RUN_GROQ_API_KEY for the LLM stage")
        return item
    item["stages"]["spec"] = "ok"

    if not isinstance(spec, dict) or "openapi" not in spec:
        if expect.get("needs_clarification"):
            item["result"] = "passed"  # clarification was the right call
        else:
            fail("spec", "invalid_document", "spec stage returned no usable document")
        item["ms"] = int((time.time() - started) * 1000)
        return item

    problems = validate_openapi(spec)
    if problems:
        fail("validate", "invalid_openapi", "validate: " + "; ".join(problems))
        item["ms"] = int((time.time() - started) * 1000)
        return item
    item["stages"]["validate"] = "ok"

    try:
        rendered = render_service(spec, {"auth": bool(expect.get("auth"))})
    except (ValueError, RuntimeError) as e:
        fail("render", "render_error", f"render: {e}")
        item["ms"] = int((time.time() - started) * 1000)
        return item
    item["stages"]["render"] = "ok"
    item["spec_match"] = spec_match_problems(spec, rendered, expect)

    try:
        sb = sandbox_svc.boot(rendered["files"], database=database)
    except sandbox_svc.SandboxError as e:
        fail("boot", "boot_error", f"boot: {e}")
        item["ms"] = int((time.time() - started) * 1000)
        return item
    item["stages"]["boot"] = "ok"
    try:
        smoke_failures = smoke_test(sb, spec, rendered)
    finally:
        sandbox_svc.kill(sb.id)
    if smoke_failures:
        fail("smoke", "smoke_failure", "smoke: " + "; ".join(smoke_failures))
    else:
        item["stages"]["smoke"] = "ok"

    item["result"] = "passed" if not item["failures"] else "failed"
    item["ms"] = int((time.time() - started) * 1000)
    return item


def write_report(result: dict, path: str) -> None:
    """Write docs/EVAL.md: summary, per-prompt table, failures listed."""
    lines = [
        f"# Spec2Run eval — {result['ran_at']}",
        "",
        f"Mode: **{result['mode']}**.",
    ]
    if result["mode"] == "fixtures":
        lines.append(
            "SPEC2RUN_GROQ_API_KEY was unset, so the LLM generation stage was "
            "not measured. Each prompt ran validate -> render -> boot -> smoke "
            "over a hand-written fixture spec; prompts without a fixture are "
            "marked skipped. The full 50-prompt LLM run happens on the "
            "deployed backend where the key is configured."
        )
    lines += [
        "",
        "## Summary",
        "",
        f"- prompts: {result['total']}",
        f"- measured: {result['total'] - result['skipped']}, "
        f"passed: {result['passed']}, failed: {result['failed']}, "
        f"skipped: {result['skipped']}",
        f"- spec-match issues (rendered service vs prompt intent): "
        f"{result['spec_match_issues']}",
        "",
        "## Results",
        "",
        "| prompt | result | model | stages | failures |",
        "| --- | --- | --- | --- | --- |",
    ]
    for i in result["items"]:
        stages = ", ".join(
            f"{k}:{v}" for k, v in i["stages"].items()
        ) or "-"
        failures = "<br>".join(i["failures"]) or "-"
        spec_note = (
            f"<br>spec-match: {'; '.join(i['spec_match'])}" if i["spec_match"] else ""
        )
        lines.append(
            f"| {i['id']} | {i['result']} | {i.get('model') or '-'} | "
            f"{stages} | {failures}{spec_note} |"
        )
    failed = [i for i in result["items"] if i["result"] == "failed"]
    lines += ["", "## Failures", ""]
    if not failed:
        lines.append("None. Every measured prompt rendered, booted, and "
                     "passed the smoke test (CRUD on all entities, auth flow "
                     "where requested).")
    else:
        for i in failed:
            stage, kind = i.get("failure_stage"), i.get("failure_kind")
            heading = f"### {i['id']}" + (
                f" ({stage}: {kind})" if stage and kind else "")
            lines.append(heading)
            lines.extend(f"- {f}" for f in i["failures"])
    skipped = [i for i in result["items"] if i["result"] == "skipped"]
    if skipped:
        lines += ["", "## Not measured (no LLM key in this environment)", ""]
        lines.append(", ".join(f"`{i['id']}`" for i in skipped))
    lines.append("")
    with open(path, "w") as f:
        f.write("\n".join(lines))


def save_run(result: dict, runs_dir: str) -> str:
    """Store one run as JSON so a later run can diff against it.

    One file per day and mode; a same-day rerun in the same mode
    overwrites the earlier file, so the stored run is always the latest.
    """
    os.makedirs(runs_dir, exist_ok=True)
    name = f"{result['ran_at']}-{result['mode']}.json"
    path = os.path.join(runs_dir, name)
    with open(path, "w") as f:
        json.dump(result, f, indent=2)
    return path


def load_run(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def compare_runs(previous: dict, current: dict) -> dict:
    """Diff two runs like a regression report: what broke since the
    previous run, what got fixed, and what stopped being measured."""
    prev = {i["id"]: i.get("result") for i in previous.get("items", [])}
    cur = {i["id"]: i.get("result") for i in current.get("items", [])}
    return {
        "regressions": sorted(
            pid for pid in cur
            if pid in prev and prev[pid] == "passed" and cur[pid] == "failed"),
        "fixes": sorted(
            pid for pid in cur
            if pid in prev and prev[pid] == "failed" and cur[pid] == "passed"),
        "newly_skipped": sorted(
            pid for pid in cur
            if pid in prev and prev[pid] != "skipped" and cur[pid] == "skipped"),
        "newly_measured": sorted(
            pid for pid in cur
            if pid in prev and prev[pid] == "skipped" and cur[pid] != "skipped"),
        "new_prompts": sorted(pid for pid in cur if pid not in prev),
        "removed_prompts": sorted(pid for pid in prev if pid not in cur),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run the Spec2Run eval corpus.")
    ap.add_argument("--corpus", default="eval/prompts.jsonl")
    ap.add_argument("--fixtures", default="eval/fixtures")
    ap.add_argument("--out", default="docs/EVAL.md")
    ap.add_argument("--only", default="", help="comma-separated prompt ids")
    ap.add_argument("--database", default="auto",
                    choices=["auto", "neon", "sqlite"])
    ap.add_argument("--runs-dir", default=None,
                    help="store this run as JSON under this directory")
    ap.add_argument("--compare", default=None,
                    help="path to a stored run JSON to diff against")
    args = ap.parse_args(argv)
    only = [p.strip() for p in args.only.split(",") if p.strip()] or None
    generate_spec = None
    if os.environ.get("SPEC2RUN_GROQ_API_KEY"):
        # Imported here so fixture mode never touches the LLM client.
        # The tuple return records the model used per prompt (item 8).
        from app.services.specgen import prompt_to_spec_with_model

        def generate_spec(prompt, expect):
            return prompt_to_spec_with_model(
                prompt, {"auth": bool(expect.get("auth"))})
    result = run_eval(args.corpus, args.fixtures, generate_spec,
                      only=only, database=args.database)
    write_report(result, args.out)
    print(f"eval: {result['passed']} passed, {result['failed']} failed, "
          f"{result['skipped']} skipped -> {args.out}")
    if args.runs_dir:
        saved = save_run(result, args.runs_dir)
        print(f"eval: run stored -> {saved}")
    regressions: list[str] = []
    if args.compare:
        diff = compare_runs(load_run(args.compare), result)
        regressions = diff["regressions"]
        print(f"eval: vs {args.compare}: "
              f"{len(regressions)} regressions, {len(diff['fixes'])} fixes, "
              f"{len(diff['newly_skipped'])} newly skipped, "
              f"{len(diff['newly_measured'])} newly measured")
        if regressions:
            print("eval: regressions: " + ", ".join(regressions))
        if diff["fixes"]:
            print("eval: fixes: " + ", ".join(diff["fixes"]))
    return 1 if result["failed"] or regressions else 0


if __name__ == "__main__":
    sys.exit(main())
