-- Bound the search for a first report by reviewed messages, even after long unrelated traffic.
CREATE INDEX memory_cue_review_originals ON memory_message_cues
    (tenant_id, owner_id, brain_id, created_at DESC, event_id)
    WHERE experience IS NOT NULL AND NOT (experience ?| ARRAY['automatic','review_pair'])
    AND experience->>'mode' IN ('use','switch','stop');
