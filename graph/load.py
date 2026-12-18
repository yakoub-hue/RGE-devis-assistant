"""Chargement du graphe dans Neo4j : contraintes d'unicité + UNWIND par lots (rapide, idempotent).

Usage : python -m graph.load        (NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD dans .env)
"""
from __future__ import annotations

import os

from db.schema import get_engine
from graph.build import KEYS, Graphe, construire

LOT = 1000


def requetes(g: Graphe) -> list[tuple[str, dict]]:
    """Liste ordonnée (cypher, paramètres). Séparée du driver pour être testée sans Neo4j."""
    out: list[tuple[str, dict]] = [("MATCH (n) DETACH DELETE n", {})]
    for label, key in KEYS.items():
        out.append((f"CREATE CONSTRAINT {label.lower()}_{key} IF NOT EXISTS "
                    f"FOR (n:{label}) REQUIRE n.{key} IS UNIQUE", {}))
    for label, noeuds in g.noeuds.items():
        rows = list(noeuds.values())
        for i in range(0, len(rows), LOT):
            out.append((f"UNWIND $rows AS r MERGE (n:{label} {{{KEYS[label]}: r.{KEYS[label]}}}) SET n += r",
                        {"rows": rows[i:i + LOT]}))
    for (type_, la, lb), rows in g.liens.items():
        for i in range(0, len(rows), LOT):
            out.append((f"UNWIND $rows AS r "
                        f"MATCH (a:{la} {{{KEYS[la]}: r.a}}) MATCH (b:{lb} {{{KEYS[lb]}: r.b}}) "
                        f"MERGE (a)-[x:{type_}]->(b) SET x += r.props", {"rows": rows[i:i + LOT]}))
    return out


def driver():
    from neo4j import GraphDatabase
    uri = os.getenv("NEO4J_URI")
    if not uri:
        return None
    return GraphDatabase.driver(uri, auth=(os.getenv("NEO4J_USER", "neo4j"), os.getenv("NEO4J_PASSWORD", "")))


def main():
    with get_engine().connect() as cx:
        g = construire(cx)
    st = g.stats()
    print("Graphe construit :")
    for k, v in {**st["noeuds"], **st["liens"]}.items():
        print(f"  {k:<48} {v:>5}")
    drv = driver()
    if drv is None:
        print("NEO4J_URI non défini : graphe construit mais non chargé.")
        return
    with drv, drv.session() as session:
        for cypher, params in requetes(g):
            session.run(cypher, params).consume()
    print(f"Chargé dans {os.getenv('NEO4J_URI')}.")


if __name__ == "__main__":
    main()
