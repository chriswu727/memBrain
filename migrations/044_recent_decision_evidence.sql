-- A new task may share no terms with an old one. Bound discovery by reviewed
-- reasons, independently of the volume of ordinary messages and retrieval cues.
CREATE INDEX memory_cue_recent_decisions ON memory_message_cues
    (tenant_id, owner_id, brain_id, created_at DESC, event_id)
    WHERE experience->>'criterion_key' IS NOT NULL;
