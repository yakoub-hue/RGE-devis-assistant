# Évaluation sur 10 questions de Bruno (paraphrases)

Généré par `python -m eval.run --jeu paraphrases` avec le modèle gpt-6-luna. Réponses attendues établies à la main : `eval/questions_paraphrases.json`.

| # | Question | Juste | Source citée | Voie | Temps |
|---|---|---|---|---|---|
| 1 | Les Gaudin, leur baie coulissante, je facture à combien de TVA ? | ✅ | ✅ | requete_nommee | 16 ms |
| 2 | Chez qui j'ai encore une remise négociée en ce moment ? | ✅ | ✅ | requete_nommee | 3 ms |
| 3 | Le modèle ID4 de chez Bubendorff, il passe en taux réduit ? | ✅ | ✅ | requete_nommee | 1 ms |
| 4 | Un placard sur mesure dans une chambre, c'est quel taux ? | ✅ | ✅ | agent | 8577 ms |
| 5 | Pour la commune de Saint-Sylvain, une porte d'entrée, je mets combien ? | ✅ | ✅ | requete_nommee | 3 ms |
| 6 | La porte alu Graphik de K-Line est-elle RGE ? | ✅ | ✅ | requete_nommee | 2 ms |
| 7 | Le 18, il en est où ? | ✅ | ✅ | agent | 6857 ms |
| 8 | J'achète trop cher ailleurs que chez mes fournisseurs attitrés ? | ✅ | ✅ | agent | 3376 ms |
| 9 | Mes équipes de pose, elles débordent souvent sur le temps ? | ✅ | ✅ | requete_nommee | 27 ms |
| 10 | J'ai signé pour combien depuis janvier ? | ✅ | ✅ | agent | 12006 ms |

**Copilote : 10/10 réponses justes, 10/10 avec la bonne source citée.**
_Comparaison « tableur dans un prompt » non exécutée : relancer avec `--baseline` et une clé LLM._
