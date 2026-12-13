# Ride Stats — projectplan

Persoonlijke web-app die mijn fietsritten inleest uit **FIT-bestanden** (upload of gescande map) en
uitgebreide statistieken toont. De app staat los van Strava en is volledig gebaseerd op FIT-imports;
een bulkarchief (bv. de Strava-export) kan eenmalig ingelezen worden voor de historiek.
Draait lokaal op mijn eigen machine.

---

## 1. Context en beslissingen

| Onderwerp | Beslissing |
|---|---|
| Gebruiker | Eén atleet (ikzelf) |
| Activiteiten | ~1.085, fietsen: weg, gravel, indoor (o.a. Zwift) |
| Sensoren | Altijd vermogensmeter (zeker de laatste jaren). Indoor soms zónder hartslagmeter. Oudere ritten mogelijk zonder vermogen. |
| Taal van de interface | **Engels** |
| Eenheden | Metrisch (km, m, km/u, W, bpm) |
| Draait | Lokaal (`localhost`), geen hosting nodig |
| Design | Vrij te kiezen; duidelijk en gebruiksvriendelijk, licht + donker thema, ook bruikbaar op gsm |
| Focus | **Uitsluitend fietsen.** Enkel fietsactiviteiten worden ingelezen; elke feature, metric en elk scherm is ontworpen voor fietsers |

---

## 2. Technologie

| Onderdeel | Keuze |
|---|---|
| Taal / backend | **Python 3.12+**, **FastAPI**, uvicorn |
| Rekenwerk | **numpy**, **pandas** |
| FIT-bestanden | **garmin-fit-sdk** (officiële Garmin-SDK, leest én schrijft — schrijven voor tests) |
| GPX / TCX | standaardbibliotheek (`xml.etree`) |
| Opslag | **SQLite** (één bestand, bv. `data/strava.db`) |
| Frontend | Gewone **HTML + CSS + JavaScript** (ES modules), **geen build-stap** |
| Grafieken | **Apache ECharts** (lokaal meegeleverd in `static/vendor/`) |
| Kaarten | **Leaflet** + OpenStreetMap-tiles (lokaal meegeleverd) |
| Packagebeheer | **uv** (`uv run ...`) |
| Tests | **pytest** (vooral voor de berekeningen) |

**Waarom Python snel genoeg is:** alle zware berekeningen gebeuren één keer bij het importeren
en worden opgeslagen. Het dashboard leest enkel voorberekende cijfers uit SQLite. De echte
bottleneck is het inlezen van ~1.000 bestanden, en dat gebeurt maar één keer.

### Te installeren op de eigen machine
- `uv` (installeert ook Python)
- Git
- Een editor (bv. VS Code) en een browser

---

## 3. Databronnen

Geen koppeling met een online dienst: alles komt uit bestanden. (De Strava API is sinds juni 2026
betalend; de app is daarom volledig op bestanden gebouwd en heeft geen band meer met Strava.)

| Bron | Hoe | Gebruik |
|---|---|---|
| **Upload** | Rides-pagina: slepen of kiezen, meerdere tegelijk | Losse ritten, bv. de FIT-download per activiteit |
| **Gescande map** | Bestanden in `data/inbox` (instelbaar: `WATCH_DIR`), ook submappen; elke minuut + knop "Scan now" | Automatisch: bv. Zwift-map of export van de fietscomputer |
| **Bulkarchief** | Settings: pad naar zip of map met `activities.csv` (formaat van de Strava-export) | Eenmalig de volledige historiek |

Ondersteunde bestanden: `.fit`, `.gpx`, `.tcx`, telkens ook gecomprimeerd (`.gz`).

### Geen duplicaten — nooit
Elke bron gaat door dezelfde controle (`app/importer/ingest.py`), onder één slot, met unieke
indexen in de database als laatste vangnet. Een rit wordt geweigerd als er al een rit is met:
1. **hetzelfde bestand** (sha256 van de uitgepakte inhoud), of
2. **hetzelfde archief-ID** (bij het bulkarchief), of
3. **overlap in tijd**: start binnen 60 s, of minstens de helft van de kortste rit overlapt.
   Je kan geen twee ritten tegelijk rijden, dus ook twee opnames van dezelfde rit
   (fietscomputer + Zwift) worden zo herkend.

### Verwijderen
- Elke rit kan verwijderd worden (Rides-pagina). Streams en metrics gaan mee weg; van uploads wordt
  ook de bewaarde kopie van het bestand verwijderd.
- Er blijft een **grafsteen** (`deleted_rides`: hash, archief-ID, tijdsvenster). De gescande map en
  het bulkarchief brengen een verwijderde rit dus **nooit** terug.
- Wie hetzelfde bestand opnieuw **uploadt**, krijgt de rit wel terug (bewuste actie).

### Details van het inlezen
- **Enkel fietsen**: de `sport` in het FIT-bestand (of het type in `activities.csv`) beslist;
  andere sporten worden niet opgeslagen.
- Uploads: een kopie van het bestand wordt bewaard in `data/files/` (voor later herberekenen).
  Bestanden in de gescande map blijven staan; ongewijzigde bestanden worden niet opnieuw gelezen.
- Naam van een rit: de bestandsnaam (`Morning_Ride.fit` → "Morning Ride"); is die nietszeggend
  (nummer of hash), dan "Morning/Afternoon/Evening Ride".
- Bulkarchief: samenvattende cijfers uit `activities.csv`, aangevuld uit het bestand; bij uploads
  en de map komen ze volledig uit het bestand. Vermogen enkel als het bestand echt vermogensdata bevat.
- Bestanden worden parallel ingelezen (meerdere processen): ~1 s per rit van 4 u per kern.
- Kolomnamen/datums in `activities.csv` kunnen taalafhankelijk zijn: de parser is tolerant en wordt
  gecontroleerd op een echt archief.

### Voorwaarden
- Alle data blijft lokaal en enkel voor mezelf.

---

## 4. Architectuur

```
strava-stats/
├── pyproject.toml
├── .env.example
├── .gitignore
├── README.md
├── app/
│   ├── main.py              # FastAPI-app, routes, static files
│   ├── config.py            # instellingen uit .env
│   ├── db.py                # SQLite-verbinding + schema/migraties
│   ├── cycling.py           # welke sport_types fietsen zijn + indeling in categorieën
│   ├── importer/
│   │   ├── ingest.py        # gedeelde opslag + duplicaatcontrole + verwijderen
│   │   ├── export.py        # bulkarchief (zip of map): activities.csv, bikes.csv, bestanden
│   │   ├── folder.py        # gescande map
│   │   ├── files.py         # FIT / GPX / TCX → streams + samenvatting
│   │   ├── streams.py       # numpy-arrays ↔ gecomprimeerde blobs
│   │   └── __main__.py      # CLI
│   ├── metrics/
│   │   ├── power.py         # NP, IF, TSS, VI, power curve, zones
│   │   ├── heartrate.py     # hrTSS, zones, decoupling, EF
│   │   ├── load.py          # CTL / ATL / TSB
│   │   ├── estimates.py     # FTP (CP-model), max HR, LTHR
│   │   ├── matching.py      # vergelijkbare ritten
│   │   └── records.py       # records en beste prestaties
│   └── api/                 # JSON-endpoints voor de frontend
│       ├── overview.py
│       ├── periods.py
│       ├── activities.py
│       └── settings.py
├── static/
│   ├── index.html           # single-page app met hash-routing
│   ├── css/
│   ├── js/                  # pagina's + componenten (ES modules)
│   └── vendor/              # echarts, leaflet
├── data/                    # strava.db (in .gitignore)
└── tests/
```

### Datamodel (SQLite, op hoofdlijnen)
- `athlete` — profiel, gewicht
- `athlete_settings` — **met geschiedenis**: `effective_from`, `ftp`, `max_hr`, `lthr`, `rest_hr`, `weight`
  → elke rit wordt berekend met de waarden die op die datum golden
- `gear` — fietsen (uit `bikes.csv`; id = naam)
- `activities` — samenvattende velden (uit het bestand; bij het archief uit de CSV, aangevuld uit het bestand) + `category` (road / gravel / indoor / mtb / other)
  + bronbestand en importstatus
- `activity_detail` — beschrijving, toestel, laps (uit het FIT-bestand)
- `streams` — per activiteit de streams als gecomprimeerde blob (numpy-arrays, zlib)
- `import_runs` — historiek en voortgang van archief-imports
- `deleted_rides` — grafstenen van verwijderde ritten
- `scanned_files` — bestanden gezien in de gescande map (pad, grootte, wijzigingsdatum, resultaat)
- `activity_metrics` — voorberekend: NP, IF, TSS (+ bron: power/hr), VI, EF, decoupling,
  kJ, W/kg, tijd per zone (vermogen + hartslag), max HR (gefilterd)
- `power_curve` — per activiteit beste gemiddelde vermogen per duur
- `hr_curve` — idem voor hartslag (voor schattingen)
- `daily_load` — per dag TSS, CTL, ATL, TSB
- `goals` — doelen per jaar/maand
- `estimates` — historiek van FTP-, CP-, W'-, max HR- en LTHR-schattingen

**Indeling in categorieën** (`app/cycling.py`): indoor → expliciet type (gravel/MTB) → instelling van de
fiets (`auto`, vast `road`/`gravel`/`mtb`/`other`, `gravel_by_dirt` = gravel vanaf 8 % onverhard of met
gravelprofiel/offroad-tag, `skip` = niet importeren) → FIT-profiel → road. Basis per type:
- `VirtualRide`, of FIT `sub_sport` = `indoor_cycling` / `virtual_activity` → **indoor**
- `GravelRide` → **gravel**
- `Ride` → **road**
- `MountainBikeRide` → **mtb**
- `EBikeRide` en overige fietstypes → **other**
- Niet-fietsactiviteiten (lopen, wandelen, zwemmen, …) worden **niet ingelezen en niet opgeslagen**.
- Fietstypes (`sport_type`): `Ride`, `VirtualRide`, `GravelRide`, `MountainBikeRide`, `EBikeRide`,
  `EMountainBikeRide`, `Velomobile`, `Handcycle` (centraal gedefinieerd in `app/cycling.py`).

**Herberekening:** als FTP of zones wijzigen, worden de betrokken metrics en `daily_load`
opnieuw berekend uit de opgeslagen streams.

---

## 5. Berekeningen

| Metric | Definitie |
|---|---|
| **NP** (Normalized Power) | 4de-machtswortel van het gemiddelde van (30 s voortschrijdend gemiddelde vermogen)⁴ |
| **IF** (Intensity Factor) | NP / FTP |
| **TSS** | (duur_s × NP × IF) / (FTP × 3600) × 100 |
| **hrTSS** (als er geen vermogen is) | Op basis van tijd in hartslagzones t.o.v. LTHR |
| **VI** (Variability Index) | NP / gemiddeld vermogen |
| **EF** (Efficiency Factor) | NP / gemiddelde hartslag |
| **Decoupling** (Pw:HR) | Verschil in vermogen/hartslag-verhouding tussen eerste en tweede helft (%) |
| **W/kg** | Vermogen / gewicht op die datum |
| **CTL** (Fitness) | Exponentieel gewogen gemiddelde van dagelijkse TSS, 42 dagen |
| **ATL** (Fatigue) | Idem, 7 dagen |
| **TSB** (Form) | CTL − ATL (van de vorige dag) |
| **Vermogenszones** | Coggan, 7 zones op basis van FTP |
| **Hartslagzones** | Friel (op basis van LTHR) of % van max HR — instelbaar |
| **Power curve** | Beste gemiddelde vermogen per duur: 1, 2, 5, 10, 15, 20, 30 s; 1, 2, 3, 5, 8, 10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 300 min |

Volgorde van voorrang voor TSS: vermogen → hartslag → geschat op basis van duur (gemarkeerd als "estimated").

**Controle op echte data:** onze NP wijkt mediaan 0,7 W af van de NP die Garmin in de FIT-bestanden
schrijft (Coggan-formule). Strava's "Weighted Average Power" ligt gemiddeld ~10 W lager: dat is een
eigen variant, geen fout.

**Hartslag opkuisen** (vóór max HR, zones, curves): 0 bpm = geen meting (Zwift zonder band);
waarden > 225 weg; sprong van > 12 bpm in 1 s = band-artefact, genegeerd tot de hartslag terug
binnen 8 bpm van het niveau vóór de sprong zit. Geleidelijke artefacten (zonder vermogen ter controle)
blijven mogelijk → de max HR-schatting (fase 7) moet bevestiging over meerdere ritten vragen.

Pauzes: de berekeningen gebruiken de `moving`-stream waar dat van belang is; NP en de power
curve werken op de tijdreeks met nullen voor stilstand (zoals gangbaar).

---

## 6. Features (v1)

### 6.1 Overview (dashboard)
- Totalen over alle ritten: afstand, tijd, hoogtemeters, aantal ritten, kJ, opgesplitst naar
  **road / gravel / indoor / other**
- **Fitness & Freshness**: grafiek met CTL, ATL en TSB door de tijd (instelbare periode),
  met de TSS van elke rit als staafjes
- **Training log**: kalender, één bolletje per dag, grootte = TSS, kleur = categorie
- Wekelijkse belasting van de laatste 12 weken + trend
- **Power curve** over alles / dit jaar / laatste 90 dagen / eigen periode, ook in W/kg
- **Huidige schattingen**: eFTP, CP, W', max HR, LTHR (zie 6.5)
- **Records**: langste rit, meeste hoogtemeters, hoogste NP, beste 5 s / 1 min / 5 min / 20 min / 60 min, …
- **Persoonlijke heatmap** van alle buitenritten
- Kilometers per fiets

### 6.2 Year & Month
- Kiezer voor jaar en maand
- Totalen en gemiddelden + **vergelijking met dezelfde periode vorig jaar** (↑/↓ en %)
- **Cumulatieve grafiek** van afstand (of tijd / hoogtemeters / TSS): huidig jaar tegenover vorige jaren
- Verdeling per categorie (road / gravel / indoor)
- Tijd per vermogens- en hartslagzone over de hele periode
- Power curve van de periode tegenover de beste ooit
- Lijst van ritten in de periode, sorteerbaar en filterbaar
- **Goals** per jaar of maand (km, uren, hoogtemeters) met voortgangsbalk en "on track"-indicatie

### 6.3 Rides (lijst)
- Alle ritten in een tabel: datum, naam, categorie, afstand, tijd, hoogtemeters, NP, TSS, gem. HR
- Zoeken op naam, filteren op categorie / periode / fiets, sorteren op elke kolom
- Bovenaan: FIT-bestanden uploaden (slepen of kiezen); per rit een knop om te verwijderen

### 6.4 Activity detail
- **Kaart** van de route + **hoogteprofiel**, gekoppeld: hover op de grafiek toont de positie op de kaart
- **Interactieve grafieken**: vermogen, hartslag, cadans, snelheid, hoogte, temperatuur;
  zoomen en **een stuk selecteren → statistieken van alleen dat stuk**
- **Kerncijfers**: duur, afstand, hoogtemeters, gem./max vermogen, NP, IF, TSS, VI, EF,
  decoupling, kJ, W/kg, gem./max HR, gem. cadans
- **Tijd in zones** (vermogen en hartslag), als staafdiagram
- **Power curve** van deze rit, naast de beste ooit en de beste van de laatste 90 dagen
- **Best efforts** van deze rit (5 s, 1 min, 5 min, 20 min, …), met een badge bij een (periode)record
- **Laps** (uit het FIT-bestand) en **splits** per km (berekend)
- **Klimmen**: automatisch gedetecteerde beklimmingen met tijd, VAM en vermogen,
  en vergelijking met eerdere passages over dezelfde klim 
- **Matched rides** (vergelijkbare ritten): dezelfde route eerder gereden, met de evolutie van tijd,
  gem. snelheid, NP en hartslag
  - Matching: start en einde binnen ~200 m, afstand binnen ~5%, en vorm van de route vergelijkbaar
    (afstand tussen vereenvoudigde polylines)
- Indoorritten: geen kaart, wel de volledige vermogensanalyse

### 6.5 Schattingen: FTP en hartslag
**FTP / CP**
- **Critical Power-model** (2 parameters): uit de beste inspanningen tussen ~3 en 20 min
  (bv. 3, 5, 8, 10, 12, 15, 20 min) lineaire regressie van arbeid tegenover tijd
  (W = CP · t + W') → **CP (≈ FTP)** en **W'**
- Ter controle: **95% van de beste 20 min**
- Venster: de 90 dagen vóór elke datum → **historiek van eFTP** als grafiek
- Bij elke schatting: op welke ritten/inspanningen ze gebaseerd is (met links) en een
  **betrouwbaarheidsindicatie** (bv. geen echte maximale inspanning in het venster)
- Als de schatting merkbaar afwijkt van de ingestelde FTP: voorstel om bij te werken
  → met één klik opslaan (met datum) en metrics herberekenen

**Hartslag**
- **Max HR**: hoogste waarde die minstens enkele seconden wordt aangehouden
  (uitschieters door storing van de borstband filteren: bv. mediaan over 5 s, onrealistische sprongen negeren)
- **LTHR**: gemiddelde hartslag tijdens zware inspanningen van 20–60 min rond FTP
  (bv. ~95% van de gem. HR van de beste 20 min-inspanning, gecontroleerd met de HR bij vermogen ≈ FTP)
- Rusthartslag zit niet in de export → handmatig in te vullen (optioneel)
- Hartslagzones afgeleid van LTHR (Friel) of max HR, naar keuze

### 6.6 Settings
- FTP, max HR, LTHR, rusthartslag, gewicht — **met datum vanaf wanneer ze gelden** (historiek)
- Keuze van het hartslagzonemodel
- **Gescande map**: pad, "Scan now", recent geziene bestanden met resultaat
- **Bulkarchief**: pad naar zip of map, knop "Import", voortgang en resultaat
- Knop "Recalculate all metrics"

---

## 7. Design

- Strakke, rustige interface; **licht en donker thema** (volgt het systeem, handmatig te wisselen)
- Vaste navigatie bovenaan: **Overview · Year & Month · Rides · Settings**
- Elke pagina: grote kerncijfers bovenaan, details en grafieken daaronder
- Uitleg bij elke vakterm (TSS, IF, NP, CTL, …) via een tooltip
- Kleur per categorie consequent overal: road / gravel / indoor / other
- Kleuren voor zones consequent (Z1 → Z7)
- Responsive: bruikbaar op gsm
- Lege of ontbrekende data duidelijk tonen (bv. "No heart rate data for this ride")
- Laadtoestanden en importvoortgang zichtbaar

---

## 8. Fases

1. **Basis**: projectstructuur, config, SQLite-schema ✅
2. **Inlezen** ✅: FIT-upload, gescande map en bulkarchief → ritten en streams; enkel fietsen;
   nooit duplicaten; verwijderen met grafsteen; Rides-lijst (zoeken, sorteren, verwijderen)
3. **Berekeningen** ✅: NP/IF/TSS/zones/power curve per rit, `daily_load` (CTL/ATL/TSB), records,
   met **unit tests** op synthetische data; eenvoudige trainingsinstellingen (FTP, LTHR, max HR, gewicht
   met datum) zodat TSS meteen kan; categorie per fiets (gravel via dirt distance)
4. **Activity detail**-pagina ✅: kaart, gekoppelde grafieken (slepen = selecteren → statistieken van
   dat stuk + markering op de kaart), zones, power curve tegenover beste ooit/90 dagen, best efforts
   met badges, laps en km-splits (klikbaar). Klimmen en matched rides volgen in fase 8.
5. **Overview**-pagina ✅: vandaag (fitness/fatigue/form/ramp), fitness & freshness met periodekeuze,
   wekelijkse belasting, training log (kalender), power curve (periode, W of W/kg, klik → rit),
   totalen per categorie, records, km per fiets. Schattingen volgen in fase 7, heatmap in fase 8.
6. **Year & Month**-pagina + goals ✅: jaar/maand kiezen, totalen met vergelijking (lopende periode:
   dezelfde dagen vorig jaar), cumulatieve grafiek (afstand/tijd/klimmen/TSS) tegenover vorige jaren,
   verdeling per type, power curve, tijd in zones, rittenlijst; doelen per jaar/maand met voortgang,
   "on track" en benodigde km/week. Rides-lijst kreeg filters op type, fiets en periode.
7. **Schattingen** ✅ (FTP/CP/W', max HR, LTHR) + settings met historiek + herberekening: wekelijkse
   historiek (venster 90 dagen, max HR 2 jaar), betrouwbaarheid met uitleg, basis met links naar de ritten,
   voorstel om met één klik bij te werken, en "Fill in past values from estimates" voor de periode vóór
   je eerste eigen waarde. Max HR = tweede hoogste ritmaximum (één uitschieter telt niet).
8. **Matched rides**, klimdetectie, heatmap ✅: klimmen ≥ 300 m, ≥ 20 m stijging, ≥ 3 % gemiddeld
   (raster van 10 m, afgevlakte hoogte, einde bij 10 m daling of 800 m vlak), met rangschikking over alle
   passages (begin en top binnen 150 m, lengte ±15 %); zelfde route = start/einde binnen 200 m, afstand ±5 %,
   gemiddeld < 150 m tussen de routes (ook Zwift-routes, binnen de virtuele wereld); heatmap van alle
   buitenritten (vereenvoudigde route per 100 m, opent op de thuisregio).
9. **Afwerking** ✅: design, thema's, responsive (menu op eigen regel, selecteren via knop op touchscreens),
   lege toestanden, favicon, README met installatie-instructies

---

## 9. Buiten scope

- Koppeling met online diensten (Strava, Garmin Connect, …); alles gaat via bestanden
- Segmenten en leaderboards → vervangen door eigen klimdetectie
- Route builder, offline kaarten

## 10. Mogelijke uitbreidingen later

- Trainingsplanning / doel-CTL
- Export van rapporten (PDF/CSV)
