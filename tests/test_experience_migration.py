"""Upgrade a cue-only database without inferring anything about old messages."""
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from membrain import storage
from membrain.build_identity import MIGRATIONS
from membrain.config import Settings
from membrain.helpers import Principal, uid


def test_existing_cues_keep_their_contents_and_have_no_interpretation(monkeypatch):
    settings = Settings.from_env()
    admin = settings.migration_database_url or settings.database_url
    namespace = "experience_" + uid().replace("-", "")
    schema = sql.Identifier(namespace)
    database = storage.Database(make_conninfo(admin, options="-c search_path=" + namespace + ",public"))
    principal, brain = Principal(uid(), uid()), uid()
    params = principal.tenant_id, principal.principal_id, brain
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
    try:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE TABLE {}.memory_migrations (name text PRIMARY KEY, "
                                 "applied_at timestamptz NOT NULL DEFAULT now())").format(schema))
        with monkeypatch.context() as patch:
            patch.setattr(storage, "MIGRATIONS", tuple(item for item in MIGRATIONS if item[0] < "037_"))
            database.migrate()
        query = "SELECT * FROM memory_message_cues WHERE brain_id=%s"
        with database.transaction(principal) as conn:
            conn.execute("INSERT INTO memory_brains(tenant_id,owner_id,id,name) VALUES(%s,%s,%s,'legacy')", params)
            conn.execute("INSERT INTO memory_message_cues(tenant_id,owner_id,brain_id,event_id,event_revision,"
                         "cue_text,rule_version) VALUES(%s,%s,%s,'event',1,'user hobbies; 业余爱好','message-cue-v1')", params)
            before = conn.execute(query, (brain,)).fetchone()
        # The first public PR build had a redundant expression index at 038.
        with monkeypatch.context() as patch:
            patch.setattr(storage, "MIGRATIONS", tuple(item for item in MIGRATIONS if item[0] < "039_"))
            database.migrate()
        with database.transaction(principal) as conn:
            conn.execute("CREATE INDEX memory_message_cues_han ON memory_message_cues "
                         "USING gin (memory_cue_han_pairs(cue_text))")
        database.migrate()
        database.migrate()
        with database.transaction(principal) as conn:
            after = conn.execute(query, (brain,)).fetchone()
            assert after.pop("experience") is None and after == before
            from membrain.message_cues import ranked_events

            assert ranked_events(conn, params, "有什么爱好", None, limit=1)[0][:2] == ("event", 1)
            assert conn.execute("SELECT memory_cue_han_pairs('甲乙丙; 丁戊') AS pairs").fetchone()[
                "pairs"] == ["甲乙", "乙丙", "丁戊"]
            assert conn.execute("SELECT relrowsecurity AND relforcerowsecurity AS protected FROM pg_class "
                                "WHERE oid='memory_message_cues'::regclass").fetchone()["protected"]
    finally:
        database.close()
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))
