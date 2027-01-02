# Wijzigingslog

Alle veranderingen in Brievie (de server) die je als beheerder merkt. De vorm volgt
[Keep a Changelog](https://keepachangelog.com/nl/1.1.0/); de versienummers volgen
[Semantic Versioning](https://semver.org/lang/nl/). Elke versie heeft een tag `vX.Y.Z`.
Lees bij elke versie eerst **Voor je bijwerkt**, als die er staat.

## [Onuitgebracht]

Eén pagina "AI en privacy": kies wat de AI doet, wat er meegaat, welke brieven thuisblijven en zet
de AI op pauze.

**Voor je bijwerkt**

- Meestal hoef je niets te doen. Na het bijwerken gaat er niets extra naar een AI-dienst en je akkoord
  blijft gelden. Wil je iets aanzetten waardoor er meer meegaat, zoals de namen van labels bij
  Streng? Dan leest een beheerder eerst de nieuwe uitleg en geeft akkoord.
- Heb je Brievie open in een browser tijdens het bijwerken? Ververs daarna de pagina. Anders lukt
  opslaan op de pagina AI en privacy niet.
- Bij Gemaskeerd blijft een label nu thuis als er een adres, nummer of contactgegeven in staat dat
  in die brief een code is, zoals "Klant 88412907". De AI stelt dat label dan niet voor. Dit is
  minder dan in 0.10.1. Je regels blijven werken.
- Gebruik je AI op je eigen netwerk en staat "Namen van labels meesturen" uit? Tot nu toe gold dat
  daar niet. Nu wel: de AI stelt dan geen labels meer voor. Wil je dat wel, zet dan "Labels
  voorstellen" aan.
- Ga je later terug naar een oudere versie of zet je een back-up terug? Dan krijg je ook de lijst
  "Nooit naar AI" van die back-up terug. Keuzes van daarna zijn weg, en die brieven gaan dan weer naar
  de AI. Een versie van vóór deze lijst kent haar niet: dan blijft er niets door thuis. Controleer de
  lijst na het terugzetten.

### Toegevoegd

- **Kies wat de AI doet.** Een beheerder zet los aan of uit: samenvatting, taken en termijnen,
  betaalgegevens, labels voorstellen en personen herkennen. Dit geldt ook voor AI op je eigen
  netwerk. Alleen met labels of personen uit gaat er ook minder mee. API: `getAiChoices` en
  `updateAiChoices`.
- **Pauze.** Een beheerder stopt de AI met één knop. Er gaat dan niets naar de AI, en Brievie leest
  nieuwe brieven zonder AI en verwerkt ze niet automatisch. Je dienst, sleutel, akkoord en keuzes
  blijven bewaard. Een brief die tijdens de pauze is gelezen, kan de AI later niet meer lezen. Een brief die al onderweg is, houdt de pauze niet tegen. API: `pauseAi`.
- **Per brief zien wat er verstuurd is.** Wie een brief mag lezen, ziet op de pagina van die brief
  wanneer hij naar de AI ging, naar welke dienst en hoeveel gegevens een code waren. Bij Streng
  staat er geen aantal: dat zou iets kunnen verraden over een brief die je niet mag zien. API:
  `listDocumentAiRequests`.
- **Labels bij Streng.** Een beheerder kan de namen van labels nu ook bij Streng laten meegaan, na
  akkoord. Standaard blijven ze thuis. Een label met een woord uit de naam van een persoon in je
  werkruimte, of met een straat uit de brief, gaat ook dan niet mee.
- **Nooit naar AI, per persoon, afzender, onderwerp of scanmap.** Een beheerder kiest welke brieven
  geen enkele AI leest, ook niet een AI op je eigen netwerk. Onderwerpen zijn gezondheid, schulden, en
  politie of justitie. De lijst begint leeg: na het bijwerken verandert er niets tot je iets kiest. Een
  keuze geldt voor nieuwe brieven. Wat al verstuurd is, haal je niet terug. Alleen beheerders zien wie
  en wat er op de lijst staat. Op de brief zelf staat welk soort keuze hem thuishield. API:
  `listAiExclusions` en `setAiExclusion`.
  - Brievie zoekt naar woorden en mist soms een brief. In een proef met 72 verzonnen brieven vond het
    15 van de 16 over gezondheid, 15 van de 16 over schulden en 12 van de 16 over politie of justitie.
    Van 24 andere brieven, waarvan 16 expres lastig, bleven er 6 ten onrechte thuis. Dit werkt alleen
    bij Nederlandse brieven.
  - Hebben meer mensen in je werkruimte dezelfde achternaam? Dan telt die alleen met een voorletter of
    voornaam erbij. Een brief aan "Familie de Vries" gaat dan dus wel naar de AI. Dat gebeurt ook als er
    later iemand met dezelfde achternaam bij komt.
  - Geef je een persoon een andere naam of haal je naamvarianten weg? Dan gaan brieven met alleen de
    oude naam weer naar de AI. Laat de oude naam als naamvariant staan.
  - Verandert er een naam waardoor een persoon op de lijst anders wordt herkend? Dan zien beheerders dat
    in het logboek, zonder de naam.

### Gewijzigd

- **De pagina AI heet nu AI en privacy.** Bovenaan staat in één zin wat er nu naar welke AI gaat.
  Daaronder staat wat de AI doet, wat er meegaat, welke brieven niet en wat er verstuurd is. Een
  schakelaar slaat meteen op. "Namen van labels meesturen" heet nu "Labels voorstellen".
- **Volledig stuurt minder namen mee.** Alleen de personen die Brievie in de brief herkent, en hun
  naamgenoten, staan nog op de lijst voor de AI. Eerst waren dat alle personen.
- **Brieven zelf bevestigen heeft drie taken nodig:** taken en termijnen, betaalgegevens en personen
  herkennen. Zet je er een uit, dan gaat zelf bevestigen ook uit. Het gaat niet vanzelf weer aan.
- **Een akkoord geldt precies voor wat je las.** Verandert iemand anders intussen de dienst of een
  keuze, dan vraagt Brievie het opnieuw. API: `updateAiPrivacy`, `updateAiChoices` en
  `updateAiSettings` weigeren een akkoord dat nodig is zonder `consent_fingerprint`, uit
  `previewAiPrivacyChange` of `previewAiSettings`.
- **Nog een controle vlak voor het versturen.** Verandert er iets terwijl Brievie een brief
  klaarmaakt, zoals een pauze, "Niet naar AI" of een strengere keuze? Dan geldt dat ook voor die
  brief.
- **Brieven zelf bevestigen** gebeurt niet meer als de AI niet zegt voor wie de brief is, of niet
  zegt of hij voor een onbekende persoon is. De brief wacht dan op jou.
- **Sneller bij Streng.** Met veel afzenders en labels duurde het klaarmaken van een brief soms
  langer dan een minuut. Nu is dat meestal minder dan een seconde.
- **`configure_ai`** zegt het als de AI op pauze staat.
- **Verzendlogboek AI** zegt nu ook welke soorten gegevens leesbaar mee konden gaan.
- **Verzendlogboek AI** zegt het nu ook als een brief niet verstuurd is omdat het adres van je AI niet
  op je eigen netwerk ligt. In 0.10.4 staat daar "Geen bruikbaar antwoord. De tekst kan wel verstuurd
  zijn.". Regels die er al staan, veranderen niet.

### Opgelost

- **Meer pogingen bij het instellen van de AI.** Zocht je het juiste adres van je eigen AI? Dan moest
  je na ongeveer tien keer opslaan een paar minuten wachten. Je kunt nu dertig keer opslaan in tien
  minuten.
- **De melding "De back-upmap is niet klaar" verdwijnt na `backup_init`.** Zette je een nieuwe schijf
  klaar? Dan bleef die melding staan tot de eerste back-up gelukt was. De fout van een nacht waarin de
  map niet klaar was, verdwijnt nu ook. Andere fouten blijven staan.

## [0.10.4] - 2027-01-01

Reparaties voor de veiligheid en voor je back-up. Gebruiken meer mensen dezelfde browser, gebruik je AI
op je eigen netwerk of laat je brieven zelf bevestigen? Werk dan snel bij.
Werk de regel `image:` bij; je eigen compose-bestand blijft werken.

**Voor je bijwerkt**

- Gebruik je AI op je eigen netwerk met een naam in het adres? Die naam moet naar een privé-adres
  wijzen, zoals 192.168.1.20. Een Tailscale-adres (100.64 tot en met 100.127) telt niet. Anders mislukt
  het lezen van nieuwe brieven. Zie Beveiliging.
- Stuur je zelf verzoeken naar Brievie, bijvoorbeeld met een script? Een gewoon verzoek groter dan
  64 KB weigert Brievie nu. Voor uploaden en voor een brief controleren verandert er niets.

### Beveiliging

- **Je bestanden gaan niet meer mee onder de naam van iemand anders.** Voegde je veel bestanden
  tegelijk toe en logde iemand anders intussen in dezelfde browser in? Dan werden de bestanden die nog
  wachtten, toegevoegd onder de naam van die persoon. Dit kon in 0.10.3 en eerder. Nu kijkt Brievie
  voor elk bestand wie er is ingelogd, en stopt als jij dat niet meer bent. Stopte het uploaden
  omdat je sessie eindigde? Dan zie je hoeveel bestanden je opnieuw moet kiezen, ook als je daarna in
  hetzelfde tabblad opnieuw inlogt. Iemand anders ziet dat niet.
- **AI op je eigen netwerk blijft echt op je eigen netwerk.** Brievie controleerde niet waar een naam
  als `http://ollama:11434` echt naartoe wijst. Bij een fout in je netwerk kon de tekst van een brief
  zo op internet terechtkomen. Nu zoekt Brievie bij elk verzoek het adres op en verstuurt het alleen
  naar een privé-adres. Wijst de naam naar internet? Dan gaat er niets weg en mislukt het lezen van
  de brief. Bij de brief staat dan waarom. In het verzendlogboek staat bij zo'n brief alleen "Geen
  bruikbaar antwoord. De tekst kan wel verstuurd zijn.", maar dan is er niets verstuurd. Vul in dat
  geval het IP-adres van je AI in, op de pagina AI, en kies bij de brief "Opnieuw proberen". Die knop
  staat nu bij elke brief die Brievie niet kon lezen. Je kunt nu ook een naam als `nas.lan` of
  `host.docker.internal` invullen. Let op: Brievie slaat nu elke naam op, ook een die naar internet
  wijst. Dat merk je pas bij de eerste brief, die dan mislukt. Een Tailscale-adres (100.64 tot en met
  100.127) telt nog niet als eigen netwerk.
- **Het adres van je AI staat niet meer in het log.** Stond er een wachtwoord in dat adres, dan kwam
  dat ook in het log.
- **Trage verbindingen leggen Brievie niet meer stil.** Iemand in je netwerk, of op internet als de
  webinterface daar open staat, kon zonder in te loggen met acht heel trage verzoeken zorgen dat
  niemand Brievie nog kon gebruiken. Brievie wacht nu tot een verzoek helemaal binnen is, stopt een
  verbinding die te traag is, en wacht niet meer op iemand die de bestanden van de webinterface heel
  langzaam ophaalt. Een gewoon verzoek mag nog 64 KB groot zijn. Dat is ruim genoeg voor alles wat de
  app en de webinterface sturen. Voor een brief controleren en voor uploaden gelden de oude grenzen.
  Nog niet dicht: iemand die is ingelogd en heel langzaam uploadt of downloadt, en iemand die
  heel veel verbindingen tegelijk opent en zo het geheugen vult. Een brief scannen op een trage
  telefoon blijft werken. Na de eerste minuut is 8 KB per seconde genoeg. Een heel grote upload van
  32 MB heeft ongeveer 36 KB per seconde nodig, want na 15 minuten stopt Brievie ermee.
- **Nieuwere versies van twee onderdelen.** Het back-upprogramma restic is nu 0.20.0 en de PDF-lezer
  pypdfium2 is 5.16.1. In de nieuwe restic zijn bekende lekken gedicht. Je back-ups blijven werken en
  je hoeft niets te doen.

### Toegevoegd

- **Waarschuwing als er geen goede back-up is.** Een serverbeheerder ziet op elke pagina een balk als
  er geen back-up is ingesteld, als de instellingen voor de back-up niet kloppen, als de back-upmap
  niet klaar is, als de back-up te laat is, als de laatste back-up mislukte of als er nog geen enkele
  lukte. Bij een nieuwe installatie staat er rustig wanneer de eerste komt. Dat, en dat er geen
  back-up is ingesteld, kun je verbergen tot je uitlogt of het tabblad sluit. Op de pagina Back-up
  zelf staat de balk niet, want daar lees je het al.

### Opgelost

- **"Brieven zelf bevestigen" miste gewone termijnen.** Stond er "zes weken de tijd", "binnen 48 uur",
  "per omgaande", "voor eind december" of een afspraak op een datum in een brief? Dan kon Brievie de
  brief toch zelf bevestigen. Zonder taak stond hij daarna op "Afgehandeld". Ook een tweede termijn naast
  een betaling kon wegvallen. Nu laat Brievie zo'n brief voor jou staan. En een
  brief zonder een taak met een datum bevestigt Brievie nooit meer zelf, ook niet als er geen termijn
  in staat. Een brief die alleen iets meldt, wacht dus altijd op jou. Er blijven meer brieven staan om
  te controleren. De uitleg bij de autopilot zegt dit nu ook; je hoeft niet opnieuw akkoord te geven.
  Bij een taak zonder datum zie je ook vaker "Datum nodig". Brieven die al bevestigd zijn, veranderen
  niet. Gebruik je dit? Kijk dan brieven met "Automatisch door AI" nog eens na.
- **Geen afzender of naam meer in de titel van het tabblad.** Een browser bewaart die titel in de
  geschiedenis, ook nadat je bent uitgelogd. Bij een brief staat er nu "Brief", bij een eigen document
  "Document" en bij een persoon "Persoon". Op de pagina zelf zie je de afzender of naam nog wel. Titels
  die al in je geschiedenis staan, blijven daar tot je die wist.
- **Het herstelblad zegt niet meer "Nog niet ingesteld" als je een back-upmap hebt.** Brievie weet
  niet welke map van je computer dat is. Daarom staat er nu een regel waar je de map of schijf zelf
  opschrijft. Heb je al een herstelblad? De sleutel daarop blijft goed. Schrijf de plek erbij.
- **De handleiding noemt geen back-upcontrole meer die niet werkt.** `manage backup --check` wachtte
  op een onderdeel dat niet draait als Brievie gestopt is.

## [0.10.3] - 2026-12-29

Een lek in het verzendlogboek van de AI is gedicht. Gebruik je AI met meer mensen? Werk dan snel bij.
Werk de regel `image:` bij; je eigen compose-bestand blijft werken.

### Beveiliging

- **Het verzendlogboek AI verraadt niet meer wat er in verborgen brieven staat.** Dit kon in 0.10.0,
  0.10.1 en 0.10.2, alleen als AI aanstond. Een beheerder zag in het logboek ook dat een brief
  thuisbleef die hij niet mag zien, zoals een privébrief of post van een collega: wanneer dat was en
  waarom. De tekst stond er niet. Maar een beheerder kon een label op "Nooit naar AI" zetten en een
  regel maken die het geeft bij een woord of afzender. Het logboek liet dan zien in welke nieuwe
  brieven dat woord stond. Nu ziet een beheerder alleen nog dat een brief niet verstuurd is als hij
  die brief mag zien. Staat een brief in de prullenbak of is hij gewist, dan staat het er voor
  niemand meer. Wat wel verstuurd is, ziet elke beheerder nog steeds. Werk bij naar 0.10.3; meer
  hoef je niet te doen. Het geldt dan ook voor wat er al in het logboek stond.

### Opgelost

- **Een nieuwe brief is na een stroomstoring niet leeg.** Viel de stroom uit vlak na het opslaan, dan
  kon een pagina leeg zijn terwijl Brievie al had gezegd dat hij bewaard was. Brievie wacht nu tot de
  pagina echt op de schijf staat.

### Gewijzigd

- **Uitleg over nieuwe versies.** In `docs/SELFHOST.md` stond dat Brievie een nieuwere versie meldt.
  Dat klopte niet: Brievie zoekt nooit zelf naar een nieuwe versie. Er staat nu hoe je bericht krijgt
  via GitHub.
- **Uitleg over koppelingen.** `docs/PRIVACY.md` zegt nu wat er naar Paperless en naar een webhook
  gaat. Naar Paperless gaat het hele bestand van de brief, dus ook een BSN dat op de pagina staat.

## [0.10.2] - 2026-12-27

Een lek in de webinterface is gedicht. Gebruiken meer mensen dezelfde browser? Werk dan snel bij.
Werk de regel `image:` bij; je eigen compose-bestand blijft werken.

### Opgelost

- **De volgende persoon zag post van de vorige.** Verliep je sessie, of werd die ergens anders
  beëindigd, terwijl Brievie openstond? En logde iemand anders binnen ongeveer vijf minuten in
  hetzelfde tabblad in, zonder de pagina opnieuw te laden? Dan kwam die persoon op de brief die jij
  open had en kon de tekst lezen, ook van een privébrief. In Mijn post en Taken stonden kort jouw
  brieven en taken. Wie zelf op Uitloggen klikte, had hier geen last van. Nu vergeet Brievie alles
  van de vorige persoon zodra het inlogscherm verschijnt, en nog een keer bij elke manier van
  inloggen. Alleen jijzelf komt na het inloggen terug op de pagina die openstond, zolang je het
  inlogscherm niet opnieuw laadt.
- **Ander account in een ander tabblad.** Logt iemand anders in een ander tabblad in, dan maakt
  Brievie dit tabblad leeg zodra je naar een andere pagina gaat of het tabblad opnieuw
  tevoorschijn haalt, en opent het de startpagina. Let op: staan er twee vensters naast elkaar,
  dan blijft de brief van de vorige persoon in het andere venster staan tot dat moment.
- **Uitnodiging of herstellink openhouden.** Een verlopen sessie stuurt je niet meer van die
  pagina's naar het inlogscherm.
- **Brief niet meer te zien.** Mag je een brief niet meer zien terwijl hij openstaat? Dan verdwijnt
  hij van je scherm zodra de server dat zegt. Eerst stond er alleen een melding boven.

## [0.10.1] - 2026-12-23

Zes verbeteringen voor privacy bij AI. Gebruik je een AI-dienst op internet? Werk dan snel bij.
Werk de regel `image:` bij; je eigen compose-bestand blijft werken.

**Voor je bijwerkt**

- Heb je bij Gemaskeerd of Streng adressen, contactgegevens of nummers uitgezet? Dan maakt
  Brievie daar na het bijwerken weer een code van, tot een beheerder op de pagina AI de nieuwe
  uitleg leest en akkoord geeft.
- Gebruik je AI op je eigen netwerk met een Ollama-model met `cloud` in de naam, zoals
  `glm-4.6:cloud`? Zo'n model draait op internet. Brievie weigert het nu: nieuwe brieven worden
  niet gelezen tot je een model kiest dat je zelf hebt gedownload. De webinterface zegt dat dan.

### Toegevoegd

- **Namen van labels thuishouden.** Op de pagina AI zet een beheerder "Namen van labels
  meesturen" uit. De AI stelt dan geen labels voor; je regels blijven werken. API: `label_names`
  bij `getAiPrivacy`, `updateAiPrivacy` en `previewAiPrivacySample`.
- **Meer woorden voor zorg.** Het label Zorg in een nieuwe werkruimte (Thuis) herkent nu ook onder
  meer GGZ, psycholoog, psychiater, fysiotherapeut, polikliniek en patiënt. Bestaande regels
  veranderen niet: vul ze zelf aan bij Regels.

### Gewijzigd

- **Meer meesturen vraagt altijd eerst akkoord.** Ook als je van Streng naar Gemaskeerd gaat, een
  soort gegevens uitzet of de namen van labels weer meestuurt. Minder meesturen kan direct.
- **Eerlijker uitleg.** De uitleg zegt nu dat gegevens over gezondheid, geld en schulden bij elke
  instelling meegaan, ook bij Streng, en waarschuwt voor gratis sleutels.
- **Niet naar AI.** Bij een brief die een AI-dienst op internet al las, staat dat er nu bij.
- **Verzendlogboek AI.** Elke verzending heeft een eigen regel, ook een tweede poging voor dezelfde
  brief.

### Opgelost

- **Eigen netwerk is echt eigen netwerk.** Brievie weigert Ollama-modellen die op internet draaien.
- **Wisselen van AI-dienst werkt meteen.** Stapte je over naar je eigen netwerk of een andere dienst
  terwijl Brievie een brief las, dan kon die brief nog naar de oude dienst gaan. Dat kan niet meer.

## [0.10.0] - 2026-12-22

Privacy bij AI: minder van je brief gaat naar een AI-dienst op internet. Werk de regel `image:`
bij; je eigen compose-bestand blijft werken.

### Toegevoegd

- **Niet naar AI.** Een brief kun je bij het uploaden of later op "niet naar AI" zetten: geen
  AI-dienst leest hem dan, ook niet een op je eigen netwerk. Hij wordt gelezen alsof AI uit
  staat. Wat de AI eerder voorstelde, blijft staan. Aanzetten mag iedereen die de brief mag
  wijzigen; uitzetten alleen wie het aanzette of een beheerder, in de webinterface. De
  geschiedenis zegt of het aan- of uitging. De API heeft daarvoor het veld `never_to_ai`
  (standaard `false`) bij uploaden, in `updateDocumentDetails` en bij de brief.
- **Labels die nooit naar AI gaan.** Een label kan op "nooit naar AI" staan: een brief met dat
  label gaat bij een volgende keer lezen niet naar een AI-dienst. In een nieuwe werkruimte
  (Thuis) staat het label Zorg zo. Bestaande labels veranderen niet. Aanzetten mag wie het
  label mag wijzigen; uitzetten alleen een beheerder in de webinterface. Elke wijziging staat
  in het logboek.
- **Verzendlogboek AI.** Per gelezen brief houdt Brievie bij of de tekst naar de AI-dienst
  ging of niet, en waarom niet; met de dienst, het model, hoeveel BSN's gemaskeerd waren en de
  versie van de melding waarmee toestemming is gegeven.
  Nooit de tekst of namen. Beheerders lezen het via `listAiRequestLog` (alleen in de
  webinterface). Regels ouder dan 180 dagen verdwijnen vanzelf.
- **Niet naar AI in de webinterface.** Bij Brief toevoegen kies je "Niet naar AI" voor de
  brieven die je toevoegt. Op de pagina van een brief zet je het aan of uit; wie het niet mag
  uitzetten, ziet waarom. Een privébrief krijgt het kenmerk "Privé: niet naar AI op internet"
  zolang de werkruimte een AI-dienst op internet gebruikt. Bij Labels staat "Nooit naar AI" in
  het venster van een label en als kenmerk in de lijst. Het veld `can_switch_off_never_to_ai`
  bij de brief (standaard `false`) zegt of jij het weer mag uitzetten.
- **Verzendlogboek AI en gevoelige labels op de pagina AI.** Een beheerder ziet het
  verzendlogboek per brief: tijdstip, dienst, model, instelling, wat er gebeurde en hoeveel er
  gemaskeerd was. Gebruikt de werkruimte een AI-dienst op internet, dan stelt Brievie voor om
  labels over zorg, schulden of justitie op "Nooit naar AI" te zetten, met één klik per label.
- **Privacy-instelling voor AI.** Een beheerder kiest hoeveel van een brief naar een
  AI-dienst op internet gaat. **Gemaskeerd** (standaard, ook voor bestaande werkruimtes): namen
  van je personen, adressen, postcodes, telefoonnummers, e-mailadressen en nummers zoals een IBAN
  worden een code, zoals `[PERSOON_1]`. De afzender, bedragen en de meeste datums blijven staan, net
  als namen die Brievie niet kent. **Streng**: ook een naam na meneer, mevrouw of Geachte, een
  bekende afzender en wie de brief krijgt worden een code. De namen van labels gaan dan niet
  mee, dus de AI stelt geen labels voor. **Volledig**: de hele tekst, alleen een BSN dat Brievie
  herkent gemaskeerd, zoals tot nu toe; daarvoor geef je apart akkoord. Gemaskeerd is niet
  anoniem. Namen van je personen gaan bij Gemaskeerd en Streng alleen als code mee, als Brievie
  ze herkent. Labels die op "Nooit naar AI" staan, gaan niet mee.
  Elke wijziging staat in het logboek. API: `getAiPrivacy`, `updateAiPrivacy`; op de server
  `configure_ai --privacy`. Een AI op je eigen netwerk leest de hele tekst, zoals eerder.
- **Laatste controle.** Vindt Brievie na het maskeren nog iets wat weg moest, dan gaat de brief
  niet naar de AI-dienst. Hij wordt gelezen alsof AI uit staat; het verzendlogboek zegt
  `blocked_by_guard`.
- **Wat ziet de AI?** Bij een brief zie je precies wat de AI-dienst zou krijgen
  (`previewAiRequest`), en een beheerder kan elke instelling proberen op een verzonnen
  voorbeeldbrief (`previewAiPrivacySample`). Niets daarvan wordt bewaard.
- **Privacy op de pagina AI.** Een beheerder kiest Gemaskeerd (aanbevolen), Streng of Volledig
  op kaarten met één zin per keuze, en zet adressen, contactgegevens en nummers aan of uit;
  namen en het BSN staan altijd aan. Naast de keuze staat "Wat ziet de AI?": de voorbeeldbrief
  zoals hij weg zou gaan, met elke code gekleurd per soort, de lijsten van personen en labels,
  de tellingen en wat de laatste controle zegt. Volledig vraagt eerst de hele melding en een
  vinkje; is je akkoord ouder dan de melding, dan zie je dat en geef je opnieuw akkoord. Een lid
  leest welke instelling geldt en wat elke instelling meestuurt. Bij een brief opent "Wat ziet
  de AI?" hetzelfde overzicht, of zegt waarom er niets weggaat (privé, niet naar AI, label).
  De melding bij AI aanzetten staat nu met kopjes en opsommingen.

### Gewijzigd

- **Een privébrief gaat niet meer naar een AI-dienst op internet.** Tot nu toe ging hij mee zoals
  elke brief. Een AI op je eigen netwerk mag hem nog wel lezen.
- **Nieuwe brieven worden eerst zonder AI bekeken.** Zou een regel de brief een label "nooit
  naar AI" geven of privé maken (ook Zorg in een thuiswerkruimte), dan gaat hij niet naar de
  AI-dienst. Tot nu toe gebeurde dat pas bij een volgende keer lezen.
- **Nieuwe melding bij AI aanzetten (versie 2).** Ze zegt welke privacy-instelling geldt, en dat
  gemaskeerd niet anoniem is. Ze zegt dat een bekende dienst volgens zijn voorwaarden voor de
  API verwerker is, en dat je voor je eigen abonnement die voorwaarden naleest. Ze zegt waar hij
  de tekst verwerkt: Claude in de Verenigde Staten of elders in de wereld, niet alleen in de EU.
  De dienst bewaart de tekst meestal ongeveer 30 dagen. Of hij er zijn AI mee traint, staat in
  zijn voorwaarden. Je eerdere
  akkoord blijft gelden voor Gemaskeerd en Streng; voor Volledig vraagt Brievie opnieuw.
- **Verzendlogboek.** Het telt nu per soort wat gemaskeerd is en noemt de privacy-instelling.
  Stopt een tweede poging nadat de eerste al verstuurd was, dan staat er `failed`: de tekst
  ging wel weg.
- **Schermlezers en spraakbediening.** De naam van "Inbox" in het menu en van de accountknop
  begint nu met de tekst die je ziet, zodat "klik Inbox" ook met de aantallen erbij werkt.

### Opgelost

- **Een adres dat de brief vaker noemt, wordt overal een code.** Een straat met huisnummer werd
  in het adresblok gemaskeerd, maar kon verderop in de brief gewoon blijven staan. Nu krijgt
  elke waarde die Brievie vindt overal in de brief dezelfde code. Een straat met huisnummer in
  een gewone zin ("Merelstraat 4-bis") wordt ook een code.
- **Meer vormen worden herkend.** Een voornaam met een kleine letter na "Beste" of "Lieve", ook
  verderop in die regel; een naam met een "s" erachter; een postcode in kleine letters; een
  kenteken in kleine letters; een e-mailadres met `[at]` of `(at)`; onder Streng een afzender die
  anders geschreven is ("BV" voor "B.V.").
- **Fouten van het tekstherkennen.** Een l, I, O of o naast een cijfer telt als dat cijfer
  ("l7", "O6-..."). Letters met spaties ertussen ("3 5 7 1  K B") worden samen gelezen. Een
  geboortedatum in een tabel of na "geboren" wordt ook gevonden. De laatste controle leest op
  dezelfde manier.
- **Een eigen AI-adres blijft gekozen.** Gebruikt een werkruimte een eigen adres, dan staat
  "Eigen adres" nu gekozen bij "Welke dienst?" en vraagt het scherm dat adres opnieuw. Opslaan
  zet de werkruimte niet meer stil over naar Mistral; dat gebeurt alleen als je zelf een andere
  dienst kiest.
- **De autopilot bevestigt geen brief waarvan een actie wegviel.** Noemde de AI in een actie een
  code die Brievie niet kent, dan viel die actie weg en kon de brief toch vanzelf bevestigd
  worden. Nu blijft hij staan om na te kijken.
- **Meer namen, adressen en datums worden een code.** Korte namen van twee letters, de helft van
  een dubbele achternaam, een bekende naam in kleine letters met de achternaam voorop
  ("verbeek, sanne") en meer vormen van een geboortedatum. Streng maskeert een bekende
  afzender nu ook bij brieven uit de scanmap. Een straat met een nummer vóór een maand
  ("Kerstmarkt 14 december") wordt ook een code; de dag van zo'n datum gaat dan niet mee.
- **Minder brieven blijven onnodig hangen op de laatste controle.** Het maskeren en de laatste
  controle lezen namen, datums en nummers nu op dezelfde manier.
- **Uitleg klopt met wat er gebeurt.** De meldingen op Personen en Labels volgen de
  privacy-instelling. Bij "Nooit naar AI" staat dat een nieuwe brief vaak pas een label krijgt
  nadat de AI hem las. "Wat ziet de AI?" noemt een brief niet meer privé als hij dat niet is.
- **De pagina AI past op een telefoon,** ook met een gevuld verzendlogboek.
- **Logboek.** Je kunt filteren op een gewijzigde privacy-instelling en ziet waarnaar hij
  veranderde.

### Voor je bijwerkt

- **Gebruikt een werkruimte een AI-dienst op internet, dan staat hij na het bijwerken op
  Gemaskeerd.** Dat gebeurt vanzelf. De AI krijgt dan codes in plaats van namen, adressen en
  nummers. Wil je de hele tekst sturen zoals tot nu toe, kies dan Volledig op de pagina AI en
  geef akkoord op de nieuwe melding (versie 2). Je oude akkoord geldt niet voor Volledig.
- **Gemaskeerd is niet anoniem.** Een naam die Brievie niet kent, blijft in de tekst staan. Bij
  Streng wordt zo'n naam alleen een code als er "heer", "mevrouw" of iets dergelijks voor staat.
  Wil je zeker zijn, zet een brief of label op "Niet naar AI", of gebruik een AI op je eigen
  netwerk.
- **Bestaande labels veranderen niet.** Alleen in een nieuwe werkruimte staat Zorg vanzelf op
  "Nooit naar AI". Zet zelf de labels die gevoelig zijn op "Nooit naar AI"; de pagina AI stelt
  er een paar voor.
- **Een brief die nooit naar AI gaat, wordt gelezen alsof AI uit staat.** Er komen dan minder
  voorstellen bij die brief. Dat geldt ook voor een privébrief zolang je een AI-dienst op
  internet gebruikt.
- **Je compose-bestand hoef je niet te vervangen.** De revisie blijft 3. Sinds 0.9.9 veranderde
  er niets aan het bestand behalve de versie in de regel `image:`.
- Werk je bij vanaf een versie ouder dan 0.6.0, ga dan eerst naar 0.6.0.

## [0.9.9] - 2026-12-21

Oplossingen na een browsertest van 0.9.8, en een sterkere back-upmap en -melding. Werk de regel
`image:` bij; je eigen compose-bestand blijft werken.

### Toegevoegd

- **`BRIEVIE_TRUST_DOCKER_GATEWAY` staat in het compose-bestand, uit.** Op Docker Desktop (Mac,
  Windows) en rootless Docker ziet Brievie elke bezoeker als iemand van buiten. Zet hem daar op
  `"true"`; nooit met een publieke naam of een open poort. De pagina "Alleen de app" herkent dit
  geval nu en noemt de instelling. Op een Linux-server of NAS zegt ze eerst: open Brievie vanaf
  een ander apparaat. Het log waarschuwt hooguit eens per uur (per werkproces). Staat de
  schakelaar aan samen met een publieke naam, dan zegt elke start dat in het log.
- **Brief toevoegen in de Inbox.** Je kunt een PDF of foto nu ook in de Inbox toevoegen, niet
  alleen in het Archief.
- **Het back-upscherm zegt meteen dat de back-upmap niet klaar is.** Ontbreekt bij de start het
  kenmerk in `/backup`, dan zeggen Account, Back-up en `backup_status` dat direct, niet pas na
  een mislukte back-up. De API heeft daarvoor het veld `destination_ready` (standaard `true`).
- **`backup_init --new-disk`.** Daarmee zet je een nieuwe, lege schijf klaar nadat hier al een
  back-upschijf was.

### Gewijzigd

- **Makkelijk te raden wachtwoorden worden geweigerd**, ook woorden als `wachtwoord` of `welkom`
  met alleen cijfers of tekens erachter, met cijfers voor letters (`W@chtw00rd`) of twee keer
  achter elkaar. Een nieuw wachtwoord moet minstens 12 tekens hebben; het
  formulier zegt dat al voor het versturen.
- **De herinnering om tweestapsverificatie aan te zetten verdwijnt zodra die aan staat**, en staat
  maar één keer op de pagina. In het Engels staat de datum in het Engels.
- **De eendagsregel wordt uitgelegd.** Herstelblad en app koppelen kunnen als serverbeheerder
  meteen na de installatie, of pas een dag nadat je tweestapsverificatie aanzette. De installatie,
  de koppelpagina, het herstelblad en de lijst "Dit moet nog" zeggen dat nu, met de reden.
- **Een foute installatiecode** zegt dat je je eigen `BRIEVIE_SETUP_TOKEN` moet gebruiken als je die
  zelf hebt gezet.
- **De back-uppagina** zegt dat je bij `volumes` het `#` voor de back-upregel weghaalt.
- **Teksten over instellingen** noemen het compose-bestand (of Portainer of Synology), niet `.env`.
- **Een brief uit de Inbox** heeft "Inbox" als kruimelpad, en na verwijderen ga je terug naar de
  Inbox. Zoekresultaten gebruiken dezelfde statuswoorden als het Archief ("Afgehandeld").
- **HTTP/3 staat uit.** De header `alt-svc` noemde de poort binnen de container; er staat ook geen
  UDP-poort open.
- **Eerst de schijf aansluiten en Brievie herstarten.** Was hier al een back-upmap, dan weigert
  `backup_init` een lege map zonder `--new-disk`. Het startblok, het log en het back-upscherm
  zeggen nu eerst: misschien is de back-upschijf niet aangesloten. Sluit hem aan en herstart
  Brievie; alleen aansluiten is niet genoeg. Na een gestopte update noemt het log alleen de
  opdracht die dan werkt.
- **Een PDF op een server zonder afscherming.** Kan de server niet lezen (geen seccomp-filter en
  geen parsercontainer, zoals op een Synology), dan zegt een upload niet meer "probeer het
  later opnieuw". De melding `reading_unavailable` zegt dat het bestand niet bewaard is en noemt
  het compose-bestand met de parsercontainer. Start de parsercontainer nog, of hangt het lezen,
  dan blijft het "probeer het later opnieuw". De uitleg op het statusscherm belooft niet meer
  dat nieuwe post bewaard wordt.
- **De gezondheidscheck draait elke 15 seconden in plaats van elke 5.** Dat scheelt rekenwerk op
  een kleine NAS. Een start die mislukt, staat nu binnen ongeveer 30 seconden op "unhealthy"
  (was ongeveer 20). Het image noemt poort 8443.

### Opgelost

- **Een aanbod om automatisch te betalen** telt niet meer als automatische incasso: een zin met
  "kunt", "wilt", "machtiging", "gemakkelijk" en dergelijke, een vraag ("Betaalt u al via
  automatische incasso?") of een kopje ("Automatische incasso: ..."). Staat zo'n zin ergens in de
  brief, dan blijft het betaalblok staan, ook als een andere zin zegt dat het bedrag wordt
  afgeschreven. Bij twijfel blijft het betaalblok. Een punt in een bedrag (€ 1.250,00) breekt de
  zin niet meer.
- **Geen regel "betaalgegevens aangepast"** in de geschiedenis als er niets veranderde.
- De pagina "Alleen de app" werkt met de strenge CSP (geen inline stijl meer).
- Datum brief staat op de briefpagina ook als voorstel, en "Gevonden in de tekst" toont datums
  als "15 dec 2026".
- Het periodefilter bij Zoeken past op een scherm van 1366 pixels; de tabel op Mensen scrolt op
  een telefoon binnen zijn kader; een link in een melding is onderstreept.
- **Een installatie die 0.9.7 vanzelf klaarzette, telt als klaargezet.** Startte zo'n
  installatie zonder de USB-schijf, dan kon de lege map alsnog een nieuwe back-upplek worden.
  Nu telt Brievie de instellingenkopie van de vorige start mee, zolang de database nog van vóór
  0.9.8 is.
- **`backup_init` in een losse container maakt de lege map van gebruiker 10001.** De volgende
  start zegt dan niet meer ten onrechte dat hij niet kan schrijven.
- **De scanmap noemt de echte eigenaar.** Kan Brievie de map van een werkruimte niet maken, dan
  staat er "kan niet schrijven" met de eigenaar van de map erboven, niet `0:0`.
- **Duidelijkere logregels.** De oorzaak van een fout van restic staat in het log (het begin
  van de melding, niet alleen het einde). `backup_status --list` toont labels zoals
  `pre-update-0.9.8`. Met de parsercontainer zegt de ingebouwde parser dat zijn weigering
  verwacht is. De hint bij `failed:backup` noemt ook een niet aangesloten schijf.

### Voor je bijwerkt

- **Sluit eerst je back-upschijf (USB) aan, en werk dan pas bij.** Zonder schijf weigert Brievie
  de update (de back-up vóór het bijwerken lukt niet) en blijft hij op "unhealthy" staan; sluit de
  schijf aan en herstart Brievie. Een nieuwe, lege schijf zet je klaar met
  `backup_init --new-disk`, waar eerst een andere schijf in gebruik was.
- **Een server zonder seccomp (Synology DSM 7) heeft het bestand met de parsercontainer nodig.**
  Met alleen het gewone bestand weigert Brievie een PDF bij het uploaden (`reading_unavailable`)
  en bewaart hij hem niet. Gebruik `brievie-compose-parser.yml` (docs/SELFHOST.md, sectie 24b).
- **Een start die mislukt staat nu binnen ongeveer 30 seconden op "unhealthy"** (was ongeveer
  20): de gezondheidscheck draait elke 15 seconden in plaats van elke 5. Wacht dus iets langer
  voor je denkt dat een start hangt.
- **Nieuwe wachtwoordregels.** Een nieuw wachtwoord moet minstens 12 tekens hebben en makkelijk te
  raden wachtwoorden worden geweigerd. Een bestaand wachtwoord blijft werken tot je het wijzigt.
- **Je compose-bestand hoef je niet te vervangen.** De revisie blijft 3. Het nieuwe bestand heeft
  een regel erbij, `BRIEVIE_TRUST_DOCKER_GATEWAY` (standaard uit); zonder die regel werkt je
  oude bestand zoals voorheen.
- Werk je bij vanaf 0.9.7 of ouder, met een back-upmap gekoppeld die Brievie nooit klaarzette?
  Dan telt die nu als eerder gekoppeld, en Brievie zet geen lege map meer vanzelf klaar. Dat
  blijft zo tot je hem klaarzet met
  `docker compose run --rm brievie manage backup_init --new-disk` (Brievie gestopt) of
  `docker compose exec brievie brievie-manage backup_init --new-disk` (Brievie draait). Vanaf
  0.9.8 verandert er voor jou niets.

## [0.9.8] - 2026-12-20

Oplossingen na de review van 0.9.7, vooral rond de back-upmap en de installatiecode. Werk alleen
de regel `image:` bij; je eigen compose-bestand blijft werken.

### Gewijzigd

- **Brievie zet alleen de eerste back-upmap vanzelf klaar.** Met
  `BRIEVIE_BACKUP_AUTO_INIT: "true"` zette elke start een lege map op `/backup` klaar. Was je
  USB-schijf na een herstart nog niet aangesloten, dan werd de lege map op de systeemschijf
  stil een nieuwe back-upplek. Nu zet de start een lege map alleen klaar als er hier nog nooit
  een back-upplek was. Anders zegt het log waarom niet, en stopt een update tot de goede schijf
  er weer is. Een nieuwe schijf zet je zelf klaar met `backup_init`.
- **Het voorbeeld voor de back-upmap in het compose-bestand staat op een andere schijf.** Het
  wijst nu naar een USB-schijf (`/volumeUSB1/usbshare/brievie`), niet naar de schijf van de
  gegevens.
- **Het startblok zegt pas dat de back-upmap vanzelf klaargezet kan worden als dat uit staat.**
  Staat `BRIEVIE_BACKUP_AUTO_INIT` al aan, dan zegt het waarom de map toch niet klaar is.
- **De installatiepagina zegt waar de code in het log staat.** De code staat achter
  `Setup code:`; dat zeggen de pagina en de melding bij een foute code nu ook.
- **Duidelijkere teksten bij het starten.** Na "is starting" volgt niet meer "is ready to start"
  maar "the database is ready, the services start now". De gezondheidscheck zegt tijdens het
  starten "still starting, wait a minute".

### Opgelost

- **Een korte voorbeeldcode stopte de start.** `changeme`, `voorbeeld` of `verander-mij` in
  `BRIEVIE_SETUP_TOKEN` gaven een geweigerde start. Nu gebruikt Brievie zo'n voorbeeld niet en
  staat er een code in het log, zoals bij een lang voorbeeld.
- **Een publieke naam met spaties eromheen.** Een spatie voor of na `BRIEVIE_PUBLIC_HOSTNAME`
  (of alleen spaties) liet de api steeds opnieuw starten. Brievie haalt de spaties nu weg.
- **De melding over een voorbeeldcode zegt alleen "de code hieronder" als er een code onder
  staat.**
- **Een te korte code: "laat de waarde leeg".** De melding zei "haal de regel weg", maar de
  regel hoort nu in het compose-bestand.
- **Het startblok met het parserbestand.** Op een gewone kernel zei het "via de
  parsercontainer", terwijl Brievie zelf de brieven leest. Nu zegt het dat, en dat de
  parsercontainer hier niet nodig is.
- **Een fout e-mailadres bij `create_workspace` staat in het Engels in het log.**

### Voor je bijwerkt

- **Print je herstelblad opnieuw als het van vóór 0.9.7 is.** Een oud blad zegt dat je moet
  wachten op „Herstel gelukt.”, maar het herstel zegt nu „Restore succeeded.”: Account,
  Herstelblad.

## [0.9.7] - 2026-12-18

Het log is Engels en het compose-bestand heeft een invulblok. Werk alleen de regel `image:` bij;
je eigen compose-bestand blijft werken.

### Gewijzigd

- **Het log van de container is Engels.** Alles wat Brievie in het log zet, is nu Engels, in
  welke taal je Brievie ook gebruikt: het startblok, de reden van een geweigerde start, de
  gezondheidscheck, de back-up- en parserregels en wat de commando's van `brievie-manage` en
  `docker compose run --rm brievie` zeggen (ook `reset_password`). Zo vind je een melding
  makkelijker terug op internet. De webinterface, de app, e-mail en het herstelblad blijven in
  jouw taal.
- **De installatiecode heet in het log nu `Setup code:`.** Zoek je de code? Typ
  `docker compose logs brievie | grep 'Setup code' | tail -n 1`. Een eigen zoekopdracht op
  `Installatiecode` vindt niets meer.
- **Het startblok noemt de installatiecode alleen als die nog nodig is.** Is Brievie al
  ingesteld, dan staat de uitleg over de code er niet meer in. Heb je een eigen
  `BRIEVIE_SETUP_TOKEN`, dan zegt het startblok dat je die gebruikt.
- **Het herstelblad citeert de Engelse slotregel.** Wacht na een herstel tot je
  „Restore succeeded.” ziet.
- **De instellingen die bijna iedereen aanpast, staan in het compose-bestand.** Bovenaan staan
  nu ook `BRIEVIE_SETUP_TOKEN`, `BRIEVIE_PUBLIC_HOSTNAME` en `BRIEVIE_PUBLIC_WEB`, en
  `BRIEVIE_BACKUP_AUTO_INIT` staat aan. Je past een waarde aan in plaats van een regel te
  zoeken. Een lege waarde betekent: niet ingesteld. De regel voor de back-upmap staat klaar;
  haal het `#` weg en zet je map op een andere schijf erin.
- **Een voorbeeldcode werkt niet als installatiecode.** Staat er in `BRIEVIE_SETUP_TOKEN` een
  voorbeeld zoals `verander-mij...` of `changeme`, dan gebruikt Brievie die niet. Het log zegt
  dat en toont een code. Een eigen code maak je met `openssl rand -hex 12`. Na de installatie
  doet de code niets meer.

### Voor je bijwerkt

- **Zoek je in het log naar Nederlandse tekst, pas dat aan.** Het log van de container is nu
  Engels, dus een eigen zoekopdracht of melding op bijvoorbeeld `Installatiecode` vindt niets
  meer. Gebruik `Setup code`. De gezondheidscheck en zijn codes (zoals `refused:setting`)
  blijven gelijk.

## [0.9.6] - 2026-12-17

Betere meldingen bij het opstarten en de installatie. Werk alleen de regel `image:` bij; je
compose-bestand blijft gelijk.

### Gewijzigd

- **Een instelling die niet kan, stopt de start meteen.** Staat er in het compose-bestand een
  waarde die niet werkt, zoals `BRIEVIE_BACKUP_HOUR: "25"`, een woord waar een getal hoort of
  "ja" in plaats van `"true"`, dan start Brievie niet. Dat zie je binnen seconden, niet pas na
  twee minuten en duizenden foutregels. De gezondheidscheck zegt `refused:setting`. Het log
  heeft per instelling één regel met wat er wel mag. Er is dan niets veranderd. Let op: een
  ja/nee-instelling met een woord dat Brievie niet kent (zoals "ja"), telde eerst stil als nee
  en stopt nu de start.
- **Links in een uitnodiging of herstelmail wijzen naar je thuisadres.** Ook als
  `BRIEVIE_PUBLIC_WEB` aan staat. Een nieuw account maken en een nieuw wachtwoord kiezen kan
  alleen thuis of via VPN. De link wees eerst naar het publieke adres, waar dat niet lukt. Het
  venster van de uitnodiging zegt nu dat de link alleen thuis werkt.

### Opgelost

- **Het startblok zegt eerlijk of Brievie brieven kan lezen.** Op een kernel waar de
  afscherming van het lezen niet werkt, zei het blok "Brieven lezen: in deze container" terwijl
  er niets gelezen werd. Brievie probeert de afscherming nu echt bij het starten. Werkt die
  niet, dan staat er dat lezen met dit bestand niet werkt en dat je
  `brievie-compose-parser.yml` gebruikt (docs/SELFHOST.md, sectie 24b), ook in een Engelse
  regel.
- **Een lege back-upmap van een gebruiker van de NAS werkt zonder terminal.** Brievie maakte
  alleen een lege map van root zelf de zijne. Nu ook een lege map die een gebruiker heeft
  gemaakt (bijvoorbeeld in File Station), zolang die niet op dezelfde schijf staat als de
  gegevens van Brievie. Het log zegt in één regel wat er gebeurde. Een map met iets erin blijft
  zoals hij is; dan staat het `sudo chown`-commando in het log.
- **`reset_password` zonder terminal geeft een nette melding.** Zonder invoer (bijvoorbeeld
  `docker exec` zonder `-i`) kwam er een Python-fout. Nu staat er één zin met het commando dat
  wel werkt. Met een wachtwoord via een pipe werkt het zoals voorheen. Hetzelfde geldt voor de
  API-sleutel bij `configure_ai`.

## [0.9.5] - 2026-12-17

Een opgeruimd compose-bestand en betere uitleg bij de installatiecode. Werk alleen de regel
`image:` bij; je eigen bestand blijft werken.

### Gewijzigd

- **Een strak compose-bestand.** De uitleg staat niet meer in het bestand, maar in
  `docs/SELFHOST.md` sectie 24. Je ziet alleen nog wat je invult (de naam, de poort en de
  back-upmap) en een paar korte regels die er echt toe doen. De beveiliging van de container staat
  in één gedeeld blok bovenaan. Het standaardbestand gaat van 119 naar 60 regels, het bestand
  met de parsercontainer van 164 naar 88. Het bestand doet precies hetzelfde als 0.9.4 en de
  revisie blijft 3: je hoeft je eigen bestand niet te vervangen.
- **De optionele instellingen staan in een tabel.** Elke instelling met haar standaardwaarde en
  één regel uitleg staat in `docs/SELFHOST.md` ("Optional settings"). Waarom elke
  beveiligingsregel er staat, lees je daar ook ("Why each hardening line is there").
- **Waar de installatiecode staat.** De setuppagina en het startblok in het log zeggen per
  apparaat waar je de code vindt: in Synology Container Manager onder Container, brievie, Log;
  met gewoon Docker met `docker compose logs brievie`. Ze zeggen ook dat je zelf een code kunt
  kiezen met `BRIEVIE_SETUP_TOKEN` (16 tekens of meer). Zonder code kun je Brievie nog steeds
  niet instellen.
- **De pagina op het publieke adres legt de webinterface uit.** Wie in de browser het adres van
  buiten opent, leest nu dat `BRIEVIE_PUBLIC_WEB=true` de webinterface ook daar aanzet. Inloggen
  kan dan alleen met tweestapsverificatie; instellen, een uitnodiging aannemen en een nieuw
  wachtwoord kiezen kan alleen thuis of via VPN.

## [0.9.4] - 2026-12-17

Twee oplossingen rond het opstarten. Werk alleen de regel `image:` bij; je compose-bestand
blijft gelijk.

### Opgelost

- **Een start die mislukt, zie je binnen seconden.** Mislukte bijvoorbeeld de back-up vóór het
  bijwerken, dan bleef de container ruim tien minuten op "starting" staan voordat Docker
  "unhealthy" zei. Nu zegt Docker dat binnen ongeveer 20 seconden, ook als de webserver steeds
  opnieuw start door een verkeerde instelling (dan binnen ongeveer 40 seconden). Een start of
  update die gewoon loopt, blijft "starting" tot hij klaar is.
- **Geen valse waarschuwing `brievie.W005` meer.** Stond `BRIEVIE_TRUSTED_PROXIES` goed, dan
  meldde het proces voor mail en meldingen toch dat de instelling ontbrak. Alleen de webserver
  beoordeelt die instellingen nu.

## [0.9.3] - 2026-12-17

Installeren en opstarten wordt makkelijker. Je hoeft je eigen compose-bestand niet te vervangen;
werk alleen de regel `image:` bij.

### Toegevoegd

- **Een nieuwe installatiecode op een draaiende server.** Typ
  `docker compose exec brievie brievie-manage prepare_setup_token --new`. Je hoeft Brievie
  daarvoor niet meer te stoppen.
- **Een overzicht na de start.** In het log staat na de controles één blok: het webadres, hoe
  je aan een installatiecode komt, of deze computer brieven kan lezen in de container (zonder
  seccomp, vaak een Synology, heb je het bestand met de parsercontainer nodig) en hoe het met de
  back-upmap staat.

### Gewijzigd

- **Een duidelijker compose-bestand.** Bovenaan staat wat je invult: de naam, de poort en (aan
  te raden) een map voor de back-ups. Daaronder staan de instellingen die je kunt gebruiken, elk
  met een `#` ervoor en wat er gebeurt als je niets doet. Het bestand doet precies hetzelfde als
  eerst en de revisie blijft 3: je hoeft je eigen bestand niet te vervangen.
- **Elke start toont een installatiecode zolang Brievie niet is ingesteld.** Maakte je de
  container opnieuw (`docker compose up -d --force-recreate`), dan was de code weg uit het log.
  Nu staat er na elke start een nieuwe code; alleen de nieuwste werkt. Is Brievie ingesteld,
  dan komt er geen code meer.
- **De waarschuwing `brievie.W005` zegt wanneer je niets hoeft te doen.** Draait je tunnel op
  dezelfde machine, dan is `BRIEVIE_TRUSTED_PROXIES` niet nodig. Zet daar nooit het adres van
  Docker zelf.
- **Een lege back-upmap die Docker zelf maakte, krijgt de juiste eigenaar.** Is `/backup` leeg en
  van root, dan maakt Brievie de map zelf van gebruiker 10001 (alleen de map, niet wat erin
  staat). Bij elke andere map verandert er niets; kan Brievie er niet in schrijven, dan zegt de
  start welk commando je typt.
- **De pagina op het publieke adres zegt wat waar werkt.** Beheer en inloggen werken alleen via
  je lokale adres, thuis of via VPN; het publieke adres is voor de app.

### Opgelost

- **Een back-up vóór het bijwerken die mislukt, zegt waarom.** Stond er in de map `/backup` niet
  het kenmerk van Brievie (`brievie-backup.json`), bijvoorbeeld omdat het een nieuwe of lege map
  was, dan stond er alleen "de back-up is mislukt". Nu noemt Brievie de map en zegt het wat je
  kunt doen. Brievie zet zo'n map nooit zelf klaar als back-upmap.
- **De gezondheidscontrole wijst naar het log.** Na `brievie: failed:backup` en andere
  weigeringen staat nu waar je de reden vindt: `docker compose logs brievie`.
- **Een rustiger log.** Zonder scanmap schreef de database elke minuut een foutregel over
  `procrastinate_jobs_queueing_lock_idx_v1`, en elke start honderden regels "Registering task".
  Elke achtergrondtaak wordt nu alleen klaargezet door het proces dat hem uitvoert.

## [0.9.2] - 2026-12-16

Kleine verbeteringen aan de webinterface en bijgewerkte onderdelen. Je hoeft niets te doen
behalve de regel `image:` bij te werken.

### Toegevoegd

- **Een link "Ga naar de inhoud" voor wie met het toetsenbord werkt.** Druk je op Tab, dan is
  dit de eerste stop. Zo spring je over de balk en het menu heen naar de pagina zelf.

### Opgelost

- **Zoeken op een bedrag zonder punt.** Een brief met "EUR 1.234,56" vond je niet als je
  `1234,56` typte. Nu wel, ook als de brief het bedrag zonder punt schrijft.
- **Een weigering zegt wat er niet klopt.** Een zoekterm van meer dan 200 tekens, een onbekende
  taal of een ontbrekende code gaven alleen "De gegevens kloppen niet". Nu staat er welk veld
  het is, zonder dat de zoekterm terugkomt.
- **Geen twee open uitnodigingen voor hetzelfde e-mailadres.** Een tweede uitnodiging voor een
  adres dat al open staat, wordt geweigerd met de vraag de eerste te vernieuwen of in te
  trekken.

### Gewijzigd

- **Een kortere vorm van het bestand met de parsercontainer in de handleiding.** In
  docs/SELFHOST.md, sectie 24b, staat nu ook dat bestand in 59 regels, met YAML-ankers. Docker
  Compose leest die, maar op Container Manager van Synology is het nog niet getest. Valt het daar
  om, gebruik dan `brievie-compose-parser.yml`. De bestanden zelf zijn niet veranderd en de
  revisie blijft 3.

### Beveiliging

- **Caddy gebruikt een nieuwere netwerkbibliotheek.** Twee meldingen in `golang.org/x/net`
  (een hostnaam die te lang mag zijn en een antwoord met extreem veel trailers) raken Caddy,
  omdat die het verkeer van buiten aanneemt. Brievie bouwt Caddy daarom met `x/net` 0.64.0.
- **Vijf meldingen in het back-upprogramma restic staan als uitzondering in de scan.** Brievie
  gebruikt restic alleen als client, met een vaste omgeving en zonder proxy. Vier van de vijf
  zijn daar niet bereikbaar. De vijfde (een te lange ongeldige hostnaam) kan hoogstens één
  back-uprun processortijd kosten. De uitzonderingen vervallen op 2027-01-31 en staan met hun
  reden in `.trivyignore.yaml`.

## [0.9.1] - 2026-12-15

Een beveiligingsronde na 0.9.0 en een paar oplossingen voor de parsercontainer. Je hoeft niets
te doen behalve de regel `image:` bij te werken.

### Beveiliging

- **Een regel nam brieven mee die je alleen via hulp ziet.** Draaide een beheerder een regel op
  bestaande post, dan kon die regel ook brieven labelen, privé maken of naar een koppeling
  sturen die hij alleen zag omdat iemand hem hulp gaf (of via noodtoegang). Dat gebeurt niet
  meer: zulke brieven slaat de regel over, en een koppeling verstuurt ze niet.
- **Een regel die brieven verstuurt, draai je alleen in de webinterface.** Een regel met
  "Stuur naar" op gekozen brieven draaien kon ook met de app. Nu alleen in de browser, net als
  bij een regel voor alle brieven. Je draait zo'n regel hoogstens 30 keer per uur op gekozen
  brieven.
- **Een regel draait alleen zolang je beheerder bent.** Was je geen beheerder meer toen een
  regelrun in de wachtrij aan de beurt kwam, dan liep hij toch. Nu niet meer.
- **Een IBAN van een ander vervang je niet via hulp.** Een beheerder die een brief alleen via
  hulp ziet, kan het rekeningnummer van die betaaltaak niet meer vervangen.
- **Wie gestopt is met helpen, bewerkt de brieven die hij scande niet meer.** Zijn toegang is
  voorbij, dus vervalt ook het recht om zijn eigen scan na te kijken. Zijn taken op die brieven
  komen vrij.
- **Toegang van een ander en de bewaartermijn van een label alleen in de webinterface.** Met de
  app ziet en stopt een beheerder alleen zijn eigen toegang. De bewaartermijn van een label stel
  je in de browser in. De rest van een label blijft in de app.
- **Het adres van een externe AI-dienst als getal wordt geweigerd.** Een adres als
  `2130706433` of `0x7f000001` (dat is je eigen server) gaat niet meer door de controle.
- **Een nieuw certificaat voor Paperless vraagt de sleutel opnieuw.** Zo gaat je
  Paperless-sleutel nooit naar een server die je niet bedoelde.
- **De parsercontainer houdt `/tmp` voor zichzelf.** Een kapot of kwaadaardig bestand kan `/tmp`
  niet meer vullen, en de container meldt zich ongezond als `/tmp` vol is.

### Opgelost

- **De parsercontainer leest nu ook op Docker Desktop en vergelijkbare NAS-kernels.** Sommige
  kernels geven elke container lege tunnelapparaten (`tunl0`, `sit0`, `gre0` en meer), ook met
  `network_mode: none`. De parsercontainer weigerde dan te lezen, met de melding dat
  `network_mode: none` ontbrak. Nu kijkt hij of een apparaat echt verkeer kan doorlaten: aan,
  met een adres of met een route. Apparaten die uit staan zonder adres tellen niet mee.
- **Stopt de parsercontainer terwijl hij een brief leest, dan wacht de brief.** De brief ging
  eerst mis met "Dit bestand kan Brievie niet openen", terwijl het bestand heel was. Nu wordt
  hij vanzelf gelezen zodra de parsercontainer weer draait.
- **Brievie meldt meteen dat lezen niet lukt als de parsercontainer stopt.** De melding
  "Lezen werkt" bleef eerst nog twee minuten staan. De melding noemt nu de parsercontainer,
  niet de kernel.
- **Een brief houdt altijd minstens één lezer.** "Privé" zonder iemand om mee te delen kon
  een brief voor iedereen onzichtbaar maken, ook voor jezelf. Brievie weigert dat nu en zegt
  waarom.
- **Na te veel pogingen zegt Brievie hoe lang je moet wachten.** "Probeer het over 15 minuten
  opnieuw" in plaats van "later".
- **Het herstelblad staat in jouw taal.** Het blad was altijd Nederlands. Nu is het Nederlands
  of Engels, net als de rest van Brievie.
- **Het aantal bij "Ook toepassen op bestaande brieven" klopt.** Een datum die iemand met de
  hand zette, telde mee, terwijl Brievie die niet verandert.

## [0.9.0] - 2026-12-15

Brieven lezen op een NAS zonder seccomp-filter, zoals een Synology met DSM 7.

### Toegevoegd

- **Een aparte parsercontainer voor servers zonder seccomp (Synology DSM 7, kernel 4.4).** Op zo'n
  kernel weigert de ingebouwde parser (de lezer van pdf's en scans) te starten. Brievie bewaart
  dan nieuwe brieven, maar leest ze niet. Daarvoor is er een tweede compose-bestand met een
  aparte parsercontainer: `brievie-compose-parser.yml` (en `brievie-compose-parser.digest.yml`,
  hetzelfde met het image vastgezet op de digest), bij elke release. Het is het gewone bestand
  met één service erbij, met hetzelfde image. De container leest pdf's en scans zonder netwerk,
  zonder sleutels en zonder je documenten.
- **Zo gebruik je het.** Download `brievie-compose-parser.yml` van de release die je draait, stop
  het project (bijvoorbeeld in Container Manager) en vervang het bestand door dit bestand, met
  je eigen naam en poort erin. De volumes blijven hetzelfde; het nieuwe volume `parser-io` wordt
  bij de eerste start gemaakt. Daarna draaien twee containers: `brievie` en `parser`. Terug naar
  het gewone bestand kan ook. Uitleg: docs/SELFHOST.md, sectie 24b.
- **Brievie kiest zelf.** Werkt de ingebouwde parser, dan leest die. Werkt hij niet en meldt de
  parsercontainer dat hij klaar is, dan leest die. Anders is lezen niet beschikbaar, zoals
  voorheen. Je stelt niets in. Op de pagina Van buiten bereikbaar staat een regel die zegt wat je
  post leest: "Brieven worden gelezen in de aparte parsercontainer, die geen netwerk heeft."
- **Niet getest op een echte Synology.** Het bestand is bewezen in CI (job `one-parser`) op een
  Linux-kernel waar elk nieuw seccomp-filter wordt geweigerd. De echte Synology (DSM 7, Container
  Manager, het tmpfs-volume) kan nog verschillen. Op een gewone server hoef je niets te doen.

### Voor je bijwerkt

- **Het gewone compose-bestand blijft precies gelijk.** De revisie blijft 3
  (`BRIEVIE_COMPOSE_REVISION`), dus een bestand van 0.8.x start gewoon. Werk alleen de regel
  `image:` bij naar `0.9.0`. Gebruik je het bestand met de parsercontainer, dan is dat dezelfde
  ene regel (de service `parser` neemt hetzelfde image).

### Beveiliging

- Brievie stuurt een brief alleen naar de parsercontainer als het proces aan de andere kant echt
  de server van die container is: de kernel zegt onder welke gebruiker het draait
  (`SO_PEERCRED`). Een ander proces krijgt geen byte.
- De lezers van een brief draaien onder een andere gebruiker (uid 10006) dan de server van de
  parsercontainer. Zij kunnen de socket, de status en de server niet aanraken en de map niet
  lezen.
- De parsercontainer heeft geen netwerk, geen omgeving en geen geheimen, en krijgt geen enkel
  volume van Brievie (geen documenten, geen sleutels, geen database). Hij weigert te lezen als
  hij onder een andere gebruiker of met andere rechten draait, of als hij een netwerk heeft
  terwijl de kernel geen filter heeft.
- De server in die container draait als root, met alleen `SETUID`, `SETGID` en `KILL`. Dat is
  nodig om lezers een andere gebruiker te geven; hij leest zelf geen brief.

## [0.8.1] - 2026-12-15

Een kleine versie: een opgeruimd compose-bestand en een oplossing voor de start op een Synology.

### Gewijzigd

- **Het compose-bestand is overzichtelijker.** Bovenaan staat wat je invult (de naam van de
  server en de poort), daaronder wat optioneel is (als regel met een `#` ervoor: een
  back-upmap, een scanmap, een eigen tunnel), en onderaan wat je laat staan. De naam en de poort
  zijn nu variabelen met een standaardwaarde (`BRIEVIE_HOSTNAME`, `BRIEVIE_PORT`): zonder `.env`
  werkt het bestand zoals voorheen. Dezelfde instellingen, dus je hoeft niets te doen.
  Er staat nu ook een `.env.example` naast het bestand. De revisie van het bestand blijft 3, dus
  je oude bestand blijft werken.

### Opgelost

- **Brievie start weer op een kernel ouder dan 4.10.** Op een Synology met DSM 7 (kernel 4.4)
  stopte de start met `stopped by KeyError`, omdat die kernel de regel `NoNewPrivs` niet in
  `/proc/self/status` zet. Brievie vraagt dit nu aan de kernel zelf en weigert nog steeds te
  starten als de beveiliging niet aan staat. Een onverwachte fout bij het starten noemt nu de
  plek in de code (bijvoorbeeld `drop_capabilities (entry.py:209)`), nooit de tekst van de fout.

- **Nog open:** op zo'n oude kernel kan "Brieven lezen" nog uit staan: de leesmodule (parser) weigert daar te
  starten (besluit O3/E1). Dit is onderzocht en nog open.

## [0.8.0] - 2026-12-15

Van brief naar klaar: een brief zegt nu wat je moet doen en vóór wanneer. Daarnaast kun je
iemand toegang tot je post geven, een brief doorsturen naar een ander systeem en alles
exporteren inclusief de originele scans.

### Toegevoegd

- **Taken met een termijn.** Een brief toont een kaart "Wat moet ik doen?" met de uitleg van de AI
  (gemarkeerd als "Uitleg door AI"), de taken, de datum waarop elke taak klaar moet zijn en
  "Waar staat dit?" met de plek in de brief. Staat er geen datum in de brief, dan zegt de kaart
  hoe Brievie de datum heeft berekend.
- **Standaard bewaartermijn.** Een bevestigde brief krijgt "Bewaren tot": 31 december van het jaar
  van de brief plus 5 jaar (thuis) of 7 jaar (organisatie). Beheerders wijzigen of zetten dit uit bij
  Instellingen, Bewaartermijn, en geven een label een eigen termijn (de nieuwe labels Woning en
  Onroerend goed krijgen 10 jaar). Een datum wordt nooit korter. "Ook toepassen op bestaande
  brieven" verlengt oudere brieven in één keer. In het Archief filter je op "Bewaartermijn voorbij".
  De autopiloot zet de termijn alleen als een beheerder de nieuwe tekst (versie 3) heeft
  geaccepteerd. Dit is advies, geen wet: laat het controleren door je boekhouder.
- **Seintje voor een deadline.** Bij Instellingen, Seintjes kies je hoeveel dagen vooraf je een
  seintje wilt (standaard 7 dagen, 2 dagen en op de dag; hoogstens vier momenten). In Mijn taken
  staan die taken bovenaan onder "Binnenkort", en Mijn post zegt hoeveel het er zijn. Brievie
  rekent dit uit als je de lijst opent en stuurt niets: geen e-mail, geen melding.
- **Bezwaartermijn als voorstel.** Noemt een beschikking of aanslag bezwaar zonder datum, dan stelt
  Brievie bij het nakijken voor: zes weken na de datum van de brief. Jij bevestigt het; de
  autopiloot doet dat nooit. De kaart zegt hoe de datum is berekend en dat een datum in de brief
  zelf voorgaat.
- **Betaalgegevens om over te nemen.** Bij een betaaltaak staan naar wie, het IBAN, het bedrag, het
  betalingskenmerk en de uiterste datum, elk met een knop om te kopiëren. Alleen een persoon
  bevestigt ze ("Klopt"), nooit de autopiloot. Brievie zegt of het rekeningnummer hetzelfde is als
  bij eerdere brieven van die afzender, en waarschuwt als het anders is. Het IBAN wordt versleuteld
  opgeslagen.

- **Toegang tot je post.** Je geeft iemand toegang tot je post bij Wie kan mijn post zien?
  ("Iemand toegang geven"). Er zijn twee niveaus: **meekijken** (alleen lezen) en **helpen**
  (taken afronden en de brief verwerken, maar niet delen, verwijderen of privé maken). Een
  toegang kan een einddatum hebben; thuis mag hij ook zonder einddatum. In een organisatie is er
  de **vervanger**: verplicht een einddatum, hoogstens 90 dagen. Wie de toegang geeft ziet eerst
  hoeveel brieven het zijn. De geschiedenis van een brief zegt "Anne namens Mama rondde een taak
  af". Mijn taken groepeert taken op andermans post onder "Voor Mama". Op de einddatum stopt
  de toegang zelf, ook als er geen achtergrondtaak draait. Wie de toegang geeft of krijgt,
  of verliest, krijgt een melding; drie dagen voor het einde komt er een melding vooraf.
  Brieven die je alleen via een toegang ziet, zitten niet in "Alles exporteren" en je kunt ze
  niet doorsturen naar een koppeling.
- **Een serverbeheerder maakt een werkruimte in de web-app.** Via het accountmenu, "Nieuwe
  werkruimte". Je wordt er zelf beheerder van. Heb je tweestapsverificatie, dan vraagt dit een
  sessie waarin je de code net hebt ingevoerd.
- **Export versie 3.** Het ZIP-bestand bevat nu ook de originele scans (`originals/`), een
  overzicht voor Excel (`brievie-index.csv`) en het schema van het bestand
  (`brievie-export.schema.json`). Elk origineel wordt gecontroleerd; is er één weg, onleesbaar of
  veranderd, dan mislukt de export met `original_damaged` in plaats van een gat te laten. Alle
  velden van versie 2 blijven bestaan.
- **Koppelingen.** Bij Instellingen, Koppelingen koppel je Brievie aan een ander systeem. Brievie
  zet er niets naartoe zonder dat een beheerder de koppeling met het adres heeft goedgekeurd. Het
  geheim van een koppeling zie je één keer.
  - **Webhook.** Brievie stuurt een kort bericht (id's, een link, het tijdstip) met een
    handtekening (`Brievie-Signature`, HMAC-SHA256) zodat de ontvanger kan controleren dat het van
    Brievie komt. Voorbeeld met n8n: docs/SELFHOST.md.
  - **Paperless-ngx.** Een brief gaat als bestand naar je Paperless. Brievie zoekt of maakt de
    namen die het nodig heeft en slaat een brief die er al staat over. Op de brief staat een
    paneel "Verstuurd" met "Naar Paperless" en "Opnieuw sturen"; een privébrief vraagt eerst om
    bevestiging.
  - **Versturen naar.** Een nieuwe actie voor een regel op bevestigde brieven. De autopiloot
    stuurt nooit iets door en een privébrief gaat niet weg.
  - Het versturen gebeurt in een eigen proces (`courier`) in dezelfde container. Een adres dat
    naar een intern of onveilig adres wijst (bijvoorbeeld de container zelf of een
    metadata-adres) wordt geweigerd.
- **Regel toepassen op gekozen brieven.** In de regeleditor tik je brieven aan in het
  testresultaat en kies je "Toepassen op N gekozen brieven". Dit mag alleen een beheerder, voor
  hoogstens 500 brieven tegelijk, en alleen terwijl het formulier gelijk is aan de opgeslagen,
  actieve regel.
- **Controlelijst voor het instellen.** Een serverbeheerder ziet op de startpagina welke stappen
  nog open staan (vijf verplichte regels met een link; de scanmap en AI zijn optioneel). Er is
  een regel "Alleen ik" voor een server met één gebruiker.
- **Kopie in Docker Hub (standaard uit).** Zet de beheerder van de repository de variabele
  `DOCKERHUB_REPOSITORY` en de geheimen in de omgeving `dockerhub`, dan kopieert een release
  hetzelfde, gecontroleerde image ook naar Docker Hub. Zonder die instellingen gebeurt er niets.
  Dit raakt een installatie niet.

### Gewijzigd

- Mijn taken staat gegroepeerd: bovenaan "Binnenkort", daarna per persoon.
- Het image heeft er een gebruiker bij: `courier`. Je compose-bestand verandert niet
  (`BRIEVIE_COMPOSE_REVISION` blijft `"3"`).
- Een dubbele brief gaat pas definitief weg als ook de bewaartermijn van de andere brief
  voorbij is (zie "Standaard bewaartermijn").
- De labels "Woning" en "Onroerend goed" zijn nieuw in de startset (bewaartermijn 10 jaar).

### Voor je bijwerkt

- **Maak eerst een back-up.** Deze versie voegt tabellen en kolommen toe (migraties in
  accounts, audit, documents, integrations, labels, people, tasks en workspaces). Brievie voert
  die bij het starten uit, nadat de versiecontrole is gelukt. Je compose-bestand hoeft niet te
  veranderen; werk alleen de regel `image:` bij naar `0.8.0`. Je kunt bijwerken vanaf 0.6.0
  (`min_upgrade_from`); een installatie van 0.6.0 verhuist volgens docs/SELFHOST.md, sectie 24a.
  Van vóór 0.6.0 ga je eerst naar 0.6.0.
- **Na een herstel uit een back-up staat elke open toegang op pauze.** Brievie weet niet of
  iemand de toegang had stopgezet nadat de back-up was gemaakt. De persoon bevestigt opnieuw met
  "Opnieuw bevestigen". Zo ziet niemand per ongeluk een brief die hij niet meer mocht zien.
  Een herstel dat niet klaar is gekomen laat de server niet starten (`restore_incomplete`).
- **De autopiloot vraagt om een nieuwe tekst (versie 3).** De standaard bewaartermijn is
  onderdeel daarvan. Een schakelaar die je eerder accepteerde onder een oudere tekst blijft aan,
  maar zonder de nieuwe bewaartermijn; de beheerder ziet een melding en accepteert de nieuwe
  tekst als hij dat wil.
- **Een externe AI-dienst moet een openbaar adres hebben.** Staat de AI op `external` met een IP-adres
  dat niet openbaar is (loopback, intern netwerk, link-local), dan weigert Brievie dat nu met
  `ai_address_not_public`. Wil je een AI in je eigen netwerk gebruiken, kies dan `local`.
- De bewaartermijnen (5, 7 en 10 jaar) zijn advies, geen wet: laat ze controleren door je
  boekhouder. De bezwaartermijn (zes weken) is een voorstel, geen juridisch advies.

### Beveiliging

- Een toegang geeft alleen leesrecht, tenzij "helpen" is gekozen. Wat een helper
  mag staat in een gesloten lijst; al het andere antwoordt 403 `grant_not_allowed`. De
  toegang eindigt vanzelf door de einddatum, door het stoppen van het lidmaatschap en door het
  ontkoppelen van de persoon; alles wordt in het logboek gezet, zonder inhoud van een brief.
- Een koppeling verstuurt alleen naar het adres dat een beheerder heeft goedgekeurd en
  controleert elke keer opnieuw: toestemming, pauze, prullenbak, privé en wie de brief mag zien.
  Het geheim van een koppeling is alleen te schrijven: het staat niet in antwoorden of logboeken.
- Een IBAN op een betaaltaak wordt versleuteld opgeslagen; de autopiloot bevestigt nooit
  betaalgegevens. De cache heeft nu een bovengrens, zodat een volle cache niet alle tellers
  van de inlogbeveiliging tegelijk wist.
- SECURITY.md legt nu uit wat het delen van de enige `/vault`-volume betekent.

## [0.7.0] - 2026-12-14

Brievie in één container: PostgreSQL zit nu in het Brievie-image, naast de rest. Je installeert
met één bestand van 21 regels.

### Toegevoegd

- **Afzender en datum zonder AI.** Staat AI uit, dan stelt Brievie toch de afzender en de
  datum van een brief voor: een afzender die al eerder is bevestigd bij een brief die de
  scanner mag zien (geen privébrief) en die bovenaan de nieuwe brief staat, en de datum van de
  brief zelf (geen betaaltermijn, geboortedatum of datum van je eigen brief). Bij twijfel
  stelt Brievie niets voor. De web-app noemt dit "Gevonden in de tekst". Je controleert ze
  zoals altijd; Brievie en je regels nemen er nooit zelf iets van over.

- De gezondheidscontrole van de container kijkt nu ook of Caddy antwoordt op zijn eigen
  https-poort en of de worker de laatste vijf minuten een hartslag heeft geschreven.
- Mislukte achtergrondtaken worden na 30 dagen 's nachts opgeruimd; geslaagde gingen al weg.
- De tijdslimieten van de database (`BRIEVIE_DB_LOCK_TIMEOUT`, `BRIEVIE_DB_STATEMENT_TIMEOUT`,
  `BRIEVIE_DB_IDLE_IN_TRANSACTION_TIMEOUT`) staan nu in het overzicht van instellingen in
  docs/SELFHOST.md en kunnen in het compose-bestand worden gezet.

- `docker compose exec brievie brievie-manage <opdracht>`: beheeropdrachten op een draaiende
  server (`reset_password`, `set_server_admin`, `configure_ai`, `backup_init`, `backup_status`,
  `sweep_storage`). Een lijst die dicht is: andere opdrachten worden geweigerd.
- Brievie weigert te starten op gegevens die niet kloppen, voordat er iets verandert: een
  database in een verkeerde map of van een andere hoofdversie, een database die leeg is naast
  bestaande brieven (`database_missing`), twee servers op dezelfde map (`database_in_use`) en een
  oude `postgres`-container die nog draait (`old_database_running`). De reden staat als één
  Nederlandse zin in `docker compose logs brievie`.
- Een serverbeheerder ziet een waarschuwing als de back-upmap niet meer gekoppeld is, of de
  https-poort veranderd is terwijl er iPhones gekoppeld zijn, en of er nog een oud
  `secrets-postgres`-volume kan zijn.
- Brievie zegt duidelijk "Brieven lezen is op deze server niet beschikbaar" als de server de
  `parser` niet veilig kan afschermen (een NAS zonder seccomp-filters), in plaats van brieven te
  laten wachten zonder uitleg.

### Voor je bijwerkt

- **Tailscale op de NAS: zet `BRIEVIE_VPN_HOSTNAME`.** Een Tailscale-adres (`100.x.y.z`) is
  alleen nog thuis voor die naam. Internetproviders gebruiken dezelfde adressen ook. Zonder
  die regel, of via een andere naam, krijgt een apparaat via Tailscale de publieke route:
  alleen de app, en koppelen lukt niet. Gebruik je het `100.x.y.z`-adres zelf, zet dan dat
  adres in `BRIEVIE_VPN_HOSTNAME`. Uitleg: docs/SELFHOST.md, "Tailscale on the NAS".
- **Een apparaat thuis met een publiek IPv6-adres krijgt de publieke route.** Gebruik in
  `BRIEVIE_HOSTNAME` het IPv4-adres of een naam die naar het IPv4-adres wijst.

- **Docker Desktop, rootless Docker of een poort van de Docker-gateway: zet
  `BRIEVIE_TRUST_DOCKER_GATEWAY` om thuis te koppelen.** Het adres van Docker zelf (de gateway
  van het netwerk van de container, vaak `172.x.0.1`) telt niet meer als thuis. Waar Docker de
  bezoeker verbergt (Docker Desktop, rootless Docker, de userland-proxy) lijkt elk apparaat
  op dat adres, ook een apparaat dat via een doorgestuurde poort van internet komt. Zie je
  op de pagina Van buiten bereikbaar de waarschuwing dat Brievie alleen het adres van Docker
  ziet, en staat er op die computer geen enkele poort open naar internet, voeg dan
  `BRIEVIE_TRUST_DOCKER_GATEWAY: "true"` toe onder `environment` in je compose-bestand. Op
  gewoon Linux-Docker (een NAS, een server) houdt een apparaat zijn eigen adres. Een browser op
  de server zelf (localhost, via Dockers userland-proxy) komt wel als de gateway binnen en
  krijgt dan de publieke route. Ook de standaardnetwerken van Docker Desktop
  (`192.168.65.0/24`) en rootless Docker (`10.0.2.0/24`) tellen niet meer als thuis. Staat een
  LAN van jou op zo'n bereik, zet dan ook de schakelaar. De waarschuwing staat ook in het
  logboek van de server (maximaal één keer per uur).
- **Een serverbeheerder heeft nu altijd tweestapsverificatie nodig.** Met alleen het wachtwoord
  van een serverbeheerder kon iemand het herstelblad downloaden, en daarop staat de
  hoofdsleutel. Na de update heeft elke serverbeheerder zonder tweestapsverificatie **14 dagen**
  om het aan te zetten (**Account, Beveiliging**). In die dagen zie je een melding met de laatste
  dag en een balk op elke pagina, en kun je na het inloggen alleen tweestapsverificatie aanzetten
  of uitloggen. Daarna gaat inloggen meteen naar het aanzetten, en werken je gekoppelde telefoons
  pas weer als het aan staat. Zet het dus nu aan. Uitleg: docs/SELFHOST.md, sectie 18.

- **Brievie is nu één container.** Het gewone `postgres:18`-image van 0.6.0 is niet meer nodig:
  PostgreSQL 18 draait in het image `ghcr.io/stijnvandepol/brievie`, als eigen gebruiker en
  zonder netwerkpoort. Je installeert met één bestand, `deploy/brievie/docker-compose.yml`
  (elke versie heeft het als bijlage `brievie-compose.yml`): plak het in je Docker-programma
  of typ `docker compose up -d`. Uitleg: docs/SELFHOST.md, sectie 24. Op Synology, Portainer en
  Unraid: **Niet getest**.
- **Werk eerst bij naar 0.6.0.** 0.7.0 gaat alleen verder vanaf 0.6.0. Heb je een oudere
  versie, dan weigert Brievie ("Werk eerst bij naar 0.6.0") en verandert er niets.
- **Van 0.6.0 naar 0.7.0 kost een paar minuten en je verliest niets.** Volumes, de
  certificaatautoriteit (gekoppelde iPhones), de back-upplek en je gegevens blijven. Hoe het
  moet staat in docs/SELFHOST.md, sectie 24a. In het kort:
  1. Maak een back-up (**Account, Back-up**, "Nu back-uppen") en print het herstelblad.
  2. Stop met `docker compose down`. **Nooit `-v`**: dat haalt al je gegevens weg. **Pas je
     bestaande project aan en maak geen nieuw project**: een nieuw project met een andere naam
     krijgt nieuwe, lege volumes en je brieven blijven achter in de oude.
  3. Vervang het bestand door dat van 0.7.0 en **neem je eigen waarden over**: de `ports`-regel
     en `BRIEVIE_HTTPS_PORT` precies zoals ze waren, je `/backup`-regel en je `/scan`-regel, en
     elke regel die je zelf onder `environment:` zette. **Houd je `/backup`-regel.** Laat je hem
     weg, dan gaan back-ups naar de schijf van Brievie zelf; Brievie waarschuwt daar pas bij
     de start erna voor, omdat 0.6.0 niet bewaarde of de map gekoppeld was. Het oude bestand met
     alleen een nieuw versienummer wordt geweigerd ("Dit compose-bestand is te oud").
  4. Start met `docker compose up -d --remove-orphans`: de oude `postgres`-container hoort er
     niet meer bij en moet weg.
  5. Brievie maakt eerst de back-up `pre-update-0.7.0`, controleert die en past daarna pas de
     database aan. Bij een groot archief kost dat minuten; de container staat dan op "starting".
  6. Daarna kun je het volume `secrets-postgres` weghalen
     (`docker volume rm brievie_secrets-postgres`): het hoort bij de oude `postgres`-container.
- **De weg terug.** Na een weigering (de container blijft aan, zonder diensten, en
  `docker compose logs brievie` zegt waarom) zet je het 0.6.0-bestand terug en start je het;
  er is dan niets veranderd. Na de eerste start van 0.7.0, vóór de migraties klaar zijn:
  `docker compose stop brievie`, `docker compose run --rm brievie database --release`, en dan
  het 0.6.0-bestand terug. Is een migratie al begonnen, dan zet je daarna met het 0.6.0-bestand
  de back-up `pre-update-0.7.0` terug (`restore_install`, zie sectie 24a, "The way back").
  Wat na die back-up binnenkwam, is dan weg.
- **De poort is nu 8443 en er is geen poort 80 meer.** Je iPhone bereikt de server op het adres
  en de poort van de koppeling; een andere poort betekent opnieuw koppelen. Neem daarom je
  oude poort over (zie stap 3). Wie `http://<naam>` typt, krijgt geen antwoord meer: gebruik
  `https://<naam>:8443`. Je eigen VPN, tunnel of proxy stuurt door naar die https-poort.
- **Met het bestand met negen diensten of met `./brievie`:** werk eerst bij naar 0.6.0 en ga dan
  verder met sectie 24a (voor `./brievie`: `./brievie move`, `import-keys` en
  `BRIEVIE_ADOPT_VERSION: "0.7.0"`). Die vormen bestaan niet meer.
- **Een nieuwe PostgreSQL-versie komt nu alleen mee met een nieuwe Brievie-versie.** In 0.6.0 kreeg
  je die door `postgres:18` opnieuw op te halen. Nu doet een bot een patchrelease (de
  versienotitie zegt "PostgreSQL 18.N: beveiligings- en foutoplossingen") en werk je bij door het
  versienummer in je bestand te verhogen.

### Beveiliging

- **Thuis is alleen nog een adres uit je eigen netwerk of je VPN.** Tot nu toe telde elk verzoek
  zonder proxy-kopjes als thuis. Wie poort 8443 op de router doorstuurde, of Brievie op een
  server met een publiek IP-adres draaide, gaf zo iedereen op internet de thuisroute: inloggen
  op de webinterface zonder tweede stap, en koppelen. Nu is alleen een verzoek van een adres
  uit het thuisnetwerk of een VPN thuis (`10.x`, `172.16-31.x`, `192.168.x`, `169.254.x`, en
  IPv6 `fc00::/7` en `fe80::/10`). Elk ander adres krijgt de publieke route: alleen de app.
  Uitleg: docs/SELFHOST.md, "Home is decided by the source address".
- Het herstelblad krijg je alleen met tweestapsverificatie, en na inloggen met de code. Zonder
  tweestapsverificatie legt de pagina uit wat je eerst moet doen.
- Bij de eerste installatie zet je tweestapsverificatie aan als stap van het instellen.
- Wie serverbeheerder wordt (`brievie-manage set_server_admin`) krijgt 14 dagen en een melding
  met de laatste dag. Wist een andere beheerder je tweestapsverificatie, dan krijg je opnieuw 14
  dagen.
- Een serverbeheerder kan zijn eigen tweestapsverificatie niet uitzetten, alleen naar een nieuwe
  telefoon zetten. Een resetlink maken of de tweestapsverificatie van een ander wissen kan een
  serverbeheerder alleen met zijn eigen tweestapsverificatie.
- `BRIEVIE_REQUIRE_SECOND_FACTOR: "none"` geldt niet meer voor serverbeheerders.
- Na het aanzetten van tweestapsverificatie (of een nieuwe telefoon) wacht het herstelblad een
  dag. Daarna log je opnieuw in met de code. Zo kan iemand met alleen je wachtwoord niet meteen
  bij de hoofdsleutel, ook niet als hij zelf tweestapsverificatie aanzet. Hetzelfde geldt voor
  een resetlink maken en de tweestapsverificatie van een ander wissen.
- Zet een serverbeheerder tweestapsverificatie aan, dan krijgen de andere serverbeheerders een
  melding. Het account zelf krijgt een melding die 7 dagen blijft staan, ook op de gekoppelde
  telefoons zodra de app die laat zien.
- Een andere serverbeheerder uitloggen, zijn apparaten intrekken, zijn rol veranderen, hem uit
  een werkruimte halen en een telefoon koppelen: ook dat wacht een dag na nieuwe
  tweestapsverificatie. Na de update vraagt Brievie daarvoor één keer je wachtwoord en code.
- Wis je de tweestapsverificatie van een serverbeheerder, dan werkt ook zijn wachtwoord niet
  meer. Maak daarna een herstellink, of gebruik `reset_password` op de server. Ook de open
  uitnodigingen en resetlinks die dat account sinds de tweestapsverificatie maakte, stoppen.
- Een serverbeheerder trekt zijn eigen apparaten pas een dag na nieuwe tweestapsverificatie in,
  na inloggen met de code. Een telefoon kan zichzelf altijd afmelden.
- Direct na de installatie koppel je je eerste telefoon en maak je het herstelblad zonder een
  dag te wachten, in de sessie van de installatie zelf.

- De database heeft geen netwerkpoort meer, alleen een socket voor de onderdelen die erbij
  horen. Elk onderdeel verbindt als zijn eigen databaserol, op grond van zijn gebruiker, en geen
  rol heeft een wachtwoord dat ergens in een bestand of een adres staat. De `parser`, Caddy en
  het publiceren kunnen de database niet eens openen.

### Gewijzigd

- De standaardpoort is 8443 (`BRIEVIE_HTTPS_PORT`), zonder poort 80. Het bestand heeft geen
  commentaarregels meer; de uitleg staat in docs/SELFHOST.md.
- Stoppen duurt langer: `stop_grace_period` is 100 seconden, zodat de worker en de back-up klaar
  zijn en PostgreSQL netjes afsluit. Houd die regel.
- Het logboek van PostgreSQL staat in hetzelfde `docker compose logs brievie`. Zoektermen en
  SQL-opdrachten staan niet in dat logboek, maar een foutmelding van PostgreSQL kan soms een waarde
  noemen; docs/PRIVACY.md zegt welke.
- Een release geeft alleen nog het image `brievie` uit, met een SBOM (`brievie-X.Y.Z.spdx.json`)
  en een bestand `brievie-compose.digest.yml` dat dat image op digest vastlegt.

### Verwijderd

- `./brievie`, het bestand met negen diensten (`deploy/compose/`), de images `brievie-backend`
  en `brievie-proxy` en het aparte `postgres`-image van 0.6.0. De gegevens van die vormen
  verhuizen mee (sectie 24a); de bestanden werken niet met 0.7.0.

## [0.6.0] - 2026-12-02

Brievie in twee containers: `brievie` en het gewone `postgres:18`, te installeren met één kort
bestand.

### Voor je bijwerkt

- **Brievie is nu twee containers.** Je installeert met één kort bestand,
  `deploy/brievie/docker-compose.yml` (41 regels): plak het in je Docker-programma of typ
  `docker compose up -d`. Uitleg: docs/SELFHOST.md, sectie 24. Op Synology, Portainer en
  Unraid: **Niet getest**.
- **Overstappen kost een paar minuten en je verliest niets.** Volumes, de certificaatautoriteit
  (gekoppelde iPhones), de back-upplek en je gegevens blijven. Brievie maakt eerst een back-up
  en verandert pas daarna iets. Hoe het moet: docs/SELFHOST.md, sectie 24a.
  - Met het bestand met negen diensten: stop met `docker compose down` (**nooit `-v`**), neem
    `deploy/brievie/docker-compose.move.yml` met het nieuwe versienummer en start met
    `docker compose up -d --remove-orphans`. Na de eerste goede start kun je de vier oude
    sleutelvolumes weghalen:
    `docker volume rm brievie_secrets-api brievie_secrets-keeper brievie_secrets-init brievie_secrets-intake`.
  - Met `./brievie`: werk bij naar 0.6.0, maak een back-up en typ `./brievie move`. Dat schrijft
    het nieuwe bestand en zegt welke stappen je typt (`./brievie stop`, `import-keys`, starten).
    Een externe back-upplek en de namen voor van buiten (VPN, tunnel, proxy) zet je er zelf in;
    `move` noemt ze.
- **`./brievie` en het bestand met negen diensten verdwijnen in de volgende versie.** Ze werken
  in 0.6.0 nog. `./brievie start` en `./brievie update` zeggen dat; een update naar een versie
  zonder `./brievie` wordt geweigerd voordat er iets verandert.
- In het nieuwe bestand luistert Brievie binnen de container op 8080 en 8443. Op een Synology
  gebruik je `"8080:8080", "8443:8443"` en `BRIEVIE_HTTPS_PORT: "8443"` (**Niet getest**).
- Een geweigerde update zet de container niet uit: hij blijft aan, zonder diensten, en
  `docker compose logs brievie` zegt waarom. Zet het oude versienummer terug en start opnieuw.
- Je back-upmap blijft van uid 10001. Een scanmap koppel je als map aan `/scan`; alleen het
  onderdeel `intake` krijgt de groep `BRIEVIE_SCAN_GID`.
- **Brievie start geen tunnel meer.** Van buiten bereikbaar is nu je eigen keuze, buiten
  Brievie: een VPN (Tailscale), een eigen Cloudflare Tunnel (een eigen `cloudflared`-container)
  of je eigen reverse proxy. `BRIEVIE_TUNNEL_TOKEN`, `BRIEVIE_TUNNEL_TOKEN_FILE` en
  `COMPOSE_PROFILES=tunnel` doen niets meer. Staat een van de eerste twee nog in `deploy/.env`,
  dan zegt `./brievie start` dat in het Nederlands en start Brievie gewoon door; er wordt niets
  geweigerd en thuis blijft alles werken. Zet je eigen tunnel op (docs/SELFHOST.md, onderdeel 25),
  laat hem doorsturen naar de https-poort van de server, zet `BRIEVIE_PUBLIC_HOSTNAME` op zijn
  publieke naam en haal de tunnelregels uit `deploy/.env`.
- Verzoeken voor `BRIEVIE_PUBLIC_HOSTNAME` blijven publiek: alleen de app, de webinterface dicht
  tenzij `BRIEVIE_PUBLIC_WEB=true` (dan met tweestapsverificatie), koppelen alleen thuis.

### Toegevoegd

- Het image `ghcr.io/stijnvandepol/brievie` (amd64 en arm64). Elk onderdeel draait als eigen
  Linux-gebruiker, zonder extra rechten, op een alleen-lezen schijf. Elk onderdeel krijgt alleen
  zijn eigen sleutels, in het geheugen.
- Een apart onderdeel `parser` leest elk bestand van buiten (upload, scan, scanmap). Het heeft
  geen sleutel en kan geen netwerkverbinding maken. Lukt dat afschermen niet op een server, dan
  bewaart Brievie nieuwe post wel, maar leest die niet; een serverbeheerder ziet dat op de
  pagina Van buiten bereikbaar.
- `./brievie move` en `./brievie stop`.
- Een serverbeheerder ziet een waarschuwing zolang oude kopieën van de sleutels kunnen bestaan.
- Elke versie heeft het bestand voor twee containers als bijlage `brievie-compose.yml` op de
  pagina van de versie op GitHub: één download, zonder git. Het noemt al het juiste
  versienummer.

### Gewijzigd

- De api luistert niet meer op een netwerkpoort, alleen op een socket die alleen Caddy kan
  openen.
- De pagina Van buiten bereikbaar toont alleen nog wat is ingesteld (namen, vertrouwde adressen,
  webinterface aan of uit) en verwijst naar de uitleg op brievie.com.

### Beveiliging

- Brievie in twee containers is vóór deze versie vier keer extra gecontroleerd op
  veiligheid: twee reviews en twee herreviews. Wat ze vonden, is opgelost, op twee punten
  na die als bewust risico in docs/DECISIONS.md staan. Zo leest de `parser` één
  bestand tegelijk, kan een bestand dat hij leest de `parser` niet stilleggen of andere
  brieven inzien, en blijft lezen werken als een bestand iets in zijn map kapotmaakt. De
  details staan in docs/DECISIONS.md.

## [0.5.0] - 2026-11-25

Mensen op één plek, een nieuw menu met Mijn post, een status voor elke brief,
tweestapsverificatie, van buiten bereikbaar, installeren met alleen een compose-bestand, het
Archief met eigen documenten, brieven toevoegen in de browser, en snellere lijsten.

### Voor je bijwerkt

- Werk bij met `./brievie update`, of (installatie met alleen een compose-bestand) zet
  `BRIEVIE_VERSION` op `0.5.0`. De API-sleutel van de AI hoef je niet opnieuw in te voeren.
- De webinterface krijgt een nieuw menu: Inbox, Mijn post, Mijn taken, Archief, Labels, Mensen,
  Afdelingen of Groepen, Automatisering en Prullenbak, met Instellingen onderaan. Personen en
  Leden zijn samen **Mensen** geworden; de oude adressen sturen door.
- Elke brief heeft nu een status, afgeleid van de controle en de taken; je zet hem niet zelf.
- Tweestapsverificatie staat voor niemand verplicht, tot een serverbeheerder het vraagt
  (`BRIEVIE_REQUIRE_SECOND_FACTOR`, standaard `none`). Van buiten inloggen kan alleen met
  tweestapsverificatie (zie hieronder).
- Brieven toevoegen in de browser leest de tekst op de server met Tesseract. Het image is
  daardoor 60 tot 80 MB groter. De ingebouwde tekstlezer voor uploads draait nog niet onder een
  eigen gebruiker en zonder netwerk; dat is een vervolgstap. Hij kan dus nog bestanden lezen
  die de werker ook kan lezen.
- Thuis verandert er niets. Van buiten bereikbaar stel je in met een paar regels in
  `deploy/.env` (docs/SELFHOST.md, sectie 25); een serverbeheerder ziet onder Account, Van buiten
  bereikbaar wat er is ingesteld. Via het publieke adres werkt standaard alleen de app.
- Met Cloudflare Tunnel kan Cloudflare alles lezen wat er langskomt; met een VPN niet. Een VPN is
  daarom het advies.
- `./brievie start` weigert een regel `COMPOSE_PROFILES` in `deploy/.env`: het start de tunnel zelf.
- Van buiten bereikbaar is niet getest met een echte tunnel, een echte reverse proxy of een echte
  VPN; alleen in CI met een nagebootste tunnel.
- Eigen reverse proxy: zet `BRIEVIE_TRUSTED_PROXIES` vóór de proxy van internet bereikbaar is, en
  laat de proxy de oorspronkelijke Host doorgeven (`proxy_set_header Host $host;` bij nginx,
  `ProxyPreserveHost On` bij Apache). Anders kan inloggen op de webinterface van buiten openstaan.
- Koppel de app alleen thuis of via VPN; via het publieke adres kan koppelen niet.
- Met Cloudflare Tunnel kan Cloudflare alles lezen wat er langskomt, ook gescande brieven.
- Met `BRIEVIE_PUBLIC_WEB=true` kan van buiten alleen inloggen wie tweestapsverificatie aan heeft.
  Wie het niet aan heeft, logt thuis of via VPN in en zet het daar aan (Account, Beveiliging).
  Ook installeren, een uitnodiging voor een nieuw account en een herstellink voor een account
  zonder tweestapsverificatie werken dan alleen thuis of via VPN.
- Installeren met alleen een compose-bestand is niet getest op Synology, Unraid of Portainer;
  alleen op gewone Docker met Compose. Docker Swarm en Podman-pods worden niet ondersteund.
- Deze update duurt wat langer om toe te passen: de zoekindex van alle brieven wordt opnieuw
  opgebouwd (bij duizenden brieven een paar minuten).
- "Alle post" heet nu "Archief" (`/w/<id>/archief`); de oude link werkt nog. Het Archief toont
  alleen gecontroleerde brieven: brieven die nog gecontroleerd moeten worden, staan in de Inbox.
- De export heeft versie 2: er zit een PDF per brief of document in, en de herkende tekst (met
  het BSN weggehaald) staat nu ook in het gegevensbestand.
- Een bestaande installatie met `./brievie` verandert niet. Het compose-bestand is een tweede
  manier om te installeren (docs/SELFHOST.md, sectie 24); beide gebruiken dezelfde volumes,
  start nooit allebei tegelijk. Verhuizen van de een naar de ander staat in dezelfde sectie.
- De server maakt elke nacht vanzelf een back-up zodra er een bestemming is ingesteld (ook bij
  `./brievie`), en een serverbeheerder ziet de stand onder Account, Back-up.
- Bij het bijwerken komt de tabel `updates_installedversion` erbij (de versie waar de database bij hoort).
- Een geweigerde of mislukte update zet Brievie uit tot je het oude versienummer terugzet: Compose
  heeft de oude diensten dan al gestopt. De gegevens blijven heel.
- `restore_install` maakt geen veiligheidsback-up van wat het vervangt: maak eerst zelf een back-up.
- Zet op een nieuwe machine de hoofdsleutel van je herstelblad in de kluis (`init_secrets --import`)
  vóór de eerste `up`; docs/SELFHOST.md sectie 24 zegt wat te doen als je al hebt gestart.
- Het herstelblad in de webinterface bestaat alleen bij een installatie met alleen een
  compose-bestand; bij `./brievie` maak je het met `./brievie recovery-sheet`.
- De geheimen van een back-upbestemming op afstand (S3-sleutel, REST-wachtwoord) zet je bij
  voorkeur als bestand (`..._FILE`, met `BRIEVIE_BACKUP_SECRETS_DIR`), niet als variabele.

### Toegevoegd

- **Mensen.** Eén lijst van iedereen die post kan krijgen, met de stand van het account (Niet
  actief, Uitgenodigd, Actief, Uitgeschakeld). Beheerders nodigen uit, sturen een nieuwe link,
  veranderen een rol of schakelen iemand uit; bij uitschakelen waarschuwt Brievie als er
  privé-post op de naam staat en kun je kiezen wie die post beheert. Elke persoon heeft een
  eigen pagina. Staat er op een brief een naam die nog niet in Brievie staat, dan stelt Brievie
  voor die als persoon toe te voegen.
- **Nieuw menu en Mijn post.** Mijn post is de startpagina: de brieven voor jou, met ongelezen
  brieven vet gedrukt, en de knoppen "Alleen ongelezen" en "Alles gelezen". Op een brief kun je
  "Markeer als ongelezen" kiezen. Onder Instellingen staat wat vroeger bij Account, Apparaten en
  AI stond. Met meer dan één werkruimte wissel je bovenaan het menu.
- **Blijft liggen.** Boven de Inbox staan brieven die te lang wachten (2 dagen) en bevestigde
  brieven die geen geadresseerde heeft geopend (5 dagen), voor wie post verdeelt en voor
  beheerders. Een beheerder stelt het in onder Instellingen.
- **Taken.** "Ik doe dit" staat alleen bij een taak die nog niemand heeft. Een taak van een ander
  geef je alleen door als je die ander bent of beheerder.
- **Status van een brief.** Elke brief is Nieuw, Openstaand, Wacht op reactie of Afgehandeld,
  met de markering "Te laat". Je stelt de status niet zelf in: hij volgt uit de controle en de
  taken. Een taak kan wachten op een reactie (met een datum) of een tijdje worden uitgesteld.
  Met "Brief afhandelen" vink je de open taken in één keer af. In het Archief filter je op
  status, "Alleen te laat" en "Post van <naam>".
- **Tweestapsverificatie** met een authenticator-app. Je stelt het in onder Account, Beveiliging,
  met een QR-code en herstelcodes. Bij inloggen, na een uitnodiging en na een nieuw wachtwoord
  vraagt Brievie om de code. Een serverbeheerder kan het voor beheerders of voor iedereen
  verplicht stellen, met een aantal dagen om het aan te zetten, en kan een verloren code wissen.
  Koppelen van de app vraagt dan ook de code.
- **Brieven toevoegen in de browser.** "Brief toevoegen" op de pagina Archief neemt PDF's, JPEG's
  en PNG's (32 MB en 30 pagina's per bestand). De server leest de tekst zelf, met Tesseract
  (Nederlands en Engels), en de brief gaat naar de Inbox. Elke pagina wordt van haar plaatje
  gelezen; op een kleine NAS duurt dat een paar seconden per pagina.
- **Snellere lijsten.** De lijsten en tellers (Inbox, Mijn taken, menu, Archief per jaar) blijven
  ook bij 100.000 brieven ruim onder een kwart seconde, met nieuwe indexen in de database.

- Van buiten bereikbaar: een tweede naam voor een VPN op de server (`BRIEVIE_VPN_HOSTNAME`),
  Cloudflare Tunnel als optionele container (`BRIEVIE_TUNNEL_TOKEN` of `BRIEVIE_TUNNEL_TOKEN_FILE`)
  en een eigen reverse proxy (`BRIEVIE_TRUSTED_PROXIES`), met de publieke naam in
  `BRIEVIE_PUBLIC_HOSTNAME`. De pagina "Van buiten bereikbaar" voor serverbeheerders, en
  `getServerAddresses` plus `public_urls` bij het koppelen voor de app.
- Archief: zoeken en filteren op soort (brief of eigen document), type, van wie, afzender,
  jaar, label, status en "Loopt af".
- Eigen documenten (contract, diploma, paspoortkopie, garantiebewijs, polis …): via de app
  toe te voegen, met titel, type, datum, persoon, labels, "Geldig tot" en "Bewaren tot". Ze
  slaan de Inbox over, krijgen geen taken, regels of autopilot, en tellen nooit als ongelezen
  of "Blijft liggen". De AI doet nog niets met een eigen document.
- "Geldig tot" wordt een taak in Mijn taken, zoveel dagen vooraf als je kiest (7, 30, 60 of 90).
- "Bewaren tot": naar de prullenbak mag (met een vraag), definitief wissen pas na die datum.
- "Alles exporteren" voor een beheerder: alles wat die mag lezen, zonder privébrieven van
  anderen.
- Inloggen op de webinterface via het publieke adres vraagt altijd om tweestapsverificatie.
  Zonder tweestapsverificatie krijg je daar hetzelfde antwoord als bij een verkeerd wachtwoord;
  een sessie die thuis zonder code begon, telt van buiten niet. De pagina "Van buiten bereikbaar"
  zegt het, en waarschuwt als een serverbeheerder het nog niet aan heeft.

- Het compose-bestand (`deploy/compose/docker-compose.yml`, bij elke release als
  `docker-compose.yml` en als `docker-compose.pinned.yml` met de images op digest) en het
  image `brievie-proxy` (Caddy met onze Caddyfile).
- Sleutels worden bij de eerste start gemaakt en staan als bestanden in volumes (`X_FILE`
  naast elke geheime instelling), per dienst alleen wat die nodig heeft; PostgreSQL staat op een
  intern netwerk.
- Bij elke start controleert `init` of deze versie op deze gegevens mag starten (geen stap
  terug, geen te grote sprong, dezelfde PostgreSQL), maakt vóór een update de back-up
  `pre-update-<versie>`, zet de database tijdens de update op alleen-lezen en legt de versie vast.
- Herstelblad downloaden in de webinterface (serverbeheerder, na opnieuw inloggen), en
  `manage.py restore_install` om een back-up terug te zetten zonder `./brievie`.
- Back-up: elke nacht, een paneel met "Nu back-uppen", en `BRIEVIE_BACKUP_AUTO_INIT`.

### Gewijzigd

- "Alle post" heet nu **Archief**; "Personen" en "Leden" zijn samen **Mensen**.
- Inloggen van buiten (via het publieke adres) vraagt altijd om tweestapsverificatie.

## [0.4.0] - 2026-11-21

Wie ziet welke post, een prullenbak, dubbele brieven, "Mijn taken" en de webinterface ook in
het Engels.

### Voor je bijwerkt

- Werk bij met `./brievie update`. De API-sleutel van de AI hoef je niet opnieuw in te
  voeren; dat stond al bij 0.3.0.
- Een bestaande werkruimte verandert niet: iedereen ziet nog alle post, tot een beheerder
  dat onder **Instellingen → Wie ziet wat** uitzet. Een **nieuwe** werkruimte van het soort
  Organisatie start wel met "ieder zijn eigen post".
- Zodra leden privé-post hebben, kan een werkruimte-beheerder niet meer alles met hun
  account doen (een herstellink maken, sessies of apparaten beheren). Dat kan dan alleen de
  serverbeheerder, op de server.
- Een persoon die aan een lid is gekoppeld, maakt alleen dat lid zelf los. Een beheerder
  kan nog wel koppelen.
- Alleen beheerders veranderen afdelingen en personen met een account.
- Een tweede werkruimte maak je op de server met
  `manage.py create_workspace --name <naam> --kind home|business --admin-email <adres>`.

### Toegevoegd

- **Wie ziet wat.** Onder **Instellingen → Wie ziet wat** stel je in wie welke post ziet:
  iedereen alles (Thuis), of ieder zijn eigen post en die van zijn afdeling (Organisatie),
  beheerders die alle post lezen, en wie post zonder naam verdeelt. Elke wijziging laat
  eerst zien wie meer of minder gaat zien; wie meer gaat zien, bevestig je. Ook een
  rolwijziging, een uitnodiging (ook een nieuwe link) en iemand aan een afdeling toevoegen
  vragen dat als iemand er meer door ziet.
- **Afdelingen** (thuis: **Groepen**) met leden en leidinggevenden, labels van een
  afdeling, en in de **Inbox** knoppen om te filteren (Voor mij, je afdeling, Zonder naam).
- **Privé-brieven en delen.** Op een brief: **Privé maken**, **Delen met** en **Wie kan deze
  brief zien?**. Thuis maakt het label Zorg een brief vanzelf privé. Een regel kan een brief
  privé maken.
- **Noodtoegang.** Als de serverbeheerder het aanzet, kan een beheerder met een reden een
  uur lang verborgen post lezen, alleen lezen. Dat blijft in het logboek staan.
- **Wie kan mijn post zien?** Elk lid leest onder zijn account wie zijn post kan zien.
- **Mijn taken.** Elk lid krijgt een eigen takenlijst uit de post die hij mag lezen:
  te laat, binnen 7 dagen, later en zonder datum. Je vinkt taken af, vult een datum in of
  geeft een taak aan iemand die de brief mag zien. In een organisatie staat daaronder wat
  nog door een afdeling of door niemand is opgepakt.
- **Prullenbak voor brieven.** Met **Verwijderen** op een brief gaat die 30 dagen naar de
  **Prullenbak**. Daar kun je hem terugzetten. Na 30 dagen wist Brievie de brief voorgoed,
  ook de bestanden van de pagina's. Je ziet in de prullenbak alleen brieven die je ook
  zonder prullenbak mag zien.
- Een beheerder kan een brief meteen **definitief verwijderen** of de **prullenbak legen**.
  Dat kan niet ongedaan worden gemaakt. Een back-up die eerder is gemaakt, bevat de brief
  nog tot die back-up verloopt. Privépost van een ander blijft bij het legen staan en
  wordt na 30 dagen door Brievie zelf gewist.
- Het logboek noemt verplaatsen naar de prullenbak, terugzetten en definitief wissen.
  Brievie houdt nog geen bewaartermijn per brief bij (zie SELFHOST, deel 23).
- **Dubbele brieven.** Scant iemand een brief die er al is, dan zie je in de **Inbox**
  het blok **Dubbel?**. Op de pagina **Mogelijk dubbel** staan de twee brieven naast
  elkaar, met wat hetzelfde is en wat verschilt. Kies **Het is dezelfde brief**: de brief
  die je houdt krijgt de labels, personen en open taken van allebei, en de andere gaat naar
  de prullenbak (30 dagen terug te zetten). Of kies **Het zijn twee brieven**: dan vraagt
  Brievie het niet meer. Je ziet een paar alleen als je beide brieven mag zien. Brievie
  vergelijkt alleen nieuwe brieven met de post van de laatste 180 dagen; zolang een brief
  een open paar heeft, bevestigt de AI hem niet zelf.
- **Engels naast Nederlands.** De server en de webinterface zijn ook in het Engels. Elk
  lid kiest zijn taal onder zijn account; vóór het inloggen volgt Brievie de browser.
  Een beheerder kiest ook in welke taal de AI de samenvattingen schrijft (werkruimte-
  instellingen); Nederlands blijft de standaard.
- Na de installatie zie je **Zo is Brievie nu ingesteld**, met wat je daarna kunt doen.

### Gewijzigd

- **Te doen** heet nu **Inbox**. **Zakelijk** heet nu **Organisatie**, de rol meekijker heet
  nu **Alleen lezen**.

## [0.3.0] - 2026-11-20

Zoeken in je post, een autopilot die ook het label van een regel kan toepassen, en een
reeks beveiligingsverbeteringen.

### Voor je bijwerkt

- Werk bij met `./brievie update`. Doe daarna onderstaande, in elke werkruimte die het
  raakt.
- **Na het bijwerken: voer de API-sleutel van de AI één keer opnieuw in**, in elke
  werkruimte die een externe AI gebruikt (pagina **AI**). De opgeslagen sleutel hoort nu
  bij één werkruimte en één adres; een sleutel die zo niet opent, geldt als ontbrekend. Typ
  hem dus opnieuw in.
- **Na het bijwerken: tekst die vóór deze versie is opgeslagen, kan nog een BSN
  bevatten** in een van de schrijfwijzen die de oude maskering miste (zie Beveiliging).
  Alleen nieuwe tekst wordt met de sterkere maskering verwerkt. Opnieuw maskeren van
  bestaande tekst is een vervolgstap en zit niet in deze versie.
- **Stond de autopilot in een werkruimte aan?** Een beheerder moet die werkruimte dan
  akkoord laten gaan met de nieuwe tekst (zie Gewijzigd) voordat de autopilot het label van
  een regel toepast.

### Toegevoegd

- Zoeken in de webinterface (zoekbalk bovenin) en in de API: op tekst, afzender,
  samenvatting, labels en personen. Woorden worden over tekst en namen heen gecombineerd.
  Een BSN wordt nooit doorzocht, in welke vorm dan ook. Zoeken werkt op woordbegin; een
  samengesteld woord vind je niet op zijn tweede deel. De zoekopdracht wordt vergeten bij
  uitloggen en bij wisselen van werkruimte.
- De autopilot kan het label van een regel toepassen, als de regel steunt op de afzender of
  het briefhoofd. Het staat standaard uit, net als de rest van de autopilot. In de webinterface
  staat welke labels een regel heeft gezet, en er staat uitleg hoe een regel en de autopilot
  samen labels toepassen.
- Voorbereiding op "wie ziet welke brief": een nieuwe zichtbaarheidslaag in de database
  (extra beveiliging op rijniveau, bijgehouden lijsten van lezers en geadresseerden,
  schakelaars en afdelingen als velden van de werkruimte). Je merkt hier nog niets van:
  er verandert niets aan wie wat ziet.

### Gewijzigd

- De autopilot past een label van een regel alleen toe op vaststaande gegevens (de
  voorgestelde afzender of het geraden type van de AI tellen niet mee) en alleen als de
  beheerder akkoord is met de huidige tekst (versie 2). Een werkruimte die de autopilot aan
  had, meldt dat de tekst verouderd is, tot de beheerder opnieuw akkoord gaat.
- Voorstellen van een lokale AI noemen "local" als bron in plaats van de hostnaam.
- Een database-instelling zonder JIT-compilatie voor de verbindingen van de app, omdat
  die bij lijsten en zoeken langzamer was.

### Beveiliging

- AI-instellingen (modus, adres, sleutel, autopilot) zijn alleen te wijzigen vanuit een
  ingelogde browser; een apparaattoken krijgt een 401. Hetzelfde geldt voor het koppelen
  van een persoon aan een lid.
- De BSN-maskering herkent meer schrijfwijzen: meer scheidingstekens en 8-cijferige
  nummers met een label ervoor.
- Een koppelcode voor een telefoon vraagt opnieuw om je wachtwoord, en elke koppeling
  laat een melding achter.
- Foute wachtwoorden remmen de inlogpogingen af per account, met een begrensde wachttijd.
- Er zijn grenzen aan uploads per lid en per werkruimte, en een pagina-afbeelding met een
  tweede frame-kop wordt geweigerd.
- De sleutel van een externe AI is gebonden aan zijn werkruimte en zijn adres.
- Het aantal door een mens gemaakte personen en labels per werkruimte is begrensd.
- Een remmer houdt zijn staat per thread bij in plaats van gedeeld.

### Opgelost

- Verwijderen, archiveren en herhaald uploaden zien ook verborgen brieven.
- Regels bij bevestigen zien de bevestigde waarden; een herhaalde bevestiging geeft alleen
  de bevestiger een antwoord, en bevestigen voor iemand anders meldt `can_read` onwaar.
- Commando's van `./brievie` die zonder PostgreSQL draaien, doen geen systeemcontroles meer.

## [0.2.0] - 2026-11-19

De eerste versie met een nummer. Een installatie van vóór de versienummers meldt zich
als 0.1.0.

### Voor je bijwerkt

- Een installatie van vóór de versienummers werk je één keer met de hand bij, in de map
  van Brievie:

  ```sh
  git fetch --tags
  git checkout v0.2.0
  ./brievie start
  ```

  Daarna werkt `./brievie update` voor elke volgende versie.
- PostgreSQL is niet meer bereikbaar op poort 5432 van deze computer: Brievie zelf heeft
  die poort niet nodig, en op een NAS botst hij met een database die daar al draait.
  Ontwikkel je aan Brievie en gebruik je `make test` tegen deze installatie? Zet dan
  `BRIEVIE_PUBLISH_POSTGRES=true` in `deploy/.env` en typ `./brievie start`.

### Toegevoegd

- Back-up en herstel: `./brievie backup`, `./brievie restore`, `./brievie status`, met een
  back-up naar een schijf, een NAS-map, S3 of een REST-server, en een herstelblad om af te
  drukken.
- Versies: de server heeft een versienummer, dat `/api/v1/health` laat zien
  (`server_version`), en elke versie staat in dit wijzigingslog.
- `./brievie update`: werkt Brievie bij naar een nieuwere versie, met eerst een back-up en
  bij een fout de weg terug (`./brievie restore pre-update-<versie>`). Zonder
  back-upbestemming is die back-up een noodback-up op deze computer.
- `./brievie status` laat ook zien wanneer Brievie voor het laatst is bijgewerkt.
- De gezondheidscontrole (`/api/v1/health`) controleert nu ook de database.
