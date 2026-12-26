# Datenquellen für Zahlen und Registerwerte (Stand 2026-10-27)

Ergebnis einer Websuche. **Nichts davon ist importiert.** Jede Quelle braucht vor der Übernahme eine Lizenzprüfung
(Registerregel: Quelle, Lizenz und Evidenzgrad je Wert; keine erfundenen Zahlen). Die Angaben zu Lizenzen stammen aus
Suchergebnissen und sind nicht an den Originalseiten geprüft.

| Quelle | Inhalt | Lizenz (laut Suche) | Nutzbar für | Vorbehalt |
|---|---|---|---|---|
| FAO ECOCROP (heute über GAEZ erreichbar) | Min/Max für Temperatur, Niederschlag, Boden-pH, Licht, Photoperiode für rund 2.500 Arten | unklar; Seite sagt „open access“, Datenbank 2015 eingestellt, zeitweise nicht erreichbar | Kultur: Temperaturgrenzen, Tageslängen-Reaktion, Frostempfindlichkeit | Lizenztext auf der GAEZ-Seite prüfen; keine Wachstumsdauer-Spalte gefunden; Gartenbau-Hydroponik nicht abgedeckt |
| OpenFarm (eingestellt April 2025), Code MIT | Anbauleitfäden: Aussaat, Abstand, Sonne, Mischkultur | Code MIT; Datenlizenz unklar (CC-BY oder CC0 je nach Quelle) | Kultur: Mischkultur-Regeln, Abstände, Aussaatzeiten | Gerettete Kopie (rund 340 Kulturen, laut einem Forenbeitrag CC0) nicht geprüft: Repository und LICENSE-Datei ansehen |
| Open Controlled Environment Agriculture Data Standard (OCEADS) | Datenschema für Nährlösungsprotokolle (EC in mS/cm, pH, TDS, Temperatur) mit Zyklus-ID und Zeitstempel | offener Standard | Schema für den Export von Messreihen, Vergleich mit unserem Datenmodell | Enthält keine Zielwerte je Kultur |
| Universitäts-Beratung (Cornell CEA, Michigan State, Missouri Extension) | Salat: pH 5,5–6,0, EC ca. 1,5, DLI 12–17, PPFD 250–350 (Einzelwerte aus verschiedenen Papieren) | Veröffentlichungen, keine Datenlizenz | Registerwerte mit Quelle und Evidenzgrad „Beratung“ | Einzelne Werte von Hand mit Zitat eintragen; Cornell-Handbuch im Original prüfen; Zahlen gelten für Salat, nicht für Tomaten |
| Open-Meteo | Wetter, Globalstrahlung, Vorhersage per API | Daten CC BY 4.0 (Namensnennung nötig), Code AGPLv3; kommerzielle Nutzung anfragen; über 10.000 Abrufe am Tag melden | Schnittstelle Strahlungsvorhersage | Namensnennung in der Oberfläche; nicht kommerziell frei |
| pvlib-python | Sonnenstand, Perez-Transposition, Einstrahlung auf geneigte Flächen | BSD-3-Clause | Modul K und L (Strahlung, Verschattung), statt Eigenbau | Neue Abhängigkeit: OSV-Scan, HA-Installierbarkeit (numpy/pandas) prüfen; Versionsstand uneinheitlich (0.12 bis 0.15) |
| Solar Keymark (Prüfzertifikate der Kollektoren) | η0, a1, a2, Winkelkorrekturen je Kollektormodell | Zertifikate sind öffentliche PDFs; Lizenz der Datenbank nicht gefunden | Kollektorparameter in Modul L | Werte je Modell von Hand mit Zertifikatsnummer eintragen; Brutto- oder Aperturfläche beachten |
| Eigene frühere Projekte (Kollektor, Solar, Wärmebedarf, Speicher) | Kollektor-, Perez- und Speichermodelle | eigene Projekte | Modul L Rechenkern | Übernommen und angepasst |

## Übernahme (2026-10-26)

Auftrag: alle Quellen übernehmen, bei Widersprüchen recherchieren und verbessern. Ergebnis (Registerversion `offline-1`,
Datei `core/registry/offline/registry.json`, erzeugt aus geprüften Einzelwerten; jede Zahl hat Quelle, Lizenzstatus und
Prüfmarken):

| Quelle | Übernommen | Stand |
|---|---|---|
| Beratungsquellen (Cornell, MSU, Missouri, Purdue, Ohio State, Iowa State, Oklahoma State, Arizona, HortScience, Hort Americas, SARE) | pH, EC, DLI, PPFD für Salat, Basilikum, Tomate, Erdbeere als Quellwerte nebeneinander; daraus 11 Registerwerte mit Begründung | Lizenzstatus „ungeklärt“ (Veröffentlichungen, nur Zahlen mit Zitat). Das Originaldokument war bei Cornell, MSU und Missouri nicht lesbar (PDF binär, Missouri antwortet 403); diese Werte stammen aus Suchzusammenfassungen und tragen die Marke „nicht abschließend prüfbar“ |
| OpenFarm, gerettete Kopie (CC0, 340 Datensätze) | Pflanzenhöhe der vier Kulturen als Quellwert (nicht als Slot-Wuchshöhe) | CC0 laut LICENSE-Datei des Repositorys; die Daten sind laut README durch Nutzerbearbeitung verschlechtert. Tomate 10 bis 300 cm in einem Datensatz: als **widersprüchlich** markiert und mit Beratungswerten (bestimmt 0,6 bis 1,2 m, unbestimmt 1,8 bis 3,0 m) verbessert |
| FAO ECOCROP | nichts | Die FAO-Seite nennt keine Lizenz oder Nutzungsbedingungen und sagt, die Datenbank sei 2015 eingestellt worden; ohne geklärte Lizenz nicht übernommen |
| OCEADS | nichts | Nur ein Schema, keine Zielwerte; später als Exportformat prüfen |
| Open-Meteo | Adapter `core/open_meteo.py` (`IrradianceForecastSource`) mit Azimut-Umrechnung, Lückenbehandlung und Namensnennung | Datenlizenz CC BY 4.0, Beispieltext „Weather data by Open-Meteo.com“ mit Link; Open-Meteo rechnet mit festem Albedo 20 Prozent und isotropem Himmel (steht in den Annahmen). Noch nicht angeschlossen: kein Modul ruft die Vorhersage ab, und der Netzaufruf darf nicht in der Ereignisschleife laufen |
| Open-Meteo Archiv (ERA5) | Adapter `OpenMeteoArchive` (Stufe W3-F2): Tagesminimum und -mittel der letzten 10 Jahre für das Klimamittel der Klimaprüfung, ein Abruf höchstens alle 30 Tage | Datenlizenz CC BY 4.0 wie oben, Namensnennung in der Klima-Karte; gespeichert werden nur die Tageswerte, nie die Koordinaten |
| pvlib | nichts | Bewusst nicht als Abhängigkeit: Open-Meteo liefert die Einstrahlung auf der geneigten Fläche schon fertig (`global_tilted_irradiance`, `tilt`, `azimuth`), und Sonnenstand und Perez-Rechnung liegen in den eigenen früheren Projekten. pvlib zöge numpy, pandas und scipy auf die produktive HA |
| Solar Keymark | nichts | Die Werte gelten je Kollektormodell; ohne dein Modell trage ich keine ein |

### Widersprüche und wie sie gelöst wurden

- **Salat, EC:** Cornell nennt „about 1.5 mhos/cm2“ (Einheit offensichtlich entstellt), SARE nennt 1,4 bis 1,8 mS/cm. Die Einheit wurde über diese Übereinstimmung als mS/cm gelesen; Registerwert 1,4 bis 1,8.
- **Salat, DLI:** Cornell 13 bis 14, Purdue 15 bis 17, MSU Minimum 12 und Optimum 17, Tomaten-ähnliche Werte ausgeschlossen. Registerwert 13 bis 17; über 17 wird Spitzenbrand (Tipburn) berichtet.
- **Tomate, EC:** Oklahoma State 2,0 bis 4,0 (je nach Stadium) gegen eine Studie mit 0,8 bis 1,6 (Ein-Trieb-System, besonders niedrige Salzgehalte). Die Studie ist kein Richtwert und wurde nicht übernommen.
- **Erdbeere, EC:** Arizona etwa 1,0 (spülen über 1,2) gegen neuere Angaben von 1,8 bis 2,5 in der Fruchtphase. Beide Seiten widersprechen sich; **kein Registerwert**, Quellwert mit Marke „widersprüchlich“. Bleibt unbekannt, bis eine belastbare Quelle den Unterschied klärt.
- **Basilikum, pH:** Ohio State 5,5 bis 6,5 üblich, Iowa State Optimum 5,5 (toleriert 4,5 bis 6,5). Registerwert 5,5 bis 6,5, das untere Ende ist zu bevorzugen.
- **Tomate, Pflanzenhöhe:** siehe OpenFarm oben. Die nutzbare Wuchshöhe hängt von Sorte und Erziehung ab (Ausgeizen, Herunterlassen) und bleibt am Kulturdatensatz leer, bis du sie setzt.

## Empfehlung

1. **Kulturdaten:** Einzelwerte mit Quelle von Hand in die Registerdatei übernehmen (Salat, Basilikum, Tomate aus den
   Beratungsquellen); ECOCROP erst nach Klärung der Lizenz als Massenquelle für Temperatur und Photoperiode.
2. **Strahlung und Verschattung (K, L):** pvlib prüfen (BSD, gut gepflegt) statt eigene Sonnenstands- und Perez-Rechnung;
   vorher OSV-Scan und Installationstest auf der HA.
3. **Wetter:** Open-Meteo hat schon einen Adapter-Platz (Schnittstelle Strahlungsvorhersage); CC-BY-Namensnennung ergänzen.
4. **Kollektor:** Parameter aus dem Prüfzertifikat des tatsächlich verbauten Modells.

Quellen: [ECOCROP bei der FAO](https://www.fao.org/land-water/resources/tools/databases/ecocrop/en),
[Ecocrop (Wikipedia)](https://en.wikipedia.org/wiki/Ecocrop),
[OpenFarm-Rettung (Forum)](https://growingfruit.org/t/openfarms-crop-data-restored-in-website/81182),
[OCEADS](https://veydrin.codeberg.page/protocols/oceads),
[Cornell CEA, Blattgemüse 2016](https://cea.cals.cornell.edu/files/2019/06/GPNOctober2016_LeafyGreens.pdf),
[Michigan State, Urban Ag](https://www.canr.msu.edu/floriculture/uploads/files/Urban-Ag-Series-Part-2.pdf),
[Missouri Extension](https://extension.missouri.edu/media/wysiwyg/Extensiondata/Pub/pdf/agguides/hort/g06987.pdf),
[Open-Meteo Lizenz](https://open-meteo.com/en/licence),
[pvlib-python](https://pypi.python.org/pypi/pvlib).

## Übernahme Stufe P1 (2026-10-26, Registerversion `offline-3`)

Grundlage: drei Recherchen vom 2026-10-26 (Namen und Sorten, Kulturwerte, Bedarf und Saison), jeder Wert mit wörtlichem Zitat, URL,
Lizenz und Evidenz. Übernommen nach der bisherigen Praxis: **geklärte Lizenz** frei, sonst nur **einzelne Werte mit Quelle und
Prüfmarken**, kein Massenimport aus Quellen mit ungeklärter Lizenz. Lange Zitate aus Quellen mit „alle Rechte vorbehalten“ oder ND-Lizenz
stehen nicht im Register, nur kurze eigene Hinweise. Lizenztext und -URL stehen jetzt an jeder Quelle (`license_note`, `license_url`).

| Quelle | Übernommen | Lizenz (an der Quelle geprüft) |
|---|---|---|
| Wikidata (SPARQL) | wissenschaftlicher Name, deutsche und englische Trivialnamen, frühere Namen von 34 Kulturen; Gruppe, wo „hat Verwendung“ eindeutig ist | CC0, geklärt |
| BMEL-Statistik Tab. 4040500/4040800 („Quelle: BLE (624)“) | Pro-Kopf-Verbrauch 2024/25 (Tomate 27,6; Gurke 8,5; Kopf- und Eisbergsalat 2,13; Spinat 1,17; Erdbeere 3,28 kg je Kopf und Jahr), 2023/24 als zweiter Quellwert; Bohnen 2,04 kg nur als Quellwert (Zuordnung zu *Phaseolus vulgaris* ist eine Annahme) | geklärt: unentgeltliche Verbreitung mit Quellenangabe erwünscht, **gewerbliche Nutzung nicht gestattet** (Frage an den Eigentümer) |
| BLE-Pressemitteilungen, BZfE-Seiten | einzelne Fakten: Tomate 27,4 kg (2023/24, Widerspruch zur korrigierten Tabelle), Erntemonate im geschützten Anbau (Tomate, Gurke, Salate) und Freiland (Gurke, Salat, Basilikum, Erdbeere), Paprika März bis November | CC BY-NC-ND 4.0, geklärt; nur Fakten mit Quellenangabe |
| DGE | Portion Obst/Gemüse 110 g (gewählter Registerwert, deutsche Konvention) | keine Lizenzangabe, ungeklärt; einzelner Wert |
| NHS | Portion 80 g (Quellwert, Marke „abweichend“) | Open Government Licence v3.0, geklärt |
| US-FDA RACC (21 CFR 101.12) | Referenzmengen 140 g Obst, 85 g Gemüse, 4 g Kräuter (Petersilie; Basilikum als Annahme) | gemeinfrei, geklärt |
| USDA FoodData Central | Stückgewichte Tomate 123 g, Kirschtomate 17 g, Erdbeere 12 g, Gurke 301 g, Paprika 119/164 g, Kopfsalat 163 g, Eisberg 539 g, Romana 626 g | CC0, geklärt |
| CC-BY-Studien (Park 2023, Lanoue 2021, Walters/Lopez 2021, Puccinelli 2025) | Dunkelphase Erdbeere 8 h, Mini-Gurke (Anzucht 20 d, bis Ernte 19 d, Ertrag 13,3 kg, 81,5 g, EC 2,8, Dunkelphase 0 bis 8 h), Petersilie (35 d, 28 d, pH 6,0, EC 1,56), Basilikum (16 h und 24 h Licht gleich) | CC BY 4.0, geklärt |
| Journal of Extension 2024, J. Amer. Pomological Soc. 2026, CFIA | Sortenmerkmale ('Cabrillo', 'Albion', 'San Andreas') | CC BY-NC-SA / CC BY-NC / Canada.ca (nicht kommerziell), geklärt |
| US-Beratung (UF/IFAS CV268, CV247, Bericht 98-11, Kräuter 2001; UConn; Kentucky; Ohio State indoorberry; SARE; UGA; Purdue), HortTechnology 2004, Hort Americas, Greenhouse Grower | Einzelwerte: Ertrag, Stückgewicht, Phasendauern, Erntebeginn, Erntedauer, pH, EC, DLI; Pflegeregeln als Text ohne Intervall | ungeklärt (Copyright-Vermerk oder nichts); einzelne Werte mit Quelle, Marken |
| Sortenquellen (UC Master Gardeners, Univ. Delaware, Arenenberg, Steiermark 2016/17 und 2026, Mississippi State, UF/IFAS News, NASA, Purdue HO-310-W, Rijk Zwaan, Johnny's, Enza Zaden) | Sortennamen mit Blühverhalten, Wuchsform und Eignung für erdlose Kultur, je mit Quelle | ungeklärt; nur Name plus Merkmal (Tatsachen), keine Erträge aus Tabellen |

**Nicht übernommen:** Trockenmassen der 24 Purdue-Salatsorten und die Stellagen-Erträge (kg je laufender Meter) der Steiermark-Versuche
(Tabellenwerte aus Quellen mit ungeklärter Lizenz; die Sortennamen mit „im Versuch angebaut“ sind übernommen); Werte für „Mentha spp.“
(keiner Kultur eindeutig zuzuordnen) und die Sammelposition „anderer Salat“; die NASA-Zwergpaprika (Art nicht belegt); Flächenerträge
ohne Bestandsdichte; der BZfE-Saisonkalender (Nutzung nur mit Zustimmung); der Thünen-Steckbrief (nicht abrufbar); Erdbeer-Monate mit
unklarem Bezug („Mai/Juni bis August/September“); Kräuterwerte aus dem OCR-gestörten Tabellenteil.

**Registerwerte nur bei einer Quelle oder übereinstimmenden Quellen.** Widersprüche bleiben sichtbar ohne gewählten Wert:
- **Erdbeere, EC:** niedrig (Ohio State, SARE etwa 1,0; Ohio State vermutlich nicht unabhängig von Arizona) gegen Park 2023 (1,72 bis 2,37,
  Betriebswert). Weiter kein Registerwert.
- **Erdbeere, DLI:** Registerwert 17 bis 20 (Hort Americas) bleibt; Ohio State und SARE nennen ein Optimum von 20 bis 25 (Quellwerte mit
  Marke „abweichend“).
- **Gurke, Ertrag, Erntedauer, Stückgewicht:** hängen von Typ und System ab (Schlangengurke gegen Mini-Gurke, US-Gurke); kein Registerwert.
- **Tomate, Pro-Kopf 2023/24:** 27,55 kg (korrigierte Tabelle) gegen 27,4 kg (Pressemitteilung), beide Marke „widersprüchlich“; gewählt ist
  2024/25. **Tomate, Erntemonate:** BZfE März bis Dezember gegen BLE März/April bis November; Registerwert ist die Vereinigung (3 bis 12).
- **Erdbeersorten 'San Andreas' und 'Monterey':** UC/Delaware/APS tagneutral, CFIA „fully everbearing“, Arizona (nicht mehr prüfbar)
  „strong long-day“: Merkmal tagneutral mit Kennzeichen „Quellen widersprechen sich“.

**Korrekturen an früheren Versionen:** Die Cornell-Werte für Salat (pH, EC, DLI) sind jetzt am Original geprüft (Marke „an der Quelle
geprüft“ statt „nicht abschließend prüfbar“; DLI 13 bis 14 gilt ohne, 17 mit Luftbewegung). Die Untergrenze 1,8 m für unbestimmte Tomaten
hatte keine Quelle (Oregon State nennt nur „bis 10 Fuß oder mehr“) und ist entfernt. 'UF Micro Tom' heißt 'Micro Tom' (wie bei UF/IFAS);
'Looseleaf', 'Romaine' und 'Thai Basil' sind Typen, keine Sorten (Notiz an der Sorte, IDs bleiben).

**Erntemonate:** nur aus Angaben zum geschützten Anbau (Tomate 3 bis 12, Gurke 3 bis 10, Paprika 3 bis 11 mit Marke, Salat 3 bis 12 aus
geschütztem Frühjahr/Herbst plus Freiland). Wo es nur Freiland-Monate gibt (Erdbeere, Basilikum), bleibt die Erntezeit unbekannt und alle
Monate wählbar. Für beheizte Gewächshäuser gibt es keine belegte Trennung; laut BZfE ist ganzjährige Tomatenproduktion mit Heizung
möglich.

**Pro-Kopf-Werte sind Verbrauch, nicht Verzehr** (enthalten Verarbeitung, Futter, Verluste; bei Tomaten auch Ketchup und Mark). Das Panel
sagt das beim Vorschlag; für Tomaten und Erdbeeren ist der Portionsrechner der bessere Weg.

## Übernahme Stufe R-int (2026-10-27, Registerversion `offline-5`)

Grundlage: drei Recherchen vom 2026-10-26 für den Anbau-Assistenten (`assistant_core4`: Erdbeere, Tomate, Gurke, Schnittlauch, 129
Einträge; `assistant_all`: die übrigen 30 Registerkulturen, 505 Einträge; `bmel_names`: BMEL-Pro-Kopf-Verbrauch, botanische Namen,
Portionen, 244 Einträge), jeder Wert mit wörtlichem Zitat, URL, Lizenz und Evidenz. Erzeugt mit einem wiederholbaren Bauskript aus
`offline-4`. Ergebnis: 125 Quellen (59 neu), 656 Quellwerte (520 neu), 197 Registerwerte (136 neu), 96 Sorten (18 neu), 264
Merkmale mit Quelle, 40 Pflegeregeln (26 neu, 8 mit belegtem Intervall). Entscheidungen dazu: `docs/BACKLOG.md`, Nummern 71 bis 85.

**Wie übernommen:** wie in Stufe P1. Zahlen nur als Quellwerte mit Quelle, Lizenz, Evidenz und Prüfmarken; Registerwerte nur bei
einer Quelle oder übereinstimmenden Quellen (bei mehreren der gemeinsame Bereich), Widersprüche bleiben ohne gewählten Wert
sichtbar. Auswahlangaben (Vermehrung, Anbausystem mit Bewertung, Rankhilfe, Lebensdauer, Ernteweise, Bestäubung, Sortenempfehlung)
sind Merkmale der Kultur, je mit Quelle und Evidenz. Abgeleitete Werte (Umrechnung von kg je Meter in kg je Pflanze, Wochen aus
Kalenderwochen) tragen die Marke „nicht abschließend prüfbar“. Zitate aus Quellen mit „alle Rechte vorbehalten“ oder
„Weitergabe nur mit Genehmigung“ (Yara, CropKing, Johnny's-Merkblätter, Tilth Alliance, DLR) stehen nicht im Register, nur
eigene kurze Hinweise und einzelne Werte mit Quellenangabe (Eigentümer-Entscheidung „Einzelwerte aus Quellen ohne Lizenzangabe“,
Entscheidung 37).

| Quelle | Übernommen | Lizenz |
|---|---|---|
| BMEL-Statistik Tab. 4040500 und 4040800 (Statistisches Jahrbuch 2025, Tab. 175 und 180) | Pro-Kopf-Verbrauch 2020/21 bis 2024/25 für Tomate, Gurke, Spinat, Zwiebel, Erdbeere, Kopf- und Eisbergsalat, Bohnen (Bohnen nur Quellwert); Registerwert Zwiebel 2024/25 | Nutzungsbedingungen der BMEL-Statistik, siehe unten |
| GRIN Taxonomy (USDA ARS) | Prüfung der gültigen Namen (Rosmarin, Rauke, Schmalblättriger Doppelsame, Grünkohl, Pak Choi, Radieschen, Pfefferminze), deutsche und englische Trivialnamen | ungeklärt (nur „Cite as“, Werk einer US-Behörde) |
| Catalogue of Life COL26.10 (World Plants) | Zweitmeinung zu den Namen | CC BY, geklärt |
| NHS, US-FDA RACC (21 CFR 101.12), DGE | Portionen: 30 g für scharfe Paprika und Frühlingszwiebel, 100 g zubereiteter Salat, NHS-Kochportionen; DGE 110 g und RACC 4 g für alle Kulturen ohne Portion | NHS OGL v3.0, RACC gemeinfrei; DGE ungeklärt |
| Landesanstalten (LWG Bayern Merkblätter 1151, 2103, 2110, 2166, 3182; LfULG Sachsen; DLR Rheinhessen-Nahe-Hunsrück; Land Steiermark; BBZ Arenenberg) | Sortenempfehlungen, Vermehrung, Pflege (Ausgeizen nur unbestimmt wachsender Tomaten, Entblättern, Köpfen), Ertragsjahre, Teilung, Treiben, Temperaturen, Erträge je Fläche, Sortenwerte (Ertrag, Stückgewicht, Erntedauer) | ungeklärt; DLR „Weitergabe nur mit Genehmigung“ (nur Einzelwerte) |
| US-Beratung (UF/IFAS CV216, CV268, Blog St. Lucie; Oregon State EM 9456, EM 9457; Utah State; Wisconsin; UGA B1170, C963; NCAT ATTRA; Purdue; Alberta) | pH (Tomate, an der Quelle gelesen), Anbausysteme mit Bewertung, Pflanzen je Eimer, Anzucht- und Erntetage, Folgesaat, Abstände, Lebensdauer | ungeklärt (Copyright-Vermerk oder nichts) |
| Studien (Lanoue 2019, Walters/Lopez 2021, Oliveira 2024, Silva 2018, Bonasia 2017 – CC BY; Stapleton/Hochmuth 2001, Broome 2008, Teliban 2020, Jakše 2018, Paradjikovic 2007, Arguedas 2017, Albright 2005, da Silva 2023) | Dunkelphase Tomate (mindestens 6 h), Tage, Erträge, Turm- und NFT-Eignung, Pflegeintervalle | CC BY geklärt, sonst ungeklärt |
| Händler und Züchter (Johnny's Selected Seeds, Yara, CropKing, meine ernte) | Sortenmerkmale („Hydroponic Performer“), Tage, Samen je Zelle, Pflanzen je Eimer, Pflegeintervalle (Paprika, Aubergine), Dünger-EC Erdbeere (Topfkultur) | ungeklärt oder „alle Rechte vorbehalten“ (nur Einzelwerte) |
| Statistisches Bundesamt, Gemüseerhebung 2022 | Erträge je Fläche (Freiland und unter Glas) | geklärt: Vervielfältigung mit Quellenangabe gestattet |
| FAO EcoCrop (Kopie OpenCLIM/ecocrop) | Lebensdauer, Mindest- und Absterbetemperaturen (Feldkultur) | ungeklärt (Lizenz der FAO-Werte nicht geprüft); nur einzelne Spalten |
| USDA FoodData Central | Stückgewichte weiterer Kulturen | CC0, geklärt |

**BMEL-Daten stehen nicht unter der Lizenz der Software.** Die Nutzungsbedingungen der BMEL-Statistik (<https://www.bmel-statistik.de/impressum>)
erlauben die nicht gewerbliche Vervielfältigung und unentgeltliche Verbreitung, auch auszugsweise, mit Quellenangabe; eine
gewerbliche Nutzung ist nicht gestattet. Pflicht-Quellenangabe (steht unter beiden Tabellen und an der Quelle im Register): „Quelle:
BLE (624).“ Veröffentlicht unter BMEL-Statistik.de, Tabellen 4040500 und 4040800; Herausgeber ist das Bundesministerium für
Landwirtschaft, Ernährung und Heimat. Wer die Software gewerblich weitergibt, muss diese Werte entfernen. Verbrauch ist nicht Verzehr
(Verarbeitung, Futter und Verluste zählen mit).

**Nicht übernommen:**
- BMEL: Sammelzeilen (Grünkohl steht nur in „Blumen-, Grünkohl, Broccoli“, Feldsalat und Rauke in „anderer Salat“, Radieschen im
  sonstigen Gemüse; ein Gruppenwert ist nie der Wert einer Kultur), Arten außerhalb des Registers, Summen, die Reihen ab 2012/13.
- Turmwerte „4 Pflanzen je Stapeltopf“ (UF/IFAS 2001, SARE) als Pflanzen je Platz: die Quellen zählen je Topf, nicht je
  Pflanzplatz; die Angabe steht im Merkmal „Turm“ (Entscheidung 76).
- Kulturdauer und Bestandsdichten aus EcoCrop und den Studien (Feldkultur oder Fläche statt Platz), die Dauer Pflanzung bis
  Kulturende bei Paprika, Pflanzen je Zelle nach dem Vereinzeln.
- Yara: Substrat-EC-Grenzen (Alarmgrenzen der Topfkultur, kein Zielbereich) und das Bewässerungsschema; UF/IFAS CV216: Nährstoffe
  je Stadium in ppm; FiBL: Tage von der Blüte bis zur Ernte; Ertrag 'Delizz' als Beerenzahl; Pflanzen je Haushalt (Schnittlauch,
  Haushaltsgröße nicht genannt); Gewächshaus-Heizklassen und Bewässerung (für alle Kulturen, kein Kulturwert).
- Pflanzfenster und Saatzeiten in Worten (Garten, „Ende Juli/Anfang August“); Erntemonate nur aus dem Garten (Erdbeere remontierend
  Juni bis Oktober, Schnittlauch April bis November) bleiben Quellwerte ohne Registerwert (Regel der Stufe P1).
- Namen ohne Quelle oder mehrdeutig: „Rucola“, „Wilde Rauke“, „Chinakohl“, das schlichte „kale“, „Zier-Kohl“.

**Widersprüche und Entscheidungen:**
- **Tomate, pH:** 5,8 bis 6,2 (UF/IFAS CV216, gelesen) ersetzt 6,0 bis 6,5 (Oklahoma State, nur Suchzusammenfassung, bleibt Quellwert
  „abweichend“).
- **Tomate, Anzucht:** 35 bis 42 Tage mit Zusatzlicht (Alberta) gegen etwa 61 Tage Heimanzucht (LWG): kein Registerwert.
- **Erdbeere, EC:** weiter kein Registerwert; der Hofversuch SARE FNC20-1222 (0,8 bis 0,9) stützt die niedrige Seite, Yara nennt für
  Topfkultur je nach Wassermenge 0,5 bis 2,1 (Dünger-EC ohne Wasser).
- **Erdbeere, Erntedauer:** 147 Tage (Arenenberg 2016) und 174 Tage (Steiermark 2025), beide remontierende Sorten: Registerwert 147
  bis 174 nur für immertragende Sorten; 'Elsanta' (einmal tragend) 35 Tage.
- **Gurke:** pH 5,2 bis 5,5 im Versuch auf Steinwolle (LfULG) gegen 5,5 bis 6,0 (UF): Registerwert bleibt; Erntedauer 84, 91 bis
  112 und 122 Tage: kein Registerwert; Pflanzung bis Ernte 19 Tage (Mini-Gurke mit Licht) gegen 21 bis 35 Tage (Steinwolle): bleibt.
- **Schnittlauch:** Erntebeginn 60 Tage (Garten, frühestens) gegen 120 bis 137 Tage (Erwerbsanbau im Freiland) und Umpflanzen bis
  Ernte 30 gegen 61 bis 73 Tage: kein Registerwert; Pflanzabstand junger Pflanzen (10 bis 15 cm) gegen Horste (30 bis 51 cm): keiner.
- **Rosmarin:** GRIN führt *Rosmarinus officinalis*, der Catalogue of Life *Salvia rosmarinus*; der Registername bleibt (Entscheidung
  71).
- **Grünkohl:** der frühere Name var. *acephala* ist im Sinne späterer Autoren („auct.“) gemeint; var. *acephala* DC. gehört zu
  var. *viridis*.

## Gewächshaushülle (Stufe W3-D, 2026-11-03)

Kurzer Rechercheauftrag (höchstens 2 Abrufe hintereinander je Host). Übernommen nur Zahlen, die im Original gelesen wurden
(`read_original`); Lizenz: Herstellerdatenblätter und Normtabellen, nur Einzelwerte mit Zitat (Entscheidung 37). Eine Ablehnung:
core.ac.uk antwortete mit HTTP 403 (Baptista et al. 1999), danach kein weiterer Abruf dort.

| Quelle | Übernommen | Evidenz | Vorbehalt |
|---|---|---|---|
| Palram SUNLITE Technical Guide (Händlerkopie): https://www.plastyeshop.sk/img/cms/SUNLITE_En_Technical_Guide_61353-20210511091538805.pdf | PC-Doppelsteg 4/6/8/10 mm: τ 82/80/80/79 %, U 3,8/3,5/3,3/2,9; dreischalig 16 mm: τ 76 %, U 2,3 | gelesen | τ nach ASTM D1003, Grundlage des U nicht genannt; kein zweischaliges 16 mm |
| Exolon multi UV 2/16-30 (Datenblatt Zenit): https://www.zenit.cz/public/media/Plasty/Zenit_Technicky_List_Plasty_Polykarbonat_Komurkovy_Exolon_2-16.pdf | PC 16 mm zweischalig: τ D65 77 %, U 2,8 (EN ISO 10077-2) | gelesen | Händlerdatenblatt |
| PLEXIGLAS Resist AAA SDP 16-64 (Evonik 234-30, 2015): https://www.ws-onlineshop.de/media/wysiwyg/PDFs/stegplatten/datenblatt-plexiglas-resist-aaa-sdp-16-64.pdf | PMMA 16 mm: τ D65 ca. 86 %, k 2,5 | gelesen | „Richtwerte“, Norm des k-Werts nicht genannt |
| Scheuten Float (2018): https://scheuten.com/fileadmin/documents/scheuten.com/Technische_specificaties/Basisglas/Scheuten_Float_EN_2018-01.pdf | Floatglas 4 mm: τv 91 %, Ug 5,8 (EN 410, EN 673) | gelesen | |
| Calumen Live (Saint-Gobain, 2019): https://interglas.se/images/varegrupper/termoruder/2_lags_termoruder_datablade.pdf | Isolierglas 4-16 Ar-4 PLANITHERM XN: TL 82 %, Ug 1,12 (EN 410, EN 673) | gelesen | low-e |
| Glasslines Double Glazing (2021): https://cdn.shopify.com/s/files/1/0793/9011/4107/files/Glasslines-Double-Glazing.pdf | Isolierglas 4-16 Luft-4 unbeschichtet: τ 83 %, U 2,7 | gelesen | Rechengrundlage nicht genannt |
| Ginegar SUNCOVER CLEAR C643: https://ginegar.com/default/mwdownloads/download/link/id/5 | PE-Folie 150 µm: PAR 90 % (ASTM D1003) | gelesen | 150 µm, nicht 200 µm; kein U |
| ANSI/ASAE EP406.4 (2003): https://ceac.arizona.edu/sites/default/files/ASAE%20-.pdf | Tabelle 2 Luftwechsel (Klassen, Entscheidung 144); Tabelle 1 U „single plastic“ 6,2 für die PE-Folie | gelesen | Gewächshaus-Praxiswerte; Stegplatte PC doppelwandig dort 3,2–3,6 (nicht verwendet, nur Hinweis) |
| NGMA Heat Loss Guideline: https://new.ngma.com/heat-loss/ | nichts (Stegplatte 1,0 Luftwechsel als Einzelwert; Wind-Zuschläge auf die Transmission) | gelesen | Doppelglas „0.07“ offensichtlich verdruckt |
| Virginia Tech SPES-821NP: https://www.pubs.ext.vt.edu/content/dam/pubs_ext_vt_edu/spes/spes-821/SPES-821.pdf | nichts (Lehrtabelle, Mittelwerte verschiedener Quellen) | gelesen | |
| Romero 2004 (Literaturübersicht natürliche Lüftung): https://ceac.arizona.edu/sites/default/files/natural_ventilation_literature_review.pdf | Begründung, dass der Windbeiwert c unbekannt bleibt (Entscheidung 145) | gelesen | keine Beiwerte |
| EN ISO 13370 / EN ISO 6946 / EN 12831 | λ Boden 2,0 (unbekannter Boden), R_si 0,17 (Wärmestrom nach unten), R_se 0,04, 0,34 Wh/(m³ K) | Norm nicht gelesen (wie im eigenen Planungsskript; 0,34 = ρ c_p der Luft) | |
| Privater Bauplan eines Gewächshauses (Schichtaufbau und U-Wert-Skript) | Bodenaufbau (10 Schichten), Platte 4,134 × 3,144 m, w 0,10 m | eigene Daten | Übernahme nur auf Klick |

## Zenodo-Suche (2026-11-05)

Die Spezifikation nennt Zenodo als Fundort für offene Anbaudatensätze. Abfrage über die Zenodo-API am 2026-11-05:
`q=hydroponic AND resource_type.type:dataset`, sortiert nach „mostviewed“, 62 Treffer, die ersten 25 nach Titel und Lizenz gesichtet.

Ergebnis: Die Lizenzen sind klar (meist CC BY 4.0, einige CC0), aber es sind Rohdaten einzelner Versuche (Wurzelbilder,
Phänotypisierung, Stressversuche, Sensorreihen, Aquaponik-Wasserwerte), keine Zielwerte je Kultur (pH, EC, DLI, Dauern). Nahe
dran, aber ebenfalls Versuchsdaten: 20759414 (Kopfsalat unter wechselnder Düngung, 2026) und 17794636 (zeitlicher Verlauf von
Nährstoffverhältnissen in Nährlösungen, 2025). Übernommen wird nichts; das Register bleibt bei den recherchierten Quellen.

## EMHASS und Pflanzenlampen (Stufe E1, 2026-11-05)

Recherche für die Frage, ob und wie die Lampen einer Lichtzone nach dem Strompreis verschoben werden dürfen, und für die genauen
EMHASS-Namen des Prompts. Gelesen wurden die Originale (PDF bzw. Volltext); EMHASS im Quelltext (Klon `main` 4efdaa2) und in der
Dokumentation. Übernommen werden keine Zahlen ins Register, nur Regeln (BACKLOG 198-204).

| Quelle | Übernommen | Evidenz | Vorbehalt |
|---|---|---|---|
| Currey, Lopez, Runkle: Managing Photoperiod in the Greenhouse, Purdue Extension HO-253-W (2013): https://www.extension.purdue.edu/extmedia/HO/HO-253-W.pdf | „it is actually the uninterrupted period of darkness that controls plant responses to day length“; eine Nachtunterbrechung braucht schon etwa 2 µmol m⁻² s⁻¹ für 5 min je halbe Stunde: jede Lampe in der Dunkelphase ist eine Nachtunterbrechung | gelesen (`read_original`), Beratung | betrifft tageslängenempfindliche Kulturen |
| Clausen et al.: DynaLight, ITMS-15 (2015), doi:10.2991/itms-15.2015.50, https://download.atlantis-press.com/article/25842860.pdf | Tagesziel für das DLI fest je Tag; die zusammenhängende Dunkelzeit ist eine harte Vorgabe des Gärtners; Licht im Mittel in 1,8 Abschnitte je Tag geteilt; Topfrose: „responded to the duration of light and not to the distribution of light“; 18-25 % Einsparung ohne deutlichen Qualitätsverlust | gelesen, Fachaufsatz | „some plant types may be nonsuitable for production in the irregular light environments“ |
| Kjaer, Ottosen: Acta Hort 956:373-379 (2012) | Wachstum linear zum DLI trotz unregelmäßigem Licht | Auszug gelesen | nur Auszug |
| Mäkinen et al.: Physiologia Plantarum 177(4):e70405 (2025), Preprint https://www.biorxiv.org/content/10.1101/2025.01.16.633207.full.pdf | Kopfsalat, festes Tagesmuster L6:D3:L12:D3 oder preisabhängige Intensität bei gleichem DLI: „Neither Split-Night nor Price-Based affected lettuce growth“; das Muster war jeden Tag gleich (Start 11:00) | gelesen (Preprint), Fachaufsatz | nicht von Tag zu Tag verschoben |
| Kaiser et al.: Frontiers in Science (2024), doi:10.3389/fsci.2024.1411259 | Basilikum, Pak Choi, Rucola, Spinat unverändert bei wechselnder Intensität, gleichem DLI und fester 16-h-Photoperiode | gelesen, Fachaufsatz | feste Photoperiode |
| Lanoue et al.: Front. Plant Sci. 10:1114 (2019) | Tomate: Beleuchtung länger als 18 h verursacht Blattschäden | gelesen (Zitat) | nur Hinweis, nicht übernommen |
| Mayorga-Gomez et al.: Front. Plant Sci. (2024), doi:10.3389/fpls.2024.1467443 | Kopfsalat gleicht das DLI über 1-5 Tage teilweise aus; ein Wechsel 22,5 → 7,5 mol kostete 13 % Trockenmasse | gelesen, Fachaufsatz | nur „später“ (BACKLOG 202) |
| keine Quelle | eine tolerierte Verschiebung der Startzeit von Tag zu Tag in Stunden, für keine Kultur | - | deshalb bleibt das Lichtfenster fest (BACKLOG 200) |
| EMHASS-Dokumentation v0.18.8 (`main`, 2026-11-01): https://emhass.readthedocs.io/en/latest/passing_data.html, config.html, publish_data.html, differences.html, thermal_model.html | Namen der Laufzeitparameter (gültig seit v0.11.0): `number_of_deferrable_loads`, `nominal_power_of_deferrable_loads`, `operating_hours_of_each_deferrable_load`, `operating_timesteps_of_each_deferrable_load` (nur MPC, ersetzt die Stunden ALLER Lasten), `start_timesteps_of_each_deferrable_load`, `end_timesteps_of_each_deferrable_load` (0 = keine Grenze; mit Ende 0 ignoriert EMHASS einen positiven Start), `treat_deferrable_load_as_semi_cont`, `set_deferrable_load_single_constant`, `set_deferrable_startup_penalty`, `def_current_state`; `def_availability` erst nach v0.18.8; Ergebnis `sensor.p_deferrableN` mit `deferrables_schedule`, `sensor.optim_status` | gelesen, Dokumentation und Quelltext | Version des Nutzers prüfen (der Prompt sagt es) |
| Lese-Probe einer EMHASS-v0.18.2-Instanz (2026-11-05, nur lesend) | Form der Sensoren: Zustand als Text in W, `deferrables_schedule` als Liste von `{"date": ISO, "<object id>": "<W als Text>"}`, 15-min-Schritte; `optim_status` ohne Attribute | gelesen | nur die Form, keine Entität einer echten Anlage im Code oder in Tests |
