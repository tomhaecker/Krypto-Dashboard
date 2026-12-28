# CLAUDE.md – Krypto-Dashboard (Repo tomhaecker/Krypto-Dashboard)

Kostenloses Krypto-Score-Dashboard: GitHub Actions baut die Seite, GitHub Pages zeigt sie. Läuft als App auf Toms Handy.

## Aufbau

- `update.py` ist **eine** Datei mit allem: Python-Lauf (Daten holen, rechnen) und die ganze Seite als `HTML = r"""…"""`. Es gibt keine getrennten Quelldateien – direkt in `update.py` ändern.
- Zeile 2 muss genau so aussehen: `# Krypto-Dashboard – Version N – TT.MM.JJJJ HH:MM`, Zeile 3: `APP_VERSION = "N (TT.MM.JJJJ HH:MM)"`.
- Steuerdatei `.github/workflows/update.yml`, Zeile 1: `# Krypto-Dashboard Steuerdatei – Version N – …`. Großer Lauf alle 4 Stunden (Seite bauen + veröffentlichen).
- `.github/workflows/hyperliquid.yml`: Dauerschleife (`python update.py --hlloop hl`), liest jede Stunde um :37 Hyperliquid, speichert im Zweig `hl-daten` und startet nach ca. 5 Std. 40 Min. ihren Nachfolger. Eine Runde = `python update.py --hl hl`.
- Weitere Läufe: `bitget.yml` (liest offene Bitget-Futures nur lesend, verschlüsselt), `kurse.yml` (Kursarchiv, wird von der App über „Einrichten“ geschrieben).
- Browser-Rechnungen im großen Lauf: `live_strat()` (Live-Mitschrift) und `ehrlich_check()` (Ehrlichkeits-Check, höchstens einmal am Tag, `data/ehrlich.json`) öffnen die fertige Seite ohne Bildschirm. Ändert sich die Prüfrechnung (`hcCoin`, `NS`), `EHR_V` erhöhen.
- Verlauf über die Läufe: `prev_json(pfad)` liest den letzten veröffentlichten Stand von GitHub Pages, `save_json` schreibt nach `site/`.
- Meldungen: `tg.once(schlüssel, text, typ)` – Telegram und App-Meldung laufen immer über denselben Weg (`tg_send`). Meldungsarten an/aus in `notify.json`, Standardwerte in `NDEF`.
- Berichte: Funktion `reportAll(pk)` in der Seite, Paket 1 = Übersicht & Papierdepot.

## Bekannte offene Punkte

Siehe `NOTIZEN.md`.
## Für wen und wie

- Der Nutzer heißt Tom. Er arbeitet nur am Handy (Samsung, Chrome) und spricht oft per Sprache ein. Antworte auf Deutsch, kurz und in einfachen Worten, ohne Fachjargon.
- Schreib in jede Antwort Datum und Uhrzeit (Europe/Berlin).
- Am Ende jeder Aufgabe: in 3–5 Sätzen sagen, was geändert wurde, wie getestet wurde und was Tom tun muss (meist: Änderung übernehmen / Pull Request zusammenführen).

## Feste Regeln (immer einhalten)

1. **Versionsnummer:** Jede ausgelieferte Änderung bekommt eine neue, höhere Versionsnummer – auch kleine Fixes. Die Nummer steht ganz oben in der Datei (genaues Format siehe unten), denn die App „Update einspielen“ und „Stand im Repo“ lesen sie dort. Auch die Anzeige in der Kopfzeile der Seite muss die neue Nummer zeigen.
2. **Nichts aus Versehen löschen:** Jeder Knopf, der Daten, Schlüssel/Secrets oder Verbindungen löscht oder zurücksetzt, braucht vorher eine Bestätigung (Funktion `sure()`).
3. **Geheimes bleibt geheim:** Schlüssel nur als GitHub-Secrets, nie im Code. Schlüssel werden nie über den Abgleich Handy↔PC übertragen. Positionen und Beträge bleiben nur auf Toms Geräten. Die Repos sind öffentlich: in `notify.json` und allen veröffentlichten Dateien keine Beträge; Depot-Symbole nur als HMAC-Hash.
4. **Strategien nie umbauen:** Bestehende Strategien bleiben, wie sie sind (zum Vergleich). Neues (z. B. ein zusätzlicher Filter) kommt als **neue** Strategie daneben.
5. **Einheitlich:** Finanzen, Aktien und Krypto sollen gleich aussehen und gleich bedienbar sein (nur eigene App-Farbe). Der gemeinsame Teil für Einstellungen/Updates/Benachrichtigungen ist in allen drei Repos derselbe Code – wird er in einem Repo geändert, muss er in den anderen beiden genauso geändert werden. Bei jeder Änderung, die es ähnlich auch in der anderen App gibt (Aktien ↔ Krypto), Tom vorher fragen, ob sie in beiden Apps kommen soll.
6. **Keine bezahlten Datendienste.** Nur kostenlose, öffentliche Quellen.
7. **Fremde Zweige nicht anfassen:** `bitget-daten`, `kurse`, `hl-daten` werden von eigenen Läufen geschrieben.
8. **Ehrlich auswerten:** Ergebnisse nicht schönrechnen – nach Kosten, wo nötig nach Steuern, Vergleich mit „Halten“, Gegenprobe in zwei Zeithälften. Tom will langfristig Vermögen aufbauen.
9. **Sammeln statt sofort bauen:** Wünsche, die nicht ausdrücklich zum Bauen freigegeben sind, kommen in `NOTIZEN.md`. Eine Aufgabe, die Tom hier startet und die „bauen“ sagt, ist die Freigabe.
10. Kleine Fixes bei Aktien/Krypto möglichst mit dem nächsten größeren Update zusammen ausliefern (jeder Lauf dauert lange). Finanzen-Änderungen dürfen sofort raus.

## Prüfen vor dem Abschluss

- Python: `python3 -c "import ast;ast.parse(open('update.py').read())"`
- JavaScript: alle `<script>`-Blöcke aus der Seite herausziehen und mit `node --check` prüfen.
- Wenn möglich ein Probelauf ohne Netz (`OFFLINE=1`, wo vorhanden) oder mit nachgebauten Antworten. Was nicht getestet werden konnte, Tom ehrlich sagen.
- Arbeiten auf einem eigenen Zweig und als Pull Request vorschlagen. Erst das Zusammenführen in `main` startet den Lauf.

## Berichte

Die App erzeugt Berichte für Claude in Paketen 1–5 (5 = alles). Neue Auswertungen bekommen dort einen eigenen Abschnitt. Wenn du Zahlen aus echten Läufen brauchst, sag Tom, welches Paket er schicken soll.
