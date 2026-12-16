"""Pipeline complet, idempotent : ETL (étape 1) -> extraction documents (étape 2) -> graphe Neo4j.

    python -m pipeline              # tout
    python -m pipeline --sans-graphe
"""
import sys

from dotenv import load_dotenv

load_dotenv()

from etl import run_all  # noqa: E402
from extract import run_extract  # noqa: E402
from graph import load  # noqa: E402


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    print("=== Étape 1 : ETL ===")
    run_all.main()
    print("\n=== Étape 2 : documents ===")
    run_extract.main()
    if "--sans-graphe" not in argv:
        print("\n=== Étape 2 : graphe ===")
        load.main()


if __name__ == "__main__":
    main()
