# studyblock

Blokkeert YouTube (en later andere sites) in Firefox op Ubuntu. Ontgrendelen kan alleen
door je QR-code voor de webcam te houden: dezelfde code die beneden ligt voor Foqos.

## Installeren

```bash
cd studyblock
sudo ./install.sh
sudo studyblock init              # scan je bestaande Foqos-QR-code met de webcam
# of
sudo studyblock init --generate   # maakt ~/studyblock-qr.png: print hem, scan hem ook in Foqos, verwijder het bestand
```

## Gebruik

```bash
studyblock lock      # blokkeren starten
studyblock unlock    # webcam opent; houd je QR-code ervoor
studyblock status
studyblock stats     # vandaag, deze week, streak, grafiekje van 7 dagen
studyblock stats --plot   # echte grafieken (PNG)
```

## Hoe het werkt

- Een root-service (`systemctl status studyblock`) beheert:
  - `/etc/hosts`: youtube.com, www., m., music., youtu.be, … → 0.0.0.0
  - `/etc/firefox/policies/policies.json`: DNS-over-HTTPS staat vergrendeld uit (anders
    zou Firefox `/etc/hosts` negeren), Firefox onthoudt DNS maar 5 seconden, en de
    studyblock-extensie wordt geforceerd geïnstalleerd.
- De Firefox-extensie vraagt elke 2 seconden aan de service of je geblokkeerd bent en
  blokkeert meteen, ook tabbladen die al openstaan. Geen herstart van Firefox nodig.
- Elke 20 seconden zet de service alles terug als je eraan geprutst hebt.
- In `/etc/studyblock/config.json` staat alleen een hash van je code, geen kopie
  (alleen leesbaar voor root).
- Sessies worden gelogd in `/var/lib/studyblock/sessions.jsonl` (bron voor `stats`).

## Grafieken

```bash
studyblock stats --plot             # maakt ~/studyblock-stats.png en opent hem
studyblock stats --plot --days 14   # andere periode
```

Je ziet je focustijd per dag (gekleurd per toestel waarmee je de sessie startte),
per week, en op welke uren van de dag je het meest focust.

## Firefox-extensie (geen herstart meer nodig)

Staat er een ondertekende `.xpi` in `dist/`, dan installeert `install.sh` hem automatisch
en kun je de stappen hieronder overslaan. Herstart Firefox daarna één keer.

De map `firefox-extension/` bevat een kleine extensie die meteen blokkeert en
deblokkeert. Firefox installeert alleen extensies die Mozilla ondertekend heeft. Dat is
gratis en automatisch, en de extensie wordt daarbij **niet** openbaar gepubliceerd.

### Eenmalig: extensie ondertekenen
1. Maak een account op addons.mozilla.org en vraag je API-sleutels aan op
   https://addons.mozilla.org/developers/addon/api/key/ (je krijgt een "JWT issuer" en een "JWT secret").
2. Onderteken de extensie (vereist Node.js: `sudo apt install nodejs npm`):
   ```bash
   cd firefox-extension
   npx web-ext sign --channel=unlisted --api-key=JOUW_ISSUER --api-secret=JOUW_SECRET
   ```
   Na een minuutje staat er een `.xpi` in `web-ext-artifacts/`.
3. Installeer hem:
   ```bash
   sudo studyblock install-extension web-ext-artifacts/*.xpi
   ```
4. Herstart Firefox **één keer**. In `about:addons` staat dan "studyblock". Die kun je
   niet uitzetten of verwijderen, ook niet in privévensters.

## Foqos-integratie (iPhone/iPad via Opdrachten)

Foqos heeft acties in de Opdrachten-app (Shortcuts): **Start Foqos Profile**,
**Stop Foqos Profile** en **Check if Foqos Session is Active**. studyblock heeft een
kleine HTTP-koppeling op je thuisnetwerk. Samen geeft dat:

- één opdracht die Foqos **en** je laptop blokkeert, en die sessie meetelt in je grafieken;
- één opdracht die beneden je QR-code scant en daarmee je laptop deblokkeert.

**Gegevens opvragen (op de laptop):**
```bash
sudo systemctl restart studyblock   # nodig na een update
sudo studyblock phone-setup         # toont URL en token
```

### Opdracht 1: "Studeren" (start alles)
1. **Start Foqos Profile** → kies je profiel.
2. **Get Contents of URL** (zoek op "URL"):
   - URL: `http://<laptopnaam>.local:8765/lock`
   - Methode: **POST**, Request Body: **JSON**
   - velden: `token` = je token, `source` = `iphone` (of `ipad`)
3. **Get Dictionary Value** → sleutel `msg` → **Show Notification**.
4. Optioneel, om ook je iPad te blokkeren: **Zet focus aan** → "Studeren". Op je iPad maak
   je dan een automatisering: Focus "Studeren" → **Bij inschakelen** → **Voer onmiddellijk uit**
   → **Start Foqos Profile**.

### Opdracht 2: "Alles deblokkeren" (voer je beneden bij de QR-code uit)
1. **Scan QR or Barcode** (zoek op "Scan").
2. **Get Contents of URL**: `http://<laptopnaam>.local:8765/unlock`, POST, JSON met
   `token` = je token, `code` = **QR/Barcode** (de variabele uit stap 1), `source` = `iphone`.
3. **Get Dictionary Value** `msg` → **Show Notification**.
4. Foqos zelf ontgrendel je door ook in Foqos te scannen (op iPhone en iPad).

### Goed om te weten
- iPhone en laptop moeten op hetzelfde wifi-netwerk zitten. Werkt `.local` niet, gebruik
  dan het IP-adres van `phone-setup`.
- De iPhone vraagt de eerste keer om toegang tot het lokale netwerk: dat moet je toestaan.
- Ontgrendelen vereist altijd de gescande code. Het token alleen kan je laptop dus alleen
  **blokkeren**, niet deblokkeren.

## Android (Lock + studyblock)

Voor Android is er een fork van de open-source blocker Lock. Die voegt QR-codes en
barcodes toe als sleutel, naast NFC-tags, en een koppeling met je laptop: een sessie starten
blokkeert ook je laptop, en stoppen met je QR-code deblokkeert hem.
Koppelen: voer `sudo studyblock phone-setup` uit, tik in de app op het QR-icoon en scan de code
in de terminal.

## Meer sites blokkeren

Pas als root `"sites"` aan in `/etc/studyblock/config.json`, bv.
`["youtube.com", "youtu.be", "youtube-nocookie.com", "reddit.com", "instagram.com"]`.
Binnen 20 seconden is het actief.

## Moeilijk omzeilbaar maken (doe dit pas als de test goed werkt)

Met sudo kun je de service gewoon stoppen. Daarom:

1. Maak een apart admin-account met een lang, willekeurig wachtwoord. Schrijf dat op
   en leg het beneden bij je QR-code.
2. Haal je eigen account uit de sudo-groep: `sudo deluser $USER sudo` (log daarna opnieuw in).

## Beperkingen

- Zonder de extensie werkt alleen `/etc/hosts`: een tabblad met YouTube dat al openstaat, blijft dan werken tot je het herlaadt.
- Andere browsers worden alleen via `/etc/hosts` geblokkeerd, en dat werkt niet als die browser zelf DNS-over-HTTPS gebruikt.
- Voor gewone barcodes (geen QR) is `python3-pyzbar` nodig; install.sh probeert dat te installeren.

## Verwijderen

```bash
sudo ./uninstall.sh   # werkt alleen als je niet geblokkeerd bent
```
