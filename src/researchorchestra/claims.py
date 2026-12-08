"""Claim registry, deterministic consistency checks, and release conditions.

Checks are deliberately separated:

* source existence   - does every evidence reference resolve in the manuscript's snapshot?
* numeric agreement  - do numbers on the annotated manuscript line match the referenced
                       recorded values under the export's display rounding?
* bibliographic identity - is each cited key present in refs.bib *and* verified in
                       PaperOrchestra's citation_pool.json?
* semantic support   - only a recorded judgment (reviewer + rationale); never inferred.

No check here determines the truth of prose. Outcomes per claim are ``consistent``,
``unsupported``, ``needs_review`` or ``cannot_verify`` with reasons. Release readiness is a
list of independent conditions; an average coverage percentage never passes a headline claim.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from researchorchestra.adapters.paperorchestra import installed_revision, po_paths, run_script
from researchorchestra.errors import ROError
from researchorchestra.evidence import snapshot_freshness, verify_snapshot
from researchorchestra.project import Study
from researchorchestra.schemas.records import ClaimRegistry, SemanticReview
from researchorchestra.state import StageItem
from researchorchestra.util import (
    atomic_write_json,
    atomic_write_text,
    dump_yaml,
    read_json,
    read_yaml,
    sha256_file,
    utcnow,
)

ANNOTATION = re.compile(r"%\s*ro-claim:\s*(C\d{3,}(?:\s*,\s*C\d{3,})*)")
NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?:\s*\\?%)?")
STRIP_CMDS = re.compile(r"\\(?:cite[a-z]*|ref|cref|Cref|eqref|label|includegraphics|url|href|input|bibliography"
                        r"|bibliographystyle|usepackage|documentclass)(?:\[[^\]]*\])?\{[^}]*\}")
# Digits that are not quantities. Each pattern is matched against the text just before a number.
# - identifier: a study record id such as exp-012, h-011, F-054, ev-0010, T-0034, ms-0002 (letters, hyphen, digits);
# - reference: a section, figure, table, equation or appendix number (§4.1, \S 4.1, Fig. 15, Table 2, Eq.~3);
# - year: a four-digit year after a name or "et al." (Lavoue 2018, Wang et al. 2018, ICCV 2027, Smith et al. (2020));
# - ordinal: an integer with st/nd/rd/th (the 95th percentile).
_ID_BEFORE = re.compile(r"[A-Za-z]-$")
_REF_BEFORE = re.compile(r"(?:§|\\S|\b(?:Figs?\.|Figures?|Tables?|Tabs?\.|Sec\.|Sections?|Eqs?\.|Equations?"
                         r"|Appendix|Alg\.|Algorithm))[\s~]*$")
_YEAR_BEFORE = re.compile(r"(?:\bet al\.,?|\b[A-Z][^\s,;:()]{2,},?)[\s~]+\(?$")


def registry_path(study: Study, ms_id: str) -> Path:
    return study.manuscript_dir(ms_id) / "ro" / "claims.yaml"


def load_registry(study: Study, ms_id: str) -> ClaimRegistry:
    p = registry_path(study, ms_id)
    if not p.exists():
        raise ROError(f"claim registry missing: {study.rel(p)}",
                      hint="the writing task must create it (see .researchorchestra/reference/handoff-protocol.md)")
    try:
        reg = ClaimRegistry.model_validate(read_yaml(p) or {})
    except Exception as exc:  # pydantic ValidationError or YAML error
        raise ROError(f"invalid claim registry {study.rel(p)}: {exc}") from None
    if reg.manuscript_id != ms_id:
        raise ROError(f"claim registry manuscript_id {reg.manuscript_id} != {ms_id}")
    ids = [c.id for c in reg.claims]
    if len(ids) != len(set(ids)):
        raise ROError("claim ids must be unique")
    return reg


def save_registry(study: Study, ms_id: str, reg: ClaimRegistry) -> None:
    atomic_write_text(registry_path(study, ms_id), dump_yaml(reg.model_dump(mode="json", exclude_none=True)))


def tex_claim_annotations(tex: Path) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for i, line in enumerate(tex.read_text(errors="replace").splitlines(), start=1):
        m = ANNOTATION.search(line)
        if not m:
            continue
        content = line[: m.start()]
        for cid in re.split(r"\s*,\s*", m.group(1)):
            out.setdefault(cid, []).append({"line": i, "text": content.strip()})
    return out


def _macros(study: Study, ms_id: str) -> dict[str, str]:
    p = study.manuscript_dir(ms_id) / "ro" / "result_macros.tex"
    out = {}
    if p.exists():
        for m in re.finditer(r"\\newcommand\{\\(\w+)\}\{([^}]*)\}", p.read_text()):
            out[m.group(1)] = m.group(2)
    return out


def extract_numbers(text: str, macros: dict[str, str] | None = None, latex: bool = True) -> list[dict]:
    """Numbers in one line of text, each marked trivial or not. latex=False reads Markdown: '%' is a percent sign,
    not the start of a comment, so numbers after it on the line are still checked."""
    if macros:
        text = re.sub(r"\\(ro[A-Za-z]+)\b", lambda m: macros.get(m.group(1), m.group(0)), text)
    text = text.replace("\u2212", "-")  # the typographic minus sign: "−0.1457" is the recorded -0.1457
    text = re.sub(r"(?<![\w.])\d{4}-\d{2}-\d{2}(?:T[\d:.]+Z?)?(?!\w|\.\d)", " ", text)  # ISO dates (also in file names) are labels
    # strip the comment part of a LaTeX line (unescaped %) before parsing numbers
    if latex:
        text = re.split(r"(?<!\\)%", text, maxsplit=1)[0]
    text = re.sub(r"\\S(?![a-zA-Z])", "§", text)  # LaTeX section sign, before command names are dropped
    text = STRIP_CMDS.sub(" ", text)
    text = re.sub(r"\\[a-zA-Z]+\*?", " ", text)  # remaining command names (numbers in args are kept)
    out = []
    for m in NUMBER.finditer(text):
        raw = m.group(0)
        pct = raw.endswith("%")
        num = raw.rstrip("%").rstrip("\\").strip()
        try:
            val = float(num)
        except ValueError:
            continue
        decimals = len(num.split(".")[1]) if "." in num else 0
        before = text[max(0, m.start() - 40):m.start()]
        kind = "number"
        if _ID_BEFORE.search(before) and decimals == 0 and not pct:
            kind = "identifier"
        elif decimals == 0 and not pct and re.match(r"(?:st|nd|rd|th)\b", text[m.end():]):
            kind = "ordinal"  # the 95th percentile, the 2nd rung: a label, not a quantity
        elif _REF_BEFORE.search(before) and not pct:
            kind = "reference"
        elif (decimals == 0 and not pct and len(num.lstrip("-")) == 4 and 1900 <= val <= 2100
              and _YEAR_BEFORE.search(before)):
            kind = "year"
        trivial = kind != "number" or (decimals == 0 and not pct and abs(val) <= 10)
        out.append({"raw": raw, "value": val, "decimals": decimals, "percent": pct, "trivial": trivial,
                    "kind": kind})
    return out


def number_matches(n: dict, raw_value: float) -> bool:
    half = 0.5 * 10 ** (-n["decimals"]) + 1e-12
    cands = [raw_value]
    if n["percent"]:
        cands.append(raw_value * 100.0)
    return any(abs(n["value"] - c) <= half for c in cands)


def _bib_keys(bib: Path) -> set[str]:
    if not bib.exists():
        return set()
    return set(re.findall(r"@\w+\s*\{\s*([^,\s]+)\s*,", bib.read_text(errors="replace")))


def _verified_keys(pool: Path, sources: list[str] | None = None) -> set[str]:
    sources = sources if sources is not None else ["semantic_scholar"]
    if not pool.exists():
        return set()
    try:
        data = json.loads(pool.read_text())
    except json.JSONDecodeError:
        return set()
    out = set()
    for p in data.get("papers", []) if isinstance(data, dict) else []:
        if isinstance(p, dict) and p.get("bibtex_key") and p.get("verified_via") in sources:
            out.add(p["bibtex_key"])
    return out


def _snapshot_records(study: Study, snap_id: str) -> dict[str, dict]:
    d = study.snapshot_dir(snap_id) / "records"
    out = {}
    for name in ("metric_records.json", "aggregates.json"):
        if (d / name).exists():
            for r in read_json(d / name):
                out[r["id"]] = r
    return out


def parameter_values(study: Study, snap_id: str) -> list[float]:
    """Recorded descriptive parameters that may appear next to results: numbers in condition labels,
    configuration values and overrides, seeds, split sizes, n_units, uncertainty level (as %) and
    resample counts. They come from snapshot records, so they are traceable, but they are not
    results; a claim's results must still match its own evidence."""
    import re as _re

    vals: set[float] = set()
    d = study.snapshot_dir(snap_id) / "records"

    def add(v):
        if isinstance(v, bool):
            return
        if isinstance(v, int | float):
            vals.add(float(v))
        elif isinstance(v, str):
            for m in _re.findall(r"-?\d+(?:\.\d+)?", v):
                vals.add(float(m))

    from researchorchestra.util import read_structured

    for f in sorted((d / "definitions").glob("*.yaml")):
        defn = read_structured(f) or {}
        for c in defn.get("conditions", []):
            add(c.get("label", ""))
            for v in (c.get("config_overrides") or {}).values():
                add(v)
        for sd in defn.get("seeds", []):
            add(sd)
    for f in sorted((d / "configs").glob("*")) if (d / "configs").exists() else []:
        cfg = read_structured(f) if f.suffix in {".yaml", ".yml", ".json"} else {}
        for v in (cfg or {}).values():
            if isinstance(v, int | float) and not isinstance(v, bool):
                vals.add(float(v))
    for f in sorted((d / "datasets").glob("*.json")):
        for v in (read_json(f).get("split_sizes") or {}).values():
            add(v)
    for r in read_json(d / "metric_records.json") if (d / "metric_records.json").exists() else []:
        add(r.get("n_units"))
        u = r.get("uncertainty") or {}
        if u.get("level") is not None:
            vals.add(float(u["level"]) * 100.0)
            vals.add(float(u["level"]))
        add(u.get("n_resamples"))
    return sorted(vals)


def _manuscript_tex(study: Study, ms_id: str, em: dict) -> Path | None:
    ws = study.abs(em["workspace"])
    for cand in (ws / "final" / "paper.tex", ws / "drafts" / "paper.tex"):
        if cand.exists():
            return cand
    return None


# ======================================================================= audit


def audit_claims(study: Study, ms_id: str, run_upstream: bool = True) -> dict[str, Any]:
    mdir = study.manuscript_dir(ms_id)
    em_path = mdir / "ro" / "export_manifest.json"
    if not em_path.exists():
        raise ROError(f"unknown manuscript {ms_id}")
    em = read_json(em_path)
    snap_id = em["snapshot_id"]
    cell_map = {c["cell"]: c for c in read_json(mdir / "ro" / "cell_map.json")}
    records = _snapshot_records(study, snap_id)
    macros = _macros(study, ms_id)
    tex = _manuscript_tex(study, ms_id, em)
    ws = study.abs(em["workspace"])
    bib_keys = _bib_keys(ws / "refs.bib")
    verified = _verified_keys(ws / "citation_pool.json", study.config.release.verified_citation_sources)
    params = parameter_values(study, snap_id)
    report: dict[str, Any] = {"manuscript": ms_id, "snapshot": snap_id, "audited_at": utcnow(),
                              "manuscript_source": study.rel(tex) if tex else None, "claims": [],
                              "manuscript_checks": {}, "upstream": {}}
    ann = tex_claim_annotations(tex) if tex else {}
    try:
        reg = load_registry(study, ms_id)
        report["registry"] = study.rel(registry_path(study, ms_id))
    except ROError as exc:
        reg = None
        report["registry_error"] = str(exc)
    if reg is not None and reg.snapshot_id != snap_id:
        report["registry_error"] = f"registry declares snapshot {reg.snapshot_id}, manuscript uses {snap_id}"
    claim_values: dict[str, list[float]] = {}
    for claim in (reg.claims if reg else []):
        vs: list[float] = []
        for ev in claim.evidence:
            if ev.snapshot_id and ev.snapshot_id != snap_id:
                continue
            c = cell_map.get(ev.cell) if ev.cell else None
            if c is not None and c["raw"] is not None:
                vs.append(float(c["raw"]))
            r = records.get(ev.metric_record) if ev.metric_record else None
            if r is not None and r.get("value") is not None:
                vs.append(float(r["value"]))
                if r.get("uncertainty") and r["uncertainty"].get("value") is not None:
                    vs.append(float(r["uncertainty"]["value"]))
        claim_values[claim.id] = vs
    line_values: dict[int, list[float]] = {}
    for cid, locs_ in ann.items():
        for loc in locs_:
            line_values.setdefault(loc["line"], []).extend(claim_values.get(cid, []))
    for claim in (reg.claims if reg else []):
        reasons: list[str] = []
        checks: dict[str, Any] = {}
        unsupported = cannot = review = False
        # ---- source existence
        values: list[float] = []
        src = []
        for ev in claim.evidence:
            if ev.snapshot_id and ev.snapshot_id != snap_id:
                unsupported = True
                reasons.append(f"evidence references snapshot {ev.snapshot_id}, manuscript uses {snap_id}")
                src.append({"ref": ev.model_dump(exclude_none=True), "exists": False})
                continue
            if ev.cell:
                c = cell_map.get(ev.cell)
                ok = c is not None
                if not ok:
                    unsupported = True
                    reasons.append(f"broken evidence reference: cell {ev.cell} not in export cell map")
                elif c["raw"] is not None:
                    values.append(float(c["raw"]))
                src.append({"ref": ev.cell, "exists": ok})
            if ev.metric_record:
                r = records.get(ev.metric_record)
                ok = r is not None
                if not ok:
                    unsupported = True
                    reasons.append(f"broken evidence reference: record {ev.metric_record} not in snapshot")
                elif r.get("value") is not None:
                    values.append(float(r["value"]))
                    if r.get("uncertainty") and r["uncertainty"].get("value") is not None:
                        values.append(float(r["uncertainty"]["value"]))
                src.append({"ref": ev.metric_record, "exists": ok})
        checks["source_existence"] = src
        needs_evidence = claim.kind in ("headline_result", "numeric_result", "comparison") or claim.headline
        if needs_evidence and not claim.evidence:
            unsupported = True
            reasons.append("result claim has no evidence reference")
        if claim.kind == "cited_fact" and not claim.literature:
            unsupported = True
            reasons.append("cited fact has no literature reference")
        # ---- location & numeric agreement
        locs = ann.get(claim.id, [])
        checks["locations"] = [{"line": x["line"]} for x in locs]
        if not locs:
            cannot = True
            reasons.append("claim annotation `% ro-claim: " + claim.id + "` not found in manuscript source"
                           if tex else "no manuscript source to locate the claim")
        num_checks = []
        for loc in locs:
            allowed = line_values.get(loc["line"], values)  # union over all claims annotated on this line
            for n in extract_numbers(loc["text"], macros):
                if n["trivial"]:
                    continue
                ok = any(number_matches(n, v) for v in allowed)
                if not ok and any(n["value"] == v for v in params):
                    num_checks.append({"line": loc["line"], "number": n["raw"], "matches_evidence": False,
                                       "classified_as": "recorded parameter (not a result)"})
                    continue
                num_checks.append({"line": loc["line"], "number": n["raw"], "matches_evidence": ok})
                if not ok:
                    unsupported = True
                    reasons.append(f"line {loc['line']}: number {n['raw']} does not match any referenced "
                                   "recorded value at display rounding")
        checks["numeric_agreement"] = num_checks
        # ---- bibliographic identity
        bib = []
        for key in claim.literature:
            if key not in bib_keys:
                unsupported = True
                reasons.append(f"citation key {key} not in refs.bib")
                bib.append({"key": key, "in_bib": False, "verified": False})
            elif key not in verified:
                cannot = True
                reasons.append(f"citation key {key} present but not verified in citation_pool.json")
                bib.append({"key": key, "in_bib": True, "verified": False})
            else:
                bib.append({"key": key, "in_bib": True, "verified": True})
        checks["bibliographic_identity"] = bib
        # ---- deterministic outcome
        if unsupported:
            outcome = "unsupported"
        elif cannot:
            outcome = "cannot_verify"
        elif claim.kind in ("qualitative", "method_description") and not claim.evidence:
            outcome = "needs_review"
            reasons.append("qualitative claim: deterministic checks cannot establish support")
            review = True
        else:
            outcome = "consistent"
        sem = claim.review.model_dump(mode="json") if claim.review else {"verdict": "not_reviewed"}
        report["claims"].append({"id": claim.id, "kind": claim.kind, "headline": claim.headline,
                                 "deterministic_outcome": outcome, "reasons": reasons, "checks": checks,
                                 "semantic_review": sem, "needs_semantic_review": review or claim.review is None})
    # ---- manuscript-level checks
    mc = report["manuscript_checks"]
    inputs_changed = [rel for rel, sha in em["inputs"].items()
                      if not (ws / rel).is_file() or sha256_file(ws / rel) != sha]
    mc["inputs_unchanged"] = {"passed": not inputs_changed, "changed": inputs_changed}
    ver = verify_snapshot(study, snap_id)
    mc["snapshot_artifacts_valid"] = {"passed": ver["ok"], "problems": ver["problems"]}
    fresh = snapshot_freshness(study, study.snapshot(snap_id))
    st = study.state.read()
    mc["snapshot_current"] = {"passed": fresh["current"] and st.active_snapshot == snap_id,
                              "active_snapshot": st.active_snapshot, **fresh}
    try:
        rev = installed_revision(study)
    except ROError:
        rev = None
    mc["integration_revision_current"] = {"passed": rev == em["paperorchestra"]["commit"],
                                          "export_revision": em["paperorchestra"]["commit"], "installed": rev}
    snap = study.snapshot(snap_id)
    missing = [e for e in study.config.release.required_experiments
               if e not in {x.id for x in snap.experiments}]
    mc["required_experiments_present"] = {"passed": not missing, "missing": missing,
                                          "required": study.config.release.required_experiments}
    unregistered: list[dict] = []
    table_mismatch: list[dict] = []
    if tex:
        lines = tex.read_text(errors="replace").splitlines()
        in_abs = in_tab = False
        all_vals = [float(c["raw"]) for c in cell_map.values() if c["raw"] is not None]
        for i, line in enumerate(lines, start=1):
            if "\\begin{abstract}" in line:
                in_abs = True
            if "\\begin{tabular" in line:
                in_tab = True
            nums = [n for n in extract_numbers(line, macros) if not n["trivial"]
                    and not any(n["value"] == v for v in params)]
            if in_abs and nums and not ANNOTATION.search(line):
                unregistered.append({"line": i, "numbers": [n["raw"] for n in nums]})
            if in_tab and nums:
                bad = [n["raw"] for n in nums if not any(number_matches(n, v) for v in all_vals)]
                if bad:
                    table_mismatch.append({"line": i, "numbers": bad})
            if "\\end{abstract}" in line:
                in_abs = False
            if "\\end{tabular" in line:
                in_tab = False
    mc["abstract_numbers_registered"] = {"passed": not unregistered, "unregistered": unregistered}
    mc["table_values_match_evidence"] = {"passed": not table_mismatch, "mismatches": table_mismatch}
    # ---- upstream checks (raw reports retained; heuristic, not proof)
    audit_dir = mdir / "ro" / "audits" / utcnow().replace(":", "").replace(".", "")
    if run_upstream and tex:
        audit_dir.mkdir(parents=True, exist_ok=True)
        paths = po_paths(study)
        log = ws / "inputs" / "experimental_log.md"
        ups = {
            "claim_evidence_gate": [str(paths["gate"]), "--paper", str(tex), "--log", str(log),
                                    "--out", str(audit_dir / "claim_evidence_report.json")],
            "numeric_consistency": [str(paths["numeric"]), "--paper", str(tex), "--log", str(log),
                                    "--out", str(audit_dir / "numeric_report.json")],
            "anti_leakage_check": [str(paths["leak"]), str(tex)],
            "redaction_scan": [str(paths["redaction"]), str(tex)],
            "extract_claims": [str(paths["extract"]), "--paper", str(tex), "--out", str(audit_dir / "claims.json")],
            "log_provenance_strict": [str(paths["provenance"]), "--log", str(log), "--root",
                                      str(study.snapshot_dir(snap_id)), "--strict"],
            "metric_sanity": [str(paths["sanity"]), "--log", str(log), "--paper", str(tex)],
        }
        limit = study.config.manuscript.upstream_check_timeout_seconds
        for name, argv in ups.items():
            res = run_script(argv, timeout=limit)
            atomic_write_text(audit_dir / f"{name}.stdout.txt", res["stdout"])
            atomic_write_text(audit_dir / f"{name}.stderr.txt", res["stderr"])
            report["upstream"][name] = {"exit_code": res["exit_code"],
                                        "timed_out": res["timed_out"],
                                        "timeout_seconds": res["timeout_seconds"],
                                        "raw_output": study.rel(audit_dir / f"{name}.stdout.txt"),
                                        "interpretation": ("timed out: no result; raise "
                                                           "manuscript.upstream_check_timeout_seconds and re-run"
                                                           if res["timed_out"] else
                                                           "upstream heuristic check; retained as-is, not proof of "
                                                           "scientific validity")}
    counts: dict[str, int] = {}
    for c in report["claims"]:
        counts[c["deterministic_outcome"]] = counts.get(c["deterministic_outcome"], 0) + 1
    report["summary"] = counts
    audit_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(audit_dir / "audit.json", report)
    report["report_path"] = study.rel(audit_dir / "audit.json")
    with study.state.transaction("ro audit claims", f"audit {ms_id}") as stx:
        stx.upsert(StageItem(id=f"manuscript:{ms_id}:audit", kind="claim_audit", status="completed",
                             depends_on=[f"manuscript:{ms_id}:write"], completed_at=report["audited_at"],
                             outputs={report["report_path"]: sha256_file(audit_dir / "audit.json")},
                             machine_validation={"status": "completed", "summary": counts},
                             detail={"report": report["report_path"]}))
    return report


# ======================================================================= release gate


def release_check(study: Study, ms_id: str, audit: dict | None = None) -> dict[str, Any]:
    audit = audit or audit_claims(study, ms_id)
    rc = study.config.release
    st = study.state.read()
    mc = audit["manuscript_checks"]
    claims = audit["claims"]
    head = [c for c in claims if c["headline"]]
    conds = []

    def cond(cid: str, desc: str, passed: bool, detail: Any = None, enforced: bool = True):
        conds.append({"id": cid, "description": desc, "passed": bool(passed), "enforced": enforced,
                      "detail": detail})

    snap_item = st.items.get(f"snapshot:{audit['snapshot']}")
    sr = (snap_item.scientific_review or {}) if snap_item else {}
    write_item = st.items.get(f"manuscript:{ms_id}:write")
    cond("R1", "evidence snapshot artifacts verify (hashes, files, external artifacts)",
         mc["snapshot_artifacts_valid"]["passed"], mc["snapshot_artifacts_valid"]["problems"])
    cond("R2", "evidence snapshot has an accepted scientific review (recorded judgment)",
         sr.get("status") in ("accepted", "accepted_with_caveats"), sr or "not reviewed",
         enforced=rc.require_snapshot_scientific_review)
    cond("R3", "manuscript uses the current, active snapshot", mc["snapshot_current"]["passed"],
         mc["snapshot_current"], enforced=not rc.allow_noncurrent_snapshot)
    cond("R4", "exported PaperOrchestra inputs are unchanged", mc["inputs_unchanged"]["passed"],
         mc["inputs_unchanged"]["changed"])
    cond("R5", "writing task completed and machine-validated",
         bool(write_item and write_item.status == "completed"), write_item.status if write_item else "no task")
    cond("R6", "at least one headline claim is registered", bool(head), [c["id"] for c in head])
    bad_head = [c["id"] for c in head if c["deterministic_outcome"] != "consistent"]
    cond("R7", "every headline claim is deterministically consistent (no averaging across claims)",
         bool(head) and not bad_head, {"failing": bad_head})

    def sem_ok(c):
        r = c["semantic_review"]
        if r.get("verdict") != "supported" or not r.get("rationale") or not r.get("reviewer"):
            return False
        return not rc.require_human_semantic_review or r.get("reviewer_kind") == "human"

    unsup_sem = [c["id"] for c in head if not sem_ok(c)]
    cond("R8", "every headline claim has a 'supported' semantic review with reviewer and rationale"
         + (" by a human" if rc.require_human_semantic_review else ""), bool(head) and not unsup_sem,
         {"missing_or_negative": unsup_sem})
    unsupported = [c["id"] for c in claims if c["deterministic_outcome"] == "unsupported"
                   or c["semantic_review"].get("verdict") == "not_supported"]
    cond("R9", "no claim is unsupported", not unsupported, unsupported, enforced=rc.block_on_any_unsupported_claim)
    cond("R10", "required experiments are in the snapshot", mc["required_experiments_present"]["passed"],
         mc["required_experiments_present"])
    cond("R11", "abstract numbers are registered claims and table values match evidence",
         mc["abstract_numbers_registered"]["passed"] and mc["table_values_match_evidence"]["passed"],
         {"abstract": mc["abstract_numbers_registered"], "tables": mc["table_values_match_evidence"]})
    cond("R12", "PaperOrchestra integration revision unchanged since export",
         mc["integration_revision_current"]["passed"], mc["integration_revision_current"])
    cond("R13", "claim registry is present and valid", "registry_error" not in audit,
         audit.get("registry_error"))
    failing = [c["id"] for c in conds if c["enforced"] and not c["passed"]]
    result = {"manuscript": ms_id, "status": "release_ready" if not failing else "not_release_ready",
              "failing_conditions": failing, "conditions": conds, "audit_report": audit.get("report_path"),
              "note": ("release_ready means the configured conditions hold; it is not a statement about "
                       "scientific validity or publication readiness")}
    with study.state.transaction("ro audit release", f"release check {ms_id}") as stx:
        stx.upsert(StageItem(id=f"manuscript:{ms_id}:release", kind="release_check",
                             status="completed" if not failing else "blocked",
                             depends_on=[f"manuscript:{ms_id}:audit"], completed_at=utcnow(),
                             detail={"status": result["status"], "failing": failing}))
    return result


def record_claim_review(study: Study, ms_id: str, claim_id: str, verdict: str, reviewer: str, reviewer_kind: str,
                        rationale: str) -> dict:
    if not rationale.strip():
        raise ROError("a semantic review requires a rationale")
    reg = load_registry(study, ms_id)
    for c in reg.claims:
        if c.id == claim_id:
            c.review = SemanticReview(verdict=verdict, reviewer=reviewer, reviewer_kind=reviewer_kind,
                                      rationale=rationale, at=utcnow())
            with study.state.lock():
                save_registry(study, ms_id, reg)
            return c.model_dump(mode="json")
    raise ROError(f"claim {claim_id} not in registry of {ms_id}")
