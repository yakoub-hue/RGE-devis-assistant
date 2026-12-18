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


def get_engine(url: str | None = None):
    url = url or os.getenv("DATABASE_URL") or DEFAULT_URL
    if url.startswith("sqlite"):
        (ROOT / "data").mkdir(exist_ok=True)
    return create_engine(url, future=True)
