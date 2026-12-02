"""DETERMINISTIC TEST FIXTURE — a sample manuscript written by test code, not by PaperOrchestra.

It exists only to exercise claim auditing and release conditions offline. It must never be
counted as a live PaperOrchestra writing run.
"""

from __future__ import annotations

from researchorchestra.project import Study
from researchorchestra.util import atomic_write_text, dump_yaml, read_json

FIXTURE_LABEL = "DETERMINISTIC TEST FIXTURE: not produced by PaperOrchestra"


def write_fixture_manuscript(study: Study, ms_id: str, *, headline_value: str | None = None,
                             abstract_extra: str = "", headline_cells: list[str] | None = None,
                             literature: list[str] | None = None, bib: str = "", pool: dict | None = None) -> dict:
    mdir = study.manuscript_dir(ms_id)
    em = read_json(mdir / "ro" / "export_manifest.json")
    cells = {c["cell"]: c for c in read_json(mdir / "ro" / "cell_map.json")}
    exp = em["snapshot_id"]
    defn_id = sorted({c.split("_")[0] for c in cells})[0]
    defn = study.definition(defn_id)
    prim = next(m for m in defn.metrics if m.primary)
    base = defn.comparison.baseline
    treat = defn.comparison.treatments[0]
    cb = cells[f"{defn_id}_main/{base}/{prim.name}_mean"]
    ct = cells[f"{defn_id}_main/{treat}/{prim.name}_mean"]
    hv = headline_value if headline_value is not None else ct["display"]
    ws = study.abs(em["workspace"])
    tex = "\n".join([
        r"\documentclass{article}",
        f"% {FIXTURE_LABEL}",
        r"\begin{document}",
        r"\begin{abstract}",
        f"The treatment reached a mean {prim.name} of {hv} versus {cb['display']} for the baseline. % ro-claim: C001",
        abstract_extra,
        r"\end{abstract}",
        r"\section{Experiments}",
        "The comparison used a synthetic dataset. % ro-claim: C002",
        r"\begin{tabular}{lr}",
        f"Baseline & {cb['display']} \\\\",
        f"Treatment & {ct['display']} \\\\",
        r"\end{tabular}",
        (r"Prior work reported related effects \cite{" + ",".join(literature) + "}. % ro-claim: C003"
         if literature else ""),
        r"\end{document}",
        "",
    ])
    for sub in ("final", "drafts"):
        atomic_write_text(ws / sub / "paper.tex", tex)
    atomic_write_text(ws / "outline.json", '{"fixture": "' + FIXTURE_LABEL + '"}\n')
    if bib:
        atomic_write_text(ws / "refs.bib", bib)
    if pool is not None:
        import json

        atomic_write_text(ws / "citation_pool.json", json.dumps(pool))
    claims = [
        {"id": "C001", "kind": "headline_result", "headline": True,
         "text": f"The treatment reached a lower mean {prim.name} than the baseline.",
         "evidence": [{"cell": c} for c in (headline_cells or [ct["cell"], cb["cell"]])]},
        {"id": "C002", "kind": "qualitative", "text": "The comparison used a synthetic dataset."},
    ]
    if literature:
        claims.append({"id": "C003", "kind": "cited_fact", "text": "Prior work reported related effects.",
                       "literature": literature})
    reg = {"schema_version": "1.0", "manuscript_id": ms_id, "snapshot_id": exp, "claims": claims}
    atomic_write_text(mdir / "ro" / "claims.yaml", f"# {FIXTURE_LABEL}\n" + dump_yaml(reg))
    return {"tex": ws / "final" / "paper.tex", "claims": mdir / "ro" / "claims.yaml"}
