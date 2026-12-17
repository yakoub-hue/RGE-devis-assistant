"""Évaluation du copilote sur 10 questions de Bruno (kit MD5 : « vérifier sur 10 questions que le
copilote répond juste et cite sa source mieux qu'avec le tableur collé dans un prompt »).

    python -m eval.run                         # 10 questions de Bruno, copilote
    python -m eval.run --baseline              # + comparaison : référentiel collé dans un prompt (LLM_API_KEY)
    python -m eval.run --jeu paraphrases       # mêmes besoins, formulés autrement : mesure l'agent LLM

Écrit eval/resultats.md (ou eval/resultats_paraphrases.md). Lancer `python -m pipeline` avant sur une base neuve.
"""
from __future__ import annotations

import json
import sys
import time
import unicodedata
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ICI = Path(__file__).resolve().parent
QUESTIONS = json.loads((ICI / "questions_bruno.json").read_text(encoding="utf-8"))["questions"]
JEUX = {"bruno": "questions_bruno.json", "paraphrases": "questions_paraphrases.json"}


def _norm(t: str) -> str:
    """Comparaison tolérante à la mise en forme d'un LLM : accents (« envoyé » = « envoye »),
    espaces insécables (« 2 733,41 »), gras markdown, casse."""
    t = unicodedata.normalize("NFKD", t.replace("\u202f", " ").replace("\u00a0", " ").replace("**", ""))
    return "".join(c for c in t if not unicodedata.combining(c)).lower()


def noter(reponse: str, sources: list[str], q: dict) -> tuple[bool, bool]:
    juste = all(_norm(a) in _norm(reponse) for a in q["attendu"])
    source = any(_norm(q["source"]) in _norm(s) for s in sources)
    return juste, source


def baseline(question: str) -> str:
    """Le « tableur collé dans un prompt » : tout le référentiel en CSV + la question, sans graphe ni outils."""
    import openpyxl

    from extract import llm
    wb = openpyxl.load_workbook(ICI.parent / "data" / "raw" / "2-Referentiels-Ateliers-Michel.xlsx", data_only=True)
    tableur = "\n\n".join(f"## {ws.title}\n" + "\n".join(";".join("" if c is None else str(c) for c in r)
                                                           for r in ws.iter_rows(values_only=True)) for ws in wb)
    notes = "\n".join(p.read_text(encoding="utf-8") for p in
                      sorted((ICI.parent / "data/raw/3-Donnees-Ateliers-Michel-FICTIF/05-Notes-de-chantier").glob("*.txt")))
    r = llm.complete_json("Tu es l'assistant de Bruno, menuisier. Réponds en français à partir des tableaux fournis "
                          "et cite ta source. JSON {\"reponse\": str, \"source\": str}.",
                          f"Référentiel :\n{tableur}\n\nNotes de chantier :\n{notes}\n\nQuestion : {question}",
                          tache="eval_baseline")
    return f"{r.get('reponse', '')} (source : {r.get('source', '')})"


def main(argv=None, ecrire: bool = True):
    """ecrire=False : les tests mesurent sans écraser les preuves enregistrées dans eval/."""
    argv = argv if argv is not None else sys.argv[1:]
    from api.graphrag import repondre
    from extract import llm
    jeu = argv[argv.index("--jeu") + 1] if "--jeu" in argv else "bruno"
    questions = json.loads((ICI / JEUX[jeu]).read_text(encoding="utf-8"))["questions"]
    avec_baseline = "--baseline" in argv and llm.disponible()
    lignes, score_j, score_s, score_b, echecs = [], 0, 0, 0, []
    for q in questions:
        t0 = time.perf_counter()
        r = repondre(q["question"])
        ms = (time.perf_counter() - t0) * 1000
        juste, source = noter(r["reponse"], r.get("sources", []), q)
        score_j += juste
        score_s += source
        if not (juste and source):          # trace de l'échec : on garde ce que le copilote a vraiment répondu
            outils = ", ".join(o["outil"] for o in r.get("outils", []))
            echecs.append(f"- **Q{q['id']}** ({r['methode']}{' : ' + outils if outils else ''}) : "
                          + r["reponse"].replace("\n", " ")[:300] + f" — sources : {r.get('sources', [])[:3]}")
        b = ""
        if avec_baseline:
            rb = baseline(q["question"])
            jb = all(_norm(a) in _norm(rb) for a in q["attendu"])
            score_b += jb
            b = f" | {'✅' if jb else '❌'}"
        lignes.append(f"| {q['id']} | {q['question']} | {'✅' if juste else '❌'} | {'✅' if source else '❌'} | "
                      f"{r['methode']} | {ms:.0f} ms{b} |")
        print(f"{q['id']:>2}. {'OK ' if juste and source else 'KO '} {q['question']}")
    entete = "| # | Question | Juste | Source citée | Voie | Temps" + (" | Tableur dans un prompt |" if avec_baseline else " |")
    sep = "|---|---|---|---|---|---" + ("|---|" if avec_baseline else "|")
    n = len(questions)
    md = [f"# Évaluation sur {n} questions de Bruno ({jeu})", "",
          f"Généré par `python -m eval.run --jeu {jeu}` avec le modèle {llm.config()['model'] if llm.disponible() else '(aucun : mode déterministe)'}. "
          f"Réponses attendues établies à la main : `eval/{JEUX[jeu]}`.", "",
          entete, sep, *lignes, "",
          f"**Copilote : {score_j}/{n} réponses justes, {score_s}/{n} avec la bonne source citée.**"]
    if avec_baseline:
        md.append(f"**Référentiel collé dans un prompt ({llm.config()['model']}) : {score_b}/{n} réponses justes.**")
    else:
        md.append("_Comparaison « tableur dans un prompt » non exécutée : relancer avec `--baseline` et une clé LLM._")
    llm.vider_journal()
    sortie = "resultats.md" if jeu == "bruno" else f"resultats_{jeu}.md"
    if echecs:
        md += ["", "## Réponses en échec (pour analyse)", *echecs]
    if ecrire:
        (ICI / sortie).write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\nCopilote : {score_j}/{n} justes, {score_s}/{n} sourcées -> eval/{sortie}")
    return score_j, score_s


if __name__ == "__main__":
    main()
