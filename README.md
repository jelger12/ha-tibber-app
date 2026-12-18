# Tibber app (Home Assistant custom integration)

Stelt de slim-laden-instellingen uit de Tibber-app beschikbaar als gewone Home Assistant-entiteiten:

| Entiteit | Per | Wat |
|---|---|---|
| `select` "Op te laden auto" | laadpunt | De auto die Tibber op dit laadpunt laadt (`preferredVehicleId`), of *Automatische selectie* |
| `sensor` "Auto in sessie" | laadpunt | De auto van de lopende laadsessie (`isPreferred`), leeg zonder sessie |
| `button` "Direct laden", "Slim laden aanzetten", "Stoppen met laden" | laadpunt | De knoppen die Tibber tijdens een sessie aanbiedt; alleen beschikbaar als Tibber ze nu aanbiedt |
| `number` "Accustand voor slim laden" | auto | De accustand waarmee Tibber het laadplan maakt (`offline.vehicle.batteryLevel`) |

Beide worden periodiek teruggelezen uit Tibber, dus een wijziging in de Tibber-app komt ook in HA terecht.

> **Let op:** dit gebruikt de niet-officiële, ongedocumenteerde API achter de Tibber-app (`app.tibber.com/v4/gql`). Die kan zonder aankondiging veranderen.

## Gedrag

- **Token hergebruiken.** Er wordt één keer ingelogd met e-mail en wachtwoord. Het access token (een JWT, ongeveer 3 uur geldig) blijft alleen in het geheugen en wordt hergebruikt tot 5 minuten voor het verloopt. Bij een 401 of een `UNAUTHENTICATED`-fout wordt één keer opnieuw ingelogd. Het token komt nooit in de state machine, de recorder of op schijf.
- **Eén request per poll.** Laadpunten, auto's, de gekozen auto en de accustanden komen in één GraphQL-query. Nieuwe of verwijderde laadpunten en auto's worden automatisch opgepikt.
- **Schrijven alleen op verzoek.** De `number` stuurt alleen iets naar Tibber als een gebruiker of automation hem zet. Een nieuwe accustand laat Tibber een nieuw laadplan maken. Na elke schrijfactie wordt de status meteen teruggelezen.
- **Netjes richting Tibber.** Er wordt een `User-Agent` meegestuurd. Bij een 429 wordt `Retry-After` gerespecteerd. Fouten worden niet blind opnieuw geprobeerd.
- **Wachtwoord gewijzigd?** Dan start HA een reauth-flow.
- **Voorkeur en sessie zijn twee dingen.** `preferredVehicleId` geldt pas vanaf de volgende sessie. Tijdens een sessie verplaatst de app de sessie met de sleutel `selectPreferredVehicle` ("Omwisselen"), en Tibber begint dan een nieuwe sessie voor die auto. De select doet allebei zolang Tibber "Change car" aanbiedt; zonder sessie alleen de voorkeur, omdat Tibber de sessiesleutel dan weigert. De sensor "Auto in sessie" laat zien welke auto Tibber nu echt laadt.
- **Knoppen.** Tibber stuurt per sessie knoppen mee (`actionButtons`), elk met een actietekst als `grpc.vehicle.startCharging:<id>:<sessie>`. De app voert ze uit met `setVehicleChargerSettings` en de sleutel `action`; de knoppen hier doen hetzelfde. Ze zijn alleen beschikbaar als Tibber ze aanbiedt, en de actietekst hoort bij één sessie.
- **Automatische selectie.** Kies je in de app "Automatische selectie", dan slaat Tibber `00000000-0000-0000-0000-000000000000` op als `preferredVehicleId` en herkent het de auto zelf. De select toont en kiest die stand als *Automatische selectie*.
- **Wijziging buiten HA.** Verandert de gekozen auto zonder dat deze integratie hem schreef (in de app, of door Tibber zelf), dan komt er een waarschuwing in de log met de oude en nieuwe auto. Het tijdstip is dan naast de laadsessies te leggen.
- **Interval** voor het teruglezen staat standaard op 15 minuten en is via de opties in te stellen (5 tot 240 minuten). Lezen maakt geen nieuw laadplan.

## Installeren

Via een HACS-compatibele store: voeg `https://github.com/jelger12/ha-tibber-app` toe als custom repository (categorie *integration*) en installeer **Tibber app**. Of handmatig: kopieer `custom_components/tibber_app` naar `/config/custom_components/tibber_app`.

Herstart daarna Home Assistant en voeg de integratie toe via Instellingen → Apparaten en diensten → Integratie toevoegen → **Tibber app**.

## Diagnose

De actie `tibber_app.debug_query` (alleen voor beheerders) voert een **alleen-lezen** GraphQL-query uit en geeft het antwoord terug. Mutaties worden geweigerd. Bij een mislukte schrijfactie komt de volledige Tibber-fout in de log.

## Tests

```bash
pip install -r requirements_test.txt
pytest
```
