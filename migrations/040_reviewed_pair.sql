-- One bounded lookup for the other end of a reviewed change. Neither endpoint stores its partner's text.
CREATE INDEX memory_cue_review_pair ON memory_message_cues
    (tenant_id, owner_id, brain_id, (experience->>'review_pair'))
    WHERE experience->>'review_pair' IS NOT NULL;
