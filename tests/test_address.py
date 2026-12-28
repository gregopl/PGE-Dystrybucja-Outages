"""Examples of address data returned by PGE, including issue #9."""

import pytest

from custom_components.pge_dystrybucja_outages.address import (
    matches_address,
    normalize_house_number,
)


def row(city, street, numbers):
    return {"teryt": {"citySym": city, "streetSymUl": street}, "numbers": numbers}


@pytest.mark.parametrize(
    ("text", "normalized"),
    [("", ""), ("   ", ""), (" 15 a", "15A"), ("2e / 12", "2E/12"), ("1 ć", "1Ć")],
)
def test_normalization(text, normalized):
    assert normalize_house_number(text) == normalized


@pytest.mark.parametrize("text", ["1 2", "1, 2", "1-9", "2/", "DZ. 27", "A", "1;9"])
def test_invalid_number(text):
    with pytest.raises(ValueError):
        normalize_house_number(text)


@pytest.mark.parametrize(
    ("city", "number", "expected"),
    [
        ("0253126", "1", True),
        ("0253126", "11A", True),
        ("0253126", "14", False),
        ("0253126", "12", False),  # A note about Pępice
        ("0253126", "331/2", False),  # A parcel
        ("0253391", "15A", True),
        ("0253391", "15", False),
        ("0253391", "56/1", True),
        ("0253391", "56", False),
        ("0253391", "1", False),
        ("0253391", "77", False),
    ],
)
def test_issue_9(city, number, expected):
    notice = {
        "addresses": [
            row(
                "0253126",
                None,
                "., 1 / SZKOŁA /, 10, 11, 11A, 14D, DZ. NR 331/2, PĘPICE- 12",
            ),
            row("0253391", None, ", DZ. NR 335, 12, 15 A, 15a, 56/1, GÓRY 77"),
        ]
    }
    assert matches_address(notice, city, None, number) is expected


@pytest.mark.parametrize(
    ("numbers", "included", "excluded"),
    [
        ("1-23", "23", "24"),
        ("od numeru 1 do 13", "2", "14"),
        ("32-46 parzyste 15-29 nieparzyste", "19", "33"),
        ("1-21 33 38 61", "61", "22"),
        ("numery 89, 89A, 102", "89A", "8"),
        ("1 2 3 5 6 11 12", "12", "4"),
        ("nr 21; 23; 25; 27;", "25", "2"),
        ("4/1, 5, 6 A", "6A", "4"),
        ("bud. nr 349B, dz. nr 621/27, 621/28", "349B", "621/28"),
        ("2, DZ. NR 747/2, 7 C", "7C", "747/2"),
        ("1, 2, ST.TR. 3", "2", "3"),
    ],
)
def test_number_formats(numbers, included, excluded):
    notice = {"addresses": [row("0000123", "00456", numbers)]}
    assert matches_address(notice, "123", "456", included)
    assert not matches_address(notice, "123", "456", excluded)


@pytest.mark.parametrize(
    "numbers", [None, "", "   ", "cała ulica", "B/N", "od nr 73 w kierunku Szur"]
)
def test_keep_general_or_indeterminate_notices(numbers):
    assert matches_address({"addresses": [row(123, 456, numbers)]}, "123", "456", "14")


@pytest.mark.parametrize(
    "item", [{}, {"addresses": []}, {"addresses": None}, {"addresses": [None, {}]}]
)
def test_missing_address_data(item):
    assert matches_address(item, "123", "456", "14")


def test_street_and_no_street_are_distinct():
    notice = {
        "addresses": [
            row("0394097", "11139", "10, 12, 14, 8A, DZ 2437"),
            row("0394097", None, "28, 314k, 316 C, DZ. 2366"),
            row("0394097", "88888", None),
            row("0123456", "11139", "316 C"),
        ]
    }
    assert matches_address(notice, "0394097", "11139", "14")
    assert not matches_address(notice, "0394097", None, "14")
    assert matches_address(notice, "0394097", None, "316C")
    assert not matches_address(notice, "0394097", "11139", "316C")
    assert matches_address(notice, "0394097", None, None)
    assert matches_address(notice, "0394097", "11139", "")
    assert matches_address(notice, "0394097", "88888", "14")
    assert not matches_address(notice, "0394097", "99999", "14")
    assert matches_address(
        {"addresses": [row("0394097", None, None)]}, "0394097", "11139", "14"
    )


def test_street_label_when_teryt_code_missing():
    address = row("123", None, "20")
    address["teryt"]["streetName"] = "ul. Lipowa"
    notice = {"addresses": [address]}
    assert matches_address(notice, "123", "11139", "20", street_label="ul. Lipowa")
    assert not matches_address(notice, "123", "00470", "20", street_label="ul. Asnyka")
    assert not matches_address(notice, "123", None, "20")


def test_parcel_numbers_are_not_houses():
    notice = {"addresses": [row("123", None, "działki nr: 734/19; 736; 737/2;")]}
    for house in ("734/19", "736", "737/2"):
        assert not matches_address(notice, "123", None, house)
