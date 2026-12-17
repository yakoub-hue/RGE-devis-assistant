"""Évalue le LLM configuré sur les 6 factures scannées, contre la vérité terrain.

    python -m extract.eval_factures          (nécessite LLM_API_KEY)

Affiche la précision par champ et par ligne, et le coût n'est payé qu'une fois (cache).
Permet de comparer objectivement deux modèles : changer LLM_MODEL et relancer.
"""
from __future__ import annotations

from dotenv import load_dotenv

load_dotenv()

from etl.run_all import DONNEES  # noqa: E402
from extract import llm  # noqa: E402
from extract.factures import VERITE, cle_fichier  # noqa: E402

CHAMPS = ("fournisseur_brut", "numero", "date", "total_ht", "tva_pct", "total_ttc")


def egal(a, b) -> bool:
    if isinstance(b, (int, float)) and a is not None:
        try:
            return abs(float(a) - float(b)) < 0.01
        except (TypeError, ValueError):
            return False
    return str(a or "").strip().lower() == str(b or "").strip().lower()


def main():
    if not llm.disponible():
        print("LLM_API_KEY vide : rien à évaluer.")
        return
    ok_champs = tot_champs = ok_lignes = tot_lignes = 0
    for f in sorted((DONNEES / "03-Factures-fournisseurs-scannees").glob("*.jpg")):
        from extract.factures import SYSTEM, USER
        res = llm.complete_json(SYSTEM, USER, image=f, tache="eval_factures")
        ref = VERITE[cle_fichier(f)]
        erreurs = [c for c in CHAMPS if not egal(res.get(c), ref[c])]
        ok_champs += len(CHAMPS) - len(erreurs)
        tot_champs += len(CHAMPS)
        lignes_llm = {(str(l[1]).lower(), int(l[2]), round(float(l[3]), 2)) for l in res.get("lignes", [])}
        lignes_ref = {(l[1].lower(), l[2], l[3]) for l in ref["lignes"]}
        ok_lignes += len(lignes_llm & lignes_ref)
        tot_lignes += len(lignes_ref)
        print(f"{f.name:<36} champs KO : {erreurs or '-'}  lignes : {len(lignes_llm & lignes_ref)}/{len(lignes_ref)}")
    llm.vider_journal()
    print(f"\nModèle {llm.config()['model']} : champs {ok_champs}/{tot_champs} "
          f"({ok_champs / tot_champs:.0%}), lignes {ok_lignes}/{tot_lignes} ({ok_lignes / tot_lignes:.0%})")


if __name__ == "__main__":
    main()
