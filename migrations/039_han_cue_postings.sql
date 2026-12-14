-- Early builds of 038 created a GIN index that forced row security prevented the app from using.
-- Drop it only in the schema being upgraded. New installations skip building it.
DO $$
BEGIN
    EXECUTE format('DROP INDEX IF EXISTS %I.memory_message_cues_han', current_schema());
END;
$$;

CREATE TABLE memory_cue_han (
    tenant_id text NOT NULL,
    owner_id text NOT NULL,
    brain_id text NOT NULL,
    term text NOT NULL CHECK (length(term) = 2),
    event_id text NOT NULL,
    event_revision bigint NOT NULL,
    PRIMARY KEY (tenant_id, brain_id, term, event_id),
    FOREIGN KEY (tenant_id, brain_id, event_id)
        REFERENCES memory_message_cues (tenant_id, brain_id, event_id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, owner_id, brain_id)
        REFERENCES memory_brains (tenant_id, owner_id, id)
);
CREATE INDEX memory_cue_han_by_event ON memory_cue_han (tenant_id, brain_id, event_id);

-- The DDL and backfill run in one migration transaction. Never publish a partial projection.
LOCK TABLE memory_message_cues IN SHARE ROW EXCLUSIVE MODE;
INSERT INTO memory_cue_han
SELECT c.tenant_id,c.owner_id,c.brain_id,p.term,c.event_id,c.event_revision
FROM memory_message_cues c
CROSS JOIN LATERAL (SELECT DISTINCT unnest(memory_cue_han_pairs(c.cue_text)) AS term) p
WHERE c.cue_text COLLATE "C" ~ U&'[\3400-\9fff]{2}';

ALTER TABLE memory_cue_han ENABLE ROW LEVEL SECURITY;
ALTER TABLE memory_cue_han FORCE ROW LEVEL SECURITY;
CREATE POLICY principal_isolation ON memory_cue_han
    USING (tenant_id = current_setting('app.tenant_id', true) AND owner_id = current_setting('app.principal_id', true))
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true) AND owner_id = current_setting('app.principal_id', true));

CREATE FUNCTION refresh_cue_han() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF (OLD.cue_text,OLD.event_revision) IS NOT DISTINCT FROM (NEW.cue_text,NEW.event_revision) THEN
            RETURN NEW;
        END IF;
        DELETE FROM memory_cue_han WHERE tenant_id=OLD.tenant_id AND owner_id=OLD.owner_id
            AND brain_id=OLD.brain_id AND event_id=OLD.event_id;
    END IF;
    IF NEW.cue_text COLLATE "C" ~ U&'[\3400-\9fff]{2}' THEN
        INSERT INTO memory_cue_han
        SELECT NEW.tenant_id,NEW.owner_id,NEW.brain_id,p.term,NEW.event_id,NEW.event_revision
        FROM (SELECT DISTINCT unnest(memory_cue_han_pairs(NEW.cue_text)) AS term) p;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER memory_cue_han_refresh AFTER INSERT OR UPDATE OF cue_text, event_revision
    ON memory_message_cues FOR EACH ROW EXECUTE FUNCTION refresh_cue_han();
