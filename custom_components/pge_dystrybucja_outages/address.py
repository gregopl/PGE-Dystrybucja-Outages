"""Match a house locally against PGE addresses scoped by TERYT codes."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

_PART = r"[0-9]{1,6}\s*[A-ZĄĆĘŁŃÓŚŹŻ]{0,2}"
_HOUSE = re.compile(rf"{_PART}(?:\s*/\s*{_PART})?")
_PREFIX = re.compile(r"^(?:BUD\.?\s*)?(?:NR\.?|NUMERY|NUMER|BLOK)\s*:?\s*")
_PARCEL = re.compile(r"^DZ(?=\.|/|\s|[0-9]|NR|IAŁK|$)")
_TOKEN = re.compile(r"[0-9]{1,6}[A-Z]{0,2}(?:/[0-9]{1,6}[A-Z]{0,2})?(?=\s|$)")
_RANGE = re.compile(
    r"(?:OD\s+(?:(?:NR\.?|NUMERU)\s+)?)?([0-9]{1,6})\s*(?:[-–—]|DO)\s*"
    r"([0-9]{1,6})(?:\s+(PARZYSTE|NIEPARZYSTE))?(?=\s|$)"
)


def normalize_house_number(value: str) -> str:
    """Accept a single number, keeping suffixes and slashes significant."""
    value = value.strip().upper()
    if value and not _HOUSE.fullmatch(value):
        raise ValueError("Invalid house number")
    return "".join(value.split())


def _matches_numbers(numbers: Any, house: str) -> bool:
    """Keep general notices, but require a match on an explicit list of houses."""
    if not isinstance(numbers, str) or not numbers.strip():
        return True

    found_list = False
    parcel_series = plural_parcels = False
    for part in re.split(r"[,;\n]", numbers.upper()):
        part = part.strip()
        if not part:
            continue
        if _PARCEL.match(part):
            # "dz. nr 621/27, 621/28" and "działki nr: 734/19; 736".
            # A single parcel may also precede houses, e.g. "DZ. 335, 1, 12".
            found_list = True
            parcel_series = True
            plural_parcels = part.startswith("DZIAŁKI")
            continue
        if (
            parcel_series
            and (plural_parcels or "/" in part)
            and re.fullmatch(r"[0-9]+(?:/[0-9]+)?", part)
        ):
            continue
        parcel_series = False
        part = _PREFIX.sub("", part)
        if _HOUSE.fullmatch(part):
            found_list = True
            if "".join(part.split()) == house:
                return True
            continue

        # PGE also uses space-separated lists, e.g. "1-21 33 38 61",
        # and annotations such as "1 / SZKOŁA /". Never search free text
        # for digits, which could refer to a parcel or another village.
        while part:
            if match := _RANGE.match(part):
                low, high, parity = match.groups()
                if int(low) > int(high):
                    return True  # ambiguous notation
                number = int(re.match(r"[0-9]+", house)[0])
                if int(low) <= number <= int(high) and (
                    parity is None or number % 2 == (parity == "NIEPARZYSTE")
                ):
                    return True
            elif match := _TOKEN.match(part):
                if match[0] == house:
                    return True
            else:
                break
            found_list = True
            part = part[match.end() :].lstrip()
    return not found_list


def matches_address(
    item: Mapping[str, Any],
    city_sym: str,
    street_sym: str | None,
    house: str | None,
    *,
    street_label: str | None = None,
) -> bool:
    """Use only the relevant address rows, never numbers from another street."""
    if not house:
        return True  # Preserve the city/street selection of earlier versions.
    addresses = item.get("addresses")
    if not isinstance(addresses, list) or not addresses:
        return True

    has_location = False
    for address in addresses:
        if not isinstance(address, dict):
            continue
        teryt = address.get("teryt")
        if not isinstance(teryt, dict) or not teryt:
            continue
        has_location = True
        city = teryt.get("citySym")
        if city is not None and str(city).zfill(7) != str(city_sym).zfill(7):
            continue
        street = teryt.get("streetSymUl")
        numbers = address.get("numbers")
        if street is not None and street != "":
            if not street_sym or str(street).zfill(5) != str(street_sym).zfill(5):
                continue
        elif street_name := teryt.get("streetName"):
            # Use the label only when the street code is missing.
            if not street_sym or (
                street_label and str(street_name).casefold() != street_label.casefold()
            ):
                continue
        elif street_sym and isinstance(numbers, str) and numbers.strip():
            # A mixed village can have both street and village-only numbering.
            continue
        if _matches_numbers(numbers, house):
            return True

    # No usable location data means the API's area-level result is all we have.
    return not has_location
