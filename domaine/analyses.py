"""Analyses métier en SQL (portables SQLite / PostgreSQL), utilisées par l'API et les tests.

Chaque fonction prend une connexion SQLAlchemy et renvoie des dicts sérialisables.
"""
from __future__ import annotations

from sqlalchemy import text

PRIORITE = {"metier": 1, "manquant": 2, "doublon": 3, "format": 4}


def _rows(cx, sql: str, **params) -> list[dict]:
    return [dict(r) for r in cx.execute(text(sql), params).mappings()]


def _val(cx, sql: str, **params):
    return cx.execute(text(sql), params).scalar()


# ------------------------------------------------------------------ tableau de bord
def dashboard(cx) -> dict:
    statuts = {r["statut"]: dict(nb=r["nb"], montant_ht=round(r["montant"] or 0, 2))
               for r in _rows(cx, "SELECT statut, COUNT(*) nb, SUM(montant_ht) montant FROM devis GROUP BY statut")}
    tranches = sum(v["nb"] for k, v in statuts.items() if k in ("signe", "perdu"))
    par_mois = _rows(cx, """
        SELECT substr(CAST(date_devis AS TEXT), 1, 7) AS mois, COUNT(*) AS nb,
               SUM(CASE WHEN statut = 'signe' THEN montant_ht ELSE 0 END) AS signe_ht
        FROM devis WHERE date_devis IS NOT NULL GROUP BY 1 ORDER BY 1""")
    poses = _rows(cx, """
        SELECT COUNT(*) AS nb,
               SUM(CASE WHEN heures_reelles > heures_prevues * 1.25 THEN 1 ELSE 0 END) AS depassements,
               SUM(heures_prevues) AS h_prevues, SUM(heures_reelles) AS h_reelles,
               SUM(CASE WHEN heures_reelles IS NOT NULL THEN heures_prevues END) AS h_prevues_saisies
        FROM pose""")[0]
    return dict(
        devis=dict(total=sum(v["nb"] for v in statuts.values()), par_statut=statuts,
                   taux_signature=round(statuts.get("signe", {}).get("nb", 0) / tranches, 3) if tranches else None,
                   en_cours_ht=round(sum(v["montant_ht"] for k, v in statuts.items()
                                         if k in ("envoye", "relance", "en_attente")), 2),
                   par_mois=par_mois),
        ca=rapprochement_ca(cx)["global"],
        poses=dict(nb=poses["nb"], depassements_25pct=poses["depassements"],
                   ecart_heures_pct=round((poses["h_reelles"] / poses["h_prevues_saisies"] - 1) * 100, 1)
                   if poses["h_prevues_saisies"] else None),
        anomalies=_rows(cx, "SELECT source, type, COUNT(*) AS nb FROM anomalie GROUP BY source, type ORDER BY nb DESC"),
        pre_devis=_rows(cx, "SELECT statut, COUNT(*) AS nb FROM pre_devis GROUP BY statut"),
        achats_hors_accord=round(sum(r["remise_perdue"] for r in achats_hors_accord(cx)), 2),
    )


# ------------------------------------------------------------------ chiffre d'affaires : signé / facturé / encaissé
def rapprochement_ca(cx) -> dict:
    signe = _val(cx, "SELECT COALESCE(SUM(montant_ht), 0) FROM devis WHERE statut = 'signe'")
    facture = _val(cx, "SELECT COALESCE(SUM(credit - debit), 0) FROM ecriture WHERE journal = 'VE'")
    encaisse = _val(cx, "SELECT COALESCE(SUM(debit), 0) FROM ecriture WHERE journal = 'BQ' AND libelle LIKE 'VIR CLIENT%'")
    non_identifie = _val(cx, "SELECT COUNT(*) FROM ecriture WHERE journal = 'BQ' AND libelle LIKE '%?%'")
    par_client = _rows(cx, """
        SELECT c.nom AS client,
               COALESCE((SELECT SUM(montant_ht) FROM devis d WHERE d.client_id = c.id AND d.statut = 'signe'), 0) AS signe_ht,
               COALESCE((SELECT SUM(credit - debit) FROM ecriture e WHERE e.journal = 'VE' AND e.tiers = c.nom), 0) AS facture
        FROM client c ORDER BY c.nom""")
    for r in par_client:
        r["ecart"] = round(r["facture"] - r["signe_ht"], 2)
    synthese = dict(signe_ht=round(signe, 2), facture=round(facture, 2), encaisse_virements=round(encaisse, 2),
                    virements_non_identifies=non_identifie,
                    note="Montants du suivi supposés HT ; journal VE = facturé ; virements = débit 512 'VIR CLIENT'.")
    return {"global": synthese, "par_client": par_client}


# ------------------------------------------------------------------ fournisseurs : remises perdues
def achats_hors_accord(cx) -> list[dict]:
    """Lignes de factures achetées chez un vendeur autre que le fournisseur qui a un accord de remise."""
    rows = _rows(cx, """
        SELECT f.numero AS facture, f.fournisseur_brut AS vendeur, f.fournisseur_id AS vendeur_id,
               l.libelle_bruno AS produit, l.quantite, l.pu_ht, p.ref, p.fournisseur_id AS fournisseur_accord,
               fo.remise_pct
        FROM facture_ligne l
        JOIN facture_fournisseur f ON f.numero = l.numero_facture
        JOIN produit_bruno pb ON pb.libelle = l.libelle_bruno
        JOIN produit p ON p.ref = pb.ref_produit
        JOIN fournisseur fo ON fo.id = p.fournisseur_id
        WHERE fo.accord_actif = :vrai AND (f.fournisseur_id IS NULL OR f.fournisseur_id <> p.fournisseur_id)""",
                 vrai=True)
    for r in rows:
        r["montant_ht"] = round(r["quantite"] * r["pu_ht"], 2)
        r["remise_perdue"] = round(r["montant_ht"] * r["remise_pct"] / 100, 2)
    return sorted(rows, key=lambda r: -r["remise_perdue"])


# ------------------------------------------------------------------ alertes priorisées
def alertes(cx, source=None, type_=None, cle=None, q=None, limite=200) -> list[dict]:
    where, params = [], {}
    if source:
        where.append("source = :source"); params["source"] = source          # noqa: E702
    if type_:
        where.append("type = :type"); params["type"] = type_                 # noqa: E702
    if cle:
        where.append("cle = :cle"); params["cle"] = cle                      # noqa: E702
    if q:
        where.append("LOWER(message) LIKE :q"); params["q"] = f"%{q.lower()}%"  # noqa: E702
    sql = "SELECT * FROM anomalie" + (" WHERE " + " AND ".join(where) if where else "")
    rows = _rows(cx, sql, **params)
    for r in rows:
        r["priorite"] = PRIORITE.get(r["type"], 9)
    rows.sort(key=lambda r: (r["priorite"], r["source"], str(r["cle"])))
    return rows[:limite]
