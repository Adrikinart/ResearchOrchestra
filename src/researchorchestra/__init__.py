"""ResearchOrchestra: local orchestration, provenance, and evidence handoffs between
NanoResearch (research planning/experiments/analysis) and PaperOrchestra (manuscripts).

The deterministic Python layer in this package owns state, validation, execution
records, hashes, evidence snapshots and audits. Literature interpretation, coding,
analysis, writing and semantic review are performed by the host Claude Code session
following task packets that this package prepares and later validates.
"""

__version__ = "0.1.0"
SCHEMA_VERSION = "1.0"
