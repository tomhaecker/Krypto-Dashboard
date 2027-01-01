# Wunschliste Dashboards – Stand 01.01.2027, Version 177

## Krypto v177
- ✅ erledigt (Toms Idee und „Ja“ vom 01.01.2027): zwei weitere Spielgeld-Konten mit Gewichtung nach der Marktlage, höchstens 60 zu 40 (`korb_gewichtet`, `korb_neigung`, `D["gw"]`). Maßstab: Anteil der Coins über ihrem 50-Tage-Durchschnitt. Die drei alten Konten sind unverändert (1.461 Tage nachgerechnet, identisch).
- Prüfung 2023 bis 2026, Schnitt über alle 7 Wochentage: Zins-Korb 20 → 25 % im Jahr, Gesamtkonto 50 → 52 %, Absturz 22 → 23 %. Gegen 98 Läufe mit verschobenem Zeitpunkt: Korb besser als 100 %, Gesamtkonto besser als 99 %. 70 zu 30 bringt zu viel Absturz.
- Verworfen: Bitcoin gegen vor 30 Tagen (+58 %, aber 26 % Absturz; 14 und 90 Tage schlechter als ohne), Gier-Maß über die Zinsen.
- ✅ Fehler behoben: Spanne nach Wochentag war falsch (+49 bis +62 %, ohne Zinsen auf BTC/ETH gerechnet). Richtig: +45 bis +56 %.

## Krypto v176
- ✅ erledigt (Toms „Ja“ vom 01.01.2027): „Realized Price in fünf Stufen“ läuft als Spielgeld im Papierdepot, einmal mit Hebel 2, Stop und Verkauf (`rps`), einmal nur kaufen und halten (`rpsh`). Start 01.01.2027 ohne Rückblick (`PAPER_RPS`, `PAPER_RPS0`).
- ✅ Fehler behoben: Strategien mit eigener Rechnung (`EXTRA`), die aus der Rangliste ins Papierdepot nachrückten, liefen dort in `simCore`, das sie nicht kennt. Jetzt rechnet `paperEigen` sie richtig, oder sie werden gar nicht erst aufgenommen (`paperKann`).
- „Trader, die länger halten“ war schon seit v171 fertig (Haltedauer, Filter, Gruppe, Einigkeit samt Mitschrift `einig.json`). Nichts Neues gebaut.

## Krypto – untersucht 31.12.2026: Börsen-Ausreißer (Tom: „rechne doch da mal ein bisschen was durch, was uns Gewinn bringt“)
- Anlass: Der Trader 0x8bae… (Note 88) lässt sich nicht nachmachen. 65 % seines Gewinns kommen aus 56 Käufen, bei denen ein Coin auf Hyperliquid plötzlich 5 bis 15 % unter Binance lag (95 % im Plus). Er reagiert in derselben Sekunde.
- Regel im Test: Kauf-Auftrag x % unter dem Binance-Kurs, nur wenn der Abstand am Ende der Kerze davor höchstens 2 % war. Verkauf, sobald Hyperliquid wieder am Binance-Kurs ist (−0,5 %), spätestens nach 24 Std. 0,2 % Kosten je Trade, vor Steuer. 149 Coins, 208 Tage Stundenkerzen.
- 5 %: 116 Trades, 92 % im Plus, Ø +3,6 %. 6 %: 77, 94 %, +4,8 %. 8 %: 32, 97 %, +7,5 %. 10 %: 20, alle, +10,7 %. Beide Hälften im Plus, die zweite schwächer.
- Liegen gleichzeitig Aufträge bei allen 149 Coins, wird das Geld dünn verteilt: bei 5 % Abstand in 208 Tagen +5,7 % (Aufträge zusammen 2× Konto) bzw. +12,6 % (4,3× Konto, mehr lässt die Börse bei allen 149 nicht zu).
- Ohne Schutz gegen dauerhaften Abstand (INIT, ACE, SYRUP, MEME) bei 6 % nur noch Ø +1,2 %, schlechtester Trade −31 %.
- Nicht geprüft: Finanzierungskosten, inzwischen gelöschte Coins (fehlen).
- Gegenprobe 830 Tage (4-Stunden-Kerzen, 148 Coins, Aufträge zusammen 2× Konto, vor Steuer): 5 % Abstand 389 Trades, +12,7 % im Jahr; nur Coins mit Höchsthebel 3: 192 Trades, +13,9 %. Jedes Halbjahr im Plus, aber der 10.10.2025 (42 Käufe zugleich, Ø +16 %) macht rund ein Drittel aus. Ohne ihn grob 8 bzw. 11 %. Schlechteste Trades: ARB −34 % (10.10.2025), SOPH −21 %.
- Gestaffelte Aufträge (Tom, 01.01.2027: alle Stufen, je tiefer desto mehr) bei gleichem Geld schlechter: 5/8/12 % gleich verteilt +7,7 %, sechs Stufen mit mehr Geld unten +4,7 %.
- Coin-Auswahl nur aus der ersten Hälfte, Ergebnis in der zweiten: alle +7,2 % im Jahr, Höchsthebel 3 +10,8 %, 40 mit kleinstem Umsatz +13,2 %, 40 Gewinner von vorher +8,8 %.
- Ausführung: Fällt der Kurs unter den eigenen Auftrag, wurde er vorher bedient (bester Preis zuerst). Offen bleibt das rechtzeitige Nachziehen an den Binance-Kurs.
- Schutzregeln (Tom, 01.01.2027; 830 Tage, 64 Coins mit Höchsthebel 3, 5 % Abstand, 2× Konto; ohne Schutz +13,9 % im Jahr):
  - Stop-Loss an der Börse, Abstand zum Kaufpreis: 3 % −6,7 %, 5 % −1,8 %, 10 % +3,2 %, 15 % +4,8 %, 20 % +5,5 %. Er löst in der kurzen Spitze aus, auch der Konto-Rückgang wird größer (0,7 → 4,5 bis 8,6 %).
  - Notbremse nach dem Binance-Kurs (nur am Kerzenende geprüft): kostet fast nichts (+13,8 %), verhinderte aber auch den schlechtesten Trade nicht.
  - Höchstens 5 Käufe am Tag +11,8 %, höchstens 5 offen +11,3 %, Pause bei Bitcoin −7 % in 24 Std. +9,8 %. Spätester Verkauf nach 4 bis 72 Std. macht kaum einen Unterschied.
  - Erst beim Absturz kaufen, 10 % vom Konto je Trade, 5 am Tag, 5 offen, Bitcoin-Pause, Binance-Notbremse: +34 % im Jahr, vorsichtig gerechnet +23 %, Rückgang 2 bis 5 %. Setzt Reaktion binnen etwa einer Sekunde voraus.
- Kaufpreis ist eine Annahme (5 % unter der Mitte der Binance-Kerze). Vom Kerzenanfang gerechnet bleiben nur +4,4 % (64 Coins) bzw. +0,6 % (alle). Vergleich mit 15-Minuten-Kerzen bei denselben 20 Trades: Ø +3,6 % gegen +2,8 % (Mitte) und +0,2 % (Kerzenanfang), die Mitte ist also eher realistisch.
- Mehrgleisig mit einem Konto (Tom, 01.01.2027, auch länger gehaltene Strategien; 830 Tage, 64 Coins, vor Steuer):
  - Bausteine allein: Kaufen beim Absturz mit 10 % je Trade +42 % im Jahr (vorsichtig +21 %), Aufträge vorab 2× Konto +11,6 %. Bitcoin-Trend (200-Tage-Linie ±3 %) mit halbem Konto +4,1 %, Rückgang 12 %. Seit 2018 mit ganzem Konto +27 % gegen +18 % beim Halten, Rückgang 52 statt 77 %.
  - Zusammen: Aufträge vorab + halbes Konto Bitcoin-Trend +16,2 %, Rückgang 12 %. Gleichlauf der Tagesergebnisse −0,13.
  - Trick nach oben (Leerverkauf 5 % über Binance): 86 Trades, 90 % im Plus, +4,0 % im Jahr, vorsichtig +1,4 %. Seltener, schlechtester −16 %.
  - Bitcoin kaufen und gleich viel leerverkaufen (Zinsen der Börse): letzte 4 Halbjahre 8,4 / 3,2 / 11,2 / 10,0 % im Jahr auf den Betrag, Gebühren und gebundenes Geld noch nicht abgezogen.
  - Gewinner kaufen, Verlierer leerverkaufen (wöchentlich): erste Hälfte stark, zweite −25 bis −67 % im Jahr, verworfen.
- Eigene Strategie „Dauerteil“ (Tom, 01.01.2027: Ziel 100 % im Jahr). Entwickelt nur mit Daten 07/2018 bis 2022, dann eingefroren und einmal 2023 bis 2026 geprüft. 💡 noch ohne Bau-Freigabe.
  - Regel: Bitcoin und Ethereum, je Coin Anteil der drei Durchschnitte 50/100/200 Tage, über denen der Kurs liegt, mal 40 % ÷ Schwankung im Jahr (40 Tage) ÷ √2, zusammen höchstens 100 %. Nur kaufen. Umgeschichtet wird erst ab spürbarer Abweichung (2 Punkte + 15 %). Davon das halbe Konto („halber Kern“), freies Geld je zur Hälfte Nasdaq und Gold. 0,1 % Kosten, vor Steuer.
  - Prüfzeit im Jahr: halber Kern + Nasdaq/Gold +33,8 % (Rückgang 23 %), ganzer Kern + Nasdaq/Gold +42,4 % (30 %), ganzer Kern allein +35,0 % (34 %). Zum Vergleich Bitcoin +31,4 % (65 %), Nasdaq +26,3 % (23 %), Welt-Aktien +17,0 % (17 %), halb Nasdaq halb Gold +23,0 % (20 %). Jahre halber Kern: 65 / 53 / 31 / −3 %.
  - Ertrag je Risiko kaum besser als halb Nasdaq, halb Gold (1,38 gegen 1,36). Lernzeit +31,9 % (Rückgang 38 %). Beim ganzen Kern ändern andere Durchschnitte oder ein Tag Verspätung wenig (35 bis 40 % statt 42 %).
  - 100 % im Jahr (829 Tage, Trick vorsichtig 10 % je Trade + Dauerteil mit halbem Konto): ohne Hebel +33 %, Hebel 2 +66 %, Hebel 3 +101 % bei 37 % Rückgang; im Zufallstest über 3 Jahre nur in 51 % der Fälle erreicht. Bringt der Trick nur die Hälfte: Hebel 3 +54 %, Ziel in 13 % der Fälle. Dauerteil allein mit Hebel 3: in 67 % der Fälle mehr als halbiert.
- ⚠️ Korrektur (01.01.2027, abends): Die Variante „kauft erst beim Absturz“ (sofortige Reaktion, 10 bis 30 % je Trade, auch Grundlage der 100-%-Rechnung oben) ist nicht belegt. Ihr Vorbild 0x8bae… taugt nicht als Vorlage: seine Blitz-Käufe liegen fast immer genau am Kerzentief und wirken, als könnte ein Fremder sie nicht nachmachen. Warum, ist von außen nicht beweisbar. Ohne seine Käufe:
  - Trick mit vorab liegenden Aufträgen (64 Coins, 2×): je nach Kaufpreis-Annahme +1,8 bis +11,3 % im Jahr. Mit Aufträgen, die nur alle 5 bzw. 15 Min. oder stündlich nachgezogen werden, bleibt bei 5 % Abstand nichts übrig (72 Käufe in 17 Tagen, Schnitt +0,3 %; 15 Min. und 1 Std. im Minus).
- ✅ erledigt (v175, Toms „Ja“ vom 01.01.2027): „Trend + Zins-Korb“ läuft als Spielgeld-Strategie im Stundenlauf (`korb_lauf`, Stand in `hl-daten:data/hl/korb.json`), drei Konten zu je 10.000 $ (zusammen, nur Trend, nur Zins-Korb). Anzeige unter „Papier“ ganz oben (`korbRender`), eigener Abschnitt im Bericht Paket 1.
  - Gegenprobe mit genau diesem Programm, 2023 bis 2026: zusammen +49 % im Jahr, Absturz 20 % (Jahre +109/+53/+40/+10), Trend +24/−27, Zins-Korb +21/−23. Weniger als die +60 % unten, weil Bitcoin und Ether hier laufende Zinsen kosten. Je nach Wochentag der Umschichtung +49 bis +62 %.
  - Der Ehrlichkeits-Check der Rangliste kann nur Strategien mit einem einzelnen Coin rechnen. Geprüft wurde deshalb von Hand (Lernzeit bis 2022, Prüfzeit ab 2023, 200 Zufallskörbe, Wochentage, dreifache Kosten). Urteil in der App: knapp.
  - Regeln sind eingefroren. Erste Auswertung frühestens nach 3 Monaten.
- Eigene Strategie „Depot C + Zins-Korb“ (Untersuchung 01.01.2027):
  - Depot C: BTC-Trend 0,6 + ETH-Trend 0,6 + Nasdaq-Trend 0,6 (Durchschnitte 50/100/200 Tage, Größe nach Schwankung) + Gold 0,3, höchstens 2× Konto, Kontobremse. Allein 2023 bis 2026 +32 % im Jahr, Absturz 26 %, aber 2026 −11 %.
  - Zins-Korb: jede Woche Coins mit niedrigem Funding-Zins kaufen und Coins mit hohem leerverkaufen, beide Seiten gleich groß, Größe nach Schwankung (Mittel aus 7/14/30 Tagen Zins und 12/20/33 % der Coins). Quelle: öffentliches Binance-Archiv, 943 Kontrakte inkl. eingestellter.
  - Korb allein 2023 bis 2026 (60 Coins: Ende 2022 schon gehandelt und heute auf Hyperliquid): +18,9 % im Jahr, Absturz 16 %, jedes Jahr im Plus. Alle 141 Coins von Ende 2022 inkl. gestorbener: +17,5 % / 14 %. 200 Zufallskörbe: Mitte −4,8 %, bester +15,7 %. Am 10.10.2025 zwischendurch nur −1,4 %.
  - Das Signal muss der Binance-Zins sein: mit Hyperliquid-Zins als Signal (19 Coins, ab 2024) nur +9 statt +29 % im Jahr. Auswahl nach Binance, Zinsen bezahlt auf Hyperliquid (soweit bekannt): +18,7 %. Hyperliquid liefert den aktuellen Binance-Zins kostenlos mit (predictedFundings).
  - Schwachstelle: Mit den jeweils 25 bis 100 meistgehandelten Coins (auch ganz junge) nur +6 bis +20 % im Jahr bei 36 bis 39 % Absturz, 2026 im Minus. Die Regel „nur Coins, die es Ende 2022 schon gab“ kam erst nach diesem Ergebnis dazu.
  - Zusammen (C 1× + Korb 1,5×, Gesamtbremse), 2023 bis Nov. 2026: +60 % im Jahr, Absturz 20 % (Jahre +91/+103/+55/+6), nach Steuer ca. +45 %. Dreifache Kosten +49/−21. Korb nur halb so gut +40/−23. Zufallstest 3 Jahre: Mitte +55 %, schlechtes Zehntel +19 %, Absturz über 30 % in 5 %, 100 % im Jahr in 10 % der Läufe. Korb 3× ohne Bremse: +120 %, aber Absturz 40 %.
  - Verworfen: schnellerer Trend auf Stunden, Gewinner gegen Verlierer (Lernzeit +20, Prüfzeit −20 % im Jahr), Kaufaufträge 10 bis 40 % unter Kurs (Prüfzeit nur +4 bis +13 %, am 10.10.2025 bis −50 %).
- ⏸ Zurückgestellt (Tom, 01.01.2027): Test mit Spielgeld auf einem Raspberry Pi, den er gerade noch nicht bei sich hat. Die stündlichen Läufe reichen dafür nicht.
- Größe je Auftrag in der Rechnung: 1,3 % vom Konto (Aufträge zusammen 2× Konto) bzw. 2,9 % (4,3×). 10 % je Auftrag bei allen Coins geht nicht (zusammen 15× Konto).
- Geprüft 01.01.2027: Hyperliquid hält für wartende Aufträge Sicherheit zurück (Konto ohne Position mit 843 Tsd. $, nur 128 Tsd. frei). Höchsthebel je Coin 3 bis 40, bei 64 der 149 nur 3.
- Nur diese 64 Coins mit Höchsthebel 3, 5 % Abstand: 75 Trades, 2× Konto +8,2 %, 3× Konto (Grenze) +12,5 %. Höchstens 7 zugleich, bei allen 149 Coins bis zu 21.

## Krypto v174 (gemeinsamer Teil, 31.12.2026)
- ✅ Benachrichtigungen der Aktien-App heißen in den Einstellungen „günstiger als sonst“ und „teurer als sonst“ statt „Kaufzone“ und „Verkaufszone“ (wortgleich in allen drei Apps).

## Krypto v173 (Tom, 31.12.2026: Linie für den Realized Price nur bei Bitcoin)
- ✅ Fehler behoben: Der Knopf „Im Chart zeigen: Realized Price / RP −30 %“ bei den Simulationen zeichnete nur bei Bitcoin. Jetzt nimmt er den eigenen Wert des Coins, ohne freie Daten die grobe Schätzung (`rpWerte`). Gibt es nichts, kommt ein Hinweis. Nur Anzeige, die Simulationen rechnen unverändert.
- ✅ Fehler behoben: Bei Kerzen unter 1 Stunde sowie Halbjahr und Jahr stand überall die grobe Schätzung, obwohl echte Tageswerte da sind.
- ✅ Bei Minutenkerzen liegt die Linie meist außerhalb des Bildes (darum sah Tom sie nur bei Tageskerzen). Wert und Abstand zum Kurs stehen jetzt in der Zeile über dem Chart (`rpText`). Die Kerzen werden dafür nicht zusammengestaucht.

## Krypto v172 (Tom, 31.12.2026: „da kommt nix“ und „ganz oben … da gehört das irgendwo mit rein“)
- ✅ Seite eines Traders: Kästchen „Nachmachen, 30 Tage“ oben bei Vertrauen und Rendite, wird beim Öffnen von selbst gerechnet, Antippen springt zum Abschnitt „Lohnt sich Nachmachen?“ (`ttKoKa`, `ttKoRech`).
- ✅ Fehler behoben: Ein Tipp auf einen Zeitraum während einer laufenden Rechnung wurde verschluckt. Jetzt kommt eins nach dem anderen dran, bei Fehlern ein zweiter Versuch.
- ✅ Schneller: Alte Trades werden nur geladen, wenn der Zeitraum sie braucht.

## Krypto v171 (alles aus Toms Sammelliste, Freigabe 31.12.2026: „dann bau das mal alles ein“)
- ✅ Fehler behoben: Neue Noten kamen zu spät in die Rangliste (0xa38044 stand mit 98 statt 0 oben). `hl_pro_gruppe` übernimmt jetzt jede neuere Note aus `pruef.json`, beobachtete Trader werden täglich statt wöchentlich geprüft.
- ✅ Tabelle oben mit Note, Trades, Anteil im Plus, Gewinn je Trade, Haltedauer, Rendite im Jahr und Rückgang, sortierbar und filterbar (`ttTab`). Die Zahl der Trades zählt in der Note mit (Wurzel aus Trades ÷ 30, höchstens 1; nur in der App, die Gruppe „Konstant gut“ bleibt wie sie war). „Bewährt“ verlangt jetzt auch 30 Trades.
- ✅ Eigene Seite je Trader (`ttSeite`), Zurück-Taste führt an dieselbe Stelle (`TT_POP`). Der gemeinsame Verlauf der 40 besten steht nur noch auf der Übersicht.
- ✅ Rendite im Jahr = Gewinn im Jahr ÷ durchschnittlicher Kontostand (`hl_rendite`, 11. Wert der Kennzahlen). Zahlen werden ausgeschrieben.
- ✅ Gewinnkurve wie ein Kurschart: ablesen, messen, verschieben, zoomen, Zeiträume, Vollbild, Prozent oder Dollar (`ttKurve`, `ttMess`). Vergleiche: Bitcoin, All-World (`data/hl/welt.json`, ETF „VT“ in Dollar), sein Korb (8 Werte nach Umsatz), zweiter Trader.
- ✅ Trades zählen im Hintergrund: `data/hl/trades.json` (`hl_trades_lauf`, höchstens 10.000 Käufe und Verkäufe je Trader, alle drei Tage neu).
- ✅ Gruppe „Hält länger“ und ihre Einigkeit mit Mitschrift: `data/hl/einig.json` (`hl_lange`, `hl_einig`; Note ab 10, ab 30 Trades, Haltedauer ab 3 Tagen: beim Bau 8 Trader).
- ✅ Nachmachen (`ttKopie`): bis zu eine Stunde später, gleiche Anteile, höchstens 2-faches Konto, 0,1 % je Order, Notbremse bei 30 % Rückgang, ohne Finanzierungskosten. Folgen mit Spielgeld speichert nur auf dem Gerät (`ttFo`, höchstens 5). Hinweise auf starken Verlust oder anderen Stil nur in der App (`ttWarn`).
- ✅ Bei steigendem und fallendem Markt (`ttMarkt`, ganze Monate).
- ✅ Neue Strategie `rps`: Realized Price in fünf Stufen, ab 30 % Plus Hebel 2, Stop auf Einstieg, Verkauf beim 2,5-Fachen. Ehrlichkeits-Check beim Bau: knapp. In den Prüfjahren seit 2015 besser als Halten, über den ganzen Verlauf seit 2011 schlechter, mit leicht anderen Werten teils schlechter, und die Strafe für viele Versuche besteht sie nicht.
- 💡 Noch nicht bestätigt: Spielgeld-Korb „Trend + Farbwechsel“ (Monat: kaufen, wenn das MACD-Histogramm unter null dreht oder der Kurs über den 10-Monats-Schnitt steigt; verkaufen darunter). Farbwechsel allein war in der Probe (20 Werte) schlechter als Halten.
- 💡 Zukunft, nicht jetzt: getrenntes Konto, das automatisch kopiert, nur mit Geld, das weg sein darf. Erst zeigen, dass es mit Spielgeld klappt.

## Krypto v170
- ✅ erledigt (Toms Wunsch): eigener Reiter „Trader“ unten in der Leiste, die Top-Trader stehen nicht mehr auf der Startseite (`KV = 'tt'`, Klasse `kv-tt`).
- ✅ erledigt (Toms Wunsch): Gewinnkurve je Trader (`ttKurve`), nur Futures, ohne Ein- und Auszahlungen, Fonds-Provision abgezogen.
- ✅ Fehler behoben: Die App zeigte nur Trades aus den letzten 2.000 Käufen und Verkäufen. Hyperliquid gibt über `userFillsByTime` bis zu 10.000 heraus (`ttAlt`).
- ✅ Fehler behoben: 1 Std, 4 Std und 1 Tag zeigten in den Trader-Verläufen immer denselben Zeitraum und sahen deshalb gleich aus. Jetzt jeweils die letzten 120 Kerzen.
- ✅ erledigt (Toms Wunsch): Beim Antippen eines Traders kommen seine offenen Positionen live von der Börse, von allen Handelsplätzen dort, also auch Aktien und Rohstoffe, mit Datum der Eröffnung (`ttLive`, `ttSeit`). Der Stundenlauf und die Kästchen zählen weiter nur Coins: 11 Abfragen je Trader wären dort zu viel.
- ✅ erledigt (v171): typische Haltedauer je Trader und Gruppe „Hält länger“ (ab 3 Tagen); anzeigen, worin sich diese Gruppe einig ist, und mitschreiben, ob es stimmte.
- Probe dazu (01.10. bis 30.12.2026, 18 Langzeit-Halter, die schon am 01.10. gut waren): folgen, wenn mindestens 3 im selben Coin und 75 % einig sind: −26 %, Bitcoin −43 %, alle Coins −51 %. Neue Signale nach 7 Tagen 50 % Treffer, mehr Einigkeit half nicht. Wenige Trader, nur fallender Markt.

## Krypto v169
- ✅ Fehler behoben: Wer einen Fonds verwaltet, bekam die laufende Provision als Trading-Gewinn angerechnet. Ein Trader stand so mit Note 98 auf Platz 1, obwohl seine eigenen Trades im Minus sind. Die Provision wird jetzt herausgerechnet; alle mit Note ab 1 werden dafür zuerst neu geprüft.
- ✅ erledigt (Toms Frage): Beim Trader steht jetzt „Abgeschlossene Trades“ als eigene Zeile.
- ✅ erledigt (v171 Rangliste, v176 Spielgeld): Strategie „Realized Price in fünf Stufen, ab 30 % Plus Hebel 2, Stop auf Einstieg“ neben „in Stufen kaufen und halten“.

## Krypto v168
- ✅ erledigt (Toms Wunsch): Die breite Trader-Prüfung wartet nicht mehr auf den Tageswechsel. Fehlt die Kandidatenliste, holt sie der nächste Stundenlauf.

## Krypto v167
- ✅ erledigt (Toms Wunsch): Beide Long/Short-Verläufe der Trader lassen sich verschieben und zoomen wie die anderen Charts, mit Auswahl 1 Std, 4 Std, 1 Tag und „⟲ Anfang“. Der Kurs reicht weiter zurück als die Aufzeichnung der Trader.

## Krypto v166
- ✅ erledigt (Toms Wunsch): breite Prüfung. Statt rund 900 werden alle geprüft, die ab 10.000 $ Konto haben, insgesamt über 5.000 $ im Plus sind und in der letzten Woche gehandelt haben (30.12.2026: 3.844). Läuft in den Pausen des Stundenlaufs (`--hlpruef`), jeder einmal je Woche. Verläufe kommen ins Archiv (`verlauf-…jsonl.xz`).
- ✅ Fehler behoben: Größe und Prozent der letzten Trades werden aus dem Einstandswert gerechnet (vorher falsch, wenn der Einstieg vor den letzten 2.000 Ausführungen lag).
- ✅ erledigt: Gruppe „Konstant gut“ (höchstens 100, `st["pro"]`): ab 4 Monate, 3 von 4 Zeitvierteln im Plus, kein Viertel über 70 % des Gewinns, ohne die besten 5 % der Abschnitte noch Faktor 1,5, Rückgang höchstens 50 %, ab 3 % je Trade. Zählt bei keiner bestehenden Strategie oder Meldung mit.

## Krypto v165
- ✅ Fehler behoben: In der Rangliste standen Trader, die gar nicht mehr handeln (Platz 1 hatte seit 29.05.2026 keinen Futures-Trade). Wer 30 Tage stillsteht, fällt aus der Liste (`hl_zuletzt`, 8. Wert in `st["lang"]`).
- ✅ berichtigt: Die Probe der Note zählte Stillgelegte als „nicht im Plus“ und sah dadurch zu gut aus. Nur aktive (131): 90 Tage danach bestes Fünftel 88 % im Plus, alle 67 %. 180 Tage (119): 91 % gegen 70 %. Der mittlere Gewinn ist dabei nicht höher (6,1 % gegen 6,7 % nach 90 Tagen). Die Note zeigt Verlässlichkeit, nicht mehr Rendite.
- ✅ erledigt: Trader antippen zeigt seine letzten Trades direkt von Hyperliquid (auch Aktien und Rohstoffe dort), nach Gebühren.
- ✅ erledigt (Toms Wunsch): Gewinn je Trade zählt in die Note. Ø % je Trade = Gewinn ÷ halber Umsatz (`hl_pro`, 9. Wert in `st["lang"]`), volle Punkte ab 3 %, null unter 0,5 %. „Bewährt“ nur ab 3 %. Umsatz kommt mit ins Archiv, damit sich das später nachprüfen lässt. Einschränkung: Große offene Positionen treiben den Wert hoch.

## Krypto v164
- ✅ erledigt: Trader antippen zeigt eine Tabelle der offenen Positionen mit Richtung, Hebel, Größe und aktuellem Gewinn oder Verlust. Vorher stand dort nur die Größe ohne Überschrift. Hebel kommt aus `st["hb"]` (Stundenlauf).
- ✅ Fehler behoben: Unter „Rausgefallen“ brach die Karte ab, wenn man in der Rangliste jemanden antippte, der nicht rausgefallen ist.
- ✅ erledigt: Verlauf je Trader: Kurslinie grün = long, rot = short, grau = ohne Position (Bitcoin oder der gewählte Coin). Lädt beim Antippen seine letzten 2.000 Käufe und Verkäufe direkt von Hyperliquid, davor eigene Aufzeichnungen.
- ✅ erledigt: „Große Bitcoin-Adressen“ und „Marktanteil“ haben eine farbige Legende mit heutigem Wert über dem Verlauf.

## Krypto v163
- ✅ erledigt: Rangliste nach Vertrauens-Note 0–100 aus dem ganzen Kontoverlauf bei Hyperliquid (Abfrage `portfolio`, `hl_note`/`hl_verlauf`, `st["lang"]`). Gewinnfaktor ohne die besten 5 % × Viertel im Plus × (1 − größter Rückgang) × Dauer. „Bewährt“: Note ab 50, ab 1 Jahr, 4 von 4 Vierteln im Plus.
- Je Stundenlauf bis zu 40 Verläufe, reihum, einer je Trader alle 20 Stunden. Der Verlauf selbst kommt alle 25 Tage in die Rohdaten (`verlauf`), weil Hyperliquid ältere Werte ausdünnt.
- Probe (30.12.2026, Note nur aus alten Daten): 90 Tage danach bestes Fünftel 86 % im Plus, alle 53 % (182 Trader). 180 Tage: 82 % gegen 57 % (166). Die Regel „bewährt“ traf damals nur 5 Trader, alle 5 danach im Plus. Vorbehalt: Trader nach heutigem Erfolg ausgesucht, das beschönigt. In ein paar Monaten mit den gespeicherten Verläufen nachprüfen.

## Krypto v162
- ✅ erledigt: Top-Trader-Verlauf mit Null in der Mitte: halb long und halb short = 0, oben 100 % = alle long (grün), unten 100 % = alle short (rot). Gleich im kleinen Verlauf und im großen Chart, beide beschriftet. Gerechnet nach Geldbetrag, nicht nach Zahl der Trader.
- ✅ erledigt: Trader, die aus den Gruppen fallen, werden weiter gelesen und mitgespeichert (Rohdaten und `state.json` „aus“; bis 600 je Stunde, am längsten nicht gelesene zuerst). Neue kommen wie bisher dazu, die täglichen Gruppenlisten bleiben gespeichert. Die Rausgefallenen zählen bei keiner Auswertung mit und haben eine eigene Auswahl in den Kästchen. Lücke: Zwischen Rausfallen und v162 fehlen ihre Positionen.
- ✅ Fehler behoben (seit v161): Bei „Größte Verlierer“ standen fast alle als „ohne Position“, weil deren Positionen nicht in `last` stehen. Jetzt eigenes Feld „vp“; die Auswahl erscheint, sobald der Stundenlauf es geschrieben hat.
- ✅ erledigt: Im Kästchen steht die Trefferquote „7 von 10“ = Trades mit Gewinn von allen geschlossenen, alle Coins, seit 25.12.2026. Rausgefallene und Verlierer haben dafür eine eigene Liste (`state.json` „tr2“), damit bestehende Auswertungen gleich bleiben. Grenzen: stündlicher Vergleich, Teilverkäufe zählen nicht, ohne Gebühren.
- ✅ erledigt: Rangliste der Trader (ab 10 geschlossenen Trades, Ergebnis mit offenen Positionen je gehandeltem Betrag). „Bewährt“ erst nach 14 Tagen, 30 Trades und Gewinn in beiden Hälften. Rausgefallene bleiben in der Liste.
- Idee von Tom (30.12.2026): den besten Trader irgendwann kopieren, wenn lange genug zugeschaut wurde. Vorher nur Papierdepot (gibt es schon: „Kopie der besten Trader“), kein Echtgeld-Bot.
- ✅ erledigt: Gewinnfaktor je Trader (Summe der Gewinne ÷ Summe der Verluste, geschlossene Trades) im Kästchen und in der Rangliste. Antippen zeigt guten und schlechten Durchschnitt sowie größten Gewinn und Verlust.

## Krypto v161
- ✅ erledigt: Fenster „Ansicht“ und Intervall enden immer über der Menüleiste und lassen sich bis ganz unten scrollen (gemeinsamer Teil, auch Finanzen 63 und Aktien 103).
- ✅ erledigt: Top-Trader auf der Übersicht: ein Kästchen je Trader (long, short, gemischt, keine Position), Auswahl nach Gruppe und Coin, Antippen zeigt seine Coins, Verlauf „Anteil long“ gegen den Kurs. Die Seite liest direkt aus `hl-daten` (`data/hl/state.json`, `data/hyperliquid.json`), ist also stündlich frisch. Verlauf nur für die 40 Besten, seit 30.11.2026.
- ✅ erledigt: „Top-Trader: Anteil long“ und „Einstandspreis der Anleger“ im Menü „Ansicht“ jedes Coins einblendbar. Coins ohne freie Daten bekommen eine grobe Schätzung nur aus dem Kurs (je Tag 0,75/365 Richtung Kurs; an 20 Coins geeicht, im Mittel 17 % Abweichung, in 85 % der Tage auf der richtigen Seite). Nur Anzeige, keine Strategie nutzt sie.
- Offen: Ob die Top-Trader richtig lagen, lässt sich erst mit mehr Verlauf sagen (Bitcoin im Dezember: 62 % in ihre Richtung, „immer short“ ebenfalls 62 %).

## Krypto v160
- ✅ erledigt (v160): Realized Price liegt bei allen Coins direkt im Kurs-Chart. Vorher erschien er bei Ethereum & Co. als Fenster darunter und zeigte dort den Wert von Bitcoin.
- ✅ erledigt (v160): eigener Realized Price für 20 weitere Coins (Coin Metrics, frei, Liste `COIN_RP`). Nur Anzeige, keine Strategie nutzt ihn. Coins ohne freie Daten zeigen einen kurzen Hinweis.
- Die Ethereum-Strategien rechnen weiter mit der Linie von BGeometrics („1 Woche Verzug“). Beide Quellen rechnen verschieden (im Dezember 2026 rund 1.900 gegen 2.180 Dollar).
- ✅ erledigt (v160): „ensureInd“ lädt der Rangliste wieder alle Zusatzdaten. Dadurch können sich Rückblick-Werte ändern.

## Krypto – nächstes Update
- ✅ erledigt (v151): Bitcoin-ETF-Flüsse: täglich, wie viel Geld bei BlackRock & Co. rein- oder rausfließt (öffentliche Zahlen) – als Beobachtung im Bericht
- ✅ erledigt (v157): große Bitcoin-Adressen (ab 1.000 BTC) als Karte auf der Übersicht und im Bericht. Nur Beobachtung: als Signal hat es sich im Rückblick nicht bewährt.
- ✅ erledigt (v151): Kopfzeile zeigt noch „Version 149“, obwohl 150 läuft – Anzeige reparieren
- ✅ erledigt (v151): Hyperliquid meldet „zu viele Anfragen“ beim Funding – Stundenlauf und großer Lauf kommen sich in die Quere (Abstand / Wiederholung einbauen)

- ✅ erledigt (v151): sechs Tests aus den Videos (Paket 1), Hyperliquid „Gewinner gegen Verlierer“ mit eigenem Papierdepot, Knöpfe reagieren sichtbar

## Krypto v156 / Aktien v98 / Finanzen v61
- ✅ erledigt: Eingelesene Datei gilt für ihren Zeitraum und ersetzt Handeinträge desselben Anbieters (Krypto: Bitvavo und Trade Republic; Aktien: Scalable und Trade Republic; Finanzen: Kontostand Tag für Tag, echte Zinsen statt angenommener). Mit Vorschau und Bestätigung.
- ✅ erledigt: Gemeinsamer Teil („Update einspielen“, Benachrichtigungen, Kursarchiv) und Abgleich sind in allen drei Apps wortgleich. Änderungen immer in allen drei Repos machen.
- ✅ erledigt: „Stand im Repo“ einklappbar, graue Knöpfe werden deutlich heller, Knöpfe leuchten nach.
- ✅ erledigt: `kurse.yml` ist in Aktien und Krypto gleich (Liste ohne Dateigrößen). Krypto holt die Größen mit einer GitHub-Abfrage, sonst zählt es ab `status.json` weiter. `laeuft` = Startzeit, `fertig` = letztes Ende.
- Offen: Das Einlesen ist nur mit nachgebauten Dateien getestet, noch nicht mit echten.

## Krypto v155
- ✅ erledigt (v155): Hyperliquid komplett aufheben (alle Coins, alle Positionen der beobachteten Konten, Orderbuch, Bestenliste), Archiv-Zweig „daten“, Schutz vor Datenverlust, tägliche Kopie der Verläufe von der Seite
- ✅ erledigt (v155): Kursarchiv für alle Coins der Liste ab 2017 (Minuten und Tage), in Häppchen über mehrere Läufe
- ✅ erledigt (v155): ETF-Einstand als Linie und neue Strategie „Kurs unter ETF-Einstand“; Preislinien ohne eigenen Indikator (auch Ethereum Realized Price aus v154) lassen sich jetzt in der Indikator-Liste einschalten – das fehlte in v154
- Offen: Für die kleineren Coins reicht der Platz nicht (Richtwert 1 GB). Dafür öffentliches Repo „Krypto-Kurse“ + Secret DATEN_KEY anlegen – der Lauf dafür ist fertig vorbereitet.
- Hyperliquid-Stunden vor dem 28.12.2026, ca. 12:39 Uhr haben Lücken (Lauf fiel oft aus) und lassen sich nicht nachholen.
- Der Intraday-Test auf langer Historie läuft je Coin einmal, sobald dessen Minutenkurse vollständig sind (Abschnitt in Paket 1).

## Krypto v154
- ✅ erledigt (v154): Ethereum Realized Price (BGeometrics, ohne Schlüssel, einmal am Tag, eine Woche Verzug) mit Linie, −30 % und zwei neuen ETH-Strategien
- ✅ erledigt (v154): Ehrlichkeits-Check (fünf Prüfungen, einmal am Tag im großen Lauf, Datei data/ehrlich.json) in Rangliste und Paket 1
- ✅ erledigt (v154): fünf neue Teststrategien (Bollinger-Rückkehr, RSI-Rücksetzer, ADX-Trend, Ausbruch mit Ruhe-Filter, SuperTrend)
- Schalter „Hyperliquid-Lauf fällt aus“ geprüft. Aktien und Finanzen brauchen denselben Eintrag in ihren nächsten Versionen.
- Ehrlichkeits-Check gibt es in Aktien seit Version 93.
- BGEO_TOKEN ist nur eine Reserve. Die Form der Anmeldung (Bearer) ist nicht getestet; klappt sie nicht, holt der Lauf die Daten ohne Schlüssel.

## Krypto v153
- ✅ erledigt (v153): Hyperliquid fiel oft aus, weil GitHub geplante Läufe nicht startet (3 von 18 am 27./28.12.) – jetzt Dauerschleife, Kontrolle in Paket 1, Warnung nach 3 Stunden ohne Daten
- Aktien und Finanzen brauchen beim nächsten Update denselben gemeinsamen Teil: Schalter „Hyperliquid-Lauf fällt aus“ (Krypto), „Hyperliquid zuletzt“ und das Ausblenden des Dauerlaufs (sonst steht dort bei Krypto fast immer „Lauf läuft gerade“)
- Auch der große Lauf und Bitget fallen bei GitHub manchmal aus – später ebenfalls absichern?

## Krypto v152
- ✅ erledigt (v152): Hyperliquid auf größere Gruppen erweitert (400 / 400 / 150 / 100 + Fonds; wegen Überschneidungen zusammen rund 750–1.000 Konten)
- ✅ erledigt (v152): Live-Mitschrift aller Strategien ab 28.12.2026 (Spalte in der Rangliste, Abschnitt in Paket 1, Datei data/livestrat.json)
- ✅ erledigt (v152): Läufe nach dem Zusammenführen unter „Update einspielen“ sichtbar

## Neu aufgefallen (v152)
- Der gemeinsame Teil „Update einspielen“ (Lauf-Anzeige, Restzeit) muss genauso noch in Aktien und Finanzen; die Live-Mitschrift noch in Aktien.
- Rangliste auf dem Handy: Das Schild „im Papierdepot“ liegt bei langen Namen über dem Text.

## Neu aufgefallen (v151)
- ✅ erledigt (v152 geprüft): Der Stundenlauf „hyperliquid“ läuft seit dem 27.12. abends, Zweig „hl-daten“ ist da.
- „Gewinner gegen Verlierer“: Bei kleinen Coins steht oft nur ein Verlierer mit sehr kleinem Betrag dagegen – Mindestbetrag einführen?
- Knöpfe: gleicher Baustein muss noch in Aktien und Finanzen. ✅ erledigt (v156)

## Offen von früher
- ✅ erledigt (Aktien v98): Höhe-Zoom auf dem Handy: zwei Finger übereinander. Nebeneinander messen wie bisher.
- ✅ erledigt (v157, Aktien v99, Finanzen v62): Preisalarme für Coins und Aktien
- ✅ erledigt (v157): Bitvavo-Automatik (braucht die Secrets BV_KEY und BV_SECRET), Marktanteil
- Finnhub
- ✅ erledigt (v159): Höhe der Markt-Indizes (Kerzen, die bei Stundenwechsel im Lauf erst wenige Coins haben, zählen nicht), KuCoin-Wochen ab Montag aus Tageskerzen, Bitcoin-Dominanz `BTC.D` als Chart (`dominanz()`, Stützpunkte `data/anteil.json`, ohne Score in der Liste).
- ✅ erledigt (v159): Steuer-Vergleich in Paket 2 (`smaTax`), „200-Tage-Regel, sofort verkaufen“: Steuer am Jahresende ging verloren, wenn Bitcoin gehalten wurde. Statt +11 % kommen rund −10 % gegen Halten heraus, wie im Regel-Baukasten.
- **Untersucht 30.12.2026: Zeigt die Bitcoin-Dominanz an, wann Altcoins anziehen?** Echte Marktwerte Juli 2019 bis Dezember 2026 (Coin Metrics, 50 größte Coins je Tag ohne BTC, ETH und Stablecoins, auch abgestürzte). Fallende Dominanz läuft mit dem Anstieg mit, sagt ihn aber nicht voraus: Fiel sie in 30 Tagen um über 2 Punkte, lagen die Altcoins 90 Tage später meist hinter Bitcoin (vorn an 34 % der Tage bis Herbst 2023, danach 13 %). In 8 Schüben (+50 % in 60 Tagen) war sie davor meist gleich oder leicht gestiegen (7 von 8). Regel „Altcoins, wenn Dominanz unter 20-Wochen-Schnitt und Bitcoin über 200-Tage-Linie, sonst Bitcoin oder Bargeld“: erste Hälfte besser, zweite Hälfte schlechter als nur Bitcoin mit 200-Tage-Linie – kein Signal gebaut.
- ✅ erledigt (v158): XMR, LIT, BTT und BEAM hatten uralte Kurse, weil Binance eingestellte Paare weiter mit alten Kerzen ausliefert. Jetzt zählt eine Quelle nur, wenn die letzte Kerze höchstens 2 Tage alt ist und der Kurs zur Coin-Liste passt. Ersatz: BEAM = `BEAMX` bei Binance (`BINANCE_PAAR`), LIT und BTT = KuCoin, XMR = Hyperliquid-Future (KuCoin hat Monero am 30.11.2026 eingestellt), ältere Kurse davor von KuCoin und Binance.

## Wartet auf Daten
- Aktien-Paket 3 nach dem Lauf von Version 89
- Krypto-Paket 1 ab 29.12. morgens: Hyperliquid-Gruppen, Laufdauer, erste Tage der Live-Mitschrift
