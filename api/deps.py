"""Ressources partagées de l'API : base SQL, moteur de règles, graphe (Neo4j ou en mémoire)."""
from __future__ import annotations

import os
import threading
from collections import defaultdict, deque

from dotenv import load_dotenv

load_dotenv()

from db.schema import get_engine, metadata  # noqa: E402
from domaine.regles import charger_moteur  # noqa: E402
from graph.build import KEYS, construire  # noqa: E402

engine = get_engine()
metadata.create_all(engine)
_verrou = threading.Lock()
_verrou_neo4j = threading.Lock()
_cache: dict = {}


def moteur():
    """Moteur de règles mis en cache (le référentiel ne change pas pendant la vie de l'API)."""
    if "moteur" not in _cache:
        with engine.connect() as cx:
            _cache["moteur"] = charger_moteur(cx)
    return _cache["moteur"]


def invalider_graphe():
    _cache.pop("graphe", None)


def invalider_referentiel():
    _cache.pop("moteur", None)
    invalider_graphe()


def synchroniser_neo4j(attendre: bool = False):
    """Recharge Neo4j depuis SQL (pré-devis créé/validé, référentiel modifié) sans bloquer la requête.

    Le graphe fait moins de 2 000 nœuds : un rechargement complet prend environ une seconde et
    garantit que Neo4j et SQL ne divergent jamais."""
    drv = neo4j()
    if drv is None:
        return

    def tache():
        from graph.load import requetes
        try:
            with _verrou_neo4j, engine.connect() as cx, drv.session() as session:
                for cypher, params in requetes(construire(cx)):
                    session.run(cypher, params).consume()
        except Exception as e:  # noqa: BLE001 - la synchro ne doit jamais casser l'API
            print(f"[neo4j] synchronisation échouée : {e}")

    t = threading.Thread(target=tache, daemon=True)
    t.start()
    if attendre:
        t.join()


def apres_modification(referentiel: bool = False):
    invalider_referentiel() if referentiel else invalider_graphe()
    synchroniser_neo4j()


# ------------------------------------------------------------------ Neo4j (facultatif)
def neo4j():
    if "neo4j" not in _cache:
        drv = None
        if os.getenv("NEO4J_URI"):
            try:
                from neo4j import GraphDatabase
                drv = GraphDatabase.driver(os.getenv("NEO4J_URI"),
                                           auth=(os.getenv("NEO4J_USER", "neo4j"), os.getenv("NEO4J_PASSWORD", "")),
                                           connection_timeout=3)
                drv.verify_connectivity()
            except Exception:  # noqa: BLE001 - Neo4j absent : l'API reste utilisable
                drv = None
        _cache["neo4j"] = drv
    return _cache["neo4j"]


def cypher_lecture(requete: str, **params) -> list[dict]:
    drv = neo4j()
    if drv is None:
        raise RuntimeError("Neo4j indisponible")
    with drv.session() as s:
        return s.execute_read(lambda tx: [r.data() for r in tx.run(requete, **params)])


# ------------------------------------------------------------------ graphe en mémoire (repli sans Neo4j)
class GrapheMemoire:
    """Index d'adjacence sur graph.build.Graphe : permet d'explorer le voisinage sans serveur."""

    def __init__(self, g):
        self.g = g
        self.adj = defaultdict(list)
        for (t, la, lb), rows in g.liens.items():
            for r in rows:
                a, b = f"{la}:{r['a']}", f"{lb}:{r['b']}"
                self.adj[a].append((b, t, True))
                self.adj[b].append((a, t, False))

    def props(self, nid: str) -> dict:
        label, k = nid.split(":", 1)
        for cle, p in self.g.noeuds.get(label, {}).items():
            if str(cle) == k:
                return p
        return {}

    def nom(self, nid: str) -> str:
        label, k = nid.split(":", 1)
        p = self.props(nid)
        if label == "Pose":
            return f"Pose {p.get('date', '')}"
        if label == "PreDevis":
            return f"Pré-devis {k}"
        return str(p.get("nom") or p.get("ville") or p.get("libelle") or k)

    def trouver(self, ident: str) -> str | None:
        for label, noeuds in self.g.noeuds.items():
            for k, p in noeuds.items():
                if str(k) == ident or p.get("nom") == ident:
                    return f"{label}:{k}"
        return None

    def voisinage(self, ident: str, profondeur: int = 2, max_liens: int = 150, avec_anomalies=False,
                  hub: int = 25) -> dict:
        """BFS borné. Les « hubs » (nœuds à plus de `hub` voisins, ex. un produit présent dans 100 devis)
        ne sont pas développés, sauf s'ils sont le point de départ : le sous-graphe reste lisible."""
        depart = self.trouver(ident)
        if depart is None:
            return dict(noeuds=[], liens=[])
        vus, liens, file = {depart}, [], deque([(depart, 0)])
        while file and len(liens) < max_liens:
            n, d = file.popleft()
            if d >= profondeur or (n != depart and len(self.adj[n]) > hub):
                continue
            for m, t, sortant in self.adj[n]:
                if not avec_anomalies and m.startswith("Anomalie:"):
                    continue
                src, dst = (n, m) if sortant else (m, n)
                liens.append(dict(source=src, cible=dst, type=t))
                if m not in vus:
                    vus.add(m)
                    file.append((m, d + 1))
                if len(liens) >= max_liens:
                    break
        uniques = {(l["source"], l["cible"], l["type"]): l for l in liens}
        return dict(noeuds=[dict(id=n, label=n.split(":", 1)[0], nom=self.nom(n), props=self.props(n),
                                 depart=n == depart) for n in vus],
                    liens=list(uniques.values()))


def graphe() -> GrapheMemoire:
    with _verrou:
        if "graphe" not in _cache:
            with engine.connect() as cx:
                _cache["graphe"] = GrapheMemoire(construire(cx))
        return _cache["graphe"]


__all__ = ["engine", "moteur", "graphe", "neo4j", "cypher_lecture", "invalider_graphe", "invalider_referentiel",
           "synchroniser_neo4j", "apres_modification", "KEYS"]
