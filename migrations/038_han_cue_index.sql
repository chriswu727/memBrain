-- Exact equality on a term is indexable under forced row security. A GIN expression over
-- cue_text instead ran the tokenizer on every cue in the user's brain for every query term.
-- Project only distinct overlapping Han pairs, never across gaps or cue separators.
CREATE FUNCTION memory_cue_han_pairs(text) RETURNS text[]
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SET search_path = pg_catalog AS $$
    SELECT ARRAY(
        SELECT substr(run[1], pos, 2)
        FROM regexp_matches($1 COLLATE "C", U&'[\3400-\9fff]{2,}', 'g') AS run
        CROSS JOIN LATERAL generate_series(1, char_length(run[1]) - 1) AS pos
    )
$$;
