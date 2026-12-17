"""Schéma relationnel des Ateliers Michel (SQLAlchemy Core, portable SQLite / PostgreSQL).

Local      : DATABASE_URL non défini -> sqlite:///data/ateliers_michel.db
Supabase   : DATABASE_URL=postgresql+psycopg://user:pwd@host:5432/postgres
"""
from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy import (Boolean, Column, Date, Float, ForeignKey, Integer, MetaData,
                        String, Table, Text, create_engine)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_URL = f"sqlite:///{ROOT / 'data' / 'ateliers_michel.db'}"

metadata = MetaData()

# ---------------------------------------------------------------- référentiel (source : 2-Referentiels)
fournisseur = Table(
    "fournisseur", metadata,
    Column("id", String(80), primary_key=True),          # nom officiel, ex. 'K-Line'
    Column("accord_actif", Boolean, nullable=False, default=False),
    Column("remise_pct", Float, nullable=False, default=0),
    Column("date_fin_accord", Date),
    Column("note", Text),
)

produit = Table(
    "produit", metadata,
    Column("ref", String(40), primary_key=True),
    Column("categorie", String(60), nullable=False),
    Column("fournisseur_id", String(80), ForeignKey("fournisseur.id")),
    Column("designation", Text, nullable=False),
    Column("dimensions", String(40)),
    Column("prix_achat_ht", Float, nullable=False),
    Column("coef_marge", Float, nullable=False),
    Column("prix_vente_base_ht", Float, nullable=False),
    Column("temps_pose_h", Float, nullable=False),
    Column("taux_horaire_pose_ht", Float, nullable=False),
    Column("uw", Float),                                  # Uw / Ud / Delta R selon la catégorie
    Column("source", Text),
)

regle = Table(
    "regle", metadata,
    Column("code", String(40), primary_key=True),
    Column("categorie", String(80), nullable=False),
    Column("condition", Text, nullable=False),
    Column("seuil", String(60)),
    Column("tva_pct", Float),
    Column("majoration_pose_pct", Float, nullable=False, default=0),
    Column("mention_devis", Text),
    Column("source", Text),
)

# ---------------------------------------------------------------- correspondances « langage de Bruno » -> référentiel
produit_bruno = Table(  # onglet « tarifs perso » du suivi des devis
    "produit_bruno", metadata,
    Column("libelle", String(80), primary_key=True),      # ex. 'Fenêtre PVC 2 vantaux'
    Column("ref_bruno", String(40)),
    Column("prix_achat_ht", Float),
    Column("prix_vente_ht", Float),
    Column("prix_approx", Boolean, default=False),        # '~2150'
    Column("fournisseur_bruno", String(80)),
    Column("maj", String(20)),
    Column("ref_produit", String(40), ForeignKey("produit.ref")),  # correspondance proposée
    Column("confiance", String(10)),                      # haute / moyenne / aucune
    Column("a_valider", Boolean, default=True),           # Bruno doit confirmer
)

fournisseur_alias = Table(
    "fournisseur_alias", metadata,
    Column("alias", String(80), primary_key=True),        # FENETRALU, Kpro, MENUIZ OUEST...
    Column("fournisseur_id", String(80), ForeignKey("fournisseur.id")),
    Column("a_valider", Boolean, default=True),
)

# ---------------------------------------------------------------- activité
client = Table(
    "client", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("nom", String(120), nullable=False, unique=True),
    Column("type", String(20), nullable=False),           # particulier / professionnel / collectivite
)

devis = Table(
    "devis", metadata,
    Column("numero", String(20), primary_key=True),       # D2026-NNN
    Column("date_devis", Date),
    Column("date_annee_supposee", Boolean, default=False),
    Column("client_id", Integer, ForeignKey("client.id")),
    Column("ville", String(80)),
    Column("objet", Text),
    Column("montant_ht", Float),
    Column("tva_pct", Float),
    Column("mention_rge", Boolean, default=False),
    Column("statut", String(20), nullable=False),         # signe/envoye/relance/en_attente/perdu/a_refaire/inconnu
    Column("nb_relances", Integer, default=0),
    Column("remarque", Text),
    Column("doublon_suspect", Boolean, default=False),
    Column("ligne_source", Integer),                      # traçabilité vers le tableur
)

devis_ligne = Table(
    "devis_ligne", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("numero_devis", String(20), ForeignKey("devis.numero"), nullable=False),
    Column("libelle", String(80), ForeignKey("produit_bruno.libelle"), nullable=False),
    Column("quantite", Integer),                          # déduite du montant si solution unique, sinon NULL
)

pose = Table(
    "pose", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("semaine", Integer),
    Column("date_pose", Date),
    Column("equipe", String(60)),
    Column("client_id", Integer, ForeignKey("client.id")),
    Column("ville", String(80)),
    Column("ouvrage", String(80)),
    Column("heures_prevues", Float),
    Column("heures_reelles", Float),
    Column("note", Text),
    Column("ligne_source", Integer),
)

ecriture = Table(
    "ecriture", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("journal", String(4), nullable=False),         # VE ventes / AC achats / BQ banque
    Column("date_ecriture", Date),
    Column("compte", String(10)),
    Column("compte_lib", String(80)),
    Column("piece", String(20)),
    Column("libelle", Text),
    Column("tiers", String(120)),                         # client ou fournisseur extrait du libellé
    Column("nature", String(10)),                         # facture / avoir / autre
    Column("debit", Float, default=0),
    Column("credit", Float, default=0),
    Column("ligne_source", Integer),
)

# ---------------------------------------------------------------- qualité des données (preuves pour la vidéo + alertes)
anomalie = Table(
    "anomalie", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("source", String(40), nullable=False),         # suivi_devis / planning / compta / referentiel
    Column("ligne_source", Integer),
    Column("cle", String(40)),                            # n° devis, pièce...
    Column("champ", String(40)),
    Column("valeur_brute", Text),
    Column("type", String(40), nullable=False),           # format / manquant / doublon / metier
    Column("message", Text, nullable=False),
)


# ---------------------------------------------------------------- étape 2 : documents extraits (PDF, scans, notes)
facture_fournisseur = Table(  # factures scannées (extraction LLM vision ou vérité terrain)
    "facture_fournisseur", metadata,
    Column("numero", String(30), primary_key=True),
    Column("fichier", String(120), nullable=False),
    Column("fournisseur_brut", String(80)),               # tel qu'imprimé : 'KPRO Menuiseries'
    Column("fournisseur_id", String(80), ForeignKey("fournisseur.id")),  # NULL = hors référentiel
    Column("date_facture", Date),
    Column("total_ht", Float),
    Column("tva_pct", Float),
    Column("total_ttc", Float),
    Column("mention", String(80)),                        # 'PAYÉ', 'voir avoir', 'payé chq 12/03'
    Column("methode", String(20), nullable=False),        # llm / verite_terrain
    Column("modele", String(60)),
)

facture_ligne = Table(
    "facture_ligne", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("numero_facture", String(30), ForeignKey("facture_fournisseur.numero"), nullable=False),
    Column("ref_fournisseur", String(40)),
    Column("libelle", String(80)),                        # désignation imprimée
    Column("libelle_bruno", String(80), ForeignKey("produit_bruno.libelle")),  # rapprochement
    Column("quantite", Integer),
    Column("pu_ht", Float),
)

devis_pdf = Table(  # anciens devis PDF (texte natif : extraction déterministe, pas de LLM)
    "devis_pdf", metadata,
    Column("fichier", String(120), primary_key=True),
    Column("numero_brut", String(30)),
    Column("numero", String(20)),                         # normalisé D2026-NNN
    Column("client_nom", String(120)),
    Column("client_id", Integer, ForeignKey("client.id")),
    Column("ville", String(80)),
    Column("total_ht", Float),
    Column("tva_pct", Float),
    Column("tva_montant", Float),
    Column("total_ttc", Float),
    Column("pose_ht", Float),                             # NULL si 'Pose incluse ?'
    Column("attestation_fournie", Boolean),               # NULL si non mentionné
)

devis_pdf_ligne = Table(
    "devis_pdf_ligne", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("fichier", String(120), ForeignKey("devis_pdf.fichier"), nullable=False),
    Column("libelle", String(80), ForeignKey("produit_bruno.libelle")),
    Column("quantite", Integer),
    Column("montant_ht", Float),
)

pre_devis = Table(  # fiches de pré-devis issues des notes de chantier (statut brouillon tant que Bruno ne valide pas)
    "pre_devis", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("source", String(120), nullable=False),        # note_01.txt ou 'saisie'
    Column("client_nom", String(120)),
    Column("client_id", Integer, ForeignKey("client.id")),
    Column("texte_note", Text, nullable=False),
    Column("faits_json", Text, nullable=False),           # faits extraits (logement, étage, dépose...)
    Column("calcul_json", Text, nullable=False),          # lignes chiffrées + TVA + majorations (moteur de règles)
    Column("questions_json", Text),                       # points à éclaircir avec le client
    Column("total_ht", Float),
    Column("methode", String(20), nullable=False),        # llm / regles
    Column("statut", String(20), nullable=False, default="brouillon"),  # brouillon / valide / rejete
)


journal_referentiel = Table(  # module 6 : toute modification du référentiel est tracée (et alerte « règle qui change »)
    "journal_referentiel", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("horodatage", String(30), nullable=False),     # ISO 8601
    Column("objet", String(20), nullable=False),          # produit / regle / fournisseur / produit_bruno
    Column("cle", String(120), nullable=False),
    Column("champ", String(40), nullable=False),
    Column("ancienne_valeur", String(200)),
    Column("nouvelle_valeur", String(200)),
)


llm_appel = Table(  # chaque appel au LLM : coût, latence, cache (suivi et maîtrise du budget)
    "llm_appel", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("horodatage", String(30), nullable=False),
    Column("tache", String(40), nullable=False),          # facture_scan, note_chantier, agent_pre_devis, ...
    Column("modele", String(60), nullable=False),
    Column("tokens_entree", Integer),
    Column("tokens_sortie", Integer),
    Column("cout_usd", Float),
    Column("duree_ms", Integer),
    Column("cache", Boolean, nullable=False),
    Column("ok", Boolean, nullable=False),
    Column("erreur", String(200)),
)


def get_engine(url: str | None = None):
    url = url or os.getenv("DATABASE_URL") or DEFAULT_URL
    if url.startswith("sqlite"):
        (ROOT / "data").mkdir(exist_ok=True)
        return create_engine(url, future=True)
    # Supabase / Render donnent « postgres:// » ou « postgresql:// » : on force le pilote psycopg 3.
    for prefixe in ("postgres://", "postgresql://"):
        if url.startswith(prefixe):
            url = "postgresql+psycopg://" + url[len(prefixe):]
    # pool_pre_ping : les offres gratuites coupent les connexions inactives.
    return create_engine(url, future=True, pool_pre_ping=True, pool_size=5, max_overflow=5)
