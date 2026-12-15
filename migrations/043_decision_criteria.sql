-- Check the complete evidence set, including counterexamples, without indexing user text.
CREATE INDEX memory_cue_criterion ON memory_message_cues
    (tenant_id, owner_id, brain_id, (experience->>'criterion_key'))
    WHERE experience->>'criterion_key' IS NOT NULL;
