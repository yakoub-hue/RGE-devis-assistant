"""Fonctions de nettoyage unitaires (pures, testées dans tests/test_parsers.py).

Chaque parseur renvoie la valeur normalisée, ou None si la valeur est
inexploitable. Aucun parseur ne lève d'exception sur une donnée sale :
c'est l'appelant qui journalise l'anomalie.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime

ANNEE_PAR_DEFAUT = 2026


# --------------------------------------------------------------------------- texte
def sans_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def cle(s: str | None) -> str:
    """Clé de comparaison : minuscules, sans accents, espaces compactés."""
    if s is None:
        return ""
    s = sans_accents(str(s)).lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return s.strip()


# --------------------------------------------------------------------------- nombres
def parse_nombre(v) -> float | None:
    """'1 470,00 €' -> 1470.0 ; '~2150' -> 2150.0 ; '8 330€' -> 8330.0 ; 7920 -> 7920.0"""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if not s or s in {"?", "-", "N/A"}:
        return None
    s = s.replace(" ", " ").replace(" ", " ")
    s = re.sub(r"[€~h%]|W/m²K|m²K/W", "", s, flags=re.I)
    s = s.replace(" ", "")
    if "," in s and "." in s:          # 1.234,56
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


# --------------------------------------------------------------------------- dates
_RE_DMY = re.compile(r"^(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2,4}))?$")


def parse_date(v, annee_defaut: int = ANNEE_PAR_DEFAUT) -> tuple[date | None, bool]:
    """Renvoie (date, annee_supposee).

    Formats vus chez Bruno : datetime Excel, '17/02/2026', '17-10-26', '11/10' (sans année), '2026-12-31' (ISO).
    """
    if v is None or v == "":
        return None, False
    if isinstance(v, datetime):
        return v.date(), False
    if isinstance(v, date):
        return v, False
    s = str(v).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):  # 2026-12-31 (onglet Accords du référentiel)
        try:
            return date.fromisoformat(s), False
        except ValueError:
            return None, False
    if re.fullmatch(r"\d{8}", s):  # 20261022 (export compta)
        try:
            return datetime.strptime(s, "%Y%m%d").date(), False
        except ValueError:
            return None, False
    m = _RE_DMY.match(s)
    if not m:
        return None, False
    j, mo, a = m.groups()
    supposee = a is None
    if a is None:
        an = annee_defaut
    elif len(a) == 2:
        an = 2000 + int(a)
    else:
        an = int(a)
    try:
        return date(an, int(mo), int(j)), supposee
    except ValueError:
        return None, supposee


# --------------------------------------------------------------------------- devis
def parse_numero_devis(v) -> str | None:
    """'D2' -> 'D2026-002' ; '2026/7' -> 'D2026-007' ; 'D2026-013' -> 'D2026-013'."""
    if v is None:
        return None
    s = str(v).strip().upper()
    m = re.fullmatch(r"D?(?:2026[-/])?0*(\d{1,4})", s)
    if not m:
        return None
    return f"D2026-{int(m.group(1)):03d}"


def parse_tva(v) -> tuple[float | None, bool]:
    """Renvoie (taux en %, mention RGE). '5,5 RGE' -> (5.5, True) ; '10%' -> (10.0, False) ; '?' -> (None, False)."""
    if v is None:
        return None, False
    s = str(v)
    rge = "rge" in s.lower()
    taux = parse_nombre(s.lower().replace("rge", ""))
    if taux is not None and taux not in (5.5, 10.0, 20.0):
        return None, rge
    return taux, rge


STATUTS = {
    "signe": "signe", "ok": "signe",
    "envoye": "envoye",
    "relance 2x": "relance",
    "en attente": "en_attente",
    "perdu": "perdu",
    "a refaire": "a_refaire",
}


def parse_statut(v) -> str:
    if v is None or str(v).strip() == "":
        return "inconnu"
    return STATUTS.get(cle(v), "inconnu")


def parse_relances(v) -> int:
    """None -> 0 ; 'x' / 'oui' -> 1 ; '2' -> 2."""
    if v is None:
        return 0
    s = cle(v)
    if s in {"x", "oui"}:
        return 1
    n = parse_nombre(s)
    return int(n) if n is not None else 1


def type_client(nom: str) -> str:
    k = cle(nom)
    if k.startswith("mairie"):
        return "collectivite"
    if k.startswith(("sci", "copro", "sarl", "sas")):
        return "professionnel"
    return "particulier"


# --------------------------------------------------------------------------- planning
JOURS = {"lun": 0, "lundi": 0, "mar": 1, "mardi": 1, "mer": 2, "mercredi": 2,
         "jeu": 3, "jeudi": 3, "ven": 4, "vendredi": 4, "sam": 5, "samedi": 5}


def parse_jour(v) -> int | None:
    return JOURS.get(cle(v)) if v else None


def date_semaine(semaine, jour_idx: int | None, annee: int = ANNEE_PAR_DEFAUT) -> date | None:
    """'S12' + mardi -> date ISO de la semaine 12 de 2026."""
    m = re.search(r"\d+", str(semaine or ""))
    if not m or jour_idx is None:
        return None
    try:
        return date.fromisocalendar(annee, int(m.group()), jour_idx + 1)
    except ValueError:
        return None
