"""Pipeline complet, idempotent : ETL (étape 1) -> extraction documents (étape 2) -> graphe Neo4j.

    python -m pipeline                 # tout reconstruire (efface les saisies de l'interface)
    python -m pipeline --sans-graphe   # sans Neo4j
    python -m pipeline --si-absent     # ne reconstruit la base que si elle est vide (production) :
                                       # les pré-devis saisis et les modifications du référentiel
                                       # faites dans l'interface sont conservés ; le graphe est rechargé.
"""
import sys

from dotenv import load_dotenv

load_dotenv()

from sqlalchemy import inspect, text  # noqa: E402

from db.schema import get_engine  # noqa: E402
from etl import run_all  # noqa: E402
from extract import run_extract  # noqa: E402
from graph import load  # noqa: E402


def base_remplie() -> bool:
    engine = get_engine()
    if "devis" not in inspect(engine).get_table_names():
        return False
    with engine.connect() as cx:
        return bool(cx.execute(text("SELECT COUNT(*) FROM devis")).scalar())


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    if "--si-absent" in argv and base_remplie():
        print("Base déjà remplie : ETL et extraction ignorés (saisies conservées).")
    else:
        print("=== Étape 1 : ETL ===")
        run_all.main()
        print("\n=== Étape 2 : documents ===")
        run_extract.main()
    if "--sans-graphe" not in argv:
        print("\n=== Graphe ===")
        load.main()


if __name__ == "__main__":
    main()
