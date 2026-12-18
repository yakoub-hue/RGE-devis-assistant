# Copilote Ateliers Michel

Copilote d'atelier pour Bruno (Ateliers Michel, menuiserie RGE près d'Angers). Projet MD5 Data & IA, HETIC, semaine du 14/12/2026.
Toutes les données sont fictives.

**Application en ligne :** https://copilote-ateliers-michel-api-ze45.onrender.com (front et API, doc `/docs`) · front Vercel facultatif
**Vidéo de démo :** [voir la vidéo](https://drive.google.com/file/d/1iy4xCLLPXSVLRqwCl8IA-mKsTsAHsDGb/view?usp=sharing)
**Parcours de démo :** menu « ▶ Parcours de démo » (7 étapes, 10 minutes).

## Ce que fait le copilote

| Module (kit MD5) | Statut | Ce que Bruno y gagne |
|---|---|---|
| 1. Pré-devis | ✅ | Il colle ses notes de chantier ; un **agent** (LLM + outils catalogue, règle TVA, chiffrage) prépare une fiche chiffrée **qu'il valide** avant envoi. Durée mesurée et affichée. |
| 2. Question au référentiel | ✅ | « Quelle TVA pour la baie alu des Gaudin ? » → « 5,5 % (règle RGE-BAIE-02) … Source : règle, produit, relation du graphe, note de chantier ». |
| 3. Tableau de bord | ✅ | CA signé et **prévisionnel**, devis en cours, taux de signature, remises perdues, **chantiers de la semaine**. |
| 4. Alertes | ✅ | Accord fournisseur qui expire (17 jours), devis sans réponse depuis plus de 10 jours, règle modifiée, pré-devis à valider, plus 320 anomalies de données. |
| 5. Brief du matin | ✅ | Relances, pré-devis à finir, accords qui expirent. |
| 6. Gestion du référentiel | ✅ | Tarifs, seuils et accords modifiables par formulaire, avec journal des modifications ; règles et graphe recalculés. |

## Architecture

```
                 ┌──────────────── Vercel ────────────────┐
  Bruno ───────► │ front/ : HTML + CSS + JS (sans build)  │
                 └───────────────────┬────────────────────┘
                                     │ HTTPS / JSON
                 ┌───────────────────▼──────────── Render ───────────────────────────────┐
                 │ api/ FastAPI : routes REST validées (Pydantic), OpenAPI sur /docs      │
                 │   graphrag.py   questions → requêtes nommées sourcées → GraphRAG (LLM) │
                 │   agent         pré-devis : LLM qui appelle des outils (extract/agent) │
                 │ domaine/ regles.py (moteur RGE / TVA / majorations) · analyses.py     │
                 └──────┬──────────────────────────┬───────────────────────┬─────────────┘
                        │ SQL                      │ Cypher (bolt)         │ HTTPS
              ┌─────────▼─────────┐      ┌─────────▼──────────┐   ┌────────▼────────┐
              │ Render Postgres    │      │ Neo4j AuraDB Free  │   │ LLM GPT-6 Luna  │
              │ source de vérité   │─────►│ graphe dérivé      │   │ (facultatif)    │
              └─────────▲─────────┘      └────────────────────┘   └─────────────────┘
                        │ python -m pipeline (ETL → documents → graphe)
                    data/raw : tableurs, compta, scans, PDF, notes
```

- **SQL est la source de vérité** : transactions, agrégats et historique. **Le graphe est une vue dérivée**, reconstruite depuis SQL et resynchronisée après chaque pré-devis ou modification du référentiel. Les deux ne peuvent pas diverger.
- **Le LLM lit, le code décide** : aucun taux de TVA ni aucun prix n'est décidé par le LLM. Ils viennent du moteur de règles, qui lit ses seuils dans le référentiel et cite chaque règle appliquée.
- **Le LLM : GPT-6 Luna** (`gpt-6-luna`, 0,10 $ / 0,50 $ par million de tokens, vision et appels d'outils) sert 6 tâches : lecture des factures scannées, lecture des notes, agent pré-devis, agent de questions, reformulation du brief, et comparaison d'évaluation. Une seule couche (`extract/llm.py`) gère le cache, les relances en cas d'erreur, le niveau de raisonnement et le journal de chaque appel (tokens, coût, latence) ; ce journal est visible sur la page Démo (`/api/ia`).
- **Tout fonctionne sans clé LLM ni Neo4j** : on retombe sur la lecture par règles, les requêtes nommées et le graphe en mémoire. La démo ne dépend d'aucun service payant.

### Le graphe : la connaissance de Bruno formalisée

Il reprend les 9 concepts de l'ontologie de départ du kit (`graph/build.py`, schéma dans `graph/queries.py`) :

```
(Commercial)-[:VALIDE]->(PreDevis)            (Fournisseur)-[:A_NEGOCIE]->(Accord {remise, date_fin})
(Devis)-[:CHIFFRE]->(Chantier)-[:CONTIENT]->(Ouvrage)-[:EST_UN]->(ProduitBruno)-[:CORRESPOND_A]->(Produit)
(Produit)-[:APPARTIENT_A]->(Categorie)<-[:S_APPLIQUE_A]-(Regle)      (Produit)-[:FOURNI_PAR]->(Fournisseur)
(Produit)-[:ELIGIBLE|NON_ELIGIBLE {raison}]->(Regle)                 (Devis)-[:ENFREINT {message}]->(Regle)
```

Les règles cachées deviennent des relations. Par exemple, le volet roulant solaire a ΔR = 0,22, alors que RGE-VOLET-04 exige ΔR > 0,22 : il porte donc une relation `NON_ELIGIBLE` avec sa raison. Chaque nœud du référentiel garde sa `source` (fichier, onglet, catalogue), ce qui permet au copilote de citer d'où vient une réponse.

## Preuves (rejouables)

| Affirmation | Comment la vérifier |
|---|---|
| 10/10 questions de Bruno justes et sourcées | `python -m eval.run` → `eval/resultats.md` (et page Démo) |
| Les mêmes questions reformulées : **6/10 sans LLM, 8 à 10/10 avec GPT-6 Luna** selon les essais (6 par requête nommée, le reste par l'agent) | `python -m eval.run --jeu paraphrases` → `eval/resultats_paraphrases.md` |
| Factures scannées lues par GPT-6 Luna : 6/6 totaux exacts, toutes les lignes rapprochées | `python -m extract.eval_factures` |
| Coût réel : environ 40 appels au modèle pour moins de 0,004 $ | page Démo, `/api/ia` |
| **Copilote 10/10, contre 3/10 pour le référentiel collé dans un prompt** (même modèle GPT-6 Luna) | `python -m eval.run --baseline` → `eval/resultats.md` |
| 101 tests passent, sur SQLite **et** PostgreSQL | `python -m pytest -q` · `TEST_DATABASE_URL=postgresql://… python -m pytest -q` |
| Pré-devis en ~7 s par l'agent GPT-6 Luna (5 appels d'outils), < 0,1 s sans LLM, contre ~75 min à la main | durée affichée sur chaque fiche (`duree_ms`) |
| Précision du LLM sur les 6 factures scannées | `python -m extract.eval_factures` (nécessite une clé LLM) |

## Lancer en local

```bash
python -m venv .venv && source .venv/Scripts/activate   # Windows Git Bash ; .venv/bin/activate sous Mac/Linux
pip install -r requirements.txt
cp .env.example .env
python -m pipeline --sans-graphe
uvicorn api.main:app --reload                              # http://localhost:8000 (doc : /docs)
python -m pytest -q
```

Tout le système avec Neo4j : `docker compose up --build`, puis http://localhost:8000 et http://localhost:7474.

## Déployer (offres gratuites)

1. **Render** : **New + → Blueprint**, puis choisir ce dépôt. Le fichier `render.yaml` crée l'API (qui sert aussi le front) et sa base **Render Postgres**, reliées automatiquement (`DATABASE_URL`). Saisir seulement `LLM_API_KEY` (clé Gemini ; vide = mode sans LLM). Le premier démarrage remplit la base ; les suivants la conservent (`--si-absent`).
2. **Neo4j AuraDB Free** (facultatif) : sans lui, le graphe est construit en mémoire. Pour l'activer, ajouter `NEO4J_URI` (`neo4j+s://…`), `NEO4J_USER` et `NEO4J_PASSWORD` dans **Environment** sur Render.
3. **Vercel** (facultatif, le front est déjà servi par Render) : **Add New → Project**, avec **Root Directory** = `front`. Mettre l'URL Render dans `front/config.js` (`API_URL_DEFAUT`).

La base Render Postgres gratuite expire 30 jours après sa création (14 jours de grâce pour passer en payant, puis suppression, sans sauvegarde). Une base neuve et vide est remplie à nouveau au démarrage suivant de l'API ; seules les saisies faites dans l'interface sont perdues.

Aucun secret n'est dans le dépôt : tout passe par les variables d'environnement (`.env` local, réglages Render).

## Données et nettoyage (étape 1)

- **Référentiel** : 6 fournisseurs et accords (dates de fin incluses), 14 produits, 9 règles.
- **Activité** : 95 devis uniques nettoyés, 175 lignes, 109 poses et 219 écritures comptables.
- **Quantités retrouvées** : 169 lignes sur 175, à partir des prix des « tarifs perso ».
- **Documents** : 5 devis PDF (lecture par regex), 6 factures scannées (LLM vision, ou vérité terrain sans clé) et 4 notes de chantier transformées en pré-devis.
- **Anomalies** : 320, chacune tracée jusqu'à son fichier, sa ligne et sa valeur brute.

Constats principaux :
- 2 733 € de remises perdues (achats hors accord) ;
- 30 devis à risque TVA (45 règles enfreintes) ;
- aucune des 6 factures scannées n'apparaît dans la comptabilité ;
- des PDF dont le nom ne correspond pas au client ;
- 23 poses en dépassement d'heures.

## Limites connues (dites honnêtement)

- **Les 10 questions d'évaluation** ont été écrites par l'équipe pendant le développement. Le 10/10 prouve que ces questions sont bien traitées, pas que toute question l'est. Reformulées, elles donnent 6/10 sans LLM et 8 à 10/10 avec l'agent GPT-6 Luna : la sortie d'un LLM varie d'un essai à l'autre.
- **La comparaison « tableur dans un prompt »** donne au modèle le référentiel et les notes de chantier, pas le suivi des devis, la compta ni le planning. Les questions 7 à 10 lui sont donc impossibles par construction. Sur les 6 questions de référentiel, le résultat est de 6/6 pour le copilote contre 3/6 pour le prompt seul.
- **Ce que les tests réels ont appris** : sur `/v1/chat/completions`, GPT-6 refuse les outils quand un raisonnement est actif ; les agents tournent donc avec `reasoning_effort=none`. Le modèle s'est aussi trompé en comptant des lignes ; les comptes et totaux sont désormais calculés par le code avant de lui être transmis. Enfin, il répondait aux questions hors sujet ; il les refuse maintenant.
- **Sans clé LLM**, les agents et le GraphRAG ne tournent pas. Ils sont testés avec un LLM simulé (101 tests) ; le repli déterministe prend le relais.
- **Pas d'authentification** : l'URL publique ne doit contenir que les données fictives.
- **Render gratuit** se met en veille après 15 minutes : la première requête prend environ 50 secondes.
- **Date de référence** fixée au 14/12/2026 (`DATE_REFERENCE`). Le planning fourni s'arrête au 04/12 : le tableau de bord affiche donc la dernière semaine planifiée.
- **À faire valider par Bruno** : les correspondances produits, les alias fournisseurs (KPRO = K-Line ?), et l'hypothèse que les montants du suivi sont hors taxe.

## Garde-fous

Aucun prix n'est envoyé au client sans validation de Bruno : un pré-devis ne peut pas être validé tant que sa TVA n'est pas déterminée. Aucun secret n'est commité. Seules les données fictives fournies sont utilisées.
