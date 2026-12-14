-- The existing 'simple' lexemes cannot match a substring of an unsegmented Han cue.
-- Index adjacent characters without rewriting cue_text or duplicating the source event.
CREATE FUNCTION memory_cue_han_pairs(text) RETURNS text[]
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SET search_path = pg_catalog AS $$
    SELECT ARRAY(
        SELECT substr(run[1], pos, 2)
        FROM regexp_matches($1 COLLATE "C", U&'[\3400-\9fff]{2,}', 'g') AS run
        CROSS JOIN LATERAL generate_series(1, char_length(run[1]) - 1) AS pos
    )
$$;

CREATE INDEX memory_message_cues_han ON memory_message_cues
    USING gin (memory_cue_han_pairs(cue_text))
    WHERE cue_text COLLATE "C" ~ U&'[\3400-\9fff]{2}';
