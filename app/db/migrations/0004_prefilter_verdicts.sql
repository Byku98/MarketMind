-- Pre-filter rule verdicts (Phase 3.1, #28): audit trail for the token
-- economy — one row per article with kept/skipped + deciding rule + score.

CREATE TABLE prefilter_verdicts (
    url_hash         TEXT PRIMARY KEY REFERENCES articles(url_hash),
    rule_set_version TEXT NOT NULL,
    decision         TEXT NOT NULL CHECK (decision IN ('kept', 'skipped')),
    rule             TEXT NOT NULL,
    score            TEXT NOT NULL,
    reasons_json     TEXT,
    decided_at       TEXT NOT NULL,
    triaged_at       TEXT
);

CREATE INDEX idx_prefilter_verdicts_decision ON prefilter_verdicts (decision);
CREATE INDEX idx_prefilter_verdicts_triaged ON prefilter_verdicts (triaged_at);
