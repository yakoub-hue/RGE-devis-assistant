"""Étape 2 : moteur de règles, extraction des documents, construction du graphe."""
import json

import pytest
from sqlalchemy import text

from domaine.regles import Contexte, Moteur, parse_seuil
from extract.devis_pdf import numero_normalise, parser_texte
from extract.factures import rapprocher_fournisseur, rapprocher_libelle
from extract.notes import extraire_regles

# ------------------------------------------------------------------ moteur de règles (données minimales)
REGLES = {
    "RGE-FEN-01": dict(code="RGE-FEN-01", seuil="<= 1.30 W/m²K", majoration_pose_pct=0, categorie="RGE fen",
                       mention_devis="Mention RGE fenêtres"),
    "RGE-VOLET-04": dict(code="RGE-VOLET-04", seuil="Delta R > 0.22 m²K/W", majoration_pose_pct=0,
                         categorie="RGE volets", mention_devis="Mention volets"),
    "TVA-RENO-STD-05": dict(code="TVA-RENO-STD-05", seuil="Non requis", majoration_pose_pct=0, categorie="",
                            mention_devis=""),
    "TVA-NEUF-AGENC-06": dict(code="TVA-NEUF-AGENC-06", seuil="Non applicable", majoration_pose_pct=0,
                              categorie="", mention_devis=""),
    "MAJ-CHNT-ACCES-08": dict(code="MAJ-CHNT-ACCES-08", seuil="N/A", majoration_pose_pct=15.0,
                              categorie="Étage sans ascenseur", mention_devis=""),
}
PRODUITS = {
    "FEN-OK": dict(ref="FEN-OK", categorie="Fenêtres PVC", uw=1.15, temps_pose_h=2.0, taux_horaire_pose_ht=55.0),
    "FEN-KO": dict(ref="FEN-KO", categorie="Fenêtres Alu", uw=1.6, temps_pose_h=2.0, taux_horaire_pose_ht=55.0),
    "VR-022": dict(ref="VR-022", categorie="Volets Roulants", uw=0.22, temps_pose_h=1.5, taux_horaire_pose_ht=55.0),
    "DRESS": dict(ref="DRESS", categorie="Agencement sur mesure", uw=None, temps_pose_h=7, taux_horaire_pose_ht=60),
}
TARIFS = {"Fenêtre": dict(libelle="Fenêtre", ref_produit="FEN-OK", prix_vente_ht=600.0, a_valider=False)}
M = Moteur(REGLES, PRODUITS, TARIFS)
HABITATION = Contexte(type_local="habitation", logement_plus_2_ans=True, attestation_tva=True)


@pytest.mark.parametrize("seuil, attendu", [
    ("<= 1.30 W/m²K", ("<=", 1.3)), ("Delta R > 0.22 m²K/W", (">", 0.22)), ("Ud <= 1.40 W/m²K", ("<=", 1.4)),
    ("N/A", None), (None, None),
])
def test_parse_seuil(seuil, attendu):
    assert parse_seuil(seuil) == attendu


def test_eligibilite_lit_les_seuils_du_referentiel():
    assert M.eligibilite("FEN-OK").valeur is True
    assert M.eligibilite("FEN-KO").valeur is False
    assert M.eligibilite("VR-022").valeur is False          # 0.22 n'est pas > 0.22 : cas limite
    assert M.eligibilite(None).valeur is False


@pytest.mark.parametrize("ctx, ref, taux", [
    (HABITATION, "FEN-OK", 5.5),
    (HABITATION, "FEN-KO", 10.0),
    (HABITATION, "DRESS", 20.0),
    (Contexte(type_local="collectivite", logement_plus_2_ans=True), "FEN-OK", 20.0),
    (Contexte(type_local="habitation", logement_plus_2_ans=False), "FEN-OK", 20.0),
    (Contexte(type_local="habitation", logement_plus_2_ans=None), "FEN-OK", None),   # inconnu -> pas de supposition
    (Contexte(type_local="mixte", logement_plus_2_ans=True), "FEN-OK", None),
])
def test_tva_ligne(ctx, ref, taux):
    assert M.tva_ligne(ref, ctx).valeur == taux


def test_chiffrage_majoration_et_totaux():
    ctx = Contexte(type_local="habitation", logement_plus_2_ans=True, etage_sans_ascenseur=True, attestation_tva=True)
    c = M.chiffrer([{"libelle": "Fenêtre", "quantite": 2}], ctx)
    l = c["lignes"][0]
    assert l["heures_pose_unitaires"] == 2.3                  # 2 h × 1,15
    assert l["pu_pose_ht"] == round(2.3 * 55, 2)
    assert c["total_ht"] == round(2 * (600 + 2.3 * 55), 2)
    assert c["total_ttc"] == 1532.92                           # 1453 + 79,915 arrondi au centime supérieur
    assert c["majorations"][0]["regle"] == "MAJ-CHNT-ACCES-08"


def test_controle_devis_collectivite_et_eligibilite():
    d = dict(tva_pct=5.5, mention_rge=False)
    regles = {x.regle for x in M.controler_devis(d, ["Inconnu"], "collectivite")}
    assert {"TVA-NEUF-AGENC-06", "RGE-FEN-01", "TVA-RENO-STD-05"} <= regles


# ------------------------------------------------------------------ extraction
PDF_TEXTE = """ATELIERS MICHEL DEVIS n° DV31
Client : M. Rouxel
Avrillé
1 x Porte d'entrée alu 2 150.00 €
4 x Baie coulissante alu 240 9 520.00 €
Pose incluse ? -
Total HT 11670.00
TVA 10% 1167.00
TTC 12837.00
Attestation TVA réduite : NON FOURNIE"""


def test_parser_devis_pdf():
    d = parser_texte(PDF_TEXTE)
    assert d["numero"] == "D2026-031" and d["client_nom"] == "M. Rouxel" and d["ville"] == "Avrillé"
    assert d["lignes"][1] == dict(quantite=4, libelle="Baie coulissante alu 240", montant_ht=9520.0)  # '240' pas avalé
    assert d["pose_ht"] is None and d["attestation_fournie"] is False and d["tva_pct"] == 10.0


@pytest.mark.parametrize("brut, attendu", [("D98", "D2026-098"), ("DV90", "D2026-090"),
                                           ("D2026-099", "D2026-099"), ("XX", None)])
def test_numero_pdf(brut, attendu):
    assert numero_normalise(brut) == attendu


def test_rapprochements():
    libs = ["Porte-fenêtre PVC", "Fenêtre PVC 2 vantaux"]
    assert rapprocher_libelle("Porte-fenetre  PVC", libs) == "Porte-fenêtre PVC"
    alias = {"kpro": "K-Line", "menuiz ouest": None, "fenetralu": None}
    assert rapprocher_fournisseur("KPRO Menuiseries", alias, {"K-Line"}) == ("kpro", "K-Line")
    assert rapprocher_fournisseur("MENUIZ'OUEST", alias, set()) == ("menuiz ouest", None)
    assert rapprocher_fournisseur("FENÊTRALU SAS", alias, set()) == ("fenetralu", None)


def test_notes_par_regles():
    clients = {"Mme Pasquier": "particulier", "SCI Les Tilleuls": "professionnel"}
    r = extraire_regles("Pasquier - appart 3e étage SANS ascenseur !!\n4 fenêtres pvc 2v, dont 1 cintrée (??)",
                        list(clients), clients)
    assert r["client_nom"] == "Mme Pasquier"
    assert r["lignes"] == [dict(libelle="Fenêtre PVC 2 vantaux", quantite=4, precisions=None)]
    assert r["faits"]["etage_sans_ascenseur"] and r["faits"]["type_local"] == "habitation"
    assert r["faits"]["logement_plus_2_ans"] is None
    r = extraire_regles("SCI Tilleuls : 6 logements, 12 fen alu 1v + 6 PE\nlocal commercial au RDC", list(clients), clients)
    assert [(l["libelle"], l["quantite"]) for l in r["lignes"]] == [("Fenêtre alu 1 vantail", 12), ("Porte d'entrée alu", 6)]
    assert r["faits"]["type_local"] == "mixte"


# ------------------------------------------------------------------ intégration (pipeline sans LLM)
def test_pipeline_etape2(base):
    with base.connect() as cx:
        n = lambda t: cx.execute(text(f"select count(*) from {t}")).scalar()  # noqa: E731
        assert n("devis_pdf") == 5 and n("facture_fournisseur") == 6 and n("pre_devis") == 4
        sommes = cx.execute(text("select f.total_ht, sum(l.quantite*l.pu_ht) from facture_fournisseur f "
                                 "join facture_ligne l on l.numero_facture=f.numero group by f.numero")).all()
        assert all(abs(a - b) < 0.01 for a, b in sommes)
        assert cx.execute(text("select count(*) from facture_ligne where libelle_bruno is null")).scalar() == 0
        gaudin = json.loads(cx.execute(text("select calcul_json from pre_devis where source='note_01.txt'")).scalar())
        assert {l["tva_pct"] for l in gaudin["lignes"]} == {5.5}
        assert any(m["regle"] == "MAJ-CHNT-DEPOSE-07" for m in gaudin["majorations"])


def test_graphe(base):
    from graph.build import construire
    from graph.load import requetes
    with base.connect() as cx:
        g = construire(cx)
    st = g.stats()
    assert st["noeuds"]["Devis"] == 95 and st["noeuds"]["Facture"] == 6
    assert st["liens"]["SOUMIS_A (Produit->Regle)"] == 2                        # agencement -> TVA 20 %
    vr = [l for l in g.liens[("NON_ELIGIBLE", "Produit", "Regle")] if l["a"] == "VR-SOLAIRE-BUB-08"]
    assert vr, "le volet solaire (Delta R = 0,22) ne doit pas être éligible"
    for (t, a, b), rows in g.liens.items():                                      # aucun doublon d'arête
        assert len({(r["a"], r["b"]) for r in rows}) == len(rows), t
    q = requetes(g)
    assert q[0][0].startswith("MATCH (n) DETACH DELETE") and all("$rows" in c for c, p in q if p)


def test_ontologie_kit_md5(base):
    """Les 9 concepts du kit sont des nœuds, reliés comme dans l'ontologie de départ."""
    from graph.build import construire
    with base.connect() as cx:
        g = construire(cx)
    n, l = g.stats()["noeuds"], g.stats()["liens"]
    for concept in ("Chantier", "Ouvrage", "Produit", "Categorie", "Fournisseur", "Accord", "Regle", "Devis"):
        assert n.get(concept), concept
    for rel in ("CONTIENT (Chantier->Ouvrage)", "APPARTIENT_A (Produit->Categorie)", "S_APPLIQUE_A (Regle->Categorie)",
                "A_NEGOCIE (Fournisseur->Accord)", "CHIFFRE (Devis->Chantier)", "FOURNI_PAR (Produit->Fournisseur)"):
        assert l.get(rel), rel
    assert g.noeuds["Accord"]["ACCORD-K-Line"]["date_fin"] == "2026-12-31"     # dates ISO enfin lues
    assert "Accords_Fournisseurs" in g.noeuds["Accord"]["ACCORD-K-Line"]["source"]
    assert "Regles_RGE_2026" in g.noeuds["Regle"]["RGE-FEN-01"]["source"]


def test_pipeline_si_absent_conserve_les_saisies(base):
    from sqlalchemy import text as t

    import pipeline
    with base.begin() as cx:
        cx.execute(t("INSERT INTO pre_devis (source, texte_note, faits_json, calcul_json, methode, statut) "
                     "VALUES ('saisie', 'test', '{}', '{}', 'regles', 'brouillon')"))
    pipeline.main(["--si-absent", "--sans-graphe"])
    with base.connect() as cx:
        assert cx.execute(t("SELECT COUNT(*) FROM pre_devis WHERE source = 'saisie' AND texte_note = 'test'")).scalar() == 1
    from extract import run_extract
    run_extract.main()                                    # même une ré-extraction garde les saisies
    with base.connect() as cx:
        assert cx.execute(t("SELECT COUNT(*) FROM pre_devis WHERE texte_note = 'test'")).scalar() == 1
