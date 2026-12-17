# Évaluation sur 10 questions de Bruno (bruno)

Généré par `python -m eval.run --jeu bruno` avec le modèle (aucun : mode déterministe). Réponses attendues établies à la main : `eval/questions_bruno.json`.

| # | Question | Juste | Source citée | Voie | Temps |
|---|---|---|---|---|---|
| 1 | Quelle TVA pour la baie alu des Gaudin ? | ✅ | ✅ | requete_nommee | 1 ms |
| 2 | Quel fournisseur a un accord actif ? | ✅ | ✅ | requete_nommee | 1 ms |
| 3 | Le volet roulant solaire est-il éligible à la TVA à 5,5 % ? | ✅ | ✅ | requete_nommee | 1 ms |
| 4 | Quelle TVA pour un dressing ? | ✅ | ✅ | requete_nommee | 1 ms |
| 5 | Quelle TVA pour la porte d'entrée de la mairie de Saint-Sylvain ? | ✅ | ✅ | requete_nommee | 1 ms |
| 6 | La porte d'entrée alu est-elle éligible à la TVA à 5,5 % ? | ✅ | ✅ | requete_nommee | 0 ms |
| 7 | Où en est le devis D2026-018 ? | ✅ | ✅ | requete_nommee | 1 ms |
| 8 | Combien je perds en achetant hors accord fournisseur ? | ✅ | ✅ | requete_nommee | 1 ms |
| 9 | Combien de poses ont dépassé les heures prévues ? | ✅ | ✅ | requete_nommee | 1 ms |
| 10 | Quel est le chiffre d'affaires signé ? | ✅ | ✅ | requete_nommee | 1 ms |

**Copilote : 10/10 réponses justes, 10/10 avec la bonne source citée.**
_Comparaison « tableur dans un prompt » non exécutée : relancer avec `--baseline` et une clé LLM._
