---
title: Hydroponik-Verwaltung für Home Assistant – Anforderungen
tags:
  - hydroponik
  - home-assistant
  - anforderungen
status: Anforderungen entschieden
erstellt: 2026-10-23
aliases:
  - Hydroponik-Software
  - Hydroponics Manager
---

# Anweisung an Claude Code (zuerst lesen)

> [!important] Auftrag
> Du liest diese Datei vollständig und befolgst sie. Sie ist Spezifikation und Arbeitsanweisung zugleich. Wenn der Nutzer nur sagt „lies und befolge die Datei", ist dieser Abschnitt dein Auftrag. In diesem Abschnitt meint „du" Claude Code und „Projektinhaber" den Nutzer.

## Schritt 0 – Stand prüfen (in jeder Session)

- Gibt es im Repository noch kein Skelett (weder `CLAUDE.md` noch `docs/STATUS.md`), ist dies die erste Session. Arbeite [[#Erste Session]] ab.
- Existiert das Skelett schon, ist die erste Session erledigt. Baue nichts neu, sondern folge [[#Folgesessions]].

## Erste Session

**Ziel:** Baue in diesem Repository eine Home-Assistant-Custom-Integration (installierbar über HACS) für Hydroponik-Verwaltung nach den Anforderungen ab Abschnitt 1. **Diese Session baut nur das Skelett mit einem dünnen Durchstich (Walking Skeleton), nicht die Fachlogik.**

Vorgehen in dieser Reihenfolge:

1. **Lesen:** Lies die ganze Datei, besonders Abschnitt 2 (Leitprinzipien), 3 (Domänenmodell), 4 (Kulturen-Register), 5 (Funktionsbereiche A bis M), 6 (Aufbau in Abschnitten) und 8 (Entscheidungen). Stelle Rückfragen, wenn etwas im Code oder in der Struktur nicht eindeutig ist. Rate nicht, aber frage auch nicht ohne Not.
2. **Repository prüfen:** Ist es leer, starte aus einer etablierten HA-Integrationsvorlage, etwa `ludeeus/integration_blueprint` oder `jpawlowski/hacs.integration_blueprint` (laut Beschreibung für HA 2026.8+ und mit Devcontainer). Prüfe per Recherche Aktualität und Kompatibilität mit der aktuellen stabilen HA-Version und begründe die Wahl in zwei Sätzen. Übernimm die Vorlage als Kopie (nicht als Fork), behalte ihre Lizenzhinweise und entferne Beispielcode, der nicht gebraucht wird. Ist das Repository nicht leer, analysiere den Bestand und frage, bevor du etwas überschreibst.
3. **Name und Domain:** Verwende den Arbeitstitel aus [[#8 Entscheidungen]]. Prüfe vorher per Recherche, dass die Domain nicht mit einer Core- oder HACS-Integration kollidiert. Bei einer Kollision frage nach.
4. **Vorhandenes Material zur Solarthermie sichten:** Im VS-Code-Projekt auf diesem PC liegt bereits viel Material zur Solarthermie, das übernommen werden kann. Sichte es, bevor du Struktur und Datenmodell festlegst, und übernimm, was zu den Leitprinzipien passt (siehe [[#L Wärme und Energie (Solarthermie)]]). Findest du es nicht, frage nach dem Pfad.
5. **Register-Recherche:** Starte mit der [[#Recherchegrundlage]] des Projektinhabers (Stand 23.10.2026) und recherchiere ergänzend, ob es ein offenes Register mit klarer Lizenz gibt (siehe [[#Vor dem Eigenbau]]). Prüfe die Nutzungsbedingungen der Quellen, scrape nichts. Das Ergebnis gehört in die Zusammenfassung, die Übernahme entscheidet der Projektinhaber. Das eigene Schema bleibt in jedem Fall maßgeblich, ein externes Register wird über einen Adapter eingebunden.
6. **Struktur festlegen:** Entwirf die Modulstruktur nach Leitprinzip 2 (Kern plus je ein Modul pro Funktionsbereich A bis M) und nach [[#Abbildung in Home Assistant]]. Die Datenmodell-Schicht ist von der HA-Schicht getrennt. Ist ein Advisor aktiv, konsultiere ihn, bevor du Struktur und Datenmodell festlegst. Die Struktur muss wartbar und erweiterbar sein (Leitprinzipien 1 bis 16).
Mit zur Struktur gehört ein einheitliches Design was passend ist zu Hydroponik.
Die Dateien gehören alle in /Hydroponik mit etwaigen unterordnern. Die anderen Ordner des Workspaces sind "Spickzettel" und dürfen nur gelesen werden.
7. **Vollständiges Datenmodell:** Lege alle Objekte aus der Objekttabelle in Abschnitt 3 mit allen Feldern an, einschließlich Wärmesystem und Vertrauensnetz, und halte die [[#Modellregeln]] ein (stabile IDs, Ereignisse, Ergebnisstatus, Steuerzuständigkeit, Koordinaten). Optionale Felder bekommen einen neutralen Standard. Das Modell hat eine **Schemaversion**, nutzt feste interne Einheiten (Leitprinzip 14) und hat keine Abhängigkeit von Home Assistant.
8. **Register und Presets:** Lege das Schema für das Kulturen-Register (mit Quelle, Quellenwert, Registerwert und Prüfstatus laut [[#Datenregeln für Quellenwerte]]) und für die Presets (Gefäßtypen, Growlight-Typen, Kollektortypen, Verglasung, Saisonmodi) an, mit je einem Beispieleintrag. Fachwerte bleiben „nicht gesetzt". Lege den Register-Prüfer als Stub mit den Testfällen aus der Recherchegrundlage an. Die Startkulturen werden in einer eigenen Session mit Quellen befüllt.
9. **Modul-Skelette:** Pro Funktionsbereich A bis M ein Modul mit definierter Schnittstelle und **Dummy-Implementierung** (Ergebnisstatus „nicht implementiert", in der Oberfläche so gekennzeichnet, steuert nichts). Die austauschbaren Teile aus Abschnitt 6 liegen hinter Schnittstellen.
10. **Dünner Durchstich:** Der Config Flow bietet beide Eintragsarten (Gewächshaus und Wärmesystem), das Wärmesystem zunächst als Stub. Spot, Slot und Pflanzung lassen sich über HA-Aktionen anlegen und werden lokal gespeichert. Mindestens eine Entität ist in HA sichtbar. Der **Slot-Generator** (Raster, Ring, Einzel inklusive Position und Azimut nach den Ausrichtungsmodellen radial, planar, keine, siehe Koordinaten in [[#Modellregeln]]) gehört dazu, weil er das Datenmodell prüft. Das Seitenleisten-Panel existiert als Stub-Seite („nicht implementiert"), damit der Weg ins Frontend von Anfang an steht.
11. **Tests:** Schnittstellentests pro Modul (ein späterer Ersatz des Dummys muss denselben Test bestehen), Tests für Datenmodell und Slot-Generator (Kompasswinkel, beide Zählrichtungen, Etagenversatz, Rückseite, „nicht anwendbar" bei Ausrichtungsmodell „keine"), Tests für Ergebnisstatus und Belegungsüberlappung, Test, dass die Integration lädt.
12. **Übersetzungen:** Struktur für Deutsch und Englisch, alle Nutzertexte nur dort.
13. **Simulationsmodus:** Struktur für Fake-Sensoren und Zeitraffer als Stub.
14. **Dokumentation:** Lege `CLAUDE.md` auf Englisch an (Konventionen, Skelett-Regeln aus Abschnitt 6, Modulstruktur, Teststrategie, Verweis auf diese Datei). Verschiebe diese Datei nach `docs/`, falls sie noch nicht dort liegt, und passe den Verweis an. Lege `docs/STATUS.md` auf Englisch an: alle Stubs in der Füll-Reihenfolge aus Abschnitt 6, jeweils mit Status.
15. **Abschluss:** Fasse kurz zusammen: Struktur, getroffene Entscheidungen, Annahmen, was Dummy ist, was du aus dem Solarthermie-Material übernommen hast und das Ergebnis der Register-Recherche. **Stoppe danach.** Fülle keine Stubs nebenbei.

**Fertig, wenn**
- [ ] Die Integration lädt in einer HA-Testumgebung (Test-Harness oder Devcontainer), der Config Flow bietet beide Eintragsarten, eine Entität ist sichtbar und das Panel erscheint in der Seitenleiste
- [ ] Alle Tests laufen grün
- [ ] Alle Module A bis M existieren mit Schnittstelle und Dummy
- [ ] Das Datenmodell ist vollständig und hat eine Schemaversion
- [ ] `CLAUDE.md`, `docs/STATUS.md` und diese Datei unter `docs/` liegen im Repository
- [ ] Die Zusammenfassung liegt vor, einschließlich Register-Recherche

## Folgesessions

1. Lies `CLAUDE.md`, `docs/STATUS.md` und diese Datei.
2. Hat der Projektinhaber einen Abschnitt genannt, fülle diesen. Sonst nenne den nächsten offenen Stub laut `docs/STATUS.md` und frage, ob du ihn füllen sollst.
3. Fülle pro Session nur einen Abschnitt. Die Schnittstellentests müssen weiter bestehen. Ergänze Tests für die neue Logik.
4. Aktualisiere `docs/STATUS.md`. Diese Spezifikation änderst du nur nach Rückfrage beim Projektinhaber.
5. Stoppe nach dem Abschnitt und fasse kurz zusammen.

## Harte Regeln (in jeder Session)

- **Sprache:** Alles im Code ist Englisch (Bezeichner, Variablen, Konstanten, Kommentare, Docstrings, Dateinamen). Nutzertexte nur in Übersetzungsdateien (Deutsch und Englisch). Begriffe laut Begriffstabelle in Abschnitt 3.
- **Skelett-Regeln:** In der ersten Session keine Fachlogik über Slot-Generator und Durchstich hinaus. Die Struktur wird beim Füllen nicht ohne Rückfrage umgebaut.
- **Keine erfundenen Zahlen:** Transmissionswerte, Kollektorkennwerte, pH/EC-Zielwerte und andere Fachwerte nicht erfinden. Platzhalter „nicht gesetzt" mit Evidenzgrad.
- **Quellen und Lizenzen:** Werte aus Online-Datenbanken nur einzeln, mit Quelle und nach geklärter Nutzung übernehmen. Kein Scraping. Ohne Steuerfreigabe nie als Steuerwert nutzen (siehe [[#Datenregeln für Quellenwerte]]).
- **Keine stillen Standardwerte:** Fehlende Eingaben ergeben den Ergebnisstatus „unbekannt" (Leitprinzip 16), nie einen erfundenen Ersatzwert.
- **Abhängigkeiten minimal:** Jede neue Abhängigkeit begründen und ihre Installierbarkeit in Home Assistant prüfen.
- **Schutz und Echtzeit gehören aufs Gerät** (ESPHome/Shelly), nicht in die Integration (Leitprinzipien 5 und 10).
- **Zugangsdaten und Schlüssel:** InfluxDB-Zugang, GitHub-Token und private Schlüssel liegen nur lokal in Home Assistant, nie im Repository, in Tests oder in Logs.
- **Kein zentraler Server** (Leitprinzip 15).
- **Kritische Fakten prüfen:** HA-APIs, Versionsanforderungen, externe Dienste und Bibliotheken per Internetrecherche prüfen, nicht aus der Erinnerung.
- **Bestehende Lösungen nennen:** Gibt es für einen Teil schon eine etablierte Lösung oder Bibliothek, nenne sie, bevor du selbst baust.
- **Nichts aus [[#9 Bewusst verworfen]] umsetzen.**

---

# Hydroponik-Verwaltung für Home Assistant

> [!abstract] Zweck dieses Dokuments
> Es hält fest, **was** die Software können soll, und beginnt mit der Arbeitsanweisung für Claude Code. Außer den Architekturentscheidungen in Abschnitt 3 und 8 enthält es keine Implementierungsdetails und keinen Code. Die Prinzipien in [[#2 Leitprinzipien]] gelten von Anfang an, damit die Software wartbar und erweiterbar bleibt.

## 1 Ziel und Abgrenzung

**Ziel:** Eine selbst gebaute Home-Assistant-Integration, die den gesamten Hydroponik-Betrieb verwaltet: Anlage, Pflanzen, Planung, Nährlösung, Licht, Wärme und Energie, Erinnerungen und Auswertung. Sie soll für alle Nutzer funktionieren, nicht nur für ein Setup.

**Referenz-Setup (Ausgangspunkt und Testfall, keine Vorgabe für die Software)**
- Gewächshaus ca. 3 × 4 m, isoliert und teilweise beheizt, Längsseite nach Süden
- Mehrere Türme (aponix V3, geplant 4–5), dazu Dutch Buckets und Substratkübel
- Nährlösung in 2 Tanks (300 l + 200 l), Beheizung über Solarthermie
- Solarthermie mit Vakuumröhrenkollektoren, mit weiteren, teils vorrangigen Wärmebeziehern außer dem Gewächshaus
- Gewächshaus-Heizkreis mit 2 Zonen, elektrische Zusatzheizung (Heizmatte als Frostschutz, Heizlüfter)
- Anbausaison grob März bis Oktober, im Winter Pause oder Minimalbetrieb
- Sensorik und Aktorik über ESPHome und HA-Entitäten

**Abgrenzung**
- Die Software plant, überwacht, erinnert und steuert auf Planungsebene.
- Echtzeit- und Schutzregelung (z. B. Pumpe, Heizung, Dosierung, Vorrangschaltung der Solarthermie) bleibt auf Geräteebene (ESPHome/Shelly/Solarregler), siehe Leitprinzip 5.
- Was ausdrücklich nicht umgesetzt wird, steht in [[#9 Bewusst verworfen]].

## 2 Leitprinzipien

Diese Prinzipien sind Anforderungen an die Architektur, nicht an die Funktion.

1. **Daten statt Hardcoding:** Gefäßtypen, Growlight-Typen, Kollektortypen, Kulturen, Phasen, Pflegeregeln und Saisonmodi sind Daten, die man ergänzen kann, ohne die Software zu ändern.
2. **Kern plus Module:** Der Kern umfasst Datenmodell, Speicherung, Register-Zugriff, Zeitreihen-Schnittstelle und gemeinsame Schnittstellen. Jeder Funktionsbereich A bis M ist ein eigenes Modul auf dem Kern. Modul A (Anlagenverwaltung) ist immer aktiv, die übrigen lassen sich einzeln aktivieren.
3. **Drei Datenkategorien:** (a) **Eingaben und Ereignisse** (Aufstellwinkel, Pflanzungsereignisse, Messungen, Ernten) sind Quelle der Wahrheit und werden nur mit Verlauf korrigiert. (b) **Modellzustand** (gelernte Parameter wie Korrekturfaktoren, Wärmeverlust-Kennwert, Kalibrierungen) wird dauerhaft gespeichert, ist versioniert und zurücksetzbar und trägt Herkunft und Gültigkeitszeitraum. Er gilt als Modellannahme, nie als Messung. (c) **Ergebnisse und Caches** (Azimut, Lichtfaktor, Prognosen) sind jederzeit neu berechenbar und werden nicht als Wahrheit abgelegt.
4. **Hardware-Unabhängigkeit:** Sensoren und Aktoren werden über HA-Entitäten zugeordnet, nicht über feste Geräte. Austauschbar ohne Umbau der Logik.
5. **Echtzeit und Planung trennen:** Schnelle Regelung und Schutzfunktionen laufen auf dem Gerät. Die Integration setzt Sollwerte und Pläne. Steuerlogik wird nicht doppelt gehalten.
6. **Evidenz an jedem Zielwert:** Jeder Wert im Kulturen-Register trägt Quelle, Evidenzgrad und Prüfstatus. Mehrere Quellenwerte je Größe bleiben nebeneinander erhalten, Widersprüche werden sichtbar gemacht und nicht stillschweigend aufgelöst. Automatische Steuerung braucht eine ausdrückliche **Steuerfreigabe**, Prüfstatus allein genügt nie. Siehe [[#4 Kulturen-Register und Datenquelle]].
7. **Lokal zuerst:** Alle Daten liegen lokal. Online-Quellen liefern Updates, ohne dass der Betrieb davon abhängt. Der Online-Abruf ist abschaltbar. Lokale Anpassungen bleiben bei Updates erhalten.
8. **Versionierte Daten:** Das Datenschema hat eine Version und Migrationspfade. Export und Backup in einem offenen Format sind Pflicht.
9. **Testbar ohne Hardware:** Ein Simulationsmodus mit Fake-Sensoren und Zeitraffer prüft Logik und Oberfläche, bevor die Anlage steht.
10. **Sicherheit vor Komfort:** Kritische Schutzfunktionen (Trockenlauf, Leck, Frost) dürfen nicht allein von dieser Software abhängen.
11. **Alles im Code ist Englisch:** Programmiersprache, Kommentare, Variablen, Konstanten und alle weiteren Bezeichner sind Englisch, mit festen Entsprechungen laut Begriffstabelle in [[#3 Konzeptionelles Domänenmodell]]. Die Oberfläche ist zweisprachig (Deutsch und Englisch), alle Nutzertexte liegen in Übersetzungsdateien. Die Entwickler-Dokumentation (`CLAUDE.md`, README, `docs/STATUS.md`, Code-Doku) ist Englisch. Dieses Anforderungsdokument bleibt Deutsch.
12. **Für alle nutzbar, nicht nur für ein Setup:** Die Software macht keine Annahmen über Anzahl, Typ, Marke oder Standort der Anlage. Alles Konfigurierbare (Gefäße, Growlights, Tanks, Sensoren, Kulturen, Kollektorfelder, Wärmebezieher, Saisonmodi) ist frei anlegbar. Das eigene Setup dient nur als Beispiel- und Testdaten. Standort, Höhe, Zeitzone und Einheitensystem kommen aus der HA-Konfiguration. Sinnvolle Standardwerte erleichtern den Einstieg.
13. **Skelett zuerst:** Alle Module (A bis M), ihre Schnittstellen und das vollständige Datenmodell existieren ab dem ersten Schritt, auch wenn ein Teil zunächst nur eine **Dummy-Implementierung** ist. Ein Dummy liefert ein Ergebnis mit dem Status „nicht implementiert" (Leitprinzip 16), keinen scheinbar normalen Wert, und erfüllt die Schnittstelle bereits. Befüllt wird abschnittsweise, ohne dass sich die Struktur ändert. Nichts wird aus der Struktur ausgelassen, um es später anzubauen.
14. **Feste interne Einheiten:** Gespeichert und gerechnet wird in festen Einheiten: Länge in m, Fläche in m², Volumen in l, Temperatur in °C, EC in mS/cm, PPFD in µmol/m²/s, DLI in mol/m²/d, Einstrahlung in W/m², Leistung in W, Energie in kWh, Winkel in Grad, Masse in kg. Umgerechnet wird **an den Systemgrenzen**: am Eingang von der Einheit der HA-Entität oder Quelle in die interne Einheit (z. B. °F, µS/cm, ml), in der Anzeige und im Export in die gewünschte Einheit, etwa nach dem HA-Einheitensystem oder für EC in ppm-Skalen (500 und 700). Originalangaben aus Quellen dürfen zusätzlich unverändert als Herkunftsnachweis gespeichert werden. Fehlende oder mehrdeutige Einheiten (z. B. ppm ohne Skala) verhindern die automatische Verwendung. Zeitpunkte werden zeitzonenbewusst gespeichert.
15. **Kein zentraler Server:** Die Software braucht keinen Server des Projekts. Register, Rückmeldungen und Vertrauensaussagen liegen in Git-Repositorys (GitHub als Host, Spiegel auf anderen Hosts möglich). Integrität sichern Signaturen, nicht ein Betreiber.
16. **Jedes Ergebnis trägt einen Status:** gültig, geschätzt, unbekannt, nicht implementiert oder widersprüchlich, maschinenlesbar. „Keine Daten" wird nie als „kein Schatten", „keine Gefahr" oder „kein Wärmebedarf" weiterverarbeitet. Eine Schätzung nennt ihre Annahmen. Ergebnisse mit dem Status unbekannt, nicht implementiert oder widersprüchlich lösen keine automatische Steuerung aus. Der Status wandert durch Berechnungen weiter: Ein Ergebnis ist höchstens so gut wie seine schlechteste Eingabe.

## 3 Konzeptionelles Domänenmodell

```text
Gewächshaus  (Grundriss, Höhen, Kompasswinkel, Verglasung, Horizontprofil)
 ├─ Saisonmodus (aktiv)
 ├─ Heizzone  (wird im Wärmesystem als Bezieher referenziert)
 ├─ Kreislauf mit Tank  (Sensoren, Pumpen, Ventile, Dünger, Rezepte, Kreislaufereignisse)
 ├─ Lichtzone  (gruppiert Growlights, gemeinsamer Zeitplan und Dimmung)
 ├─ Growlight  (Zuordnung zu Spot, Lichtzone oder Gewächshaus)
 ├─ Schädlingszählung
 └─ Spot  (Instanz eines Gefäßtyps: Position, Aufstellwinkel)
     └─ Slot  (Etage/Reihe, Index/Spalte, Seite; Ausrichtung berechnet)
         └─ Belegung (von, bis) → Pflanzung  (Kultur, Sorte, Ereignisse)
             └─ Ernte

Wärmesystem  (standortweit, eigener Integrationseintrag)
 ├─ Kollektorfeld  (Fläche, Azimut, Neigung, Kollektortyp, Horizontprofil)
 ├─ Wärmespeicher
 ├─ Wärmebezieher  (Priorität: Heizzone, Nährlösungskreislauf, Fremdbezieher)
 └─ Zusatzheizung  (elektrisch)

Global (für alle Einträge)
 ├─ Vorlagen: Gefäßtyp, Growlight-Typ, Kollektortyp, Verglasung, Saisonmodus
 ├─ Kultur mit Phasen  (Register und eigene Kulturen)
 ├─ Eigene Kulturnotiz
 ├─ Saatgut
 ├─ Haushalt  (Personen, Bedarf je Kultur oder Kategorie)
 ├─ Versorgungsziel
 ├─ Szenario  (Sandbox-Planung)
 └─ Teilnehmerschlüssel und Rückmeldungen
```

- Ein **Gefäßtyp** beschreibt Geometrie-Art (Raster, Ring, Einzel) und **Ausrichtungsmodell** (radial, planar, keine), siehe [[#Ausrichtungsmodelle]]. Beliebig viele eigene Typen sind möglich.
- Ein **Spot** ist ein konkretes Gefäß im Gewächshaus und gehört zu einem Kreislauf. Eine Lichtzone und eigene Growlights sind optional.
- Ein **Growlight** ist eine frei anlegbare Lichtquelle für einen Spot, eine Lichtzone oder das ganze Gewächshaus. Ein Spot hat kein, ein oder mehrere Growlights.
- Eine **Pflanzung** belegt einen Slot für einen Zeitraum. Slots werden mehrmals pro Jahr neu belegt, die Historie bleibt erhalten.
- **Anzucht** ist kein eigenes Objekt: Sie ist eine Pflanzung in einem Anzucht-Spot (Gefäßtyp Anzuchtschale). Umsetzen heißt, die Pflanzung in einen anderen Slot zu verschieben.
- Das **Wärmesystem** steht neben den Gewächshäusern, nicht darunter. Es versorgt beliebig viele Wärmebezieher, darunter Heizzonen und Nährlösungskreisläufe verschiedener Gewächshäuser und Fremdbezieher wie das Haus.

**Objekte und ihre Eigenschaften**

| Objekt | Eigenschaften |
|---|---|
| Gewächshaus | Name, Grundriss (Polygon, in der Oberfläche V1 als Rechteck), Höhen (Traufe, First), Kompasswinkel der x-Achse, Verglasung je Fläche, Rahmen je Fläche (Profilbreite, Profiltiefe, Sprossenabstand), Heizzonen, Horizontprofil, aktiver Saisonmodus, Strompreis-Quelle (HA-Entität oder fester Wert), Wärmeverlust-Kennwert (Startwert, wird gelernt) |
| Gefäßtyp | Name, Geometrie-Art mit Parametern (Reihen × Spalten mit Reihen- und Spaltenabstand bzw. Etagen × Slots pro Etage mit Etagenabstand und Ringradius, Etagenversatz, Seitenzahl, Höhe der untersten Slots über der Grundfläche), Ausrichtungsmodell, Zählrichtung der Slots, Körperform für die Geometrie (Zylinder oder Quader mit Maßen), Volumen, Material |
| Spot | Name, Gefäßtyp, Gewächshaus, Position (x, y) des Bezugspunkts, Grundhöhe z (Standard 0 = Boden), Aufstellwinkel relativ zur x-Achse, Kreislauf, Lichtzone (optional) |
| Slot | Spot, Etage bzw. Reihe, Index bzw. Spalte, Seite (bei Wänden). Berechnet: Position (x, y, z), Kompass-Azimut (bei Ausrichtungsmodell „keine": nicht anwendbar), Lichtfaktor |
| Heizzone | Gewächshaus, Name, Fläche oder Spots, Temperaturfühler, Mindest- und Solltemperatur. Wird als Wärmebezieher referenziert |
| Kreislauf mit Tank | Name, Volumen, Füllstand-Quelle, zugeordnete Sensoren, Dosierpumpen, Nachfüllventil |
| Dünger | Name, Konzentration oder Mischverhältnis, Vorrat in ml, Dosierrate der Pumpe in ml/min, Preis (optional) |
| Rezept | Name, Kreislauf, Kultur und Phase oder allgemein, Dünger mit Menge je Liter, Ziel-pH, Ziel-EC |
| Sensor-Zuordnung | Messgröße (pH, EC, Temperatur, Füllstand, Licht, Durchfluss, Wärmemenge, Energie), HA-Entität, Eingangseinheit (aus der Entität, bei ppm mit Skala), Kalibrierdatum, Gültigkeitsbereich |
| Pumpe und Ventil | HA-Entität, Ventilzyklus, Durchflussprüfung, zugeordnete Spots |
| Lichtzone | Name, Growlights, Steuerplan, Dunkelphase, Dimmprofil (z. B. Sonnenaufgangs-Simulation), DLI-Ziel |
| Growlight | siehe [[#Growlight-Eigenschaften]]. Optional Verweis auf einen Growlight-Typ |
| Growlight-Typ | Preset: Hersteller und Modell, Leistung, PPF oder Effizienz, Abstrahlwinkel, Spektrum, Quelle der Angaben. Werte ohne Quelle „nicht gesetzt" |
| Steuerplan | Aktor oder Gruppe (Lichtzone, Zusatzheizung, Pumpe), Art (Zeitplan, DLI-Ziel, Sollwert), Zeitfenster, Sollwerte, Herkunft (Saisonmodus, Nutzer, Optimierung). Für jeden Aktor gilt genau ein wirksamer Plan, siehe [[#Modellregeln]] |
| Kreislaufereignis | Kreislauf, Art (Tankwechsel, Nachfüllen, Dosierung, Kalibrierung, Messung von Hand), Zeitpunkt, Mengen (Wasser, Dünger je Sorte), Messwerte vorher und nachher, Quelle (automatisch oder von Hand) |
| Kultur | Stabile ID, botanischer Name (eindeutig, aber änderbar, frühere Namen als Synonyme), Trivialnamen (Deutsch und Englisch, mit Synonymen), Sorten, Wachstumsphasen mit Dauer, gesamte Wachstumszeit, Erntezeit (Beginn, Dauer, einmalig oder fortlaufend), erwarteter Ertrag pro Pflanze, Kategorie (für Bedarf und Autarkie), Stückgewicht (für die Umrechnung Stück ↔ kg), Bedarf je Person als Faustwert (optional, mit Evidenzgrad), saisonale Bedingungen (geeignete Monate, Tageslänge, Temperatur), Lichtklasse, Klimadaten (Temperaturgrenzen für Luft und Wurzelzone, Frostempfindlichkeit, Tageslängen-Reaktion), Dunkelphase, **Wuchshöhe nach oben und nach unten** (vorzeichenbehaftet je Wachstumsphase, siehe [[#B Bepflanzung und Planung]]), Basistemperatur für die Wärmesumme, Pflegeregeln (z. B. Bestäubungshilfe, Ausgeizen), Mischkultur-Regeln, Registernotiz (nur lesbar), Community-Statistik (berechnet), Quelle und Evidenzgrad je Wert |
| Phase | Name, Dauer in Tagen (oder offen), Zeitbezug (ab Aussaat, Keimung oder Umsetzen), Art (einmalig oder wiederkehrend), Anordnung (nacheinander oder parallel zu anderen Phasen), Ziel-pH, Ziel-EC, DLI, Temperaturgrenzen (jeweils als Registerwert). Kultur-Zeitmarken: erste Ernte, volle Ertragsfähigkeit, Kulturende |
| Registerwert | Kultur, Phase, Anbauverfahren, Größe, Bereich, Einheit, Bezug, Verweise auf die zugrunde liegenden Quellenwerte, Auswahlbegründung des Maintainers, Registerversion |
| Steuerfreigabe | Lokal: Kreislauf oder Lichtzone, Kultur und Phase, freigegebene Registerwerte (mit Registerversion) oder eigene Zielwerte, freigegeben von, Zeitpunkt, Widerruf. Wird protokolliert und nie als fachliche Validierung ausgegeben |
| Quelle | Kennung, Name, URL, Art (Hochschule, Fachbuch, Anbieter, Community), Ursprungsquelle (falls abgeleitet), Lizenzstatus (geklärt, ungeklärt), Abrufdatum |
| Quellenwert | Kultur, optional Sorte und Phase, Größe (pH, EC, PPFD, DLI, Beleuchtungsdauer, Temperatur, Luftfeuchte u. a.), Minimum, Maximum, Einheit, Originalangabe (Wert und Einheit wie in der Quelle), Bezug (EC: gesamt, Zusatz zum Ausgangswasser oder unbekannt; pH: Nährlösung oder Boden), Anbauverfahren und Medium, Parametergruppe (optional: Werte, die die Quelle ausdrücklich als zusammengehöriges Programm angibt, mit gemeinsamem Kontext und Angabe „konstante oder veränderliche Beleuchtung"), Quelle, Prüfdatum laut Quelle, Prüfstatus, Evidenzgrad, Hinweis. Fehlende Angaben sind „unbekannt". |
| Prüfstatus | unabhängige Marken: übernommen, Quellenbezug geprüft, rechnerisch konsistent, fachlich validiert; dazu die Markierungen „abweichend", „nicht abschließend prüfbar" und „widersprüchlich" |
| Eigene Kulturnotiz | Kultur, optional Sorte, Freitext. Lokal, wird nie übertragen |
| Pflanzung | Stabile ID, Kultur, Sorte, Anzahl Pflanzen, Status, Registerversion bei Anlage. Geplante Termine (Aussaat, Umsetzen, erste Ernte, Ende) getrennt von tatsächlichen Ereignissen. Berechnet: aktuelle Phase, aktueller Slot |
| Pflanzungsereignis | Pflanzung, Art (Aussaat, Keimung, Umsetzen, Phasenwechsel, Ende), Zeitpunkt, geplant oder tatsächlich, Notiz |
| Belegung | Slot, Pflanzung, von, bis (offen bei laufender Belegung). Überlappende Belegungen eines Slots werden abgewiesen |
| Ernte | Zeitpunkt, Pflanzung, Art (Teilernte oder Endernte), Gewicht (optional), Stückzahl (optional), Erfassung (gewogen, gezählt) |
| Ertragsschätzung | Pflanzung, geschätzter Gesamtertrag aus dem Standardertrag, Registerversion. Getrennt von Ernten gespeichert, einmal je Pflanzung und nicht je Ernteereignis |
| Saatgut | Kultur, Sorte, Menge, Kaufdatum, Herkunft, Preis (optional), Ergebnis der Keimprobe |
| Haushalt | Global, einer je Installation, gilt für alle Gewächshäuser: Name, Personen (Anzahl oder einzeln mit Verzehrfaktor, Standard 1, vom Nutzer gesetzt), Zeiträume mit abweichender Personenzahl (z. B. Urlaub, Besuch) |
| Bedarf | Kultur oder Kategorie (z. B. Kräuter, Blattsalat, Fruchtgemüse), Menge je Person und Woche in kg oder Stück, Zeitraum oder Monate, Zweck (Frischverzehr oder Haltbarmachen), Herkunft (eigene Angabe, Faustwert aus dem Register mit Evidenzgrad). Ohne Angabe „unbekannt" |
| Versorgungsziel | Kultur oder Kategorie, Ziel-Autarkiegrad oder Menge pro Woche, Zeitraum, Toleranz für Überschuss. Berechnet: Bedarf des Haushalts aus Personen × Bedarf je Person |
| Szenario | Name, Plan-Variante (Kopie von Spots und Pflanzungen). Berechnet: Vergleichswerte |
| Saisonmodus | Name, Wechselkriterien (Temperatur, Vorhersage, Empfehlung aus L, manuell), geänderte Sollwerte |
| Erinnerung | Auslöser (Intervall, Phase, Zustand), Empfänger, Eskalation |
| Verglasung | Preset (Glas, Doppelstegplatten, Folie), PAR-Transmission und Gesamtenergiedurchlass (getrennte Größen, beide überschreibbar, zunächst „nicht gesetzt"), Lage und Größe |
| Horizontprofil | Höhenwinkel der Umgebung pro Himmelsrichtung, je Gewächshaus oder Kollektorfeld |
| Schädlingszählung | Datum, Ort (z. B. Gelbtafel), Anzahl, Art (optional) |
| Wärmesystem | Name, Kollektorfelder, Wärmespeicher, Wärmebezieher mit Prioritäten, Zusatzheizungen, Einstrahlungsquelle |
| Kollektortyp | Name, Bauart (z. B. Flach, Vakuumröhre), Bezugsfläche, Kennwerte nach EN ISO 9806 (mindestens η0, a1, a2, Einfallswinkelkorrektur), Quelle (Datenblatt oder Solar-Keymark-Zertifikat). Ohne Eintrag „nicht gesetzt" |
| Kollektorfeld | Name, Kollektortyp, Fläche, Azimut, Neigung, Horizontprofil (optional), Sensoren. Gelernter Korrekturfaktor als Modellzustand |
| Wärmespeicher | Name, Volumen, Temperaturfühler, Verlustkennwert (gelernt) |
| Wärmebezieher | Name, Art (Heizzone, Nährlösungskreislauf, Fremdbezieher), Priorität, Bezug zu Heizzone oder Kreislauf (jede Heizzone und jeder Kreislauf gehört zu höchstens einem Wärmesystem), Mindest- und Solltemperatur, Leistungsgrenze, Bedarfsquelle (Modell, Messwert, Profil, Schätzung) |
| Zusatzheizung | Name, HA-Entität, Leistung, Art (z. B. Heizmatte, Heizlüfter, Heizstab), zugeordnete Bezieher, Energiezähler, optionale Freigabe nach PV-Überschuss oder Strompreis |
| Zeitreihen-Anbindung | Quelle (HA-Recorder, InfluxDB), Ziel (InfluxDB), Version, Zugang (nur lokal), Präfix für eigene Measurements |
| Modellzustand | Modell (z. B. Kollektorfeld, Wärmeverlust, Speicherverlust, Lichtkalibrierung, Reifezeit), Parameter, Version, Herkunft (aus welchen Messungen gelernt), Gültigkeitszeitraum, Verlauf, zurücksetzbar |
| Rückmeldung | Kultur, Phase, Registerversion und Registerwerte, auf die sich die Bewertung bezieht, Bewertung der Zielwerte, Eignung, Kontext (optional), Kommentar (optional), Signatur, Übermittlungsweg, Status |
| Teilnehmerschlüssel | Öffentlicher Schlüssel, GitHub-Konto, Registrierungsdatum, Widerruf. Der private Schlüssel bleibt lokal |
| Vertrauensaussage | Aussteller, Empfänger, Stufe, Datum, Signatur, Widerruf |

**Begriffe im Code (englisch, siehe Leitprinzip 11)**

| Deutsch | Englisch |
|---|---|
| Gewächshaus | greenhouse |
| Grundriss | floor plan |
| Verschattung | shading |
| Gefäßtyp | container type |
| Geometrie-Art (Raster, Ring, Einzel) | layout (grid, ring, single) |
| Ausrichtungsmodell (radial, planar, keine) | orientation model (radial, planar, none) |
| Aufstellwinkel | heading |
| Spot (konkretes Gefäß) | spot |
| Slot | slot |
| Etage | level |
| Pflanzung | planting |
| Kultur | crop |
| Botanischer Name | scientific name |
| Trivialname | common name |
| Sorte | variety |
| Phase | phase |
| Lichtklasse | light class |
| Evidenzgrad | evidence level |
| Quelle | source |
| Quellenwert | source value |
| Prüfstatus | validation status |
| Ursprungsquelle | origin source |
| Registernotiz | registry note |
| Eigene Kulturnotiz | personal crop note |
| Kreislauf | circuit |
| Tank | tank |
| Dünger | fertilizer |
| Rezept | recipe |
| Sensor-Zuordnung | sensor assignment |
| Pumpe, Dosierpumpe | pump, dosing pump |
| Ventil, Ventilzyklus | valve, valve cycle |
| Lichtzone | light zone |
| Growlight | grow light |
| Saisonmodus | season mode |
| Ausrichtung | orientation |
| Horizontprofil | horizon profile |
| Verglasung | glazing |
| Erinnerung | reminder |
| Ernte | harvest |
| Anzucht | propagation |
| Saatgut | seed lot |
| Versorgungsziel | supply target |
| Haushalt | household |
| Bedarf | demand |
| Verzehrfaktor | consumption factor |
| Autarkiegrad | self-sufficiency rate |
| Überschuss | surplus |
| Szenario | scenario |
| Schädlingszählung | pest count |
| Wartungsmodus | maintenance mode |
| Wärmesystem | heat system |
| Kollektortyp | collector type |
| Kollektorfeld | collector array |
| Wärmespeicher | heat storage |
| Wärmebezieher | heat consumer |
| Priorität | priority |
| Zusatzheizung | auxiliary heater |
| Einstrahlung | irradiance |
| Zeitreihen | time series |
| Rückmeldung | feedback report |
| Teilnehmerschlüssel | participant key |
| Vertrauensaussage | trust statement |
| Vertrauensanker | trust anchor |
| Spiegel | mirror |
| Heizzone | heating zone |
| Registerwert | registry value |
| Parametergruppe | parameter group |
| Steuerfreigabe | control approval |
| Steuerplan | control plan |
| Growlight-Typ | grow light type |
| Kreislaufereignis | circuit event |
| Pflanzungsereignis | planting event |
| Belegung | occupancy |
| Ertragsschätzung | yield estimate |
| Modellzustand | model state |
| Ergebnisstatus | result status |

### Modellregeln

**Identität, Versionen und Löschen**
- Jedes Objekt hat eine **stabile, zufällige ID**. Namen, auch botanische, sind änderbare Eigenschaften. Eine taxonomische Umbenennung ändert den Namen, alte Namen bleiben Synonyme, Verweise bleiben gültig.
- **Löschen:** Objekte mit Historie (Pflanzungen, Ernten, Ereignisse, Spots mit Belegungen) werden archiviert, nicht gelöscht. Endgültiges Löschen geht nur bei Objekten ohne Verweise oder nach ausdrücklicher Bestätigung mit Liste aller betroffenen Daten.
- **Register-Einträge,** die im Register entfallen, bleiben lokal erhalten und werden als „aus dem Register entfernt" gekennzeichnet.
- **Deaktivierter Integrationseintrag:** Seine Daten bleiben unverändert. Verweise darauf (etwa vom Wärmesystem auf eine Heizzone) haben den Status „unbekannt", nicht „kein Bedarf".
- **Entfernter Integrationseintrag:** Vor dem Löschen schreibt die Software einen Export seiner Daten. Verweise anderer Einträge darauf werden als verwaist markiert und im Panel zur Bereinigung angezeigt, nie stillschweigend entfernt.
- **Globale Daten** (Register, eigene Kulturen, Vorlagen, Saatgut, Schlüssel) liegen in einem eigenen Speicher der Integration und gehören keinem Gewächshaus. Sie werden unabhängig davon geladen, welcher Eintrag zuerst startet.
- **Versionen:** Pflanzungen, Steuerfreigaben und Rückmeldungen verweisen auf die Register- und Presetversion, die galt. Genutzte Releases bleiben lokal archiviert. Historische Auswertungen ändern sich durch spätere Register-Updates nicht stillschweigend. Ein Vergleich mit neuen Werten ist eine eigene, gekennzeichnete Ansicht.

**Ereignisse statt Zustände**
- Pflanzungen, Kreisläufe und Ernten werden als **Ereignisse mit Zeitpunkt** erfasst. Aktuelle Phase, aktueller Slot und Füllstand werden daraus berechnet. Geplante Termine sind von tatsächlichen Ereignissen getrennt.
- **Belegungen** sind Zeitintervalle. Ein Slot hat zu jedem Zeitpunkt höchstens eine Belegung.
- **Erträge:** Gewogene und gezählte Ernten sind Messungen. Die Ertragsschätzung ist ein eigenes Objekt, einmal je Pflanzung als Gesamtertrag, nie je Ernteereignis. Der Lerneffekt (I) und Rückmeldungen (M) nutzen nur Messungen. Auswertungen weisen Schätzungen getrennt aus.

**Ergebnisstatus** (Leitprinzip 16)
- Jedes berechnete Ergebnis hat einen Status: gültig, geschätzt (mit genannten Annahmen), unbekannt, nicht implementiert oder widersprüchlich.
- Fehlende Eingaben (Lampenwerte, Transmission, Kollektorkennwerte) ergeben „unbekannt", nicht einen Standardwert. Ein Standard ist nur zulässig, wenn er als Preset mit Quelle existiert. Dann ist das Ergebnis „geschätzt".
- Automatische Steuerung nutzt nur Ergebnisse mit dem Status gültig oder (wo ausdrücklich erlaubt) geschätzt.

**Steuerzuständigkeit**
- Für jeden Aktor gibt es **genau einen wirksamen Steuerplan**. Ein Growlight gehört entweder zu einer Lichtzone (dann gilt deren Plan) oder hat einen eigenen Plan, nie beides. Jede Heizzone und jeder Kreislauf gehört zu höchstens einem Wärmesystem.
- **Rangfolge**, wenn mehrere Quellen einen Sollwert verlangen (von hoch nach niedrig): Schutz und Sperren auf dem Gerät, Wartungsmodus, manueller Eingriff, Saisonmodus, Optimierung (z. B. DLI-Steuerung, Strompreis), Grundplan. Die höhere Quelle ersetzt die niedrigere, Beiträge werden nicht addiert. Ausnahme ist das Licht: Kunstlicht füllt das Tageslicht auf (E).
- **Warnungen** sperren nichts. Sperren sind ausdrücklich als solche definiert.
- **Manuelle Eingriffe** gelten bis zu einem angegebenen Ende oder bis zum nächsten Planwechsel und werden protokolliert.
- **Wartungsmodus:** Die Integration setzt eine Sperre mit Ablaufzeit **auf dem Gerät**. Das Gerät hebt sie selbst auf, auch wenn HA neu startet oder die Verbindung abbricht. Nach dem Neustart liest die Integration den Sperrzustand vom Gerät, statt ihn anzunehmen.

**Koordinaten und Ausrichtung**
- **Grundriss:** Rechtshändiges System, z nach oben. x-Achse ab dem gewählten Nullpunkt entlang einer Wand. Die y-Achse ist von oben gesehen die x-Achse um 90° gegen den Uhrzeigersinn gedreht. Der Kompasswinkel des Gewächshauses gibt die Himmelsrichtung der x-Achse an.
- **Aufstellwinkel** eines Spots: von oben gesehen im Uhrzeigersinn ab der x-Achse, wie beim Kompass. Er gibt die Blickrichtung der Vorderseite (Wand) bzw. die Richtung von Slot 0 (Turm) an.
- **Bezugspunkt** eines Spots ist der Mittelpunkt seiner Grundfläche, die Grundhöhe sein z-Wert.
- **Radial:** Kompass-Azimut von Slot i auf Etage j = (Kompasswinkel + Aufstellwinkel + d × (i × 360° / n + j × Etagenversatz)) mod 360°, mit d = +1 bei Zählung im Uhrzeigersinn und d = −1 dagegen. Slot 0 zeigt in Richtung des Aufstellwinkels. Etage 0 ist die unterste.
- **Planar:** Azimut der Vorderseite = (Kompasswinkel + Aufstellwinkel) mod 360°, Rückseite + 180°. Reihe 0 ist die unterste, Spalte 0 von vorne gesehen die linke. Positionen aus Reihen- und Spaltenabstand.
- **Keine:** Azimut „nicht anwendbar". 0° würde fälschlich Norden bedeuten.

### Abbildung in Home Assistant

- **Pro Gewächshaus ein Integrationseintrag** (Config Entry). Mehrere Gewächshäuser bedeuten mehrere Einträge.
- **Wärmesystem als eigener Integrationseintrag**, standortweit und unabhängig von den Gewächshäusern. Heizzonen, Nährlösungskreisläufe und Fremdbezieher werden darin als Wärmebezieher referenziert. Der Config Flow bietet beide Eintragsarten.
- Spots, Kreisläufe, Lichtzonen, Kollektorfelder, Speicher und Zusatzheizungen erscheinen als **HA-Geräte** unter ihrem Eintrag, Messwerte und Prognosen als Entitäten.
- **Global** (eintragsübergreifend): Kulturen-Register, eigene Kulturen und Notizen, Vorlagen, Saatgut, Haushalt und Bedarf, Versorgungsziele, Szenarien, Teilnehmerschlüssel und Rückmeldungen.
- **Datenpflege** (Spots, Pflanzungen, Ernten, Wärmesystem usw.) über ein eigenes **Panel in der Seitenleiste** und über HA-Aktionen. Der Config Flow dient nur der Einrichtung.
- Panel und Dashboard-Karten werden **mit der Integration im selben Repository** ausgeliefert. Integrationen können Seitenleisten-Panels registrieren und Karten bereitstellen. Den aktuellen Registrierungsweg prüft Claude Code in der ersten Session. Ein bekannter Fallstrick: Laut dem Erfahrungsbericht eines anderen Projekts laden über `add_extra_js_url` bereitgestellte Karten nur in Browsern, die HA als „modern" einstuft.
- **Zeitreihen:** HA-Recorder lesend als Standard, InfluxDB optional lesend und schreibend (siehe [[#L Wärme und Energie (Solarthermie)]]).
- **Zugangsdaten** (InfluxDB, optionaler GitHub-Token) und private Schlüssel liegen nur lokal in Home Assistant, nie im Repository oder in Logs.
- Speicherung lokal in Home Assistant, mit Schemaversion (Leitprinzip 8).

## 4 Kulturen-Register und Datenquelle

> [!warning] Quellenlage
> Laut Recherche des Projektinhabers (Stand 23.10.2026, siehe [[#Recherchegrundlage]]) gibt es mehrere Online-Datenbanken, aber keine, die umfassende Abdeckung, nachvollziehbare Belege und nachweislich laufende Pflege vereint. Eine verlässliche API mit Zielwerten je Kultur und Phase ist nicht bekannt. Die Angaben sind **Ausgangspunkt, nicht Steuerwerte**. Lizenzen und automatisierte Nutzungsrechte sind nicht geklärt.

### Vor dem Eigenbau
- [ ] Die Recherche des Projektinhabers in [[#Recherchegrundlage]] ist der Startpunkt. Claude Code wiederholt sie nicht von vorn, prüft aber, ob sich seit dem 23.10.2026 etwas geändert hat, und sucht gezielt nach **offenen Datensätzen mit klarer Lizenz** (z. B. auf GitHub, Codeberg, Zenodo), die in der Grundlage fehlen.
- [ ] Gesucht wird ein offenes Register oder ein offener Datensatz: hydroponische pH/EC-Zielwerte je Kultur und Phase und Kulturdaten wie Phasen, Erntezeit und Ertrag.
- [ ] Bewertet werden Lizenz (Nutzung, Weitergabe und Spiegelung erlaubt?), Pflege und Aktivität, Umfang, Format, Quellenangaben und Datenqualität.
- [ ] **Gibt es ein geeignetes Register, wird es verwendet:** eingebunden über einen Adapter der Register-Quelle, festgelegt auf eine geprüfte Version, nie automatisch „immer die neueste". Felder, die es dort nicht gibt, ergänzt das eigene Schema.
- [ ] **Sicherungskopie:** ein eigener Spiegel unter dem Konto des Projektinhabers und die Offline-Kopie in der Software. Der Spiegel übernimmt neue Änderungen, aber nie Löschungen oder umgeschriebene Historie. Verschwindet das Original oder wird es umgeschrieben, warnt die Software, statt die Änderung zu übernehmen. Übernommene Stände prüft und signiert der Projektinhaber (siehe [[#M Rückmeldungen und Vertrauensnetz]]).
- [ ] Ohne geklärte Lizenz keine Übernahme in die Software und kein öffentlicher Spiegel, sondern Rückfrage beim Projektinhaber. Keine Rechtsberatung.
- [ ] Findet sich nichts Geeignetes, entsteht das eigene Register wie unten beschrieben. Einzelwerte aus anderen Quellen werden dort mit Quelle übernommen.
- Ausgangspunkte für die Recherche: OpenPlantbook (vermutlich eher Erdkultur, Annahme) und OCEADS auf Codeberg. OCEADS ist geprüft: ein offenes Datenformat für Anbaudaten (Wachstumszyklen, Umwelt-, Nährstoff- und Erntelogs) unter CC BY 4.0, ohne Zielwerte. Es kommt als Exportformat infrage (Leitprinzip 8).

### Recherchegrundlage

Stand: 23.10.2026, Recherche des Projektinhabers. Ich habe sie hier übernommen und nur die DLI-Rechnungen nachgerechnet. Die Angaben zu den Seiten selbst (Umfang, Daten, Auffälligkeiten) habe ich nicht erneut geprüft. Zielgruppe der Daten: Gemüse, Obst, Kräuter und Microgreens, **keine Cannabis-Tabellen**. Gesucht sind EC (mS/cm), pH, PPFD (µmol/m²/s), DLI (mol/m²/d), Beleuchtungsdauer (h/d); ergänzend Temperatur, Luftfeuchte, Wachstumsphasen, Nährstoffzusammensetzung, geeignete Systeme und Erntezeit.

| Quelle | Umfang und Pflege | Auffälligkeit | Rolle im Projekt |
|---|---|---|---|
| [SimpleHydroponic](https://simplehydroponic.com/plants/) | 74 Profile (auch Sorten- und Kulturgruppen), EC, pH, PPFD, DLI, Erntezeit, Systeme, Reservoir Planner. Keine Überarbeitungsdaten gefunden, Affiliate-finanziert. | [Erdbeere](https://simplehydroponic.com/plants/strawberry/): PPFD 400–600, 14–16 h, DLI 17–25, rechnerisch nicht beliebig kombinierbar | erste Gesamtprofile, Werte validieren |
| [Truleaf](https://truleaf.org/plants) | über 320 Profile, davon nicht alle Hydroponik (auch Boden, Zierpflanzen, Pilze). Phasen, Klima, Nährstoffe. Details und Quellen teils nur nach Anmeldung. „Last verified" je Datensatz (z. B. Basilikum 27.04.2026), zugleich Quellenstatus „pending verification". | [Heidelbeere](https://truleaf.org/plants/blueberry-vaccinium-corymbosum): 1.536 Tage Gesamtwachstumszeit gegen 1.095 Tage im Text | Vorbild für Datenmodell und Phasen |
| [Borgmann](https://www.borgmann-aquaponik-hydroponik.ch/po9d/index.php/de/themen-menu-top-de/ph-und-ec-werte-suchen) ([Filter](https://borgmann-aquaponik-hydroponik.ch/cgi-bin/pHEc-selector/select.ecph), [Tabelle](https://www.borgmann-aquaponik-hydroponik.ch/po9d/index.php/de/ec-und-ph-werte)) | deutschsprachig, pH, EC, teils Temperatur, Erntezeit, Anbaukalender, Winterhärte. Export als CSV, XLSX, ODS, PDF. Kein PPFD/DLI, keine Revisionsdaten. | Ackerbohne: Tabelle pH 6,0–6,5 und EC 1,8–2,2, Filter pH 5,5–6,5 und EC 1,5–2,0, Ursache ungeklärt | Importkandidat für Tabellen, Stände vergleichen |
| [Photone (Growlightmeter)](https://growlightmeter.com/light-requirements-for-plants/) | PPFD/DLI-Tabelle, kein EC/pH. Seite aktualisiert 06.10.2026, keine Historie je Pflanze. Nur Nutzpflanzen berücksichtigen. | Werte nicht durchgehend einzelnen Studien zuordenbar | ergänzende Lichtdaten |
| [Rovynel](https://www.rovynel.com/pages/hydroponic-plant-library) | 12 Kulturgruppen, Version 2.0, laut Anbieter geprüft am 01.08.2026. Unbelegte Felder bleiben offen. | EC/pH überwiegend aus Oklahoma State, keine unabhängige Bestätigung | Vorbild für Umgang mit Datenlücken |
| [Oklahoma State](https://extension.okstate.edu/fact-sheets/electrical-conductivity-and-ph-guide-for-hydroponics) | 26 Einträge EC/pH, April 2017, kein neuerer Stand | keine Differenzierung nach Sorte, Phase, System | Referenz zur Gegenprüfung |
| [Cornell CEA](https://cea.cals.cornell.edu/crops/) ([Salathandbuch](https://bpb-us-e1.wpmucdn.com/blogs.cornell.edu/dist/8/8824/files/2019/06/Cornell-CEA-Lettuce-Handbook-.pdf)) | kulturbezogene Fachanleitungen (Salat, Spinat, Erdbeere), keine einheitliche Datenbank, Salathandbuch 2013 | Salat: pH 5,6–6,0, DLI 17, EC 1,15–1,25 mS/cm **zusätzlich** zum EC des Ausgangswassers | bevorzugte Quelle zur fachlichen Validierung |
| [Plant Light Database](https://plantlightdb.com/) | nur Licht | Asplenium: PPFD 20–40 bei 24 h ergibt DLI 1,73–3,46, angegeben DLI 5–15 | nicht ungeprüft übernehmen |
| [FAO EcoCrop](https://www.fao.org/geospatial/data-and-tools/data-portals/ecocrop/) | 2.568 Arten, Klima und Boden, Original laut FAO um 2015 eingestellt, später wieder zugänglich | nicht für hydroponische Zielwerte gedacht | keine Hauptquelle |

**Empfohlener Start** (Empfehlung der Recherche): SimpleHydroponic für erste Gesamtprofile, Truleaf für Struktur und Phasen, Borgmann für deutschsprachige Filter und Tabellenimporte, Photone für Licht, Cornell und andere Hochschulquellen zur Validierung.

> [!warning] Lizenzen und Nutzungsrechte
> API-Verfügbarkeit, Exportumfang, Lizenzen und automatisierte Nutzungsrechte sind nicht abschließend geprüft. Öffentlich lesbar oder herunterladbar heißt nicht, dass Übernahme oder Weiterveröffentlichung erlaubt ist. Deshalb gilt für Claude Code:
> - Vor jeder Übernahme aus einer Quelle prüft er deren Nutzungsbedingungen und trägt den Lizenzstatus an der Quelle ein. Bei „ungeklärt" wird nichts in das öffentliche Register übernommen, sondern der Projektinhaber gefragt.
> - Kein automatisiertes Abgreifen (Scraping) von Seiten, Anmeldebereichen oder Filtern. Werte werden einzeln und von Hand mit Quelle erfasst oder aus ausdrücklich erlaubten Downloads gelesen.
> - Die Software ruft diese Seiten nie selbst ab. Sie dienen nur der Kuratierung des Registers (Leitprinzip 7).
> - Keine Rechtsberatung.

### Datenregeln für Quellenwerte

Diese Regeln folgen den Ableitungen der Recherche. Sie sind Empfehlungen des Projekts, keine Funktionen der Quellen.

1. **Mehrere Quellenwerte je Größe** werden gespeichert, nicht ein vermeintlich richtiger. Der **Registerwert** (was die Software anzeigt und nutzt) ist eine kuratierte Auswahl, die auf seine Quellenwerte verweist. Der Maintainer trifft die Auswahl, die Software berechnet sie nicht selbst.
2. **Jeder Quellenwert** trägt Quelle, Abrufdatum, Prüfdatum laut Quelle (falls angegeben) und Prüfstatus.
3. **Getrennt modellieren:** Art, Sorte, Wachstumsphase und Anbauverfahren. Eine Angabe für „Salat" gilt nicht automatisch für jede Sorte, Phase oder jedes System.
4. **EC mit Bezug:** gesamt, Zusatz zum Ausgangswasser oder unbekannt. Quellen in ppm behalten Originalangabe und Skala (500 oder 700). Der Kontext darf beim Import nicht verloren gehen.
5. **pH mit Medium:** pH der Nährlösung ist nicht pH des Bodens. Boden- und Substratangaben werden getrennt gehalten und von der Software für Hydroponik nicht genutzt.
6. **Fehlende Daten** sind „unbekannt". Keine scheinpräzisen Ergänzungen.
7. **Widersprüche bleiben sichtbar** und werden fachlich geprüft, nicht überschrieben. Mehrere Seiten mit derselben **Ursprungsquelle** zählen nicht als unabhängige Bestätigung (z. B. Rovynel und Oklahoma State). Die Ursprungsquelle ist daher ein eigenes Feld der Quelle.
8. **Überlappende EC/pH-Bereiche** sind nur eine Vorauswahl für Mischkulturen (Slot-Vorschläge, Tank-Konfliktprüfung) und beweisen keine Verträglichkeit.
9. **Prüfung und Freigabe sind getrennt:** Rechenprüfung, Quellenprüfung und Steuerfreigabe sind drei verschiedene Dinge. Rechnerische Plausibilität erteilt nie eine Freigabe, denn auch ein erfundener pH-Wert kann rechnerisch unauffällig sein.
10. **Steuerfreigabe:** Steuert die Software etwas automatisch (z. B. DLI-Steuerung, Dosierhinweise), braucht sie eine ausdrückliche, lokale **Steuerfreigabe** je Kreislauf oder Lichtzone, Kultur und Phase. Freigegeben wird eine konkrete Zielwertkonfiguration, die zum Anbaukontext passt (Anbauverfahren, EC-Bezug, Einheiten eindeutig). Werte mit der Markierung „widersprüchlich" lassen sich nicht freigeben. Die Software zeigt beim Freigeben Prüfstatus, Evidenzgrad und Quellen an. Die Freigabe wird mit Person, Zeitpunkt und Registerversion protokolliert und nie als fachliche Validierung ausgegeben. Ohne Freigabe erscheinen Werte nur als gekennzeichneter Vorschlag.

**Prüfstatus** sind unabhängige Marken, keine Rangfolge:
- **übernommen:** Wert wurde mit Quelle erfasst, mehr nicht.
- **Quellenbezug geprüft:** Der Wert wurde mit der genannten Quelle (oder Ursprungsquelle) abgeglichen.
- **rechnerisch konsistent:** Der Prüfer fand keinen Widerspruch (siehe unten). Wird automatisch vergeben.
- **fachlich validiert:** Eine fachliche Quelle (z. B. Hochschule) oder Praxis bestätigt den Wert. Wird nur manuell vergeben.
- **abweichend:** Werte unterscheiden sich, der Kontext kann den Unterschied erklären oder ist unklar. Das ist kein Fehler.
- **nicht abschließend prüfbar:** Die Zuordnung der Werte zueinander ist unklar, etwa weil die Quelle nicht sagt, ob PPFD, Stunden und DLI zusammengehören.
- **widersprüchlich:** Vergleichbare Aussagen unter gleichen Bedingungen sind unvereinbar. Nur dann.

Der **Prüfstatus** sagt, was geprüft wurde. Der **Evidenzgrad** sagt, was für eine Art Quelle dahintersteht (Uni-Extension, Fachbuch, Anbieter, Faustwert, Erfahrungswert Community). Beides wird getrennt gespeichert.

**Automatische Prüfregeln** (Prüfer im Register-Repository, bei Pull Requests und vor Releases per GitHub Actions; die Integration selbst enthält keinen Import):
- **DLI-Rechnung:** DLI = PPFD × Stunden × 0,0036, gültig nur bei konstantem PPFD. Bei veränderlicher Beleuchtung wird PPFD über die Zeit integriert. Geprüft wird nur innerhalb einer **Parametergruppe**, also bei Werten, die die Quelle ausdrücklich als zusammengehöriges Programm für dieselbe Kultur, Phase und Bedingungen angibt. Aus den Grenzen unabhängig veröffentlichter Bereiche wird kein gemeinsames Betriebsprogramm konstruiert.
  - Gruppe vorhanden, angegebener DLI-Bereich liegt nicht vollständig im berechneten Intervall: Hinweis „Kombinationen eingeschränkt". Das zeigt unzulässige Kombinationen, nicht, dass die Einzelwerte falsch sind.
  - Gruppe vorhanden, keine Überlappung: „widersprüchlich".
  - Zuordnung unklar: „nicht abschließend prüfbar".
- **Dauerrechnung:** Summe der Phasen gegen die gesamte Wachstumszeit nur bei ausdrücklich nacheinander liegenden Phasen mit gleichem Zeitbezug (ab Aussaat, Keimung oder Umsetzen). Bei parallelen, wiederkehrenden oder offenen Phasen (mehrjährige Kulturen, fortlaufende Ernte) und bei unklarem Zeitbezug: „nicht abschließend prüfbar".
- **Wertebereiche:** Minimum kleiner gleich Maximum, Einheit bekannt, pH und EC in plausiblen Grenzen (Grenzen sind Faustwerte und stehen als Daten im Prüfer).
- **Quellenabgleich:** Erst wird der Kontext verglichen (Sorte, Phase, Anbauverfahren, Medium, EC-Bezug, Zielsetzung). Weichen Werte ab, entstehen beide Quellenwerte mit der Markierung „abweichend". „Widersprüchlich" gilt nur, wenn der Kontext vergleichbar ist und die Aussagen unvereinbar sind. Überlappende Bereiche sind nicht automatisch gleich, verschiedene nicht automatisch falsch. Der Maintainer entscheidet.
- **Unabhängigkeit:** Bestätigungen zählen nur, wenn die Ursprungsquellen verschieden sind.

**Testfälle:** Die vier Auffälligkeiten und das Cornell-Beispiel werden als feste Testdaten für den Prüfer angelegt, jeweils in den Varianten mit und ohne Parametergruppe bzw. Kontext:
- Erdbeere (PPFD 400–600, 14–16 h, DLI 17–25): als Gruppe berechnet 20,2–34,6, also Hinweis „Kombinationen eingeschränkt". Ohne Gruppe „nicht abschließend prüfbar".
- Asplenium (PPFD 20–40, 24 h, DLI 5–15): als Gruppe berechnet 1,73–3,46, keine Überlappung, also „widersprüchlich". Nur Testfall, keine Nutzpflanze.
- Heidelbeere (1.536 gegen 1.095 Tage): ohne geklärten Zeitbezug „nicht abschließend prüfbar".
- Ackerbohne bei Borgmann (zwei Ansichten, verschiedene Werte, kein Kontext): „abweichend".
- Cornell-Salat: EC-Bezug „Zusatz zum Ausgangswasser" muss nach dem Import erhalten sein.

### Ort, Pflege und Abruf
- [ ] Kuratiertes Register als offene, versionierte Datei in einem **öffentlichen GitHub-Repository** (YAML, Releases). Eine eigene Website ist nicht nötig.
- [ ] Die Software ruft das Register über die Release-Dateien ab und bringt eine **mitgelieferte Offline-Kopie** mit, damit der Betrieb nie vom Abruf abhängt. Der Abruf ist abschaltbar.
- [ ] Abgerufene Daten werden vor der Übernahme gegen das Schema und die Release-Signatur des Maintainers geprüft. Es wird nie Code nachgeladen, nur Daten. Die **Signaturprüfung gehört zum Kern und zu V1**, weil der Abruf in V1 läuft. Ohne gültige Signatur keine Übernahme. Das Vertrauensnetz der Teilnehmer bleibt in M (V2).
- [ ] Der Projektinhaber ist Maintainer. Änderungen laufen über Pull Requests, Quelle und Evidenzgrad werden vor dem Übernehmen geprüft.
- [ ] Werte werden einzeln mit Quelle übernommen, keine Übernahme ganzer Tabellen oder Datenbanken Dritter (siehe [[#Datenregeln für Quellenwerte]] und den Hinweis zu Lizenzen).
- [ ] Kulturen lassen sich zusätzlich lokal anlegen, ohne das Register zu ändern. Lokale Überschreibungen überleben Updates.
- [ ] Startumfang etwa 15 Kulturen aus dem Referenz-Pflanzplan, jederzeit ergänzbar.

### Inhalt pro Kultur
Felder laut Objekttabelle in Abschnitt 3:
- [ ] Stabile ID, botanischer (lateinischer) Name eindeutig, aber änderbar (frühere Namen als Synonyme), Trivialnamen auf Deutsch und Englisch mit Synonymen
- [ ] Alle Wachstumsphasen mit Dauer, gesamte Wachstumszeit
- [ ] Erntezeit: Beginn, Dauer, einmalig oder fortlaufend
- [ ] Erwarteter Ertrag pro Pflanze, Stückgewicht und Kategorie
- [ ] Optional ein Bedarf je Person als Faustwert mit Evidenzgrad, nur als Startvorschlag. Der Nutzer setzt den Bedarf seines Haushalts selbst.
- [ ] Pro Phase: pH, EC (mit Bezug), Lichtbedarf (PPFD, Beleuchtungsdauer, DLI), Temperaturgrenzen, Luftfeuchte, jeweils als Registerwert mit Verweis auf mehrere Quellenwerte
- [ ] Geeignete Anbauverfahren (z. B. Hydroponiksysteme) und Nährstoffzusammensetzung, soweit belegt
- [ ] Saisonale Bedingungen: geeignete Monate, Tageslänge, Temperatur
- [ ] Klimadaten: Temperaturgrenzen (Luft und Wurzelzone), Frostempfindlichkeit, Tageslängen-Reaktion, Dunkelphase, Basistemperatur
- [ ] Lichtklasse (hoch, mittel, niedrig) für die Slot-Zuordnung
- [ ] Pflegeregeln und Mischkultur-Regeln als Daten
- [ ] Quelle, Evidenzgrad und Prüfstatus pro Quellenwert (Evidenzgrad z. B. Uni-Extension, Fachbuch, Anbieter, Erfahrungswert, Faustwert, Erfahrungswert Community)

### Notizen
- [ ] **Registernotiz:** kuratierter Hinweis aus dem Register, in der Software nur lesbar.
- [ ] **Eigene Notiz:** freies Textfeld je Kultur, optional je Sorte. Lokal gespeichert, wird nie übertragen.

## 5 Funktionsbereiche

Die Stufe jedes Bereichs steht unter seiner Überschrift. Abweichende Stufen einzelner Punkte stehen am Ende des Punkts.

### A Anlagenverwaltung
Stufe: #v1
- [ ] Beliebige Gefäßtypen anlegen (Raster, Ring, Einzel) mit Slot-Anzahl, z. B. 8 × 10
- [ ] Spots hinzufügen, entfernen und umbenennen, mit Zuordnung zu einem Kreislauf und optional zu einer Lichtzone und zu eigenen Growlights
- [ ] **Ausrichtung je Gefäßtyp:** Das Ausrichtungsmodell gehört zum Gefäßtyp und bestimmt, welche Himmelsrichtung ein Slot hat, siehe [[#Ausrichtungsmodelle]]
- [ ] **Geometrisches Modell des Gewächshauses:** Grundriss, Höhen (z. B. Traufe und First), Kompasswinkel der x-Achse, Lage und Größe der Verglasung
- [ ] **Position jedes Spots** im Grundriss mit Körperform aus dem Gefäßtyp, etwa Zylinder (Turm), flacher Quader (Wand) oder kleiner Körper (Bucket). Für Boden-Gefäße ist der Standort die einzige Lichtinformation.
- [ ] **Mehrere Gewächshäuser** von Anfang an, im Datenmodell und in der Oberfläche, auch wenn ein Nutzer nur eines hat
- [ ] **Grundriss-Erfassung:** Nullpunkt ist eine frei wählbare Gewächshausecke, Maße in Metern (x, y, z), manuelle Eingabe ohne Skizzenimport. Das Datenmodell erlaubt Polygone, die Oberfläche in V1 nur Rechtecke.
- [ ] **Grundriss-Darstellung:** Das Gewächshaus wird achsparallel gezeigt und nicht zur Himmelsrichtung gedreht. Die Kompassausrichtung wird als Winkel angegeben und mit einem Nordpfeil angezeigt.
- [ ] **Horizontprofil als Umgebungsmodell:** Höhenwinkel der Umgebung (Nachbarhäuser, Bäume) pro Himmelsrichtung, je Gewächshaus erfassbar. #v2
- [ ] Die Verschattungsrechnung auf Basis dieser Geometrie steht in [[#K Geometrisches Modell und Verschattung]]

#### Ausrichtungsmodelle

Hier liegt eine grundlegende architektonische Unterscheidung. Die Gefäße werden im Betrieb **nicht gedreht**, ihre Ausrichtung ist eine feste Eigenschaft der Aufstellung.

| Modell | Typisch für | Ausrichtung der Slots |
|---|---|---|
| **Radial** | Turm | Pro Etage ein Ring mit n Slots, Winkelabstand 360° / n (bei 8 Slots also 45°). Der Etagenversatz bildet versetzt angeordnete Slots ab, Standard 0. Die Formel mit Kompasswinkel und Zählrichtung steht in [[#Modellregeln]]. |
| **Planar** | Pflanzwand | Eine Ausrichtung für die ganze Fläche (Blickrichtung der Vorderseite). Bei beidseitiger Bepflanzung zwei Ausrichtungen, die Rückseite liegt 180° gegenüber. |
| **Keine** | Dutch Bucket, Substratkübel, waagerechte Rinne oder Tisch | Keine gefäßbedingte Ausrichtung. Das Licht ergibt sich aus dem Standort im Gewächshaus. |

- **Speicherung relativ zum Grundriss:** Der Aufstellwinkel eines Spots wird relativ zur x-Achse des Grundrisses gespeichert. Der Kompass-Azimut ergibt sich aus dem Kompasswinkel des Gewächshauses plus dem Aufstellwinkel (Leitprinzip 3). So bleibt alles stimmig, wenn der Kompasswinkel später korrigiert wird. Eingabe und Anzeige sind wahlweise als Himmelsrichtung möglich.
- **Winkelkonvention:** wie beim Kompass, 0° = Norden, im Uhrzeigersinn. Der Slot-Index zählt von oben gesehen im Uhrzeigersinn. Das ist der Standard, beim Gefäßtyp umkehrbar (Faktor d in [[#Modellregeln]]).
- **Kombinierbar:** Geometrie-Art und Ausrichtungsmodell sind unabhängig, z. B. Ring + radial = Turm, Raster + planar = Pflanzwand, Raster + keine = waagerechter Tisch.

> [!tip] Konsequenz für die Struktur
> Neue Gefäßtypen entstehen als Daten aus Geometrie-Art und Ausrichtungsmodell, ohne die Software zu ändern (Leitprinzip 1).

### B Bepflanzung und Planung
Stufe: #v1
- [ ] Pflanzungen anlegen, verschieben (auch Umsetzen aus der Anzucht), beenden, als Ereignisse mit Zeitpunkt und als Belegungsintervalle je Slot. Geplante Termine und tatsächliche Ereignisse sind getrennt, überlappende Belegungen werden abgewiesen.
- [ ] **Jahreskalender:** Was steht wo, was wird wann frei, was wird wann reif
- [ ] Rotation: Frei werdende Slots bekommen Nachsaat-Vorschläge
- [ ] **Versorgungsplanung:** erwartete Erntemengen (aus dem Ertrag pro Pflanze) und Erntezeiten über das Jahr, verglichen mit dem Bedarf des Haushalts (Personenzahl × Bedarf je Person, über alle Gewächshäuser zusammen)
- [ ] **Überversorgung vermeiden:** Übersteigt die geplante Erntemenge einer Kultur oder Kategorie den Bedarf über die Toleranz hinaus, warnt die Software beim Anlegen der Pflanzung. Sie schlägt weniger Pflanzen oder Slots vor, gestaffelte Aussaat statt einer großen Menge oder eine andere Kultur für die frei werdenden Slots. Besonders relevant bei Kräutern und fortlaufend geernteten Kulturen, bei denen wenige Pflanzen über lange Zeit liefern. Gewollter Überschuss (Haltbarmachen, Verschenken) wird als eigener Bedarf mit Zweck erfasst und löst keine Warnung aus.
- [ ] **Unterversorgung:** Lücken im Jahresverlauf je Kultur oder Kategorie werden sichtbar, mit Vorschlag für Aussaattermine (Rückwärtsplanung)
- [ ] **Autarkiegrad (Prognose):** Anteil des Bedarfs, den die geplanten Ernten decken, je Kultur, je Kategorie, je Monat und je Jahr. Über 100 % wird nicht als Autarkie gezählt, sondern als Überschuss getrennt ausgewiesen. Ein Gesamtwert über alle Kulturen wird nur nach Masse und mit Hinweis gebildet, weil Kräuter sonst kaum ins Gewicht fallen. Ohne Bedarf ist der Autarkiegrad „unbekannt".
- [ ] **Tank-Konfliktprüfung:** Warnung, wenn Kulturen am selben Kreislauf nicht zusammenpassen (pH/EC-Bereiche)
- [ ] **Wuchshöhe und Platzbedarf in Türmen und Wänden:** Jede Kultur hat (ggf. je Wachstumsphase) einen Platzbedarf in der Senkrechten, **vorzeichenbehaftet**: positiv = die Pflanze wächst oder rankt nach oben über den Slot hinaus (Tomate, Gurke, Bohne), negativ = sie hängt nach unten (Erdbeerranken, Hängepflanzen). Aus Wuchshöhe, Slot-Position (z) und dem Etagen- bzw. Reihenabstand des Gefäßtyps berechnet die Software automatisch, welche Nachbar-Slots darüber und darunter dadurch **belegt oder eingeschränkt** sind. Ein Slot, der in den Wuchsraum einer Pflanzung ragt, gilt als gesperrt: `check_planting` meldet den Konflikt, Slot-Vorschläge und Rotation überspringen ihn, die Übersicht zeigt „Etage freigelassen". Die Sperre wird **abgeleitet, nicht gespeichert**, und gilt nur für die Dauer der Belegung (bei phasenabhängiger Höhe für die jeweilige Phase, im Zweifel für die größte Höhe der Pflanzung, mit Hinweis). Auch die Gegenrichtung wird geprüft: Eine neue Pflanzung ist nicht zulässig, wenn ihr eigener Wuchsraum einen bereits belegten Nachbar-Slot erreicht. Nach oben begrenzen Gewächshaushöhe und Growlight-Montagehöhe (Modul E) den Raum, nach unten Boden bzw. die Grundfläche des Gefäßes. Fehlt die Wuchshöhe einer Kultur, ist das Ergebnis „unbekannt", nicht „kein Platzbedarf"; die Software erfindet keinen Wert, die Höhe kommt mit Quelle aus dem Register oder vom Nutzer. Betrifft Gefäße mit Etagen oder Reihen übereinander (Türme, Wände), nicht Tische mit einer Ebene. #v1
- [ ] **Rückwärtsplanung:** Wunsch-Erntewoche → Aussaat- und Umsetzdatum
- [ ] **Ernten erfassen:** Teil- oder Endernte, Gewicht optional, sonst Stückzahl. Ohne Eingabe gibt es eine Ertragsschätzung aus dem Standardertrag, einmal je Pflanzung und getrennt von den Ernten gespeichert, nie je Ernteereignis (siehe [[#Modellregeln]]).
- [ ] Kulturansicht mit Registerdaten, Registernotiz (nur lesbar), eigener Notiz und Community-Statistik
- [ ] Slot-Vorschläge nach Lichtklasse, Ausrichtung und Etage #v2
- [ ] Mischkultur-Regeln aus dem Register (z. B. dominante Minze, Beschattung durch Gurke) #v2
- [ ] Automatische Slot-Zuordnung als Optimierung #später

### C Saisonalität und Klima
Stufe: #v1
- [ ] **Saisonmodi** frei anlegbar, mitgeliefert als Preset: Hauptsaison, Übergang, Überwintern, Pause. Wechsel nach Messwerten, Vorhersage und der Empfehlung aus L oder manuell.
- [ ] Pflanzfenster pro Kultur und Monat aus den saisonalen Bedingungen und Klimadaten
- [ ] Ein- und Auswintern als Checklisten (Tanks leeren und reinigen, Sonden lagern und kalibrieren, Probelauf)
- [ ] **Prognose über Wärmesumme und Licht (DLI)** statt fester Tage. Ein kaltes Frühjahr verschiebt Termine automatisch. #v2
- [ ] Gewächshaus-Klimaprofil, das aus gemessenen Verläufen lernt #v2
- [ ] Vorausschauende Vorbereitung bei Frost- und Hitzevorhersage #v2
- [ ] Wirtschaftlichkeit je Monat: Lohnen sich Zusatzlicht und Heizung für diese Kultur? #später

### D Nährlösung, Tank und Material
Stufe: #v1
- [ ] Füllstand und **Prognose „Tank leer in X Tagen"** aus dem Verbrauch
- [ ] **Düngervorrat** in ml, abgebucht über die Dosiermengen, mit Nachbestell-Warnung
- [ ] Rezepte pro Phase und Kreislauf mit Düngermengen je Liter
- [ ] **Tankwechsel nach Zustand** statt nach Kalender (Nachfüllvolumen seit Wechsel, EC-Drift)
- [ ] Plausibilitätsregeln, z. B.: Steigt der EC, während der Füllstand sinkt, ist Wasserentzug (Verdunstung, Wasseraufnahme der Pflanzen) wahrscheinlicher als Nährstoffmangel, also Wasser nachfüllen statt Dünger dosieren. Die Regeln sind als Faustwerte gekennzeichnet. #v2
- [ ] Warnung bei Sondendrift, wenn die Kalibrierung zu lange zurückliegt #v2
- [ ] Regenwasser-Hinweise (weiches Wasser, schwacher Puffer, Dachmaterial) #später

### E Lichtsteuerung
Stufe: #v1
- [ ] **Growlights frei anlegbar:** beliebig viele, jederzeit hinzufügen, ändern und entfernen, ohne Vorgabe zu Anzahl oder Art. Eigenschaften siehe [[#Growlight-Eigenschaften]].
- [ ] **Flexible Zuordnung:** Ein Growlight gehört zu einem Spot (Beispiel: Turm A und B bleiben ohne Lampen, nur Turm C bekommt welche), zu einer Lichtzone mit mehreren Spots oder zum ganzen Gewächshaus. Spots ohne Growlight laufen nur mit Tageslicht. Die Zuordnung lässt sich jederzeit ändern.
- [ ] Steuerplan pro Lichtzone oder pro Growlight (exklusiv, siehe Steuerzuständigkeit in [[#Modellregeln]]) mit ununterbrochener Dunkelphase. Die Dauer kommt je Kultur aus dem Register, der Standardwert ist als Faustwert gekennzeichnet. Brauchen Kulturen einer Zone Unterschiedliches, warnt die Software (wie bei der Tank-Konfliktprüfung).
- [ ] Zonen für unterschiedliche Lichtfarben und Spotgruppen
- [ ] **Steuerung nach DLI-Ziel** statt Uhrzeit, Tageslicht wird angerechnet, Kunstlicht füllt auf. Voraussetzung ist ein **absolutes** Tageslicht-DLI aus einer PAR- oder Lichtmessung. Der relative Lichtfaktor aus K genügt dafür nicht. Ohne Messung ist die DLI-Steuerung nicht verfügbar (Status „unbekannt"). Sie braucht außerdem eine Steuerfreigabe. #v2
- [ ] Relativer Lichtfaktor pro Slot aus dem Verschattungsmodell, siehe [[#K Geometrisches Modell und Verschattung]], für Vergleich und Slot-Vorschläge. Mit Messungen an einigen Slots lässt sich daraus eine absolute Schätzung je Slot ableiten (Status „geschätzt"). #v2
- [ ] Strompreis-Optimierung #später

#### Growlight-Eigenschaften

| Stufe | Eigenschaft |
|---|---|
| **Pflicht** | Name |
| | HA-Entität (Licht oder Schalter) |
| | Zuordnung (Spot, Lichtzone oder Gewächshaus) |
| | Leistung bei 100 % in W |
| **Empfohlen** | Dimmbar ja/nein, mit Dimm-Entität und Mindest-Dimmstufe |
| | Lichtleistung als PPF in µmol/s oder als Effizienz in µmol/J (dann gilt PPF = W × Effizienz) |
| | Abstrahlwinkel |
| | Position, Montagehöhe und Blickrichtung (für das Geometriemodell) |
| **Optional** | Spektrum als Preset (Vollspektrum, Rot/Blau) oder eigene Anteile für Blau, Grün, Rot und Fernrot |
| | Betriebsstunden, automatisch gezählt, für Wartungserinnerungen |
| | Standby-Leistung |

- PPF statt PPFD, weil PPFD vom Abstand abhängt und PPF eine reine Lampeneigenschaft ist. Das PPFD pro Slot schätzt die Software aus PPF, Höhe und Abstrahlwinkel.
- Herstellerangaben sind oft unter Idealbedingungen gemessen, deshalb bleibt die Kalibrierung per Sensor wichtig.
- Fehlende Werte ergeben den Status „unbekannt" für die abhängigen Ergebnisse (z. B. PPFD je Slot). Hat das Growlight einen Growlight-Typ mit belegten Werten, gelten diese, das Ergebnis ist dann „geschätzt".

### F Erinnerungen und Aufgaben
Stufe: #v1
- [ ] Wiederkehrend: Tankwechsel, Sondenkalibrierung, Reinigung von Pumpen und Leitungen, Schädlingskontrolle
- [ ] Phasenbezogen aus den Pflegeregeln des Registers: z. B. Ausgeizen, Rankhilfe, Ausläufer entfernen, Rückschnitt, Bestäubungshilfe in der Blütephase (z. B. Tomate, Paprika, Erdbeere)
- [ ] Zustellung über HA-Benachrichtigungen und To-do-Listen

### G Überwachung und Betriebssicherheit
Stufe: #v1
- [ ] **Bewässerungs-Watchdog:** Durchfluss pro Ventilzyklus und Spot prüfen (z. B. bei Türmen), bei Ausfall eskalierend warnen
- [ ] Wartungsmodus: setzt eine Sperre für Dosierung und Pumpe mit Ablaufzeit auf dem Gerät. Das Gerät hebt sie selbst auf, auch bei HA-Neustart oder Verbindungsabbruch (siehe [[#Modellregeln]])
- [ ] Wasseraufnahme als Vitalzeichen (Verbrauch pro Kreislauf, bereinigt um Temperatur und Licht) #v2
- [ ] Krankheitsrisiko aus Messwerten (hohe Luftfeuchte bei kühler Nacht, zu warme Nährlösung). Die Schwellen sind Faustwerte und als solche gekennzeichnet. #v2
- [ ] Kopplung mit Lastabwurf: welche Verbraucher dürfen bei Bedarf abgeschaltet werden, welche nie #später

### H Anzucht und Saatgut
Stufe: #v2
- [ ] Anzucht als Pflanzung in einem Anzucht-Spot (Gefäßtyp Anzuchtschale als Preset), mit Anzuchtphasen und Dauer je Phase
- [ ] Saatgutlager mit Sorte, Menge, Kaufdatum und Hinweis auf eine Keimprobe bei altem Saatgut

### I Auswertung und Ertrag
Stufe: #v2
- [ ] Auswertung der erfassten Ernten (siehe B): echte Erträge je Kultur und Sorte, verglichen mit dem erwarteten Ertrag pro Pflanze
- [ ] **Lerneffekt:** Abweichung zwischen Soll- und Ist-Reifezeit korrigiert künftige Prognosen
- [ ] Kosten pro kg Ernte (Strom, Heizenergie aus L, Dünger, Saatgut) je Kultur
- [ ] **Versorgungsbilanz** gegen die Versorgungsziele, Lücken im Jahresplan sichtbar
- [ ] **Autarkiegrad (Ist)** aus gemessenen Ernten gegen den Bedarf, je Kultur, Kategorie, Monat und Jahr, mit Überschuss getrennt. Ertragsschätzungen werden getrennt ausgewiesen und nicht als Ist gezählt (siehe [[#Modellregeln]]). Vergleich Prognose gegen Ist korrigiert die Planung im Folgejahr.
- [ ] Slot-Lebenslauf über die Jahre, um systematisch schwache Slots zu erkennen
- [ ] Saisonrückblick und Sortenvergleich
- [ ] Schädlingszählung (z. B. Gelbtafeln) als Trend mit Schwelle #später

### J Bedienung und Planung im Voraus
Stufe: #v1
- [ ] **Panel in der Seitenleiste** für Grundriss, Planung, Wärmesystem und Datenpflege
- [ ] Dashboard-Karte als Übersicht: Spots, Belegung, Ampel je Kreislauf, nächste Aufgaben, Autarkiegrad und Überschusswarnungen
- [ ] Simulationsmodus (Leitprinzip 9)
- [ ] **Erntekorb der Woche** mit Verwertungs- und Haltbarkeitshinweisen #v2
- [ ] **Sandbox-Jahr:** eine komplette Saison als Szenario planen und Varianten vergleichen #v2
- [ ] QR-Code pro Slot, Ernte und Neubepflanzung direkt buchen #später
- [ ] HA Assist für Fragen wie „Was kann ich diese Woche ernten?" #später
- [ ] Urlaubs-Abgleich mit dem Kalender und Einseiter für die Vertretung #später
- [ ] Speiseplan-Kopplung #später

### K Geometrisches Modell und Verschattung
Stufe: #v2 (die Geometriedaten selbst gehören zu A, Stufe #v1)

> [!note] Einordnung
> Aus Geometrie und Sonnenstand lässt sich die **direkte** Besonnung gut berechnen. Die tatsächliche Lichtmenge hängt zusätzlich von Wolken (diffuses Licht) und der Verglasung ab. Das Modell liefert deshalb einen **relativen** Lichtfaktor pro Slot, keine absolute Lichtmenge und keinen Wärmeertrag.
>
> Drei Größen sind getrennt, jede mit eigenen Voraussetzungen:
> - **Relative direkte Besonnung** je Slot: aus Geometrie, Sonnenstand und Horizontprofil (K).
> - **Absolutes PPFD und DLI:** aus Messung oder einem geeigneten Strahlungsmodell mit Diffusanteil und PAR-Transmission (E). Ohne beides „unbekannt".
> - **Solarer Wärmegewinn** in W bzw. kWh: aus der Einstrahlung auf die Verglasungsflächen und dem Gesamtenergiedurchlass (L). PAR-Transmission und Gesamtenergiedurchlass sind verschiedene Größen, ein Lichtfaktor allein liefert keinen Wärmeertrag.
>
> Kalibrierung verbessert eine Näherung, ersetzt aber keine fehlende physikalische Grundlage.

**Anforderungen**
- [ ] Sonnenstand: live aus der HA-sun-Entität, für Tages- und Jahresverläufe für beliebige Zeitpunkte berechnet (siehe Technische Rahmenbedingungen)
- [ ] Volle Geometrie mit einfachen Körpern (Zylinder, Quader), kein Pauschalfaktor
- [ ] Schattenwurf der Körper (Spots, Gewächshausrahmen) und der Umgebung (über das Horizontprofil) auf die Slots, zu einem Zeitpunkt und als Tagesverlauf
- [ ] Ergebnis pro Slot: direkter Besonnungsanteil als Tageskurve und als Tageswert (relativ)
- [ ] Jahresverlauf: Tiefer Sonnenstand im Winter verlängert Schatten, das Modell zeigt das pro Saisonmodus
- [ ] **Verglasungs-Presets** (Glas, Doppelstegplatten, Folie) mit überschreibbarer Transmission, dazu Rahmenverschattung
- [ ] **Kunstlicht-Beitrag:** Growlights sind Lichtquellen im Modell (Position, Höhe, Blickrichtung, Abstrahlwinkel, ohne Gehäuse und Eigenschatten). Pro Slot ergibt sich daraus der Anteil von Tageslicht und Kunstlicht.
- [ ] Kalibrierung mit Lichtsensor oder PAR-Messung an einigen Slots
- [ ] Planungsmodus: Spots testweise verschieben und die Wirkung auf die Besonnung sehen, bevor etwas aufgestellt wird
- [ ] Diffusanteil als eigener Grundanteil, abhängig von der Höhe im Turm und von der Abschirmung durch Nachbarkörper #später

**Nutzen**
- Slot-Vorschläge nach Lichtklasse der Kultur
- Warnung, wenn eine Pflanze an ihrem Slot zu wenig Licht bekommt
- Lichtsteuerung: Kunstlicht gleicht den Fehlbetrag pro Zone aus (nur mit absolutem DLI aus Messung, siehe E)
- Verschattung der Verglasungsflächen durch die Umgebung (Horizontprofil) für den solaren Wärmegewinn in L. Den Gewinn selbst rechnet L.

**Technische Rahmenbedingungen**
- Die sun-Entität liefert nur den **aktuellen** Sonnenstand. Sie aktualisiert sich je nach Sonnenhöhe in Intervallen, tagsüber grob alle 4 Minuten (laut der HA-Änderung #23832, aktuelle Intervalle nicht geprüft). Für Live-Werte genügt das.
- Für Tageskurven, Jahresverläufe, Planungsmodus und Szenarien wird der Sonnenstand für beliebige Zeitpunkte berechnet. Home Assistant nutzt dafür selbst die Bibliothek **astral**, und der Sun-Helper von HA liefert den konfigurierten Standort. Der HA-Entwicklerblog behandelt Custom Integrations, die Sun-Helper oder astral direkt verwenden, als üblichen Fall. Da astral mit HA installiert ist, entsteht keine zusätzliche Abhängigkeit. Die aktuelle Schnittstelle prüft Claude Code vor der Nutzung.
- Die Schattenrechnung ist eine schlanke **eigene Berechnung** hinter der Schnittstelle „Verschattung", siehe [[#8 Entscheidungen]].
- pvlib käme nur infrage, falls Strahlungsmodelle (z. B. Klarhimmel-Einstrahlung) hinzukommen, und nur nach geprüfter Installierbarkeit. pybdshadow und pyny3d wurden betrachtet und nicht gewählt.

### L Wärme und Energie (Solarthermie)
Stufe: #v1 für Erfassung, Messwerte, Energieverbrauch und Zeitreihen. Modell, Steuerung, Saisonempfehlung und Selbstkorrektur #v2.

> [!info] Vorhandenes Material
> Im VS-Code-Projekt auf dem PC des Projektinhabers liegt bereits viel Material zur Solarthermie, das übernommen werden kann. Claude Code sichtet es dort, bevor es dieses Modul und sein Datenmodell entwirft (Arbeitsanweisung, Schritt 4).

**Anlage erfassen**
- [ ] Wärmesystem als eigener Integrationseintrag, unabhängig von den Gewächshäusern. Mehrere Wärmesysteme sind möglich.
- [ ] **Beliebig viele Kollektorfelder**, jedes mit eigener Fläche, Ausrichtung (Azimut), Neigung, Kollektortyp und optional eigenem Horizontprofil
- [ ] **Beliebig viele Kollektortypen** als Vorlagen, mit Kennwerten nach EN ISO 9806 aus Datenblatt oder Solar-Keymark-Zertifikat (mindestens η0, a1, a2 und Einfallswinkelkorrektur). Ohne Eintrag bleiben die Werte „nicht gesetzt".
- [ ] Wärmespeicher mit Volumen, Temperaturfühlern und Verlustkennwert
- [ ] **Wärmebezieher mit Priorität:** Heizzonen und Nährlösungskreisläufe, je Gewächshaus getrennt, dazu Fremdbezieher (z. B. Haus, Trinkwasser, Whirlpool). Fremdbezieher steuert die Software nicht. Sie berücksichtigt deren Bedarf aus Messwert, Profil oder Schätzung, damit nicht alles dem Gewächshaus zugerechnet wird.
- [ ] Zusatzheizungen (elektrisch) mit HA-Entität, Leistung, zugeordneten Beziehern und Energiezähler
- [ ] Messwerte zuordnen: Kollektor-, Speicher-, Vorlauf- und Rücklauftemperaturen, Durchfluss oder Wärmemengenzähler, Energiezähler
- [ ] Energieverbrauch und Kosten je Zusatzheizung und Bezieher, als Grundlage für I (Kosten pro kg) und C (Wirtschaftlichkeit)

**Wärmemodell** #v2
- [ ] Ertrag je Kollektorfeld aus der Einstrahlung auf die Kollektorebene, der Fläche und der Kollektorkennlinie (Wirkungsgrad abhängig von Temperaturdifferenz und Einstrahlung), mit Verschattung über das Horizontprofil
- [ ] Einstrahlungsprognose je Feld aus einer austauschbaren Quelle. Standard ist Open-Meteo mit der Variablen `global_tilted_irradiance`, die für Neigung und Azimut je Feld abgefragt wird.
- [ ] Wärmebedarf je Heizzone aus Wärmeverlust und solarem Gewinn, je Nährlösungskreislauf aus seinen Verlusten. Der solare Gewinn ergibt sich aus der Einstrahlung auf die Verglasungsflächen (gleiche Quelle wie bei den Kollektoren), dem Gesamtenergiedurchlass und der Verschattung durch das Horizontprofil. Ohne Gesamtenergiedurchlass ist er „unbekannt", nicht null.
- [ ] **Verteilung nach Priorität:** zuerst die vorrangigen Bezieher, der Rest geht an nachrangige. Nicht gedeckter Bedarf wird der Zusatzheizung zugewiesen oder gemeldet. Die tatsächliche Vorrangschaltung macht die Regelung auf Geräteebene, das Modell bildet sie ab.
- [ ] Zeitschritt stündlich, feiner, wenn die Quelle es liefert

**Steuerung der Elektroheizung** #v2
- [ ] Die Integration plant den Bedarf, den die Solarthermie nicht deckt, und setzt Sollwerte und Freigabefenster für die Zusatzheizungen. Thermostat, Frostschutz und Lastabwurf bleiben auf dem Gerät (Leitprinzipien 5 und 10).
- [ ] Optional bevorzugt bei PV-Überschuss oder günstigem Strompreis (Strompreis-Quelle des Gewächshauses, PV-Überschuss als HA-Entität)

**Saisonende-Empfehlung** #v2
- [ ] Die Software empfiehlt je Gewächshaus und Kultur, wann die Saison enden sollte: wenn Solarwärme und ein festgelegtes Budget für Zusatzheizung die Mindesttemperaturen der Kulturen nicht mehr halten oder das Licht (DLI) nicht mehr reicht. Analog empfiehlt sie den Saisonbeginn.
- [ ] Die Empfehlung fließt in den Wechsel der Saisonmodi (C) ein. Entschieden wird manuell oder nach Regel.

**Selbstkorrektur** #v2
- [ ] Prognose und Messung werden laufend verglichen. Daraus lernt die Software Korrekturfaktoren je Kollektorfeld, den Wärmeverlust-Kennwert je Gewächshaus und die Speicherverluste.
- [ ] Begrenzte Lernrate, Ausreißer werden verworfen, der Verlauf der Korrekturen ist sichtbar und zurücksetzbar.
- [ ] Nach jeder Saison wird die Saisonende-Regel mit den echten Erträgen und Kosten abgeglichen.
- [ ] Voraussetzung ist eine Messung der gelieferten Wärme (Wärmemengenzähler oder Vorlauf, Rücklauf und Durchfluss). Ohne sie korrigiert die Software nur eingeschränkt über den Temperaturverlauf.

**Zeitreihen: HA-Recorder und InfluxDB**
- [ ] Die Zeitreihen-Schnittstelle gehört zum Kern und steht allen Modulen zur Verfügung.
- [ ] Lesend: HA-Recorder als Standard, InfluxDB optional, für Kalibrierung, Selbstkorrektur, Klimaprofil (C) und Auswertung (I)
- [ ] Schreibend: InfluxDB optional, für Prognosen, berechnete Werte und Empfehlungen, nur in eigene Measurements mit festem Präfix. Fremde Daten werden nie geändert oder gelöscht.
- [ ] Unterstützt wird zuerst die InfluxDB-Version, die das vorhandene Material im VS-Code-Projekt nutzt. Weitere Versionen kommen über dieselbe Schnittstelle. Zugangsdaten nur im Integrationseintrag.

**Referenz:** SunPeek ist Open-Source-Software für Leistungsprüfung und Monitoring großer Solarthermieanlagen nach ISO 24194. Sie dient als Referenz für die Selbstkorrektur, die Eignung für Kleinanlagen ist nicht geprüft.

### M Rückmeldungen und Vertrauensnetz
Stufe: #v2

**Rückmeldung aus der Software**
- [ ] Je Kultur und Phase: Bewertung der Zielwerte (passt, zu hoch, zu niedrig je Wert), Eignung der Kultur (von sehr gut bis sehr schlecht geeignet), optional Kontext (Systemart, Gefäßtyp, Saison, grobe Klimazone, Ertrag) und ein Kommentar
- [ ] Nur auf ausdrücklichen Wunsch, mit Vorschau vor dem Senden. Keine genauen Standortdaten, keine Personendaten. Eigene Notizen werden nie übertragen.

**Übermittlung ohne zentralen Server**
- [ ] **Standard:** Die Software erzeugt einen vorausgefüllten Link auf ein Issue-Formular im Register-Repository und öffnet ihn. Der Nutzer sendet mit seinem eigenen GitHub-Konto ab, in HA liegt kein Token. GitHub erlaubt, Titel, Text, Vorlage und eigene Textfelder von Issue-Formularen per URL vorauszufüllen. Labels lassen sich per URL nur mit Berechtigung setzen, deshalb setzt sie die Vorlage. Zu lange URLs lehnt GitHub ab, die Rückmeldung bleibt daher kompakt.
- [ ] **Optional:** direkt aus der Software über die GitHub-API mit einem eng begrenzten Token des Nutzers, nur für Issues im Register-Repository

**Automatische Verarbeitung in GitHub**
- [ ] GitHub Actions prüfen Format und Signatur, ordnen die Rückmeldung dem Vertrauensnetz zu und aktualisieren eine Statistik je Kultur: Anzahl Bestätigungen und Abweichungen sowie die Eignungsbewertung, getrennt nach vertrauenswürdig und unbestätigt.
- [ ] Bei deutlichen Abweichungen erstellen sie einen Pull Request mit Änderungsvorschlag. Zielwerte ändern sich nie automatisch, den Merge macht der Maintainer.
- [ ] Rückmeldungen und Statistik liegen als Daten im Repository. Jede Kopie ist damit vollständig, Spiegel auf anderen Hosts sind möglich.
- [ ] In der Software erscheint die Statistik neben dem Zielwert, mit dem Evidenzgrad „Erfahrungswert Community (n = …)".

**Vertrauensnetz (Chain of Trust)**
- [ ] Jede Installation erzeugt lokal ein Schlüsselpaar (Ed25519). Der private Schlüssel bleibt in Home Assistant und damit in dessen Sicherungen.
- [ ] Der öffentliche Schlüssel wird mit der ersten Rückmeldung registriert und ist an das GitHub-Konto gebunden, das ihn eingereicht hat.
- [ ] Vertrauensanker ist der Schlüssel des Maintainers. Vertrauenswürdige Teilnehmer können weitere mit einer signierten Vertrauensaussage bestätigen. Vertrauen wird nur über wenige Stufen weitergegeben, die Tiefe legt der Maintainer fest. Widerruf ist jederzeit möglich.
- [ ] Rückmeldungen mit Vertrauenspfad zählen voll, unbestätigte werden getrennt ausgewiesen. Das schützt gegen massenhaft angelegte Fake-Konten.
- [ ] Bewusst einfacher als das PGP-Web-of-Trust: ein Anker, wenige Stufen, keine Treffen zum Schlüsselsignieren.
- [ ] **Signierte Releases** #v1 (Prüfung im Kern, siehe [[#Ort, Pflege und Abruf]]): Der Maintainer signiert Register-Releases lokal, sein privater Schlüssel liegt nie im Repository oder in GitHub Actions. Die Software prüft die Signatur vor jedem Update mit dem eingebauten öffentlichen Schlüssel. Das schützt gegen eine Übernahme des Repositorys und manipulierte Spiegel. Ein offline verwahrter Ersatzschlüssel erlaubt Schlüsselwechsel und Widerruf.
- [ ] Welche Signaturbibliothek in Home Assistant ohnehin verfügbar ist, prüft Claude Code vor der Umsetzung, wegen V1 schon bei der Register-Quelle. #v1

## 6 Aufbau in Abschnitten

Nach Leitprinzip 13 steht das **Skelett vollständig** ab dem ersten Schritt. Die Stufen legen nur fest, in welcher Reihenfolge die Dummys mit echter Logik gefüllt werden.

**Regeln für das Skelett**
- Jeder Funktionsbereich (A bis M) ist von Anfang an ein eigenes Modul mit definierter Schnittstelle.
- Das Datenmodell ist von Anfang an vollständig, einschließlich der Felder für spätere Funktionen (optional, mit neutralem Standard), und hat eine Schemaversion.
- Ein Dummy gibt ein Ergebnis mit dem Status „nicht implementiert" zurück (Leitprinzip 16), nicht „kein Schatten", „keine Warnung" oder „kein Wärmeertrag". Er meldet sich in der Oberfläche so und löst keine Steuerung aus. Nachgelagerte Module behandeln das wie „unbekannt".
- Jedes Modul hat von Anfang an einen Test für seine Schnittstelle. Wird ein Dummy durch echte Logik ersetzt, muss derselbe Test bestehen.
- Austauschbare Teile liegen hinter Schnittstellen, damit Implementierungen wechselbar sind: Verschattung, Sonnenstand-Quelle, Einstrahlungsprognose, Register-Quelle (eigenes Register oder Adapter), Zeitreihen-Quelle und -Ziel (HA-Recorder, InfluxDB), Benachrichtigung, Rückkanal zum Register.
- Befüllt wird ein Abschnitt nach dem anderen, jeder Abschnitt ist für sich im Simulationsmodus testbar.

**Erste Session: Skelett mit Durchstich**

Dieses Vorgehen heißt „Walking Skeleton" und ist etablierte Praxis. Ob es bei diesem Projekt besser läuft als ohne Skelett, ist nicht belegt. Die Risiken sind aber beherrschbar:
- **Zu viel Abstraktion:** Wer viele Module mit Schnittstellen entwirft, bevor eine davon echte Logik hat, rät bei manchen Schnittstellen falsch. Das kostet später, weil alles daran hängt.
- **Ein Skelett, das nicht läuft:** Stubs, die nie in Home Assistant geladen wurden, verstecken Fehler in Manifest, Config Flow und Entity-Registrierung bis spät.

Maßnahmen dagegen:
- Das Skelett muss **in Home Assistant tatsächlich laden**: Integration installiert sich, Config Flow läuft, mindestens eine Entität und das Panel erscheinen, Tests laufen.
- Mindestens **ein dünner Durchstich** von der Datenschicht bis zur Entität (Gewächshaus → Spot → Slot → Pflanzung), damit das Datenmodell wirklich geprüft wird.
- Das **vollständige Datenmodell** mit Schemaversion, alle Funktionsmodule nur als Schnittstelle mit Dummy.
- Die Konventionen stehen in `CLAUDE.md`, der Füllstand in `docs/STATUS.md`.

Ablauf:
1. Session 1 baut Skelett und Durchstich (Arbeitsanweisung am Dateianfang).
2. Danach prüft der Projektinhaber die Struktur, bevor Stubs gefüllt werden. Hier lohnt der Opus-Advisor, weil Fehler an dieser Stelle später am meisten kosten.
3. Dann werden die Stubs Abschnitt für Abschnitt in der Reihenfolge der Stufen gefüllt, ein Abschnitt pro Session.

Vorlage: Als Startpunkt für die HA-Integration gibt es `ludeeus/integration_blueprint` mit Manifest, Config Flow, Übersetzungen und Tests. Ein Ableger von jpawlowski ist laut seiner Beschreibung auf HA 2026.8+ ausgelegt und bringt einen Devcontainer mit Test-HA-Instanz mit (im Detail nicht geprüft). Aktualität und Kompatibilität werden vor der Wahl geprüft.

Modellwahl (Hinweis für den Projektinhaber, nicht für Claude Code): Sonnet als Hauptmodell mit Opus als Advisor (`/advisor opus`). Die Funktion ist in Claude Code experimentell (ab Version 2.1.98). Claude entscheidet selbst, wann er den Advisor fragt, steuern lässt sich das nur über den Prompt. Die Arbeitsanweisung enthält dafür den Satz zur Konsultation vor der Strukturentscheidung.

**Füll-Reihenfolge**

Verbindlich sind die Stufen-Tags in Abschnitt 5 (`#v1`, `#v2`, `#später`). Die Tabelle fasst sie nur zusammen.

| Stufe | Wird mit echter Logik gefüllt |
|---|---|
| **V1 (Kern)** | Anlagenverwaltung (mehrere Gewächshäuser, Gefäßtypen, Ausrichtung, Geometriedaten, Grundriss-Darstellung), Kulturen-Register mit Quellenwerten, Evidenz und Prüfstatus, erweiterten Kulturdaten und Notizen, Register-Prüfer (im Register-Repository), Signaturprüfung der Register-Releases, Steuerfreigabe, Ergebnisstatus, Ereignisse und Belegungen, Bepflanzung, Jahreskalender, Rotation, Versorgungsplanung mit Haushalt und Bedarf, Überversorgungswarnung, Autarkiegrad-Prognose, Tank-Konfliktprüfung, Rückwärtsplanung, Ernte-Erfassung, Saisonmodi, Pflanzfenster, Ein- und Auswintern, Tankprognose, Düngervorrat, Rezepte, Tankwechsel nach Zustand, Lichtsteuerung mit frei anlegbaren Growlights und Dunkelphase, Erinnerungen, Bewässerungs-Watchdog, Wartungsmodus, Wärmesystem erfassen (Kollektorfelder, Kollektortypen, Speicher, Bezieher mit Priorität, Zusatzheizungen), Messwerte und Energieverbrauch, Zeitreihen (HA-Recorder, InfluxDB), Panel, Dashboard-Karte, Simulationsmodus |
| **V2** | Horizontprofil, Verschattungsmodell mit Lichtfaktor pro Slot (Verglasungspresets, Kunstlicht), Prognosen über Wärmesumme und DLI, Klimaprofil, Frost- und Hitzevorbereitung, DLI-Steuerung, Slot-Vorschläge, Mischkultur-Regeln, Plausibilitätsregeln, Sondendrift, Vitalzeichen, Krankheitsrisiko, Anzucht und Saatgut, Auswertung und Lerneffekt, Erntekorb, Sandbox-Jahr, Wärmemodell mit Prognose und Verteilung nach Priorität, Steuerung der Elektroheizung, Saisonende-Empfehlung, Selbstkorrektur, Rückmeldungen und Vertrauensnetz der Teilnehmer |
| **Später** | Optimierungs-Solver, Wirtschaftlichkeit je Monat, Strompreis-Optimierung, Regenwasser-Hinweise, Lastabwurf-Kopplung, Diffusanteil, Schädlingszählung, QR-Codes, Assist, Urlaubs- und Speiseplan-Kopplung |

## 7 Evidenzstatus und Annahmen

> [!note] Ehrliche Einordnung
> Vieles hier sind Faustwerte oder Annahmen. Sie sind im Register und in der Oberfläche als solche gekennzeichnet und werden belegt, bevor sie als gesichert gelten.

| Punkt | Status |
|---|---|
| Hydroponische pH/EC-Zielwerte je Kultur aus einer Online-Quelle | Recherche des Projektinhabers (23.10.2026): mehrere Datenbanken, keine vereint Abdeckung, Belege und Pflege. Werte sind Ausgangspunkt, keine Steuerwerte. Von mir übernommen, Inhalte der Seiten nicht erneut geprüft. |
| Lizenzen und automatisierte Nutzung der Datenbanken (SimpleHydroponic, Truleaf, Borgmann, Photone u. a.) | nicht geprüft. Öffentlich lesbar heißt nicht erlaubt. Klärung vor jeder Übernahme, keine Rechtsberatung. |
| DLI = PPFD × Stunden × 0,0036 | nachgerechnet (Erdbeere 600 × 16 → 34,56; Asplenium 20–40 bei 24 h → 1,73–3,46). Gilt nur bei konstantem PPFD. |
| Plausibilitätsgrenzen des Registerprüfers (pH, EC) | Faustwerte, als Daten im Prüfer |
| Bedarf je Person und Kultur | keine belegte Quelle je Kultur bekannt, besonders nicht für Kräuter. Für Kategorien gibt es amtliche Pro-Kopf-Statistiken (BLE, Thünen-Steckbrief Gemüsebau, Werte nicht übernommen). Sie messen Verbrauch einschließlich Verlusten und Verarbeitung, nicht Verzehr (Einschätzung). Höchstens grober Startwert, der Nutzer setzt den Bedarf selbst. |
| Gesamt-Autarkiegrad nach Masse | Näherung, gewichtet schwere Kulturen stark und Kräuter kaum, deshalb nur mit Hinweis und nachrangig zu den Werten je Kultur und Kategorie |
| Wartungssperre mit Ablaufzeit auf dem Gerät | mit ESPHome grundsätzlich umsetzbar (Einschätzung), Umsetzung je Gerätetyp nicht geprüft |
| Absolutes Tageslicht-DLI ohne Messung | mit dem Modell aus K nicht möglich, deshalb Messung als Voraussetzung der DLI-Steuerung |
| Transmissionswerte (PAR und Gesamtenergiedurchlass) | nicht geprüft, bis zu geprüften Herstellerwerten „nicht gesetzt" |
| OpenPlantbook für Hydroponik geeignet | vermutlich eher nicht (Annahme) |
| OCEADS | geprüft: offenes Datenformat (CC BY 4.0, Version 1.0, laut eigener Angabe noch ohne Implementierungen), keine Zielwerte |
| Basistemperaturen für die Wärmesumme je Kultur | nicht für alle Kulturen sauber belegt |
| Dunkelphase 6–8 h | Faustwert, kulturabhängig, ins Register mit Evidenzgrad |
| Direkte Besonnung aus Geometrie und Sonnenstand | gut berechenbar, aber nur der direkte Anteil |
| Absoluter Lichtfaktor pro Slot | grobes Modell, Diffuslicht, Wolken und Verglasung fehlen, Kalibrierung nötig |
| Sonnenstand für beliebige Zeitpunkte über astral | geprüft: HA nutzt astral selbst, Custom Integrations verwenden Sun-Helper und astral auch direkt. Aktuelle Schnittstelle vor Nutzung prüfen. |
| Aktualisierung der sun-Entität | tagsüber grob alle 4 Minuten laut HA-Änderung #23832, aktueller Stand nicht geprüft |
| Panel und Karten aus der Integration | geprüft, dass es grundsätzlich geht. Den aktuellen Registrierungsweg prüft Session 1. |
| Transmissionswerte der Verglasungspresets (Glas, Doppelstegplatten, Folie) | nicht geprüft, bis zu geprüften Herstellerwerten „nicht gesetzt" |
| Horizontprofil statt einzelner Umgebungskörper | Näherung, bei einem kleinen Gewächshaus vermutlich wenig Fehler (Einschätzung) |
| Open-Meteo `global_tilted_irradiance` | geprüft: Variable mit Neigung und Azimut vorhanden. Azimut-Konvention, Nutzungsbedingungen und API-Schlüssel nicht geprüft. |
| Kollektorkennwerte nach EN ISO 9806 | stehen in Datenblättern und Solar-Keymark-Zertifikaten. Werte werden je Kollektortyp eingetragen, nicht erfunden. |
| Kollektorkennlinie ohne Trägheit für Stundenwerte | Näherung (Einschätzung). Die Selbstkorrektur gleicht systematische Abweichungen aus. |
| Wärmeverlust-Kennwert des Gewächshauses | Startwert ist ein Faustwert, wird aus Messungen gelernt |
| Selbstkorrektur ohne Wärmemessung | nur eingeschränkt möglich |
| SunPeek | geprüft: existiert, Open Source, ISO 24194, für große Anlagen. Eignung für Kleinanlagen nicht geprüft. |
| GitHub-Issue per URL vorausfüllen | geprüft: Titel, Text, Vorlage und eigene Textfelder von Issue-Formularen. Labels nur mit Berechtigung, zu lange URLs werden abgelehnt. |
| Vertrauensnetz nach PGP-Vorbild | Einschätzung: Das PGP-Web-of-Trust gilt in der Praxis als schwer nutzbar, deshalb ein bewusst vereinfachtes Modell |
| Plausibilitätsregeln für die Nährlösung | Faustwerte |
| Schwellen für Krankheitsrisiko (Feuchte, Wassertemperatur) | Faustwerte |
| Hitzegrenze für die Befruchtung bei Tomaten (ca. 30–32 °C) | Faustwert |
| Höherer EC im Winter bei wenig Licht | Praxisregel aus dem Gewächshausanbau, pro Kultur zu belegen |

## 8 Entscheidungen

Alle Fragen sind entschieden. Nichts wird auf später verschoben. Wie die zuvor aufgeschobenen Punkte behandelt werden, steht unter [[#Zuvor aufgeschobene Punkte]].

| Thema | Entscheidung |
|---|---|
| Aufbau | Skelett zuerst: alle Module, Schnittstellen und das vollständige Datenmodell von Anfang an, Dummys werden abschnittsweise gefüllt (Leitprinzip 13) |
| Name und Domain | Arbeitstitel „Hydroponics Manager", Domain `hydroponics_manager`. Kollisionsprüfung in Session 1. Änderbar bis zur ersten Veröffentlichung. |
| HA-Version | aktuelle stabile Version zum Zeitpunkt der Umsetzung, die Mindestversion wird dokumentiert |
| Abbildung in HA | Ein Integrationseintrag pro Gewächshaus und einer pro Wärmesystem, Geräte darunter, Register und Vorlagen global, siehe [[#Abbildung in Home Assistant]] |
| Oberfläche | Eigenes Panel in der Seitenleiste plus Dashboard-Karte, beides im Repository der Integration. Datenpflege über Panel und HA-Aktionen, der Config Flow nur für die Einrichtung. |
| Grenze ESPHome und Integration | Echtzeit und Schutz laufen auf dem Gerät, die Integration setzt Sollwerte und Pläne (Leitprinzip 5) |
| Kein zentraler Server | Register, Rückmeldungen und Vertrauensaussagen in Git-Repositorys, Integrität über Signaturen (Leitprinzip 15) |
| Register-Herkunft | Erst recherchieren. Ein geeignetes bestehendes Register wird über einen Adapter genutzt, mit eigenem Spiegel und Offline-Kopie. Sonst Eigenbau. |
| Kulturen-Register: Pflege | Der Projektinhaber ist Maintainer, Beiträge nur mit Quelle und Evidenzgrad |
| Kulturen-Register: Ort und Format | Öffentliches GitHub-Repository, YAML, signierte Releases, keine eigene Website. Die Software hat eine Offline-Kopie, der Abruf ist abschaltbar. |
| Kulturdaten | Stabile ID, botanischer Name eindeutig und änderbar (alte Namen als Synonyme), Trivialnamen Deutsch und Englisch, alle Phasen, Erntezeit, Ertrag pro Pflanze, saisonale Bedingungen |
| Quellenwerte | Mehrere Quellenwerte je Größe mit Quelle, Ursprungsquelle, Bezug (EC, pH), Parametergruppe, Prüfstatus und Evidenzgrad. Registerwert ist eine kuratierte Auswahl des Maintainers. Ohne Steuerfreigabe nur Vorschlag. |
| Register-Prüfer | Läuft im Register-Repository (GitHub Actions), nicht in der Integration. Prüft DLI nur innerhalb von Parametergruppen, Phasendauer nur bei nacheinander liegenden Phasen mit gleichem Zeitbezug, Wertebereiche, Quellenabgleich mit Kontext (abweichend vor widersprüchlich) und Unabhängigkeit der Quellen. |
| Quellen und Lizenzen | Lizenzstatus je Quelle. Bei „ungeklärt" keine Übernahme ins öffentliche Register, kein Scraping, die Software ruft die Quellen nie selbst ab. |
| Zielgruppe der Daten | Gemüse, Obst, Kräuter, Microgreens. Keine Cannabis-Tabellen. |
| Notizen | Registernotiz in der Software nur lesbar, eigene Notiz frei, lokal und nie übertragen |
| Rückmeldungen | Vorausgefülltes Issue als Standard, optional per Token. Verarbeitung durch GitHub Actions, Werteänderungen nur per Merge des Maintainers. |
| Vertrauensnetz | Ed25519-Schlüssel je Installation, Maintainer als Anker, begrenzte Tiefe, Widerruf, signierte Releases |
| Wärmesystem | Eigener Eintrag, beliebig viele Kollektorfelder mit eigener Ausrichtung und eigenem Kollektortyp, vorrangige Bezieher, Gewächshäuser und Zonen getrennt |
| Wärmemodell | Kollektorkennlinie nach EN ISO 9806, Einstrahlung auf die Kollektorebene, Verteilung nach Priorität, Selbstkorrektur aus Messwerten |
| Einstrahlungsprognose | Open-Meteo als Standard hinter einer austauschbaren Schnittstelle |
| Elektroheizung | Die Integration plant und setzt Sollwerte und Freigabefenster. Thermostat, Frostschutz und Lastabwurf bleiben auf dem Gerät. |
| Saisonempfehlung | Saisonende und -beginn je Gewächshaus und Kultur aus Wärme, Licht und Heizbudget |
| Zeitreihen | HA-Recorder lesend als Standard, InfluxDB optional lesend und schreibend, nur eigene Measurements. Zuerst die Version aus dem vorhandenen Material. |
| Verschattung | Volle Geometrie mit Körpern (Zylinder, Quader), kein Pauschalfaktor |
| Sonnenstand | Live aus der sun-Entität, Zeitverläufe über astral, keine zusätzliche Abhängigkeit |
| Mehrere Gewächshäuser | Von Anfang an, im Datenmodell und in der Oberfläche |
| Kulturen | Jederzeit ergänzbar (lokal und über das Register), etwa 15 Startkulturen aus dem Referenz-Pflanzplan |
| Erntemengen | Gewicht pro Ernte optional, sonst Stückzahl, ohne Eingabe Standardertrag als gekennzeichnete Schätzung |
| Sprache | Code und Entwickler-Doku Englisch, Oberfläche Deutsch und Englisch über Übersetzungsdateien, dieses Dokument Deutsch |
| Einheiten | Fest intern, Umrechnung an den Systemgrenzen (Eingang, Anzeige, Export). Fehlende oder mehrdeutige Einheit verhindert automatische Verwendung (Leitprinzip 14) |
| Datenkategorien | Eingaben und Ereignisse, versionierter Modellzustand, neu berechenbare Ergebnisse (Leitprinzip 3) |
| Ergebnisstatus | gültig, geschätzt, unbekannt, nicht implementiert, widersprüchlich. Keine stillen Standardwerte, Dummys liefern „nicht implementiert" (Leitprinzip 16) |
| Identität | Stabile IDs für alle Objekte, Namen änderbar. Archivieren statt Löschen bei Historie, verwaiste Verweise sichtbar, globale Daten in eigenem Speicher, Verweis auf genutzte Register- und Presetversion |
| Pflanzungshistorie | Ereignisse mit Zeitpunkt und Belegungsintervalle, geplant und tatsächlich getrennt. Ertragsschätzung getrennt von gemessenen Ernten, einmal je Pflanzung |
| Steuerzuständigkeit | Ein wirksamer Steuerplan je Aktor, feste Rangfolge (Gerät, Wartung, manuell, Saisonmodus, Optimierung, Grundplan), Zuordnungen exklusiv, siehe [[#Modellregeln]] |
| Wartungsmodus | Sperre mit Ablaufzeit auf dem Gerät, übersteht HA-Neustart und Verbindungsabbruch |
| Steuerfreigabe | Lokal und ausdrücklich je Kreislauf oder Lichtzone, Kultur und Phase, protokolliert, keine fachliche Validierung. Prüfstatus allein gibt nichts frei |
| Licht und Wärme aus der Geometrie | Relative Besonnung (K), absolutes DLI nur aus Messung oder Strahlungsmodell (E), solarer Wärmegewinn über den Gesamtenergiedurchlass (L). PAR-Transmission und Gesamtenergiedurchlass getrennt |
| Koordinaten | Rechtshändig, Aufstellwinkel im Uhrzeigersinn ab der x-Achse, Bezugspunkt Mitte der Grundfläche, Azimutformel mit Kompasswinkel und Zählrichtung, siehe [[#Modellregeln]] |
| Signaturprüfung | Register-Releases ab V1 geprüft (Kern), Vertrauensnetz der Teilnehmer in V2 (M) |
| Haushalt und Bedarf | Ein Haushalt je Installation, global für alle Gewächshäuser. Personen mit optionalem Verzehrfaktor und abweichenden Zeiträumen. Bedarf je Person und Kultur oder Kategorie setzt der Nutzer, Register-Faustwerte nur als Vorschlag. |
| Überversorgung | Warnung beim Anlegen der Pflanzung, wenn die geplante Menge den Bedarf über die Toleranz übersteigt, mit Vorschlag (weniger Pflanzen, gestaffelte Aussaat, andere Kultur). Gewollter Überschuss als Bedarf mit Zweck. |
| Autarkiegrad | Prognose (B, V1) und Ist aus gemessenen Ernten (I, V2), je Kultur, Kategorie, Monat und Jahr, höchstens 100 %, Überschuss getrennt. Gesamtwert nur nach Masse mit Hinweis. |
| Grundriss | Nullpunkt frei wählbare Ecke, x/y/z in Metern, Maße manuell, kein Skizzenimport. Darstellung achsparallel, Kompasswinkel der x-Achse mit Nordpfeil. Datenmodell mit Polygonen, Oberfläche in V1 mit Rechtecken. |
| Ausrichtung | Aufstellwinkel relativ zur x-Achse gespeichert, Kompass-Azimut berechnet, Winkel wie beim Kompass (0° = Norden, im Uhrzeigersinn) |
| Umgebung | Horizontprofil pro Gewächshaus oder Kollektorfeld (Nachbarhäuser, Bäume) |
| Verglasung | Presets Glas, Doppelstegplatten, Folie, Transmission überschreibbar |
| Growlights | Frei anlegbar, Eigenschaften laut [[#Growlight-Eigenschaften]], ohne Gehäuse und Eigenschatten |
| Presets | Mitgeliefert (Gefäßtypen, Growlight-Typen, Kollektortypen, Kulturen, Verglasung, Saisonmodi), getrennt von eigenen Daten. Eigene Einträge mit gleichem Schlüssel überschreiben Presets und überleben Updates. |
| Anzucht | Pflanzung in einem Anzucht-Spot, kein eigenes Objekt |
| Weitere Objekte | laut Objekttabelle in [[#3 Konzeptionelles Domänenmodell]] |

### Zuvor aufgeschobene Punkte

- **Verglasungspresets:** Struktur und Presets sind von Anfang an da. PAR-Transmission und Gesamtenergiedurchlass sind zunächst „nicht gesetzt". Die relative direkte Besonnung (K) braucht sie nicht. Absolute Lichtmengen und solarer Wärmegewinn sind ohne sie „unbekannt" (Leitprinzip 16), kein neutraler Ersatzfaktor. Die Zahlen sind Daten und keine Struktur. Sie werden eingetragen, sobald geprüfte Herstellerwerte vorliegen, erfunden wird nichts.
- **Geometrie-Berechnung:** Die Schnittstelle „Verschattung" existiert von Anfang an, zunächst mit einem Dummy ohne Schatten. Standard ist eine schlanke **eigene Berechnung ohne zusätzliche Abhängigkeiten**. Eine Bibliothek ist nur nach geprüfter Installierbarkeit im HA-System zulässig und lässt sich hinter derselben Schnittstelle austauschen.
- **Lizenz:** Code unter PolyForm Noncommercial 1.0.0 (Entscheidung des Eigentümers vom 26.12.2026: keine kommerzielle Nutzung; Versionen bis 0.1.108 erschienen unter MIT), Register-Daten unter CC BY 4.0. Keine Rechtsberatung.
- **Faustwerte:** Im Register erlaubt, mit Evidenzgrad „Faustwert" und so in der Oberfläche gekennzeichnet. Belegen heißt, den Registereintrag zu aktualisieren, die Software ändert sich dafür nicht.

## 9 Bewusst verworfen

- Fotodokumentation und Foto-Tagebuch
- Drehen der Türme und eine Erinnerung dafür (Türme stehen fest, siehe [[#Ausrichtungsmodelle]])
- Gehäusemaße und Eigenschatten der Growlights
- Einzelne Körper für die Umgebung (ersetzt durch das Horizontprofil)
- Skizzenimport für den Grundriss
- Eigene Website für das Kulturen-Register
- Zentraler Server des Projekts für Register, Rückmeldungen oder Vertrauensnetz
