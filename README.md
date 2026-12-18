# Copilote Ateliers Michel

Copilote d'atelier pour Bruno (Ateliers Michel, menuiserie RGE près d'Angers). Projet MD5 Data & IA, HETIC, semaine du 14/12/2026.
Toutes les données sont fictives.

## Architecture (cible)

```
data/raw  ──►  ETL (Python)  ──►  Base SQL (SQLite local / Supabase)  ──►  API FastAPI  ──►  Front
                    │                                                     ▲
                    └──►  Graphe de connaissances (Neo4j) ────────────────┘  + LLM (GraphRAG, pré-devis)
```

| Étape | État |
|---|---|
| 1. ETL + modèle SQL + table d'anomalies | ✅ |
| 2. Graphe de connaissances (ontologie, règles RGE/TVA explicites) | à faire |
| 3. API FastAPI (dashboard, alertes, questions au référentiel) | à faire |
| 4. Front + déploiement | à faire |

## Lancer

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # DATABASE_URL vide = SQLite local
python -m etl.run_all         # crée data/ateliers_michel.db
python -m pytest -q           # 40 tests sur les parseurs
```

Les fichiers bruts vont dans `data/raw/` (`2-Referentiels-Ateliers-Michel.xlsx` et le dossier `3-Donnees-Ateliers-Michel-FICTIF/`).

## Modèle de données

- **Référentiel** : `fournisseur` (accords, remise, fin d'accord), `produit` (14 réfs, prix, temps de pose, Uw), `regle` (9 règles RGE/TVA/majorations).
- **Vocabulaire de Bruno** : `produit_bruno` (onglet « tarifs perso ») relié à `produit` par une correspondance *proposée* (`etl/correspondances.json`, `a_valider = true`) ; `fournisseur_alias` (Kpro, FenêtrAlu, Menuiz'Ouest…).
- **Activité** : `client`, `devis`, `devis_ligne` (avec quantité), `pose`, `ecriture` (export compta).
- **Qualité** : `anomalie` (source, ligne du fichier d'origine, valeur brute, message), qui servira de base aux alertes.

## Règles de nettoyage

| Problème | Traitement |
|---|---|
| N° `D2`, `2026/7`, `D2026-013` | normalisés en `D2026-NNN` |
| Dates Excel, `17-10-26`, `11/10` sans année | parsées ; année 2026 supposée et tracée |
| Montants `8 330€`, `~2150`, nombres | float HT |
| TVA `5,5 RGE`, `5.5%`, `10`, `?` | `tva_pct` + `mention_rge` ; `?`/vide → anomalie |
| Statuts `SIGNE`, `signé`, `ok`, `relancé 2x`… | 7 statuts normalisés (`ok` → signé, tracé) |
| Relance `x`, `oui`, `2` | `nb_relances` |
| Clients `MME PASQUIER` | rattachés au client existant |
| Lignes marquées DOUBLON | supprimées (relances fusionnées) |
| Même client + objet + montant | `doublon_suspect` |
| Compta : latin-1, `;`, décimales à virgule | lue proprement, tiers extrait du libellé |

**Quantités retrouvées** : le suivi ne donne pas les quantités, mais chaque montant est une combinaison exacte des prix des « tarifs perso ». Quand la combinaison est unique, on la retient : c'est le cas de 169 lignes sur 175, et les 6 restantes sont ambiguës (quantité NULL).

## Constats (preuves, rejouables avec `python -m etl.run_all`)

- 95 devis uniques, dont 3 lignes en double supprimées et 4 doublons probables.
- 22 devis sans statut, 20 sans taux de TVA exploitable.
- 20 devis à 5,5 % sans mention RGE, donc attestation à vérifier.
- 4 devis à taux réduit pour la Mairie de Saint-Sylvain, à vérifier : le taux réduit est réservé aux locaux d'habitation.
- 23 poses en dépassement de plus de 25 % des heures prévues, et 17 poses passées sans heures réelles.
- Compta : 28 avoirs fournisseurs passés au débit, 10 écritures avec débit ET crédit, 8 virements non identifiés.
- Fournisseurs : « Kpro » correspond probablement à K-Line (à valider). FenêtrAlu et Menuiz'Ouest sont hors référentiel, donc aucun accord n'est appliqué.

## Limites connues

- Montants du suivi supposés HT (cohérents avec les prix de vente des tarifs perso).
- Correspondance produits Bruno → référentiel proposée, non validée par Bruno (3 en confiance moyenne, « Volet battant bois » sans équivalent).
- Factures scannées, anciens devis PDF et notes de chantier pas encore traités (étapes suivantes).

## Garde-fous

Aucun prix n'est envoyé au client sans validation de Bruno. Aucun secret n'est commité (`.env` est dans `.gitignore`). Seules les données fictives fournies sont utilisées.
