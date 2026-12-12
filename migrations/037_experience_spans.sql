-- A disposable host interpretation of three literal spans on one original message.
-- Keep it on the versioned cue so edits, suppression and erasure remove it together.
ALTER TABLE memory_message_cues ADD COLUMN experience jsonb;

-- Verify that all indexed reports for a purpose are present before showing a hint.
CREATE INDEX memory_cue_experiences ON memory_message_cues
    (tenant_id, owner_id, brain_id, (experience->>'group'))
    WHERE experience IS NOT NULL;
