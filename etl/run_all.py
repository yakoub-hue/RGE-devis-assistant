"""ETL complet : données brutes de Bruno -> base SQL propre + table des anomalies.

Usage :
    python -m etl.run_all                 # SQLite local (data/ateliers_michel.db)
    DATABASE_URL=postgresql+psycopg://... python -m etl.run_all   # Supabase

Idempotent : la base est recréée à chaque exécution.
"""
from __future__ import annotations

import csv
import io
import itertools
import json
import os
import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import openpyxl

from db.schema import (anomalie, client, devis, devis_ligne, ecriture, fournisseur,
                       fournisseur_alias, get_engine, metadata, pose, produit,
                       produit_bruno, regle)
from etl.parsers import (cle, date_semaine, parse_date, parse_jour, parse_nombre,
                         parse_numero_devis, parse_relances, parse_statut, parse_tva,
                         type_client)

ROOT = Path(__file__).resolve().parents[1]
RAW = Path(os.getenv("RAW_DIR", ROOT / "data" / "raw"))
DONNEES = RAW / "3-Donnees-Ateliers-Michel-FICTIF"
F_REFERENTIEL = RAW / "2-Referentiels-Ateliers-Michel.xlsx"
F_SUIVI = DONNEES / "01-Tableurs-de-Bruno" / "SUIVI DEVIS 2026 v3 FINAL (2).xlsx"
F_PLANNING = DONNEES / "01-Tableurs-de-Bruno" / "planning poses 2026.xlsx"
F_COMPTA = DONNEES / "02-Comptabilite" / "export_compta_2026_cabinet.csv"
CORRESP = json.loads((Path(__file__).parent / "correspondances.json").read_text(encoding="utf-8"))

DATE_EXTRACTION = date.fromisoformat(os.getenv("DATE_REFERENCE") or "2026-12-14")
QTE_MAX = 12  # quantité max testée par ligne pour retrouver les quantités d'un devis

anomalies: list[dict] = []


def log(source, ligne, cle_, champ, brute, type_, msg):
    anomalies.append(dict(source=source, ligne_source=ligne, cle=cle_, champ=champ,
                          valeur_brute=None if brute is None else str(brute), type=type_, message=msg))


# ======================================================================= clients
class Clients:
    """Dédoublonne les clients sur une clé normalisée ('MME PASQUIER' == 'Mme Pasquier')."""

    def __init__(self):
        self.par_cle: dict[str, str] = {}

    def add(self, nom):
        if not nom:
            return None
        k = cle(nom)
        actuel = self.par_cle.get(k)
        if actuel is None or (actuel.isupper() and not str(nom).isupper()):
            self.par_cle[k] = str(nom).strip()
        return k

    def rows(self):
        return [dict(id=i, nom=n, type=type_client(n))
                for i, n in enumerate(sorted(self.par_cle.values()), start=1)]


# ======================================================================= référentiel
def lire_referentiel():
    wb = openpyxl.load_workbook(F_REFERENTIEL, data_only=True)
    fours, prods, regs = [], [], []

    for r in list(wb["Accords_Fournisseurs"].iter_rows(min_row=2, values_only=True)):
        if not r[0]:
            continue
        fours.append(dict(id=r[0].strip(), accord_actif=cle(r[1]) == "oui",
                          remise_pct=parse_nombre(r[2]) or 0,
                          date_fin_accord=parse_date(r[3])[0], note=r[4]))
    connus = {f["id"] for f in fours}

    for i, r in enumerate(wb["Grille_Tarifs_Fournisseurs"].iter_rows(min_row=2, values_only=True), start=2):
        if not r[0]:
            continue
        four = r[2].strip()
        if four not in connus:  # ex. 'Atelier Michel (Fabrication)' : pas d'accord, fabrication interne
            fours.append(dict(id=four, accord_actif=False, remise_pct=0, date_fin_accord=None,
                              note="Ajouté depuis la grille tarifaire (pas d'accord fournisseur)"))
            connus.add(four)
        p = dict(ref=r[0], categorie=r[1], fournisseur_id=four, designation=r[3], dimensions=r[4],
                 prix_achat_ht=parse_nombre(r[5]), coef_marge=parse_nombre(r[6]),
                 prix_vente_base_ht=parse_nombre(r[7]), temps_pose_h=parse_nombre(r[8]),
                 taux_horaire_pose_ht=parse_nombre(r[9]), uw=parse_nombre(r[10]), source=r[11])
        calc = round(p["prix_achat_ht"] * p["coef_marge"], 2)
        if abs(calc - p["prix_vente_base_ht"]) > 0.5:
            log("referentiel", i, p["ref"], "Prix_Vente_Base_HT", r[7], "metier",
                f"prix de vente {p['prix_vente_base_ht']} ≠ achat × marge = {calc}")
        prods.append(p)

    for r in wb["Regles_RGE_2026"].iter_rows(min_row=2, values_only=True):
        if not r[0]:
            continue
        regs.append(dict(code=r[0], categorie=r[1], condition=r[2], seuil=r[3],
                         tva_pct=parse_nombre(r[4]), majoration_pose_pct=parse_nombre(r[5]) or 0,
                         mention_devis=r[6], source=r[7]))
    return fours, prods, regs


# ======================================================================= tarifs perso + suivi devis
def lire_tarifs_perso(ws, refs_connues):
    rows = []
    for i, r in enumerate(ws.iter_rows(min_row=3, values_only=True), start=3):
        if not r[1]:
            continue
        lib = r[1].strip()
        c = CORRESP["produits"].get(lib, {"ref": None, "confiance": "aucune"})
        ref = c["ref"] if c["ref"] in refs_connues else None
        brut_pv = r[3]
        rows.append(dict(libelle=lib, ref_bruno=r[0], prix_achat_ht=parse_nombre(r[2]),
                         prix_vente_ht=parse_nombre(brut_pv),
                         prix_approx=isinstance(brut_pv, str) and "~" in brut_pv,
                         fournisseur_bruno=r[4], maj=None if r[5] is None else str(r[5]),
                         ref_produit=ref, confiance=c["confiance"], a_valider=True))
        if isinstance(brut_pv, str) and "~" in brut_pv:
            log("tarifs_perso", i, r[0], "prix vente", brut_pv, "format", "prix approximatif (~)")
        if r[5] in (None, "?"):
            log("tarifs_perso", i, r[0], "MAJ", r[5], "manquant", "date de mise à jour du tarif inconnue")
        if ref is None:
            log("tarifs_perso", i, r[0], "désignation", lib, "metier", "produit sans équivalent dans le référentiel officiel")
    return rows


def quantites_possibles(montant, prix):
    """Toutes les combinaisons de quantités (>=1) telles que Σ q·p == montant."""
    if montant is None or not prix or any(p is None for p in prix):
        return []
    sols = []
    for qs in itertools.product(range(1, QTE_MAX + 1), repeat=len(prix)):
        if abs(sum(q * p for q, p in zip(qs, prix)) - montant) < 0.01:
            sols.append(qs)
    return sols


def lire_suivi(clients: Clients, tarifs: dict[str, float]):
    ws = openpyxl.load_workbook(F_SUIVI, data_only=True).worksheets[0]
    vus: dict[str, dict] = {}
    lignes_devis = []
    empreintes = defaultdict(list)

    for i, r in enumerate(ws.iter_rows(min_row=3, values_only=True), start=3):
        num_b, date_b, cli, ville, objet, mont_b, tva_b, stat_b, rel_b, rem = (list(r) + [None] * 10)[:10]
        if all(v is None for v in (num_b, date_b, cli, objet, mont_b)):
            continue  # ligne vide
        num = parse_numero_devis(num_b)
        if num is None:
            num = f"SANS-NUM-L{i}"
            log("suivi_devis", i, num, "N°", num_b, "manquant", "numéro de devis absent ou illisible")
        elif num_b != num:
            log("suivi_devis", i, num, "N°", num_b, "format", f"numéro normalisé en {num}")

        if num in vus:
            prec = vus[num]
            prec["nb_relances"] = max(prec["nb_relances"], parse_relances(rel_b))
            log("suivi_devis", i, num, "N°", num_b, "doublon",
                f"ligne en double de la ligne {prec['ligne_source']} : ignorée")
            continue

        d, supposee = parse_date(date_b)
        if d is None:
            log("suivi_devis", i, num, "date", date_b, "manquant", "date illisible")
        elif supposee:
            log("suivi_devis", i, num, "date", date_b, "format", "année absente, 2026 supposée")
        if d and d > DATE_EXTRACTION:
            log("suivi_devis", i, num, "date", date_b, "metier", "date dans le futur")

        montant = parse_nombre(mont_b)
        if montant is None:
            log("suivi_devis", i, num, "montant", mont_b, "manquant", "montant absent")

        tva, rge = parse_tva(tva_b)
        if tva is None:
            log("suivi_devis", i, num, "TVA?", tva_b, "manquant", "taux de TVA absent ou inconnu")
        elif tva == 5.5 and not rge:
            log("suivi_devis", i, num, "TVA?", tva_b, "metier",
                "TVA 5,5 % sans mention RGE : attestation et performance thermique à vérifier")

        statut = parse_statut(stat_b)
        if statut == "inconnu":
            log("suivi_devis", i, num, "statut", stat_b, "manquant", "statut vide")
        elif cle(stat_b) == "ok":
            log("suivi_devis", i, num, "statut", stat_b, "format", "'ok' interprété comme signé")

        k_cli = clients.add(cli)
        if cli and str(cli).isupper():
            log("suivi_devis", i, num, "client", cli, "format", "nom en majuscules, rattaché au client existant")
        if k_cli and type_client(cli) == "collectivite" and tva is not None and tva < 20:
            log("suivi_devis", i, num, "TVA?", tva_b, "metier",
                f"TVA {str(tva).rstrip('0').rstrip('.').replace('.', ',')} % pour une collectivité : taux réduit réservé aux locaux d'habitation")

        items = [p.strip() for p in str(objet).split(",")] if objet else []
        for it in items:
            if it not in tarifs:
                log("suivi_devis", i, num, "objet", it, "metier", "ouvrage inconnu des tarifs perso")

        sols = quantites_possibles(montant, [tarifs.get(it) for it in items])
        qtes = sols[0] if len(sols) == 1 else [None] * len(items)
        if montant is not None and items and not sols:
            log("suivi_devis", i, num, "montant", mont_b, "metier",
                "montant incohérent avec les tarifs perso (aucune combinaison de quantités)")
        for it, q in zip(items, qtes):
            lignes_devis.append(dict(numero_devis=num, libelle=it, quantite=q))

        rem_txt = None if rem is None else str(rem).strip()
        row = dict(numero=num, date_devis=d, date_annee_supposee=supposee, client_id=k_cli, ville=ville,
                   objet=objet, montant_ht=montant, tva_pct=tva, mention_rge=rge, statut=statut,
                   nb_relances=parse_relances(rel_b), remarque=rem_txt,
                   doublon_suspect=bool(rem_txt and "doublon" in rem_txt.lower()), ligne_source=i)
        vus[num] = row
        empreintes[(k_cli, cle(objet), montant)].append(num)

    # doublons probables : même client, même objet, même montant, numéros différents
    for (k, _, _), nums in empreintes.items():
        if len(nums) > 1:
            for n in nums:
                vus[n]["doublon_suspect"] = True
                log("suivi_devis", vus[n]["ligne_source"], n, "N°", n, "doublon",
                    f"même client, objet et montant que {', '.join(x for x in nums if x != n)}")
    return list(vus.values()), lignes_devis


# ======================================================================= planning
def lire_planning(clients: Clients):
    ws = openpyxl.load_workbook(F_PLANNING, data_only=True).worksheets[0]
    rows = []
    for i, r in enumerate(ws.iter_rows(min_row=3, values_only=True), start=3):
        sem, jour, equipe, cli, adr, ouvrage, hp, hr, note = (list(r) + [None] * 9)[:9]
        if not any((sem, cli, ouvrage)):
            continue
        j = parse_jour(jour)
        if j is None:
            log("planning", i, sem, "jour", jour, "format", "jour illisible")
        d = date_semaine(sem, j)
        hp_, hr_ = parse_nombre(hp), parse_nombre(hr)
        if hr_ is None and d and d < DATE_EXTRACTION:
            log("planning", i, sem, "heures réelles", hr, "manquant", "pose passée sans heures réelles saisies")
        if hp_ and hr_ and hr_ > hp_ * 1.25:
            log("planning", i, sem, "heures réelles", hr, "metier",
                f"dépassement de {hr_ - hp_:g} h ({(hr_ / hp_ - 1):.0%}) sur {ouvrage} chez {cli}")
        rows.append(dict(semaine=int(re.sub(r"\D", "", str(sem)) or 0) or None, date_pose=d,
                         equipe=equipe, client_id=clients.add(cli), ville=adr, ouvrage=ouvrage,
                         heures_prevues=hp_, heures_reelles=hr_, note=note, ligne_source=i))
    return rows


# ======================================================================= compta
def lire_compta(clients: Clients):
    texte = F_COMPTA.read_bytes().decode("latin-1")
    lignes = [l for l in texte.splitlines() if l.strip() and not l.startswith("#")]
    rows, pieces = [], Counter()
    for i, r in enumerate(csv.DictReader(io.StringIO("\n".join(lignes)), delimiter=";"), start=3):
        jl, lib = r["JournalCode"].strip(), (r["EcritureLib"] or "").strip()
        deb, cre = parse_nombre(r["Debit"]) or 0.0, parse_nombre(r["Credit"]) or 0.0
        piece = r["PieceRef"].strip()
        nature = "avoir" if "avoir" in lib.lower() else ("facture" if jl in ("VE", "AC") else "autre")
        tiers = None
        if jl == "VE":
            tiers_brut = re.sub(r"^fact\.?\s*", "", lib, flags=re.I)
            k = clients.add(tiers_brut)
            tiers = clients.par_cle.get(k)
        elif jl == "AC":
            tiers = re.sub(r"\s+(fact|avoir)$", "", lib, flags=re.I).strip()

        if deb and cre:
            log("compta", i, piece, "Debit/Credit", f"{r['Debit']} / {r['Credit']}", "metier",
                "écriture avec débit ET crédit renseignés")
        if jl == "AC" and nature == "avoir" and deb and not cre:
            log("compta", i, piece, "Debit", r["Debit"], "metier", "avoir fournisseur passé au débit (devrait être au crédit)")
        if jl == "VE" and deb and not cre:
            log("compta", i, piece, "Debit", r["Debit"], "metier", "facture client au débit du compte de produits")
        if "?" in lib:
            log("compta", i, piece, "EcritureLib", lib, "manquant", "virement non identifié")
        d = parse_date(r["EcritureDate"])[0]
        if d is None:
            log("compta", i, piece, "EcritureDate", r["EcritureDate"], "format", "date illisible")
        pieces[(jl, piece)] += 1
        rows.append(dict(journal=jl, date_ecriture=d, compte=r["CompteNum"], compte_lib=r["CompteLib"],
                         piece=piece, libelle=lib, tiers=tiers, nature=nature, debit=deb, credit=cre,
                         ligne_source=i))
    for (jl, p), n in pieces.items():
        if n > 1 and jl != "BQ":
            log("compta", None, p, "PieceRef", p, "doublon", f"pièce {p} présente {n} fois")
    return rows


# ======================================================================= main
def main():
    anomalies.clear()
    clients = Clients()
    fours, prods, regs = lire_referentiel()
    refs = {p["ref"] for p in prods}

    ws_tarifs = openpyxl.load_workbook(F_SUIVI, data_only=True)["tarifs perso"]
    tarifs_rows = lire_tarifs_perso(ws_tarifs, refs)
    tarifs = {t["libelle"]: t["prix_vente_ht"] for t in tarifs_rows}
    devis_rows, lignes = lire_suivi(clients, tarifs)
    pose_rows = lire_planning(clients)
    compta_rows = lire_compta(clients)

    client_rows = clients.rows()
    id_par_cle = {cle(c["nom"]): c["id"] for c in client_rows}
    for row in devis_rows + pose_rows:
        row["client_id"] = id_par_cle.get(row["client_id"])

    alias_rows = []
    for alias, fid in CORRESP["fournisseurs"].items():
        alias_rows.append(dict(alias=alias, fournisseur_id=fid if fid in {f["id"] for f in fours} else None,
                               a_valider=True))

    engine = get_engine()
    metadata.drop_all(engine)
    metadata.create_all(engine)
    with engine.begin() as cx:
        for table, rows in [(fournisseur, fours), (produit, prods), (regle, regs),
                            (produit_bruno, tarifs_rows), (fournisseur_alias, alias_rows),
                            (client, client_rows), (devis, devis_rows), (devis_ligne, lignes),
                            (pose, pose_rows), (ecriture, compta_rows), (anomalie, anomalies)]:
            if rows:
                cx.execute(table.insert(), rows)

    print(f"Base : {engine.url}")
    for nom, rows in [("fournisseurs", fours), ("produits", prods), ("règles", regs),
                      ("produits Bruno", tarifs_rows), ("clients", client_rows), ("devis", devis_rows),
                      ("lignes de devis", lignes), ("poses", pose_rows), ("écritures", compta_rows),
                      ("anomalies", anomalies)]:
        print(f"  {nom:<16} {len(rows):>4}")
    print("Anomalies par source et type :")
    for (s, t), n in sorted(Counter((a["source"], a["type"]) for a in anomalies).items()):
        print(f"  {s:<14} {t:<10} {n:>4}")


if __name__ == "__main__":
    main()
