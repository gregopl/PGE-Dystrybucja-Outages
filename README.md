# PGE Dystrybucja Wyłączenia | PGE Dystrybucja Outages

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-blue.svg)](https://hacs.xyz/)
![Version](https://img.shields.io/badge/version-0.2.0-green)
[![Issues](https://img.shields.io/github/issues/gregopl/PGE-Dystrybucja-Outages)](https://github.com/gregopl/PGE-Dystrybucja-Outages/issues)
[![Stars](https://img.shields.io/github/stars/gregopl/PGE-Dystrybucja-Outages?style=social)](https://github.com/gregopl/PGE-Dystrybucja-Outages/stargazers)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/gregopl/PGE-Dystrybucja-Outages/blob/main/LICENSE)
[![Last commit](https://img.shields.io/github/last-commit/gregopl/PGE-Dystrybucja-Outages)](https://github.com/gregopl/PGE-Dystrybucja-Outages/commits/main)

## 🇵🇱 PL (Polski)

Integracja dla Home Assistanta pobiera z PGE Dystrybucja informacje o awariach i planowanych wyłączeniach. Możesz monitorować wiele lokalizacji. Każda ma osobny sensor i może korzystać ze wspólnego kalendarza lokalnego.

### Aktualizacja do [0.2.0](https://github.com/gregopl/PGE-Dystrybucja-Outages/releases/tag/v0.2.0)

Zainstaluj aktualizację i **uruchom ponownie Home Assistant**. Samo przeładowanie wpisu nie wczyta nowego kodu. Zachowaj skonfigurowane adresy i kalendarz.

Adresy dodane w wersji 0.1.6 lub starszej nadal obejmują całą wybraną miejscowość lub ulicę. Jeśli korzystasz z bety, zapisane numery domów zostaną zachowane. Aby dodać numer, otwórz menu **⋮** przy wpisie integracji i wybierz **Skonfiguruj ponownie**. Wyczyszczenie pola przywraca poprzedni zakres. Identyfikator encji i wcześniejsze wydarzenia w kalendarzu pozostają bez zmian.

### Jak działa numer domu

| Ulica | Numer domu | Zakres |
|---|---|---|
| pominięta | pusty | Cała miejscowość |
| pominięta | `20` | Dom 20 z adresem bez nazwy ulicy |
| Lipowa | pusty | Cała ul. Lipowa |
| Lipowa | `20` | Dom 20 przy ul. Lipowej |

Filtr działa lokalnie w HA i obejmuje sensor oraz nowe wpisy w kalendarzu. Do PGE trafiają tylko kody miejscowości i ewentualnie ulicy. Numery `15 A` i `15a` są równoważne. Numery `15`, `15A` i `15/1` są odrębne. W prostych zakresach, np. `1–23`, integracja sprawdza część liczbową.

PGE czasem publikuje komunikaty ogólne bez wykazu domów. Takie ostrzeżenia nadal się pojawią. Opisy słowne, nietypowe zakresy i numery działek mogą być niejednoznaczne. Jeśli zależy Ci na wszystkich komunikatach z okolicy, pozostaw pole numeru puste.

### Jak odczytać sensor

Sensor pokazuje liczbę pełnych godzin do najbliższego wyłączenia. Trwające wyłączenie ma pierwszeństwo. W automatyzacjach sprawdzaj atrybut `active`, ponieważ wartość `0` może oznaczać kilka sytuacji.

| Sytuacja | Stan sensora | `active` | `type` |
|---|---|---|---|
| Trwa awaria | `0` | `true` | `outage` |
| Trwa planowane wyłączenie | `0` | `true` | `planned` |
| Do planowanego wyłączenia zostało 45 minut | `0` | `false` | `planned` |
| Brak wyłączeń w danych PGE | `0` | `false` | `none` |
| Błąd odświeżania | `unavailable` | — | — |

Atrybuty `start` i `stop` podają godziny wybranego zdarzenia. Sensor aktualizuje odliczanie oraz początek i koniec znanych przerw lokalnie. Nowe awarie i zmiany w harmonogramie pojawiają się po kolejnym pobraniu danych, domyślnie co 120 minut. Jeśli pierwsze połączenie się nie uda, HA ponowi próbę konfiguracji.

### Kalendarz

Każdy przedział czasowy z komunikatu PGE otrzymuje osobny wpis, zatytułowany *PGE Wyłączenie: Planowane* lub *PGE Wyłączenie: Awaria*. Gdy kalendarz uruchomi się po sensorach, integracja automatycznie zapisze pobrane wydarzenia. Po błędzie zapisu ponowi próbę po 30 sekundach, a w razie potrzeby po kolejnych 2 i 10 minutach.

Każda lokalizacja przechowuje identyfikatory zapisanych wydarzeń. Integracja nie edytuje wcześniej dodanych wpisów. Ręczne usunięcie wydarzenia z kalendarza nie resetuje zapamiętanego identyfikatora.

### Instalacja

Wymagany jest Home Assistant 2025.6.0 lub nowszy. Wybierz jedną metodę instalacji.

- **Marketplace od HA 2026.11** — otwórz **Ustawienia → Marketplace → Add from link** i dodaj `https://github.com/gregopl/PGE-Dystrybucja-Outages`. Otwórz repozytorium i zainstaluj integrację.
- **HACS do HA 2026.10** — w **Niestandardowych repozytoriach** dodaj `https://github.com/gregopl/PGE-Dystrybucja-Outages` jako integrację. Otwórz ją w HACS i wybierz **Pobierz**.
- **Ręcznie** — pobierz [najnowsze wydanie](https://github.com/gregopl/PGE-Dystrybucja-Outages/releases/latest) i skopiuj katalog `custom_components/pge_dystrybucja_outages` do `/config/custom_components/pge_dystrybucja_outages`.

### Pierwsza konfiguracja

1. Uruchom ponownie Home Assistant i przygotuj kalendarz lokalny.
2. W **Ustawienia → Urządzenia i usługi → Dodaj integrację** wyszukaj **PGE Dystrybucja**.
3. Wpisz miejscowość i wybierz ulicę. Jeśli adres nie ma ulicy, wybierz **Pomiń** lub pozostaw pole ulicy puste. Przy braku ulic kreator sam przejdzie dalej.
4. Opcjonalnie wpisz jeden numer domu i wybierz encję kalendarza lokalnego. Możesz dodać różne numery na tej samej ulicy. Jeśli kilka wpisów obejmuje to samo wyłączenie i korzysta ze wspólnego kalendarza, każdy może dodać własne wydarzenie.

### Uwagi
- Nieoficjalna integracja. Wykorzystuje publiczne API używane przez strony internetowe PGE: `https://pgedystrybucja.pl/wylaczenia/planowane-wylaczenia` i `https://pgedystrybucja.pl/wylaczenia/aktualne-przerwy-w-dostawie-energii` (API URLs: `falcon.gkpge.pl`, `power-outage.gkpge.pl`)
- Autor: @gregopl. <a href="https://www.buymeacoffee.com/gregopl" target="_blank"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me A Coffee" style="height: 27px !important;width: 98px !important;" ></a>

---

## 🇬🇧 EN (English)

This Home Assistant integration retrieves unplanned and scheduled power outages from PGE Dystrybucja. Each location has its own sensor. Multiple locations can share one local calendar.

### Upgrading to [0.2.0](https://github.com/gregopl/PGE-Dystrybucja-Outages/releases/tag/v0.2.0)

Install the update and **restart Home Assistant**. Reloading an entry alone will not load the new code. Keep your existing locations and calendar.

Locations added in 0.1.6 or earlier still cover the entire selected town or street. House numbers saved in the beta are preserved. To add a house number, open the **⋮** menu on the integration entry and choose **Reconfigure**. Clear the field to restore the previous coverage. The entity ID and existing calendar events stay unchanged.

### How house numbers work

| Street | House number | Coverage |
|---|---|---|
| Skipped | Empty | Entire town |
| Skipped | `20` | House 20 with no named street |
| Lipowa | Empty | All of Lipowa Street |
| Lipowa | `20` | House 20 on Lipowa Street |

Home Assistant applies the filter locally to the sensor and new calendar events. It sends only the town and optional street codes to PGE. The numbers `15 A` and `15a` are equivalent. The numbers `15`, `15A` and `15/1` are distinct. Simple ranges such as `1–23` use the numeric part.

General notices without house lists are still shown. Free-form descriptions, unusual ranges and parcel references can be ambiguous. Leave the number empty to receive all notices for the area.

### Reading the sensor

The sensor shows whole hours until the next outage. An ongoing outage takes priority. Use the `active` attribute in automations because several situations produce a value of `0`.

| Situation | Sensor state | `active` | `type` |
|---|---|---|---|
| Unplanned outage in progress | `0` | `true` | `outage` |
| Planned outage in progress | `0` | `true` | `planned` |
| Planned outage in 45 minutes | `0` | `false` | `planned` |
| No outages in the PGE feed | `0` | `false` | `none` |
| Failed refresh | `unavailable` | — | — |

The `start` and `stop` attributes show the selected time window. The sensor updates the countdown and known start and end times locally. New incidents and schedule changes appear after the next successful poll, every 120 minutes by default. Home Assistant retries setup if the first request fails.

### Calendar

Each time window in a PGE notice gets a separate event titled *PGE Wyłączenie: Planowane* or *PGE Wyłączenie: Awaria*. If the calendar starts after the sensors, the integration writes the cached events once the calendar is ready. Failed writes are retried after 30 seconds, then after a further 2 and 10 minutes if needed.

Each location tracks its own saved event IDs. The integration leaves existing events unchanged. Deleting a calendar event manually does not reset its saved ID.

### Installation

Home Assistant 2025.6.0 or later is required. Choose one installation method.

- **Marketplace on HA 2026.11 or later** — open **Settings → Marketplace → Add from link** and enter `https://github.com/gregopl/PGE-Dystrybucja-Outages`. Open the repository and install the integration.
- **HACS through HA 2026.10** — add `https://github.com/gregopl/PGE-Dystrybucja-Outages` under **Custom repositories** as an integration. Open it in HACS and select **Download**.
- **Manual** — download the [latest release](https://github.com/gregopl/PGE-Dystrybucja-Outages/releases/latest) and copy `custom_components/pge_dystrybucja_outages` to `/config/custom_components/pge_dystrybucja_outages`.

### First setup

1. Restart Home Assistant and prepare a local calendar.
2. Go to **Settings → Devices & services → Add integration** and search for **PGE Dystrybucja**.
3. Enter the town and select a street. For an address without a named street, select **Skip** or leave the street field empty. If PGE returns no streets, the wizard skips this step.
4. Optionally enter one house number and select the local calendar entity. You can add multiple houses on the same street. When multiple entries cover the same outage and share a calendar, each entry may add its own event.

### Credits / Notes
- Unofficial integration. Uses public API used by the PGE’s websites: `https://pgedystrybucja.pl/wylaczenia/planowane-wylaczenia` and `https://pgedystrybucja.pl/wylaczenia/aktualne-przerwy-w-dostawie-energii` (API URLs: `falcon.gkpge.pl`, `power-outage.gkpge.pl`)
- Author: @gregopl. <a href="https://www.buymeacoffee.com/gregopl" target="_blank"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me A Coffee" style="height: 27px !important;width: 98px !important;" ></a>

# Advanced usage

## Card example
Adding a card on HA dashboard showing planned and active outages based on <a href="https://github.com/idaho/hassio-trash-card">custom:trash-card</a>

<img width="671" height="245" alt="image" src="https://github.com/user-attachments/assets/8f6d0c44-1b6f-4d33-857b-955f42356984" />


#### Card code example:
```yaml
event_grouping: false
drop_todayevents_from: "10:00:00"
next_days: 30
pattern:
  - icon: mdi:alert
    color: red
    type: organic
    pattern: Awaria
    pattern_exact: false
  - icon: mdi:alert-circle
    color: orange
    type: custom
    pattern: Planowane
card_style: chip
alignment_style: center
color_mode: icon
items_per_row: 1
refresh_rate: 5
with_label: true
type: custom:trash-card
entities:
  - calendar.<your-local-calendar>
filter_events: false
hide_time_range: false
only_all_day_events: false
use_summary: false
grid_options:
  columns: full
  rows: auto

```

## Event updates
Integration is by default pulling new planned outages from PGE Dystrybucja every 120 minutes.
Update interval can be modified in "PGE Dystrybucja Outages" integration entity options.

<img width="662" height="246" alt="image" src="https://github.com/user-attachments/assets/61bc6d5c-5153-43e5-a38a-6d527c2c7aac" />


Update can be forced by reloading the integration entity.

<img width="654" height="599" alt="image" src="https://github.com/user-attachments/assets/1fb97d7b-4486-40fa-8356-a75357df8c5a" />

