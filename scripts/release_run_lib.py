"""Pure parts of the release run (BCK-240): no network, no plugin import. Tested by tests/backend/test_w45_release_run.py.

Selection, the job cap, the shared-engine queue rule, the refusal-cause rule (lesson 4), the resume ledger, the verdict
and the Markdown table. ``scripts/release_run.py`` drives the engine and the product; everything it decides is here.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

PHASES = ("A", "B", "C")
KINDS = ("image", "video", "audio")
MAX_PENDING_DEFAULT = 3
SCHEMA = "continuo.release-run/1"
LEDGER_SCHEMA = "continuo.release-run-ledger/1"

# Failure kinds a row can carry (one word each, the table's reason column starts with it).
NOT_READY = "not_ready"
SKIPPED = "skipped"
REFUSED = "refused"
REFUSED_NO_CAUSE = "refusal_without_cause"
FAILED = "failed"
TIMEOUT = "timeout"
BAD_OUTPUT = "bad_output"
CAPPED = "capped"
DRY_RUN = "dry_run"
BLOCKED = "blocked"  # a job that continues an earlier result of the phase, which did not come back (named in the reason)
STALE = "stale"  # w45-s18: a stored result of another engine, ComfyUI version or plugin tree (never reused)
INTERRUPTED = "interrupted"  # a music or voice job of a stopped run (its take queue lived in that process)
NO_LIVE_CHECK = "no_live_check"  # the product answers readiness from a static file (phase A only; the job still runs)
# The client id the product's music and voice runners send with every prompt (generation/comfyui_preview.py).
PRODUCT_CLIENT_IDS = frozenset({"filmsuite-image-preview"})
# BCK-249: since 1.3.0 every Continuo process sends its own id, the prefix plus 16 hex digits
# (generation/comfy_endpoint.process_client_id); a 1.2.x process sent the bare prefix.
_PRODUCT_CLIENT_RE = re.compile(r"^filmsuite-image-preview(?:-[0-9a-f]{16})?$")


def is_product_client(client: Any) -> bool:
    """Whether a queue entry's client id is one Continuo sends (any process, any version since the preview reader)."""
    return isinstance(client, str) and (client in PRODUCT_CLIENT_IDS or _PRODUCT_CLIENT_RE.match(client) is not None)

# Keys whose presence in a refusal names what is missing or wrong (lesson 4). A bare code + fixed sentence does not.
_CAUSE_LIST_KEYS = ("schema_mismatches", "missing_files", "missing_classes", "missing_nodes", "reasons", "problems")
_GENERIC_CODES = frozenset({"invalid_request", "unknown", "image_target_not_ready", "agent_backend_unavailable", "non_json"})
# Fixed sentences that answer every refusal of their kind alike: they name nothing (contract.public_reason and the
# Image routes' fixed messages).
_GENERIC_SENTENCES = frozenset({"Some settings are missing or not valid", "Required files, nodes or controls are unavailable",
                                "Generation request is invalid", "The Image request does not match its descriptor",
                                "Unknown generation error"})
_CAUSE_TEXT_KEYS = ("reason", "reason_text", "reason_detail", "problem_field", "missing", "detail")


@dataclass(frozen=True)
class Target:
    """One local model target of the product's catalogs."""
    id: str
    kind: str  # image | video | audio
    surface: str  # image_workflow | image_producer | video | voice | music
    label: str = ""
    job: bool = True  # False: the run checks readiness only (named reason in ``no_job``)
    no_job: str = ""
    extra: Mapping[str, Any] = field(default_factory=dict)


class InventoryError(Exception):
    """The run could not read what it is to check (a catalog refused, unreadable or malformed)."""


# w45-s18 item 1: the target families the product wires; a discovery without one of them did not check it.
EXPECTED_SURFACES = {"image_workflow": "image workflow targets", "image_producer": "the Krea 2 image producer",
                     "image_edit": "area-edit targets", "video": "video targets", "voice": "voice targets",
                     "music": "music targets"}


def inventory_failures(pool: Iterable[Target]) -> list[str]:
    """One line per wired target family the discovery has no target of; an empty discovery names every family."""
    pool = list(pool)
    have = {t.surface for t in pool}
    lines = ["the discovery is empty: no target was found in the product's catalogs"] if not pool else []
    return lines + [f"wired target family {surface} ({what}) is missing from the inventory"
                    for surface, what in EXPECTED_SURFACES.items() if surface not in have]


def parse_phases(text: str | None) -> tuple[str, ...]:
    """``A``, ``B,C``, ``ABC`` or None (all) -> ordered unique phases; anything else is a ValueError naming it."""
    if text is None or not text.strip():
        return PHASES
    letters = [part.strip().upper() for part in text.replace(",", " ").split() if part.strip()]
    if len(letters) == 1 and len(letters[0]) > 1:
        letters = list(letters[0])
    unknown = [letter for letter in letters if letter not in PHASES]
    if unknown:
        raise ValueError(f"unknown phase {', '.join(unknown)} (A, B or C)")
    return tuple(phase for phase in PHASES if phase in letters)


def select(targets: Iterable[Target], only: str | None, kinds: str | None = None) -> list[Target]:
    """Targets named by ``--only`` (comma list of ids, exact) and ``--kind``; an unknown id is a ValueError naming it."""
    pool = list(targets)
    if kinds:
        wanted = {k.strip() for k in kinds.split(",") if k.strip()}
        bad = sorted(wanted - set(KINDS))
        if bad:
            raise ValueError(f"unknown kind {', '.join(bad)} ({', '.join(KINDS)})")
        pool = [t for t in pool if t.kind in wanted]
    if not only:
        return pool
    names = [name.strip() for name in only.split(",") if name.strip()]
    known = {t.id for t in pool}
    unknown = [name for name in names if name not in known]
    if unknown:
        raise ValueError(f"unknown target {', '.join(unknown)}; known: {', '.join(sorted(known))}")
    return [t for t in pool if t.id in names]


def order(targets: Iterable[Target]) -> list[Target]:
    """Jobs of one model family back to back (fewer model swaps on a shared GPU): image, then video, then audio, the
    families of a kind in catalog order; a job that needs another job's result (``extra.needs``) runs after it.
    Stable: the catalog order inside a family."""
    pool = list(targets)
    groups: list[str] = []
    for target in pool:
        group = str(target.extra.get("group") or target.id)
        if group not in groups:
            groups.append(group)
    kind_of = {str(t.extra.get("group") or t.id): t.kind for t in reversed(pool)}
    rank = {g: (KINDS.index(kind_of[g]) if kind_of[g] in KINDS else len(KINDS), i) for i, g in enumerate(groups)}
    ranked = sorted(pool, key=lambda t: rank[str(t.extra.get("group") or t.id)])
    for _ in range(len(ranked)):
        moved = False
        for index, target in enumerate(ranked):
            needs = [i for i, other in enumerate(ranked) if other.id in (target.extra.get("needs") or ())]
            if needs and max(needs) > index:
                ranked.insert(max(needs), ranked.pop(index))
                moved = True
                break
        if not moved:
            break
    return ranked


def with_needs(pool: Iterable[Target], selected: Iterable[Target]) -> tuple[list[Target], list[str]]:
    """The selection plus every job a selected job continues (``extra.needs``), and a line per added target."""
    pool, chosen = list(pool), list(selected)
    added: list[str] = []
    index = {t.id: t for t in pool}
    changed = True
    while changed:
        changed = False
        ids = {t.id for t in chosen}
        for target in list(chosen):
            for need in target.extra.get("needs") or ():
                if need not in ids and need in index:
                    chosen.append(index[need])
                    ids.add(need)
                    added.append(f"{need} (its result is what {target.id} continues)")
                    changed = True
    return [t for t in pool if t.id in {c.id for c in chosen}], added


def queue_clients(queue: Mapping[str, Any] | None) -> dict[str, str]:
    """prompt id -> client id of every running and pending entry of ComfyUI's ``/queue`` answer."""
    out: dict[str, str] = {}
    if not isinstance(queue, Mapping):
        return out
    for key in ("queue_running", "queue_pending"):
        for item in queue.get(key) or []:
            if isinstance(item, list) and len(item) > 1 and isinstance(item[1], str):
                extra = item[3] if len(item) > 3 and isinstance(item[3], Mapping) else {}
                out[item[1]] = str(extra.get("client_id") or "")
    return out


def _queue_ids(queue: Any) -> tuple[set[str], set[str]] | None:
    """Running and pending prompt ids of a well-formed ``/queue`` answer; None when it is unreadable, malformed or
    partial (an entry without a prompt id): then nobody can say the first job is not there."""
    if not isinstance(queue, Mapping):
        return None
    out: list[set[str]] = []
    for key in ("queue_running", "queue_pending"):
        items = queue.get(key)
        if not isinstance(items, list):
            return None
        ids = set()
        for item in items:
            if not (isinstance(item, list) and len(item) > 1 and isinstance(item[1], str) and item[1]):
                return None
            ids.add(item[1])
        out.append(ids)
    return out[0], out[1]


def engine_job_state(prompt_ids: Iterable[str], queue: Mapping[str, Any] | None,
                     histories: Mapping[str, Any]) -> dict[str, Any]:
    """Where an earlier job stands on the engine, by its prompt ids: running | pending | finished | failed | gone |
    unknown. w45-s18 item 3, fail closed: unknown when no prompt id was recorded (the crash window before the poll
    saw one), when the queue is unreadable, malformed or partial, when a history could not be read (``None``), when a
    history has no terminal status, or when only some of the recorded stages are terminal."""
    ids = [pid for pid in prompt_ids if isinstance(pid, str)]
    product = sorted(pid for pid, client in queue_clients(queue).items() if is_product_client(client))
    if not ids:
        return {"state": "unknown", "prompt_ids": [], "product_jobs_queued": product, "why": "no prompt id recorded"}
    read = _queue_ids(queue)
    if read is None:
        return {"state": "unknown", "prompt_ids": ids, "why": "the engine queue is unreadable or malformed"}
    running, pending = read
    if running & set(ids):
        return {"state": "running", "prompt_ids": ids}
    if pending & set(ids):
        return {"state": "pending", "prompt_ids": ids}
    terminal, absent = {}, []
    for pid in ids:
        if pid not in histories:
            absent.append(pid)
            continue
        entry = histories[pid]
        status = (entry.get("status") if isinstance(entry, Mapping) else None) or {}
        done = isinstance(status, Mapping) and (status.get("status_str") in ("success", "error") or status.get("completed") is True)
        if not done:
            return {"state": "unknown", "prompt_ids": ids, "why": f"no terminal engine history for {pid}"}
        terminal[pid] = status
    if terminal and absent:
        return {"state": "unknown", "prompt_ids": ids, "why": "only some recorded stages are terminal: " + ", ".join(absent)}
    if terminal:
        failed = [s for s in terminal.values() if s.get("status_str") == "error"]
        return {"state": "failed" if failed else "finished", "prompt_ids": ids}
    return {"state": "gone", "prompt_ids": ids}


def may_send_again(engine: Mapping[str, Any]) -> bool:
    """A stopped music or voice job may be sent again only when the first one cannot still be on the engine: every
    recorded stage terminal, or every recorded stage absent from a well-read queue and history. Unknown never."""
    return engine.get("state") in ("finished", "failed", "gone")


def engine_state_sentence(engine: Mapping[str, Any]) -> str:
    state, ids = engine.get("state"), ", ".join(engine.get("prompt_ids") or []) or "none recorded"
    return {"running": f"the engine is still running its first job ({ids})",
            "pending": f"its first job waits in the engine queue ({ids})",
            "finished": f"its first job finished on the engine ({ids}); its take was not saved by the stopped run",
            "failed": f"its first job ended with an error on the engine ({ids})",
            "gone": f"the engine no longer lists its first job ({ids})",
            }.get(state, (f"the engine state is unknown ({engine.get('why')}); not sent again" if engine.get("prompt_ids") else
                          "no engine prompt id was recorded before the stop; not sent again; ")
                  + (f"{len(engine.get('product_jobs_queued') or [])} job(s) of the product's client are queued"
                     if engine.get("product_jobs_queued") else "no job of the product's client is queued"))


def summary(targets: Iterable[Target], phases: Iterable[str], plans: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """What a run would send, stated before sending: jobs per kind and in total, uploads, and the models each loads."""
    job_phases = [p for p in phases if p in ("B", "C")]
    jobs = {kind: 0 for kind in KINDS}
    uploads = 0
    models: dict[str, list[str]] = {}
    for target in targets:
        if not target.job:
            continue
        jobs[target.kind] += len(job_phases)
        uploads += int((plans.get(target.id) or {}).get("uploads") or 0) * len(job_phases)
        models[target.id] = list((plans.get(target.id) or {}).get("models") or [])
    return {"phases": job_phases, "jobs": jobs, "jobs_total": sum(jobs.values()), "uploads": uploads, "models": models}


def summary_lines(doc: Mapping[str, Any]) -> list[str]:
    jobs = doc["jobs"]
    lines = [f"JOBS {doc['jobs_total']} in phases {''.join(doc['phases']) or '-'}: image {jobs['image']}, video {jobs['video']}, "
             f"audio {jobs['audio']}; uploads {doc['uploads']}"]
    lines += [f"MODELS {target}: {', '.join(names) or 'none named in its graph'}" for target, names in doc["models"].items()]
    return lines


def is_paid(entry: Mapping[str, Any]) -> bool:
    """A paid or subscription target: never part of the run (it costs the artist money or quota)."""
    billing = str(entry.get("billing") or "").lower()
    provider = str(entry.get("provider_id") or "")
    return billing in ("subscription", "metered", "paid") or provider in ("openai-codex", "flux3-managed", "gmi-cloud")


def queue_pending(queue: Mapping[str, Any] | None) -> int:
    """Jobs waiting in ComfyUI's queue (``/queue`` answer); an unreadable answer counts as unknown (-1)."""
    if not isinstance(queue, Mapping) or not isinstance(queue.get("queue_pending"), list):
        return -1
    return len(queue["queue_pending"])


def may_submit(queue: Mapping[str, Any] | None, max_pending: int = MAX_PENDING_DEFAULT) -> tuple[bool, str]:
    """The shared-engine rule: submit only while at most ``max_pending`` jobs wait; unknown means wait."""
    pending = queue_pending(queue)
    if pending < 0:
        return False, "the engine queue could not be read"
    if pending > max_pending:
        return False, f"{pending} jobs pending in the engine queue (more than {max_pending})"
    return True, f"{pending} pending"


def names_cause(answer: Any) -> bool:
    """Whether a refusal names what is missing (lesson 4): a list of missing things or a reason sentence."""
    if isinstance(answer, str):
        try:
            answer = json.loads(answer)
        except ValueError:
            return False
    if not isinstance(answer, Mapping):
        return False
    holders: list[Mapping] = []

    def collect(value: Any, depth: int) -> None:
        if isinstance(value, Mapping) and depth <= 4:
            holders.append(value)
            for key in ("data", "error", "details", "health", "job", "engine"):
                collect(value.get(key), depth + 1)
    collect(answer, 0)
    for holder in holders:
        for key in _CAUSE_LIST_KEYS:
            value = holder.get(key)
            if isinstance(value, list) and any(isinstance(item, str) and item.strip() for item in value):
                return True
        for key in _CAUSE_TEXT_KEYS:
            value = holder.get(key)
            if isinstance(value, str) and value.strip() and value.strip().rstrip(".").split(": ")[-1] not in _GENERIC_SENTENCES:
                return True
        # a job row's own failure: a specific code plus its sentence ("take_interrupted": "The take was stopped")
        if isinstance(holder.get("code"), str) and holder["code"] not in _GENERIC_CODES and isinstance(holder.get("error"), str) \
                and holder["error"].strip():
            return True
    return False


def refusal_kind(answer: Any) -> str:
    return REFUSED if names_cause(answer) else REFUSED_NO_CAUSE


# ------------------------------------------------------------------------------------------------ resume ledger
class Ledger:
    """Append-only intent/result record per (phase, target), written before every submit.

    A rerun reads it: a job with an intent and no result is polled again under the SAME ids (the product's own
    idempotency: operation_id / client_request_id / request_id), never sent as a new job.
    """

    def __init__(self, path: Path, binding: Mapping[str, Any] | None = None):
        self.path = Path(path)
        self.rows: dict[str, dict[str, Any]] = {}
        # w45-s18 item 2: engine address, ComfyUI version and plugin tree (commit, dirty flag, tree hash) of this run;
        # a result or an intent written under another binding is never reused (stale, rerun).
        self.binding = dict(binding) if binding is not None else None
        if self.path.is_file():
            doc = json.loads(self.path.read_text(encoding="utf-8"))
            if doc.get("schema") != LEDGER_SCHEMA:
                raise ValueError(f"{self.path} is not a release-run ledger")
            self.rows = dict(doc.get("rows") or {})

    @staticmethod
    def key(phase: str, target_id: str) -> str:
        return f"{phase}:{target_id}"

    def get(self, phase: str, target_id: str) -> dict[str, Any] | None:
        return self.rows.get(self.key(phase, target_id))

    def put(self, phase: str, target_id: str, **values: Any) -> dict[str, Any]:
        row = {**(self.rows.get(self.key(phase, target_id)) or {}), **values}
        if values.get("intent"):
            # A new attempt must never inherit a previous attempt's proof.
            row["result"] = None
            row.pop("result_binding", None)
            row["attempt_binding"] = dict(self.binding) if self.binding is not None else None
        if values.get("result"):
            row["result_binding"] = dict(self.binding) if self.binding is not None else None
        if self.binding is not None and (values.get("result") or values.get("intent")):
            row["binding"] = dict(self.binding)  # legacy readers and stored evidence
        self.rows[self.key(phase, target_id)] = row
        self._write()
        return row

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps({"schema": LEDGER_SCHEMA, "rows": self.rows}, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(temp, self.path)

    def bound(self, phase: str, target_id: str) -> bool:
        """The row was written for this run's engine, version and tree (always true for an unbound reader)."""
        row = self.get(phase, target_id) or {}
        identity = "result_binding" if row.get("result") else "attempt_binding"
        if self.binding is not None:
            b = self.binding
            known = lambda value: isinstance(value, str) and bool(value.strip()) and value.strip().lower() != "unknown"  # noqa: E731
            if (not known(b.get("engine")) or not known(b.get("comfyui_version")) or not known(b.get("commit"))
                    or type(b.get("dirty")) is not bool or (b["dirty"] and not known(b.get("tree_hash")))):
                return False
        return self.binding is None or row.get(identity, row.get("binding")) == self.binding

    def resumable(self, phase: str, target_id: str) -> bool:
        """An intent was written and no result came back: poll it again, never submit anew."""
        row = self.get(phase, target_id)
        return bool(row and row.get("intent") and not row.get("result") and self.bound(phase, target_id))

    def finished(self, phase: str, target_id: str) -> bool:
        row = self.get(phase, target_id)
        return bool(row and (row.get("result") or {}).get("ok") and self.bound(phase, target_id))

    def current(self, phase: str, target_id: str) -> dict[str, Any] | None:
        """The stored result as proof for this run, or a failing STALE cell naming whose result it was."""
        row = self.get(phase, target_id) or {}
        result = row.get("result")
        if not result or self.bound(phase, target_id):
            return result
        was = row.get("binding") or {}
        return {"ok": False, "kind": STALE, "stored": {"kind": result.get("kind"), "binding": was},
                "reason": "stale, rerun: stored for " + (", ".join(f"{k} {was.get(k)}" for k in sorted(self.binding)
                                                               if was.get(k) != self.binding.get(k)) or "an unbound run")}


class JobCap:
    """The hard cap on jobs per invocation; the caller raises it explicitly (``--max-jobs``)."""

    def __init__(self, limit: int):
        if limit < 0:
            raise ValueError("--max-jobs must be 0 or more")
        self.limit, self.used = limit, 0

    def take(self) -> bool:
        if self.used >= self.limit:
            return False
        self.used += 1
        return True


# ------------------------------------------------------------------------------------------------ verdict and table
def phase_ok(row: Mapping[str, Any], phase: str) -> bool:
    cell = row.get(phase)
    return isinstance(cell, Mapping) and cell.get("ok") is True


def verdict(rows: Iterable[Mapping[str, Any]], phases: Iterable[str], allow_uncovered: bool = False) -> tuple[int, list[str]]:
    """Exit 0 only when every selected target is ready (A) and its job came back in every selected job phase.

    A target the run has no job for fails phases B and C, unless ``allow_uncovered`` (the caller's explicit
    ``--allow-uncovered``): then it is still listed, as a warning line, and does not fail the verdict.
    """
    failures = []
    phases = tuple(phases)
    for row in rows:
        for phase in phases:
            cell = row.get(phase)
            if phase == "A" or (row.get("job", True)):
                if not phase_ok(row, phase):
                    kind = (cell or {}).get("kind") if isinstance(cell, Mapping) else "missing"
                    failures.append(f"{row['target']} phase {phase}: {kind or 'missing'}")
            elif isinstance(cell, Mapping) and cell.get("ok") is False and cell.get("kind") not in (SKIPPED,):
                failures.append(f"{row['target']} phase {phase}: {cell.get('kind')}")
        if not row.get("job", True) and any(p in phases for p in ("B", "C")) and not allow_uncovered:
            failures.append(f"{row['target']}: no job in this run ({row.get('no_job') or 'not covered'})")
    return (0 if not failures else 1), failures


def excused(rows: Iterable[Mapping[str, Any]], phases: Iterable[str], allow_uncovered: bool) -> list[str]:
    """The rows ``--allow-uncovered`` kept out of the verdict (a target without a job in a job phase)."""
    phases = tuple(phases)
    if not allow_uncovered or not any(p in phases for p in ("B", "C")):
        return []
    return [str(row["target"]) for row in rows if not row.get("job", True)]


def _cell(row: Mapping[str, Any], phase: str, phases: tuple[str, ...]) -> str:
    if phase not in phases:
        return "-"
    cell = row.get(phase)
    if not isinstance(cell, Mapping):
        if not row.get("job", True) and phase != "A":
            return "excused" if row.get("excused") else "no job"
        return "missing"
    if cell.get("ok"):
        return "ready" if phase == "A" else "ok"
    return cell.get("kind") or "failed"


def table(rows: Iterable[Mapping[str, Any]], phases: Iterable[str], engine_version: str | None) -> str:
    """One row per target: ready on engine <version>, page job, agent job, seconds, reason."""
    phases = tuple(phases)
    head = f"| target | kind | ready on engine {engine_version or 'unknown'} | page job | agent job | seconds | reason |"
    lines = [head, "|---|---|---|---|---|---|---|"]
    for row in rows:
        seconds = [str(round(row[p]["seconds"], 1)) for p in ("B", "C")
                   if isinstance(row.get(p), Mapping) and isinstance(row[p].get("seconds"), (int, float))]
        reasons = []
        for phase in ("A", "B", "C"):
            cell = row.get(phase)
            if phase in phases and isinstance(cell, Mapping) and not cell.get("ok") and cell.get("reason"):
                reasons.append(f"{phase}: {cell['reason']}")
        if not row.get("job", True) and row.get("no_job"):
            reasons.append(f"{'no job, excused by --allow-uncovered' if row.get('excused') else 'no job'}: {row['no_job']}")
        reason = "; ".join(reasons).replace("|", "/").replace("\n", " ")
        lines.append(f"| {row['target']} | {row.get('kind', '')} | {_cell(row, 'A', phases)} | {_cell(row, 'B', phases)} | "
                     f"{_cell(row, 'C', phases)} | {' / '.join(seconds) or '-'} | {reason[:400]} |")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------------------ the run's own records
# w45-s8: the product keeps machine-local records (job authors, voice and music state, footage indexes, model hashes)
# under <LOCALAPPDATA>/hermes (dashboard/local_data records_base; LOCALAPPDATA wins on every platform, macOS and Linux
# included) and its optional engines under the same base. The run sets both bases under --out for itself, before the
# product is loaded, so who starts it and with which script no longer matters. Nothing is read from the machine's own
# folder: the run's jobs need no installed engine (a full run passed with an empty base, w45-s6 item 4).
RECORDS_FOLDER = "machine-local"
HOME_FOLDER = "hermes-home"


def own_environment(out: Path) -> dict[str, str]:
    """The variables the run sets before loading the product: Hermes home and records base, both under ``out``."""
    out = Path(out)
    return {"HERMES_HOME": str(out / HOME_FOLDER), "LOCALAPPDATA": str(out / RECORDS_FOLDER)}


def agent_root(environ: Mapping[str, str], home: Path) -> Path:
    """The Hermes agent code, read from the environment the run was STARTED with (before ``own_environment``):
    ``HERMES_AGENT_ROOT``, else ``<LOCALAPPDATA>/hermes/hermes-agent``, else ``<home>/AppData/Local/hermes/hermes-agent``."""
    configured = (environ.get("HERMES_AGENT_ROOT") or "").strip()
    if configured:
        return Path(configured)
    base = (environ.get("LOCALAPPDATA") or "").strip()
    return (Path(base) if base else Path(home) / "AppData" / "Local") / "hermes" / "hermes-agent"


def inside(path: str | Path, folder: str | Path) -> bool:
    """True when ``path`` is ``folder`` or below it (resolved, case as the file system compares it)."""
    try:
        Path(os.path.normcase(Path(path).resolve())).relative_to(os.path.normcase(Path(folder).resolve()))
        return True
    except ValueError:
        return False


def smallest_controls(controls: Iterable[Mapping[str, Any]], seed: int) -> dict[str, Any]:
    """The smallest sensible job: fixed seed, smallest size/length a control allows, the target's own step default.

    Only controls named here are set; every other control keeps the target's default (it is left out).
    """
    values: dict[str, Any] = {}
    for control in controls:
        cid = control.get("id")
        if cid == "seed":
            low, high = control.get("min", 0), control.get("max", 2**31 - 1)
            values[cid] = min(max(seed, low if isinstance(low, int) else 0), high if isinstance(high, int) else seed)
        elif cid in ("megapixels", "duration_seconds", "length", "bars"):
            options = control.get("options")
            if isinstance(options, list) and options and all(isinstance(o, (int, float)) and not isinstance(o, bool) for o in options):
                values[cid] = min(options)
            elif isinstance(control.get("min"), (int, float)) and not isinstance(control.get("min"), bool):
                values[cid] = control["min"]
        elif cid == "batch":
            values[cid] = 1
    return values


__all__ = [name for name in dir() if not name.startswith("_")]
