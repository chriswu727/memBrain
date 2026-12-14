-- Find recently reviewed tasks even after unrelated messages push the first report
-- outside the raw event window. No user text or model output is copied.
CREATE INDEX memory_cue_recent_tasks ON memory_message_cues
    (tenant_id, owner_id, brain_id, created_at DESC, event_id)
    WHERE experience->>'review_pair' IS NOT NULL;
