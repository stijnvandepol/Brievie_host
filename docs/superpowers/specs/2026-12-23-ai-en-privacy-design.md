# Eén pagina "AI en privacy": ontwerp

Datum: 23 december 2026. Gebaseerd op `main` na 0.10.1. Status: akkoord van de eigenaar op
24 december 2026. Plan voor deel A: `docs/superpowers/plans/2026-12-24-ai-en-privacy-deel-a.md`.

## 1. Bedoeling

De eigenaar wil het AI-gebruik helemaal kunnen instellen: wat de AI doet, wat er gedeeld wordt en
wat Brievie doet om de privacy te bewaken. Nu staan die keuzes op vier plekken en ontbreken er
een paar: taken los uitzetten, pauzeren, eigen woorden verbergen, een persoon, afzender of
onderwerp overslaan, eerst goedkeuren, en per brief zien wat er verstuurd is.

**Geslaagd als** een beheerder op één pagina deze vier vragen kan beantwoorden zonder uitleg:
wat doet de AI, wat gaat er mee, welke brieven niet, en wat is er verstuurd?

**Mislukt als** het een doolhof van schakelaars wordt. De Europese toezichthouders noemen dat
misleidend ontwerp (EDPB 03/2022). Daarom: een veilige stand bovenaan, details eronder.

**Doen we niet**
- Automatisch uitwijken naar een tweede dienst: dan gaat post naar een partij die niemand koos.
- De instructie aan de AI laten wijzigen: dat breekt de controle op het antwoord. Lezen mag wel.
- Eigen patronen (regex): foutgevoelig, en traag te maken.
- Gevoelige brieven naar lokale AI en de rest naar internet: pas na een meting van lokale modellen.
- Per soort gegeven "brief tegenhouden": bijna elke brief heeft een adres, dus dan gaat er niets.

## 2. Wat altijd vast blijft

1. Een BSN dat Brievie herkent, gaat nooit mee.
2. Een privébrief gaat nooit naar een dienst op internet, ook niet na goedkeuren.
3. Vindt de laatste controle nog iets, dan gaat de brief niet weg.
4. **Meer per brief delen** vraagt akkoord op de hele uitleg. **Meer brieven laten gaan** vraagt een
   korte bevestiging die zegt welke. Minder delen kan altijd direct.
5. Eén bouwer maakt het verzoek én het voorbeeld (`outgoing.prepare`).
6. Een nieuwe AI-functie in een latere versie staat uit tot een beheerder hem aanzet.

De pagina toont deze lijst onderaan, met een slotje.

## 3. De pagina

Volgorde van boven naar beneden. Elk blok is een rij met een samenvatting; openklappen toont de keuzes.

**Bovenaan: de stand.** Eén zin: "Gemaskeerd, naar Mistral (Frankrijk). 2 soorten brieven gaan niet
mee." Daaronder de knop **Pauze** en de keuze: Uit, Streng, Gemaskeerd, Volledig. Wijkt een detail
af, dan staat er "Gemaskeerd, aangepast" met wat er anders is. "Aangepast" is afgeleid en wordt niet
opgeslagen. Dienst, model en sleutel staan in een eigen rij, "Waar".

**1. Wat doet de AI?** Aan of uit: samenvatting, taken en termijnen, betaalgegevens, labels
voorstellen, personen herkennen. Afzender, soort en datum horen bij het lezen en staan vast. Bij elke
taak staat of uitzetten ook minder verstuurt. Dat geldt alleen voor labels en personen. De twee
autopilotschakelaars verhuizen naar dit blok.

**2. Wat gaat mee?** De stand, met adressen, contactgegevens en nummers, en **eigen woorden**. Ernaast
"Wat ziet de AI?" met de voorbeeldbrief.

**3. Welke brieven niet?** Eén lijst met alles: privé (vast), brieven en labels die er al op staan,
en nieuw personen, afzenders, onderwerpen en de scanmap. Per regel: **Naar AI**, **Eerst vragen** of
**Nooit**. Bovenaan: "Bij elke brief eerst vragen".

**4. Wat is er verstuurd?** Het verzendlog, met bewaartijd en export. Leden zien per brief wat er is
verstuurd.

Een lid ziet dezelfde pagina zonder knoppen, met wat nu geldt. Welke personen, afzenders en eigen
woorden erop staan, ziet alleen een beheerder: een naam op "Nooit" zou anders verraden dat er
gevoelige post is. Een lid leest alleen dat er uitzonderingen zijn.

## 4. Eerst vragen, zonder wachtstand

Een brief die eerst gevraagd moet worden, blijft niet liggen. Hij wordt meteen gelezen **zonder AI**,
zoals nu met AI uit, en staat gewoon klaar om te controleren. Op de brief staat waarom: "Niet naar de
AI: onderwerp gezondheid", met de knop **Laat de AI deze brief lezen**.

1. De knop toont wat er weg zou gaan, met de dienst en het model.
2. Na "Verstuur" legt Brievie de goedkeuring vast in de geschiedenis van de brief: wie en wanneer.
   Ze geldt één keer en verloopt na een uur.
3. Vlak voor elke poging vergelijkt Brievie een vingerafdruk van alles wat het verzoek bepaalt: de
   tekst van de brief, dienst, model, stand, taken, eigen woorden, personen- en labellijst en
   instructie. Is er iets gewijzigd, dan gaat er niets weg en vraagt de brief het opnieuw, zonder te
   zeggen wat er veranderde. Afzenders uit privébrieven die het lid niet mag kennen, tellen niet mee in
   de vingerafdruk; die verbergen alleen méér dan het voorbeeld liet zien.
4. De brief blijft al die tijd `needs_review` en kan gewoon bevestigd worden. Gebeurt dat eerder dan
   het antwoord, dan wint de mens en vervalt het antwoord. Lukt het lezen niet, dan blijft de brief zoals
   hij was, met de melding "De AI kon de brief niet lezen".
5. De AI-voorstellen vervangen de open voorstellen. De autopilot doet met zo'n brief niets: niet
   indelen en niet bevestigen.

Goedkeuren kan zolang de brief niet bevestigd is, door wie hem ook opnieuw mag laten lezen (dus niet
door iemand die alleen meekijkt), alleen in de webinterface. Bij "Nooit", bij een privébrief en tijdens
een pauze is er geen knop. Brieven die tijdens een pauze binnenkwamen, krijgen na de pauze dezelfde
knop; ze gaan niet vanzelf alsnog weg. Er is geen nieuwe briefstatus en de iPhone-app verandert niet.

## 5. Gedrag per keuze

| Keuze | Gevolg |
|---|---|
| Samenvatting uit | De AI maakt geen samenvatting |
| Taken en termijnen uit | Geen taken van de AI. "Zelf bevestigen" gaat ook uit en kan niet aan |
| Betaalgegevens uit | Geen betaalblok met bedrag, IBAN en kenmerk. Een samenvatting of taak kan een bedrag nog noemen, en dat staat erbij. "Zelf bevestigen" gaat ook uit |
| Labels uit | Geen labelnamen mee. Je regels blijven labels geven |
| Personen uit | Geen personenlijst mee. Brievie herkent bekende namen zelf. "Zelf bevestigen" gaat ook uit, omdat niemand dan een onbekende naam opmerkt |
| Pauze | Er gaat niets weg. Nieuwe brieven worden zonder AI gelezen. Dienst, sleutel, akkoord en keuzes blijven |

De taken gelden ook voor AI op het eigen netwerk. Een andere stand kiezen zet labels op de standaard
van die stand: bij **Streng** uit, anders aan. Daarna kun je ze los wijzigen. Bij **Volledig** gaan voortaan alleen de personen mee die Brievie in de brief
herkent, niet meer alle personen: minder delen, bijna geen verlies.

**Eigen woorden.** Hooguit 100, elk 3 tot 100 tekens, zonder patronen. Hoofdletters, accenten en
spaties in cijfers maken niet uit; alleen hele woorden tellen. Ze worden `[GEHEIM_1]` bij Streng,
Gemaskeerd én Volledig, en komen in het antwoord terug als het echte woord. Een testveld laat zien wat er
verandert in een tekst die je plakt; die tekst wordt nergens bewaard. Alleen beheerders zien de lijst.
Wie een brief leest, kan in "Wat ziet de AI?" wel zien welk woord in die brief verborgen is. Een persoon
of label waarvan de naam zo'n woord bevat, gaat niet mee in de lijst.

**Onderwerpen.** Gezondheid, schulden, en politie en justitie. Brievie herkent ze op de server met
woordenlijsten. De pagina zegt: "Brievie mist soms een brief". Je kunt de woorden lezen.

**Personen en afzenders.** Een persoon telt als Brievie zijn naam ergens in de brief herkent. Een
afzender telt als zijn naam bovenaan de brief staat. Een persoon die je zelf met de hand aan een brief
koppelt, telt vanaf dan ook.

**Standaard.** Bestaande werkruimtes veranderen niet. Een nieuwe werkruimte begint met Gemaskeerd en
gezondheid op "Eerst vragen". Schulden en justitie staan op "Naar AI", omdat daar juist termijnen in
staan; de pagina stelt voor om ze te wijzigen.

## 6. Controle

- **Per brief:** "Verstuurd op 23 december 14:02 naar Mistral, Gemaskeerd. 6 gegevens waren een code."
  Ook elke mislukte poging. Zichtbaar voor wie de brief mag zien.
- **Log:** bewaren 30, 90, 180 (standaard) of 365 dagen. Korter wist oudere regels bij de eerstvolgende
  nacht. Export als CSV, zonder namen of tekst. Elke regel zegt ook wat er leesbaar meeging.
- **Het log verraadt niets.** Een beheerder mag niet elke brief lezen. Bij persoon, afzender, onderwerp,
  scanmap en "eerst vragen" staat er daarom alleen "Niet verstuurd: keuze van de werkruimte". Eigen
  woorden worden er niet geteld. Anders kon een beheerder met één woord zoeken in brieven die hij niet
  mag zien. De echte reden staat alleen op de brief zelf.
- **Bericht aan leden** als AI aangaat, van dienst wisselt of meer gaat delen.

## 7. Techniek

**Gegevens** (alles additief, met databasestandaarden, RLS verplicht op nieuwe tabellen)
- `AISettings`: `paused` (uit), `tasks` (lijst van aangezette codes: `summary`, `actions`, `payment`,
  `persons`), `ask_every_letter` (uit), `log_retention_days` (180), `source_scan_folder` (`allow`).
  Labels blijft `privacy_label_names`; de migratie zet dat alleen uit bij een dienst op internet op
  Streng, waar labelnamen nu al niet meegaan.
- `AIMaskWord`: werkruimte en het woord, verzegeld met de werkruimtesleutel. Nooit in log, audit of
  foutmelding; de audit telt alleen het aantal.
- `AIExclusion`: soort (`person`, `sender`, `subject`), doel, en `ask` of `never`. Geen rij is "Naar AI".
- `Document`: `ai_kept_reason` (code, alleen voor wie de brief ziet), `ai_release_digest`,
  `ai_released_by`, `ai_released_at` en `ai_release_state` (leeg, bezig, mislukt).
- `AIRequestLog`: `shared` (codes) en één nieuwe uitkomst, `excluded_choice`. Een privébrief blijft
  altijd `excluded_private`.

**Code**
- `exclusions.exclusion` blijft de enige plek die beslist. Volgorde: privé, brief, label, regels vooraf,
  dan `never` van persoon, afzender, onderwerp en bron, dan `ask`. Een goedkeuring heft alleen `ask` op.
  De functie geeft de echte reden en de reden voor het log apart terug.
- Goedkeuren is een eigen taak naast `process`, die `needs_review` accepteert en de status niet wijzigt.
  Ze slaat alleen op onder de rijvergrendeling, als de brief nog onbevestigd en zichtbaar is.
- `apps.pipeline.subjects` (nieuw, puur): woordenlijsten met een versie, lineaire tijd.
- De instructie en het JSON-schema worden opgebouwd uit de aangezette taken. `ExtractionPayload` geeft
  weggelaten velden een lege waarde. Het antwoord onthoudt welke taken gevraagd zijn; de autopilot
  oordeelt daarop, niet op de instelling van een moment later.
- Masker en laatste controle zoeken eigen woorden elk met eigen code, zoals bij namen. `MaskPolicy`
  krijgt een eigen vlag, want Volledig en het eigen netwerk delen nu hetzelfde beleid.
- Pauze wordt gecontroleerd vóór `provider_for`, zodat een brief niet mislukt op een oude sleutel, en ook
  in het voorbeeld en bij goedkeuren. `settings_service` blijft de enige schrijver, met een
  auditregel per wijziging. `decide_confirmation` blijft puur; de poort zit ervoor.
- `shared_items` krijgt `persons`. Een eigen woord weghalen is een gebeurtenis en vraagt apart akkoord.
  Elk deel dat meer laat meegaan krijgt zijn eigen uitlegversie, zodat de uitleg nooit iets belooft dat
  nog niet gebouwd is. Een ouder akkoord blijft gelden voor wat het zei.
- De wisfunctie van het log (nu vast 180 dagen) leest de bewaartijd en weigert minder dan 30 dagen. Een
  wijziging van de bewaartijd komt in het logboek.

**API** (nieuw, alleen websessie): `getAiChoices`, `updateAiChoices`, `pauseAi`, `listAiMaskWords`,
`addAiMaskWord`, `removeAiMaskWord`, `testAiMaskWords`, `listAiExclusions`, `setAiExclusion`,
`previewDocumentRelease`, `releaseDocumentToAi`, `listDocumentAiRequests`, `exportAiRequestLog`. Lezen van de keuzes mag elk lid,
behalve eigen woorden en uitzonderingen; wijzigen alleen een beheerder. Antwoorden met tekst of woorden: `no-store`.

## 8. Bouwen in vijf delen

Elk deel is los uit te brengen.

| Deel | Wat | Omvang |
|---|---|---|
| A | De pagina, taken aan of uit, pauze, minder personen bij Volledig, "verstuurd op" per brief | groot |
| B | "Nooit" voor personen, afzenders, onderwerpen en scanmap | middel |
| C | "Eerst vragen" en goedkeuren, ook na een pauze | middel |
| D | Eigen woorden met testveld | middel |
| E | Bewaartijd en export van het log, bericht aan leden | klein |

Tot deel C klaar is, heeft de pagina alleen "Naar AI" en "Nooit".

**Risico's**
- *Woordenlijsten missen een brief.* Daarom de eerlijke zin op de pagina, en "Bij elke brief eerst
  vragen" voor wie zekerheid wil.
- *Een kort eigen woord verbergt te veel* ("Jan" in "januari" niet, "bank" wel). Daarom hele woorden en
  het testveld.
- *Minder taken geeft een ander antwoord.* Elke combinatie krijgt een test op schema en instructie.
- *Goedkeuren wordt automatisme.* De knop staat pas onder het voorbeeld, nooit in een lijst.

**Klaar als** voor elke keuze een test op het echte uitgaande verzoek bestaat, het voorbeeld gelijk is
aan wat weggaat, en de pagina werkt op telefoonbreedte, met toetsenbord, en zonder axe-fouten in het
Nederlands en Engels.

## 9. Door mij gekozen, door de eigenaar te corrigeren

1. Een brief die eerst gevraagd moet worden, wordt meteen zonder AI gelezen en wacht dus niet.
2. Wie een brief opnieuw mag laten lezen, mag hem ook goedkeuren; niet alleen een beheerder.
3. Nieuwe werkruimtes vragen het eerst bij gezondheid. Bestaande veranderen niet.
4. Leden zien dát er uitzonderingen zijn, niet welke. In het log staat de reden ook voor een beheerder niet.
5. Na goedkeuren doet de autopilot niets met de brief.
6. Een brief die al bevestigd is, ook op de iPhone, kan niet alsnog naar de AI.
7. Afzender, soort en datum zijn niet uit te zetten.
8. Eigen woorden gelden ook bij Volledig, maar niet voor AI op het eigen netwerk.

## 10. Getoetst

Een onafhankelijke bouwer las dit ontwerp tegen de code (23 december). Aangepast naar aanleiding daarvan:
de overgang bij goedkeuren, wat de vingerafdruk dekt, wie mag goedkeuren, personen uit en de autopilot,
pauze vóór de dienst, labels bij Streng, en vooral dat het log geen reden meer noemt. Nog niet bewezen: hoe
goed de woordenlijsten onderwerpen herkennen. Dat wordt in deel B gemeten op verzonnen brieven.
