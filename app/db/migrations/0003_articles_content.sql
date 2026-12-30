-- RSS article content cache (Phase 2.2, #12; docs/tech/roadmap.md).
-- `summary` = cleaned feed description; `content` = extracted full text or
-- feed-only fallback; status: extracted | feed_only | failed.

ALTER TABLE articles ADD COLUMN summary TEXT;
ALTER TABLE articles ADD COLUMN content TEXT;
ALTER TABLE articles ADD COLUMN content_status TEXT;
ALTER TABLE articles ADD COLUMN fetched_at TEXT;

CREATE INDEX idx_articles_collected_at ON articles (collected_at);
