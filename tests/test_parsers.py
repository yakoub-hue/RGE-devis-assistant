from datetime import date, datetime

import pytest

from etl.parsers import (cle, date_semaine, parse_date, parse_jour, parse_nombre,
                         parse_numero_devis, parse_relances, parse_statut, parse_tva,
                         type_client)
from etl.run_all import quantites_possibles


@pytest.mark.parametrize("brut, attendu", [
    (7920, 7920.0), ("8 330€", 8330.0), ("6825 €", 6825.0), ("~2150", 2150.0),
    ("1 470,00 €", 1470.0), ("2,5 h", 2.5), ("1.234,56", 1234.56), ("?", None), (None, None),
])
def test_parse_nombre(brut, attendu):
    assert parse_nombre(brut) == attendu


@pytest.mark.parametrize("brut, attendu, supposee", [
    (datetime(2026, 11, 28), date(2026, 11, 28), False),
    ("17/02/2026", date(2026, 2, 17), False),
    ("17-10-26", date(2026, 10, 17), False),
    ("11/10", date(2026, 10, 11), True),
    ("20261022", date(2026, 10, 22), False),
    ("31/02/2026", None, False),
    (None, None, False),
])
def test_parse_date(brut, attendu, supposee):
    assert parse_date(brut) == (attendu, supposee)


@pytest.mark.parametrize("brut, attendu", [
    ("D2", "D2026-002"), ("2026/7", "D2026-007"), ("D2026-013", "D2026-013"),
    ("d39", "D2026-039"), (None, None), ("blabla", None),
])
def test_parse_numero_devis(brut, attendu):
    assert parse_numero_devis(brut) == attendu


@pytest.mark.parametrize("brut, attendu", [
    ("5,5 RGE", (5.5, True)), ("5.5%", (5.5, False)), ("10%", (10.0, False)),
    ("20", (20.0, False)), ("?", (None, False)), (None, (None, False)), ("7", (None, False)),
])
def test_parse_tva(brut, attendu):
    assert parse_tva(brut) == attendu


@pytest.mark.parametrize("brut, attendu", [
    ("SIGNE", "signe"), ("signé", "signe"), ("ok", "signe"), ("relancé 2x", "relance"),
    ("à refaire", "a_refaire"), ("en attente", "en_attente"), (None, "inconnu"),
])
def test_parse_statut(brut, attendu):
    assert parse_statut(brut) == attendu


def test_relances():
    assert [parse_relances(v) for v in (None, "x", "oui", "2")] == [0, 1, 1, 2]


def test_client_et_cle():
    assert cle("MME PASQUIER") == cle("Mme Pasquier")
    assert type_client("Mairie de Saint-Sylvain") == "collectivite"
    assert type_client("SCI Les Tilleuls") == "professionnel"
    assert type_client("Mme Nguyen") == "particulier"


def test_planning():
    assert parse_jour("Mardi") == parse_jour("mar") == 1
    assert date_semaine("S12", 1) == date(2026, 3, 17)


def test_quantites():
    # 2 baies à 2380 = 4760 (devis D2026-010)
    assert quantites_possibles(4760, [2380]) == [(2,)]
    assert quantites_possibles(100, [2380]) == []


def test_parse_date_iso_accords():
    """Les dates de fin d'accord du référentiel sont au format ISO : elles étaient perdues."""
    from datetime import date

    from etl.parsers import parse_date
    assert parse_date("2026-12-31") == (date(2026, 12, 31), False)
    assert parse_date("2026-02-30") == (None, False)
