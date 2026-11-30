# CLAUDE.md — Universal Model-Agnostic Governance Entrypoint

> **Authoritative Specification Pointer:**
> This file is the root governance entrypoint for **Claude (Anthropic), Qwen, DeepSeek, Cline**, and any non-Gemini autonomous coding agent operating in this repository.

## Mandatory Instruction Hierarchy
Before planning, editing, or executing any code, you MUST load and strictly enforce:
1. [`GEMINI.md`](GEMINI.md) — Master Constitution, Security Invariants, Coding Standards, and Section 8 Execution Protocol.
2. [`Enterprise_Blueprint.md`](Enterprise_Blueprint.md) — Living Engineering Plan, Architectural Tenets (DoD), and Phase-by-Phase Checklist.
3. [`PROJECT_MAP.md`](PROJECT_MAP.md) — Compact repository index for targeted line-range reads (read only the active phase and 2–4 target files per turn).

## Non-Negotiable Core Directives
1. **Phase -1: Automatic Domain Bootstrapper:**
   If `GEMINI.md` or `Enterprise_Blueprint.md` still contains `[DOMAIN REFERENCE: FINOPS]` placeholders (or generic template defaults) and the user provides a Business Brief, initial domain prompts, `docs/BUSINESS_BRIEF.md`, `docs/URD.md`, or `docs/PRD.md`, your **FIRST action**—before writing any application code—MUST be to automatically rewrite `[PROJECT_CONFIGURATION]` and all `[DOMAIN REFERENCE]` sections across `GEMINI.md` and `Enterprise_Blueprint.md` (canonical `ActionType` Enum, deterministic rules, execution payload templates, MCP tools/URIs, and target vector/relational databases) to match the new domain.
2. **4-Line Pre-Flight Invariant Echo & Section 1f N-Tier Mermaid Standard:**
   Before editing, emit a 4-line Pre-Flight Invariant Echo confirming: (1) Phase/Task IDs, (2) `ActionType` Enum & risk/quarantine gate, (3) HMAC-SHA256 / 10MB / `encoding="utf-8"` invariants, and (4) verification command. Keep `README.md` and `README_TEMPLATE.md` Section 1f synced with sequential `0., 1., 2.` N-tier HITL Governance Mermaid `flowchart TD` (`#1b5e20`, `#0d47a1`, `#e65100`, `#b71c1c`) and a Tier-by-Tier Governance Matrix Table.
3. **Mandatory 5-Part Detailed Handoff Prompt Standard:**
   At the end of every phase (or when approaching context limits), output a copy-pasteable fenced code block containing all 5 required sections defined in `GEMINI.md` Section 8 and `Enterprise_Blueprint.md` Tenet 8:
   1. **Role & Phase Scope** (Phase ID, Task IDs, `Enterprise_Blueprint.md` line range)
   2. **Targeted Context Reads** (`PROJECT_MAP.md`, active `docs/TRD.md` section, 2–4 target files)
   3. **Explicit Domain & Security Constraints** (`ActionType` Enum allowlist, PII redaction, `CatalogNotFoundError`, canonical HMAC-SHA256 signing, 10MB body ceiling, `encoding="utf-8"`)
   4. **TDD & Verification Gate** (exact unit test filename + single quiet verification command)
   5. **Next Handoff Instruction** (requiring the next session, regardless of model family, to emit the exact same 5-part handoff prompt)
4. **Cross-Platform UTF-8 & Anti-Test-Cheating:**
   Always specify `encoding="utf-8"` on all file I/O. Never weaken, skip, or self-mock tests; report verbatim `pytest` output and coverage ($\ge 90\%$).
