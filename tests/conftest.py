"""Base de test : le pipeline complet (ETL + extraction, sans LLM ni Neo4j) dans une SQLite temporaire."""
import os

import pytest


@pytest.fixture(scope="session")
def base(tmp_path_factory):
    # TEST_DATABASE_URL permet de rejouer toute la suite sur PostgreSQL (comme Supabase).
    db = tmp_path_factory.mktemp("db") / "test.db"
    os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{db}"
    os.environ["LLM_API_KEY"] = ""          # tests déterministes : jamais d'appel LLM
    os.environ.pop("NEO4J_URI", None)
    from etl import run_all
    from extract import run_extract
    run_all.main()
    run_extract.main()
    from db.schema import get_engine
    return get_engine()
