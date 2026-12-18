"""Analyses métier en SQL (portables SQLite / PostgreSQL), utilisées par l'API et les tests.

Chaque fonction prend une connexion SQLAlchemy et renvoie des dicts sérialisables.
"""
from __future__ import annotations

import os
from datetime import date, timedelta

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
        previsionnel=ca_previsionnel(cx),
        chantiers_semaine=chantiers_semaine(cx),
        alertes_metier=len(alertes_metier(cx)),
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


# ================================================================== module 4 : alertes métier
def date_reference() -> date:
    """« Aujourd'hui » pour les calculs (DATE_REFERENCE, défaut : 14/12/2026, date d'extraction des données)."""
    return date.fromisoformat(os.getenv("DATE_REFERENCE") or "2026-12-14")


def _d(v):
    if v is None or isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


REFERENTIEL = "2-Referentiels-Ateliers-Michel.xlsx"
SUIVI = "SUIVI DEVIS 2026 v3 FINAL (2).xlsx"
PLANNING = "planning poses 2026.xlsx"
SEUIL_SANS_REPONSE_J = 10
HORIZON_ACCORD_J = 60


def alertes_metier(cx, ref: date | None = None) -> list[dict]:
    """Alertes d'action (module 4 du kit) : accords qui expirent, devis sans réponse, pré-devis à valider,
    règles modifiées. Chaque alerte cite sa source."""
    ref = ref or date_reference()
    out = []
    for f in _rows(cx, "SELECT * FROM fournisseur WHERE date_fin_accord IS NOT NULL"):
        fin = _d(f["date_fin_accord"])
        jours = (fin - ref).days
        if f["accord_actif"] and 0 <= jours <= HORIZON_ACCORD_J:
            out.append(dict(type="accord_expire", gravite=1 if jours <= 30 else 2, cle=f["id"],
                            titre=f"Accord {f['id']} (-{f['remise_pct']:g} %) expire dans {jours} jours",
                            detail=f"Fin le {fin:%d/%m/%Y} : renégocier avant de commander.",
                            source=f"{REFERENTIEL}, onglet Accords_Fournisseurs"))
        elif jours < 0 or not f["accord_actif"]:
            out.append(dict(type="accord_expire", gravite=3, cle=f["id"],
                            titre=f"Accord {f['id']} expiré depuis le {fin:%d/%m/%Y}",
                            detail="Ne plus compter sur une remise chez ce fournisseur.",
                            source=f"{REFERENTIEL}, onglet Accords_Fournisseurs"))
    for d in _rows(cx, """
            SELECT d.numero, d.date_devis, d.montant_ht, d.statut, d.nb_relances, d.ligne_source, c.nom AS client
            FROM devis d LEFT JOIN client c ON c.id = d.client_id
            WHERE d.statut IN ('envoye', 'relance', 'en_attente') AND d.date_devis IS NOT NULL"""):
        jours = (ref - _d(d["date_devis"])).days
        if jours > SEUIL_SANS_REPONSE_J:
            out.append(dict(type="devis_sans_reponse", gravite=1 if (d["montant_ht"] or 0) >= 5000 else 2,
                            cle=d["numero"], jours=jours, montant_ht=d["montant_ht"],
                            titre=f"{d['numero']} {d['client']} sans réponse depuis {jours} jours",
                            detail=f"{(d['montant_ht'] or 0):,.0f} € HT, {d['nb_relances']} relance(s) : relancer.".replace(",", " "),
                            source=f"{SUIVI}, ligne {d['ligne_source']}"))
    for p in _rows(cx, "SELECT id, client_nom, total_ht, calcul_json FROM pre_devis WHERE statut = 'brouillon'"):
        a_verifier = '"tva_pct": null' in (p["calcul_json"] or "")
        out.append(dict(type="pre_devis_a_valider", gravite=2, cle=str(p["id"]),
                        titre=f"Pré-devis {p['client_nom'] or 'client inconnu'} à valider",
                        detail=("TVA à déterminer avant validation." if a_verifier else
                                f"{(p['total_ht'] or 0):,.0f} € HT prêt à relire.".replace(",", " ")),
                        source="Pré-devis (notes de chantier)"))
    for j in _rows(cx, "SELECT * FROM journal_referentiel ORDER BY id DESC"):
        if j["objet"] == "regle":
            out.append(dict(type="regle_modifiee", gravite=2, cle=j["cle"],
                            titre=f"Règle {j['cle']} modifiée ({j['champ']})",
                            detail=f"{j['ancienne_valeur']} → {j['nouvelle_valeur']} le {j['horodatage'][:16].replace('T', ' ')} : "
                                   "vérifier les devis en cours.", source="Journal du référentiel"))
    ordre = {"accord_expire": 0, "regle_modifiee": 1, "devis_sans_reponse": 2, "pre_devis_a_valider": 3}
    out.sort(key=lambda a: (a["gravite"], ordre[a["type"]], -a.get("jours", 0)))
    return out


# ================================================================== tableau de bord : prévisionnel et semaine
def ca_previsionnel(cx) -> dict:
    """CA prévisionnel = signé + devis en cours × taux de signature historique (signés / (signés + perdus))."""
    st = {r["statut"]: r for r in _rows(cx, "SELECT statut, COUNT(*) AS nb, COALESCE(SUM(montant_ht), 0) AS m "
                                            "FROM devis GROUP BY statut")}
    signes, perdus = st.get("signe", {}).get("nb", 0), st.get("perdu", {}).get("nb", 0)
    taux = signes / (signes + perdus) if signes + perdus else 0
    en_cours = sum(st.get(k, {}).get("m", 0) for k in ("envoye", "relance", "en_attente"))
    signe = st.get("signe", {}).get("m", 0)
    return dict(signe_ht=round(signe, 2), en_cours_ht=round(en_cours, 2), taux_signature=round(taux, 3),
                previsionnel_ht=round(signe + en_cours * taux, 2),
                methode="signé + en cours × taux de signature historique")


def chantiers_semaine(cx, ref: date | None = None) -> dict:
    ref = ref or date_reference()
    lundi = ref - timedelta(days=ref.weekday())
    dimanche = lundi + timedelta(days=6)
    sql = ("SELECT p.date_pose, p.equipe, p.ouvrage, p.ville, p.heures_prevues, c.nom AS client FROM pose p "
           "LEFT JOIN client c ON c.id = p.client_id WHERE p.date_pose BETWEEN :a AND :b ORDER BY p.date_pose")
    poses = _rows(cx, sql, a=lundi, b=dimanche)
    res = dict(du=lundi.isoformat(), au=dimanche.isoformat(), poses=poses, note=None)
    if not poses:
        derniere = _val(cx, "SELECT MAX(date_pose) FROM pose")
        if derniere:
            d = _d(derniere)
            l2 = d - timedelta(days=d.weekday())
            res["note"] = (f"Aucune pose planifiée cette semaine : le planning s'arrête au {d:%d/%m/%Y}. "
                           f"Dernière semaine planifiée affichée.")
            res["poses"] = _rows(cx, sql, a=l2, b=l2 + timedelta(days=6))
            res["du"], res["au"] = l2.isoformat(), (l2 + timedelta(days=6)).isoformat()
    for p in res["poses"]:
        p["date_pose"] = str(p["date_pose"])
    res["source"] = PLANNING
    return res


# ================================================================== module 5 : brief du matin
def brief(cx, ref: date | None = None) -> dict:
    """Résumé déterministe de la journée (le LLM peut seulement le reformuler, jamais l'inventer)."""
    ref = ref or date_reference()
    al = alertes_metier(cx, ref)
    relances = [a for a in al if a["type"] == "devis_sans_reponse"]
    sem = chantiers_semaine(cx, ref)
    aujourdhui = [p for p in sem["poses"] if p["date_pose"] == ref.isoformat()]
    a_valider = [a for a in al if a["type"] == "pre_devis_a_valider"]
    accords = [a for a in al if a["type"] == "accord_expire" and a["gravite"] < 3]
    lignes = [f"Bonjour Bruno, nous sommes le {ref:%d/%m/%Y}."]
    lignes.append(f"- Poses aujourd'hui : {len(aujourdhui)}" + (f" ({', '.join(p['client'] or '?' for p in aujourdhui)})"
                                                                 if aujourdhui else "") + ".")
    lignes.append(f"- Relances à faire : {len(relances)} devis sans réponse depuis plus de {SEUIL_SANS_REPONSE_J} jours"
                  + (f", en priorité {relances[0]['cle']} ({relances[0]['jours']} jours)." if relances else "."))
    lignes.append(f"- Pré-devis à finir : {len(a_valider)} brouillon(s) à relire et valider.")
    if accords:
        lignes.append(f"- Accords : {accords[0]['titre']}" + (f" (et {len(accords) - 1} autre(s))." if len(accords) > 1 else "."))
    return dict(date=ref.isoformat(), texte="\n".join(lignes), poses_semaine=sem, relances=relances[:5],
                pre_devis=a_valider, accords=accords,
                sources=[SUIVI, PLANNING, f"{REFERENTIEL}, onglet Accords_Fournisseurs"])
