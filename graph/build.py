"""Construction du graphe de connaissances à partir de la base SQL (fonction pure, testable sans Neo4j).

Le graphe ne remplace pas la base SQL : SQL reste la source de vérité (transactions,
agrégats), le graphe sert à NAVIGUER les relations (client -> chantier -> devis ->
produit -> fournisseur -> accord, produit -> règle) et à alimenter le GraphRAG.
Ontologie : les 9 concepts du kit MD5 (Chantier, Ouvrage, Produit, Catégorie, Fournisseur,
Accord-cadre, Règle RGE/TVA, Devis, Commercial) + le vocabulaire de Bruno (ProduitBruno, alias
fournisseurs) + les documents (factures, PDF, pré-devis) et les anomalies. Voir SCHEMA dans
graph/queries.py. Chaque nœud du référentiel porte sa `source` (fichier, onglet, catalogue) pour
que le copilote puisse citer d'où vient une réponse.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date

from sqlalchemy import select

from db import schema as s
from domaine.regles import CATEGORIES_AGENCEMENT, REGLE_PAR_CATEGORIE, TVA_NORMALE, charger_moteur
from etl.parsers import cle

# Clé unique de chaque type de nœud (contrainte d'unicité dans Neo4j)
KEYS = {
    "Client": "id", "Chantier": "id", "Devis": "numero", "DevisPDF": "fichier",
    "ProduitBruno": "libelle", "Produit": "ref", "Fournisseur": "id", "AliasFournisseur": "alias",
    "Regle": "code", "Pose": "id", "Facture": "numero", "PreDevis": "id", "Anomalie": "id",
    "Categorie": "nom", "Accord": "id", "Ouvrage": "id", "Commercial": "nom",
}
REFERENTIEL = "2-Referentiels-Ateliers-Michel.xlsx"
SUIVI = "SUIVI DEVIS 2026 v3 FINAL (2).xlsx"
COMMERCIAL = "Bruno Lemetayer"


def _propre(d: dict) -> dict:
    """Neo4j n'accepte que des types simples : dates -> ISO, None retirés."""
    return {k: (v.isoformat() if isinstance(v, date) else v) for k, v in d.items() if v is not None}


class Graphe:
    def __init__(self):
        self.noeuds: dict[str, dict] = defaultdict(dict)     # label -> {clé: props}
        self.liens: dict[tuple, list] = defaultdict(list)    # (type, label_a, label_b) -> [{a, b, props}]
        self._vus: set = set()

    def noeud(self, label, **props):
        k = props[KEYS[label]]
        self.noeuds[label].setdefault(k, {}).update(_propre(props))
        return k

    def lien(self, type_, la, a, lb, b, **props):
        if a is None or b is None or (type_, la, a, lb, b) in self._vus:
            return
        self._vus.add((type_, la, a, lb, b))
        self.liens[(type_, la, lb)].append(dict(a=a, b=b, props=_propre(props)))

    def stats(self) -> dict:
        return dict(noeuds={l: len(n) for l, n in self.noeuds.items()},
                    liens={f"{t} ({a}->{b})": len(r) for (t, a, b), r in self.liens.items()})


def construire(cx) -> Graphe:
    g = Graphe()
    m = charger_moteur(cx)
    rows = lambda t: [dict(r) for r in cx.execute(select(t)).mappings()]  # noqa: E731

    # ------------------------------------------------------------- référentiel
    for f in rows(s.fournisseur):
        g.noeud("Fournisseur", id=f["id"], accord_actif=f["accord_actif"], remise_pct=f["remise_pct"],
                date_fin_accord=f["date_fin_accord"])
        if f["date_fin_accord"] or f["remise_pct"]:      # Accord-cadre : concept à part entière (kit MD5)
            aid = f"ACCORD-{f['id']}"
            g.noeud("Accord", id=aid, fournisseur=f["id"], actif=f["accord_actif"], remise_pct=f["remise_pct"],
                    date_fin=f["date_fin_accord"], source=f"{REFERENTIEL}, onglet Accords_Fournisseurs")
            g.lien("A_NEGOCIE", "Fournisseur", f["id"], "Accord", aid)
    for r in rows(s.regle):
        g.noeud("Regle", code=r["code"], categorie=r["categorie"], condition=r["condition"], seuil=r["seuil"],
                tva_pct=r["tva_pct"] if r["code"].startswith(("RGE", "TVA")) else None,
                majoration_pose_pct=r["majoration_pose_pct"], mention=r["mention_devis"],
                source=f"{REFERENTIEL}, onglet Regles_RGE_2026 ({r['source']})" if r.get("source")
                else f"{REFERENTIEL}, onglet Regles_RGE_2026")
    for cat in sorted({p["categorie"] for p in rows(s.produit)}):
        g.noeud("Categorie", nom=cat)
        code = TVA_NORMALE if cat in CATEGORIES_AGENCEMENT else REGLE_PAR_CATEGORIE.get(cat)
        g.lien("S_APPLIQUE_A", "Regle", code, "Categorie", cat)
    for p in rows(s.produit):
        g.noeud("Produit", ref=p["ref"], categorie=p["categorie"], designation=p["designation"],
                uw=p["uw"], prix_vente_base_ht=p["prix_vente_base_ht"], temps_pose_h=p["temps_pose_h"],
                source=f"{REFERENTIEL}, onglet Grille_Tarifs_Fournisseurs ({p['source']})" if p.get("source")
                else f"{REFERENTIEL}, onglet Grille_Tarifs_Fournisseurs")
        g.lien("APPARTIENT_A", "Produit", p["ref"], "Categorie", p["categorie"])
        g.lien("FOURNI_PAR", "Produit", p["ref"], "Fournisseur", p["fournisseur_id"])
        e = m.eligibilite(p["ref"])                       # règle RGE rendue explicite dans le graphe
        if e.regle:
            type_ = "ELIGIBLE" if e.valeur else ("SOUMIS_A" if e.regle == TVA_NORMALE else "NON_ELIGIBLE")
            g.lien(type_, "Produit", p["ref"], "Regle", e.regle, raison=e.raison)

    # ------------------------------------------------------------- vocabulaire de Bruno
    alias = rows(s.fournisseur_alias)
    for a in alias:
        g.noeud("AliasFournisseur", alias=a["alias"])
        g.lien("EST", "AliasFournisseur", a["alias"], "Fournisseur", a["fournisseur_id"], a_valider=a["a_valider"])
    cles_alias = {a["alias"] for a in alias}
    for pb in rows(s.produit_bruno):
        g.noeud("ProduitBruno", libelle=pb["libelle"], prix_vente_ht=pb["prix_vente_ht"],
                prix_achat_ht=pb["prix_achat_ht"], prix_approx=pb["prix_approx"])
        g.lien("CORRESPOND_A", "ProduitBruno", pb["libelle"], "Produit", pb["ref_produit"],
               confiance=pb["confiance"], a_valider=pb["a_valider"])
        k = next((a for a in cles_alias if cle(pb["fournisseur_bruno"]).startswith(a)), None)
        g.lien("ACHETE_CHEZ", "ProduitBruno", pb["libelle"], "AliasFournisseur", k)

    # ------------------------------------------------------------- activité
    clients = {c["id"]: c for c in rows(s.client)}
    for c in clients.values():
        g.noeud("Client", id=c["id"], nom=c["nom"], type=c["type"])

    def chantier(client_id, ville):
        if client_id is None:
            return None
        cid = f"{client_id}|{cle(ville or 'inconnue')}"
        g.noeud("Chantier", id=cid, ville=ville, client=clients[client_id]["nom"])
        g.lien("A_POUR_CHANTIER", "Client", client_id, "Chantier", cid)
        return cid

    for d in rows(s.devis):
        g.noeud("Devis", numero=d["numero"], date=d["date_devis"], montant_ht=d["montant_ht"], tva_pct=d["tva_pct"],
                mention_rge=d["mention_rge"], statut=d["statut"], nb_relances=d["nb_relances"],
                doublon_suspect=d["doublon_suspect"], objet=d["objet"],
                source=f"{SUIVI}, ligne {d['ligne_source']}")
        g.lien("CHIFFRE", "Devis", d["numero"], "Chantier", chantier(d["client_id"], d["ville"]))
    chantier_du_devis = {l["a"]: l["b"] for l in g.liens[("CHIFFRE", "Devis", "Chantier")]}
    lignes = defaultdict(list)
    for l in rows(s.devis_ligne):                  # Ouvrage relevé : ce que le devis chiffre sur le chantier
        lignes[l["numero_devis"]].append(l["libelle"])
        oid = f"{l['numero_devis']}|{l['libelle']}"
        g.noeud("Ouvrage", id=oid, libelle=l["libelle"], quantite=l["quantite"], devis=l["numero_devis"])
        g.lien("DETAILLE", "Devis", l["numero_devis"], "Ouvrage", oid, quantite=l["quantite"])
        g.lien("CONTIENT", "Chantier", chantier_du_devis.get(l["numero_devis"]), "Ouvrage", oid)
        g.lien("EST_UN", "Ouvrage", oid, "ProduitBruno", l["libelle"])
    for d in rows(s.devis):                               # règles enfreintes -> arêtes vers la règle
        tc = clients.get(d["client_id"], {}).get("type", "")
        for dec in m.controler_devis(d, lignes[d["numero"]], tc):
            if dec.regle:
                g.lien("ENFREINT", "Devis", d["numero"], "Regle", dec.regle, message=dec.valeur)

    for p in rows(s.pose):
        g.noeud("Pose", id=p["id"], date=p["date_pose"], equipe=p["equipe"], ouvrage=p["ouvrage"],
                heures_prevues=p["heures_prevues"], heures_reelles=p["heures_reelles"], note=p["note"])
        g.lien("SUR", "Pose", p["id"], "Chantier", chantier(p["client_id"], p["ville"]))
        if p["ouvrage"] in g.noeuds["ProduitBruno"]:
            g.lien("INSTALLE", "Pose", p["id"], "ProduitBruno", p["ouvrage"])

    # ------------------------------------------------------------- documents de l'étape 2
    for f in rows(s.facture_fournisseur):
        g.noeud("Facture", numero=f["numero"], date=f["date_facture"], total_ht=f["total_ht"],
                total_ttc=f["total_ttc"], mention=f["mention"], fichier=f["fichier"], methode=f["methode"])
        k = next((a for a in cles_alias if cle(f["fournisseur_brut"]).startswith(a)), None)
        if k:
            g.lien("EMISE_PAR", "Facture", f["numero"], "AliasFournisseur", k)
        else:
            g.lien("EMISE_PAR", "Facture", f["numero"], "Fournisseur", f["fournisseur_id"])
    for l in rows(s.facture_ligne):
        g.lien("FACTURE", "Facture", l["numero_facture"], "ProduitBruno", l["libelle_bruno"],
               quantite=l["quantite"], pu_ht=l["pu_ht"])
    for d in rows(s.devis_pdf):
        g.noeud("DevisPDF", fichier=d["fichier"], numero=d["numero"], total_ht=d["total_ht"], tva_pct=d["tva_pct"])
        if d["numero"] in g.noeuds["Devis"]:
            g.lien("VERSION_DE", "DevisPDF", d["fichier"], "Devis", d["numero"])
        g.lien("POUR", "DevisPDF", d["fichier"], "Client", d["client_id"])
    for l in rows(s.devis_pdf_ligne):
        g.lien("CONTIENT", "DevisPDF", l["fichier"], "ProduitBruno", l["libelle"], quantite=l["quantite"])
    for p in rows(s.pre_devis):
        calc = json.loads(p["calcul_json"])
        g.noeud("PreDevis", id=p["id"], source=p["source"], statut=p["statut"], total_ht=p["total_ht"],
                methode=p["methode"])
        if p["statut"] in ("valide", "rejete"):          # Commercial : l'humain dans la boucle
            g.noeud("Commercial", nom=COMMERCIAL)
            g.lien("VALIDE" if p["statut"] == "valide" else "REJETTE", "Commercial", COMMERCIAL, "PreDevis", p["id"])
        g.lien("POUR", "PreDevis", p["id"], "Client", p["client_id"])
        for l in calc.get("lignes", []):
            g.lien("PROPOSE", "PreDevis", p["id"], "ProduitBruno", l["libelle"], quantite=l["quantite"],
                   tva_pct=l["tva_pct"])
            if l["regle_tva"]:
                g.lien("APPLIQUE", "PreDevis", p["id"], "Regle", l["regle_tva"])
        for maj in calc.get("majorations", []):
            g.lien("APPLIQUE", "PreDevis", p["id"], "Regle", maj["regle"])

    # ------------------------------------------------------------- anomalies rattachées à leur objet
    cibles = {"Devis": g.noeuds["Devis"], "Facture": g.noeuds["Facture"]}
    for a in rows(s.anomalie):
        g.noeud("Anomalie", id=a["id"], source=a["source"], type=a["type"], champ=a["champ"], message=a["message"])
        for label, existants in cibles.items():
            if a["cle"] in existants:
                g.lien("CONCERNE", "Anomalie", a["id"], label, a["cle"])
                break
    return g
