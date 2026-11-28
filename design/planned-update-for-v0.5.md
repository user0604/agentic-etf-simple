# Planned Updates for v0.5

> These changes introduce investor strategy as a user-facing input, source
> attribution in agent outputs, decoupled confidence/upside ticker scoring, and
> portfolio construction logic in B — replacing the current dispatch-and-merge
> approach with strategy-aware ranking, diversification, and position sizing.

---

## 1. New User Input

Strategy selector, surfaced in the frontend and passed through to Agent B:

```
strategy: "aggressive" | "medium" | "cautious"
```

Applied at **B only**. X remains strategy-agnostic — same evidence, same
confidence/upside/downside scoring regardless of profile. Avoids requiring
separate X runs per strategy, and preserves low-confidence/high-upside
("speculative asymmetric") tickers that a strategy-aware X might otherwise
suppress before B ever sees them.

Open question, not yet resolved: whether C's escalation behavior should also
vary by strategy (cautious → harder downside-specific scrutiny in later rounds).

### Build

1. Add `strategy` field to the frontend request payload (dropdown or radio,
   default `"medium"`).
2. Add `strategy: Literal["aggressive", "medium", "cautious"]` to A's request
   schema (wherever the orchestrator currently validates incoming run requests).
3. Thread `strategy` through A → B's invocation call only — no other agent (M,
   X, C, D) receives this field. If A currently passes one config object to all
   agents uniformly, split it so only B's config includes `strategy`.
4. Default to `"medium"` at the API boundary if omitted, so existing
   integrations/tests that don't pass `strategy` keep working unchanged.

### Test

- **Unit:** call B directly with each of the three strategy values plus a
  missing/`None` value; assert it defaults to `"medium"` behavior and doesn't
  raise.
- **Unit:** assert `strategy` does not appear anywhere in X's function
  signatures or call sites — regression guard for "strategy stays out of X."
- **Integration:** run the full pipeline once per strategy value on the same
  frozen input set (see §7 for how to freeze input) and confirm only B's final
  output differs — A's dispatch, M's macro context, and X's raw ticker
  evaluations should be identical across the three runs.

---

## 2. Change to X Agent Output Schema

Two additions to the existing ticker evaluation schema:

```python
sources: list[dict]  # [{type, title, url_or_doc_id, key_claim}, ...]
external_validation: str  # "agree" | "disagree" | "no_coverage"
```

- `sources` propagates citations already implicit in X's retrieval (ChromaDB
  articles, SEC/EDINET filings) forward through B and C, instead of being
  discarded after the research step. No new retrieval required.
- `external_validation` is sourced from Motley Fool specifically, used as a
  corroboration flag only. **Not folded into the base confidence score** — see
  §5 for rationale.

### Build

1. Update the ticker evaluation schema (wherever `bull_case`/`base_case`/
   `bear_case`/`confidence`/`known_catch` are currently defined — likely a
   shared Pydantic model used by X, B, and C) to add the two new fields.
2. Update X's prompt: instruct it to populate `sources` from whichever
   retrieval call produced each claim (tag ChromaDB hits and SEC/EDINET filing
   reads at the point of retrieval, not after the fact, so the mapping from
   claim → source doesn't have to be reconstructed later).
3. Add a separate, explicit Motley Fool lookup step in X's flow whose only
   output is `external_validation` — keep this call distinct from the
   sources used for the base thesis, so it's structurally impossible for it
   to leak into `confidence` scoring.
4. Update B and C's input parsing to accept (but not require) the two new
   fields, so partially-migrated outputs don't break the pipeline during
   rollout.

### Test

- **Unit:** validate the schema accepts `sources=[]` and
  `external_validation="no_coverage"` as legal defaults (covers tickers with
  no MF coverage at all).
- **Unit:** for a fixed sample ticker evaluation, assert every `key_claim` in
  `sources` is a substring/paraphrase traceable to the cited `doc_id` — catches
  hallucinated citations early.
- **Integration:** run one full X evaluation and confirm `external_validation`
  is populated independently of `confidence` — i.e. construct a test case where
  MF disagrees with a high-confidence thesis and assert `confidence` is
  unchanged by that disagreement.
- **UI smoke test:** confirm the source list renders in the existing
  in-progress source-display UI without modification to that UI's parsing
  logic (schema is additive, so this should be a non-event — treat any UI
  breakage as a signal the fields were added in a non-additive way).

---

## 3. Change to X Agent Gating Logic

Reframe "upside" as **asymmetry** (bull case vs. bear case / known-catch
severity), not raw bull-case magnitude. A large bull case paired with an
equally large bear case is volatility, not opportunity.

Gate narrowly, on the conjunction only:

```
reject ticker if (confidence == low) AND (asymmetry == unfavorable)
```

Tickers with low confidence but favorable asymmetry stay alive for B to weigh —
gating on confidence alone systematically biases toward low-beta, heavily-covered
"safe" tickers, since confidence is partly a function of evidence abundance, not
evidence quality. Disqualification criteria and evidence-count weighting feed into
the confidence score itself; no separate gate needed for these.

### Build

1. Define `asymmetry` as a derived value, not a new agent-reported field —
   compute it from existing `bull_case`/`bear_case`/`known_catch` severity
   rather than asking the LLM to self-report it directly, to avoid adding a
   third subjective number alongside confidence.
2. Implement the gate as a pure function downstream of X's raw output (e.g. a
   `should_reject(evaluation) -> bool` helper), not inline in the prompt —
   keeps the threshold logic testable and tunable without re-prompting.
3. Update X's prompt only to the extent needed to make `bull_case`/`bear_case`
   reasoning explicit enough for the asymmetry calculation to be meaningful
   (e.g. ensure bear_case consistently includes a severity/probability
   component, not just a narrative).

### Test

- **Unit:** feed `should_reject()` four synthetic cases — (low confidence,
  favorable asymmetry), (low confidence, unfavorable asymmetry), (high
  confidence, favorable), (high confidence, unfavorable) — assert only the
  second is rejected.
- **Unit:** confirm a ticker with low confidence and favorable asymmetry
  survives to B's input list (regression guard for the "don't gate on
  confidence alone" decision).
- **Regression:** re-run the v0.3 test ticker set through the new gate and
  diff against v0.3's pass/reject list — any newly-rejected ticker should be
  traceable to unfavorable asymmetry, not confidence alone.

---

## 4. Change to B Scoring Formula

Existing formula (unchanged in structure):

```
Score = base_case × confidence_weight − bear_case × (1 − confidence_weight)
```

New formula — one additional coefficient, not a rebuild:

```
Score = base_case × confidence_weight
        − bear_case × (1 − confidence_weight) × downside_aversion(strategy)
```

```
downside_aversion("cautious")  > 1   # amplifies bear-case penalty
downside_aversion("medium")    = 1   # current v0.3 behavior, unchanged
downside_aversion("aggressive") < 1  # admits favorable-asymmetry tickers
                                      # despite lower confidence
```

X's schema and logic are identical across all three strategies — only this
constant changes per user input, applied entirely inside B.

### Build

1. Add a `downside_aversion(strategy: str) -> float` lookup (simple dict or
   match statement) in B's scoring module — start with concrete values, e.g.
   `{"cautious": 1.5, "medium": 1.0, "aggressive": 0.6}`, treated as tunable
   constants, not hardcoded inline in the formula.
2. Update the existing `Score = ...` calculation to multiply the bear-case
   term by `downside_aversion(strategy)`.
3. Confirm the existing v0.3 score function still produces identical output
   when called with `strategy="medium"` — this should require no behavior
   change for current users, only an additional parameter.

### Test

- **Unit:** assert `downside_aversion("medium") == 1.0` and that
  `Score(strategy="medium")` exactly matches the v0.3 formula's output for a
  fixed set of `(base_case, bear_case, confidence_weight)` inputs — this is the
  regression guard that v0.3 behavior is preserved by default.
- **Unit:** for a fixed ticker with a large bear_case, assert
  `Score("cautious") < Score("medium") < Score("aggressive")` — confirms the
  coefficient direction is correct.
- **Unit:** for a fixed ticker with bear_case = 0, assert all three strategies
  produce the same score — confirms the coefficient only acts on the
  bear-case term, not the whole formula.

---

## 5. Motley Fool Source Priority — Explicitly Not Changed

Decision: Motley Fool is **not** elevated to first-priority source for confidence
scoring, despite being paid/premium content.

Rationale:
- Paid vs. public is a different axis from primary vs. interpreted evidence.
  SEC/EDINET filings are primary, legally-disclosed source data; Motley Fool is
  a third party's interpretation of that data, produced under a
  buy-recommendation business model (the existing corpus is buy-only by
  editorial design).
- The existing MF-heavy corpus was already identified as a structural driver of
  run-to-run convergence on "everything looks good enough." Prioritizing it
  further in scoring would reinforce that, not fix it.
- If X's confidence score weighted MF heavily, confidence would partly measure
  MF's editorial tone rather than evidence strength — undermining the
  confidence/asymmetry decoupling in §3.

MF's role is limited to the `external_validation` flag in §2: secondary
corroboration, not a scoring input. SEC/EDINET/price/macro data remain the
primary input to confidence/upside/downside scoring — no change from v0.3.

### Build

No retrieval-priority code change required — this section is a guardrail
against a change *not* being made, not a new feature. The only build item is
defensive:

1. Add an explicit check (lint rule, code comment, or a small assertion in the
   confidence-scoring function) that `external_validation` is never read
   inside the function that computes `confidence`. This protects the decision
   in this section against future refactors that might otherwise quietly pull
   the MF flag into the score for convenience.

### Test

- **Unit:** construct two otherwise-identical ticker evaluations differing
  only in `external_validation` ("agree" vs. "disagree" vs. "no_coverage");
  assert `confidence` and `Score` are identical across all three — this is the
  direct test that MF corroboration doesn't leak into scoring.
- **Corpus audit (manual, one-time):** spot-check a sample of X's retrieval
  calls to confirm SEC/EDINET/price/macro sources are still being queried as
  the primary evidence base, and that the MF query for `external_validation`
  is a separate, later call — not the first or only source consulted.

---

## 6. New B Logic: Portfolio Construction

B currently dispatches X agents and merges results with no portfolio-level
logic. New pipeline, run after all tickers are scored (§4):

1. **Rank** all surviving (post-X-gate) tickers by strategy-adjusted `Score`.
2. **Diversification constraints:**
   - Industry/geography cap (e.g. max 30% of portfolio in one sector)
   - Correlation check — down-weight redundant high-scorers that move together
     (same supply chain / macro driver) even if individually strong
3. **Dynamic sizing** — include tickers above a score threshold, capped at a
   max N, rather than always filling a fixed count. A sparse result is treated
   as a valid signal ("few strong convictions this run"), not padded.
4. **Position sizing — equal-weighted or tiered, not score-weighted, for v0.5.**

Strategy scales steps 2–3 directly, in addition to the score formula in §4:

```
cautious:   tighter industry caps, lower max N, stricter correlation threshold
aggressive: looser caps, more concentration tolerated if conviction is high
```

### Position sizing decision

Score-weighted allocation (size proportional to score) is the more standard
conviction-weighted investing behavior, but is **deferred past v0.5**:

- Stability analysis (§7) has not yet been run — unknown how much a given
  ticker's score fluctuates run-to-run on identical data. Inclusion/exclusion
  is binary and tolerant of score jitter; weighting is continuous and would
  directly amplify that jitter into allocation size.
- Confidence still partially conflates evidence quality with evidence
  abundance (§5) — score-weighting would scale that bias into dollar
  allocation, not just inclusion.

v0.5 ships equal-weighted (or tiered, e.g. top tercile 1.5x / middle 1x /
bottom 0.5x base) position sizing. Revisit score-weighting once §7 confirms
score stability.

### Build

1. Implement the four steps as a single new function in B, e.g.
   `construct_portfolio(scored_tickers, strategy) -> Portfolio`, called once
   after all X results are scored — keep this separate from the merge/dispatch
   logic that currently exists, so it can be tested and tuned independently.
2. **Ranking:** sort by `Score` descending — trivial, but make it the first
   explicit step so later steps operate on a stable order.
3. **Diversification:** add `industry_cap(strategy)` and
   `max_correlation(strategy)` as tunable constants (same pattern as
   `downside_aversion` in §4). Correlation check requires a correlation source
   — if you don't already have one, the simplest v0.5 version can use sector/
   industry-tag overlap as a correlation proxy rather than a full statistical
   correlation, since computing true price correlation would be a separate,
   larger addition (price history pull + correlation matrix).
4. **Dynamic sizing:** define `min_score_threshold(strategy)` and
   `max_n(strategy)` constants; apply threshold first, then cap at `max_n`.
5. **Position sizing:** implement equal-weighting first (simplest, fewer
   failure modes) — `allocation = 1 / len(final_tickers)` — with tiered
   weighting as a follow-up if equal-weighting feels too coarse once you see
   real output.

### Test

- **Unit:** feed a synthetic list of 10 scored tickers, 4 of them in the same
  industry with high scores; assert the diversification cap prevents all 4
  from appearing together regardless of score.
- **Unit:** feed a list where only 2 tickers clear `min_score_threshold`;
  assert the portfolio returns 2 tickers, not padded to `max_n` — this is the
  direct test of the "sparse result is a valid signal" decision.
- **Unit:** assert equal-weighted allocations sum to 1.0 (or 100%) regardless
  of portfolio size.
- **Unit:** for each strategy, assert `max_n("cautious") <= max_n("medium")
  <= max_n("aggressive")` and the cap/threshold ordering matches the directions
  specified in this section.
- **Integration:** run the full pipeline on the same frozen input (§7) once
  per strategy; manually review whether the resulting portfolios look sane
  (no single-sector dumps, no empty portfolios on reasonable input) before
  relying on automated assertions alone — this step is judgment-heavy enough
  that a human review pass is worth doing before treating it as "done."

---

## 7. Operational Follow-Up (not a code change, but required before §6 revisit)

Run a stability analysis: same data snapshot, N runs, measure ticker overlap
rate. Needed to quantify actual run-to-run score/selection variance before any
future move to score-weighted sizing. Root cause of variance is upstream
(ChromaDB retrieval, LLM sampling) — not selection logic, so this is diagnostic,
not a fix in itself.

### Build

1. Freeze a single input snapshot: pin the ChromaDB collection to a specific
   indexed state (no new articles added mid-test) and pin any live data pulls
   (FRED, Alpha Vantage, Polygon, yfinance) to cached/recorded responses for
   the test window — without this, "same data" isn't actually guaranteed and
   the analysis would conflate retrieval variance with data drift.
2. Write a small standalone script (e.g. `scripts/stability_analysis.py`,
   following the existing one-time-script convention from
   `scripts/index_motley_fool.py`) that runs the full pipeline N times
   (start with N=10) against the frozen snapshot and logs each run's final
   ticker list.
3. Compute overlap rate across runs — e.g. for each pair of runs, intersection
   size over union size (Jaccard similarity) on the final ticker set, then
   average across all pairs.

### Test

- **Sanity check on the harness itself:** run the script with N=2 against a
  trivially small, hand-constructed input where you already know the expected
  output should be identical (e.g. a single obviously-strong ticker and
  nothing else) — confirms the harness isn't itself introducing variance
  through a bug before trusting it on real data.
- **No pass/fail threshold yet** — this is measurement, not a gate. Document
  whatever overlap percentage comes out; that number is what decides whether
  §6's score-weighting deferral gets revisited, not a target to hit.

---

## 8. No Changes Required

- `stock-agent-architecture.md` agent roles and event flow (A orchestration, M
  re-triggering, C's 3-round escalation, D's stateless tiebreak) — all
  unchanged; strategy and scoring updates are internal to B/X behavior, not
  the architecture
- Agent X's industry/geography scoping
- Plan hashing / cache reuse logic
- MCP server setup (`sec-edgar-mcp`, `edinet-mcp`)
- Frontend source-display UI (already in progress, separate from this doc)
