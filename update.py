#!/usr/bin/env python3
# Krypto-Dashboard – Version 68 – 04.12.2026 01:20
APP_VERSION = "68 (04.12.2026 01:20)"
"""
Krypto-Dashboard v4 – läuft automatisch über GitHub Actions (stündlich).

Ablauf:
1. Top-Coins nach Marktkapitalisierung (CoinGecko, Ersatz CoinPaprika), ohne Stablecoins/Wrapped.
2. Kerzen in 9 Zeitrahmen (Binance, Ersatz OKX/KuCoin). Tag/Woche/Monat mit kompletter Historie,
   verlängert um ältere Daten: Bitcoin von Bitstamp (ab 2011) und Blockchain.com (Tageskurse ab 2010),
   ältere Altcoins von Bitfinex.
3. Markt-Daten: Fear & Greed Index, Dollar-Index (DXY), Gold, BTC-Dominanz (Näherung),
   eigener Gesamtmarkt-Index aus den Top-20-Coins.
4. Antizyklischer Score 0–100 je Kerze (ohne Repainting) aus Lage + Markt (Richtung),
   Wende (Bestätigung), übergeordnetem Zeitrahmen und Gesamtmarkt (Filter).
5. Wöchentliche Auto-Kalibrierung der Gewichte mit Trainings- und Testzeitraum.
6. Schreibt site/index.html, site/data/<COIN>.json, site/meta.json, site/calib.json.

Keine Anlageberatung.
"""
import io
import zipfile
import json
import math
import os
import re
import sys
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import requests


# ----------------------------------------------------------------- Einstellungen
TOP_N = 100
CANDIDATES = 250
INTRADAY_KEEP = 1000   # 1 Std / 4 Std: so viele Kerzen vom Server (ältere lädt das Handy nach)
SCORE_MIN = 80
BUY_LEVEL = 80
SELL_LEVELS = (30, 20, 10)   # Verkauf in drei Tranchen
RESET_LEVEL = 50             # neue Signal-Runde erst, wenn der Score wieder die Mitte erreicht
STAT_HORIZON = 10
INDEX_COINS = 20
CALIB_MAX_AGE_DAYS = 7
CALIB_COINS = 40
CALIB_VERSION = 18
EXTEND_RANK = 60       # für Coins bis zu diesem Rang wird ältere Historie bei Bitfinex gesucht
OUT_DIR = "site"

LIST_TFS = ["1h", "4h", "1d", "1w"]
TIMEFRAMES = [("1h", "1 Std"), ("4h", "4 Std"), ("1d", "1 T"), ("5d", "5 T"), ("1w", "1 W"),
              ("2w", "2 W"), ("1M", "1 M"), ("6M", "6 M"), ("1y", "1 J")]
TF_SEC = {"1h": 3600, "4h": 14400, "1d": 86400, "5d": 432000, "1w": 604800, "2w": 1209600,
          "1M": 2629800, "6M": 15778800, "1y": 31557600}
HTF = {"1h": "4h", "4h": "1d", "1d": "1w", "5d": "2w", "1w": "1M", "2w": "1M"}
NATIVE_LIMIT = {"1h": 3000, "4h": 2500}   # ca. 4 bzw. 14 Monate Score-Verlauf
FULL_HISTORY = {"1d", "1w", "1M"}

# Gesamt-Score: Kombination mehrerer Zeitrahmen (je nur die zuletzt abgeschlossene Kerze)
OVERALL = {"short": {"1h": 0.25, "4h": 0.40, "1d": 0.35},
           "long": {"1d": 0.50, "1w": 0.50}}   # v62: Hauptscore = Tages- und Wochendaten (wir handeln auf Tages-/Wochenbasis)
# Bitcoin-Halvings: Grenzen der klassischen Vier-Jahres-Zyklen
HALVINGS = ["2012-11-28", "2016-07-09", "2020-05-11", "2024-04-20", "2028-04-15"]

GROUP_OF = {
    "RSI (14)": "Lage", 
    "Bollinger %B": "Lage", "Abstand EMA 50": "Lage", "Abstand SMA 200": "Lage",
    "Lage in 100-Kerzen-Spanne": "Lage", "Lage in 300-Kerzen-Spanne": "Lage",
    "MACD dreht": "Wende", "RSI-Divergenz": "Wende", "Stoch-RSI Kreuzung": "Wende", "RSI-Schwung (3)": "Wende",
    "Erholung vom Tief": "Wende", "Volumen-Klimax": "Wende", "Kerzenmuster": "Wende",
    "Zyklus 20 Tage": "Wende", "Zyklus 60 Tage": "Wende", "CVD-Divergenz": "Wende",
    "Unterstützung/Widerstand": "Lage", "US-Zinsen 10J": "Markt", "Liquidations-Zonen": "Lage", "Chartmuster": "Wende", "Muster im RSI": "Wende",
    "Token-Angebot": "Zyklus",
    "Anchored VWAP": "Lage", "ADX (Trendstärke)": "Wende", "Volatilität (Squeeze)": "Wende", "OI-Veränderung": "Markt",
    "Top-Trader (Binance)": "Markt", "Top-Trader (Hyperliquid)": "Markt", "COT: Vermögensverwalter": "Markt",
    "Zyklus 1 Jahr": "Zyklus", "Zyklus 4 Jahre": "Zyklus", "Fed-Bilanz": "Zyklus", "Puell-Multiple": "Zyklus",
    "SOPR": "Zyklus", "Börsen-Nettozufluss": "Zyklus", "BTC Pi-Cycle-Boden": "Zyklus", "Wochen-RSI": "Zyklus",
    "Fear & Greed": "Markt", "Dollar-Index (DXY)": "Markt", "Bitcoin/Gold": "Markt", "BTC-Dominanz": "Markt",
    "Kreuz naht": "Wende", "Funding-Rate": "Markt",
    "Abstand zum Allzeithoch": "Zyklus", "Log-Trendkanal": "Zyklus", "US-Geldmenge M2": "Zyklus",
    "Stablecoin-Menge": "Zyklus", "Hash Ribbons": "Zyklus", "MVRV Z-Score": "Zyklus",
    "BTC 200-Wochen-Ø": "Zyklus", "BTC Mayer-Multiple": "Zyklus", "BTC Pi-Cycle": "Zyklus", "Halving-Phase": "Zyklus",
    "MFI (Geld-Fluss)": "Lage", "OBV-Divergenz": "Wende", "SuperTrend": "Markt", "Bull Market Support Band": "Lage",
    "Coinbase-Prämie": "Markt", "Netto-Liquidität": "Zyklus", "Kanal-Abstand": "Lage", "Kanal-Ausbruch": "Wende", "Elliott-Wellen": "Wende", "Bodenbildung": "Wende", "Vorlauf durch Bitcoin": "Markt", "Hochzins-Spreads": "Markt", "Stablecoin-Kaufkraft (SSR)": "Zyklus",
    "ETH/BTC": "Markt", "TD Sequential": "Wende", "Choppiness (Seitwärts)": "Wende", "Volumen-Profil": "Lage",
    "STH-MVRV": "Zyklus", "LTH-MVRV": "Zyklus", "Realized Price": "Zyklus",
    "Marktstruktur": "Wende", "Fibonacci": "Lage", "Runde Zahlen": "Lage",
}
BASE_WEIGHTS = {"Lage in 100-Kerzen-Spanne": 2.5, "Lage in 300-Kerzen-Spanne": 0.5, "Abstand EMA 50": 1.0,
                "Abstand SMA 200": 1.0, "Anchored VWAP": 0.5, "ADX (Trendstärke)": 0.0, "Volatilität (Squeeze)": 0.0,
                "OI-Veränderung": 1.0, "Bollinger %B": 1.0, "RSI (14)": 0.75, "Unterstützung/Widerstand": 1.0,
                "Liquidations-Zonen": 0.75, "Top-Trader (Binance)": 1.0, "Top-Trader (Hyperliquid)": 1.0,
                "COT: Vermögensverwalter": 0.75,
                "Erholung vom Tief": 2.0, "Stoch-RSI Kreuzung": 1.0, "RSI-Schwung (3)": 1.0, "MACD dreht": 1.0,
                "RSI-Divergenz": 1.0, "Volumen-Klimax": 0.5, "Kerzenmuster": 0.5, "Chartmuster": 1.0, "Muster im RSI": 0.75, "Token-Angebot": 1.0,
                "Zyklus 20 Tage": 0.75, "Zyklus 60 Tage": 0.75, "CVD-Divergenz": 1.0, "US-Zinsen 10J": 0.75,
                "Fear & Greed": 1.0, "Dollar-Index (DXY)": 1.0, "Bitcoin/Gold": 1.0, "BTC-Dominanz": 1.0,
                "Kreuz naht": 1.0, "BTC 200-Wochen-Ø": 1.0, "BTC Mayer-Multiple": 1.0, "BTC Pi-Cycle": 1.0,
                "Halving-Phase": 1.0, "Funding-Rate": 1.0, "Abstand zum Allzeithoch": 1.0, "Log-Trendkanal": 1.0,
                "US-Geldmenge M2": 1.0, "Stablecoin-Menge": 1.0, "Hash Ribbons": 1.0, "MVRV Z-Score": 1.5,
                "Zyklus 1 Jahr": 1.0, "Zyklus 4 Jahre": 1.0, "Fed-Bilanz": 0.75, "Puell-Multiple": 1.0, "SOPR": 1.0,
                "Börsen-Nettozufluss": 1.0, "BTC Pi-Cycle-Boden": 1.0, "Wochen-RSI": 1.0,
                "MFI (Geld-Fluss)": 0.5, "OBV-Divergenz": 0.75, "SuperTrend": 0.75, "Bull Market Support Band": 1.0,
                "Coinbase-Prämie": 0.75, "Netto-Liquidität": 1.0, "Kanal-Abstand": 0.75, "Kanal-Ausbruch": 0.5, "Elliott-Wellen": 0.5, "Bodenbildung": 0.5, "Vorlauf durch Bitcoin": 0.5, "Hochzins-Spreads": 0.75, "Stablecoin-Kaufkraft (SSR)": 0.75,
                "ETH/BTC": 0.5, "TD Sequential": 0.75, "Choppiness (Seitwärts)": 0.0, "Volumen-Profil": 1.0,
                "STH-MVRV": 1.0, "LTH-MVRV": 0.75, "Realized Price": 2.0, "Marktstruktur": 1.0, "Fibonacci": 0.5, "Runde Zahlen": 0.25}
MODES = {
    "short": {"label": "Kurzfristig", "pivN": 10,
              "weights": BASE_WEIGHTS,
              "default": {"wm": 0.35, "gb": 0.4, "kh": 0.5, "km": 0.5, "share": 0.04, "a0": 0.6, "ts": 0.4},
              "grid": {"wm": [0.0, 0.5], "gb": [0.2, 0.4, 0.6], "kh": [0.0, 0.5, 1.0],
                       "km": [0.5], "share": [0.02, 0.04, 0.08], "a0": [0.45, 0.6, 0.75], "ts": [0.2, 0.5, 1.0],
                       "wz": [0.0]}},
    "long": {"label": "Langfristig", "pivN": 30,
             "weights": dict(BASE_WEIGHTS, **{"Lage in 100-Kerzen-Spanne": 1.0, "Lage in 300-Kerzen-Spanne": 2.0,
                                              "Abstand SMA 200": 2.0, "Abstand EMA 50": 1.0, "RSI-Schwung (3)": 0.5,
                                              "Kerzenmuster": 0.25, "Volumen-Klimax": 0.25,
                                              "Zyklus 20 Tage": 0.25, "Zyklus 60 Tage": 0.75, "Zyklus 1 Jahr": 1.5,
                                              "Fear & Greed": 1.5, "Bitcoin/Gold": 1.5}),
             "default": {"wm": 0.5, "gb": 0.3, "kh": 1.0, "km": 0.5, "share": 0.04, "a0": 0.4, "ts": 0.4, "wz": 0.8},
             "grid": {"wm": [0.25, 0.75], "gb": [0.1, 0.3, 0.5], "kh": [0.5, 1.0, 1.5],
                      "km": [0.5], "share": [0.02, 0.04, 0.08], "a0": [0.3, 0.4, 0.55], "ts": [0.2, 0.5, 1.0],
                      "wz": [0.0, 0.8]}},
}
IND_INFO = {
    "Realized Price": "Einstandspreis aller Bitcoin (realisierter Wert / Menge, Coin Metrics). Fällt der Kurs darunter, sitzt der Markt im Schnitt auf Verlust – bisher meist nahe am Zyklusboden; die Linie −30 % markierte frühere Tiefpunkte. Darunter starkes Kaufsignal (im Score doppelt gewichtet), darüber neutral. Wenige Zyklen – Orientierung, keine Garantie; Kauf besser in Tranchen.",
    "Marktstruktur": "Höhere Hochs und höhere Tiefs = Aufwärtsstruktur (leicht Kauf), tiefere = Abwärtsstruktur (leicht Verkauf). Schließt der Kurs in einer Abwärtsstruktur über dem letzten Hoch (Strukturbruch, „Change of Character“), ist das ein starkes Kaufsignal, das über 10 Kerzen abklingt – umgekehrt ein Verkaufssignal. Nur bestätigte Wendepunkte (5 Kerzen links/rechts).",
    "Fibonacci": "Wie weit ist der Kurs im letzten großen Schub (mindestens 4 ATR, Wendepunkte mit 10 Kerzen links/rechts) zurückgelaufen? Nach einem Aufwärtsschub ist ein Rücksetzer in die Zone 50–78,6 % (am stärksten bei 61,8 %, „goldene Tasche“) ein Kaufsignal, nach einem Abwärtsschub eine Erholung in diese Zone ein Verkaufssignal. Die Trefferquote zeigt, ob die Fibonacci-Zahlen hier wirklich etwas taugen.",
    "Runde Zahlen": "Psychologische Marken wie 50.000 oder 60.000 (Schritt nach Größenordnung, halbe Schritte schwächer). Knapp darunter wirken sie oft als Widerstand (leicht Verkauf), knapp darüber als Unterstützung (leicht Kauf). Nur innerhalb von 1,5 ATR.",
    "Kanal-Abstand": "Abstand des Kurses von der Mitte eines Trendkanals (Regression über 100 Kerzen, nur mit Daten bis dahin). −2 σ = am unteren Kanalrand (günstig), +2 σ = am oberen (teuer).",
    "Vorlauf durch Bitcoin": "Nur für Altcoins: Ist Bitcoin in den letzten 3 Kerzen stärker gestiegen (oder gefallen), als der Coin gemessen an seinem üblichen Mitlaufen (Beta) mitgezogen hat, wird ein Nachziehen erwartet – Kauf bzw. Verkauf. Das Signal wirkt nur, wenn in den letzten 300 Kerzen wirklich ein Vorlauf messbar war (Bitcoin-Bewegung einer Kerze hing mit der nächsten Kerze des Coins zusammen); sonst bleibt es neutral. Die Tabelle „Vorlauf zwischen Coins“ (Reiter Mehr) zeigt, wo das bisher zutraf.",
    "Bodenbildung": "Erkennt Bodenbildungsphasen: Nach einem deutlichen Rückgang (mindestens 6 ATR unter dem Hoch der letzten 60 Kerzen) liegen die letzten 10 Kerzen in einem engen Band (höchstens 3,5 ATR) mit kleinen Körpern und nahe am Tief – der Verkaufsdruck lässt nach. Kaufsignal, umso stärker, je enger das Band. Als Kauffilter für „Trendfolge + Filter“ wählbar.",
    "Elliott-Wellen": "Vereinfachte, automatische Elliott-Zählung auf drei Zeitebenen (Wendepunkte ab 3, 6 und 12 ATR Umkehr – klein, mittel, groß; erst wenn sie feststehen). Passen mehrere Zählungen, werden sie als Alternativen angezeigt. Dann die Grundregeln – Welle 2 hält über dem Start, Welle 3 ist länger als Welle 1, Welle 4 überlappt Welle 1 nicht. Welle 3 läuft = Kauf (Trend), Welle 5 läuft = Verkauf (Ende naht, stärker je näher am Ziel), Korrektur nach einem fertigen Impuls ≥ 50 % = Kauf. Abwärts-Impulse spiegelbildlich. Dazu Kursziele nach Fibonacci: Welle 3 ≈ 1,0–1,618 × Welle 1, Welle 5 ≈ 0,618–1,0 × Welle 1, Korrektur 38,2–61,8 % des Impulses – als Zone im Kurs-Chart; ausgewertet wird, wie oft das Ziel erreicht wurde, bevor die Zählung ungültig war. Elliott-Zählungen sind auch bei Profis umstritten – die Trefferquote zeigt, ob es hier etwas taugt.",
    "Kanal-Ausbruch": "Schließt der Kurs außerhalb des Trendkanals (±2 σ), zählt das als Ausbruch: nach oben = Kaufsignal (Trend setzt sich fort), nach unten = Verkaufssignal. Klingt nach 3 Kerzen ab.",
    "Netto-Liquidität": "Fed-Bilanz minus Konto der US-Regierung (TGA) minus Reverse Repo (FRED), Veränderung über 13 Wochen. Wächst sie, ist mehr Geld im System – Rückenwind für Bitcoin. Ersetzt die reine Fed-Bilanz.",
    "Hochzins-Spreads": "Risikoaufschlag auf schwache Unternehmensanleihen (ICE BofA, FRED), Veränderung über ca. 3 Monate. Steigt er schnell, flüchtet Geld aus Risiko – Frühwarnung vor Krisen.",
    "Stablecoin-Kaufkraft (SSR)": "Bitcoin-Marktwert geteilt durch die Stablecoin-Menge, verglichen mit den letzten 200 Tagen. Niedrig = viel ‚trockenes Pulver‘ wartet (Kauf), hoch = wenig Kaufkraft übrig.",
    "ETH/BTC": "Ethereum gegen Bitcoin, Veränderung über 30 Tage im Vergleich zum letzten Jahr. Steigt ETH/BTC, wächst der Risikoappetit im Kryptomarkt.",
    "TD Sequential": "Zählt aufeinanderfolgende Kerzen, die tiefer (bzw. höher) schließen als 4 Kerzen zuvor. Eine volle ‚9‘ zeigt einen erschöpften Trend – oft kurz vor einer Gegenbewegung.",
    "Choppiness (Seitwärts)": "Choppiness-Index über 14 Kerzen: über 61,8 = Seitwärtsmarkt, unter 38,2 = klarer Trend. Kein eigenes Signal – hilft den Strategien ‚Phasen‘ und ‚Kombi‘, Seitwärtsphasen zu erkennen.",
    "Volumen-Profil": "Wo wurde in den letzten 200 Kerzen am meisten gehandelt? Point of Control (POC) und Value Area (70 % des Volumens). Kurs unter der Value Area = günstig, darüber = teuer.",
    "STH-MVRV": "Kurs geteilt durch den Einstandspreis der Kurzzeithalter (< 155 Tage, BGeometrics). Unter 1 sind sie im Verlust – im Bullenmarkt oft Kaufgelegenheiten; über 1,3 überhitzt. Kostenlose Daten nur für ca. 4 Jahre.",
    "LTH-MVRV": "Kurs geteilt durch den Einstandspreis der Langzeithalter (BGeometrics). Niedrig = historisch günstig, sehr hoch = Zyklus-Spitze. Kostenlose Daten nur für ca. 4 Jahre.",
    "MFI (Geld-Fluss)": "Money Flow Index: wie der RSI, aber mit Volumen gewichtet. Unter 20 = viel Geld ist abgeflossen (Kauf), über 80 = überhitzt (Verkauf).",
    "OBV-Divergenz": "On-Balance-Volumen gegen den Kurs: steigt das Volumen auf Aufwärts-Kerzen stärker als der Kurs, sammeln Käufer (bullisch) – und umgekehrt. Funktioniert für alle Coins, auch ohne Taker-Daten.",
    "SuperTrend": "Trendfolge über die Schwankungsbreite (10 Kerzen, 3 × ATR): Linie unter dem Kurs = Aufwärtstrend, darüber = Abwärtstrend. Frische Trendwechsel zählen stärker.",
    "Bull Market Support Band": "20-Wochen-Durchschnitt und 21-Wochen-EMA. Im Bullenmarkt oft Unterstützung, im Bärenmarkt Widerstand. Kurs nahe oder unter dem Band = günstig, weit darüber = überhitzt.",
    "Coinbase-Prämie": "Preisunterschied Coinbase (USD) gegenüber Binance (USDT), 7-Tage-Schnitt im Vergleich zu den letzten 90 Tagen. Hohe Prämie = starke US-Nachfrage (bullisch), Abschlag = US-Anleger verkaufen.",
    "RSI (14)": "Relative Stärke der letzten 14 Kerzen. Unter 30 = überverkauft (Kauf), über 70 = überkauft (Verkauf).",
    "Bollinger %B": "Lage zwischen den Bollinger-Bändern. Unteres Band = Kauf, oberes = Verkauf.",
    "Abstand EMA 50": "Wie weit liegt der Kurs unter/über dem 50er-Durchschnitt (in ATR gemessen)?",
    "Abstand SMA 200": "Wie weit liegt der Kurs unter/über dem langfristigen 200er-Durchschnitt?",
    "Lage in 100-Kerzen-Spanne": "0 % = Kurs am Tief der letzten 100 Kerzen (Kauf), 100 % = am Hoch (Verkauf).",
    "Lage in 300-Kerzen-Spanne": "Wie oben, aber über 300 Kerzen – findet die großen Tiefs und Hochs.",
    "MACD dreht": "Wird das MACD-Histogramm gerade größer (dreht hoch) oder kleiner (dreht runter)?",
    "RSI-Divergenz": "Kurs macht neues Tief, RSI aber nicht = bullisch. Umgekehrt am Hoch = bärisch.",
    "Stoch-RSI Kreuzung": "Kreuzt die schnelle K-Linie die langsame D-Linie nach oben (Kauf) oder unten?",
    "RSI-Schwung (3)": "Steigt oder fällt der RSI in den letzten 3 Kerzen?",
    "Erholung vom Tief": "Hat sich der Kurs schon vom Tief der letzten 6 Kerzen gelöst (Kauf) bzw. vom Hoch (Verkauf)?",
    "Volumen-Klimax": "Rote Kerze mit sehr hohem Volumen = Ausverkauf (Kauf), grüne = Kaufrausch (Verkauf).",
    "Kerzenmuster": "Rund 75 klassische Kerzenformationen aus 1–5 Kerzen (Hammer, Engulfing, Morning Star, Three White Soldiers, Doji, lange Dochte, Marubozu …). Jedes Muster zählt nur so stark, wie es bisher getroffen hat (Kurs 5 Kerzen später in der erwarteten Richtung, verglichen mit Zufall; nur damals bekannte Fälle). Antippen zeigt die Auswertung je Muster.",
    "Fear & Greed": "Stimmung am Kryptomarkt (alternative.me), direkt übernommen: der Teil-Score ist genau der Index (0 = extreme Angst = Kauf, 100 = extreme Gier = Verkauf), ohne Schwellen.",
    "Dollar-Index (DXY)": "Stärke des US-Dollars. Steigender Dollar bremst Krypto (Verkauf), fallender hilft (Kauf).",
    "Bitcoin/Gold": "Bitcoin-Preis in Unzen Gold, verglichen mit dem Durchschnitt des letzten Jahres. Billig = Kauf.",
    "Kreuz naht": "Nähert sich ein schneller Durchschnitt einem langsamen und wird ihn bald kreuzen? (EMA 20/SMA 50 und "
                  "SMA 50/200). Bullisches Kreuz (z. B. Golden Cross) in Sicht = Kauf, bärisches (Death Cross) = Verkauf.",
    "BTC 200-Wochen-Ø": "Bitcoin-Kurs im Verhältnis zum 200-Wochen-Durchschnitt. Nahe 1× = historisch günstig (Kauf), "
                        "4× und mehr = historisch teuer (Verkauf).",
    "BTC Mayer-Multiple": "Bitcoin-Kurs geteilt durch den 200-Tage-Durchschnitt. Unter 0,8 = günstig, über 2,4 = überhitzt.",
    "BTC Pi-Cycle": "111-Tage-Durchschnitt im Verhältnis zum doppelten 350-Tage-Durchschnitt. Nähert er sich 1, war das "
                    "bisher nahe an großen Zyklus-Hochs.",
    "Halving-Phase": "Tage seit dem letzten Bitcoin-Halving. Bisher kamen die Hochs etwa 1–1,5 Jahre und die Tiefs etwa "
                     "2,5 Jahre danach. Nur bereits stattgefundene Halvings zählen. Achtung: nur 3–4 Zyklen als Erfahrung.",
    "Funding-Rate": "Finanzierungsgebühr der Bitcoin-Futures (Binance). Sehr hoch = viele mit Hebel long (Verkauf), negativ = "
                    "viele short (Kauf).",
    "Abstand zum Allzeithoch": "Wie weit liegt der Coin unter seinem bisherigen Höchststand? Tief darunter = langfristig günstig.",
    "Log-Trendkanal": "Lage im langfristigen logarithmischen Trendkanal des Coins (nur bisherige Daten). Unten im Kanal = günstig.",
    "US-Geldmenge M2": "Jahreswachstum der US-Geldmenge (FRED, mit Veröffentlichungsverzug). Mehr Geld = Rückenwind (Kauf).",
    "Stablecoin-Menge": "Wachstum aller Stablecoins in 30 Tagen (DefiLlama). Wachsende Menge = Kaufkraft wartet (Kauf).",
    "Hash Ribbons": "Bitcoin-Hashrate (Blockchain.com): Miner geben auf und erholen sich wieder – historisch oft nahe großer Tiefs.",
    "MVRV Z-Score": "Abstand von Marktwert und realisiertem Wert (Einstandspreis aller Anleger, Coin Metrics) in Standardabweichungen. "
                    "Unter 0 = Anleger im Schnitt im Verlust (Kauf), über 6–7 = Zyklus-Euphorie (Verkauf).",
    "Zyklus 20 Tage": "Fester 20-Tage-Zyklus (Hurst-Zyklus): Steht die Welle nahe ihrem Tief (Kauf) oder Hoch (Verkauf)?",
    "Zyklus 60 Tage": "Fester 60-Tage-Swing-Zyklus: Bitcoin bildet oft alle 50–70 Tage ein markantes Tief.",
    "Zyklus 1 Jahr": "Fester Jahreszyklus: große Zwischenhochs und -tiefs innerhalb eines Bullen- oder Bärenmarkts.",
    "Zyklus 4 Jahre": "Fester Vier-Jahres-Zyklus (Halving-Zyklus) aus dem Bitcoin-Kurs: Tief zu Tief etwa 1.430 Tage.",
    "Unterstützung/Widerstand": "Wo steht der Kurs zwischen der nächsten Unterstützung (frühere Tiefs/Hochs, steigende Trendlinie) "
                                "und dem nächsten Widerstand? Nahe Unterstützung = Kauf, nahe Widerstand = Verkauf.",
    "CVD-Divergenz": "Kumuliertes Volumen-Delta (aggressive Käufe minus Verkäufe, Binance) gegen den Kurs: Kurs fällt, Käufer "
                     "kaufen aber verstärkt = Kauf; Kurs steigt bei abnehmenden Käufen = Verkauf.",
    "US-Zinsen 10J": "Rendite der 10-jährigen US-Staatsanleihen (FRED), Veränderung über 60 Tage. Steigende Zinsen bremsen (Verkauf).",
    "Fed-Bilanz": "Bilanzsumme der US-Notenbank (FRED WALCL), Veränderung über 13 Wochen. Wachsende Bilanz = mehr Liquidität (Kauf).",
    "Puell-Multiple": "Tägliche Miner-Einnahmen geteilt durch ihren Jahresschnitt (Blockchain.com). Unter 0,5 = Miner unter Druck "
                      "(Kauf), über 3,5 = Miner verdienen extrem und verkaufen (Verkauf).",
    "SOPR": "Werden bewegte Bitcoins mit Gewinn (> 1) oder Verlust (< 1) verkauft? (Coin Metrics, 7-Tage-Schnitt). "
            "Länger unter 1 = Kapitulation (Kauf).",
    "Börsen-Nettozufluss": "Bitcoin, die netto auf Börsen fließen (Coin Metrics, 30 Tage). Hohe Zuflüsse = Verkaufsdruck, "
                           "Abflüsse = Anleger lagern ein (Kauf).",
    "BTC Pi-Cycle-Boden": "150-Tage-EMA gegen den 471-Tage-Durchschnitt × 0,745. Fällt der EMA darunter, war das bisher nahe "
                          "an den großen Tiefs. Reines Kaufsignal, sonst neutral.",
    "Muster im RSI": "Chartmuster (Doppelboden/-top, SKS, Dreiecke, Flaggen) im Verlauf des RSI statt im Kurs – Ausbrüche im RSI "
                     "kommen oft vor dem Ausbruch im Kurs.",
    "Token-Angebot": "Wie schnell wächst die Menge der umlaufenden Token (Unlocks, Inflation)? Starkes Wachstum = Verkaufsdruck. "
                     "Historie wird ab jetzt gesammelt.",
    "Chartmuster": "Klassische Formationen (Doppelboden/-top, Schulter-Kopf-Schulter, Dreiecke, Flaggen, Wimpel, Keile, Tasse mit Henkel) aus bestätigten "
                   "Wendepunkten – Signal beim Ausbruch über bzw. unter die Musterlinie.",
    "Anchored VWAP": "Volumengewichteter Durchschnittspreis seit dem letzten großen Tief bzw. Hoch. Kurs nahe dem VWAP ab Tief "
                     "= Unterstützung (Kauf), nahe dem VWAP ab Hoch = Widerstand (Verkauf).",
    "ADX (Trendstärke)": "Filter: misst die Stärke eines Trends. Über 30–50 werden Signale gegen den Trend (z. B. „überverkauft“ im "
                         "Crash) bis zur Hälfte abgeschwächt. Kein eigener Anteil am Score.",
    "Volatilität (Squeeze)": "Filter: Breite der Bollinger-Bänder im Vergleich zum letzten Jahr. In sehr ruhigen Phasen (unterste 10 %) "
                             "liefern Oszillatoren viele Fehlsignale – der Score wird dann um 30 % gedämpft. Kein eigener Anteil.",
    "OI-Veränderung": "Kurs- und Open-Interest-Veränderung zusammen: Kurs ↑ + OI ↑ (neue Longs) oder Kurs ↓ + OI ↓ (Ausverkauf) "
                      "= stark/Kauf, Kurs ↑ + OI ↓ (nur Short-Eindeckung) oder Kurs ↓ + OI ↑ (neue Shorts) = schwach.",
    "Liquidations-Zonen": "Geschätzte Zonen, in denen gehebelte Positionen liquidiert würden (aus Einstiegen mit viel "
                          "Volumen bzw. steigendem Open Interest und typischen Hebeln). Mehr Liquidationen über dem Kurs = Sog nach oben.",
    "Top-Trader (Binance)": "Long/Short-Verhältnis der Top-Trader auf Binance im Vergleich zu allen Konten: Top-Trader "
                            "deutlich longer als die Masse = Kauf.",
    "Top-Trader (Hyperliquid)": "Netto-Positionierung der profitabelsten Trader der Hyperliquid-Bestenliste in diesem Coin "
                                "(+1 = alle long, −1 = alle short).",
    "COT: Vermögensverwalter": "Netto-Position der Vermögensverwalter in Bitcoin-Futures an der CME (CFTC-Bericht, wöchentlich), "
                               "verglichen mit dem letzten Jahr.",
    "Wochen-RSI": "RSI auf Wochenkerzen. Unter 30 fast nur am Ende von Bärenmärkten (Kauf), über 80–85 bei Zyklus-Hochs (Verkauf); "
                  "bärische Divergenz am Hoch verstärkt das Verkaufssignal.",
    "BTC-Dominanz": "Nur Altcoins. Steigt Bitcoin gegenüber den Altcoins, fließt Geld ab (Verkauf), fällt sie = Kauf. "
                    "Näherung aus den Top-20-Coins.",
}


# Vorlauf in Tagen (positiv = läuft dem Kurs voraus, negativ = hinterher, 0 = zeitgleich) – grobe Erfahrungswerte
IND_LEAD = {
    "US-Geldmenge M2": 75, "Fed-Bilanz": 60, "Stablecoin-Menge": 21, "US-Zinsen 10J": 20, "Dollar-Index (DXY)": 20,
    "Börsen-Nettozufluss": 5, "Funding-Rate": 3, "Liquidations-Zonen": 2, "Top-Trader (Binance)": 3,
    "Top-Trader (Hyperliquid)": 3, "COT: Vermögensverwalter": 10, "OI-Veränderung": 1, "Anchored VWAP": 0,
    "ADX (Trendstärke)": -3, "Volatilität (Squeeze)": 0, "CVD-Divergenz": 2, "RSI-Divergenz": 3, "Kreuz naht": 3, "Chartmuster": 0, "Muster im RSI": 2, "Token-Angebot": 30,
    "Zyklus 4 Jahre": 120, "Zyklus 1 Jahr": 30, "Zyklus 60 Tage": 7, "Zyklus 20 Tage": 2, "Halving-Phase": 90,
    "Hash Ribbons": 0, "Puell-Multiple": 0, "SOPR": 0, "MVRV Z-Score": 0, "BTC Pi-Cycle": 0, "BTC Pi-Cycle-Boden": 0,
    "Fear & Greed": 0, "RSI (14)": 0, "Bollinger %B": 0, "Unterstützung/Widerstand": 0, "Volumen-Klimax": 0,
    "Kerzenmuster": 0, "Lage in 100-Kerzen-Spanne": 0, "Lage in 300-Kerzen-Spanne": 0, "Abstand zum Allzeithoch": 0,
    "Log-Trendkanal": 0, "BTC Mayer-Multiple": 0, "Bitcoin/Gold": 0, "BTC-Dominanz": 0,
    "Abstand EMA 50": -10, "Abstand SMA 200": -40, "BTC 200-Wochen-Ø": -60, "MACD dreht": -2, "Stoch-RSI Kreuzung": -1,
    "RSI-Schwung (3)": -1, "Erholung vom Tief": -2, "Wochen-RSI": -7,
    "MFI (Geld-Fluss)": 0, "OBV-Divergenz": 2, "SuperTrend": -3, "Bull Market Support Band": -20, "Coinbase-Prämie": 2,
    "Netto-Liquidität": 45, "Hochzins-Spreads": 10, "Stablecoin-Kaufkraft (SSR)": 7, "ETH/BTC": 3, "TD Sequential": 1,
    "Choppiness (Seitwärts)": 0, "Volumen-Profil": 0, "STH-MVRV": 0, "LTH-MVRV": 0, "Kanal-Abstand": 0, "Kanal-Ausbruch": 0, "Elliott-Wellen": 0, "Bodenbildung": 0, "Vorlauf durch Bitcoin": 1,
    "Marktstruktur": 0, "Fibonacci": 0, "Runde Zahlen": 0, "Realized Price": 0,
}
IND_SRC = {
    "Fear & Greed": "alternative.me", "Dollar-Index (DXY)": "Yahoo / FRED", "Bitcoin/Gold": "Kurs + Yahoo-Gold",
    "US-Geldmenge M2": "FRED (M2SL), ersatzweise US-Notenbank H.6 oder eco3min", "Fed-Bilanz": "FRED (WALCL)", "US-Zinsen 10J": "FRED (DGS10), ersatzweise Yahoo (^TNX)",
    "Stablecoin-Menge": "DefiLlama", "Hash Ribbons": "Blockchain.com", "Puell-Multiple": "Blockchain.com",
    "MVRV Z-Score": "Coin Metrics", "SOPR": "Coin Metrics", "Börsen-Nettozufluss": "Coin Metrics",
    "Funding-Rate": "Binance Futures", "CVD-Divergenz": "Binance (Taker-Volumen)", "BTC-Dominanz": "Top-20-Kurse",
    "BTC 200-Wochen-Ø": "BTC-Kurs", "BTC Mayer-Multiple": "BTC-Kurs", "BTC Pi-Cycle": "BTC-Kurs",
    "BTC Pi-Cycle-Boden": "BTC-Kurs", "Halving-Phase": "Halving-Termine", "Zyklus 4 Jahre": "BTC-Kurs",
    "Liquidations-Zonen": "Kurs, Volumen, Binance-OI (Schätzung)", "Top-Trader (Binance)": "Binance Futures (Archiv)",
    "Top-Trader (Hyperliquid)": "Hyperliquid-Bestenliste", "COT: Vermögensverwalter": "CFTC (COT-Bericht)",
    "OI-Veränderung": "Binance Futures (Archiv)", "Token-Angebot": "CoinGecko (Umlaufmenge)",
    "Coinbase-Prämie": "Coinbase Exchange + Binance", "Bull Market Support Band": "Kurs", "SuperTrend": "Kurs",
    "MFI (Geld-Fluss)": "Kurs + Volumen", "OBV-Divergenz": "Kurs + Volumen",
    "Netto-Liquidität": "FRED (WALCL, WTREGEN, RRPONTSYD)", "Hochzins-Spreads": "FRED (BAMLH0A0HYM2), ersatzweise Yahoo (HYG/IEF)",
    "Stablecoin-Kaufkraft (SSR)": "Coin Metrics + DefiLlama", "ETH/BTC": "Binance", "TD Sequential": "Kurs",
    "Choppiness (Seitwärts)": "Kurs", "Volumen-Profil": "Kurs + Volumen", "STH-MVRV": "BGeometrics (bitcoin-data.com)",
    "LTH-MVRV": "BGeometrics (bitcoin-data.com)", "Kanal-Abstand": "Kurs", "Kanal-Ausbruch": "Kurs", "Elliott-Wellen": "Kurs", "Bodenbildung": "Kurs", "Vorlauf durch Bitcoin": "Kurs + Bitcoin-Kurs",
    "Marktstruktur": "Kurs", "Fibonacci": "Kurs", "Runde Zahlen": "Kurs", "Realized Price": "Coin Metrics",
}

STABLE_SYMBOLS = {
    "USDT", "USDC", "DAI", "FDUSD", "TUSD", "USDE", "USDS", "PYUSD", "USDD", "FRAX", "LUSD",
    "GUSD", "USDP", "BUSD", "EURC", "EURS", "EURT", "USD0", "USDX", "RLUSD", "USDG", "USD1",
    "USDTB", "BFUSD", "SUSDE", "SUSDS", "USDY", "USYC", "BUIDL", "USDF", "USDB", "CRVUSD",
    "GHO", "DOLA", "MIM", "USTC", "XAUT", "PAXG", "USDA", "USDO", "AUSD", "FXUSD", "USDN",
    "SDAI", "OUSG", "USDM", "USR", "DEUSD", "USDZ", "USDL", "USDQ", "FRXUSD", "AVUSD", "USDAI",
}
WRAPPED_SYMBOLS = {
    "WBTC", "WETH", "STETH", "WSTETH", "WEETH", "EETH", "CBBTC", "RETH", "METH", "EZETH",
    "WBETH", "SOLVBTC", "LBTC", "BTCB", "JITOSOL", "MSOL", "BNSOL", "CLBTC", "RSETH", "OSETH",
    "CBETH", "SAVAX", "WBNB", "WTRX", "TBTC", "JSOL", "SWETH", "PUFETH", "LSETH",
    "FBTC", "UNIBTC", "PUMPBTC", "EBTC", "SFRXETH", "FRXETH", "WHYPE", "KHYPE", "STHYPE",
    "BBSOL", "HSOL", "STS", "WS", "XSOLVBTC", "ENABTC", "WEETHS", "RSWETH", "ETHX", "TETH",
}
NAME_SKIP = ("wrapped", "staked", "bridged", "restaked", "liquid staking", "tokenized", "bitcoin bep2")

SESSION = requests.Session()
SESSION.headers["User-Agent"] = "krypto-dashboard/4.0 (+github-actions)"
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


class Blocked(Exception):
    pass


class NotFound(Exception):
    pass


def log(*a):
    print(*a, flush=True)


def http_get(url, params=None, tries=4, timeout=25, headers=None, as_text=False):
    last = None
    for i in range(tries):
        try:
            r = SESSION.get(url, params=params, timeout=timeout, headers=headers)
            if r.status_code == 429:
                wait = int(r.headers.get("Retry-After") or 0) or 15 * (i + 1)
                log(f"  Rate-Limit – warte {wait}s")
                time.sleep(min(wait, 60))
                continue
            if r.status_code in (403, 451):
                raise Blocked(f"HTTP {r.status_code}")
            if r.status_code in (400, 404):
                raise NotFound(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r.text if as_text else r.json()
        except (Blocked, NotFound):
            raise
        except Exception as e:
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"{url}: {last}")


# ----------------------------------------------------------------- Coin-Liste
def coins_from_coingecko():
    url = "https://api.coingecko.com/api/v3/coins/markets"
    rows = http_get(url, {"vs_currency": "usd", "order": "market_cap_desc", "per_page": CANDIDATES,
                          "page": 1, "sparkline": "false", "price_change_percentage": "24h"})
    stable_ids = set()
    try:
        time.sleep(3)
        st = http_get(url, {"vs_currency": "usd", "category": "stablecoins", "per_page": 250, "page": 1})
        stable_ids = {c["id"] for c in st}
    except Exception as e:
        log("  Stablecoin-Kategorie nicht abrufbar:", e)
    return [{"sym": (c.get("symbol") or "").upper(), "name": c.get("name") or "",
             "rank": c.get("market_cap_rank") or 9999, "price": c.get("current_price"),
             "mcap": c.get("market_cap"), "chg": c.get("price_change_percentage_24h"),
             "circ": c.get("circulating_supply"), "tot": c.get("max_supply") or c.get("total_supply"),
             "stable": c.get("id") in stable_ids} for c in rows]


def coins_from_coinpaprika():
    rows = http_get("https://api.coinpaprika.com/v1/tickers", {"quotes": "USD"}, timeout=40)
    rows = sorted([r for r in rows if r.get("rank")], key=lambda r: r["rank"])[:CANDIDATES]
    out = []
    for c in rows:
        q = (c.get("quotes") or {}).get("USD", {})
        out.append({"sym": (c.get("symbol") or "").upper(), "name": c.get("name") or "",
                    "rank": c.get("rank"), "price": q.get("price"), "mcap": q.get("market_cap"),
                    "chg": q.get("percent_change_24h"), "stable": False,
                    "circ": c.get("circulating_supply"), "tot": c.get("max_supply") or c.get("total_supply")})
    return out


def is_excluded(c):
    sym, name, price = c["sym"], c["name"].lower(), c["price"] or 0
    if c["stable"] or sym in STABLE_SYMBOLS or sym in WRAPPED_SYMBOLS:
        return True
    if any(k in name for k in NAME_SKIP) or "stablecoin" in name:
        return True
    return ("USD" in sym or "usd" in name) and 0.95 < price < 1.05


def load_coins():
    for fn in (coins_from_coingecko, coins_from_coinpaprika):
        try:
            coins = fn()
            if coins:
                log(f"Coin-Liste über {fn.__name__}: {len(coins)} Kandidaten")
                return sorted([c for c in coins if not is_excluded(c)], key=lambda c: c["rank"])
        except Exception as e:
            log(f"{fn.__name__} fehlgeschlagen: {e}")
    raise SystemExit("Keine Coin-Liste abrufbar – Abbruch.")


# ----------------------------------------------------------------- Kerzen
def to_epoch(x):
    """Datum → Unix-Sekunden, unabhängig von der internen Zeitauflösung (pandas 2: ns, pandas 3: us)."""
    d = pd.to_datetime(x)
    return ((d - pd.Timestamp("1970-01-01")) // pd.Timedelta(seconds=1)).astype("int64")


def to_df(rows):
    rows = sorted({int(r[0]): r for r in rows}.values(), key=lambda r: int(r[0]))
    df = pd.DataFrame(rows, columns=["t", "o", "h", "l", "c", "v"])
    return df.astype({"t": "int64", "o": float, "h": float, "l": float, "c": float, "v": float})


def binance(base):
    def fetch(sym, tf):
        if tf in FULL_HISTORY:   # komplette Historie seitenweise laden
            rows, start = [], 0
            for _ in range(12):
                data = http_get(f"{base}/api/v3/klines", {"symbol": f"{sym}USDT", "interval": tf,
                                                          "limit": 1000, "startTime": start})
                rows += data
                if len(data) < 1000:
                    break
                start = int(data[-1][0]) + 1
                time.sleep(0.1)
        else:                    # die letzten NATIVE_LIMIT Kerzen, seitenweise rückwärts
            rows, end = [], None
            while len(rows) < NATIVE_LIMIT[tf]:
                p = {"symbol": f"{sym}USDT", "interval": tf, "limit": min(1000, NATIVE_LIMIT[tf] - len(rows))}
                if end:
                    p["endTime"] = end
                data = http_get(f"{base}/api/v3/klines", p)
                if not data:
                    break
                rows = data + rows
                if len(data) < p["limit"]:
                    break
                end = int(data[0][0]) - 1
                time.sleep(0.05)
        df = to_df([(int(k[0]) // 1000, k[1], k[2], k[3], k[4], k[5]) for k in rows])
        tb = {int(k[0]) // 1000: float(k[9]) for k in rows if len(k) > 9}
        if tb:
            df["tb"] = df["t"].map(tb).astype(float)   # Volumen der aggressiven Käufe (für das CVD)
        return df
    return fetch


OKX_BAR = {"1h": "1Hutc", "4h": "4Hutc", "1d": "1Dutc", "1w": "1Wutc", "1M": "1Mutc"}


def okx(sym, tf):
    data = http_get("https://www.okx.com/api/v5/market/candles",
                    {"instId": f"{sym}-USDT", "bar": OKX_BAR[tf], "limit": 300})
    if str(data.get("code")) != "0" or not data.get("data"):
        raise NotFound(data.get("msg") or "leer")
    return to_df([(int(k[0]) // 1000, k[1], k[2], k[3], k[4], k[5]) for k in data["data"]])


KUCOIN_TYPE = {"1h": "1hour", "4h": "4hour", "1d": "1day", "1w": "1week"}


def kucoin(sym, tf):
    if tf == "1M":
        return aggregate(kucoin(sym, "1d"), "month")
    end = int(time.time())
    data = http_get("https://api.kucoin.com/api/v1/market/candles",
                    {"type": KUCOIN_TYPE[tf], "symbol": f"{sym}-USDT",
                     "startAt": end - 1500 * TF_SEC[tf], "endAt": end})
    if str(data.get("code")) != "200000" or not data.get("data"):
        raise NotFound(data.get("msg") or "leer")
    return to_df([(int(k[0]), k[1], k[3], k[4], k[2], k[5]) for k in data["data"]])


SOURCES = [("Binance", binance("https://data-api.binance.vision")),
           ("Binance", binance("https://api.binance.com")),
           ("OKX", okx), ("KuCoin", kucoin)]
DEAD = set()


def aggregate(df, how):
    if df is None or df.empty:
        return df
    dt = pd.to_datetime(df["t"], unit="s", utc=True)
    if how == "5d":
        key = df["t"] // (5 * 86400)
    elif how == "2w":
        key = (df["t"] - 4 * 86400) // (14 * 86400)
    elif how == "month":
        key = dt.dt.year * 12 + dt.dt.month
    elif how == "6M":
        key = dt.dt.year * 2 + (dt.dt.month - 1) // 6
    else:
        key = dt.dt.year
    g = df.groupby(np.asarray(key), sort=True)
    out = pd.DataFrame({"t": g["t"].first(), "o": g["o"].first(), "h": g["h"].max(),
                        "l": g["l"].min(), "c": g["c"].last(), "v": g["v"].sum()}).reset_index(drop=True)
    if how in ("5d", "2w") and len(out) > 3:
        out = out.iloc[1:].reset_index(drop=True)
    return out


def bitstamp_daily(pair="btcusd"):
    # In festen Fenstern (Start UND Ende) laden – mit nur „start“ liefert Bitstamp teils einen falschen Zeitraum,
    # was 2014 eine Lücke bis 2017 (scheinbarer Sprung von 400 auf 4.000 $) verursacht hat.
    rows, start, now = [], 1313000000, int(time.time())
    while start < now:
        end = start + 900 * 86400
        d = http_get(f"https://www.bitstamp.net/api/v2/ohlc/{pair}/", {"step": 86400, "limit": 1000, "start": start, "end": end})
        o = (d.get("data") or {}).get("ohlc") or []
        ok = [x for x in o if start - 86400 <= int(x["timestamp"]) <= end + 86400]
        if len(ok) < len(o):
            log(f"  Bitstamp: {len(o) - len(ok)} Kerzen außerhalb des angefragten Zeitraums verworfen")
        rows += [(int(x["timestamp"]), x["open"], x["high"], x["low"], x["close"], x["volume"]) for x in ok]
        start = end + 86400
        time.sleep(0.3)
    return to_df(rows) if rows else None


def blockchain_daily():
    """Durchschnittlicher Bitcoin-Tageskurs (Blockchain.com) – nur Schlusskurse, daher flache Kerzen ohne Volumen."""
    d = http_get("https://api.blockchain.info/charts/market-price",
                 {"timespan": "all", "format": "json", "sampled": "false"}, timeout=40)
    rows = [((int(v["x"]) // 86400) * 86400, float(v["y"]), float(v["y"]), float(v["y"]), float(v["y"]), np.nan)
            for v in d.get("values", []) if float(v["y"]) > 0]
    return to_df(rows) if rows else None


def bitfinex_daily(sym):
    for s in (f"t{sym}USD", f"t{sym}:USD"):
        try:
            d = http_get(f"https://api-pub.bitfinex.com/v2/candles/trade:1D:{s}/hist",
                         {"limit": 10000, "sort": 1}, tries=2)
        except Exception:
            continue
        finally:
            time.sleep(2.2)              # Bitfinex: höchstens 30 Abfragen pro Minute
        if isinstance(d, list) and d and isinstance(d[0], list):
            return to_df([(int(k[0]) // 1000, k[1], k[3], k[4], k[2], k[5]) for k in d])   # MTS, O, C, H, L, V
    return None


def splice(base, older, need_overlap=True):
    """Hängt ältere Kerzen vor die vorhandenen – nur, wenn die Kurse im Überlappungszeitraum zusammenpassen."""
    if older is None or older.empty or base is None or base.empty:
        return base, 0
    first = int(base["t"].iloc[0])
    ov = older[(older["t"] >= first) & (older["t"] < first + 90 * 86400)].merge(base[["t", "c"]], on="t", suffixes=("", "_b"))
    if len(ov) >= 10:
        ratio = float(np.median(ov["c"] / ov["c_b"]))
        if not 0.9 < ratio < 1.1:
            return base, 0
    elif need_overlap:
        return base, 0
    old = older[older["t"] < first].drop_duplicates("t").sort_values("t").reset_index(drop=True)
    if old.empty:
        return base, 0
    old = check_older(old, base)
    if old.empty:
        return base, 0
    return pd.concat([old, base], ignore_index=True), len(old)


def check_older(old, base, max_gap=4, max_jump=2.5):
    """Datenprüfung für angehängte ältere Kerzen: Lücken über `max_gap` Tagen oder Sprünge um mehr als das
    `max_jump`-Fache von einer Kerze zur nächsten (auch am Übergang zu den neueren Daten) gelten als Fehler –
    alles vor der letzten Fehlerstelle wird verworfen."""
    t = np.r_[old["t"].values, int(base["t"].iloc[0])]
    c = np.r_[old["c"].values.astype(float), float(base["o"].iloc[0])]
    gap = np.diff(t) > max_gap * 86400
    with np.errstate(divide="ignore", invalid="ignore"):
        jump = np.abs(np.diff(np.log(c))) > np.log(max_jump)
    bad = np.where(gap | jump)[0]
    if len(bad):
        k = int(bad[-1])
        when = datetime.fromtimestamp(int(t[k]), timezone.utc).strftime("%d.%m.%Y")
        log(f"  Datenprüfung: {'Lücke' if gap[k] else 'Sprung'} am {when} – {k + 1} ältere Kerzen davor verworfen")
        return old.iloc[k + 1:].reset_index(drop=True)
    return old


def check_jumps(sym, frames):
    """Warnung ins Protokoll, wenn eine Kerze unplausibel weit von der vorigen entfernt ist."""
    for tf, df in frames.items():
        c = df["c"].values.astype(float)
        if len(c) < 3:
            continue
        with np.errstate(divide="ignore", invalid="ignore"):
            r = np.abs(np.diff(np.log(c)))
        lim = np.log(3.0 if tf in ("1h", "4h", "1d") else 5.0)
        for k in np.where(r > lim)[0][:3]:
            when = datetime.fromtimestamp(int(df["t"].iloc[k + 1]), timezone.utc).strftime("%d.%m.%Y")
            log(f"  Datenprüfung {sym} {tf}: Sprung ×{np.exp(r[k]):.1f} am {when}")


def regroup(daily, how):
    """Tageskerzen zu Wochen (Montag) oder Monaten zusammenfassen, mit sauberem Startzeitpunkt."""
    dt = pd.to_datetime(daily["t"], unit="s", utc=True)
    if how == "w":
        key = (daily["t"] - 4 * 86400) // (7 * 86400)
        start = key * 7 * 86400 + 4 * 86400
    else:
        key = dt.dt.year * 12 + dt.dt.month - 1
        start = to_epoch(pd.DataFrame({"year": key // 12, "month": key % 12 + 1, "day": 1}))
    g = daily.assign(k=np.asarray(key), s=np.asarray(start)).groupby("k", sort=True)
    return pd.DataFrame({"t": g["s"].first().astype("int64"), "o": g["o"].first(), "h": g["h"].max(), "l": g["l"].min(),
                         "c": g["c"].last(), "v": g["v"].sum(min_count=1)}).reset_index(drop=True)


def extend_history(sym, rank, frames):
    """Verlängert Tages-, Wochen- und Monatskerzen um ältere Daten anderer Quellen."""
    d = frames.get("1d")
    if d is None or d.empty:
        return []
    used = []
    try:
        if sym == "BTC":
            d, n = splice(d, bitstamp_daily(), need_overlap=False)
            if n:
                used.append(f"Bitstamp ({n} Tage)")
            d, n = splice(d, blockchain_daily(), need_overlap=True)
            if n:
                used.append(f"Blockchain.com ({n} Tage)")
        elif rank <= EXTEND_RANK and int(d["t"].iloc[0]) < 1577836800:    # nur ältere Coins (auf Binance vor 2020)
            d, n = splice(d, bitfinex_daily(sym), need_overlap=True)
            if n:
                used.append(f"Bitfinex ({n} Tage)")
    except Exception as e:
        log(f"  {sym}: ältere Historie nicht verfügbar ({e})")
    if not used:
        return []
    frames["1d"] = d
    for tf, how in (("1w", "w"), ("1M", "m")):
        cur = frames.get(tf)
        agg = regroup(d, how)
        if cur is None or cur.empty:
            frames[tf] = agg
        else:
            frames[tf] = pd.concat([agg[agg["t"] < int(cur["t"].iloc[0])], cur], ignore_index=True)
    return used


def load_all(sym, rank=9999):
    for i, (name, fetch) in enumerate(SOURCES):
        if i in DEAD:
            continue
        try:
            base = fetch(sym, "4h")
            if len(base) < SCORE_MIN:
                continue
        except Blocked as e:
            log(f"  {name} (Quelle {i}) gesperrt ({e}) – übersprungen")
            DEAD.add(i)
            continue
        except Exception:
            continue
        frames = {"4h": base}
        for tf in ("1h", "1d", "1w", "1M"):
            try:
                time.sleep(0.1)
                frames[tf] = fetch(sym, tf)
            except Exception:
                pass
        extra = extend_history(sym, rank, frames)
        if extra:
            name = name + " + " + " + ".join(extra)
        if "1d" in frames:
            frames["5d"] = aggregate(frames["1d"], "5d")
        if "1w" in frames:
            frames["2w"] = aggregate(frames["1w"], "2w")
        if "1M" in frames:
            frames["6M"] = aggregate(frames["1M"], "6M")
            frames["1y"] = aggregate(frames["1M"], "1y")
        return name, {k: v for k, v in frames.items() if v is not None and len(v) >= 2}
    return None, None


# ----------------------------------------------------------------- Markt-Daten
def yahoo_daily(symbol):
    # Achtung: mit range=max liefert Yahoo oft nur Monats- oder Quartalswerte. Deshalb fester Zeitraum (20 Jahre),
    # ersatzweise 10 Jahre; kommen trotzdem keine Tageswerte, lieber Fehler als falsche Veränderungsraten.
    now = int(time.time())
    for params in ({"period1": now - 20 * 365 * 86400, "period2": now, "interval": "1d"}, {"range": "10y", "interval": "1d"}):
        data = http_get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}", params,
                        headers={"User-Agent": BROWSER_UA}, tries=2)
        res = data["chart"]["result"][0]
        s = pd.Series(res["indicators"]["quote"][0]["close"], index=np.asarray(res["timestamp"], dtype="int64"),
                      dtype=float).dropna()
        s.index = (s.index // 86400) * 86400
        s = s[~s.index.duplicated(keep="last")]
        if len(s) > 30 and np.median(np.diff(s.index.values[-300:])) <= 4 * 86400:
            return s
    raise RuntimeError(f"Yahoo liefert für {symbol} keine Tageswerte")


FRED_DOWN = []   # einmal nicht erreichbar -> restliche FRED-Reihen in diesem Lauf überspringen


def fred_daily(series_id):
    if FRED_DOWN:
        raise RuntimeError("FRED übersprungen (nicht erreichbar)")
    try:
        txt = http_get("https://fred.stlouisfed.org/graph/fredgraph.csv", {"id": series_id},
                       headers={"User-Agent": BROWSER_UA}, as_text=True, tries=1, timeout=30)
    except NotFound:
        raise
    except Exception:
        FRED_DOWN.append(series_id)
        raise
    df = pd.read_csv(io.StringIO(txt))
    df.columns = ["date", "v"]
    df["v"] = pd.to_numeric(df["v"], errors="coerce")
    df = df.dropna()
    idx = to_epoch(df["date"]).values
    return pd.Series(df["v"].values, index=idx, dtype=float)


def walcl_h41():
    """Fed-Bilanzsumme (Mio. USD, Mittwochsstand) aus der H.4.1 der US-Notenbank (XML-Paket der Release-Seite, ca. 120 MB).
    Serie RESPPANWW = „Total assets, Wednesday level“ – dieselbe Reihe wie FRED WALCL. Wegen der Größe nur einmal pro Woche
    neu laden; dazwischen der zuletzt veröffentlichte Stand (data/walcl.json)."""
    import re as _re
    old = prev_json("data/walcl.json")
    if old and old.get("t") and time.time() - old["t"] < 6 * 86400 and len(old.get("d", [])) > 100:
        s_ = pd.Series([v for _, v in old["d"]], index=np.array([t for t, _ in old["d"]], dtype="int64"), dtype=float)
        save_json("data/walcl.json", old)
        return s_
    last_err = None
    for url, params in (("https://www.federalreserve.gov/releases/h41/data/FRB_h41_xml.zip", None),
                        ("https://www.federalreserve.gov/datadownload/Output.aspx", {"rel": "H41", "filetype": "zip"})):
        try:
            r = SESSION.get(url, params=params, headers={"User-Agent": BROWSER_UA}, timeout=240)
            r.raise_for_status()
            z = zipfile.ZipFile(io.BytesIO(r.content))
            names_, found = [], None
            for nm in z.namelist():
                if not nm.lower().endswith(".xml") or "struct" in nm.lower():
                    continue
                buf = ""
                with z.open(nm) as fh:
                    while True:
                        chunk = fh.read(8 << 20)
                        if not chunk and not buf:
                            break
                        buf += chunk.decode("utf-8", "ignore")
                        # vollständige Serien im Puffer abarbeiten
                        while True:
                            m_ = _re.search(r"<(?:\w+:)?Series\b([^>]*)>", buf)
                            if not m_:
                                buf = buf[-2000:]
                                break
                            e_ = _re.search(r"</(?:\w+:)?Series>", buf[m_.end():])
                            if not e_:
                                buf = buf[m_.start():]
                                break
                            body = buf[m_.end():m_.end() + e_.start()]
                            sn = _re.search(r'SERIES_NAME="([^"]+)"', m_.group(1))
                            snm = sn.group(1) if sn else "?"
                            if snm.startswith("RESPPANWW") or snm.startswith("RESPPA_N.WW"):
                                obs = _re.findall(r'TIME_PERIOD="(\d{4}-\d{2}-\d{2})"[^>]*?OBS_VALUE="([-\d.]+)"', body) or \
                                    [(b, a) for a, b in _re.findall(r'OBS_VALUE="([-\d.]+)"[^>]*?TIME_PERIOD="(\d{4}-\d{2}-\d{2})"', body)]
                                if len(obs) > 100:
                                    found = obs
                                    break
                            elif snm.startswith("RESPPA"):
                                names_.append(snm)
                            buf = buf[m_.end() + e_.end():]
                        if found or not chunk:
                            break
                if found:
                    break
            if not found:
                raise RuntimeError(f"Bilanzsumme nicht gefunden (ähnliche Reihen: {', '.join(names_[:6]) or 'keine'})")
            idx = to_epoch(pd.Series([d for d, _ in found])).values
            s_ = pd.Series([float(v) for _, v in found], index=idx, dtype=float)
            save_json("data/walcl.json", {"t": int(time.time()), "d": [[int(t), float(v)] for t, v in s_.items()]})
            return s_
        except Exception as e:
            last_err = e
    raise RuntimeError(f"H.4.1: {last_err}")


def tga_treasury():
    """Konto der US-Regierung bei der Fed (TGA, Mio. USD, täglich) vom US-Finanzministerium (Daily Treasury Statement).
    Ab April 2022 Zeile „Treasury General Account (TGA) Closing Balance“ (Wert in open_today_bal), davor „Federal Reserve Account“."""
    out, page = {}, 1
    while page <= 20:
        d = http_get("https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/dts/operating_cash_balance",
                     {"fields": "record_date,account_type,open_today_bal,close_today_bal", "filter": "record_date:gte:2015-01-01",
                      "page[size]": 10000, "page[number]": page}, tries=2, timeout=60)
        for r in d.get("data", []):
            at = r.get("account_type") or ""
            v = None
            if at.startswith("Treasury General Account (TGA) Closing Balance"):
                v = r.get("open_today_bal")
            elif at == "Federal Reserve Account":
                v = r.get("close_today_bal")
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            out[r["record_date"]] = v
        if page >= int((d.get("meta") or {}).get("total-pages") or 1):
            break
        page += 1
    if not out:
        raise RuntimeError("Treasury: keine TGA-Werte")
    ks = sorted(out)
    return pd.Series([out[k] for k in ks], index=to_epoch(pd.Series(ks)).values, dtype=float)


def rrp_nyfed():
    """Reverse Repo der New York Fed (angenommenes Volumen je Tag, in Mrd. USD – wie FRED RRPONTSYD)."""
    tot = {}
    y0 = 2014
    for y in range(y0, datetime.now(timezone.utc).year + 1):
        d = http_get("https://markets.newyorkfed.org/api/rp/reverserepo/propositions/search.json",
                     {"startDate": f"{y}-01-01", "endDate": f"{y}-12-31"}, tries=2, timeout=60)
        for op in (d.get("repo") or {}).get("operations", []):
            try:
                tot[op["operationDate"]] = tot.get(op["operationDate"], 0.0) + float(op.get("totalAmtAccepted") or 0) / 1e9
            except (KeyError, TypeError, ValueError):
                continue
    if not tot:
        raise RuntimeError("NY Fed: keine Reverse-Repo-Werte")
    ks = sorted(tot)
    return pd.Series([tot[k] for k in ks], index=to_epoch(pd.Series(ks)).values, dtype=float)


def m2_fed_h6():
    """US-M2 (saisonbereinigt, Monat) direkt von der US-Notenbank (H.6, Data Download Program, SDMX-ZIP).
    Zwischengespeichert in site/data/m2_cache.csv (Monatswert – Neuladen höchstens alle 3 Tage)."""
    cpath = os.path.join(OUT_DIR, "data", "m2_cache.csv")
    try:
        if os.path.exists(cpath) and time.time() - os.path.getmtime(cpath) < 3 * 86400:
            df = pd.read_csv(cpath)
            if len(df) > 100:
                return pd.Series(df["v"].values.astype(float), index=df["t"].values.astype("int64"))
    except Exception:
        pass
    import zipfile, re as _re
    r = SESSION.get("https://www.federalreserve.gov/datadownload/Output.aspx", params={"rel": "H6", "filetype": "zip"},
                    headers={"User-Agent": BROWSER_UA}, timeout=90)
    r.raise_for_status()
    z = zipfile.ZipFile(io.BytesIO(r.content))
    xml = None
    for nm in z.namelist():
        if nm.lower().endswith(".xml") and "struct" not in nm.lower():
            xml = z.read(nm).decode("utf-8", "ignore"); break
    if not xml:
        raise RuntimeError("H.6: keine Datendatei im ZIP")
    # Serie „M2.M“ = M2, saisonbereinigt, monatlich (NSA hieße M2_N.M)
    best = None
    for m_ in _re.finditer(r"<(?:\w+:)?Series\b([^>]*)>(.*?)</(?:\w+:)?Series>", xml, _re.S):
        attrs, body = m_.group(1), m_.group(2)
        nm = _re.search(r'SERIES_NAME="([^"]+)"', attrs)
        if not nm or nm.group(1) != "M2.M":
            continue
        obs = _re.findall(r'TIME_PERIOD="(\d{4}-\d{2})(?:-\d{2})?"[^>]*?OBS_VALUE="([-\d.]+)"', body)
        if not obs:
            obs = [(b, a) for a, b in _re.findall(r'OBS_VALUE="([-\d.]+)"[^>]*?TIME_PERIOD="(\d{4}-\d{2})', body)]
        if obs:
            best = obs; break
    if not best:
        raise RuntimeError("H.6: Serie M2.M nicht gefunden")
    idx = to_epoch(pd.Series([d + "-01" for d, _ in best])).values
    s = pd.Series([float(v) for _, v in best], index=idx, dtype=float)
    try:
        os.makedirs(os.path.dirname(cpath), exist_ok=True)
        pd.DataFrame({"t": s.index, "v": s.values}).to_csv(cpath, index=False)
    except Exception:
        pass
    return s


def m2_eco3min():
    """Ersatz: fertige Jahreswachstums-Reihe von eco3min (aus FRED M2SL). Liefert J/J-Wachstum (Anteil), nicht den Bestand."""
    txt = SESSION.get("https://eco3min.fr/dataset/m2-growth-rate.csv", headers={"User-Agent": BROWSER_UA}, timeout=40)
    txt.raise_for_status()
    df = pd.read_csv(io.StringIO(txt.text))
    dc = [c for c in df.columns if "date" in c.lower()][0]
    vc = [c for c in df.columns if "yoy" in c.lower()][0]
    df[vc] = pd.to_numeric(df[vc], errors="coerce")
    df = df.dropna(subset=[vc])
    s = pd.Series(df[vc].values / 100.0, index=to_epoch(df[dc]).values, dtype=float)
    s.attrs["yoy"] = True
    return s


def m2_fallback():
    errs = []
    for nm, fn in (("Notenbank H.6", m2_fed_h6), ("eco3min", m2_eco3min)):
        try:
            s = fn()
            if len(s) > 30:
                log(f"M2 über {nm}: {len(s)} Werte")
                s.attrs["src"] = nm
                return s
            errs.append(f"{nm}: nur {len(s)} Werte")
        except Exception as e:
            errs.append(f"{nm}: {str(e)[:80]}")
    raise RuntimeError(" · ".join(errs))


def blockchain_chart(name):
    d = http_get(f"https://api.blockchain.info/charts/{name}", {"timespan": "all", "format": "json", "sampled": "false"},
                 timeout=40)
    v = d.get("values", [])
    return pd.Series([float(x["y"]) for x in v], index=np.array([(int(x["x"]) // 86400) * 86400 for x in v], dtype="int64"))


def stable_daily():
    d = http_get("https://stablecoins.llama.fi/stablecoincharts/all", timeout=40)
    rows = [((int(x["date"]) // 86400) * 86400, float((x.get("totalCirculatingUSD") or {}).get("peggedUSD") or 0)) for x in d]
    rows = [r for r in rows if r[1] > 0]
    return pd.Series([r[1] for r in rows], index=np.array([r[0] for r in rows], dtype="int64"))


def mvrv_daily():
    rows, url, params = [], "https://community-api.coinmetrics.io/v4/timeseries/asset-metrics", \
        {"assets": "btc", "metrics": "CapMVRVCur", "frequency": "1d", "page_size": 10000}
    for _ in range(3):
        d = http_get(url, params, tries=2, timeout=40)
        rows += [(int(pd.Timestamp(x["time"]).timestamp()) // 86400 * 86400, float(x["CapMVRVCur"]))
                 for x in d.get("data", []) if x.get("CapMVRVCur") not in (None, "")]
        nxt = d.get("next_page_url")
        if not nxt:
            break
        url, params = nxt, None
    return pd.Series([r[1] for r in rows], index=np.array([r[0] for r in rows], dtype="int64"))


def cm_daily(metric):
    """Eine Tages-Kennzahl aus der kostenlosen Coin-Metrics-Community-Schnittstelle (Bitcoin)."""
    rows, url, params = [], "https://community-api.coinmetrics.io/v4/timeseries/asset-metrics", \
        {"assets": "btc", "metrics": metric, "frequency": "1d", "page_size": 10000}
    for _ in range(3):
        d = http_get(url, params, tries=2, timeout=40)
        rows += [(int(pd.Timestamp(x["time"]).timestamp()) // 86400 * 86400, float(x[metric]))
                 for x in d.get("data", []) if x.get(metric) not in (None, "")]
        nxt = d.get("next_page_url")
        if not nxt:
            break
        url, params = nxt, None
        time.sleep(0.7)
    return pd.Series([r[1] for r in rows], index=np.array([r[0] for r in rows], dtype="int64"))


def realized_others(syms):
    """v68: Realized Price (= Realized Cap / Umlaufmenge) für weitere Coins aus der kostenlosen Coin-Metrics-Schnittstelle.
    Nicht jeder Coin ist dort frei verfügbar – was fehlt, wird im Browser durch einen Ersatz (2-Jahres-Durchschnitt) ersetzt."""
    out, info = {}, {}
    for sym in syms:
        a = sym.lower()
        try:
            rows, url, params = [], "https://community-api.coinmetrics.io/v4/timeseries/asset-metrics", \
                {"assets": a, "metrics": "CapRealUSD,SplyCur", "frequency": "1d", "page_size": 10000}
            for _ in range(3):
                d = http_get(url, params, tries=2, timeout=40)
                for x in d.get("data", []):
                    try:
                        cr, sp = float(x.get("CapRealUSD") or "nan"), float(x.get("SplyCur") or "nan")
                    except (TypeError, ValueError):
                        continue
                    if np.isfinite(cr) and np.isfinite(sp) and sp > 0 and cr > 0:
                        rows.append([int(pd.Timestamp(x["time"]).timestamp()) // 86400 * 86400, float(f"{cr / sp:.6g}")])
                nxt = d.get("next_page_url")
                if not nxt:
                    break
                url, params = nxt, None
                time.sleep(0.7)
            if len(rows) > 365:
                out[sym] = rows[::7] + ([rows[-1]] if (len(rows) - 1) % 7 else [])   # wöchentlich reicht für die Prüfung
                info[sym] = "ok"
            else:
                info[sym] = "keine Daten"
        except Exception as e:
            info[sym] = "nicht frei verfügbar" if "40" in str(e)[:200] else "Abruf fehlgeschlagen"
        time.sleep(0.7)
    return {"rp": out, "info": info}


def funding_daily():
    """Funding-Rate der Bitcoin-Futures bei Binance, als Tagesmittel (seit Ende 2019)."""
    rows, start = [], 1567296000000
    for _ in range(12):
        d = http_get("https://fapi.binance.com/fapi/v1/fundingRate",
                     {"symbol": "BTCUSDT", "startTime": start, "limit": 1000}, tries=2)
        if not d:
            break
        rows += [(int(x["fundingTime"]) // 1000, float(x["fundingRate"])) for x in d]
        if len(d) < 1000:
            break
        start = int(d[-1]["fundingTime"]) + 1
        time.sleep(0.3)
    s = pd.Series([r[1] for r in rows], index=np.array([r[0] for r in rows], dtype="int64"))
    return s.groupby((s.index // 86400) * 86400).mean()


def coinbase_daily(prod="BTC-USD"):
    """Tages-Schlusskurse von Coinbase Exchange (je Abruf höchstens 300 Kerzen, rückwärts bis 2015)."""
    out = {}
    end = int(time.time()) // 86400 * 86400
    iso = lambda x: datetime.fromtimestamp(x, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    while end > 1420070400:
        st = end - 299 * 86400
        d = http_get(f"https://api.exchange.coinbase.com/products/{prod}/candles",
                     {"granularity": 86400, "start": iso(st), "end": iso(end)})
        if not d:
            break
        for row in d:
            out[int(row[0]) // 86400 * 86400] = float(row[4])
        end = st - 86400
        time.sleep(0.35)
    return pd.Series(out).sort_index()


def bgeo_daily(endpoint):
    """Kostenlose On-Chain-Werte von BGeometrics (ohne Anmeldung, etwa die letzten 4 Jahre)."""
    d = http_get(f"https://bitcoin-data.com/v1/{endpoint}", tries=2, timeout=40)
    rows = {}
    for x in d if isinstance(d, list) else []:
        ts = x.get("unixTs")
        val = next((v for k, v in x.items() if k not in ("d", "unixTs") and v not in (None, "")), None)
        if ts is None or val is None:
            continue
        try:
            rows[int(float(ts)) // 86400 * 86400] = float(val)
        except (TypeError, ValueError):
            continue
    return pd.Series(rows, dtype=float).sort_index()


SRC_STATUS = {}      # Abruf-Ergebnis je Datenquelle (für den Bericht auf der Seite)


def funding_hl_daily():
    """Ersatz: Funding-Rate von Hyperliquid (stündlich, seit 2023), auf 8 Stunden hochgerechnet, als Tagesmittel."""
    rows, start = [], 1672531200000
    for _ in range(80):
        r = SESSION.post("https://api.hyperliquid.xyz/info", json={"type": "fundingHistory", "coin": "BTC", "startTime": start}, timeout=30)
        r.raise_for_status()
        d = r.json()
        if not d:
            break
        rows += [(int(x["time"]) // 1000, float(x["fundingRate"]) * 8) for x in d]
        if len(d) < 400:
            break
        start = int(d[-1]["time"]) + 1
        time.sleep(0.25)
    s = pd.Series([r[1] for r in rows], index=np.array([r[0] for r in rows], dtype="int64"))
    return s.groupby((s.index // 86400) * 86400).mean()


def hy_proxy_daily():
    """Ersatz für Hochzins-Spreads: Hochzins-Anleihen (HYG) gegen Staatsanleihen (IEF), auf Prozentpunkte umgerechnet."""
    hyg, ief = yahoo_daily("HYG"), yahoo_daily("IEF")
    r = (hyg / ief.reindex(hyg.index).ffill()).dropna()
    return -100 * np.log(r) / 4


def load_macro():
    m = {}
    try:
        d = http_get("https://api.alternative.me/fng/", {"limit": 0, "format": "json"})["data"]
        s = pd.Series({int(x["timestamp"]): float(x["value"]) for x in d}).sort_index()
        m["fng"] = (s, 3600)  # Wert gilt ab ~1 Std nach Tagesbeginn
        m["fng_label"] = d[0].get("value_classification", "")
        log(f"Fear & Greed: {len(s)} Tage")
        SRC_STATUS["fng"] = f"ok ({len(s)})"
    except Exception as e:
        log("Fear & Greed nicht abrufbar:", e)
        SRC_STATUS["fng"] = f"Fehler: {str(e)[:120]}"
    for key, sources in (("eurusd", [lambda: fred_daily("DEXUSEU"), lambda: yahoo_daily("EURUSD=X")]),
                         ("dxy", [lambda: yahoo_daily("DX-Y.NYB"), lambda: fred_daily("DTWEXBGS")]),
                         ("gold", [lambda: yahoo_daily("GC=F"),
                                   lambda: binance("https://data-api.binance.vision")("PAXG", "1d").set_index("t")["c"]])):
        for fn in sources:
            try:
                s = fn().sort_index()
                if len(s) > 100:
                    m[key] = (s, 22 * 3600)  # Tagesschluss USA
                    log(f"{key}: {len(s)} Tage")
                    SRC_STATUS[key] = f"ok ({len(s)})"
                    break
            except Exception as e:
                log(f"{key}-Quelle fehlgeschlagen: {e}")
                SRC_STATUS[key] = f"Fehler: {str(e)[:120]}"
    def tnx():
        s_ = yahoo_daily("^TNX")
        return s_ / 10 if s_.tail(60).median() > 20 else s_      # Yahoo liefert die Rendite teils ×10
    ALT = {"walcl": walcl_h41, "tga": tga_treasury, "rrp": rrp_nyfed, "m2": m2_fallback, "dgs10": tnx, "hy": hy_proxy_daily, "funding": funding_hl_daily, "sopr": lambda: bgeo_daily("sopr")}
    for key, fn, lag in (
            ("m2", lambda: fred_daily("M2SL"), 55 * 86400),        # Monatswert, erscheint ca. 4 Wochen nach Monatsende
            ("stable", stable_daily, 86400),
            ("hash", lambda: blockchain_chart("hash-rate"), 86400),
            ("mvrv", mvrv_daily, 86400),
            ("mcap", lambda: cm_daily("CapMrktCurUSD"), 86400),
            ("sopr", lambda: cm_daily("SOPR"), 86400),
            ("flowin", lambda: cm_daily("FlowInExNtv"), 86400),
            ("flowout", lambda: cm_daily("FlowOutExNtv"), 86400),
            ("minerrev", lambda: blockchain_chart("miners-revenue"), 86400),
            ("walcl", lambda: fred_daily("WALCL"), 2 * 86400),
            ("dgs10", lambda: fred_daily("DGS10"), 86400),
            ("cot", cot_weekly, 4 * 86400),
            ("funding", funding_daily, 86400),
            ("cbusd", coinbase_daily, 86400),
            ("tga", lambda: fred_daily("WTREGEN"), 2 * 86400),
            ("rrp", lambda: fred_daily("RRPONTSYD"), 86400),
            ("hy", lambda: fred_daily("BAMLH0A0HYM2"), 86400),
            ("eth", lambda: binance("https://data-api.binance.vision")("ETH", "1d").set_index("t")["c"], 86400),
            ("sthmvrv", lambda: bgeo_daily("sth-mvrv"), 86400),
            ("lthmvrv", lambda: bgeo_daily("lth-mvrv"), 86400)):
        err = None
        for k_, f_ in ((0, fn), (1, ALT.get(key))):
            if f_ is None:
                continue
            try:
                raw_ = f_()
                s = raw_.sort_index()
                s = s[~s.index.duplicated(keep="last")].dropna()
                s.attrs.update(getattr(raw_, "attrs", {}) or {})
                if len(s) > 30:
                    m[key] = (s, lag)
                    log(f"{key}: {len(s)} Werte" + (" (Ersatzquelle)" if k_ else ""))
                    SRC_STATUS[key] = f"ok ({len(s)})" + (" – Ersatzquelle" if k_ else "") + (f" · Hauptquelle: {err}" if err else "")
                    if k_ and key == "hy":
                        m["hy_proxy"] = True
                    if key == "m2" and s.attrs.get("src"):
                        SRC_STATUS[key] += f" ({s.attrs['src']})"
                    break
                err = f"nur {len(s)} Werte"
            except Exception as e:
                err = str(e)[:120]
                log(f"{key} nicht abrufbar{' (Ersatz)' if k_ else ''}: {e}")
        if key not in m:
            SRC_STATUS[key] = f"Fehler: {err}"
    try:
        g = http_get("https://api.coingecko.com/api/v3/global")["data"]
        m["global"] = {"mcap": g["total_market_cap"].get("usd"),
                       "mcap_ch": g.get("market_cap_change_percentage_24h_usd"),
                       "dom": g["market_cap_percentage"].get("btc")}
    except Exception as e:
        log("CoinGecko global nicht abrufbar:", e)
    return m


# ----------------------------------------------------------------- Indikatoren
def ema(s, n):
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def rma(s, n):
    return s.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def sma(s, n):
    return s.rolling(n).mean()


def lin(x, at100, at0):
    return (100 * (x - at0) / (at100 - at0)).clip(0, 100)


def tanh_score(x):
    return 50 + 50 * np.tanh(x)


def rolling_mad(x, n):
    a = np.asarray(x, dtype=float)
    out = np.full(len(a), np.nan)
    if len(a) >= n:
        w = np.lib.stride_tricks.sliding_window_view(a, n)
        out[n - 1:] = np.mean(np.abs(w - w.mean(axis=1, keepdims=True)), axis=1)
    return pd.Series(out)


def close_times(t):
    t = np.asarray(t, dtype="int64")
    step = int(np.median(np.diff(t))) if len(t) > 1 else 86400
    return np.r_[t[1:], t[-1] + step]


def align(ct, src_t, src_v):
    """Für jede Kerze (Schlusszeit ct) den letzten bis dahin bekannten Wert."""
    idx = np.searchsorted(src_t, ct, side="right") - 1
    out = np.where(idx >= 0, np.asarray(src_v, dtype=float)[np.clip(idx, 0, None)], np.nan)
    return out




def macro_scores(m, btc_daily):
    """Tägliche Markt-Indikatoren: {name: (verfügbar_ab, score, rohwert, erklärung, format, anzeige)}."""
    out = {}
    if "fng" in m:
        s, lag = m["fng"]
        # v61: Index direkt übernehmen – angezeigt wird genau der Index (niedrig = Angst = Kauf), intern 100 − Index
        out["Fear & Greed"] = (s.index.values + lag, (100 - s.clip(0, 100)).values, s.values,
                               lambda v: ("extreme Angst" if v < 25 else "Angst" if v < 45 else "neutral" if v <= 55
                                          else "Gier" if v <= 75 else "extreme Gier"), lambda v: f"{v:.0f}", s.values)
    if "dxy" in m:
        s, lag = m["dxy"]
        z = (s / ema(s, 50) - 1) / 0.015
        out["Dollar-Index (DXY)"] = (s.index.values + lag, (50 - 50 * np.tanh(z / 1.5)).values, z.values,
                                     lambda v: "Dollar stark (Gegenwind)" if v > 0.5 else "Dollar schwach (Rückenwind)"
                                     if v < -0.5 else "neutral", lambda v: f"{v:+.1f}", s.values)
    if "m2" in m:
        s, lag = m["m2"]
        isy = bool(s.attrs.get("yoy"))       # Ersatzquelle eco3min liefert direkt das Jahreswachstum
        yoy = s.copy() if isy else s / s.shift(12) - 1
        out["US-Geldmenge M2"] = (s.index.values + lag, lin(yoy, 0.10, -0.02).values, yoy.values,
                                  lambda v: "wächst stark (Rückenwind)" if v > 0.07 else "schrumpft (Gegenwind)" if v < 0
                                  else "wächst langsam", lambda v: f"{v * 100:+.1f} % J/J", (yoy.values * 100) if isy else s.values / 1000)
    if "stable" in m:
        s, lag = m["stable"]
        g = s / s.shift(30) - 1
        out["Stablecoin-Menge"] = (s.index.values + lag, lin(g, 0.06, -0.04).values, g.values,
                                   lambda v: "wächst – Kaufkraft wartet" if v > 0.02 else "schrumpft – Geld fließt ab" if v < -0.01
                                   else "stabil", lambda v: f"{v * 100:+.1f} % / 30 T", s.values / 1e9)
    if "hash" in m:
        s, lag = m["hash"]
        m30, m60 = s.rolling(30).mean(), s.rolling(60).mean()
        cap = (m30 < m60).values
        sc = np.full(len(s), 50.0)
        last_rec = -10 ** 9
        for i in range(1, len(s)):
            if np.isnan(m60.values[i]):
                sc[i] = np.nan
                continue
            if cap[i - 1] and not cap[i]:
                last_rec = i                      # Erholung: 30er kreuzt den 60er wieder nach oben
            if cap[i]:
                sc[i] = 65.0                      # Miner-Kapitulation läuft
            elif i - last_rec <= 120:
                sc[i] = 50 + 40 * np.exp(-(i - last_rec) / 45)
        rel = (m30 / m60 - 1).values
        out["Hash Ribbons"] = (s.index.values + lag, sc, rel,
                               lambda v: "Miner-Kapitulation" if v < 0 else "Hashrate wächst", lambda v: f"{v * 100:+.1f} %",
                               s.values / 1e6)
    if "mvrv" in m:
        s, lag = m["mvrv"]
        if "mcap" in m:      # MVRV-Z-Score: (Marktwert − realisierter Wert) / Standardabweichung des Marktwerts (bis dahin)
            mc = m["mcap"][0].reindex(s.index).ffill()
            rc = mc / s
            z = (mc - rc) / mc.expanding(min_periods=365).std()
            sc = lin(z, -0.3, 7.0)
        else:                # Ersatz, falls der Marktwert fehlt: MVRV-Verhältnis auf dieselbe Skala gebracht
            z = (s - 1) * 2.8
            sc = lin(s, 1.0, 3.5)
        out["MVRV Z-Score"] = (s.index.values + lag, sc.values, z.values,
                               lambda v: "Anleger im Verlust – historisch günstig" if v < 0 else "Zyklus-Euphorie" if v > 5
                               else "normal", lambda v: f"{v:.2f}", z.values)
    if "sopr" in m:
        s, lag = m["sopr"]
        s7 = s.rolling(7, min_periods=4).mean()
        out["SOPR"] = (s.index.values + lag, lin(s7, 0.97, 1.04).values, s7.values,
                       lambda v: "Verkäufe mit Verlust – Kapitulation" if v < 1 else "hohe Gewinnmitnahmen" if v > 1.03
                       else "leichte Gewinne", lambda v: f"{v:.3f}", s7.values)
    if "flowin" in m and "flowout" in m:
        fi, lag = m["flowin"]
        fo = m["flowout"][0].reindex(fi.index)
        net = (fi - fo).rolling(30, min_periods=20).sum()
        z = (net - net.rolling(365, min_periods=120).mean()) / net.rolling(365, min_periods=120).std()
        out["Börsen-Nettozufluss"] = (fi.index.values + lag, (50 - 50 * np.tanh(z / 1.5)).values, z.values,
                                      lambda v: "viel BTC auf Börsen (Verkaufsdruck)" if v > 0.75 else
                                      "Abflüsse – Anleger lagern ein" if v < -0.75 else "normal",
                                      lambda v: f"{v:+.1f} σ", net.values)
    if "minerrev" in m:
        s, lag = m["minerrev"]
        pm = s / s.rolling(365, min_periods=300).mean()
        out["Puell-Multiple"] = (s.index.values + lag, lin(np.log(pm), np.log(0.5), np.log(3.5)).values, pm.values,
                                 lambda v: "Miner unter Druck – historisch günstig" if v < 0.6 else "Miner verdienen extrem"
                                 if v > 3 else "normal", lambda v: f"{v:.2f}", pm.values)
    if "cot" in m:
        s, lag = m["cot"]
        z = (s - s.rolling(52, min_periods=20).mean()) / s.rolling(52, min_periods=20).std()
        out["COT: Vermögensverwalter"] = (s.index.values + lag, (50 + 50 * np.tanh(z / 1.5)).values, z.values,
                                          lambda v: "Profis bauen Longs auf" if v > 0.75 else "Profis reduzieren" if v < -0.75
                                          else "normal", lambda v: f"{v:+.1f} σ", s.values * 100)
    if "walcl" in m and "tga" in m and "rrp" in m:
        w, lag = m["walcl"]
        day = np.arange(int(min(w.index.min(), m["rrp"][0].index.min())) // 86400 * 86400, int(time.time()), 86400)
        W_ = w.reindex(np.union1d(w.index, day)).ffill().reindex(day)
        T_ = m["tga"][0].reindex(np.union1d(m["tga"][0].index, day)).ffill().reindex(day)
        R_ = m["rrp"][0].reindex(np.union1d(m["rrp"][0].index, day)).ffill().reindex(day).fillna(0)
        net = (W_ - T_ - R_ * 1000).where(W_.notna() & T_.notna())          # alles in Mio. USD (RRP in Mrd.)
        g = net / net.shift(91) - 1
        out["Netto-Liquidität"] = (day + 2 * 86400, lin(g, 0.05, -0.04).values, g.values,
                                   lambda v: "wächst (mehr Geld im System)" if v > 0.01 else "schrumpft (weniger Geld im System)"
                                   if v < -0.01 else "stabil", lambda v: f"{v * 100:+.1f} % / 13 W", (net / 1e6).values)
    if "hy" in m:
        s, lag = m["hy"]
        dlt = s - s.shift(60)
        out["Hochzins-Spreads"] = (s.index.values + lag, (50 - 50 * np.tanh(dlt / 0.8)).values, dlt.values,
                                   lambda v: "Risikoaufschläge steigen (Gegenwind)" if v > 0.4 else "Aufschläge sinken (Rückenwind)"
                                   if v < -0.4 else "stabil", lambda v: f"{v:+.2f} %-Pkt / 3 M", s.values)
    if "mcap" in m and "stable" in m:
        mc, lag = m["mcap"]
        st_ = m["stable"][0].reindex(np.union1d(m["stable"][0].index, mc.index)).ffill().reindex(mc.index)
        lr = np.log(mc / st_)
        z = (lr - lr.rolling(200, min_periods=90).mean()) / lr.rolling(200, min_periods=90).std()
        out["Stablecoin-Kaufkraft (SSR)"] = (mc.index.values + lag, (50 - 50 * np.tanh(z / 1.5)).values, z.values,
                                             lambda v: "viel Kaufkraft in Stablecoins" if v < -0.75 else "wenig Kaufkraft übrig"
                                             if v > 0.75 else "normal", lambda v: f"{v:+.1f} σ", (mc / st_).values)
    if "eth" in m and btc_daily is not None and len(btc_daily) > 400:
        e, lag = m["eth"]
        bt = pd.Series(btc_daily["c"].values, index=(btc_daily["t"].values // 86400) * 86400)
        bt = bt[~bt.index.duplicated(keep="last")]
        er = e.copy(); er.index = (er.index.values // 86400) * 86400
        ratio = er[~er.index.duplicated(keep="last")].reindex(bt.index) / bt
        lr = np.log(ratio)
        ch = lr - lr.shift(30)
        z = (ch - ch.rolling(365, min_periods=120).mean()) / ch.rolling(365, min_periods=120).std()
        out["ETH/BTC"] = (bt.index.values + 86400, (50 + 50 * np.tanh(z / 1.5)).values, z.values,
                          lambda v: "Risikoappetit steigt" if v > 0.75 else "Flucht in Bitcoin" if v < -0.75 else "normal",
                          lambda v: f"{v:+.1f} σ", ratio.values)
    ovb2 = {}
    if "sthmvrv" in m:
        s, lag = m["sthmvrv"]
        out["STH-MVRV"] = (s.index.values + lag, lin(s, 0.85, 1.35).values, s.values,
                           lambda v: "Kurzzeithalter im Verlust (günstig)" if v < 1 else "überhitzt" if v > 1.3 else "leicht im Gewinn",
                           lambda v: f"{v:.2f}", s.values)
        if btc_daily is not None:
            bt = pd.Series(btc_daily["c"].values, index=(btc_daily["t"].values // 86400) * 86400)
            bt = bt[~bt.index.duplicated(keep="last")].reindex(s.index)
            ovb2["STH-MVRV"] = (s.index.values + lag, {"Einstand Kurzzeithalter": (bt / s).values})
    if "lthmvrv" in m:
        s, lag = m["lthmvrv"]
        out["LTH-MVRV"] = (s.index.values + lag, lin(np.log(s.clip(lower=0.1)), np.log(1.3), np.log(6)).values, s.values,
                           lambda v: "Langzeithalter kaum im Gewinn (günstig)" if v < 1.6 else "Zyklus-Spitze nahe" if v > 5
                           else "normal", lambda v: f"{v:.2f}", s.values)
    # v60: Realized Price (Einstandspreis aller Bitcoin = Kurs / MVRV) als Linie und als starkes Kaufsignal darunter
    if "mvrv" in m and btc_daily is not None:
        try:
            s, lag = m["mvrv"]
            bt = pd.Series(btc_daily["c"].values, index=(btc_daily["t"].values // 86400) * 86400)
            bt = bt[~bt.index.duplicated(keep="last")].reindex(s.index)
            rp = bt / s
            r = s.values
            sc = np.where(r < 0.7, 100.0, np.where(r < 1, 85 + 15 * (1 - r) / 0.3, np.clip(85 - (r - 1) / 0.5 * 35, 50, 85)))
            out["Realized Price"] = (s.index.values + lag, sc, r,
                                     lambda v: "unter Realized −30 % (historische Böden)" if v < 0.7 else "unter dem Realized Price (Markt im Verlust)"
                                     if v < 1 else "knapp darüber" if v < 1.5 else "deutlich darüber", lambda v: f"{v:.2f}× RP", r)
            ovb2["Realized Price"] = (s.index.values + lag, {"Realized Price": rp.values, "Realized Price −30 %": (0.7 * rp).values})
            # Auswertung: wann fiel der Kurs (nach mind. 90 Tagen darüber) unter die Linie bzw. unter −30 %, und was kam danach?
            ev, above = [], 0
            vals, px, ts = r, bt.values, s.index.values
            for lvl, name in ((1.0, "unter Realized Price"), (0.7, "unter Realized −30 %")):
                above = 0
                for i in range(len(vals)):
                    if not np.isfinite(vals[i]) or not np.isfinite(px[i]):
                        continue
                    if vals[i] >= lvl:
                        above += 1
                        continue
                    if above >= 90:
                        fut = px[i:i + 366]
                        ev.append([int(ts[i]), name, float(px[i]), float(px[i + 90] / px[i] - 1) if i + 90 < len(px) and np.isfinite(px[i + 90]) else None,
                                   float(px[i + 365] / px[i] - 1) if i + 365 < len(px) and np.isfinite(px[i + 365]) else None,
                                   float(np.nanmin(fut) / px[i] - 1) if len(fut) else None])
                    above = 0
            RP_STATS[:] = sorted(ev)
            # v62: obere Linie – Realized Price × erwartetes Top-Vielfaches. Das Vielfache an früheren Zyklushochs schrumpft
            # (2013 ~6×, 2017 ~5×, 2021 ~4×, 2025 ~3×); fortgeschrieben mit dem mittleren Schrumpf der letzten Zyklen,
            # Untergrenze 2×. Zu jedem Zeitpunkt nur Hochs, die damals schon feststanden (90 Tage nach dem Hoch).
            tsd = lambda d: int(datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
            pk = []
            for d_, k_, p_ in BTC_CYCLE:
                if k_ != "H":
                    continue
                t0 = tsd(d_); w = (ts >= t0 - 60 * 86400) & (ts <= t0 + 60 * 86400) & np.isfinite(vals)
                if w.sum():
                    pk.append((t0, t0 + 90 * 86400, float(np.nanmax(vals[w]))))
            mult = np.full(len(ts), np.nan)
            for i in range(len(ts)):
                kn = [p for p in pk if p[1] <= ts[i]]
                if len(kn) >= 2:
                    rt = [b[2] / a[2] for a, b in zip(kn, kn[1:])][-2:]
                    mult[i] = max(2.0, kn[-1][2] * float(np.exp(np.mean(np.log(rt)))))
            ovb2["Realized Price"][1]["RP-Topzone Band unten"] = (0.85 * mult * rp.values)
            ovb2["Realized Price"][1]["RP-Topzone Band oben"] = (1.15 * mult * rp.values)
            RP_TOP[:] = []
            for t0, kf, actual in pk:
                j = int(np.searchsorted(ts, t0))
                if j < len(ts) and np.isfinite(mult[j]):
                    RP_TOP.append([t0, round(float(mult[j]), 2), round(actual, 2), float(px[j]) if np.isfinite(px[j]) else None])
            if np.isfinite(mult[-1]):
                RP_TOP.append([int(ts[-1]), round(float(mult[-1]), 2), None, None])
        except Exception as e:
            log(f"Realized Price: {e}")
    if ovb2:
        out["_ovbtc"] = ovb2
    if "walcl" in m and "Netto-Liquidität" not in out:
        s, lag = m["walcl"]
        g = s / s.shift(13) - 1
        out["Fed-Bilanz"] = (s.index.values + lag, lin(g, 0.04, -0.03).values, g.values,
                             lambda v: "wächst (mehr Liquidität)" if v > 0.01 else "schrumpft (weniger Liquidität)" if v < -0.01
                             else "stabil", lambda v: f"{v * 100:+.1f} % / 13 W", s.values / 1e6)
    if "dgs10" in m:
        s, lag = m["dgs10"]
        dlt = s - s.shift(60)
        out["US-Zinsen 10J"] = (s.index.values + lag, (50 - 50 * np.tanh(dlt / 0.5)).values, dlt.values,
                                lambda v: "Zinsen steigen (Gegenwind)" if v > 0.25 else "Zinsen fallen (Rückenwind)" if v < -0.25
                                else "stabil", lambda v: f"{v:+.2f} %-Pkt / 60 T", s.values)
    if "funding" in m:
        s, lag = m["funding"]
        f7 = s.rolling(7, min_periods=3).mean()
        out["Funding-Rate"] = (s.index.values + lag, lin(f7, -0.0001, 0.0005).values, f7.values,
                               lambda v: "viele mit Hebel long (Verkauf)" if v > 0.0003 else "viele short (Kauf)" if v < 0
                               else "normal", lambda v: f"{v * 100:.3f} %/8 h", s.values * 100)
    if "cbusd" in m and btc_daily is not None and len(btc_daily) > 200:
        cb, lag = m["cbusd"]
        bt = pd.Series(btc_daily["c"].values, index=(btc_daily["t"].values // 86400) * 86400)
        bt = bt[~bt.index.duplicated(keep="last")]
        cbr = cb.reindex(bt.index)
        prem = (cbr / bt - 1).where(cbr.notna())
        p7 = prem.rolling(7, min_periods=4).mean()
        z = (p7 - p7.rolling(90, min_periods=30).mean()) / p7.rolling(90, min_periods=30).std()
        out["Coinbase-Prämie"] = (bt.index.values + lag, (50 + 50 * np.tanh(z / 1.5)).values, z.values,
                                  lambda v: "US-Anleger kaufen kräftig" if v > 0.75 else "US-Anleger verkaufen" if v < -0.75
                                  else "normal", lambda v: f"{v:+.1f} σ", (p7 * 100).values)
    if "gold" in m and btc_daily is not None and len(btc_daily) > 400:
        g, lag = m["gold"]
        bt = pd.Series(btc_daily["c"].values, index=(btc_daily["t"].values // 86400) * 86400)
        gd = g.reindex(bt.index, method="ffill")
        ratio = bt / gd
        lr = np.log(ratio)
        z = (lr - lr.rolling(365, min_periods=200).mean()) / lr.rolling(365, min_periods=200).std()
        out["Bitcoin/Gold"] = (bt.index.values + 86400, (50 - 50 * np.tanh(z / 1.5)).values, z.values,
                               lambda v: "BTC günstig ggü. Gold" if v < -0.75 else "BTC teuer ggü. Gold" if v > 0.75
                               else "normal", lambda v: f"{v:+.1f} σ", ratio.values)
    return out


HALVING_TS = [int(datetime.strptime(x, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()) for x in HALVINGS]


def btc_long_scores(btc_daily, mvrv=None):
    """Langfristige Bitcoin-Bewertungen (Gruppe „Zyklus“) – je Tag nur mit Daten bis zu diesem Tag."""
    out = {}
    if btc_daily is None or len(btc_daily) < 400:
        return out
    t = btc_daily["t"].values
    c = pd.Series(btc_daily["c"].values, dtype=float)
    avail = t + 86400
    s1400 = c.rolling(1400, min_periods=1400).mean()
    r200w = c / s1400
    out["BTC 200-Wochen-Ø"] = (avail, lin(np.log2(r200w), 0.0, 2.0).values, r200w.values,
                              lambda v: "nahe/unter 200W-Ø – historisch günstig" if v < 1.3 else "weit darüber – historisch teuer"
                              if v > 3 else "dazwischen", lambda v: f"{v:.2f}×", r200w.values)
    mm = c / c.rolling(200, min_periods=200).mean()
    out["BTC Mayer-Multiple"] = (avail, lin(mm, 0.8, 2.4).values, mm.values,
                                 lambda v: "günstig" if v < 0.9 else "überhitzt" if v > 2.2 else "normal",
                                 lambda v: f"{v:.2f}", mm.values)
    pi = c.rolling(111, min_periods=111).mean() / (2 * c.rolling(350, min_periods=350).mean())
    out["BTC Pi-Cycle"] = (avail, lin(pi, 0.45, 1.0).values, pi.values,
                           lambda v: "nahe Pi-Cycle-Top" if v > 0.9 else "weit weg vom Top" if v < 0.6 else "neutral",
                           lambda v: f"{v:.2f}", pi.values)
    pb = ema(c, 150) / (0.745 * c.rolling(471, min_periods=471).mean())
    out["BTC Pi-Cycle-Boden"] = (avail, (50 + 50 * ((1.2 - pb) / 0.2).clip(0, 1)).where(pb.notna()).values, pb.values,
                                 lambda v: "unter der Boden-Linie – historisch Tief" if v < 1 else "nahe Boden-Linie" if v < 1.1
                                 else "weit darüber (neutral)", lambda v: f"{v:.2f}", pb.values)
    cs, fits = cycle_scores(t, c.values, [x for x in CYCLES if x[0] == "Zyklus 4 Jahre"])
    out.update(cs)
    out["_fits"] = fits
    s200, s111, s350, s471 = (c.rolling(k, min_periods=k).mean() for k in (200, 111, 350, 471))
    ovb = {"BTC 200-Wochen-Ø": (avail, {"200-Wochen-Ø": s1400.values}),
           "BTC Mayer-Multiple": (avail, {"SMA 200 Tage": s200.values, "2,4 × SMA 200": (2.4 * s200).values,
                                          "0,8 × SMA 200": (0.8 * s200).values}),
           "BTC Pi-Cycle": (avail, {"SMA 111": s111.values, "2 × SMA 350": (2 * s350).values}),
           "BTC Pi-Cycle-Boden": (avail, {"EMA 150": ema(c, 150).values, "0,745 × SMA 471": (0.745 * s471).values})}
    if mvrv is not None and len(mvrv):
        mv = mvrv.reindex(t).ffill(limit=5)
        ovb["MVRV Z-Score"] = (avail, {"Realisierter Preis": (c.values / mv.values)})
    out["_ov"] = ovb
    days = np.full(len(t), np.nan)
    for h in HALVING_TS:
        days = np.where(t >= h, (t - h) / 86400, days)
    ph = days / 1460
    f = -np.exp(-((ph - 0.33) / 0.09) ** 2) + np.exp(-((ph - 0.62) / 0.10) ** 2)
    out["Halving-Phase"] = (avail, 50 + 50 * f, days,
                            lambda v: f"{v / 365:.1f} J nach Halving – " + ("typische Hoch-Phase" if 350 < v < 620 else
                                                                           "typische Tief-Phase" if 760 < v < 1030 else "Übergang"),
                            lambda v: f"{v:.0f} T", days)
    return out


CYCLES = [("Zyklus 4 Jahre", 1430), ("Zyklus 1 Jahr", 365), ("Zyklus 60 Tage", 62), ("Zyklus 20 Tage", 20)]


def fixed_cycle(t, c, P):
    """Zyklus mit fester Wellenlänge P (Tage): alle P/20 Tage wird die Phase aus den letzten 3 Wellen (nur Vergangenheit)
    neu bestimmt und fortgeschrieben. Wert −1 = Wellen-Tief … +1 = Wellen-Hoch. Gibt (Werte, letzte Anpassung) zurück."""
    y = np.log(np.asarray(c, dtype=float))
    n = len(y)
    out = np.full(n, np.nan)
    fit = None
    i0 = int(1.5 * P)
    if n <= i0 + 1:
        return out, fit
    K = max(1, P // 20)
    W = int(3 * P)
    jj = np.arange(n)
    ang = 2 * np.pi * jj / P
    for i in range(i0, n, K):
        lo = max(0, i - W + 1)
        seg, tt = y[lo:i + 1], jj[lo:i + 1]
        A = np.vstack([np.sin(ang[lo:i + 1]), np.cos(ang[lo:i + 1]), tt - tt[0], np.ones(len(tt))]).T
        ok = np.isfinite(seg)
        if ok.sum() < P:
            continue
        coef = np.linalg.lstsq(A[ok], seg[ok], rcond=None)[0]
        a, b = coef[0], coef[1]
        amp = float(np.hypot(a, b))
        if amp <= 0:
            continue
        e = min(n, i + K)
        out[i:e] = (a * np.sin(ang[i:e]) + b * np.cos(ang[i:e])) / amp
        fit = {"P": float(P), "a": float(a / amp), "b": float(b / amp), "t0": int(t[0]), "amp": round(amp, 4)}
    return out, fit


def cycle_scores(t, c, cycles, avail_shift=86400):
    out, fits = {}, []
    for name, P in cycles:
        v, fit = fixed_cycle(t, c, P)
        if fit is None:
            continue
        fit["n"] = name
        fits.append(fit)
        out[name] = (t + avail_shift, 50 - 50 * v, v,
                     lambda x: "Welle nahe Tief" if x < -0.7 else "Welle nahe Hoch" if x > 0.7 else
                     "Welle unten" if x < 0 else "Welle oben", lambda x: f"{x:+.2f}", v)
    return out, fits


def coin_long_scores(daily):
    """Langfristige Bewertung des Coins selbst aus seinen Tageskerzen (nur Daten bis zum jeweiligen Tag)."""
    out = {}
    if daily is None or len(daily) < 200:
        return out
    t = daily["t"].values
    c = pd.Series(daily["c"].values, dtype=float)
    h = pd.Series(daily["h"].values, dtype=float)
    avail = t + 86400
    dd = c / h.cummax() - 1
    out["Abstand zum Allzeithoch"] = (avail, lin(dd, -0.85, -0.05).values, dd.values,
                                      lambda v: "nahe Allzeithoch" if v > -0.1 else "tief darunter – langfristig günstig"
                                      if v < -0.7 else "deutlich darunter", lambda v: f"{v * 100:.0f} %", dd.values * 100)
    # Expandierender logarithmischer Trendkanal: log(Kurs) gegen log(Tage), jeweils nur bisherige Daten
    y = np.log(c.values)
    x = np.log(np.arange(len(y)) + 30.0)
    n = np.arange(1, len(y) + 1)
    sx, sy, sxx, sxy, syy = np.cumsum(x), np.cumsum(y), np.cumsum(x * x), np.cumsum(x * y), np.cumsum(y * y)
    with np.errstate(invalid="ignore", divide="ignore"):
        Sxx, Sxy, Syy = sxx - sx * sx / n, sxy - sx * sy / n, syy - sy * sy / n
        b = Sxy / Sxx
        a = sy / n - b * sx / n
        sd = np.sqrt(np.maximum(Syy - b * Sxy, 0) / np.maximum(n - 2, 1))
        z = (y - a - b * x) / sd
    z[n < 365] = np.nan
    zs = pd.Series(z)
    with np.errstate(invalid="ignore", over="ignore"):
        mid = a + b * x
        ok = n >= 365
        ovl = {"Trend": np.where(ok, np.exp(mid), np.nan), "+1,5 σ": np.where(ok, np.exp(mid + 1.5 * sd), np.nan),
               "−1,5 σ": np.where(ok, np.exp(mid - 1.5 * sd), np.nan)}
    out.setdefault("_ov", {})["Log-Trendkanal"] = (avail, ovl)
    out["Log-Trendkanal"] = (avail, lin(zs, -1.5, 1.5).values, z,
                             lambda v: "unten im Kanal – günstig" if v < -1 else "oben im Kanal – teuer" if v > 1 else "Mitte",
                             lambda v: f"{v:+.1f} σ", z)
    # Wochen-RSI: aus Tageskerzen gebildete Wochen, Wert gilt erst nach Wochenschluss
    wk = regroup(daily, "w")
    if len(wk) >= 30:
        wc = pd.Series(wk["c"].values, dtype=float)
        dl = wc.diff()
        rs = rma(dl.clip(lower=0), 14) / rma((-dl).clip(lower=0), 14).replace(0, np.nan)
        wr = (100 - 100 / (1 + rs)).fillna(100).where(rma(dl.abs(), 14).notna())
        hh = wc.rolling(26).max()
        prev_hi = wr.shift(1).rolling(25).max()
        bear = ((wc >= hh) & (wr < prev_hi - 3) & (wr > 65)).astype(float) * 12
        sc = (lin(wr, 30, 85) - bear).clip(0, 100)
        out["Wochen-RSI"] = (wk["t"].values + 7 * 86400, sc.values, wr.values,
                             lambda v: "überverkauft (Bärenmarkt-Ende?)" if v < 35 else "überhitzt" if v > 80 else "normal",
                             lambda v: f"{v:.0f}", wr.values)
    cs, fits = cycle_scores(t, c.values, [x for x in CYCLES if x[0] != "Zyklus 4 Jahre"])
    out.update(cs)
    out["_fits"] = fits
    return out


PAT_NAMES = {"DB": "Doppelboden", "DT": "Doppeltop", "SKS": "Schulter-Kopf-Schulter", "iSKS": "Umgekehrte SKS",
             "AD": "Aufsteigendes Dreieck", "ABD": "Absteigendes Dreieck", "SD": "Symmetrisches Dreieck",
             "BF": "Bullen-Flagge", "BeF": "Bären-Flagge", "CH": "Tasse mit Henkel", "SK": "Steigender Keil (Ending Diagonal)",
             "FK": "Fallender Keil (Ending Diagonal)", "BW": "Bullen-Wimpel", "BeW": "Bären-Wimpel",
             "TB": "Dreifachboden", "TT": "Dreifachtop", "RE": "Rechteck (Range)", "iCH": "Inverse Tasse mit Henkel",
             "RB": "Rounding Bottom", "RT": "Rounding Top", "KAU": "Aufwärtskanal", "KAD": "Abwärtskanal", "MEG": "Megaphon (Broadening)",
             "VB": "V-Bottom", "VT": "V-Top", "DCB": "Dead Cat Bounce"}
PAT_STATS = {}   # (Kürzel, Zeitrahmen) -> [Anzahl, Treffer, Summe Rendite]


# ---------------- Kerzenmuster (v51): klassische Kerzenformationen aus 1–5 Kerzen, ein gemeinsamer Indikator.
# Jedes Muster: Code -> (Name, erwartete Richtung +1 Kauf / -1 Verkauf / 0 neutral, Anzahl Kerzen).
CDL_NAMES = {
    "HAM": ("Hammer", 1), "HMAN": ("Hanging Man", -1), "IHAM": ("Inverted Hammer", 1), "SHOT": ("Shooting Star", -1),
    "DOJI": ("Doji", 0), "DRAG": ("Dragonfly Doji", 1), "GRAV": ("Gravestone Doji", -1), "SPIN": ("Spinning Top", 0),
    "MAR+": ("Bullish Marubozu", 1), "MAR-": ("Bearish Marubozu", -1), "BLT+": ("Belt Hold bullisch", 1), "BLT-": ("Belt Hold bärisch", -1),
    "LWU": ("Langer Docht unten", 1), "LWO": ("Langer Docht oben", -1),
    "ENG+": ("Bullish Engulfing", 1), "ENG-": ("Bearish Engulfing", -1), "HAR+": ("Bullish Harami", 1), "HAR-": ("Bearish Harami", -1),
    "IBAR": ("Inside Bar", 0), "PIER": ("Piercing Line", 1), "DCC": ("Dark Cloud Cover", -1),
    "TWB": ("Tweezer Bottom", 1), "TWT": ("Tweezer Top", -1), "KCK+": ("Kicker bullisch", 1), "KCK-": ("Kicker bärisch", -1),
    "CNT+": ("Counterattack bullisch", 1), "CNT-": ("Counterattack bärisch", -1), "HPIG": ("Homing Pigeon", 1),
    "MLOW": ("Matching Low", 1), "MHIG": ("Matching High", -1), "ONNK": ("On-Neck", -1), "INNK": ("In-Neck", -1), "THRU": ("Thrusting", -1),
    "SEP+": ("Separating Lines bullisch", 1), "SEP-": ("Separating Lines bärisch", -1), "RWIN": ("Rising Window (Lücke oben)", 1), "FWIN": ("Falling Window (Lücke unten)", -1),
    "DST+": ("Doji Star bullisch", 1), "DST-": ("Doji Star bärisch", -1),
    "MST": ("Morning Star", 1), "EST": ("Evening Star", -1), "MDS": ("Morning Doji Star", 1), "EDS": ("Evening Doji Star", -1),
    "ABB+": ("Abandoned Baby bullisch", 1), "ABB-": ("Abandoned Baby bärisch", -1),
    "3WS": ("Three White Soldiers", 1), "3BC": ("Three Black Crows", -1), "3IU": ("Three Inside Up", 1), "3ID": ("Three Inside Down", -1),
    "3OU": ("Three Outside Up", 1), "3OD": ("Three Outside Down", -1), "TRS+": ("Tri Star bullisch", 1), "TRS-": ("Tri Star bärisch", -1),
    "2CRW": ("Two Crows", -1), "UG2C": ("Upside Gap Two Crows", -1), "STCK": ("Stick Sandwich", 1),
    "TSG+": ("Upside Tasuki Gap", 1), "TSG-": ("Downside Tasuki Gap", -1), "SBS": ("Side-by-Side White Lines", 1),
    "R3M": ("Rising Three Methods", 1), "F3M": ("Falling Three Methods", -1), "MATH": ("Mat Hold", 1),
    "3LS+": ("Three-Line Strike bullisch", 1), "3LS-": ("Three-Line Strike bärisch", -1),
    # v52
    "HRC+": ("Harami Cross bullisch", 1), "HRC-": ("Harami Cross bärisch", -1), "BRK+": ("Breakaway bullisch", 1), "BRK-": ("Breakaway bärisch", -1),
    "CBS": ("Concealing Baby Swallow", 1), "LDB": ("Ladder Bottom", 1), "U3R": ("Unique 3 River Bottom", 1),
    "UG3M": ("Upside Gap 3 Methods", 1), "DG3M": ("Downside Gap 3 Methods", -1), "3SS": ("Three Stars in the South", 1),
    "ADVB": ("Advance Block", -1), "I3C": ("Identical Three Crows", -1), "DLB": ("Deliberation", -1), "SBS-": ("Side-by-Side White Lines bärisch", -1),
}


# ---------------- v54: Langzeit-Auswertung der Muster über alle Coins und Zeitrahmen (ohne 1 Std), längste verfügbare Historie.
# Läuft stückweise in jedem stündlichen Lauf (höchstens LONG_BUDGET Sekunden), jeder Coin wird etwa wöchentlich neu gerechnet.
# Ergebnis: Fälle/Treffer je Muster, Zeitrahmen, Jahr, Ausprägung (und bei Chartmustern Berührungen) – das Jahr erlaubt eine
# Gewichtung ohne Blick in die Zukunft: an einer Kerze im Jahr Y zählen nur Fälle aus den Jahren davor.
POOL_V = 1
LONG_TFS = ("4h", "1d", "5d", "1w", "2w", "1M")
LONG_BUDGET = 420          # Sekunden je Lauf
LONG_REFRESH = 7 * 86400   # jeder Coin etwa einmal pro Woche
POOL_MIN_COINS = 10        # ab so vielen ausgewerteten Coins gilt die gemeinsame Auswertung
GATE_N, GATE_EDGE = 20, 0.10
POOL = {"keys": {}, "coins": 0, "cache": {}, "years": [None, None]}
CH_H, CDL_H = 20, 5


def pool_ready():
    return POOL["coins"] >= POOL_MIN_COINS


def year_of(t):
    return pd.to_datetime(np.asarray(t, dtype="int64"), unit="s").year.values


def gate_w(n, edge):
    """Grundgewicht: mindestens GATE_N Fälle und ≥ GATE_EDGE über Zufall, sonst 0; bei 20 Punkten über Zufall volles Gewicht."""
    return 0.0 if n < GATE_N or edge < GATE_EDGE else min(1.0, edge / 0.2)


def qbucket_c(x):            # Kerzen: Spanne in ATR
    return "-" if not np.isfinite(x) else "0" if x < 1 else "1" if x < 2 else "2"


def qbucket_p(x):            # Chartmuster: Höhe in ATR
    return "-" if not np.isfinite(x) else "0" if x < 3 else "1" if x < 6 else "2"


def tbucket(k):
    return "-" if k is None else "2" if k <= 2 else "3" if k == 3 else "4" if k == 4 else "5"


def touch_count(h, l, atr, lines, k0, i):
    """Wie oft berührte der Kurs die Musterlinien (je Berührungs-Phase einmal, Toleranz 0,3 ATR)?"""
    if not lines:
        return None
    up = max(lines, key=lambda L: L[1] + L[3])
    lo = min(lines, key=lambda L: L[1] + L[3])
    def at(L, k):
        a, y1, b, y2 = L
        return y1 + (y2 - y1) * (k - a) / (b - a) if b != a else y1
    cnt, prev = 0, False
    for k in range(max(0, int(k0)), int(i)):
        a_ = atr[k]
        if not np.isfinite(a_):
            continue
        tol = 0.3 * a_
        hit = abs(h[k] - at(up, k)) <= tol or abs(l[k] - at(lo, k)) <= tol
        if hit and not prev:
            cnt += 1
        prev = hit
    return cnt


def _base_rate(tf, H, Y):
    ck = ("b", tf, H, Y)
    if ck in POOL["cache"]:
        return POOL["cache"][ck]
    n = u = 0
    for y, (a, b) in POOL["base"].get((tf, H), {}).items():
        if y < Y:
            n += a; u += b
    POOL["cache"][ck] = r_ = u / n if n else 0.5
    return r_


def pool_stats(kind, code, Y, tf=None, qb=None, tb=None):
    """Fälle, Treffer, Vorsprung gegenüber Zufall (Anteil) – nur Jahre vor Y, optional nur ein Zeitrahmen/Bucket."""
    ck = ("s", kind, code, Y, tf, qb, tb)
    if ck in POOL["cache"]:
        return POOL["cache"][ck]
    rows = POOL["keys"].get((kind, code), [])
    H = CH_H if kind == "P" else CDL_H
    d = -1 if code.endswith("-") and kind == "P" else (CDL_NAMES.get(code, ("", 1))[1] if kind == "C" else 1)
    n = hit = 0; exp = 0.0
    for (tf_, y, qb_, tb_, a, b) in rows:
        if y >= Y or (tf and tf_ != tf) or (qb and qb_ != qb) or (tb and tb_ != tb):
            continue
        br = _base_rate(tf_, H, Y)
        n += a; hit += b; exp += a * (br if d > 0 else 1 - br)
    POOL["cache"][ck] = r_ = (n, hit, ((hit - exp) / n if n else 0.0))
    return r_


def pool_weight(kind, code, tf, Y, qb=None, tb=None):
    key = (kind, code, tf, Y, qb, tb)
    c_ = POOL["cache"]
    if key in c_:
        return c_[key]
    n, hit, e_all = pool_stats(kind, code, Y)
    w = gate_w(n, e_all)
    if w > 0:
        for kw in ({"tf": tf}, {"qb": qb}, {"tb": tb}):
            if not list(kw.values())[0] or list(kw.values())[0] == "-":
                continue
            n2, _, e2 = pool_stats(kind, code, Y, **kw)
            if n2 >= GATE_N:
                w *= float(np.clip(1 + (e2 - e_all) / 0.2, 0.5, 1.5))
        w = float(min(1.5, w))
    c_[key] = w
    return w


def pool_load(doc):
    """Gespeicherte Einzel-Ergebnisse je Coin zusammenzählen."""
    keys, base, yrs = {}, {}, set()
    coins = (doc or {}).get("coins", {})
    agg = {}
    for sym, e in coins.items():
        for k, (a, b) in e.get("k", {}).items():
            x = agg.setdefault(k, [0, 0]); x[0] += a; x[1] += b
    for k, (a, b) in agg.items():
        p = k.split("|")
        if p[0] == "B":                       # B|tf|Jahr|H
            base.setdefault((p[1], int(p[3])), {})[int(p[2])] = (a, b)
        elif p[0] == "C":                     # C|code|tf|Jahr|qb
            keys.setdefault(("C", p[1]), []).append((p[2], int(p[3]), p[4], "-", a, b)); yrs.add(int(p[3]))
        elif p[0] == "P":                     # P|code±|tf|Jahr|qb|tb
            keys.setdefault(("P", p[1]), []).append((p[2], int(p[3]), p[4], p[5], a, b)); yrs.add(int(p[3]))
    POOL.update({"keys": keys, "base": base, "coins": len(coins), "cache": {},
                 "years": [min(yrs) if yrs else None, max(yrs) if yrs else None]})


def fetch_4h_full(sym):
    """4-Stunden-Kerzen seit Handelsbeginn (Binance, öffentliches Daten-Archiv), seitenweise."""
    rows, start = [], 0
    for _ in range(40):
        data = http_get("https://data-api.binance.vision/api/v3/klines", {"symbol": f"{sym}USDT", "interval": "4h",
                                                                          "limit": 1000, "startTime": start}, tries=2)
        rows += data
        if len(data) < 1000:
            break
        start = int(data[-1][0]) + 1
        time.sleep(0.05)
    return to_df([(int(k[0]) // 1000, k[1], k[2], k[3], k[4], k[5]) for k in rows])


def long_eval_coin(sym, src, frames):
    """Alle Kerzen- und Chartmuster eines Coins über die ganze Historie auszählen (Zeitrahmen ab 4 Std)."""
    out = {}
    tfs = {tf: frames[tf] for tf in LONG_TFS if tf in frames and tf != "4h"}
    try:
        if str(src).startswith("Binance"):
            d4 = fetch_4h_full(sym)
            if len(d4) > len(frames.get("4h", [])):
                tfs["4h"] = d4
    except Exception as e:
        log(f"  Langzeit {sym}: 4-Std-Historie nicht ladbar ({e})")
    if "4h" not in tfs and "4h" in frames:
        tfs["4h"] = frames["4h"]
    def add(k, ok):
        x = out.setdefault(k, [0, 0]); x[0] += 1; x[1] += int(ok)
    for tf, df in tfs.items():
        if df is None or len(df) < 120:
            continue
        o, h, l, c = (df[x].values.astype(float) for x in ("o", "h", "l", "c"))
        N = len(c)
        tr = np.maximum.reduce([h - l, np.abs(h - np.r_[c[0], c[:-1]]), np.abs(l - np.r_[c[0], c[:-1]])])
        atr = rma(pd.Series(tr), 14).replace(0, np.nan).values
        yrs = year_of(df["t"].values)
        top, bot = np.maximum(o, c), np.minimum(o, c)
        synth = (h - top <= 0) & (bot - l <= 0)          # Kerzen ohne Dochte (nur Schlusskurse, aufgefüllt) – nicht auswerten
        bad = pd.Series(synth.astype(float)).rolling(5, min_periods=1).max().values > 0
        for H in (CDL_H, CH_H):
            for j in range(N - H):
                if not bad[j]:
                    add(f"B|{tf}|{yrs[j]}|{H}", c[j + H] > c[j])
        _, ev, _ = candle_patterns(o, h, l, c, atr, events_only=True)
        rngA = (h - l) / atr
        for (i, code, d) in ev:
            if not d or i + CDL_H >= N or bad[i]:
                continue
            add(f"C|{code}|{tf}|{yrs[i]}|{qbucket_c(rngA[i - 1] if i else np.nan)}", (c[i + CDL_H] - c[i]) * d > 0)
        _, _, _, pev, _ = chart_patterns(top, bot, c, atr)
        for (i, code, d, lvl, shp) in pev:
            if not d or i + CH_H >= N or bad[i]:
                continue
            a_ = atr[i] if np.isfinite(atr[i]) and atr[i] > 0 else np.nan
            add(f"P|{code}{'+' if d > 0 else '-'}|{tf}|{yrs[i]}|{qbucket_p(shp['meas'] / a_ if 'meas' in shp else abs((shp.get('tgt') or lvl) - lvl) / a_)}|"
                f"{tbucket(touch_count(top, bot, atr, shp['ln'], shp['k0'], i))}", (c[i + CH_H] - c[i]) * d > 0)
    return out


def pool_summary():
    """Kurzfassung für die Seite: je Muster Fälle, Treffer, Vorsprung, aktuelles Gewicht und Verstärker-Prüfung."""
    Y = 9999
    res = {"coins": POOL["coins"], "years": POOL["years"], "C": {}, "P": {}, "amp": {}}
    for (kind, code), rows in POOL["keys"].items():
        n, hit, e = pool_stats(kind, code, Y)
        if not n:
            continue
        by_tf = {}
        for tf in LONG_TFS:
            n2, h2, e2 = pool_stats(kind, code, Y, tf=tf)
            if n2:
                by_tf[tf] = [n2, round(100 * e2, 1)]
        res[kind][code] = [n, round(100 * hit / n, 1), round(100 * e, 1), round(gate_w(n, e), 2), by_tf]
    # Verstärker über alle zählenden Muster: Vorsprung je Zeitrahmen / Ausprägung / Berührungen minus Vorsprung des Musters insgesamt
    for kind in ("C", "P"):
        amp = {"tf": {}, "qb": {}, "tb": {}}
        for (k_, code), rows in POOL["keys"].items():
            if k_ != kind:
                continue
            n, _, e_all = pool_stats(kind, code, Y)
            if gate_w(n, e_all) <= 0:
                continue
            for dim, vals in (("tf", LONG_TFS), ("qb", ("0", "1", "2")), ("tb", ("2", "3", "4", "5"))):
                if dim == "tb" and kind == "C":
                    continue
                for v in vals:
                    n2, _, e2 = pool_stats(kind, code, Y, **{dim: v})
                    if n2:
                        x = amp[dim].setdefault(v, [0, 0.0]); x[0] += n2; x[1] += n2 * (e2 - e_all)
        res["amp"][kind] = {dim: {v: [x[0], round(100 * x[1] / x[0], 1)] for v, x in d.items() if x[0]} for dim, d in amp.items()}
    return res


def candle_patterns(o, h, l, c, atr, H=5, t=None, tf=None, events_only=False):
    """Erkennt die Muster Kerze für Kerze (nur abgeschlossene Kerzen). Ergebnis: Ereignisse (Kerze, Code, Richtung) und
    ein Wert −1…+1 je Kerze: Muster der letzten 3 Kerzen, gewichtet mit ihrer bisherigen Treffsicherheit (nur bekannte Fälle,
    Kurs H Kerzen später in der erwarteten Richtung, verglichen mit Zufall; unter 10 Fällen halbes Gewicht)."""
    N = len(c)
    o, h, l, c = (np.asarray(x, dtype=float) for x in (o, h, l, c))
    body = np.abs(c - o); rng = np.maximum(h - l, 1e-12); top = np.maximum(o, c); bot = np.minimum(o, c)
    uw = h - top; lw = bot - l; grn = c > o; red = c < o
    a = np.where(np.isfinite(atr), atr, np.nan)
    ev = []
    def add(i, code):
        ev.append((i, code, CDL_NAMES[code][1]))
    for i in range(6, N):
        A = a[i - 1]
        if not np.isfinite(A) or A <= 0:
            continue
        dn = c[i - 1] < c[i - 6]; upt = c[i - 1] > c[i - 6]                    # Trend der 5 Kerzen davor
        sm = lambda j: body[j] <= 0.3 * rng[j]
        lg = lambda j: body[j] >= 0.6 * rng[j] and body[j] >= 0.9 * A
        dj = lambda j: body[j] <= 0.1 * rng[j] and rng[j] > 0.2 * A
        eq = lambda x, y: abs(x - y) <= 0.1 * A
        # --- 1 Kerze
        if dj(i):
            if lw[i] >= 0.6 * rng[i] and dn: add(i, "DRAG")
            elif uw[i] >= 0.6 * rng[i] and upt: add(i, "GRAV")
            else: add(i, "DOJI")
        elif body[i] > 0 and lw[i] >= 2 * body[i] and uw[i] <= 0.3 * max(body[i], 1e-12) + 0.05 * rng[i] and rng[i] >= 0.8 * A:
            add(i, "HAM" if dn else "HMAN" if upt else "LWU")
        elif body[i] > 0 and uw[i] >= 2 * body[i] and lw[i] <= 0.3 * max(body[i], 1e-12) + 0.05 * rng[i] and rng[i] >= 0.8 * A:
            add(i, "IHAM" if dn else "SHOT" if upt else "LWO")
        elif sm(i) and uw[i] > body[i] and lw[i] > body[i]:
            add(i, "SPIN")
        if body[i] >= 0.9 * rng[i] and body[i] >= 1.5 * A:
            add(i, "MAR+" if grn[i] else "MAR-")
        elif lg(i) and grn[i] and lw[i] <= 0.05 * rng[i] and dn: add(i, "BLT+")
        elif lg(i) and red[i] and uw[i] <= 0.05 * rng[i] and upt: add(i, "BLT-")
        if lw[i] >= 1.5 * A and lw[i] >= 0.5 * rng[i] and not dj(i): add(i, "LWU")
        if uw[i] >= 1.5 * A and uw[i] >= 0.5 * rng[i] and not dj(i): add(i, "LWO")
        # --- 2 Kerzen (j = Vorkerze)
        j = i - 1
        if red[j] and grn[i] and top[i] >= top[j] and bot[i] <= bot[j] and body[i] > body[j] and dn: add(i, "ENG+")
        if grn[j] and red[i] and top[i] >= top[j] and bot[i] <= bot[j] and body[i] > body[j] and upt: add(i, "ENG-")
        if lg(j) and red[j] and grn[i] and top[i] < top[j] and bot[i] > bot[j] and body[i] < 0.5 * body[j] and dn: add(i, "HAR+")
        if lg(j) and grn[j] and red[i] and top[i] < top[j] and bot[i] > bot[j] and body[i] < 0.5 * body[j] and upt: add(i, "HAR-")
        if h[i] < h[j] and l[i] > l[j]: add(i, "IBAR")
        mid = (o[j] + c[j]) / 2
        if lg(j) and red[j] and grn[i] and o[i] <= c[j] + 0.05 * A and c[i] > mid and c[i] < o[j] and dn: add(i, "PIER")
        if lg(j) and grn[j] and red[i] and o[i] >= c[j] - 0.05 * A and c[i] < mid and c[i] > o[j] and upt: add(i, "DCC")
        if dn and red[j] and grn[i] and eq(l[i], l[j]): add(i, "TWB")
        if upt and grn[j] and red[i] and eq(h[i], h[j]): add(i, "TWT")
        if red[j] and grn[i] and lg(i) and o[i] > o[j] + 0.1 * A: add(i, "KCK+")
        if grn[j] and red[i] and lg(i) and o[i] < o[j] - 0.1 * A: add(i, "KCK-")
        if dn and lg(j) and red[j] and lg(i) and grn[i] and eq(c[i], c[j]): add(i, "CNT+")
        if upt and lg(j) and grn[j] and lg(i) and red[i] and eq(c[i], c[j]): add(i, "CNT-")
        if dn and red[j] and red[i] and top[i] < top[j] and bot[i] > bot[j]: add(i, "HPIG")
        if dn and red[j] and red[i] and eq(c[i], c[j]): add(i, "MLOW")
        if upt and grn[j] and grn[i] and eq(c[i], c[j]): add(i, "MHIG")
        if dn and lg(j) and red[j] and grn[i] and body[i] < 0.5 * body[j]:
            if eq(c[i], l[j]): add(i, "ONNK")
            elif c[i] > c[j] and c[i] <= c[j] + 0.1 * body[j]: add(i, "INNK")
            elif c[i] > c[j] + 0.1 * body[j] and c[i] < mid: add(i, "THRU")
        if upt and red[j] and grn[i] and lg(i) and eq(o[i], o[j]): add(i, "SEP+")
        if dn and grn[j] and red[i] and lg(i) and eq(o[i], o[j]): add(i, "SEP-")
        if l[i] > h[j]: add(i, "RWIN")
        if h[i] < l[j]: add(i, "FWIN")
        if lg(j) and dj(i):
            if red[j] and top[i] < c[j] and dn: add(i, "DST+")
            if grn[j] and bot[i] > c[j] and upt: add(i, "DST-")
        # --- 3 Kerzen (k, j, i)
        k = i - 2
        mk = (o[k] + c[k]) / 2
        if lg(k) and red[k] and sm(j) and top[j] <= c[k] + 0.1 * A and grn[i] and c[i] > mk:
            add(i, "MDS" if dj(j) else "MST")
            if h[j] < l[k] and h[j] < l[i]: add(i, "ABB+")
        if lg(k) and grn[k] and sm(j) and bot[j] >= c[k] - 0.1 * A and red[i] and c[i] < mk:
            add(i, "EDS" if dj(j) else "EST")
            if l[j] > h[k] and l[j] > h[i]: add(i, "ABB-")
        if all(grn[x] and body[x] >= 0.5 * rng[x] for x in (k, j, i)) and c[k] < c[j] < c[i] and bot[k] < o[j] <= top[k] and bot[j] < o[i] <= top[j]: add(i, "3WS")
        if all(red[x] and body[x] >= 0.5 * rng[x] for x in (k, j, i)) and c[k] > c[j] > c[i] and bot[k] <= o[j] < top[k] and bot[j] <= o[i] < top[j]: add(i, "3BC")
        if lg(k) and red[k] and grn[j] and top[j] < top[k] and bot[j] > bot[k] and grn[i] and c[i] > o[k]: add(i, "3IU")
        if lg(k) and grn[k] and red[j] and top[j] < top[k] and bot[j] > bot[k] and red[i] and c[i] < o[k]: add(i, "3ID")
        if red[k] and grn[j] and top[j] >= top[k] and bot[j] <= bot[k] and grn[i] and c[i] > c[j]: add(i, "3OU")
        if grn[k] and red[j] and top[j] >= top[k] and bot[j] <= bot[k] and red[i] and c[i] < c[j]: add(i, "3OD")
        if dj(k) and dj(j) and dj(i):
            if dn and top[j] < bot[k] and top[j] < bot[i]: add(i, "TRS+")
            if upt and bot[j] > top[k] and bot[j] > top[i]: add(i, "TRS-")
        if upt and lg(k) and grn[k] and red[j] and bot[j] > c[k] and red[i] and top[j] >= o[i] >= bot[j] and c[i] > o[k] and c[i] < c[k]: add(i, "2CRW")
        if upt and lg(k) and grn[k] and red[j] and bot[j] > c[k] and red[i] and o[i] > o[j] and c[i] < c[j] and c[i] > c[k]: add(i, "UG2C")
        if dn and red[k] and grn[j] and red[i] and eq(c[i], c[k]) and c[j] > o[k]: add(i, "STCK")
        if upt and grn[k] and grn[j] and o[j] > c[k] and red[i] and bot[j] <= o[i] <= top[j] and c[i] > c[k] and c[i] < o[j]: add(i, "TSG+")
        if dn and red[k] and red[j] and o[j] < c[k] and grn[i] and bot[j] <= o[i] <= top[j] and c[i] < c[k] and c[i] > o[j]: add(i, "TSG-")
        if upt and grn[j] and grn[i] and bot[j] > top[k] and eq(o[i], o[j]) and abs(body[i] - body[j]) <= 0.3 * max(body[j], 1e-12): add(i, "SBS")
        # --- v52: weitere 2–3-Kerzen-Muster
        if lg(j) and dj(i) and top[i] < top[j] and bot[i] > bot[j]:
            if red[j] and dn: add(i, "HRC+")
            if grn[j] and upt: add(i, "HRC-")
        if dn and red[k] and grn[j] and red[i] and top[j] < bot[k] and eq(o[i], o[j]) and abs(body[i] - body[j]) <= 0.3 * max(body[j], 1e-12): add(i, "SBS-")
        if upt and grn[k] and grn[j] and bot[j] > top[k] and red[i] and bot[j] <= o[i] <= top[j] and bot[k] <= c[i] <= top[k]: add(i, "UG3M")
        if dn and red[k] and red[j] and top[j] < bot[k] and grn[i] and bot[j] <= o[i] <= top[j] and bot[k] <= c[i] <= top[k]: add(i, "DG3M")
        if dn and lg(k) and red[k] and red[j] and lw[j] >= 2 * body[j] and l[j] < l[k] and top[j] <= top[k] and bot[j] >= bot[k] - 0.1 * A \
                and grn[i] and sm(i) and c[i] < c[j]: add(i, "U3R")
        if dn and red[k] and lg(k) and lw[k] >= 0.3 * rng[k] and red[j] and body[j] < body[k] and l[j] > l[k] and red[i] \
                and body[i] >= 0.8 * rng[i] and h[i] <= h[j] and l[i] >= l[j] and body[i] < body[j]: add(i, "3SS")
        if upt and all(grn[x] for x in (k, j, i)) and c[k] < c[j] < c[i] and body[i] < body[j] < body[k] and uw[i] > uw[j] and uw[i] >= body[i] * 0.5: add(i, "ADVB")
        if upt and lg(k) and grn[k] and lg(j) and grn[j] and c[j] > c[k] and grn[i] and sm(i) and o[i] >= c[j] - 0.1 * A: add(i, "DLB")
        if all(red[x] and body[x] >= 0.5 * rng[x] for x in (k, j, i)) and c[k] > c[j] > c[i] and eq(o[j], c[k]) and eq(o[i], c[j]): add(i, "I3C")
        # --- 5 Kerzen (Fortsetzung: lange Kerze, drei kleine dagegen innerhalb ihrer Spanne, lange Kerze weiter)
        if i >= 10:
            f0 = i - 4; mids = (i - 3, i - 2, i - 1)
            if lg(f0) and grn[f0] and lg(i) and grn[i] and c[i] > c[f0] and all(body[x] < 0.5 * body[f0] and h[x] <= h[f0] + 0.1 * A and l[x] >= l[f0] for x in mids) and sum(red[x] for x in mids) >= 2:
                add(i, "MATH" if bot[i - 3] > c[f0] else "R3M")
            if lg(f0) and red[f0] and lg(i) and red[i] and c[i] < c[f0] and all(body[x] < 0.5 * body[f0] and h[x] <= h[f0] and l[x] >= l[f0] - 0.1 * A for x in mids) and sum(grn[x] for x in mids) >= 2:
                add(i, "F3M")
            # Breakaway: lange Kerze, Lücke, drei Kerzen weiter in Trendrichtung, dann lange Gegenkerze in die Lücke
            f1 = i - 3
            if red[f0] and lg(f0) and c[f0 - 1] > c[f0] and top[f1] < bot[f0] and c[i - 1] < c[f1] and grn[i] and lg(i) and top[f1] < c[i] < bot[f0]: add(i, "BRK+")
            if grn[f0] and lg(f0) and c[f0 - 1] < c[f0] and bot[f1] > top[f0] and c[i - 1] > c[f1] and red[i] and lg(i) and top[f0] < c[i] < bot[f1]: add(i, "BRK-")
            # Ladder Bottom: drei fallende rote Kerzen, vierte rot mit oberem Docht, fünfte grün über der vierten
            if all(red[x] for x in (i - 4, i - 3, i - 2, i - 1)) and c[i - 4] > c[i - 3] > c[i - 2] > c[i - 1] and uw[i - 1] >= body[i - 1] \
                    and grn[i] and o[i] > top[i - 1] and c[i] > h[i - 1]: add(i, "LDB")
            # Concealing Baby Swallow: zwei rote Marubozu, dritte rot mit Docht in die Vorkerze, vierte rot verschluckt die dritte
            q4 = (i - 3, i - 2, i - 1)
            if all(red[x] for x in q4 + (i,)) and body[q4[0]] >= 0.9 * rng[q4[0]] and body[q4[1]] >= 0.9 * rng[q4[1]] and top[q4[2]] < c[q4[1]] \
                    and h[q4[2]] > c[q4[1]] and h[i] >= h[q4[2]] and l[i] <= l[q4[2]]: add(i, "CBS")
            # Three-Line Strike: drei Kerzen in eine Richtung, die vierte schluckt alle drei
            q = (i - 3, i - 2, i - 1)
            if all(red[x] for x in q) and c[q[0]] > c[q[1]] > c[q[2]] and grn[i] and c[i] > o[q[0]] and o[i] <= c[q[2]] + 0.05 * A: add(i, "3LS+")
            if all(grn[x] for x in q) and c[q[0]] < c[q[1]] < c[q[2]] and red[i] and c[i] < o[q[0]] and o[i] >= c[q[2]] - 0.05 * A: add(i, "3LS-")
    if events_only:
        return None, ev, None
    # Wert je Kerze: aktive Muster (bis 2 Kerzen alt). v54: Es zählen NUR Muster, die bisher klar besser als Zufall waren
    # (mindestens 20 Fälle und ≥ 10 Prozentpunkte über Zufall) – bevorzugt aus der Langzeit-Auswertung über alle Coins
    # (nur Jahre vor der jeweiligen Kerze), sonst aus diesem Coin (nur bis dahin bekannte Fälle). Alle anderen zählen null.
    use_pool = pool_ready() and t is not None and tf is not None
    yrs = year_of(t) if use_pool else None
    a_rng = (h - l) / np.where(np.isfinite(a) & (a > 0), a, np.nan)
    val = np.zeros(N); desc = [""] * N
    stats = {}                       # Code -> [Fälle, Treffer] (nur abgeschlossen)
    base = [0, 0]                    # Zufall: Anteil „Kurs H Kerzen später höher“
    pend = []                        # (fertig ab Kerze, Code, Richtung, Startkerze)
    by_i = {}
    for (i, code, d) in ev:
        by_i.setdefault(i, []).append((code, d))
    upc = 0
    for i in range(N):
        if i >= H:
            base[0] += 1; base[1] += 1 if c[i] > c[i - H] else 0
        while pend and pend[0][0] <= i:
            _, code, d, i0 = pend.pop(0); S = stats.setdefault(code, [0, 0]); S[0] += 1
            if d == 0 or (c[i0 + H] - c[i0]) * d > 0: S[1] += 1
        for code, d in by_i.get(i, []):
            if i + H < N: pend.append((i + H, code, d, i))
        pend.sort()
        v, names = 0.0, []
        for back in range(3):
            for code, d in by_i.get(i - back, []):
                if d == 0: continue
                j0 = i - back
                if use_pool:
                    w = pool_weight("C", code, tf, int(yrs[j0]), qbucket_c(a_rng[j0]))
                else:
                    S = stats.get(code, [0, 0]); bu = base[1] / base[0] if base[0] else 0.5; bz = bu if d > 0 else 1 - bu
                    w = gate_w(S[0], (S[1] / S[0] - bz) if S[0] else 0.0)
                if w <= 0:
                    continue
                v += d * w * (1 - back / 3)
                if back == 0 or not names: names.append(CDL_NAMES[code][0])
        val[i] = max(-1.0, min(1.0, v))
        if names: desc[i] = ", ".join(dict.fromkeys(names))
    return val, ev, desc


def chart_patterns(h, l, c, atr, n=5, decay=15, horizon=20, t=None, tf=None):
    """Klassische Chartmuster aus bestätigten Wendepunkten (je n Kerzen links/rechts, also erst n Kerzen später bekannt):
    Doppelboden/-top, (umgekehrte) Schulter-Kopf-Schulter, Dreiecke (auf-, absteigend, symmetrisch) und Flaggen.
    Ein Muster gilt erst beim Ausbruch über/unter seine Linie als Signal (vorher nur schwacher Hinweis).
    Rückgabe: Wert −1 … +1 je Kerze, Linien (oben/unten) zum Einzeichnen, Ereignisliste [(Kerze, Kürzel, Richtung)]."""
    N = len(c)
    val, lo_line, up_line = np.zeros(N), np.full(N, np.nan), np.full(N, np.nan)
    desc = [""] * N
    if N < 6 * n:
        return np.full(N, np.nan), up_line, lo_line, [], desc
    # v54: Gewicht je Ausbruch aus der Langzeit-Auswertung über alle Coins (nur Jahre davor): schwache Muster zählen null,
    # Verstärker für Zeitrahmen, Ausprägung (Höhe in ATR) und Berührungen – je nachdem, was sie bisher wirklich gebracht haben
    use_pool = pool_ready() and t is not None and tf is not None
    yrs = year_of(t) if use_pool else None
    def ev_w(code, d_, i, meas, k0, lines):
        if not use_pool or not d_:
            return 1.0
        a_ = atr[i] if np.isfinite(atr[i]) and atr[i] > 0 else np.nan
        return pool_weight("P", code + ("+" if d_ > 0 else "-"), tf, int(yrs[i]), qbucket_p(meas / a_ if a_ == a_ else np.nan),
                           tbucket(touch_count(h, l, atr, lines, k0, i)))
    w = 2 * n + 1
    hs, ls = pd.Series(h), pd.Series(l)
    ph = (hs == hs.rolling(w, center=True).max()).values
    pl = (ls == ls.rolling(w, center=True).min()).values
    piv = []                       # abwechselnd Hoch/Tief: (Kerze, Preis, "H"/"L")
    pend, events, last = [], [], None
    alt_ev = []
    for i in range(N):
        k = i - n
        newp = False
        if k >= n:
            for typ, ok, pr in (("H", ph[k], h[k]), ("L", pl[k], l[k])):
                if not ok:
                    continue
                if piv and piv[-1][2] == typ:          # gleiche Art hintereinander: das Extremere behalten
                    if (typ == "H" and pr > piv[-1][1]) or (typ == "L" and pr < piv[-1][1]):
                        piv[-1] = (k, pr, typ)
                        newp = True
                else:
                    piv.append((k, pr, typ))
                    newp = True
            piv = piv[-8:]
        a = atr[i] if np.isfinite(atr[i]) else np.nan
        if newp and np.isfinite(a) and len(piv) >= 3:
            tol = max(0.015 * c[i], 0.8 * a)
            p = piv
            def add(code, d, upf, lof, k0, trig, pts, meas):
                # upf/lof: Linienfunktion (Kerze -> Preis) oder None; trig: "up"/"dn"/"both" – welche Linie den Ausbruch auslöst
                # pts: Wendepunkte der Form (zum Einzeichnen); meas: Höhe für das klassische Kursziel (Measured Move)
                pend.append({"code": code, "dir": d, "up": upf, "lo": lof, "k0": k0, "trig": trig, "exp": i + 3 * max(10, i - k0),
                             "pts": [(int(a_), float(b_)) for a_, b_, *_ in pts], "meas": float(abs(meas))})
            flat = lambda y: (lambda kk, y=y: y)
            line = lambda k1, y1, k2, y2: (lambda kk: y1 + (y2 - y1) / (k2 - k1) * (kk - k1))
            (k1, y1, t1), (k2, y2, t2), (k3, y3, t3) = p[-3], p[-2], p[-1]
            if t3 == "L" and abs(y3 - y1) <= tol and y2 - max(y1, y3) >= 2 * a and k3 - k1 >= 8:
                add("DB", 1, flat(y2), flat(min(y1, y3)), k1, "up", p[-3:], y2 - min(y1, y3))
            if t3 == "H" and abs(y3 - y1) <= tol and min(y1, y3) - y2 >= 2 * a and k3 - k1 >= 8:
                add("DT", -1, flat(max(y1, y3)), flat(y2), k1, "dn", p[-3:], max(y1, y3) - y2)
            if len(p) >= 5:
                (q1, z1, s1), (q2, z2, s2), (q3, z3, s3), (q4, z4, s4), (q5, z5, s5) = p[-5:]
                if s5 == "H" and z3 > z1 and z3 > z5 and abs(z1 - z5) <= 1.5 * tol and z3 - max(z1, z5) >= a:
                    add("SKS", -1, None, line(q2, z2, q4, z4), q1, "dn", p[-5:], z3 - line(q2, z2, q4, z4)(q3))
                if s5 == "L" and z3 < z1 and z3 < z5 and abs(z1 - z5) <= 1.5 * tol and min(z1, z5) - z3 >= a:
                    add("iSKS", 1, line(q2, z2, q4, z4), None, q1, "up", p[-5:], line(q2, z2, q4, z4)(q3) - z3)
            if len(p) >= 4:
                hi = [x for x in p[-4:] if x[2] == "H"]
                lo = [x for x in p[-4:] if x[2] == "L"]
                if len(hi) == 2 and len(lo) == 2:
                    (ha, ya, _), (hb, yb, _) = hi
                    (la, za, _), (lb, zb, _) = lo
                    up_f, lo_f = line(ha, ya, hb, yb), line(la, za, lb, zb)
                    k0 = min(ha, la)
                    hgt = up_f(k0) - lo_f(k0)
                    if abs(yb - ya) <= tol and zb - za >= tol:
                        add("AD", 1, up_f, lo_f, k0, "both", p[-4:], hgt)
                    elif abs(zb - za) <= tol and ya - yb >= tol:
                        add("ABD", -1, up_f, lo_f, k0, "both", p[-4:], hgt)
                    elif ya - yb >= tol and zb - za >= tol:
                        add("SD", 0, up_f, lo_f, k0, "both", p[-4:], hgt)
                    # Keile (Ending Diagonal): beide Linien in dieselbe Richtung, laufen zusammen
                    elif yb - ya >= tol and zb - za >= tol and (ya - za) - (yb - zb) >= 0.5 * tol:
                        add("SK", -1, up_f, lo_f, k0, "dn", p[-4:], hgt)
                    elif ya - yb >= tol and za - zb >= tol and (ya - za) - (yb - zb) >= 0.5 * tol:
                        add("FK", 1, up_f, lo_f, k0, "up", p[-4:], hgt)
            if len(p) >= 4:
                (f0, g0, u0), (f1, g1, u1), (f2, g2, u2), (f3, g3, u3) = p[-4:]
                # Bullen-Flagge: Tief -> Hoch (starker Anstieg), dann flacher Rücksetzer (Tief, tieferes/gleiches Hoch)
                if u0 == "L" and u1 == "H" and u3 == "H" and g1 - g0 >= 6 * a and f1 - f0 <= 25 and g3 <= g1 and g2 >= g1 - 0.5 * (g1 - g0):
                    add("BF", 1, line(f1, g1, f3, g3), flat(g2), f1, "up", p[-4:], g1 - g0)
                if u0 == "H" and u1 == "L" and u3 == "L" and g0 - g1 >= 6 * a and f1 - f0 <= 25 and g3 >= g1 and g2 <= g1 + 0.5 * (g0 - g1):
                    add("BeF", -1, flat(g2), line(f1, g1, f3, g3), f1, "dn", p[-4:], g0 - g1)
                # Tasse mit Henkel: Hoch – tiefe Tasse – Hoch auf gleicher Höhe – flacher Henkel
                if u0 == "H" and u1 == "L" and u2 == "H" and u3 == "L" and abs(g2 - g0) <= 1.5 * tol and min(g0, g2) - g1 >= 3 * a \
                        and f2 - f0 >= 15 and g3 > g1 + 0.5 * (min(g0, g2) - g1) and f3 - f2 <= 0.6 * (f2 - f0):
                    add("CH", 1, flat(max(g0, g2)), None, f0, "up", p[-4:], max(g0, g2) - g1)
            # --- v52: weitere Chartmuster
            # Rounding Bottom/Top: Hoch – gleichmäßig runde Mulde – Hoch (Parabel passt gut, tiefster Punkt in der Mitte)
            if k3 - k1 >= 30 and t1 == t3 and abs(y3 - y1) <= 2 * tol:
                seg = np.asarray(c[k1:k3 + 1], dtype=float); xx = np.arange(len(seg))
                try:
                    cf = np.polyfit(xx, seg, 2); fit = np.polyval(cf, xx); r2 = 1 - ((seg - fit) ** 2).sum() / max(((seg - seg.mean()) ** 2).sum(), 1e-12)
                    vx = -cf[1] / (2 * cf[0]) if cf[0] != 0 else -1
                    if r2 >= 0.75 and 0.3 * len(seg) <= vx <= 0.7 * len(seg):
                        if t3 == "H" and cf[0] > 0 and max(y1, y3) - seg.min() >= 3 * a:
                            add("RB", 1, flat(max(y1, y3)), flat(float(seg.min())), k1, "up", p[-3:], max(y1, y3) - float(seg.min()))
                        if t3 == "L" and cf[0] < 0 and seg.max() - min(y1, y3) >= 3 * a:
                            add("RT", -1, flat(float(seg.max())), flat(min(y1, y3)), k1, "dn", p[-3:], float(seg.max()) - min(y1, y3))
                except Exception:
                    pass
            # V-Bottom/V-Top: schneller, starker Absturz (Anstieg) und sofortige Gegenbewegung über die Hälfte zurück
            if t3 == "L" and t2 == "H" and y2 - y3 >= 6 * a and k3 - k2 <= 12 and c[i] >= y3 + 0.5 * (y2 - y3):
                add("VB", 1, flat(y2), flat(y3), k2, "up", p[-2:], y2 - y3)
            if t3 == "H" and t2 == "L" and y3 - y2 >= 6 * a and k3 - k2 <= 12 and c[i] <= y3 - 0.5 * (y3 - y2):
                add("VT", -1, flat(y3), flat(y2), k2, "dn", p[-2:], y3 - y2)
            # Dead Cat Bounce: schneller Absturz (≥ 8 ATR, ≥ 20 %), kurze Erholung um 20–60 % – dann meist weiter abwärts
            if t3 == "H" and t2 == "L" and t1 == "H" and y1 - y2 >= max(8 * a, 0.2 * y1) and k2 - k1 <= 15 \
                    and 0.2 * (y1 - y2) <= y3 - y2 <= 0.6 * (y1 - y2):
                add("DCB", -1, flat(y3), flat(y2), k1, "dn", p[-3:], 0.5 * (y1 - y2))
            if len(p) >= 4:
                (f0, g0, u0), (f1, g1, u1), (f2, g2, u2), (f3, g3, u3) = p[-4:]
                hh = [x for x in p[-4:] if x[2] == "H"]; ll = [x for x in p[-4:] if x[2] == "L"]
                if len(hh) == 2 and len(ll) == 2:
                    (ha, ya, _), (hb, yb, _) = hh; (la, za, _), (lb, zb, _) = ll
                    up_f, lo_f = line(ha, ya, hb, yb), line(la, za, lb, zb); k0 = min(ha, la); hgt = up_f(k0) - lo_f(k0)
                    su, sl = (yb - ya) / max(1, hb - ha), (zb - za) / max(1, lb - la)
                    # Rechteck: beide Linien waagerecht, mindestens 2 ATR hoch
                    if abs(yb - ya) <= tol and abs(zb - za) <= tol and hgt >= 2 * a and max(hb, lb) - k0 >= 10:
                        add("RE", 0, flat(max(ya, yb)), flat(min(za, zb)), k0, "both", p[-4:], max(ya, yb) - min(za, zb))
                    # Trendkanal: beide Linien gleich geneigt (parallel), deutlich schräg
                    elif su * sl > 0 and abs(su - sl) <= 0.3 * max(abs(su), abs(sl)) and min(abs(yb - ya), abs(zb - za)) >= tol and hgt >= 2 * a:
                        add("KAU" if su > 0 else "KAD", 0, up_f, lo_f, k0, "both", p[-4:], hgt)
                    # Megaphon: höhere Hochs und tiefere Tiefs
                    elif yb - ya >= tol and za - zb >= tol:
                        add("MEG", 0, up_f, lo_f, k0, "both", p[-4:], up_f(max(hb, lb)) - lo_f(max(hb, lb)))
                # Inverse Tasse mit Henkel: Tief – runde Kuppe – Tief auf gleicher Höhe – flacher Henkel nach oben
                if u0 == "L" and u1 == "H" and u2 == "L" and u3 == "H" and abs(g2 - g0) <= 1.5 * tol and g1 - max(g0, g2) >= 3 * a \
                        and f2 - f0 >= 15 and g3 < g1 - 0.5 * (g1 - max(g0, g2)) and f3 - f2 <= 0.6 * (f2 - f0):
                    add("iCH", -1, None, flat(min(g0, g2)), f0, "dn", p[-4:], g1 - min(g0, g2))
            if len(p) >= 5:
                (f0, g0, u0), (f1, g1, u1), (f2, g2, u2), (f3, g3, u3), (f4, g4, u4) = p[-5:]
                # Dreifachboden/-top: drei Tiefs (Hochs) auf gleicher Höhe
                if u4 == "L" and max(g0, g2, g4) - min(g0, g2, g4) <= tol and min(g1, g3) - max(g0, g2, g4) >= 2 * a and f4 - f0 >= 12:
                    add("TB", 1, flat(max(g1, g3)), flat(min(g0, g2, g4)), f0, "up", p[-5:], max(g1, g3) - min(g0, g2, g4))
                if u4 == "H" and max(g0, g2, g4) - min(g0, g2, g4) <= tol and min(g0, g2, g4) - max(g1, g3) >= 2 * a and f4 - f0 >= 12:
                    add("TT", -1, flat(max(g0, g2, g4)), flat(min(g1, g3)), f0, "dn", p[-5:], max(g0, g2, g4) - min(g1, g3))
                # Wimpel: starker Mast, danach kleines zusammenlaufendes Dreieck
                if u0 == "L" and u1 == "H" and u4 == "L" and g1 - g0 >= 6 * a and f1 - f0 <= 25 and g3 < g1 and g4 > g2 \
                        and g2 >= g1 - 0.5 * (g1 - g0) and f4 - f1 <= 2 * (f1 - f0) + 10:
                    add("BW", 1, line(f1, g1, f3, g3), line(f2, g2, f4, g4), f1, "up", p[-5:], g1 - g0)
                if u0 == "H" and u1 == "L" and u4 == "H" and g0 - g1 >= 6 * a and f1 - f0 <= 25 and g3 > g1 and g4 < g2 \
                        and g2 <= g1 + 0.5 * (g0 - g1) and f4 - f1 <= 2 * (f1 - f0) + 10:
                    add("BeW", -1, line(f2, g2, f4, g4), line(f1, g1, f3, g3), f1, "dn", p[-5:], g0 - g1)
            pend = pend[-8:]
        # Ausbruch prüfen
        keep = []
        for m in pend:
            if i > m["exp"]:
                continue
            u = m["up"](i) if m["up"] else None
            d = m["lo"](i) if m["lo"] else None
            hit = 0
            if u is not None and m["trig"] in ("up", "both") and c[i] > u and (i == 0 or c[i - 1] <= (m["up"](i - 1))):
                hit = 1
            if d is not None and m["trig"] in ("dn", "both") and c[i] < d and (i == 0 or c[i - 1] >= (m["lo"](i - 1))):
                hit = -1
            # Muster ungültig: Kurs bricht auf der falschen Seite aus (bei Doppelboden/-top, SKS, Flaggen)
            if m["trig"] != "both" and ((m["dir"] > 0 and d is not None and c[i] < d * 0.99 and m["code"] in ("DB", "BF", "BW", "FK", "TB", "RB", "VB")) or
                                        (m["dir"] < 0 and u is not None and c[i] > u * 1.01 and m["code"] in ("DT", "BeF", "BeW", "SK", "TT", "RT", "VT", "DCB"))):
                # Gegen-Szenario: Ausbruch auf der anderen Seite – zählt nicht im Score, nur für die Kursziel-Auswertung
                d_ = -m["dir"]; lvl = float(d if d_ < 0 else u); k0 = m["k0"]
                lines = [[k0, float(f(k0)), i, float(f(i))] for f in (m["up"], m["lo"]) if f]
                alt_ev.append((i, m["code"], int(d_), lvl, {"k0": k0, "pts": m["pts"], "ln": lines, "tgt": lvl + d_ * m["meas"], "alt": True}))
                continue
            for kk in range(max(m["k0"], i - 3 * max(10, i - m["k0"])), i + 1):
                if m["up"]:
                    up_line[kk] = m["up"](kk)
                if m["lo"]:
                    lo_line[kk] = m["lo"](kk)
            if hit:
                d_ = hit if m["code"] == "SD" or m["trig"] == "both" else m["dir"]
                lvl = float(u if hit > 0 else d)          # Ausbruchs-Niveau (für Retest-Strategien)
                k0 = m["k0"]
                lines = [[k0, float(f(k0)), i, float(f(i))] for f in (m["up"], m["lo"]) if f]
                shape = {"k0": k0, "pts": m["pts"], "ln": lines, "tgt": lvl + d_ * m["meas"] if d_ else None,
                         "w": ev_w(m["code"], d_, i, m["meas"], k0, lines)}
                events.append((i, m["code"], int(d_), lvl, shape))
                last = (i, m["code"], int(d_))
                continue
            keep.append(m)
        pend = keep
        # Wert: Ausbrüche der letzten `decay` Kerzen (abklingend) + offene Muster als schwacher Hinweis
        v = 0.0
        for (j, code, d_, _lv, shp) in events[-6:]:
            if i - j < decay:
                v += d_ * shp.get("w", 1.0) * (1 - (i - j) / decay)
        v += 0.3 * sum(m["dir"] * (pool_weight("P", m["code"] + ("+" if m["dir"] > 0 else "-"), tf, int(yrs[i])) if use_pool else 1.0)
                       for m in pend if m["dir"])
        val[i] = max(-1.0, min(1.0, v))
        rec = [e for e in events[-6:] if i - e[0] < decay and (val[i] == 0 or e[2] * val[i] > 0)]
        if rec:
            e = rec[-1]
            w_ = e[4].get("w", 1.0)
            desc[i] = f"{PAT_NAMES[e[1]]}: Ausbruch {'nach oben' if e[2] > 0 else 'nach unten'} vor {i - e[0]} Kerzen" + \
                ("" if w_ == 1.0 else " · zählt nicht (bisher zu schwach)" if w_ <= 0 else f" · Gewicht {w_:.1f}".replace(".", ","))
        elif pend:
            # Beschreibung passend zur Richtung des Werts: bei mehreren offenen Mustern das, das die Richtung bestimmt
            same = [m for m in pend if val[i] == 0 or m["dir"] * val[i] > 0]
            if val[i] == 0 and len({m["dir"] for m in pend}) > 1:
                desc[i] = "mehrere Muster in Bildung, gegensätzlich (" + ", ".join(sorted({PAT_NAMES[m['code']] for m in pend})) + ")"
            elif same:
                desc[i] = f"{PAT_NAMES[same[-1]['code']]} in Bildung (noch kein Ausbruch)"
    val[:6 * n] = np.nan
    # offene Muster an der letzten Kerze (beide Szenarien: Ausbruch oben/unten mit Kursziel) und Gegen-Szenarien
    op = []
    for m in pend:
        if N - 1 > m["exp"]:
            continue
        u = m["up"](N - 1) if m["up"] else max(y for _, y in m["pts"])
        d = m["lo"](N - 1) if m["lo"] else min(y for _, y in m["pts"])
        # nur frische, sinnvolle Muster: obere Linie über der unteren, beide positiv, Kurs noch in der Nähe,
        # letzter Wendepunkt nicht länger her als die Muster selbst lang ist (sonst laufen verlängerte Linien ins Leere)
        span = max(5, max(k for k, _ in m["pts"]) - m["k0"])
        if not (u > d > 0) or N - 1 - max(k for k, _ in m["pts"]) > span or not (d * 0.85 <= c[N - 1] <= u * 1.15):
            continue
        op.append({"code": m["code"], "dir": m["dir"], "k0": int(m["k0"]), "up": float(u), "lo": float(d), "meas": m["meas"],
                   "pts": m["pts"]})
    chart_patterns.last_open, chart_patterns.last_alt = op, alt_ev
    return val, up_line, lo_line, events, desc


def market_structure(h, l, c, atr, n=5, decay=10):
    """Marktstruktur aus bestätigten Wendepunkten: höhere Hochs + höhere Tiefs = Aufwärtsstruktur, tiefere = Abwärtsstruktur.
    Strukturbruch (Schluss über dem letzten tieferen Hoch in einer Abwärtsstruktur bzw. unter dem letzten höheren Tief in einer
    Aufwärtsstruktur) = Richtungswechsel, zählt stark und klingt über `decay` Kerzen ab. Wert −1 … +1, Beschreibung je Kerze."""
    N = len(c); val = np.zeros(N); desc = [""] * N
    if N < 4 * n:
        return np.full(N, np.nan), desc, []
    w = 2 * n + 1
    ph = (pd.Series(h) == pd.Series(h).rolling(w, center=True).max()).values
    pl = (pd.Series(l) == pd.Series(l).rolling(w, center=True).min()).values
    H, L, st, brk, ev = [], [], 0, None, []
    for i in range(N):
        k = i - n
        if k >= n:
            if ph[k]: H = (H + [(k, h[k])])[-2:]
            if pl[k]: L = (L + [(k, l[k])])[-2:]
        if len(H) == 2 and len(L) == 2:
            s_new = 1 if H[1][1] > H[0][1] and L[1][1] > L[0][1] else -1 if H[1][1] < H[0][1] and L[1][1] < L[0][1] else st
            if st < 0 and c[i] > H[1][1] and (brk is None or brk[1] < 0 or i - brk[0] > decay):
                brk = (i, 1); ev.append((i, 1)); s_new = 1
            elif st > 0 and c[i] < L[1][1] and (brk is None or brk[1] > 0 or i - brk[0] > decay):
                brk = (i, -1); ev.append((i, -1)); s_new = -1
            st = s_new
        v = 0.4 * st
        if brk is not None and i - brk[0] < decay:
            v = brk[1] * (0.4 + 0.6 * (1 - (i - brk[0]) / decay))
        val[i] = v
        desc[i] = (("Strukturbruch nach oben" if brk[1] > 0 else "Strukturbruch nach unten") + f" vor {i - brk[0]} Kerzen") \
            if brk is not None and i - brk[0] < decay else ("höhere Hochs und Tiefs" if st > 0 else "tiefere Hochs und Tiefs" if st < 0 else "keine klare Struktur")
    val[:4 * n] = np.nan
    return val, desc, ev


def fib_retracement(h, l, c, atr, n=10):
    """Fibonacci-Rücksetzer im letzten großen Kursschub (bestätigte Wendepunkte, n Kerzen links/rechts):
    Lage des Kurses im Schub (0 = Schubende, 1 = Schubstart). Im Bereich 50–78,6 % (Kern 61,8 %, „goldene Tasche“)
    nach einem Aufwärtsschub = Kauf, nach einem Abwärtsschub = Verkauf. Wert −1 … +1, dazu Retracement und Niveaus."""
    N = len(c); val = np.full(N, np.nan); ret = np.full(N, np.nan); lv = [None] * N
    if N < 4 * n:
        return val, ret, lv
    w = 2 * n + 1
    ph = (pd.Series(h) == pd.Series(h).rolling(w, center=True).max()).values
    pl = (pd.Series(l) == pd.Series(l).rolling(w, center=True).min()).values
    piv = []
    for i in range(N):
        k = i - n
        if k >= n:
            for typ, ok, pr in (("H", ph[k], h[k]), ("L", pl[k], l[k])):
                if not ok: continue
                if piv and piv[-1][2] == typ:
                    if (typ == "H" and pr > piv[-1][1]) or (typ == "L" and pr < piv[-1][1]): piv[-1] = (k, pr, typ)
                else: piv.append((k, pr, typ))
            piv = piv[-3:]
        if len(piv) < 2 or not np.isfinite(atr[i]): continue
        (k1, a1, t1), (k2, a2, t2) = piv[-2], piv[-1]
        leg = a2 - a1
        if abs(leg) < 4 * atr[i]: val[i] = 0; continue
        r = (a2 - c[i]) / leg                                  # 0 = am Schubende, 1 = ganz zurück
        ret[i] = r; d = 1 if leg > 0 else -1
        lv[i] = (a1, a2)
        if r > 1.0 or r < 0: val[i] = 0; continue
        val[i] = d * math.exp(-((r - 0.618) / 0.12) ** 2)        # am stärksten bei 61,8 %, wirkt etwa 50–78,6 %
    return val, ret, lv


def round_numbers(c, atr):
    """Runde Zahlen (z. B. 50.000, 60.000 – Schritt je nach Größenordnung, halbe Schritte zählen schwächer) als psychologische Marken:
    knapp darunter = Widerstand (leicht Verkauf), knapp darüber = Unterstützung (leicht Kauf). Wert −1 … +1, Abstand in ATR."""
    N = len(c); val = np.zeros(N); dist = np.full(N, np.nan); lvl = np.full(N, np.nan)
    for i in range(N):
        p, a = c[i], atr[i]
        if not (p > 0) or not np.isfinite(a) or a <= 0: continue
        step = 10 ** math.floor(math.log10(p))
        best = None
        for st_, wgt in ((step, 1.0), (step / 2, 0.6)):
            q = round(p / st_) * st_
            dd = (p - q) / a
            if best is None or abs(dd) < abs(best[0]) - 1e-9: best = (dd, wgt, q)
        dd, wgt, q = best; dist[i] = dd; lvl[i] = q
        if abs(dd) <= 1.5:
            val[i] = wgt * (1 if dd >= 0 else -1) * (1 - abs(dd) / 1.5) ** 0.5 * 0.8
    return val, dist, lvl


def cyc_expected():
    """v62: erwarteter Zeitpunkt des nächsten Zyklustiefs = letztes Zyklushoch + mittlerer Abstand Hoch→Tief der früheren Zyklen."""
    ts = lambda d: int(datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    pts = [(ts(d), k) for d, k, p in BTC_CYCLE]
    gaps = [b[0] - a[0] for a, b in zip(pts, pts[1:]) if a[1] == "H" and b[1] == "T"]
    if not gaps or pts[-1][1] != "H":
        return None, None
    return pts[-1][0] + int(sum(gaps) / len(gaps)), pts[-1][0]


PROV_LEAD = 30 * 86400     # vorläufiges Zyklustief ab etwa einem Monat vor dem erwarteten Zeitpunkt zeigen


def sr_lines(h, l, c, n=10, near=0.35, per_side=4, broken=3, n_major=None, t=None):
    """Gerade Linien zum Einzeichnen (wie von Hand): waagerechte Marken an wichtigen Hochs/Tiefs (n Kerzen links/rechts),
    die nach rechts laufen, bis ein Schlusskurs sie bricht; dazu die Trendlinien durch die letzten zwei fallenden Hochs bzw.
    steigenden Tiefs. Ergebnis: [[Start-Kerze, Preis, End-Kerze, Preis, Art]] – Art: 'W' Widerstand, 'U' Unterstützung,
    'TW' fallende Trendlinie (Widerstand), 'TU' steigende Trendlinie (Unterstützung)."""
    N = len(c)
    if N < 4 * n:
        return []
    w = 2 * n + 1
    ph = (pd.Series(h) == pd.Series(h).rolling(w, center=True).max()).values
    pl = (pd.Series(l) == pd.Series(l).rolling(w, center=True).min()).values
    px = c[-1]
    segs = []
    for typ, mask, arr in (("W", ph, h), ("U", pl, l)):
        live, dead = [], []
        for k in np.where(mask)[0]:
            y = float(arr[k])
            after = c[k + n:]
            br = np.where(after > y)[0] if typ == "W" else np.where(after < y)[0]
            end = int(k + n + br[0]) if len(br) else N - 1
            (dead if len(br) else live).append((int(k), y, end))
        live = [x for x in live if abs(x[1] / px - 1) <= near]
        live.sort(key=lambda x: abs(x[1] - px))
        dead = [x for x in dead if x[2] >= N - 200 and abs(x[1] / px - 1) <= near]
        dead.sort(key=lambda x: -x[2])
        for k, y, e in live[:per_side] + dead[:broken]:
            segs.append([k, y, e, y, typ])
    for typ, mask, arr, ok in (("TW", ph, h, lambda a, b: b < a), ("TU", pl, l, lambda a, b: b > a)):
        ks = np.where(mask)[0][-2:]
        if len(ks) == 2 and ok(arr[ks[0]], arr[ks[1]]):
            k1, k2 = int(ks[0]), int(ks[1])
            y1, y2 = float(arr[k1]), float(arr[k2])
            f = lambda x: y1 + (y2 - y1) / (k2 - k1) * (x - k1)
            end = N - 1
            for j in range(k2 + n, N):                     # bis zum Bruch per Schlusskurs
                if (typ == "TW" and c[j] > f(j)) or (typ == "TU" and c[j] < f(j)):
                    end = j
                    break
            if f(end) > 0:
                segs.append([k1, y1, end, float(f(end)), typ])
    # v56: lange Trendlinien über Jahre – logarithmisch durch die letzten zwei großen Tiefs (steigend) bzw. Hochs,
    # als Kette kurzer Stücke, damit sie auch im normalen Chart der Log-Linie folgen
    if n_major and N > 4 * n_major:
        wm = 2 * n_major + 1
        mh = (pd.Series(h) == pd.Series(h).rolling(wm, center=True).max()).values
        ml = (pd.Series(l) == pd.Series(l).rolling(wm, center=True).min()).values
        for typ, mask, arr, need_up in (("LU", ml, l, True), ("LW", mh, h, False)):
            ks = np.where(mask)[0][-2:]
            if len(ks) < 2 or arr[ks[0]] <= 0 or arr[ks[1]] <= 0 or (need_up and not arr[ks[1]] > arr[ks[0]]):
                continue
            k1, k2 = int(ks[0]), int(ks[1])
            a0, b0 = math.log(arr[k1]), (math.log(arr[k2]) - math.log(arr[k1])) / (k2 - k1)
            pts = np.unique(np.linspace(k1, N - 1, 25).astype(int))
            for x0, x1 in zip(pts[:-1], pts[1:]):
                segs.append([int(x0), float(math.exp(a0 + b0 * (x0 - k1))), int(x1), float(math.exp(a0 + b0 * (x1 - k1))), typ])
        # v62: vorläufiges Zyklustief – tiefster Kurs seit dem letzten Zyklushoch, noch nicht bestätigt (jünger als n_major
        # Kerzen); wandert mit, solange neue Tiefs kommen. Linie vom letzten bestätigten großen Tief dorthin, Typ "LUp".
        try:
            exp_t, h_t = cyc_expected()
            if t is not None and exp_t and time.time() >= exp_t - PROV_LEAD:
                iH = int(np.searchsorted(t, h_t))
                if iH < N - 1:
                    kp = iH + int(np.argmin(l[iH:]))
                    old = [int(k) for k in np.where(ml)[0] if k < iH and l[k] > 0]
                    if kp > N - 1 - n_major and old and l[kp] > 0:
                        k1 = old[-1]
                        a0, b0 = math.log(l[k1]), (math.log(l[kp]) - math.log(l[k1])) / max(1, kp - k1)
                        pts = np.unique(np.concatenate([np.linspace(k1, kp, 20).astype(int), [kp, N - 1]]))
                        for x0, x1 in zip(pts[:-1], pts[1:]):
                            segs.append([int(x0), float(math.exp(a0 + b0 * (x0 - k1))), int(x1), float(math.exp(a0 + b0 * (x1 - k1))), "LUp"])
        except Exception:
            pass
    return segs


def support_resistance(h, l, c, atr, n=5, keep=12):

    """Nächste Unterstützung und nächster Widerstand aus bestätigten Wendepunkten (n Kerzen links/rechts) und den
    Trendlinien durch die letzten zwei Tiefs bzw. Hochs. Nur Wendepunkte, die zum Zeitpunkt schon bestätigt waren.
    Ergebnis: Lage 0 (an der Unterstützung) … 1 (am Widerstand)."""
    N = len(c)
    pos, sup, res = np.full(N, np.nan), np.full(N, np.nan), np.full(N, np.nan)
    if N < 4 * n:
        return pos, sup, res
    w = 2 * n + 1
    hs, ls = pd.Series(h), pd.Series(l)
    ph = (hs == hs.rolling(w, center=True).max()).values
    pl = (ls == ls.rolling(w, center=True).min()).values
    piv_h, piv_l = [], []
    for i in range(N):
        k = i - n                       # Wendepunkt bei k ist ab Kerze i bestätigt
        if k >= n:
            if ph[k]:
                piv_h.append((k, h[k]))
                piv_h = piv_h[-keep:]
            if pl[k]:
                piv_l.append((k, l[k]))
                piv_l = piv_l[-keep:]
        if len(piv_h) + len(piv_l) < 3 or not np.isfinite(atr[i]):
            continue
        lv = [p for _, p in piv_h] + [p for _, p in piv_l]
        if len(piv_l) >= 2 and piv_l[-1][1] > piv_l[-2][1]:          # steigende Unterstützungslinie
            (k1, p1), (k2, p2) = piv_l[-2], piv_l[-1]
            lv.append(p2 + (p2 - p1) / (k2 - k1) * (i - k2))
        if len(piv_h) >= 2 and piv_h[-1][1] < piv_h[-2][1]:          # fallende Widerstandslinie
            (k1, p1), (k2, p2) = piv_h[-2], piv_h[-1]
            lv.append(p2 + (p2 - p1) / (k2 - k1) * (i - k2))
        lv = np.array(lv)
        below, above = lv[lv <= c[i]], lv[lv > c[i]]
        if len(below):
            sup[i] = below.max()
        if len(above):
            res[i] = above.min()
        ds = (c[i] - below.max()) / atr[i] if len(below) else 6.0
        dr = (above.min() - c[i]) / atr[i] if len(above) else 6.0
        pos[i] = ds / max(ds + dr, 1e-9)
    return pos, sup, res


def group_means(subs, weights):
    g = {}
    for grp in ("Lage", "Wende", "Markt", "Zyklus"):
        cols = [x for x in subs.columns if GROUP_OF.get(x) == grp]
        if not cols:
            g[grp] = np.full(len(subs), np.nan)
            continue
        w = np.array([weights.get(x, 1.0) for x in cols])
        part = subs[cols].values
        mask = ~np.isnan(part)
        with np.errstate(invalid="ignore", divide="ignore"):
            g[grp] = np.where(mask.any(axis=1), np.nansum(part * w, axis=1) / (mask * w).sum(axis=1), np.nan)
    return g


def with_groups(C, W):
    """Gruppen Lage/Wende/Markt/Zyklus – getrennt mit den Kauf- und den Verkaufs-Gewichten eines Modus.
    W = {"b": Kauf-Gewichte, "s": Verkaufs-Gewichte} (oder ein einzelnes Gewichts-Dict für beide)."""
    if "b" not in W:
        W = {"b": W, "s": W}
    gb, gs = group_means(C["subs"], W["b"]), group_means(C["subs"], W["s"])
    out = dict(C)
    for grp, k in (("Lage", "lage"), ("Wende", "wende"), ("Markt", "markt"), ("Zyklus", "zyklus")):
        out[k + "_b"], out[k + "_s"] = gb[grp], gs[grp]
        with np.errstate(invalid="ignore"):
            out[k] = np.where(np.isnan(gb[grp]), gs[grp], np.where(np.isnan(gs[grp]), gb[grp], (gb[grp] + gs[grp]) / 2))
    return out


def side_base(lage, markt, wende, cfg, zyk=None):
    """Richtung aus Lage (Technik) und Markt (Stimmung, Makro kurzfristig); im Langfrist-Modus zusätzlich mit Anteil wz
    aus der Langfrist-Gruppe (Makro-Liquidität und On-Chain) – der „3-Säulen-Ansatz“, Anteil wird kalibriert."""
    wm, wz = cfg["wm"], cfg.get("wz", 0.0)
    m = np.where(np.isnan(markt), lage, markt)
    z = np.zeros(len(lage)) if zyk is None or wz == 0 else np.where(np.isnan(zyk), 50.0, zyk) - 50
    with np.errstate(invalid="ignore"):
        d = ((lage - 50) + wm * (m - 50) + wz * z) / (1 + wm + wz) / 50
        turn = np.nan_to_num((wende - 50) / 50)
        gate = np.clip(cfg["gb"] + (1 - cfg["gb"]) * turn * np.sign(d), 0.05, 1.0)
    return d * gate


def apply_filters(base, C):
    """ADX: Signale gegen einen starken Trend (Kauf im starken Abwärtstrend, Verkauf im starken Aufwärtstrend) bis zur
    Hälfte abschwächen. Squeeze: in den ruhigsten 10 % der Phasen (enge Bollinger-Bänder) den Score um 30 % dämpfen."""
    adx, dd, bwp = C.get("adx"), C.get("didir"), C.get("bwp")
    with np.errstate(invalid="ignore"):
        if adx is not None:
            g = 1 - 0.5 * np.clip((np.nan_to_num(adx) - 30) / 20, 0, 1)
            opp = (np.sign(base) * dd) < 0
            base = np.where(opp, base * g, base)
        if bwp is not None:
            base = np.where(np.nan_to_num(bwp, nan=1.0) < 0.1, base * 0.7, base)
    return base


def combine(C, cfg, htf_base=None, mkt_base=None):
    """Score-Formel. Gibt (Basis ohne Filter, Rohwert) zurück, beide etwa -1..1.
    Kauf-Seite und Verkaufs-Seite werden mit eigenen Gewichten gerechnet. Verkäufe zählen erst voll, wenn der Trend
    bricht (Kurs unter dem 20er-EMA) – solange der Kurs darüber läuft, wird die Verkaufs-Seite mit „ts“ gedämpft."""
    with np.errstate(invalid="ignore"):
        bb = np.clip(side_base(C["lage_b"], C["markt_b"], C["wende_b"], cfg, C.get("zyklus_b")), 0, None)
        bs = np.clip(side_base(C["lage_s"], C["markt_s"], C["wende_s"], cfg, C.get("zyklus_s")), None, 0)
        tr = C.get("trend")
        if tr is not None:
            bs = bs * np.where(np.nan_to_num(tr) > 0, cfg.get("ts", 1.0), 1.0)
        base = np.nan_to_num(bb) + np.nan_to_num(bs)
        base[np.isnan(bb) & np.isnan(bs)] = np.nan
        base = apply_filters(base, C)
        f = np.ones(len(base))
        for kk, b in ((cfg["kh"], htf_base), (cfg["km"], mkt_base)):
            if b is not None and kk > 0:
                a = np.nan_to_num(np.tanh(3 * b)) * np.sign(base)
                f = f * np.clip(1 + 0.6 * kk * a, 0.25, 1.6)
    raw = base * f
    base = base.copy()
    base[:30] = np.nan
    raw[:30] = np.nan
    return base, raw


def to_score(raw, S, C=None, a0=0.6):
    """Score = Zeitpunkt × Stärke.
    Der kurzfristige Teil (Lage, Markt, Wende) bestimmt Richtung und Zeitpunkt. Wie weit der Score ausschlagen darf,
    bestimmt die Langfrist-Gruppe (für Käufe mit Kauf-, für Verkäufe mit Verkaufs-Gewichten): Ohne Rückenwind bleibt er
    bei normalen Wendepunkten gemäßigt (höchstens 50 ± 50·a0), nur bei extremer Langfrist-Bewertung geht er bis 0 bzw. 100."""
    d = raw * S
    t = np.tanh(d / 0.6 * 0.9)
    with np.errstate(invalid="ignore"):
        if C is not None:
            Lb = np.nan_to_num((C["zyklus_b"] - 50) / 50)
            Ls = np.nan_to_num((C["zyklus_s"] - 50) / 50)
            L = np.where(t >= 0, Lb, Ls)
        else:
            L = np.zeros(len(d))
        amp = a0 + (1 - a0) * np.clip(L * np.sign(t), 0, 1)
    return np.clip(50 + 50 * t * amp, 0, 100)


def htf_map(C_low, C_high):
    return np.searchsorted(C_high["ct"], C_low["ct"], side="right") - 1


def exact_index(src_t, t):
    pos = np.searchsorted(src_t, t)
    pos_c = np.clip(pos, 0, len(src_t) - 1)
    return np.where(np.asarray(src_t)[pos_c] == t, pos_c, -1)


def take(arr, idx):
    out = np.full(len(idx), np.nan)
    ok = idx >= 0
    out[ok] = arr[idx[ok]]
    return out


def pivot_idx(h, l, n):
    hs, ls = pd.Series(h), pd.Series(l)
    w = 2 * n + 1
    hi = (hs == hs.rolling(w, center=True).max()).fillna(False).values
    lo = (ls == ls.rolling(w, center=True).min()).fillna(False).values
    return np.where(hi)[0], np.where(lo)[0]


def signals(score):
    """Kauf: erster Eintritt in ≥80 je Runde. Verkauf: erster Eintritt in ≤30 / ≤20 / ≤10 je Runde.
    Eine neue Runde beginnt erst, wenn der Score wieder die Mitte (50) erreicht."""
    s = np.asarray(score, dtype=float)
    valid = ~np.isnan(s)
    sv = np.where(valid, s, 50.0)
    prev = np.r_[50.0, sv[:-1]]

    def first_in_round(enter, reset):
        idx = np.where(enter & valid)[0]
        rs = np.where(reset & valid)[0]
        out, last = [], -1
        for i in idx:
            if last < 0 or (np.searchsorted(rs, i) - np.searchsorted(rs, last + 1)) > 0:
                out.append(int(i))
                last = i
        return out

    buys = turn_signals(s, BUY_LEVEL, True, RESET_LEVEL)
    sells = [turn_signals(s, lv, False, RESET_LEVEL) for lv in SELL_LEVELS]
    return buys, sells


TURN = 3.0


def turn_signals(s, lv, up, reset, turn=TURN):
    """Signal an der Wende: Der Score war in der Zone (≥ lv bzw. ≤ lv) und dreht danach um mindestens `turn` Punkte
    von seinem Extrem zurück. Eine neue Runde beginnt erst, wenn der Score die Rücksetz-Stufe erreicht."""
    out, armed, ext = [], True, None
    for i, v in enumerate(s):
        if v != v:
            continue
        if not armed:
            if (v <= reset) if up else (v >= reset):
                armed, ext = True, None
            continue
        if ext is None:
            if (v >= lv) if up else (v <= lv):
                ext = v
            continue
        ext = max(ext, v) if up else min(ext, v)
        if (v <= ext - turn) if up else (v >= ext + turn):
            out.append(i)
            armed, ext = False, None
    return out


# ----------------------------------------------------------------- Kalibrierung
def nearness(sig_idx, piv_idx, n_total, N):
    """1 = Signal genau am echten Tief/Hoch, 0 = N Kerzen oder weiter entfernt."""
    out = []
    for i in sig_idx:
        if i >= n_total - N or not len(piv_idx):
            continue
        d = np.min(np.abs(piv_idx - i))
        out.append(max(0.0, 1 - d / N))
    return out


def evaluate(items, cfg, mode):
    N = MODES[mode]["pivN"]
    cache = {}
    raws = []
    for it in items:
        hb = mb = None
        if it["H"] is not None:
            k = id(it["H"])
            if k not in cache:
                cache[k] = combine(it["H"], cfg)[0]
            hb = take(cache[k], it["hidx"])
        if it["M"] is not None:
            k = id(it["M"])
            if k not in cache:
                cache[k] = combine(it["M"], cfg)[0]
            mb = take(cache[k], it["midx"])
        raws.append(combine(it["C"], cfg, hb, mb)[1])
    pool = np.concatenate([np.abs(r[it["train"]]) for r, it in zip(raws, items)])
    pool = pool[~np.isnan(pool)]
    q = np.quantile(pool, 1 - cfg["share"]) if len(pool) > 100 else 0.3
    S = float(np.clip(0.6 / max(q, 1e-6), 0.8, 6.0))
    res = {}
    for part in ("train", "test"):
        bn, sn, rets, lows, cbn, csn, miss = [], [], [], 0, [], [], []
        for r, it in zip(raws, items):
            sc = to_score(r, S, it["C"], cfg.get("a0", 0.6))
            mask = it[part]
            buys, sells = signals(np.where(mask, sc, np.nan))
            n = len(sc)
            bn += nearness(buys, it["lo"][N], n, N)
            sn += nearness(sells[0], it["hi"][N], n, N)
            lo_in = it["lo"][N]
            lows += int(np.sum(mask[lo_in])) if len(lo_in) else 0
            c = it["C"]["c"]
            rets += [c[i + STAT_HORIZON] / c[i] - 1 for i in buys if i + STAT_HORIZON < n]
            # Verkauf zu früh? Wie viel stieg der Kurs nach dem Verkauf noch (bis 3·N Kerzen)?
            miss += [max(0.0, float(np.max(c[i:i + 3 * N])) / c[i] - 1) for i in sells[0] if i + 3 * N < n]
            if "cyc" in it:
                clo, chi, NC = it["cyc"]
                clo_in, chi_in = clo[mask[clo]] if len(clo) else clo, chi[mask[chi]] if len(chi) else chi
                if len(clo_in):
                    cbn += nearness(buys, clo_in, n + NC, NC) or [0.0]
                if len(chi_in):
                    csn += nearness(sells[0] + sells[1] + sells[2], chi_in, n + NC, NC) or [0.0]
        nb = len(bn)
        # Ziel: Kaufsignale möglichst nah am echten Tief, möglichst wenige; Verkauf halb gewichtet
        obj = (np.mean(bn) if nb else 0) - 0.05 * nb / max(lows, 1) + 0.5 * (np.mean(sn) if sn else 0) \
            - 0.5 * (min(float(np.mean(miss)), 1.0) if miss else 0)
        if cbn or csn:   # Langfristig: zusätzlich Nähe zu den fest hinterlegten Bitcoin-Zyklus-Hochs/-Tiefs
            obj += 0.5 * (np.mean(cbn) if cbn else 0) + 0.25 * (np.mean(csn) if csn else 0)
        res[part] = {"n": nb, "near": float(np.mean(bn) * 100) if nb else 0,
                     "hit": float(np.mean(np.array(rets) > 0) * 100) if rets else 0,
                     "per_low": round(nb / max(lows, 1), 2), "obj": float(obj),
                     "cyc": float(np.mean(cbn) * 100) if cbn else None,
                     "miss": float(np.mean(miss) * 100) if miss else None}
    return S, res


def event_study(items, mode, base_weights):
    """Ereignisstudie: Wie standen die einzelnen Indikatoren direkt VOR großen Anstiegen bzw. Rückgängen?
    Nur Trainingsdaten. Indikatoren, die vorher zuverlässig richtig standen, bekommen mehr Gewicht."""
    H = 20 if mode == "short" else 30
    up, dn, allv = {}, {}, {}
    n_up = n_dn = 0
    for it in items:
        C = it["C"]
        c = C["c"]
        n = len(c)
        if n <= H + 50:
            continue
        fwd = np.full(n, np.nan)
        fwd[:-H] = c[H:] / c[:-H] - 1
        fwd[~it["train"]] = np.nan
        ok = ~np.isnan(fwd)
        if ok.sum() < 50:
            continue
        q_up, q_dn = np.nanquantile(fwd[ok], 0.9), np.nanquantile(fwd[ok], 0.1)

        def starts(cond):
            idx, last = [], -10 ** 9
            for i in np.where(cond)[0]:
                if i - last >= H:
                    idx.append(i)
                    last = i
            return np.array(idx, dtype=int)
        # Für die Messung zählen ALLE Kerzen vor einem großen Anstieg/Rückgang (oberstes/unterstes Zehntel). Würde man
        # nur den „Beginn“ jedes Anstiegs nehmen, wäre dieser Punkt mit Blick in die Zukunft ausgewählt und läge
        # automatisch an einem kleinen Tief – das würde Vorlauf vortäuschen.
        iu, idn = np.where(ok & (fwd >= q_up))[0], np.where(ok & (fwd <= q_dn))[0]
        n_up += len(starts(ok & (fwd >= q_up)))
        n_dn += len(starts(ok & (fwd <= q_dn)))
        for col in C["subs"].columns:
            if GROUP_OF.get(col) == "Zyklus":
                continue
            v = C["subs"][col].values
            up.setdefault(col, []).extend(v[iu].tolist())
            dn.setdefault(col, []).extend(v[idn].tolist())
            allv.setdefault(col, []).extend(v[np.where(ok)[0][::3]].tolist())
    # Getrennt für Kauf und Verkauf: Wie viel höher stand der Indikator vor großen Anstiegen als sonst (Kauf-Eignung),
    # wie viel tiefer vor großen Rückgängen (Verkaufs-Eignung)?
    seps, wb, ws = {}, dict(base_weights), dict(base_weights)
    for col in up:
        a, b, z = np.array(up[col], float), np.array(dn[col], float), np.array(allv.get(col, []), float)
        a, b, z = a[~np.isnan(a)], b[~np.isnan(b)], z[~np.isnan(z)]
        if len(a) < 10 or len(b) < 10 or len(z) < 50:
            continue
        sd = z.std() + 1e-9
        sb, ss = float((a.mean() - z.mean()) / sd), float((z.mean() - b.mean()) / sd)
        seps[col] = [round(sb, 3), round(ss, 3)]
        bw = base_weights.get(col, 1.0)
        wb[col] = round(bw * float(np.clip(1 + 4 * sb, 0.25, 2.5)), 3)
        ws[col] = round(bw * float(np.clip(1 + 4 * ss, 0.25, 2.5)), 3)
    weights = {"b": wb, "s": ws}
    log(f"Ereignisstudie {mode}: {n_up} Anstiege, {n_dn} Rückgänge; beste Kauf-Vorläufer: "
        + ", ".join(f"{k} {v[0]:+.2f}" for k, v in sorted(seps.items(), key=lambda x: -x[1][0])[:3])
        + "; beste Verkaufs-Vorläufer: " + ", ".join(f"{k} {v[1]:+.2f}" for k, v in sorted(seps.items(), key=lambda x: -x[1][1])[:3]))
    return weights, seps, {"up": n_up, "dn": n_dn, "H": H}


def calibrate(items, mode):
    t0 = time.time()
    M = MODES[mode]
    d_cfg = M["default"]
    S0, base_res = evaluate(items, d_cfg, mode)
    best = (d_cfg, S0, base_res)
    G = M["grid"]
    import itertools
    for wm, gb, kh, km, sh, a0, ts, wz in itertools.product(G["wm"], G["gb"], G["kh"], G["km"], G["share"], G["a0"], G["ts"],
                                                            G.get("wz", [0.0])):
        cfg = {"wm": wm, "gb": gb, "kh": kh, "km": km, "share": sh, "a0": a0, "ts": ts, "wz": wz}
        S, r = evaluate(items, cfg, mode)
        if r["train"]["n"] >= 15 and r["train"]["obj"] > best[2]["train"]["obj"]:
            best = (cfg, S, r)
    cfg, S, r = best
    use = r["test"]["n"] >= 8 and r["test"]["obj"] >= base_res["test"]["obj"]
    ch = (cfg, S, r) if use else (d_cfg, S0, base_res)
    log(f"Kalibrierung {mode} ({time.time() - t0:.0f}s): Test neu {r['test']} / Standard {base_res['test']} "
        f"-> {'neu' if use else 'Standard'}")
    return {"cfg": ch[0], "S": ch[1], "res": ch[2], "default": base_res, "adopted": bool(use)}


# ----------------------------------------------------------------- Mitgespeicherte Historien (wachsen von Lauf zu Lauf)
def pages_url(path):
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" not in repo:
        return None
    owner, name = repo.split("/", 1)
    base = (f"https://{owner.lower()}.github.io" if name.lower() == f"{owner.lower()}.github.io"
            else f"https://{owner.lower()}.github.io/{name}")
    return f"{base}/{path}"


def prev_json(path):
    """Datei aus dem letzten veröffentlichten Stand holen (GitHub Pages) – so wachsen Historien über die Läufe."""
    url = pages_url(path)
    if not url:
        return None
    try:
        return http_get(url, tries=2, timeout=40)
    except Exception:
        return None


def save_json(path, obj):
    full = os.path.join(OUT_DIR, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w") as f:
        json.dump(obj, f, separators=(",", ":"))


METRIC_START = "2021-12-01"       # ab hier gibt es das Binance-Futures-Kennzahlen-Archiv
METRIC_BUDGET = {"BTC": 60}       # Tages-Dateien je Lauf (BTC zuerst voll), andere Coins je 25
METRIC_COINS = 12
FILTERS = {"ADX (Trendstärke)", "Volatilität (Squeeze)"}   # nur Filter, kein eigener Anteil am Score
MIN_HIST_DAYS = 180               # so viel Historie braucht ein neuer Indikator, bevor er im Score zählt
YOUNG_DAYS = {}


def binance_metrics(sym, prev):
    """Open Interest und Long/Short-Verhältnisse (Top-Trader, alle Konten) als Stundenwerte.
    Quelle: das öffentliche Binance-Archiv (data.binance.vision, Tagesdateien seit Ende 2021) – je Lauf werden einige
    fehlende Tage nachgeladen, neueste zuerst; dazu die letzten 30 Tage live (falls die Futures-API erreichbar ist)."""
    pair = f"{sym}USDT"
    rows = {}
    if prev and prev.get("t"):
        for k, t in enumerate(prev["t"]):
            rows[int(t)] = [prev[f][k] for f in ("oi", "tt", "ls")]
    miss = set(prev.get("miss", [])) if prev else set()
    have = {t // 86400 for t in rows}
    d0 = int(pd.Timestamp(METRIC_START).timestamp()) // 86400
    d1 = int(time.time()) // 86400 - 1
    todo = [d for d in range(d1, d0 - 1, -1) if d not in have and str(d) not in miss]
    got = 0
    for d in todo[:METRIC_BUDGET.get(sym, 25)]:
        day = datetime.fromtimestamp(d * 86400, timezone.utc).strftime("%Y-%m-%d")
        url = f"https://data.binance.vision/data/futures/um/daily/metrics/{pair}/{pair}-metrics-{day}.zip"
        try:
            r = SESSION.get(url, timeout=30)
            if r.status_code == 404:
                if d < d1 - 2:
                    miss.add(str(d))
                continue
            r.raise_for_status()
            with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                df = pd.read_csv(z.open(z.namelist()[0]))
            df["h"] = to_epoch(df["create_time"]) // 3600 * 3600
            g = df.groupby("h").agg(oi=("sum_open_interest", "last"), tt=("sum_toptrader_long_short_ratio", "mean"),
                                    ls=("count_long_short_ratio", "mean"))
            for t, x in g.iterrows():
                rows[int(t)] = [float(x["oi"]), float(x["tt"]), float(x["ls"])]
            got += 1
        except Exception as e:
            if got == 0 and d == todo[0]:
                log(f"  Binance-Archiv {pair}: {e}")
            break
    # die jüngsten Stunden live von der Futures-API (fehlt im Archiv noch)
    try:
        base = "https://fapi.binance.com/futures/data/"
        p = {"symbol": pair, "period": "1h", "limit": 500}
        oi = {int(x["timestamp"]) // 1000: float(x["sumOpenInterest"]) for x in http_get(base + "openInterestHist", p, tries=1)}
        tt = {int(x["timestamp"]) // 1000: float(x["longShortRatio"]) for x in http_get(base + "topLongShortPositionRatio", p, tries=1)}
        ls = {int(x["timestamp"]) // 1000: float(x["longShortRatio"]) for x in http_get(base + "globalLongShortAccountRatio", p, tries=1)}
        for t in oi:
            if t not in rows and t in tt and t in ls:
                rows[t] = [oi[t], tt[t], ls[t]]
    except Exception:
        pass
    ts = sorted(rows)
    out = {"t": ts, "oi": [round(rows[t][0], 2) for t in ts], "tt": [round(rows[t][1], 4) for t in ts],
           "ls": [round(rows[t][2], 4) for t in ts], "miss": sorted(miss)}
    return out, got


def hyperliquid_snapshot(prev):
    """Netto-Positionierung der profitabelsten Hyperliquid-Trader je Coin (−1 … +1), einmal je Lauf gespeichert.
    Die Bestenliste (sehr groß) wird nur einmal am Tag neu geladen, die Positionen jede Stunde."""
    prev = prev or {}
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    addrs = prev.get("addrs") or []
    if prev.get("addr_day") != today or not addrs:
        try:
            lb = http_get("https://stats-data.hyperliquid.xyz/Mainnet/leaderboard", tries=2, timeout=120)
            rows = lb.get("leaderboardRows", lb) if isinstance(lb, dict) else lb
            cand = []
            for r in rows:
                perf = {w[0]: w[1] for w in r.get("windowPerformances", [])}
                m, a = perf.get("month", {}), perf.get("allTime", {})
                pnl_m, pnl_a, av = float(m.get("pnl", 0) or 0), float(a.get("pnl", 0) or 0), float(r.get("accountValue", 0) or 0)
                if pnl_a > 0 and pnl_m > 0 and av > 1e5:
                    cand.append((pnl_m, r.get("ethAddress")))
            addrs = [a for _, a in sorted(cand, reverse=True)[:40] if a]
            prev["addr_day"] = today
            log(f"Hyperliquid: {len(addrs)} Top-Trader ausgewählt")
        except Exception as e:
            log("Hyperliquid-Bestenliste nicht erreichbar:", e)
    long_, short_ = {}, {}
    for a in addrs:
        try:
            r = SESSION.post("https://api.hyperliquid.xyz/info", json={"type": "clearinghouseState", "user": a}, timeout=20)
            for ap in r.json().get("assetPositions", []):
                p = ap.get("position", {})
                szi, val = float(p.get("szi", 0) or 0), abs(float(p.get("positionValue", 0) or 0))
                coin = str(p.get("coin", "")).upper().lstrip("K") if str(p.get("coin", "")).startswith("k") else str(p.get("coin", "")).upper()
                (long_ if szi > 0 else short_)[coin] = (long_ if szi > 0 else short_).get(coin, 0) + val
            time.sleep(0.15)
        except Exception:
            continue
    hist = prev.get("h") or {"t": [], "net": {}}
    if long_ or short_:
        t = int(time.time()) // 3600 * 3600
        coins = set(long_) | set(short_)
        if not hist["t"] or hist["t"][-1] != t:
            hist["t"].append(t)
            for cn in set(hist["net"]) | coins:
                arr = hist["net"].setdefault(cn, [None] * (len(hist["t"]) - 1))
                L, S = long_.get(cn, 0), short_.get(cn, 0)
                arr.append(round((L - S) / (L + S), 3) if L + S > 0 else None)
    return {"addrs": addrs, "addr_day": prev.get("addr_day"), "h": hist}


def cot_weekly():
    """CFTC Traders in Financial Futures, Bitcoin an der CME: Netto-Position der Vermögensverwalter in % des OI."""
    d = http_get("https://publicreporting.cftc.gov/resource/gpe5-46if.json",
                 {"$where": "cftc_contract_market_code='133741'", "$order": "report_date_as_yyyy_mm_dd", "$limit": 5000},
                 tries=2, timeout=40)
    t = to_epoch(pd.Series([x["report_date_as_yyyy_mm_dd"][:10] for x in d])).values
    am = np.array([(float(x["asset_mgr_positions_long"]) - float(x["asset_mgr_positions_short"])) / max(float(x["open_interest_all"]), 1)
                   for x in d])
    return pd.Series(am, index=t)


def metric_scores(met, hl_net, sym):
    """Top-Trader-Indikatoren eines Coins als (verfügbar ab, Score, Rohwert, …)-Tupel, wie die Markt-Indikatoren."""
    out = {}
    if met and len(met.get("t", [])) > 200:
        t = np.array(met["t"], dtype="int64")
        tt, ls = np.log(np.array(met["tt"], float)), np.log(np.array(met["ls"], float))
        s_tt, s_ls = pd.Series(tt), pd.Series(ls)
        z = lambda x: (x - x.rolling(24 * 90, min_periods=24 * 14).mean()) / x.rolling(24 * 90, min_periods=24 * 14).std()
        dv = (z(s_tt) - z(s_ls)).rolling(6, min_periods=3).mean()
        out["Top-Trader (Binance)"] = (t + 3600, (50 + 50 * np.tanh(dv / 1.5)).values, dv.values,
                                       lambda v: "Top-Trader longer als die Masse" if v > 0.75 else
                                       "Top-Trader shorter als die Masse" if v < -0.75 else "ähnlich positioniert",
                                       lambda v: f"{v:+.1f} σ", np.exp(tt))
    if hl_net and sym in hl_net["net"]:
        t = np.array(hl_net["t"], dtype="int64")
        v = pd.Series([np.nan if x is None else x for x in hl_net["net"][sym]], dtype=float)
        if v.notna().sum() >= 3:
            out["Top-Trader (Hyperliquid)"] = (t + 3600, (50 + 45 * v).values, v.values,
                                               lambda x: "Top-Trader überwiegend long" if x > 0.3 else
                                               "Top-Trader überwiegend short" if x < -0.3 else "gemischt",
                                               lambda x: f"{x:+.2f}", v.values)
    return out


def anchored_vwap(h, l, c, v, n=10):
    """VWAP ab dem letzten bestätigten großen Tief bzw. Hoch (Wendepunkt mit n Kerzen links/rechts, erst n Kerzen
    später bekannt). Gibt (VWAP ab Tief, VWAP ab Hoch) je Kerze zurück."""
    N = len(c)
    tp = (h + l + c) / 3
    vv = np.nan_to_num(v.astype(float))
    pv = tp * vv
    w = 2 * n + 1
    hs, ls = pd.Series(h), pd.Series(l)
    ph = (hs == hs.rolling(w, center=True).max()).values
    pl = (ls == ls.rolling(w, center=True).min()).values
    cpv, cv = np.r_[0, np.cumsum(pv)], np.r_[0, np.cumsum(vv)]
    out_l, out_h = np.full(N, np.nan), np.full(N, np.nan)
    al = ah = None
    for i in range(N):
        k = i - n
        if k >= n:
            if pl[k] and (al is None or True):
                al = k
            if ph[k]:
                ah = k
        for a, out in ((al, out_l), (ah, out_h)):
            if a is not None:
                vol = cv[i + 1] - cv[a]
                out[i] = (cpv[i + 1] - cpv[a]) / vol if vol > 0 else tp[i]
    return out_l, out_h


def supply_score(e):
    """Token-Angebot: Wachstum der Umlaufmenge über 90 Tage (bzw. so lange wie gesammelt). Starkes Wachstum durch
    Freischaltungen (Unlocks) oder Inflation drückt den Kurs; schrumpfende Menge (Burn) hilft."""
    if not e or len(e.get("t", [])) < 15:          # erst ab gut 2 Wochen Historie aussagekräftig
        return {}
    t = np.array(e["t"], dtype="int64")
    c = pd.Series(e["c"], dtype=float)
    lag = min(90, len(c) - 1)
    g = (c / c.shift(lag) - 1) * (90 / max(lag, 1))
    sc = np.clip(60 - 240 * g, 0, 70)
    tot = e.get("tot")
    share = f" · {c.iloc[-1] / tot * 100:.0f} % der Gesamtmenge im Umlauf" if tot else ""
    return {"Token-Angebot": (t + 86400, sc.values, g.values,
                              lambda v: "Menge wächst stark (Unlocks/Inflation)" if v > 0.05 else "Menge schrumpft (Burn)"
                              if v < -0.005 else "Menge fast stabil",
                              lambda v, s=share: f"{v * 100:+.1f} % / 90 T{s}", g.values)}


def liquidation_zones(h, l, c, v, oi=None, W=100, last=1000):
    """Geschätzte Liquidations-Zonen: Jede Kerze der letzten W Kerzen gilt als Einstieg (Gewicht = Volumen oder
    Zuwachs des Open Interest). Liquidationen typischer Hebel (10×, 25×, 50×, 100×) liegen bei Longs 1/Hebel unter,
    bei Shorts 1/Hebel über dem Einstieg – solange der Kurs sie seitdem nicht erreicht hat.
    Ergebnis: Ungleichgewicht −1 (Liquidationen unten) … +1 (oben, Sog nach oben) und die stärkste Zone oben/unten."""
    N = len(c)
    imb, up_l, dn_l = np.full(N, np.nan), np.full(N, np.nan), np.full(N, np.nan)
    lev = np.array([10, 25, 50, 100.0])
    lw = np.array([0.35, 0.3, 0.2, 0.15])
    tp = (h + l + c) / 3
    w = np.nan_to_num(v.astype(float))
    if oi is not None:
        doi = np.r_[0, np.diff(oi)]
        ok = np.isfinite(doi)
        w = np.where(ok, np.clip(doi, 0, None) * tp + 0.1 * w * tp / max(np.nanmean(tp), 1e-9), w)
    bins = np.linspace(-0.15, 0.15, 61)
    for i in range(max(W, N - last), N):
        j0 = i - W + 1
        e, ww = tp[j0:i + 1], w[j0:i + 1]
        if ww.sum() <= 0:
            continue
        # tiefstes Tief / höchstes Hoch NACH dem Einstieg bis heute
        lo_after = np.minimum.accumulate(l[j0:i + 1][::-1])[::-1]
        hi_after = np.maximum.accumulate(h[j0:i + 1][::-1])[::-1]
        lo_after = np.r_[lo_after[1:], np.inf]
        hi_after = np.r_[hi_after[1:], -np.inf]
        L_lvl = e[:, None] * (1 - 1 / lev[None, :])
        S_lvl = e[:, None] * (1 + 1 / lev[None, :])
        wl = ww[:, None] * lw[None, :] / 2
        aL = lo_after[:, None] > L_lvl
        aS = hi_after[:, None] < S_lvl
        dL, dS = L_lvl / c[i] - 1, S_lvl / c[i] - 1
        mL, mS = aL & (dL > -0.15), aS & (dS < 0.15)
        B, A = (wl * mL).sum(), (wl * mS).sum()
        if A + B <= 0:
            continue
        imb[i] = (A - B) / (A + B)
        hist, edges = np.histogram(np.r_[dL[mL], dS[mS]], bins=bins, weights=np.r_[wl[mL], wl[mS]])
        mid = (edges[:-1] + edges[1:]) / 2
        if (mid > 0).any() and hist[mid > 0].max() > 0:
            up_l[i] = c[i] * (1 + mid[mid > 0][np.argmax(hist[mid > 0])])
        if (mid < 0).any() and hist[mid < 0].max() > 0:
            dn_l[i] = c[i] * (1 + mid[mid < 0][np.argmax(hist[mid < 0])])
    return imb, up_l, dn_l


def previous_calibration():
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" not in repo:
        return None
    owner, name = repo.split("/", 1)
    url = (f"https://{owner.lower()}.github.io/calib.json" if name.lower() == f"{owner.lower()}.github.io"
           else f"https://{owner.lower()}.github.io/{name}/calib.json")
    try:
        c = http_get(url, tries=1)
        age = time.time() - datetime.strptime(c["date"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
        if c.get("v") == CALIB_VERSION and age < CALIB_MAX_AGE_DAYS * 86400:
            log(f"Kalibrierung von {c['date']} wird weiterverwendet.")
            return c
    except Exception as e:
        log("Keine passende frühere Kalibrierung:", e)
    return None



def elliott_codes(y, thr):
    """Vereinfachte, kausale Elliott-Zählung. y = Log-Kurs, thr = Mindest-Umkehr (Log) je Kerze. Gibt (Code, Signal −1…+1) je Kerze."""
    n = len(y)
    code, sig = np.full(n, np.nan), np.full(n, np.nan)
    alts = []
    tev, seen = [], set()           # Kursziel-Ereignisse: (Kerze, Art ±3/±5/±7, Zone a, Zone b, Ungültig-Marke, Start-Kerze) – alles Log-Kurs
    PI = []                         # Kerze je Wendepunkt
    ei = 0
    piv = []                        # bestätigte Wendepunkte: (Log-Kurs, Typ +1 Hoch / −1 Tief)
    P = []                          # nur die Kurse der Wendepunkte
    d, ext = 0, y[0]
    def impulse(p, up):             # p = 6 Wendepunkte p0..p5 (Start, 1, 2, 3, 4, Ende 5) bzw. 5 Punkte bis Welle 4
        s = 1 if up else -1
        w1, w2 = s * (p[1] - p[0]), s * (p[1] - p[2])
        if w1 <= 0 or not (0.236 * w1 <= w2 <= 0.886 * w1): return False
        if len(p) < 4: return True
        w3 = s * (p[3] - p[2])
        if w3 <= w1 * 0.9: return False
        if len(p) < 5: return True
        w4 = s * (p[3] - p[4])
        if w4 <= 0 or w4 > 0.618 * w3 or s * (p[4] - p[1]) <= 0: return False
        if len(p) < 6: return True
        return s * (p[5] - p[4]) > 0
    for i in range(n):
        t = thr[i] if thr[i] == thr[i] and thr[i] > 0 else 0.05
        if d == 0:
            if y[i] - y[0] >= t: d, ext, ei = 1, y[i], i; piv.append((y[0], -1)); P.append(piv[-1][0]); PI.append(0)
            elif y[0] - y[i] >= t: d, ext, ei = -1, y[i], i; piv.append((y[0], 1)); P.append(piv[-1][0]); PI.append(0)
            continue
        if d == 1:
            if y[i] > ext: ext, ei = y[i], i
            elif ext - y[i] >= t: piv.append((ext, 1)); P.append(piv[-1][0]); PI.append(ei); d, ext, ei = -1, y[i], i
        else:
            if y[i] < ext: ext, ei = y[i], i
            elif y[i] - ext >= t: piv.append((ext, -1)); P.append(piv[-1][0]); PI.append(ei); d, ext, ei = 1, y[i], i
        cd, sg = 0, 0.0
        up_leg = d == 1                         # aktuelles (unbestätigtes) Bein läuft aufwärts
        if i == n - 1:                          # letzte Kerze: alle passenden Zählungen sammeln (Haupt- und Alternativ-Szenario)
            alts.extend(_ew_all(P, piv, y[i], up_leg, impulse))
        # Kursziele (Fibonacci) – je Zählung einmal, sobald sie erkennbar ist (nur bestätigte Wendepunkte, also ohne Rückblick)
        for up in (True, False):
            s = 1 if up else -1
            leg_with = up_leg == up
            if leg_with and len(P) >= 3 and piv[-3][1] == -s and impulse(P[-3:], up) and s * (y[i] - P[-2]) > 0 and (3 * s, PI[-1]) not in seen:
                seen.add((3 * s, PI[-1])); w1 = s * (P[-2] - P[-3])          # Welle 3 ≈ 1,0–1,618 × Welle 1 ab Ende Welle 2
                tev.append((i, 3 * s, P[-1] + s * w1, P[-1] + s * 1.618 * w1, P[-1], PI[-3]))
            if leg_with and len(P) >= 5 and piv[-5][1] == -s and impulse(P[-5:], up) and s * (y[i] - P[-1]) > 0 and (5 * s, PI[-1]) not in seen:
                seen.add((5 * s, PI[-1])); w1 = s * (P[-4] - P[-5])          # Welle 5 ≈ 0,618–1,0 × Welle 1 ab Ende Welle 4
                tev.append((i, 5 * s, P[-1] + s * 0.618 * w1, P[-1] + s * w1, P[-1], PI[-5]))
            if not leg_with and len(P) >= 6 and piv[-6][1] == -s and impulse(P[-6:], up) and (7 * s, PI[-1]) not in seen:
                seen.add((7 * s, PI[-1])); imp = s * (P[-1] - P[-6])          # Korrektur: Rücklauf 38,2–61,8 % des Impulses
                tev.append((i, 7 * s, P[-1] - s * 0.382 * imp, P[-1] - s * 0.618 * imp, P[-1], PI[-6]))
        for up in (True, False):
            s = 1 if up else -1
            leg_with = up_leg == up             # Bein in Richtung des Impulses
            # Welle 5 läuft: bestätigt p0..p4, aktuelles Bein = Welle 5
            if leg_with and len(P) >= 5 and piv[-5][1] == -s and impulse(P[-5:], up) and s * (y[i] - P[-1]) > 0:
                w1 = s * (P[-4] - P[-5]); prog = min(1.5, s * (y[i] - P[-1]) / max(w1, 1e-9))
                cd, sg = 5 * s, -s * (0.3 + 0.45 * min(1.0, prog)); break
            # Welle 3 läuft: bestätigt p0..p2, Kurs über Hoch von Welle 1
            if leg_with and len(P) >= 3 and piv[-3][1] == -s and impulse(P[-3:], up) and s * (y[i] - P[-2]) > 0:
                cd, sg = 3 * s, s * 0.6; break
            # Korrektur nach fertigem Impuls (p0..p5 bestätigt, ggf. schon A und B): Rücklauf ≥ 50 % des Impulses → Gegenrichtung
            for back in (6, 8):
                if not leg_with and len(P) >= back and piv[-back][1] == -s and impulse(P[-back:len(P) - back + 6], up):
                    a0, a5 = P[-back], P[len(P) - back + 5]
                    ret = s * (a5 - y[i]) / max(s * (a5 - a0), 1e-9)
                    if ret >= 0.5: cd, sg = 7 * s, s * min(0.8, 0.4 + 0.6 * (ret - 0.5)); break
            if cd: break
        code[i], sig[i] = cd, sg
    return code, sig, alts, tev


def _ew_all(P, piv, yi, up_leg, impulse):
    """Alle Zählungen, die an der letzten Kerze passen (für die Anzeige von Alternativ-Szenarien)."""
    out = []
    for up in (True, False):
        s = 1 if up else -1
        leg_with = up_leg == up
        if leg_with and len(P) >= 5 and piv[-5][1] == -s and impulse(P[-5:], up) and s * (yi - P[-1]) > 0:
            out.append(5 * s)
        if leg_with and len(P) >= 3 and piv[-3][1] == -s and impulse(P[-3:], up) and s * (yi - P[-2]) > 0:
            out.append(3 * s)
        for back in (6, 8):
            if not leg_with and len(P) >= back and piv[-back][1] == -s and impulse(P[-back:len(P) - back + 6], up):
                a0, a5 = P[-back], P[len(P) - back + 5]
                if s * (a5 - yi) / max(s * (a5 - a0), 1e-9) >= 0.5:
                    out.append(7 * s)
    return list(dict.fromkeys(out))


LEADLAG = {}


def lead_lag_table(loaded, n_lead=6, n_follow=25):
    """Läuft ein Coin einem anderen voraus? Korrelation der Rendite des Vorläufers (Kerze t) mit der Rendite des Folgers
    (Kerze t+lag), getrennt im Lernzeitraum (erste 70 %) und Prüfzeitraum (letzte 30 %). Zum Vergleich die Gleichlauf-Korrelation (lag 0)."""
    coins = [(m, fr) for m, s_, fr in loaded if not m.get("idx") and not m.get("stable")][:n_follow]
    out = {}
    for tf, lags in (("1h", (1, 2, 3, 6)), ("4h", (1, 2)), ("1d", (1, 2))):
        R = {}
        for m, fr in coins:
            d = fr.get(tf)
            if d is None or len(d) < 600:
                continue
            ser = pd.Series(d["c"].values.astype(float), index=d["t"].values)
            ser = ser[~ser.index.duplicated(keep="last")].tail(6000)
            R[m["sym"]] = np.log(ser).diff()
        if len(R) < 3:
            continue
        rows = []
        leaders = list(R)[:n_lead]
        for a in leaders:
            for b in R:
                if a == b:
                    continue
                j = pd.concat([R[a], R[b]], axis=1, join="inner").dropna()
                if len(j) < 600:
                    continue
                x, y = j.iloc[:, 0].values, j.iloc[:, 1].values
                n = len(x); cut = int(n * 0.7)
                c0 = float(np.corrcoef(x, y)[0, 1])
                best = None
                for lag in lags:
                    xl, yl = x[:-lag], y[lag:]
                    k = cut - lag
                    if k < 300 or len(xl) - k < 150:
                        continue
                    cl = float(np.corrcoef(xl[:k], yl[:k])[0, 1]); ct = float(np.corrcoef(xl[k:], yl[k:])[0, 1])
                    if not (np.isfinite(cl) and np.isfinite(ct)):
                        continue
                    if best is None or abs(cl) > abs(best[1]):
                        best = (lag, cl, ct, len(xl) - k)
                if best and abs(best[1]) >= 0.03:
                    rows.append([a, b, best[0], round(best[1], 3), round(best[2], 3), round(c0, 3), int(best[3])])
        rows.sort(key=lambda r: -(r[4] if r[3] > 0 else -r[4]))
        out[tf] = rows[:60]
    return out

LIVE_RANK, LIVE_TFS, LIVE_ROWS = 20, ("4h", "1d", "1w"), []


def live_log(doc, rows):
    """Live-Protokoll: Score jeder abgeschlossenen Kerze so speichern, wie er zum Zeitpunkt des Laufs berechnet wurde.
    Später lässt sich damit ehrlich prüfen, was nach Kauf-/Verkaufszonen tatsächlich passierte (kein Rückblick möglich)."""
    doc = doc if isinstance(doc, dict) and doc.get("v") == 1 else {"v": 1, "start": int(time.time()), "e": {}}
    for sym, tf, t, z, zl, px in rows:
        if z is None:
            continue
        L = doc["e"].setdefault(sym, {}).setdefault(tf, [])
        if L and L[-1][0] >= t:
            continue
        L.append([t, z, zl, px, int(time.time())])
    return doc


RP_STATS = []
RP_TOP = []     # v62: [Zeit Zyklushoch, erwartetes Vielfaches (damals bekannt), tatsächliches Vielfaches, Kurs] – letzte Zeile = heute


def rf_rates():
    """Risikofreier Zins: Durchschnittszins der US-Staatsanleihen mit kurzer Laufzeit (Treasury Bills), monatlich, US-Finanzministerium.
    Wert gilt ab dem Monatsende, an dem er veröffentlicht wurde (also erst danach bekannt). Ergebnis: [[Zeit, % p. a.], …]."""
    try:
        d = http_get("https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v2/accounting/od/avg_interest_rates",
                     {"filter": "security_desc:eq:Treasury Bills", "fields": "record_date,avg_interest_rate_amt", "sort": "record_date",
                      "page[size]": 1000}, tries=2, timeout=60)
        out = [[int(pd.Timestamp(r["record_date"]).timestamp()), float(r["avg_interest_rate_amt"])]
               for r in d.get("data", []) if r.get("avg_interest_rate_amt") not in (None, "", "null")]
        if len(out) > 12:
            save_json("data/rf.json", out)
            return out
    except Exception as e:
        log(f"Zins (Treasury Bills): {e}")
    old = prev_json("data/rf.json")
    if old:
        save_json("data/rf.json", old)
    return old or []


def tf_of(df):
    """Zeitrahmen aus dem Kerzenabstand (für die Muster-Gewichte der Langzeit-Auswertung)."""
    try:
        dt = float(np.median(np.diff(df["t"].values[-200:])))
        return min(TF_SEC, key=lambda k: abs(math.log(max(dt, 1) / TF_SEC[k])))
    except Exception:
        return None


def components(df, macro, dom=None, oi=None, liq=False, lead=None):
    """Alle Teil-Scores einer Kerzenreihe + Gruppen (Lage, Wende, Markt)."""
    o, h, l, c, v = df["o"], df["h"], df["l"], df["c"], df["v"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = rma(tr, 14).replace(0, np.nan)
    rng = (h - l).replace(0, np.nan)
    delta = c.diff()
    rs = rma(delta.clip(lower=0), 14) / rma((-delta).clip(lower=0), 14).replace(0, np.nan)
    rsi = (100 - 100 / (1 + rs)).fillna(100).where(rma(delta.abs(), 14).notna())
    rmin, rmax = rsi.rolling(14).min(), rsi.rolling(14).max()
    stoch = (((rsi - rmin) / (rmax - rmin).replace(0, np.nan)).fillna(0.5) * 100).where(rmin.notna())
    k = sma(stoch, 3)
    d = sma(k, 3)
    hh14, ll14 = h.rolling(14).max(), l.rolling(14).min()
    wr = -100 * (hh14 - c) / (hh14 - ll14).replace(0, np.nan)
    tp = (h + l + c) / 3
    cci = (tp - sma(tp, 20)) / (0.015 * rolling_mad(tp, 20).replace(0, np.nan))
    mf = tp * v
    pos = mf.where(tp > tp.shift(), 0.0).rolling(14).sum()
    neg = mf.where(tp < tp.shift(), 0.0).rolling(14).sum()
    mfi = (100 - 100 / (1 + pos / neg.replace(0, np.nan))).fillna(100).where(pos.notna())
    bb_std = c.rolling(20).std(ddof=0)
    pctb = (c - (sma(c, 20) - 2 * bb_std)) / (4 * bb_std).replace(0, np.nan)
    z50 = (c - ema(c, 50)) / atr
    z200 = (c - sma(c, 200)) / atr
    hh100, ll100 = h.rolling(100, min_periods=50).max(), l.rolling(100, min_periods=50).min()
    rpos = (c - ll100) / (hh100 - ll100).replace(0, np.nan)
    hh300, ll300 = h.rolling(300, min_periods=120).max(), l.rolling(300, min_periods=120).min()
    rpos3 = (c - ll300) / (hh300 - ll300).replace(0, np.nan)
    sr, sr_sup, sr_res = support_resistance(h.values, l.values, c.values, atr.values)
    try:
        _tf = tf_of(df)
        srl_ = sr_lines(h.values.astype(float), l.values.astype(float), c.values.astype(float),
                        n_major=max(3, round(120 * 86400 / TF_SEC[_tf])) if _tf else None, t=df["t"].values.astype(float))
    except Exception as e:
        log(f"Linien: {e}"); srl_ = []
    try:
        ms_v, ms_desc, ms_ev = market_structure(h.values, l.values, c.values, atr.values)
        fb_v, fb_r, fb_lv = fib_retracement(h.values, l.values, c.values, atr.values)
        rn_v, rn_d, rn_l = round_numbers(c.values, atr.values)
    except Exception as e:
        log(f"Struktur/Fibonacci/Runde Zahlen: {e}"); NNn = len(c)
        ms_v, ms_desc, ms_ev = np.full(NNn, np.nan), [""] * NNn, []
        fb_v, fb_r, fb_lv = np.full(NNn, np.nan), np.full(NNn, np.nan), [None] * NNn
        rn_v, rn_d, rn_l = np.zeros(NNn), np.full(NNn, np.nan), np.full(NNn, np.nan)
    _fl = fb_lv[-1]
    _de = lambda p: (f"{p:,.0f}".replace(",", ".") if abs(p) >= 1000 else f"{p:.4g}".replace(".", ","))
    fib_txt = (lambda x, L=_fl: (f"{x * 100:.0f} % zurück" + (f" (Schub {_de(L[0])} → {_de(L[1])})" if L else "")) if np.isfinite(x) else "kein großer Schub")
    _rl = rn_l[-1]
    rsv = rsi.values.astype(float)
    rpv, _, _, rp_ev, rp_desc = chart_patterns(rsv, rsv, rsv, pd.Series(rsv).diff().abs().rolling(14).mean().values * 2.5)
    # Linien an den Kerzenkörpern statt an den Dochten: oberes Ende = max(Eröffnung, Schluss), unteres = min(…)
    body_hi = np.maximum(o.values.astype(float), c.values.astype(float)) if o is not None else h.values.astype(float)
    body_lo = np.minimum(o.values.astype(float), c.values.astype(float)) if o is not None else l.values.astype(float)
    pv, p_up, p_lo, p_ev, p_desc = chart_patterns(body_hi, body_lo, c.values.astype(float), atr.values, t=df["t"].values, tf=tf_of(df))
    p_alt, p_open = list(getattr(chart_patterns, "last_alt", [])), list(getattr(chart_patterns, "last_open", []))
    macd = ema(c, 12) - ema(c, 26)
    hist = macd - ema(macd, 9)
    hist_turn = (hist - hist.shift(2)) / (0.15 * atr)
    n = 14
    lo_now, lo_prev = l.rolling(n).min(), l.shift(n).rolling(n).min()
    hi_now, hi_prev = h.rolling(n).max(), h.shift(n).rolling(n).max()
    r_lo_now, r_lo_prev = rsi.rolling(n).min(), rsi.shift(n).rolling(n).min()
    r_hi_now, r_hi_prev = rsi.rolling(n).max(), rsi.shift(n).rolling(n).max()
    bull = ((lo_now < lo_prev) & (r_lo_now > r_lo_prev)) * ((r_lo_now - r_lo_prev) / 8).clip(0, 1)
    bear = ((hi_now > hi_prev) & (r_hi_now < r_hi_prev)) * ((r_hi_prev - r_hi_now) / 8).clip(0, 1)
    div = (50 + 45 * bull.fillna(0) - 45 * bear.fillna(0)).where(r_lo_prev.notna())
    rsi_mom = rsi - rsi.shift(3)
    vr = v / sma(v, 20).replace(0, np.nan)
    body = ((c - o) / rng).fillna(0)
    climax = 50 - 50 * np.tanh(1.5 * (vr - 1.3).clip(lower=0)) * body
    wick = (((np.minimum(o, c) - l) - (h - np.maximum(o, c))) / rng).fillna(0).rolling(2).mean()
    try:
        cdl_v, cdl_ev, cdl_desc = candle_patterns(o.values, h.values, l.values, c.values, atr.values, t=df["t"].values, tf=tf_of(df))
    except Exception as e:
        log(f"Kerzenmuster: {e}"); cdl_v, cdl_ev, cdl_desc = np.zeros(len(c)), [], [""] * len(c)
    bounce = ((c - l.rolling(6).min()) - (h.rolling(6).max() - c)) / atr

    def approach(fast, slow):
        """+1 = schneller Durchschnitt nähert sich von unten (bullisches Kreuz naht), -1 = von oben (bärisch)."""
        g = (fast - slow) / slow
        dg = (g - g.shift(5)) / 5
        with np.errstate(invalid="ignore", divide="ignore"):
            eta = -g / dg.replace(0, np.nan)
        conv = (np.sign(g) != np.sign(dg)) & eta.notna() & (eta >= 0)
        s = np.where(conv, -np.sign(g) * np.exp(-eta.clip(lower=0) / 20), 0.0)
        crossed = np.sign(g) != np.sign(g.shift(5))           # gerade gekreuzt
        s = np.where(crossed & g.notna() & g.shift(5).notna(), np.sign(g) * 0.8, s)
        return pd.Series(s).where(g.notna() & dg.notna())
    cross = pd.concat([approach(ema(c, 20), sma(c, 50)), approach(sma(c, 50), sma(c, 200))], axis=1).mean(axis=1)

    f1 = lambda x: f"{x:.1f}"
    # Name -> (Teil-Score, Rohwert, Wert-Format, Erklärung)
    ind = {
        "RSI (14)": (lin(rsi, 25, 75), rsi, f1,
                     lambda x: "überverkauft" if x < 30 else "überkauft" if x > 70 else "neutral"),
        "Bollinger %B": (lin(pctb, 0, 1), pctb, lambda x: f"{x:.2f}",
                         lambda x: "unteres Band" if x < 0.1 else "oberes Band" if x > 0.9 else "innerhalb"),
        "Abstand EMA 50": (lin(z50, -5, 5), z50, lambda x: f"{x:.1f} ATR",
                           lambda x: "weit darunter" if x < -2.5 else "weit darüber" if x > 2.5 else "nahe dran"),
        "Abstand SMA 200": (lin(z200, -12, 12), z200, lambda x: f"{x:.1f} ATR",
                            lambda x: "deutlich darunter" if x < -5 else "deutlich darüber" if x > 5 else "nahe dran"),
        "Lage in 100-Kerzen-Spanne": (lin(rpos, 0, 1), rpos, lambda x: f"{x * 100:.0f} %",
                                      lambda x: "nahe Tief" if x < 0.15 else "nahe Hoch" if x > 0.85 else "Mitte"),
        "Lage in 300-Kerzen-Spanne": (lin(rpos3, 0, 1), rpos3, lambda x: f"{x * 100:.0f} %",
                                      lambda x: "nahe Langzeit-Tief" if x < 0.15 else "nahe Langzeit-Hoch" if x > 0.85 else "Mitte"),
        "Muster im RSI": (pd.Series(50 + 45 * rpv), pd.Series(rpv), lambda x, d=rp_desc[-1]: d or "kein Muster",
                          lambda x: "bullisches Muster im RSI" if x > 0.2 else "bärisches Muster im RSI" if x < -0.2 else "kein klares Muster"),
        "Chartmuster": (pd.Series(50 + 45 * pv), pd.Series(pv), lambda x, d=p_desc[-1]: d or "kein Muster",
                        lambda x: "bullisches Muster" if x > 0.2 else "bärisches Muster" if x < -0.2 else "kein klares Muster"),
        "Unterstützung/Widerstand": (lin(pd.Series(sr), 0.1, 0.9), pd.Series(sr), lambda x: f"{x * 100:.0f} %",
                                     lambda x: "an Unterstützung" if x < 0.2 else "an Widerstand" if x > 0.8 else "dazwischen"),
        "MACD dreht": (tanh_score(hist_turn), hist_turn, lambda x: f"{x:+.2f}",
                       lambda x: "dreht nach oben" if x > 0.3 else "dreht nach unten" if x < -0.3 else "flach"),
        "RSI-Divergenz": (div, div, lambda x: f"{x:.0f}",
                          lambda x: "bullische Divergenz" if x > 60 else "bärische Divergenz" if x < 40 else "keine"),
        "Stoch-RSI Kreuzung": (tanh_score((k - d) / 10), k - d, f1,
                               lambda x: "K kreuzt hoch" if x > 2 else "K kreuzt runter" if x < -2 else "neutral"),
        "RSI-Schwung (3)": (tanh_score(rsi_mom / 8), rsi_mom, f1,
                            lambda x: "RSI steigt" if x > 2 else "RSI fällt" if x < -2 else "seitwärts"),
        "Erholung vom Tief": (tanh_score(bounce / 2), bounce, lambda x: f"{x:.1f} ATR",
                              lambda x: "hebt vom Tief ab" if x > 1 else "rutscht vom Hoch ab" if x < -1 else "unentschieden"),
        "Volumen-Klimax": (climax, vr * np.sign(body), lambda x: f"{abs(x):.1f}×",
                           lambda x: "Ausverkauf mit Volumen" if x < -1.5 else "Kaufrausch mit Volumen" if x > 1.5 else "normal"),
        "Kreuz naht": (50 + 50 * cross, cross, lambda x: f"{x:+.2f}",
                       lambda x: "bullisches Kreuz naht" if x > 0.3 else "bärisches Kreuz naht" if x < -0.3 else "kein Kreuz in Sicht"),
        "Marktstruktur": (pd.Series(50 + 45 * ms_v), pd.Series(ms_v), lambda x, d=ms_desc[-1]: d or "–",
                          lambda x: "Aufwärtsstruktur/Bruch nach oben" if x > 0.2 else "Abwärtsstruktur/Bruch nach unten" if x < -0.2 else "neutral"),
        "Fibonacci": (pd.Series(50 + 45 * fb_v), pd.Series(fb_r), fib_txt,
                      lambda x: "in der Rücksetzer-Zone 50–78,6 %" if np.isfinite(x) and 0.5 <= x <= 0.786 else "außerhalb der Zone"),
        "Runde Zahlen": (pd.Series(50 + 45 * rn_v), pd.Series(rn_d), lambda x, q=_rl: f"{x:+.1f} ATR von {_de(q)}".replace(".", ",", 1) if np.isfinite(x) and np.isfinite(q) else "–",
                         lambda x: "knapp über runder Marke" if np.isfinite(x) and 0 <= x <= 1.5 else "knapp unter runder Marke" if np.isfinite(x) and -1.5 <= x < 0 else "weit weg"),
        "Kerzenmuster": ((50 + 50 * np.tanh(1.2 * pd.Series(cdl_v))).clip(0, 100), pd.Series(cdl_v), lambda x, d=cdl_desc[-1]: d or "kein Muster",
                         lambda x: "Kaufmuster" if x > 0.2 else "Verkaufsmuster" if x < -0.2 else "kein klares Muster"),
    }
    dt_c = float(np.median(np.diff(df["t"].values))) if len(df) > 2 else 86400.0
    has_vol = float(np.nansum(v.values)) > 0
    if has_vol:
        ind["MFI (Geld-Fluss)"] = (lin(mfi, 20, 80), mfi, f1,
                                   lambda x: "viel Geld abgeflossen (Kauf)" if x < 20 else "überhitzt (Verkauf)" if x > 80 else "neutral")
        # OBV gegen Kurs: Volumen-Zufluss stärker als die Kursbewegung = Käufer sammeln
        obv = (np.sign(c.diff()).fillna(0) * v).cumsum()
        dob = (obv - obv.shift(20)) / (sma(v, 20) * 20).replace(0, np.nan)
        pm20 = (c - c.shift(20)) / (atr * np.sqrt(20))
        zo = (dob - dob.rolling(200, min_periods=60).mean()) / dob.rolling(200, min_periods=60).std()
        zp2 = (pm20 - pm20.rolling(200, min_periods=60).mean()) / pm20.rolling(200, min_periods=60).std()
        odiv = zo - zp2
        ind["OBV-Divergenz"] = (tanh_score(odiv / 1.5), odiv, lambda x: f"{x:+.1f}",
                                lambda x: "Volumen stärker als der Kurs (bullisch)" if x > 1 else
                                "Volumen schwächer als der Kurs (bärisch)" if x < -1 else "im Gleichlauf")
    # SuperTrend (10 Kerzen, 3 × ATR)
    hl2 = ((h + l) / 2).values.astype(float)
    a10 = rma(tr, 10).values.astype(float)
    cv = c.values.astype(float)
    ub, lb = hl2 + 3 * a10, hl2 - 3 * a10
    fu, fl = ub.copy(), lb.copy()
    st_dir = np.full(len(cv), np.nan)
    st_line = np.full(len(cv), np.nan)
    since = np.zeros(len(cv))
    d0, k0 = 0, 0
    for i in range(1, len(cv)):
        if np.isnan(a10[i]) or np.isnan(a10[i - 1]):
            continue
        fu[i] = ub[i] if (ub[i] < fu[i - 1] or cv[i - 1] > fu[i - 1]) else fu[i - 1]
        fl[i] = lb[i] if (lb[i] > fl[i - 1] or cv[i - 1] < fl[i - 1]) else fl[i - 1]
        nd = 1 if cv[i] > fu[i - 1] else -1 if cv[i] < fl[i - 1] else (d0 or 1)
        k0 = 0 if nd != d0 else k0 + 1
        d0 = nd
        st_dir[i] = nd
        since[i] = k0
        st_line[i] = fl[i] if nd > 0 else fu[i]
    stv = st_dir * (0.55 + 0.45 * np.exp(-since / 10))
    ind["SuperTrend"] = (pd.Series(50 + 45 * stv), pd.Series(stv), lambda x: f"{x:+.2f}",
                         lambda x: "Aufwärtstrend" + (" (frisch gedreht)" if x > 0.8 else "") if x > 0 else
                         "Abwärtstrend" + (" (frisch gedreht)" if x < -0.8 else "") if x < 0 else "–")
    # Bull Market Support Band: 20-Wochen-SMA und 21-Wochen-EMA (auf jeden Zeitrahmen umgerechnet)
    n_s, n_e = max(3, int(round(140 * 86400 / dt_c))), max(3, int(round(147 * 86400 / dt_c)))
    bm_s = bm_e = None
    if len(c) > n_s * 1.2:
        bm_s, bm_e = sma(c, n_s), ema(c, n_e)
        mid = (bm_s + bm_e) / 2
        dist = c / mid - 1
        ind["Bull Market Support Band"] = (lin(dist, -0.15, 0.5), dist, lambda x: f"{x * 100:+.0f} %",
                                           lambda x: "unter dem Band (günstig)" if x < -0.03 else "weit darüber (überhitzt)"
                                           if x > 0.35 else "am Band" if x < 0.08 else "über dem Band (Bullenmarkt)")
    # Prognose-Kanal ohne Rückblick: lineare Regression des Log-Kurses über die letzten 100 Kerzen, Kanal = ±2 Standardabweichungen.
    # „Kanal-Abstand“: wie weit der Kurs von der Mitte entfernt ist (weit unten = günstig). „Kanal-Ausbruch“: Schluss außerhalb des Kanals
    # (Ausbruch nach oben = Kaufsignal im Sinne der Trendfortsetzung) – die Trefferquoten zeigen, welche Lesart stimmt.
    NW = 100
    if len(c) > NW + 20:
        y = np.log(np.maximum(c.values.astype(float), 1e-12))
        idx = np.arange(len(y), dtype=float)
        cs = lambda a: np.concatenate([[0.0], np.cumsum(a)])
        Sy, Sxy, Syy = cs(y), cs(idx * y), cs(y * y)
        kx = np.arange(NW, dtype=float); sx, sxx = kx.sum(), (kx * kx).sum(); den = NW * sxx - sx * sx
        ch_z = np.full(len(y), np.nan); ch_mid = np.full(len(y), np.nan); ch_sd = np.full(len(y), np.nan)
        for i in range(NW - 1, len(y)):
            a0 = i - NW + 1
            sy = Sy[i + 1] - Sy[a0]; sxy = (Sxy[i + 1] - Sxy[a0]) - a0 * sy; syy = Syy[i + 1] - Syy[a0]
            b = (NW * sxy - sx * sy) / den; a = (sy - b * sx) / NW
            # Rest-Streuung: Σ(y - a - b x)² = Syy - 2a Sy - 2b Sxy + N a² + 2ab Sx + b² Sxx
            rss = syy - 2 * a * sy - 2 * b * sxy + NW * a * a + 2 * a * b * sx + b * b * sxx
            sd = np.sqrt(max(rss, 0) / (NW - 2))
            mid = a + b * (NW - 1)
            ch_mid[i], ch_sd[i] = mid, sd
            ch_z[i] = (y[i] - mid) / sd if sd > 0 else np.nan
        zS = pd.Series(ch_z)
        ind["Kanal-Abstand"] = (lin(zS, -2.0, 2.0), zS, lambda x: f"{x:+.1f} σ",
                                lambda x: "weit unter der Kanal-Mitte (günstig)" if x < -1.5 else "weit über der Mitte (teuer)" if x > 1.5 else "nahe der Mitte")
        brk = np.where(ch_z > 2, np.minimum(1, (ch_z - 2) + 0.6), np.where(ch_z < -2, -np.minimum(1, (-ch_z - 2) + 0.6), 0.0))
        brk[~np.isfinite(ch_z)] = np.nan
        brkS = pd.Series(brk).rolling(3, min_periods=1).apply(lambda w: w[np.argmax(np.abs(w))], raw=True)
        ind["Kanal-Ausbruch"] = (50 + 45 * brkS, brkS, lambda x: f"{x:+.2f}",
                                 lambda x: "Ausbruch nach oben" if x > 0.3 else "Ausbruch nach unten" if x < -0.3 else "im Kanal")
        ch_up, ch_lo = np.exp(ch_mid + 2 * ch_sd), np.exp(ch_mid - 2 * ch_sd)
    else:
        ch_up = ch_lo = None
    # Elliott-Wellen (vereinfacht, ohne Rückblick): Zickzack-Wendepunkte (Umkehr ≥ 3 ATR, erst bestätigt, wenn sie feststehen),
    # dann Grundregeln prüfen: Welle 2 hält über dem Start, Welle 3 länger als Welle 1, Welle 4 überlappt Welle 1 nicht.
    # Codes: +3 = Welle 3 aufwärts läuft (Kauf), +5 = Welle 5 aufwärts (Ende naht → Verkauf), +7 = Korrektur nach Aufwärts-Impuls weit gelaufen (Kauf);
    # negative Codes spiegelbildlich für Abwärts-Impulse.
    ewt, ew_ov = [], None
    if len(c) > 120:
        # drei Zeitebenen (Wellengrade): Wendepunkte ab 3, 6 und 12 ATR; größere Grade zählen stärker
        EWT = {3: "Welle 3 aufwärts läuft", 5: "Welle 5 aufwärts – Ende naht", 7: "Korrektur nach Aufwärts-Impuls weit gelaufen",
               -3: "Welle 3 abwärts läuft", -5: "Welle 5 abwärts – Ende naht", -7: "Gegenbewegung nach Abwärts-Impuls weit gelaufen", 0: "keine klare Zählung"}
        ylog = np.log(np.maximum(c.values.astype(float), 1e-12))
        degs = [(k, w, elliott_codes(ylog, (k * atr / c).values)) for k, w in ((3, 0.3), (6, 0.35), (12, 0.35))]
        # Kursziele auswerten: erreicht (Kurs berührt die nähere Zonengrenze), ungültig (Kurs fällt hinter die Marke zurück),
        # Zeit abgelaufen (nach 2 × Länge der Zählung, 20–300 Kerzen) oder noch offen
        hv, lv_, NN = h.values.astype(float), l.values.astype(float), len(c)
        ewt, za, zb, zd = [], np.full(NN, np.nan), np.full(NN, np.nan), np.zeros(NN)
        for k, _, ev in degs:
            for (i0, kind, a_, b_, inv, st) in ev[3]:
                dirn = (1 if kind > 0 else -1) * (-1 if abs(kind) == 7 else 1)
                near = math.exp(min(a_, b_) if dirn > 0 else max(a_, b_)); iv = math.exp(inv)
                H = int(min(300, max(20, 2 * (i0 - st)))); res, qe = -2, NN - 1
                for q in range(i0 + 1, min(NN, i0 + H + 1)):
                    if (lv_[q] < iv) if dirn > 0 else (hv[q] > iv):
                        res, qe = 0, q; break
                    if (hv[q] >= near) if dirn > 0 else (lv_[q] <= near):
                        res, qe = 1, q; break
                else:
                    if i0 + H < NN:
                        res, qe = -1, i0 + H
                ewt.append((int(i0), int(k), int(kind), math.exp(a_), math.exp(b_), iv, int(res), int(qe), int(st)))
                if k >= zd[i0]:          # Zone im Chart: größter Wellengrad gewinnt
                    end = qe if res != -2 else NN - 1
                    zz = slice(i0, end + 1); za[zz] = math.exp(a_); zb[zz] = math.exp(b_); zd[zz] = k
        ewt.sort()
        ew_ov = {"Ziel A": za, "Ziel B": zb}
        ew_sig = pd.Series(sum(w * np.nan_to_num(ev[1]) for _, w, ev in degs))
        ew_sig[np.isnan(degs[0][2][1])] = np.nan
        # Code: der Grad mit dem stärksten Beitrag
        contrib = np.vstack([w * np.abs(np.nan_to_num(ev[1])) for _, w, ev in degs])
        pick = contrib.argmax(axis=0)
        ew_code = pd.Series(np.choose(pick, [np.nan_to_num(ev[0]) for _, _, ev in degs]).astype(float))
        ew_code[np.isnan(degs[0][2][0])] = np.nan
        GN = {3: "klein", 6: "mittel", 12: "groß"}
        ew_txt = " · ".join(f"{GN[k]}: " + (" / ".join(EWT[a] + (" (Alternative)" if q else "") for q, a in enumerate(ev[2])) if ev[2] else "keine Zählung")
                            for k, _, ev in degs)
        ind["Elliott-Wellen"] = (50 + 45 * ew_sig, ew_code, lambda x, t=ew_txt: t if x == x else "–",
                                 lambda x: ("bullisch" if int(round(x)) in (3, -5, 7) else "bärisch" if int(round(x)) in (5, -3, -7) else "neutral") if x == x else "–")
    # Bodenbildung: nach einem deutlichen Rückgang (≥ 6 ATR unter dem 60-Kerzen-Hoch) viele kleine Kerzen nebeneinander –
    # die letzten 10 Kerzen liegen in einem engen Band (≤ 3,5 ATR) mit kleinen Körpern, nahe dem Tief. Nur vergangene Kerzen.
    if len(c) > 80:
        dd_atr = (h.rolling(60).max() - c) / atr
        band = (h.rolling(10).max() - l.rolling(10).min()) / atr
        body = ((c - o).abs() / atr).rolling(10).mean()
        nearlow = (c - l.rolling(60).min()) / (h.rolling(60).max() - l.rolling(60).min()).replace(0, np.nan)
        base_ok = (dd_atr >= 6) & (band <= 3.5) & (body <= 0.6) & (nearlow <= 0.35)
        strength = ((3.5 - band) / 2).clip(0.3, 1.0)
        bb = pd.Series(np.where(base_ok, strength, 0.0)).where(band.notna() & dd_atr.notna())
        ind["Bodenbildung"] = (50 + 45 * bb, band.where(base_ok, -1.0),
                               lambda x: f"Band {x:.1f} ATR" if x == x and x >= 0 else "–",
                               lambda x: "Bodenbildung (enge Seitwärtsphase nach Rückgang)" if x == x and x >= 0 else "keine Bodenbildung")
    # Vorlauf durch Bitcoin: Bewegt sich Bitcoin in den letzten 3 Kerzen stärker, als der Coin (gemessen an seinem Beta) mitgezogen hat,
    # wird ein Nachziehen erwartet. Gewichtet mit der bisherigen Vorlauf-Korrelation (BTC-Rendite t−1 gegen Coin-Rendite t, 300 Kerzen) –
    # zeigt die Vergangenheit keinen Vorlauf, bleibt der Indikator neutral. Nur vergangene Kerzen.
    if lead is not None and np.isfinite(lead).sum() > 400:
        bc = pd.Series(lead, dtype=float)
        rb, rc = np.log(bc).diff(), np.log(c).diff()
        varb = rb.rolling(300, min_periods=150).var()
        beta = (rc.rolling(300, min_periods=150).cov(rb) / varb.replace(0, np.nan)).clip(0, 3)
        L3 = 3
        gap = beta * rb.rolling(L3).sum() - rc.rolling(L3).sum()
        gz = gap / (rc.rolling(300, min_periods=150).std() * np.sqrt(L3)).replace(0, np.nan)
        lc = rb.shift(1).rolling(300, min_periods=150).corr(rc)
        wlc = (lc / 0.08).clip(0, 1)
        sig_ld = np.tanh(gz / 1.5) * wlc
        ind["Vorlauf durch Bitcoin"] = (50 + 45 * sig_ld, gz,
                                        lambda x: f"{x:+.1f} σ" if x == x else "–",
                                        lambda x, w=float(wlc.iloc[-1]) if wlc.notna().any() else 0.0:
                                        ("kein messbarer Vorlauf (Signal aus)" if w < 0.05 else
                                         "Coin hinkt Bitcoin hinterher (Nachziehen erwartet)" if x > 0.7 else
                                         "Coin ist Bitcoin vorausgelaufen" if x < -0.7 else "im Gleichlauf mit Bitcoin") if x == x else "–")
    # TD Sequential: Kerzen in Folge, die tiefer (Kauf-Zählung) bzw. höher (Verkaufs-Zählung) schließen als 4 Kerzen zuvor
    nC = len(cv)
    bsq, ssq = np.zeros(nC), np.zeros(nC)
    for i in range(4, nC):
        bsq[i] = bsq[i - 1] + 1 if cv[i] < cv[i - 4] else 0
        ssq[i] = ssq[i - 1] + 1 if cv[i] > cv[i - 4] else 0
    tdv = np.zeros(nC)
    lb_, ls_ = -99, -99
    for i in range(nC):
        if bsq[i] >= 9:
            lb_ = i
        if ssq[i] >= 9:
            ls_ = i
        vb = (min(bsq[i], 9) / 9) ** 2
        vs = (min(ssq[i], 9) / 9) ** 2
        if i - lb_ <= 6:
            vb = max(vb, np.exp(-(i - lb_) / 3))
        if i - ls_ <= 6:
            vs = max(vs, np.exp(-(i - ls_) / 3))
        tdv[i] = vb - vs
    tdc = np.where(bsq > 0, bsq, -ssq)
    ind["TD Sequential"] = (pd.Series(50 + 45 * tdv), pd.Series(tdc), lambda x: f"{'Kauf' if x > 0 else 'Verk.'} {abs(int(x))}",
                            lambda x: "Kauf-9: Abwärtstrend erschöpft" if x >= 9 else "Verkaufs-9: Aufwärtstrend erschöpft" if x <= -9
                            else f"Kauf-Zählung {int(x)}" if x > 0 else f"Verkaufs-Zählung {int(-x)}" if x < 0 else "keine Zählung")
    # Choppiness-Index (14): Seitwärts- oder Trendmarkt – Filter für die Phasen-Erkennung
    chop = 100 * np.log10(tr.rolling(14).sum() / (h.rolling(14).max() - l.rolling(14).min()).replace(0, np.nan)) / np.log10(14)
    ind["Choppiness (Seitwärts)"] = (pd.Series(np.full(len(c), 50.0)), chop, lambda x: f"{x:.0f}",
                                     lambda x: "Seitwärtsmarkt" if x > 61.8 else "klarer Trend" if x < 38.2 else "gemischt")
    # Volumen-Profil der letzten 200 Kerzen: Point of Control und Value Area (70 % des Volumens)
    vp_poc = vp_vah = vp_val = None
    if has_vol and len(c) > 250:
        Wv, tpv, vvv = 200, tp.values.astype(float), v.values.astype(float)
        hv, lv = h.values.astype(float), l.values.astype(float)
        vp_poc, vp_vah, vp_val = (np.full(len(c), np.nan) for _ in range(3))
        stp = max(3, len(c) // 800)
        for i in list(range(Wv, len(c), stp)) + [len(c) - 1]:
            lo_, hi_ = np.nanmin(lv[i - Wv + 1:i + 1]), np.nanmax(hv[i - Wv + 1:i + 1])
            if not (hi_ > lo_):
                continue
            hist_, edges = np.histogram(tpv[i - Wv + 1:i + 1], bins=40, range=(lo_, hi_), weights=np.nan_to_num(vvv[i - Wv + 1:i + 1]))
            tot = hist_.sum()
            if tot <= 0:
                continue
            k_ = int(np.argmax(hist_))
            a_, b_, acc = k_, k_, hist_[k_]
            while acc < 0.7 * tot and (a_ > 0 or b_ < 39):
                left = hist_[a_ - 1] if a_ > 0 else -1
                right = hist_[b_ + 1] if b_ < 39 else -1
                if right >= left:
                    b_ += 1; acc += hist_[b_]
                else:
                    a_ -= 1; acc += hist_[a_]
            vp_poc[i] = (edges[k_] + edges[k_ + 1]) / 2
            vp_val[i], vp_vah[i] = edges[a_], edges[b_ + 1]
        vp_poc, vp_vah, vp_val = (pd.Series(x).ffill().values for x in (vp_poc, vp_vah, vp_val))
        with np.errstate(invalid="ignore", divide="ignore"):
            vpos2 = (cv - vp_val) / np.where(vp_vah - vp_val > 0, vp_vah - vp_val, np.nan)
        ind["Volumen-Profil"] = (lin(pd.Series(vpos2), -0.25, 1.25), pd.Series(vpos2), lambda x: f"{x * 100:.0f} %",
                                 lambda x: "unter der Value Area (günstig)" if x < 0 else "über der Value Area (teuer)" if x > 1
                                 else "in der Value Area")
    if "tb" in df.columns and df["tb"].notna().sum() > 100:
        # CVD: aggressive Käufe minus Verkäufe je Kerze, über 20 Kerzen; Divergenz = CVD-Stärke minus Kursbewegung
        dlt = (2 * df["tb"] - v) / v.replace(0, np.nan)
        cvd = dlt.rolling(20, min_periods=15).mean()
        pmv = (c - c.shift(20)) / (atr * np.sqrt(20))
        zc = (cvd - cvd.rolling(200, min_periods=60).mean()) / cvd.rolling(200, min_periods=60).std()
        zp = (pmv - pmv.rolling(200, min_periods=60).mean()) / pmv.rolling(200, min_periods=60).std()
        cdiv = zc - zp
        ind["CVD-Divergenz"] = (tanh_score(cdiv / 1.5), cdiv, lambda x: f"{x:+.1f}",
                                lambda x: "Käufer stärker als der Kurs (bullisch)" if x > 1 else
                                "Käufer schwächer als der Kurs (bärisch)" if x < -1 else "im Gleichlauf")
    ct = close_times(df["t"].values)
    # Linien in Kurs-Einheiten für den Kurs-Chart
    s20 = sma(c, 20)
    ov = {"Bollinger %B": {"Oberes Band": (s20 + 2 * bb_std).values, "Mitte (SMA 20)": s20.values, "Unteres Band": (s20 - 2 * bb_std).values},
          "Unterstützung/Widerstand": {"Widerstand": sr_res, "Unterstützung": sr_sup},
          "Abstand EMA 50": {"EMA 50": ema(c, 50).values}, "Abstand SMA 200": {"SMA 200": sma(c, 200).values},
          "SuperTrend": {"SuperTrend": st_line}}
    if ch_up is not None:
        ov["Kanal-Abstand"] = {"Kanal oben": ch_up, "Kanal Mitte": np.exp(np.where(np.isfinite(ch_up), (np.log(ch_up) + np.log(ch_lo)) / 2, np.nan)), "Kanal unten": ch_lo}
    if vp_poc is not None:
        ov["Volumen-Profil"] = {"POC": vp_poc, "Value Area oben": vp_vah, "Value Area unten": vp_val}
    if bm_s is not None:
        ov["Bull Market Support Band"] = {"20-Wochen-SMA": bm_s.values, "21-Wochen-EMA": bm_e.values}
    if liq:
        imb, lz_up, lz_dn = liquidation_zones(h.values.astype(float), l.values.astype(float), c.values.astype(float),
                                              v.values.astype(float), oi)
        ind["Liquidations-Zonen"] = (pd.Series(50 + 45 * imb), pd.Series(imb), lambda x: f"{x:+.2f}",
                                     lambda x: "mehr Liquidationen über dem Kurs (Sog nach oben)" if x > 0.25 else
                                     "mehr Liquidationen unter dem Kurs (Sog nach unten)" if x < -0.25 else "ausgeglichen")
        ov["Liquidations-Zonen"] = {"Liq.-Zone oben": lz_up, "Liq.-Zone unten": lz_dn}
    for name, (avail, lines) in (macro.get("_ov") or {}).items():
        ov[name] = {k: align(ct, avail, v) for k, v in lines.items()}
    for name, (avail, sc, raw, note, vf, disp) in [x for x in macro.items() if not x[0].startswith("_")]:
        ind[name] = (pd.Series(align(ct, avail, sc)), pd.Series(align(ct, avail, raw)), vf, note,
                     pd.Series(align(ct, avail, disp)))
    if dom is not None:
        z = dom
        ind["BTC-Dominanz"] = (pd.Series(50 - 50 * np.tanh(z / 1.5)), pd.Series(z), lambda x: f"{x:+.1f} σ",
                               lambda x: "steigt (Geld fließt zu BTC)" if x > 0.5 else "fällt (gut für Altcoins)"
                               if x < -0.5 else "stabil")

    # Filter: ADX (Trendstärke) und Bollinger-Bandbreite (Squeeze)
    up_m, dn_m = h.diff(), -l.diff()
    pdm = pd.Series(np.where((up_m > dn_m) & (up_m > 0), up_m, 0.0))
    mdm = pd.Series(np.where((dn_m > up_m) & (dn_m > 0), dn_m, 0.0))
    tr_ = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr14 = rma(tr_, 14)
    pdi, mdi = 100 * rma(pdm, 14) / atr14, 100 * rma(mdm, 14) / atr14
    adx = rma((100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)).fillna(0), 14)
    didir = np.sign((pdi - mdi).fillna(0)).values
    bw = (4 * bb_std / sma(c, 20)).replace([np.inf, -np.inf], np.nan)
    bwp = bw.rolling(250, min_periods=60).rank(pct=True)
    ind["ADX (Trendstärke)"] = (pd.Series(np.full(len(c), 50.0)), adx, lambda x: f"{x:.0f}",
                                lambda x: "sehr starker Trend – Gegen-Signale stark gedämpft" if x > 45 else
                                "starker Trend – Gegen-Signale gedämpft" if x > 30 else "kein starker Trend")
    ind["Volatilität (Squeeze)"] = (pd.Series(np.full(len(c), 50.0)), bwp * 100, lambda x: f"{x:.0f} %",
                                    lambda x: "Squeeze – Score gedämpft" if x < 10 else "ruhig" if x < 25 else "normal")
    vwl, vwh = anchored_vwap(h.values.astype(float), l.values.astype(float), c.values.astype(float), v.values.astype(float))
    with np.errstate(invalid="ignore", divide="ignore"):
        lo_, hi_ = np.fmin(vwl, vwh), np.fmax(vwl, vwh)
        vpos = np.where(hi_ - lo_ > 1e-12, (c.values - lo_) / np.where(hi_ - lo_ > 1e-12, hi_ - lo_, 1), 0.5)
        vpos = np.where(np.isnan(vwl) | np.isnan(vwh), np.nan, vpos)
    # Zwischen den beiden VWAPs: nahe dem VWAP ab Tief = Unterstützung (Kauf), nahe dem VWAP ab Hoch = Widerstand (Verkauf).
    # Unter beiden = Unterstützung gebrochen (leicht bärisch), über beiden = Widerstand überwunden (leicht bullisch) – nicht mehr „extrem günstig“.
    vposS = pd.Series(vpos)
    vsc = pd.Series(np.where(vpos < 0, 40.0, np.where(vpos > 1, 60.0, 100 * (1 - np.clip(vpos, 0, 1)))))
    vsc[np.isnan(vpos)] = np.nan
    ind["Anchored VWAP"] = (vsc, vposS.clip(-1, 2), lambda x: "unter beiden" if x < 0 else "über beiden" if x > 1 else f"{x * 100:.0f} %",
                            lambda x: "unter beiden VWAPs (Unterstützung gebrochen)" if x < 0 else "über beiden VWAPs (Widerstand überwunden)"
                            if x > 1 else "am VWAP ab Tief (Unterstützung)" if x < 0.2 else "am VWAP ab Hoch (Widerstand)" if x > 0.8
                            else "dazwischen")
    ov["Anchored VWAP"] = {"VWAP ab Tief": vwl, "VWAP ab Hoch": vwh}
    ov["Chartmuster"] = {"Musterlinie oben": p_up, "Musterlinie unten": p_lo}
    if ew_ov is not None:
        ov["Elliott-Wellen"] = ew_ov
    if oi is not None and np.isfinite(oi).sum() > 100:
        k = max(3, int(round(86400 / max(1, np.median(np.diff(df["t"].values))))))
        ois = pd.Series(oi)
        dP = np.log(c / c.shift(k))
        dO = np.log(ois / ois.shift(k))
        zP = dP / dP.rolling(250, min_periods=50).std()
        zO = dO / dO.rolling(250, min_periods=50).std()
        q = np.tanh(zP / 1.5) * np.tanh(zO / 1.5)
        ind["OI-Veränderung"] = (50 + 40 * q, q, lambda x: f"{x:+.2f}",
                                 lambda x: "Kurs und OI im Gleichschritt (stark)" if x > 0.2 else
                                 "Kurs und OI gegenläufig (schwach)" if x < -0.2 else "unauffällig")
    subs = pd.DataFrame({name: np.asarray(v[0], dtype=float) for name, v in ind.items()})
    trend = ((c - ema(c, 20)) / atr).values        # über/unter dem 20er-EMA (für die Verkaufs-Bestätigung)
    return {"subs": subs, "ind": ind, "ct": ct, "t": df["t"].values, "c": df["c"].values,
            "h": df["h"].values, "l": df["l"].values, "trend": trend, "ov": ov, "srl": srl_, "pat": p_ev, "rpat": rp_ev, "cdl": cdl_ev, "ewt": ewt, "palt": p_alt, "popen": p_open,
            "adx": adx.values, "didir": didir, "bwp": bwp.values, "chop": chop.values}


# ----------------------------------------------------------------- Gesamtmarkt-Index
def build_index(dfs, weights):
    """Gewichteter Index aus mehreren Coins (Log-Renditen), als OHLCV-Tabelle."""
    if not dfs:
        return None
    parts = []
    for df, w in zip(dfs, weights):
        pc = df["c"].shift()
        parts.append(pd.DataFrame({"t": df["t"], "w": w, "rc": np.log(df["c"] / pc), "rh": np.log(df["h"] / pc),
                                   "rl": np.log(df["l"] / pc), "qv": df["v"] * df["c"]}))
    a = pd.concat(parts).dropna()
    if a.empty:
        return None
    g = a.assign(wc=a.w * a.rc, wh=a.w * a.rh, wl=a.w * a.rl).groupby("t").agg(
        w=("w", "sum"), wc=("wc", "sum"), wh=("wh", "sum"), wl=("wl", "sum"), qv=("qv", "sum"))
    rc, rh, rl = g.wc / g.w, g.wh / g.w, g.wl / g.w
    c = 100 * np.exp(rc.cumsum())
    o = c.shift().fillna(100)
    h = np.maximum(o * np.exp(rh), np.maximum(o, c))
    l = np.minimum(o * np.exp(rl), np.minimum(o, c))
    return pd.DataFrame({"t": g.index.values.astype("int64"), "o": o.values, "h": h.values, "l": l.values,
                         "c": c.values, "v": g.qv.values})


def mcap_index(entries):
    """Marktkapitalisierung mehrerer Coins als Summen-Index (wie TOTAL/TOTAL2/TOTAL3/OTHERS).
    Marktkap. je Kerze ≈ heutige Marktkap. × Kurs / heutiger Kurs (also mit heutiger Umlaufmenge).
    Verkettet wie ein echter Index: Rendite je Kerze = Summe Marktkap. jetzt / Summe vorher, jeweils nur über Coins, die in
    beiden Kerzen Daten haben – so springt der Index nicht, wenn ein Coin neu dazukommt. Am Ende auf die heutige Summe skaliert."""
    parts = []
    for df, mcap in entries:
        if df is None or len(df) < 2 or not mcap:
            continue
        k = mcap / float(df["c"].iloc[-1])
        mc = df["c"] * k
        parts.append(pd.DataFrame({"t": df["t"].values, "mc": mc.values, "mp": mc.shift().values,
                                   "mh": (df["h"] * k).values, "ml": (df["l"] * k).values, "qv": (df["v"] * df["c"]).values}))
    if not parts:
        return None
    a = pd.concat(parts)
    b = a.dropna(subset=["mp"])
    g = b.groupby("t").agg(mc=("mc", "sum"), mp=("mp", "sum"), mh=("mh", "sum"), ml=("ml", "sum"))
    qv = a.groupby("t")["qv"].sum()
    if g.empty:
        return None
    rc, rh, rl = g.mc / g.mp, g.mh / g.mp, g.ml / g.mp
    c = np.exp(np.log(rc).cumsum())
    o = c.shift().fillna(1.0)
    h = np.maximum(o * rh, np.maximum(o, c))
    l = np.minimum(o * rl, np.minimum(o, c))
    last_t = int(a["t"].max())
    scale = float(a.loc[a["t"] == last_t, "mc"].sum()) / float(c.iloc[-1])
    return pd.DataFrame({"t": g.index.values.astype("int64"), "o": o.values * scale, "h": h.values * scale, "l": l.values * scale,
                         "c": c.values * scale, "v": qv.reindex(g.index).fillna(0).values})


# Markt-Indizes, die wie ein Coin analysiert werden (aus den geladenen Coins, ohne Stablecoins)
MCAP_INDICES = [("TOTAL2", "Krypto-Marktkap. ohne BTC", lambda k, m: m["sym"] != "BTC"),
                ("TOTAL3", "Krypto-Marktkap. ohne BTC und ETH", lambda k, m: m["sym"] not in ("BTC", "ETH")),
                ("OTHERS", "Krypto-Marktkap. ohne Top 10", lambda k, m: k >= 10)]


def hit_rate(sub, close, h=20, up=60, dn=40):
    """Trefferquote eines Teil-Scores: Tritt er in die Kaufzone (≥ up) ein, sollte der Kurs h Kerzen später höher stehen;
    tritt er in die Verkaufszone (≤ dn) ein, tiefer. Ergebnis [Treffer in %, Anzahl] oder None."""
    s = np.asarray(sub, dtype=float)
    c = np.asarray(close, dtype=float)
    n = len(s)
    if n <= h + 2:
        return None
    a, b = s[:-1], s[1:]                    # b = Wert bei Kerze i (1 … n−1), a = Vorkerze
    with np.errstate(invalid="ignore"):
        ib = np.where((a < up) & (b >= up))[0] + 1
        isl = np.where((a > dn) & (b <= dn))[0] + 1
    ib, isl = ib[ib < n - h], isl[isl < n - h]
    cnt = len(ib) + len(isl)
    hit = int((c[ib + h] > c[ib]).sum() + (c[isl + h] < c[isl]).sum())
    return [round(100 * hit / cnt), cnt] if cnt >= 5 else None


def dominance_z(btc_df, alt_idx, t):
    """BTC gegenüber Altcoin-Index: Abweichung vom 50er-Schnitt in Standardabweichungen."""
    if btc_df is None or alt_idx is None:
        return None
    s = pd.Series(np.log(btc_df["c"].values), index=btc_df["t"].values)
    a = pd.Series(np.log(alt_idx["c"].values), index=alt_idx["t"].values)
    r = (s - a).dropna()
    if len(r) < 60:
        return None
    z = (r - ema(r, 50)) / r.rolling(100, min_periods=40).std()
    return z.reindex(t).values




# ----------------------------------------------------------------- Ausgabe
def sig(x, digits=6):
    if x is None or not np.isfinite(x) or x == 0:
        return 0
    return float(f"{x:.{digits}g}")


def r3(x):
    return None if x is None or not np.isfinite(x) else float(f"{x:.3g}")


def mode_stats(c, buys, sells, lo_idx, N):
    H, n, res = STAT_HORIZON, len(c), {}
    rets = [c[i + H] / c[i] - 1 for i in buys if i + H < n]
    if rets:
        d = [int(np.min(np.abs(lo_idx - i))) for i in buys if len(lo_idx) and i < n - N]
        res["buy"] = [len(buys), round(100 * float(np.mean(rets)), 2), round(100 * float(np.mean(np.array(rets) > 0))),
                      round(float(np.mean(d)), 1) if d else None]
    for k, s in enumerate(sells, 1):
        rr = [c[i + H] / c[i] - 1 for i in s if i + H < n]
        if rr:
            res[f"s{k}"] = [len(s), round(100 * float(np.mean(rr)), 2), round(100 * float(np.mean(np.array(rr) < 0)))]
    return res


def rnd(arr):
    return [None if np.isnan(x) else round(float(x), 1) for x in arr]


def tf_output(df, per_mode, details, extra, overall):
    out = {"c": [[int(r.t), sig(r.o), sig(r.h), sig(r.l), sig(r.c)] for r in df.itertuples()]}
    n = len(df)
    for mode, M in MODES.items():
        sfx = "" if mode == "short" else "l"
        N = M["pivN"] if n >= 3 * M["pivN"] else max(3, n // 8)
        hi, lo = pivot_idx(df["h"].values, df["l"].values, N)
        if overall.get(mode) is not None and np.isfinite(overall[mode]).any():
            out["zg" + sfx] = rnd(overall[mode])
        pm = per_mode.get(mode)
        if pm is None:
            continue
        score, groups = pm[0], pm[1]
        out["z" + sfx] = rnd(score)
        buys, sells = signals(score)
        out["sg" + sfx] = [[i, "B"] for i in buys] + [[i, f"S{k}"] for k, s in enumerate(sells, 1) for i in s]
        out["st" + sfx] = mode_stats(df["c"].values, buys, sells, lo, N)
        out["k" + sfx] = groups
    if details:
        out["b"] = details
    out.update(extra)
    return out


OVERALL_K = {"short": 1.0, "long": 1.0}


def overall_at(ct, mode, scores):
    """Gesamt-Score zu den Zeitpunkten ct aus den zuletzt abgeschlossenen Kerzen mehrerer Zeitrahmen."""
    num = np.zeros(len(ct))
    den = np.zeros(len(ct))
    for tf, w in OVERALL[mode].items():
        if tf not in scores:
            continue
        sct, sv = scores[tf]
        v = take(sv, np.searchsorted(sct, ct, side="right") - 1)
        ok = ~np.isnan(v)
        num[ok] += w * v[ok]
        den[ok] += w
    with np.errstate(invalid="ignore", divide="ignore"):
        avg = np.where(den > 0, num / np.where(den > 0, den, 1), np.nan)
    # Mitteln mehrerer Zeitrahmen drückt den Wert Richtung 50 – Spreizung wieder angleichen
    return np.clip(50 + (avg - 50) * OVERALL_K[mode], 0, 100)


# Fest hinterlegte Hochs und Tiefs der Bitcoin-Vier-Jahres-Zyklen (Tageshoch/-tief, Binance bzw. Bitstamp vor 2017)
BTC_CYCLE = [("2013-12-04", "H", 1163), ("2015-01-14", "T", 152),
             ("2017-12-17", "H", 19798), ("2018-12-15", "T", 3156),
             ("2021-11-10", "H", 69000), ("2022-11-21", "T", 15476),
             ("2025-10-06", "H", 126200)]


def btc_cycle_points(btc_daily):
    """Feste Zyklus-Punkte. Das Tief nach dem letzten Hoch kommt erst dazu, wenn es sich in den Daten bestätigt
    (Kurs seitdem mindestens +50 % und das Tief mindestens 180 Tage alt)."""
    ts = lambda d: int(datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    pts = [[ts(d), k, p, True] for d, k, p in BTC_CYCLE]
    if btc_daily is not None and len(btc_daily) > 30 and BTC_CYCLE[-1][1] == "H":
        t, l, c = btc_daily["t"].values, btc_daily["l"].values, btc_daily["c"].values
        after = np.where(t > ts(BTC_CYCLE[-1][0]))[0]
        if len(after):
            il = after[np.argmin(l[after])]
            if c[-1] >= 1.5 * l[il] and time.time() - t[il] > 180 * 86400:
                pts.append([int(t[il]), "T", sig(l[il]), True])
            else:
                exp_t, _ = cyc_expected()      # v62: vorläufiges Tief (blass), ab ca. einem Monat vor dem erwarteten Zeitpunkt
                if exp_t and time.time() >= exp_t - PROV_LEAD:
                    pts.append([int(t[il]), "T", sig(l[il]), False])
    return pts


def last_valid(arr):
    if arr is None:
        return None
    for x in reversed(arr):
        if x is not None:
            return x
    return None


def mkt_rows(grid, num, den, cnt, btc_d):
    """v62: [Zeit, Gesamtmarkt-Score (intern, hoch = Kauf), Anzahl Coins, BTC-Schluss] je Tag."""
    bc = np.full(len(grid), np.nan)
    try:
        if btc_d is not None and len(btc_d):
            bt, bcl = btc_d["t"].values.astype(float), btc_d["c"].values.astype(float)
            bc = take(bcl, np.searchsorted(bt, grid, side="right") - 1)
    except Exception:
        pass
    return [[int(t), round(float(n_ / d_), 1), int(k_), None if not np.isfinite(b_) else float(f"{b_:.6g}")]
            for t, n_, d_, k_, b_ in zip(grid, num, den, cnt, bc) if d_ > 0]


def safe_name(sym):
    return re.sub(r"[^A-Za-z0-9]", "_", sym)


def run(coins_loader=load_coins, macro_loader=load_macro, html=None):
    started = time.time()
    coins = coins_loader()
    macro = macro_loader()
    os.makedirs(os.path.join(OUT_DIR, "data", "ind"), exist_ok=True)

    # 1) Kerzen laden
    loaded, seen = [], set()
    for meta in coins:
        if len(loaded) >= TOP_N:
            break
        sym = meta["sym"]
        if not sym or sym in seen:
            continue
        src, frames = load_all(sym, meta.get("rank") or 9999)
        if frames:
            check_jumps(sym, frames)
        if not frames:
            log(f"  {sym}: keine Kerzen – übersprungen")
            continue
        seen.add(sym)
        loaded.append((meta, src, frames))
        log(f"  {len(loaded):3d}. {sym:<8} {src} · " + ", ".join(f"{k}:{len(v)}" for k, v in frames.items()))
    if not loaded:
        raise SystemExit("Keine Daten – Abbruch.")
    log(f"Kerzen geladen nach {time.time() - started:.0f}s")

    # 1a) v54: Langzeit-Auswertung der Muster (stückweise, je Lauf höchstens LONG_BUDGET Sekunden)
    try:
        pdoc = prev_json("data/patlong.json") or {}
        if pdoc.get("v") != POOL_V:
            pdoc = {"v": POOL_V, "coins": {}}
        t_l, now_ = time.time(), int(time.time())
        todo = [(m, s_, f_) for m, s_, f_ in loaded if not m.get("idx") and now_ - pdoc["coins"].get(m["sym"], {}).get("t", 0) > LONG_REFRESH]
        todo.sort(key=lambda x: pdoc["coins"].get(x[0]["sym"], {}).get("t", 0))
        done_ = 0
        for m, s_, f_ in todo:
            if time.time() - t_l > LONG_BUDGET:
                break
            try:
                pdoc["coins"][m["sym"]] = {"t": now_, "k": long_eval_coin(m["sym"], s_, f_)}
                done_ += 1
            except Exception as e:
                log(f"  Langzeit {m['sym']}: {e}")
        save_json("data/patlong.json", pdoc)
        pool_load(pdoc)
        log(f"Langzeit-Auswertung: {done_} Coins neu, {POOL['coins']} gesamt, {len(todo) - done_} offen ({time.time() - t_l:.0f}s)"
            + ("" if pool_ready() else f" – gilt ab {POOL_MIN_COINS} Coins, bis dahin eigene Auswertung je Coin"))
    except Exception as e:
        log(f"Langzeit-Auswertung fehlgeschlagen: {e}")

    # 1b) Mitgespeicherte Historien: Binance-Futures-Kennzahlen (OI, Top-Trader), Hyperliquid-Top-Trader
    metrics, hl = {}, None
    for meta, src, frames in loaded[:METRIC_COINS]:
        sym = meta["sym"]
        if not str(src).startswith("Binance"):
            continue
        try:
            mt, got = binance_metrics(sym, prev_json(f"data/metrics/{sym}.json"))
            if mt["t"]:
                metrics[sym] = mt
                save_json(f"data/metrics/{sym}.json", mt)
                log(f"  Futures-Kennzahlen {sym}: {len(mt['t']) // 24} Tage (+{got} neu)")
        except Exception as e:
            log(f"  Futures-Kennzahlen {sym}: {e}")
    try:
        hl = hyperliquid_snapshot(prev_json("data/hyperliquid.json"))
        keep = {m["sym"] for m, s, f in loaded}
        hl["h"]["net"] = {k: v for k, v in hl["h"]["net"].items() if k in keep}
        save_json("data/hyperliquid.json", hl)
        log(f"Hyperliquid: {len(hl['h']['t'])} Stunden Historie")
    except Exception as e:
        log("Hyperliquid:", e)
    # Umlaufmenge je Coin (Token-Angebot, Unlocks): einmal am Tag mitspeichern, die Historie wächst
    supply = {}
    try:
        supply = prev_json("data/supply.json") or {}
        day = int(time.time()) // 86400 * 86400
        for meta, src, frames in loaded:
            cs = meta.get("circ")
            if not cs:
                continue
            e = supply.setdefault(meta["sym"], {"t": [], "c": [], "tot": None})
            if not e["t"] or e["t"][-1] != day:
                e["t"].append(day)
                e["c"].append(float(cs))
            e["tot"] = meta.get("tot")
        save_json("data/supply.json", supply)
    except Exception as e:
        log("Umlaufmenge:", e)
    # Junge Indikatoren zählen erst, wenn genug Historie da ist (vorher nur Anzeige, Gewicht 0)
    young = {"Token-Angebot": max([len(v["t"]) for v in supply.values()] or [0])}
    btc_m = metrics.get("BTC")
    young["Top-Trader (Binance)"] = (len(btc_m["t"]) / 24) if btc_m else 0
    young["OI-Veränderung"] = young["Top-Trader (Binance)"]
    young["Top-Trader (Hyperliquid)"] = (len(hl["h"]["t"]) / 24) if hl else 0
    YOUNG_DAYS.clear()
    YOUNG_DAYS.update({k: round(v) for k, v in young.items() if v < MIN_HIST_DAYS})
    for M in MODES.values():
        M["weights"] = dict(M["weights"], **{n: 0.0 for n in YOUNG_DAYS})

    # 2) Markt-Index, Dominanz, Markt-Indikatoren
    btc = next((f for m, s, f in loaded if m["sym"] == "BTC"), None)
    mscores = macro_scores(macro, btc.get("1d") if btc else None)
    bl = btc_long_scores(btc.get("1d") if btc else None, macro["mvrv"][0] if "mvrv" in macro else None)
    btc_fits = bl.pop("_fits", [])
    btc_ov = bl.pop("_ov", {})
    btc_ov.update(mscores.pop("_ovbtc", {}))
    mscores.update(bl)
    top = loaded[:INDEX_COINS]
    idx_df, alt_df = {}, {}
    for tf, _ in TIMEFRAMES:
        dfs = [(f[tf], m["mcap"] or 1) for m, s, f in top if tf in f]
        idx_df[tf] = build_index([d for d, _ in dfs], [w for _, w in dfs])
        alts = [(f[tf], m["mcap"] or 1) for m, s, f in top if tf in f and m["sym"] != "BTC"]
        alt_df[tf] = build_index([d for d, _ in alts], [w for _, w in alts])
    idx_C = {tf: components(d, mscores) for tf, d in idx_df.items() if d is not None and len(d) >= SCORE_MIN}
    # Markt-Indizes (TOTAL2, TOTAL3, OTHERS) als eigene „Coins“ anhängen – mit derselben Analyse
    for q, (isym, iname, keep) in enumerate(MCAP_INDICES):
        try:
            fr = {}
            for tf, _ in TIMEFRAMES:
                ent = [(f[tf], m["mcap"]) for k, (m, s_, f) in enumerate([x for x in loaded if not x[0].get("idx")]) if tf in f and keep(k, m)]
                d = mcap_index(ent)
                if d is not None and len(d) >= 2:
                    fr[tf] = d
            if not fr:
                continue
            base = fr.get("1h") if "1h" in fr else fr.get("4h")
            last = float(base["c"].iloc[-1])
            prev = base[base["t"] <= int(base["t"].iloc[-1]) - 86400]["c"]
            chg = (last / float(prev.iloc[-1]) - 1) * 100 if len(prev) else None
            n_used = sum(1 for k, (m, s_, f) in enumerate([x for x in loaded if not x[0].get("idx")]) if keep(k, m))
            loaded.append(({"sym": isym, "name": iname, "rank": 1001 + q, "price": last, "mcap": last, "chg": chg,
                            "stable": False, "circ": None, "tot": None, "idx": True},
                           f"Index aus {n_used} Coins (ohne Stablecoins)", fr))
            log(f"  Index {isym}: " + ", ".join(f"{k}:{len(v)}" for k, v in fr.items()))
        except Exception as e:
            log(f"  Index {isym}: {e}")

    # 3) Indikatoren aller Coins
    comps, coin_fits = [], []
    for meta, src, frames in loaded:
        cc = {}
        own = dict(mscores)
        cl = coin_long_scores(frames.get("1d"))
        coin_fits.append(btc_fits + cl.pop("_fits", []))
        ovd = cl.pop("_ov", {})
        if meta["sym"] == "BTC":
            ovd.update(btc_ov)
        own.update(cl)
        own["_ov"] = ovd
        met = metrics.get(meta["sym"]) or metrics.get("BTC")
        own.update(metric_scores(met, hl["h"] if hl else None, meta["sym"]))
        own.update(supply_score(supply.get(meta["sym"])))
        mt_own = metrics.get(meta["sym"])
        for tf, df in frames.items():
            if len(df) < SCORE_MIN:
                continue
            dom = None
            if meta["sym"] != "BTC" and btc is not None and tf in btc:
                dom = dominance_z(btc[tf], alt_df.get(tf), df["t"].values)
            oi = None
            if mt_own and tf in ("1h", "4h", "1d"):
                oi = align(close_times(df["t"].values), np.array(mt_own["t"], dtype="int64") + 3600, np.array(mt_own["oi"], float))
            lead = None
            if meta["sym"] != "BTC" and not meta.get("idx") and btc is not None and tf in btc and tf in ("1h", "4h", "1d"):
                bser = pd.Series(btc[tf]["c"].values.astype(float), index=btc[tf]["t"].values)
                bser = bser[~bser.index.duplicated(keep="last")]
                lead = bser.reindex(df["t"].values).values
            cc[tf] = components(df, own, dom, oi, liq=tf in ("1h", "4h", "1d"), lead=lead)
            # Bilanz je Chartmuster: lief der Kurs 20 Kerzen nach dem Ausbruch in die erwartete Richtung?
            cv = cc[tf]["c"]
            hv, lv_ = cc[tf]["h"], cc[tf]["l"]
            for e in [(*e[:3], e[4]) for e in cc[tf].get("pat", [])] + [(e[0], "RSI-" + e[1], e[2], None) for e in cc[tf].get("rpat", [])]:
                i, code, d, shp = e
                if d and i + 20 < len(cv):
                    r = (cv[i + 20] / cv[i] - 1) * d
                    st = PAT_STATS.setdefault(code, {}).setdefault(tf, [0, 0, 0.0, 0, 0])
                    st[0] += 1
                    st[1] += int(r > 0)
                    st[2] += float(r)
                    # Kursziel (Measured Move) erreicht? Zeitfenster: 3 × Musterlänge, höchstens 200 Kerzen
                    if shp and shp.get("tgt") is not None:
                        w_ = min(200, max(20, 3 * (i - shp["k0"])))
                        seg = hv[i + 1:i + 1 + w_] if d > 0 else lv_[i + 1:i + 1 + w_]
                        st[3] += 1
                        st[4] += int(len(seg) > 0 and ((d > 0 and np.nanmax(seg) >= shp["tgt"]) or (d < 0 and np.nanmin(seg) <= shp["tgt"])))
        comps.append(cc)
    log(f"Indikatoren berechnet nach {time.time() - started:.0f}s")
    try:
        LEADLAG.update(lead_lag_table(loaded))
        log(f"Vorlauf-Tabelle: " + ", ".join(f"{k}: {len(v)} Paare" for k, v in LEADLAG.items()))
    except Exception as e:
        log(f"Vorlauf-Tabelle fehlgeschlagen: {e}")

    # 4) Kalibrierung je Modus (wöchentlich)
    calib = previous_calibration()
    if calib is None:
        calib = {"v": CALIB_VERSION, "date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "modes": {}}
        for mode, M in MODES.items():
            cal_tfs = ("1d", "1w") if mode == "long" else ("4h", "1d")
            cyc_ts = np.array([int(datetime.strptime(d_, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
                               for d_, k_, p_ in BTC_CYCLE])
            cyc_k = np.array([k_ for d_, k_, p_ in BTC_CYCLE])

            def build_items(W):
                items = []
                gi = {tf: with_groups(C, W) for tf, C in idx_C.items()}
                for cc in comps[:CALIB_COINS]:
                    g = {tf: with_groups(C, W) for tf, C in cc.items() if tf in ("4h", "1d", "1w", "1M")}
                    for tf in cal_tfs:
                        if tf not in g:
                            continue
                        C = g[tf]
                        H = g.get(HTF[tf])
                        Mi = gi.get(tf)
                        n = len(C["c"])
                        train = np.zeros(n, bool)
                        train[:int(n * 0.7)] = True
                        hi, lo = pivot_idx(C["h"], C["l"], M["pivN"])
                        it = {"C": C, "H": H, "hidx": htf_map(C, H) if H else None,
                              "M": Mi, "midx": exact_index(Mi["t"], C["t"]) if Mi else None,
                              "train": train, "test": ~train, "lo": {M["pivN"]: lo}, "hi": {M["pivN"]: hi}}
                        if mode == "long":
                            tt = C["t"]
                            inside = (cyc_ts >= tt[0]) & (cyc_ts <= tt[-1])
                            pos = np.searchsorted(tt, cyc_ts, side="right") - 1
                            NC = max(4, int(round(30 * 86400 / TF_SEC[tf])))
                            it["cyc"] = (pos[inside & (cyc_k == "T")], pos[inside & (cyc_k == "H")], NC)
                        items.append(it)
                return items

            items_base = build_items(M["weights"])
            if not items_base:
                calib["modes"][mode] = {"cfg": M["default"], "S": 2.0, "res": None, "default": None, "adopted": False,
                                        "weights": {"b": M["weights"], "s": M["weights"]}, "wset": "Standard"}
                continue
            ew, seps, ev = event_study(items_base, mode, M["weights"])
            cb = calibrate(items_base, mode)
            ce = calibrate(build_items(ew), mode)
            # Ereignis-Gewichte nur übernehmen, wenn sie auch im unbekannten Testzeitraum mindestens gleich gut sind
            ok_e = ce["res"] and cb["res"] and ce["res"]["test"]["obj"] >= cb["res"]["test"]["obj"] and ce["res"]["test"]["n"] >= 8
            best = ce if ok_e else cb
            best["weights"] = ew if ok_e else {"b": M["weights"], "s": M["weights"]}
            best["wset"] = "Ereignisstudie" if ok_e else "Standard"
            best["events"] = ev
            best["seps"] = seps
            best["ew"] = ew
            best["base_test"] = cb["res"]["test"] if cb["res"] else None
            log(f"Gewichte {mode}: {best['wset']}")
            calib["modes"][mode] = best
    log(f"Kalibrierung fertig nach {time.time() - started:.0f}s")

    # 5) Endgültige Scores + Ausgabe
    mode_idx = {}
    WM = {}
    for mode, M in MODES.items():
        w = calib["modes"][mode].get("weights") or M["weights"]
        WM[mode] = w if "b" in w else {"b": w, "s": w}
        WM[mode] = {k: dict(v, **{n: 0.0 for n in YOUNG_DAYS}) for k, v in WM[mode].items()}
    for mode, M in MODES.items():
        cfg = calib["modes"][mode]["cfg"]
        mode_idx[mode] = {tf: combine(with_groups(C, WM[mode]), cfg)[0] for tf, C in idx_C.items()}
    listing = []
    prepared = []
    for (meta, src, frames), cc in zip(loaded, comps):
        gm = {mode: {tf: with_groups(C, WM[mode]) for tf, C in cc.items()} for mode in MODES}
        bases = {mode: {tf: combine(C, calib["modes"][mode]["cfg"])[0] for tf, C in gm[mode].items()} for mode in MODES}
        per_tf = {tf: {} for tf in frames}
        extras = {tf: {} for tf in frames}
        scores = {mode: {} for mode in MODES}
        for tf, C in cc.items():
            htf = HTF.get(tf)
            for mode in MODES:
                cal = calib["modes"][mode]
                cfg, S = cal["cfg"], cal["S"]
                Cg = gm[mode][tf]
                hb = take(bases[mode][htf], htf_map(C, cc[htf])) if htf in cc else None
                mb = take(mode_idx[mode][tf], exact_index(idx_C[tf]["t"], C["t"])) if tf in idx_C else None
                score = to_score(combine(Cg, cfg, hb, mb)[1], S, Cg, cfg.get("a0", 0.6))
                last = len(score) - 1
                groups = {g: (None if np.isnan(Cg[k][last]) else round(float(Cg[k][last])))
                          for g, k in (("Lage", "lage"), ("Wende", "wende"), ("Markt", "markt"), ("Zyklus", "zyklus"))}
                per_tf[tf][mode] = (score, groups, hb, mb)
                scores[mode][tf] = (C["ct"], score)
                if mode == "short":
                    hv = to_score(hb, S, None, 1.0)[-1] if hb is not None else np.nan
                    mv = to_score(mb, S, None, 1.0)[-1] if mb is not None else np.nan
                    extras[tf]["f"] = {"htf": [htf, None if np.isnan(hv) else round(float(hv))] if htf in cc else None,
                                       "mkt": None if np.isnan(mv) else round(float(mv))}
        prepared.append((meta, src, frames, cc, gm, per_tf, extras, scores))
    fits_of = {id(p[3]): f for p, f in zip(prepared, coin_fits)}

    # Spreizung des Gesamt-Scores so wählen, dass er so stark schwankt wie ein einzelner Zeitrahmen
    for mode in MODES:
        OVERALL_K[mode] = 1.0
        base_tf = max(OVERALL[mode], key=OVERALL[mode].get)
        dev = []
        for p in prepared[:40]:
            sc = p[7][mode]
            if base_tf not in sc:
                continue
            ct, comp = sc[base_tf]
            ov = overall_at(ct, mode, sc)
            dev.append(np.abs(ov[~np.isnan(ov)] - 50))
        # Beide Modi gleich weit spreizen: die stärksten 10 % der Ausschläge sollen jenseits von 20 bzw. 80 liegen.
        # So sind Kurz- und Langfrist-Score vergleichbar; die Reihenfolge (große Wendepunkte am extremsten) bleibt.
        dv = np.concatenate(dev) if dev else np.array([])
        q = float(np.percentile(dv, 90)) if len(dv) > 200 else 0
        OVERALL_K[mode] = float(np.clip(30 / q, 1.0, 4.0)) if q > 0 else 1.0
        log(f"Gesamt-Score {mode}: Spreizung {OVERALL_K[mode]:.2f}")

    # v62: Gesamtmarkt-Score (Hauptscore aller Coins, gewichtet nach heutiger Marktkapitalisierung), täglicher Verlauf
    _now = time.time(); MK_GRID = np.arange(int(pd.Timestamp("2013-01-01", tz="UTC").timestamp()), int(_now), 86400, dtype=float)
    mk_num, mk_den, mk_cnt = np.zeros(len(MK_GRID)), np.zeros(len(MK_GRID)), np.zeros(len(MK_GRID))
    for meta, src, frames, cc, gm, per_tf, extras, scores in prepared:
        try:
            if not meta.get("idx") and meta.get("mcap"):
                _v = overall_at(MK_GRID, "long", scores["long"]); _ok = ~np.isnan(_v); _w = float(meta["mcap"])
                mk_num[_ok] += _w * _v[_ok]; mk_den[_ok] += _w; mk_cnt[_ok] += 1
        except Exception as e:
            log(f"Gesamtmarkt-Score {meta.get('sym')}: {e}")
        tfs = {}
        for tf, _ in TIMEFRAMES:
            df = frames.get(tf)
            if df is None:
                continue
            C = cc.get(tf)
            extra, details = extras.get(tf, {}), None
            if C is not None:
                last = len(df) - 1
                details = []
                for name, v in C["ind"].items():
                    if name.startswith("_"):
                        continue
                    sv = float(np.asarray(v[0], dtype=float)[last])
                    rv = float(np.asarray(v[1], dtype=float)[last])
                    if np.isnan(sv):
                        continue
                    details.append([name, GROUP_OF.get(name, "Markt"), round(sv),
                                    "–" if np.isnan(rv) else v[2](rv), "–" if np.isnan(rv) else v[3](rv),
                                    hit_rate(v[0], df["c"].values)])
                pane, psub = {}, {}
                for name, v in C["ind"].items():
                    series = v[4] if len(v) > 4 else v[1]
                    pane[name] = [r3(x) for x in np.asarray(series, dtype=float)]
                    psub[name] = [None if not np.isfinite(x) else int(round(x)) for x in np.asarray(v[0], dtype=float)]
                for g, k in (("Score-Teil Lage", "lage"), ("Score-Teil Wende", "wende"), ("Score-Teil Markt", "markt"),
                             ("Score-Teil Zyklus", "zyklus")):
                    pane[g] = [r3(x) for x in gm["short"][tf][k]]
                # Für die Neuberechnung im Browser (abgewählte Indikatoren): übergeordneter Zeitrahmen, Gesamtmarkt, Trend
                xx = {"tr": [r3(x) for x in C["trend"]], "adx": [r3(x) for x in C["adx"]],
                      "dd": [int(x) for x in C["didir"]], "bwp": [r3(x) for x in C["bwp"]],
                      "chop": [r3(x) for x in C["chop"]]}
                for mode, sx in (("short", ""), ("long", "l")):
                    pm = per_tf.get(tf, {}).get(mode)
                    if pm is not None:
                        for key, arr in (("hb", pm[2]), ("mb", pm[3])):
                            if arr is not None:
                                xx[key + sx] = [r3(x) for x in arr]
                # Linien für den Kurs-Chart (nur Linien mit Werten)
                ovo = {}
                for oname, lines in (C.get("ov") or {}).items():
                    ll = {k: [None if not np.isfinite(x) else float(f"{x:.6g}") for x in np.asarray(v, dtype=float)]
                          for k, v in lines.items() if np.isfinite(np.asarray(v, dtype=float)).any()}
                    if ll:
                        ovo[oname] = ll
                extra["ovn"] = sorted(ovo)
                with open(os.path.join(OUT_DIR, "data", "ind", f"{safe_name(meta['sym'])}_{tf}.json"), "w") as f:
                    json.dump({"t0": int(df["t"].iloc[0]), "v": pane, "s": psub, "x": xx, "ov": ovo,
                               "pat": [[int(e[0]), e[1], int(e[2]), float(f"{e[3]:.6g}"),
                                        None if e[4]["tgt"] is None else float(f"{e[4]['tgt']:.6g}"),
                                        [[int(k), float(f"{y:.6g}")] for k, y in e[4]["pts"]],
                                        [[int(a), float(f"{b:.6g}"), int(c_), float(f"{d_:.6g}")] for a, b, c_, d_ in e[4]["ln"]]]
                                       for e in C.get("pat", [])],
                               "cdl": [[int(e[0]), e[1], int(e[2])] for e in C.get("cdl", [])],
                               "srl": [[int(a), float(f"{b:.6g}"), int(c_), float(f"{d_:.6g}"), k_] for a, b, c_, d_, k_ in C.get("srl", [])],
                               "palt": [[int(e[0]), e[1], int(e[2]), float(f"{e[3]:.6g}"), float(f"{e[4]['tgt']:.6g}"),
                                         [[int(k), float(f"{y:.6g}")] for k, y in e[4]["pts"]],
                                         [[int(a), float(f"{b:.6g}"), int(c_), float(f"{d_:.6g}")] for a, b, c_, d_ in e[4]["ln"]]]
                                        for e in C.get("palt", [])],
                               "popen": [[o["code"], int(o["dir"]), o["k0"], float(f"{o['up']:.6g}"), float(f"{o['lo']:.6g}"), float(f"{o['meas']:.6g}"),
                                          [[int(k), float(f"{y:.6g}")] for k, y in o["pts"]]] for o in C.get("popen", [])],
                               "ewt": [[e[0], e[1], e[2], float(f"{e[3]:.6g}"), float(f"{e[4]:.6g}"), float(f"{e[5]:.6g}"), e[6], e[7], e[8]]
                                       for e in C.get("ewt", [])]}, f, separators=(",", ":"))
                extra["ind"] = 1
            ct = close_times(df["t"].values)
            overall = {mode: overall_at(ct, mode, scores[mode]) for mode in MODES}
            tfs[tf] = tf_output(df, per_tf.get(tf, {}), details, extra, overall)
        fname = safe_name(meta["sym"])
        if not meta.get("idx") and (meta.get("rank") or 9999) <= LIVE_RANK:
            for tf_ in LIVE_TFS:
                T_ = tfs.get(tf_) or {}
                cz, zs, zl = T_.get("c") or [], T_.get("z") or [], T_.get("zl") or []
                if len(cz) >= 3 and len(zs) == len(cz):
                    k_ = len(cz) - 2                     # letzte abgeschlossene Kerze
                    LIVE_ROWS.append((meta["sym"], tf_, int(cz[k_][0]), zs[k_], zl[k_] if len(zl) == len(cz) else None, cz[k_][4]))
        with open(os.path.join(OUT_DIR, "data", fname + ".json"), "w", encoding="utf-8") as f:
            json.dump({"s": meta["sym"], "src": src, "tf": tfs, "cyc": fits_of.get(id(cc), [])}, f, separators=(",", ":"))
        far = np.array([2 ** 40])
        g_now = {mode: overall_at(far, mode, scores[mode])[0] for mode in MODES}
        listing.append({"s": meta["sym"], "n": meta["name"], "r": meta["rank"], "f": fname, "src": src, "idx": 1 if meta.get("idx") else 0,
                        "p": sig(meta["price"] or frames["4h"]["c"].iloc[-1]),
                        "ch": None if meta["chg"] is None else round(float(meta["chg"]), 2),
                        "g": None if np.isnan(g_now["short"]) else round(float(g_now["short"]), 1),
                        "gl": None if np.isnan(g_now["long"]) else round(float(g_now["long"]), 1),
                        "sc": {tf: last_valid(tfs.get(tf, {}).get("z")) for tf in LIST_TFS},
                        "scl": {tf: last_valid(tfs.get(tf, {}).get("zl")) for tf in LIST_TFS}})
    listing.sort(key=lambda c: c["r"])
    # v68: Realized Price der großen Coins (Coin Metrics), höchstens einmal am Tag neu holen
    try:
        old = prev_json("data/rpx.json") or {}
        if not old.get("at") or time.time() - old["at"] > 86400:
            syms = [c["s"] for c in listing if not c.get("idx") and c["s"] != "BTC"][:10]
            rx = realized_others(syms); rx["at"] = int(time.time())
            save_json("data/rpx.json", rx); log(f"Realized Price andere Coins: {rx['info']}")
    except Exception as e:
        log(f"Realized Price andere Coins: {e}")
    try:
        save_json("data/livelog.json", live_log(prev_json("data/livelog.json"), LIVE_ROWS))
    except Exception as e:
        log(f"Live-Protokoll: {e}")

    mk = {}
    if "fng" in macro:
        mk["fng"] = [float(macro["fng"][0].iloc[-1]), macro.get("fng_label", "")]
    if "dxy" in macro:
        mk["dxy"] = round(float(macro["dxy"][0].iloc[-1]), 2)
    fx = []
    if "eurusd" in macro:
        s = macro["eurusd"][0]
        s = s[s.index >= 1262304000]            # ab 2010
        fx = [[int(t) // 86400, round(float(v), 4)] for t, v in s.items()]
    if "global" in macro:
        mk.update(macro["global"])
    payload = {"updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "buy": BUY_LEVEL, "sells": SELL_LEVELS, "reset": RESET_LEVEL, "h": STAT_HORIZON, "tfs": TIMEFRAMES,
               "ltfs": LIST_TFS, "info": IND_INFO, "go": GROUP_OF,
               "modes": {m: {"label": M["label"], "pivN": M["pivN"], "wb": WM[m]["b"], "ws": WM[m]["s"],
                             "w": {k: round((WM[m]["b"].get(k, 1.0) + WM[m]["s"].get(k, 1.0)) / 2, 3)
                                   for k in set(WM[m]["b"]) | set(WM[m]["s"])}} for m, M in MODES.items()},
               "lead": IND_LEAD, "srcs": IND_SRC, "young": YOUNG_DAYS, "minHist": MIN_HIST_DAYS, "filters": sorted(FILTERS),
               "cdlnames": {k: [v[0], v[1]] for k, v in CDL_NAMES.items()},
               "patpool": pool_summary() if POOL["coins"] else None,
               "rpstats": RP_STATS, "rptop": RP_TOP,
               "mks": mkt_rows(MK_GRID, mk_num, mk_den, mk_cnt, btc.get("1d") if btc else None),
               "rf": rf_rates(),
               "patnames": dict(PAT_NAMES, **{"RSI-" + k: v for k, v in PAT_NAMES.items()}), "patstats": {k: {tf: [v[0], round(100 * v[1] / v[0]), round(100 * v[2] / v[0], 1), round(100 * v[4] / v[3]) if v[3] else None]
                                                    for tf, v in d.items() if v[0]} for k, d in PAT_STATS.items()},
               "basew": {m: M["weights"] for m, M in MODES.items()},
               "cal": calib, "mkt": mk, "overall": OVERALL, "overall_k": OVERALL_K,
               "btcc": btc_cycle_points(btc.get("1d") if btc else None), "cycexp": cyc_expected()[0], "fx": fx, "coins": listing,
               "srcstat": SRC_STATUS, "appver": APP_VERSION, "leadlag": LEADLAG}
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=float).replace("</", "<\\/")
    with open(os.path.join(OUT_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(html.replace("__DATA__", data))
    with open(os.path.join(OUT_DIR, "meta.json"), "w") as f:
        json.dump({"updated": payload["updated"]}, f)
    with open(os.path.join(OUT_DIR, "calib.json"), "w") as f:
        json.dump(calib, f, default=float)
    log(f"Fertig: {len(listing)} Coins in {time.time() - started:.0f}s")


HTML = r"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#07080d" id="mtheme">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<title>Krypto Score Dashboard</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<script>try{var th=localStorage.getItem("theme")||(matchMedia("(prefers-color-scheme: light)").matches?"light":"dark");document.documentElement.dataset.theme=th;}catch(e){document.documentElement.dataset.theme="dark";}</script>
<link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><rect width='100' height='100' rx='22' fill='%230b0e14'/><path d='M18 70 L40 48 L55 60 L82 30' stroke='%2322c55e' stroke-width='10' fill='none' stroke-linecap='round' stroke-linejoin='round'/></svg>">
<style>
:root{--bg:#0b0e14;--card:#131821;--card2:#1a202c;--line:#242b38;--txt:#e6e9ef;--mut:#8b93a5;
--buy:#22c55e;--sell:#ef4444;--acc:#60a5fa}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;background:var(--bg);color:var(--txt);font:15px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Inter,sans-serif}
button{font-family:inherit}
header{position:sticky;top:0;z-index:5;background:var(--hdr);backdrop-filter:blur(10px);
padding:calc(10px + env(safe-area-inset-top)) 14px 10px;border-bottom:1px solid var(--line)}
h1{font-size:18px;margin:0;font-weight:700}
.hrow{display:flex;align-items:center;gap:10px;justify-content:space-between}
.fresh{border:1px solid var(--line);background:var(--card);color:var(--txt);border-radius:999px;padding:7px 12px;
font-size:12.5px;font-weight:600;display:flex;align-items:center;gap:7px;white-space:nowrap}
.fresh i{width:8px;height:8px;border-radius:50%;display:inline-block}
.fresh span{font-size:15px;line-height:1}
.fresh.spin span{display:inline-block;animation:sp 1s linear infinite}@keyframes sp{to{transform:rotate(360deg)}}
.mbar{display:flex;gap:6px;margin-top:8px;overflow-x:auto;scrollbar-width:none}
.mbar::-webkit-scrollbar{display:none}
.mb{flex:none;background:var(--card);border-radius:10px;padding:4px 9px;font-size:11.5px;color:var(--mut)}
.mb b{color:var(--txt);font-weight:700}
.search{margin-top:9px;width:100%;padding:10px 14px;border-radius:12px;border:1px solid var(--line);
background:var(--card);color:var(--txt);font-size:16px;outline:none}
.search:focus{border-color:var(--acc)}
.chips{display:flex;gap:7px;margin-top:8px;overflow-x:auto;scrollbar-width:none;align-items:center}
.chips::-webkit-scrollbar{display:none}
.lbl{flex:none;font-size:12px;color:var(--mut);margin-right:2px}
.chip{flex:none;padding:7px 12px;border-radius:999px;border:1px solid var(--line);background:var(--card);
color:var(--txt);font-size:13px;font-weight:600}
.chip.on{background:var(--txt);color:var(--bg);border-color:var(--txt)}
.chip.b.on{background:var(--buy);border-color:var(--buy);color:#04130a}
.chip.s.on{background:var(--sell);border-color:var(--sell);color:#fff}
.chip:disabled{opacity:.35}
.chip.sm{padding:4px 10px;font-size:12px}
.stats{display:flex;gap:8px;padding:12px 14px 4px}
.stat{flex:1;background:var(--card);border-radius:12px;padding:8px 10px}
.stat b{display:block;font-size:18px}.stat span{font-size:11px;color:var(--mut)}
ul{list-style:none;margin:0;padding:6px 10px 20px}
li.row{display:grid;grid-template-columns:30px 1fr auto;gap:10px;align-items:center;background:var(--card);
border-radius:14px;padding:11px 12px;margin:6px 0;cursor:pointer}
li.row:active{background:var(--card2)}
.rk{color:var(--mut);font-size:12px;text-align:center}
.nm{min-width:0}.nm b{font-size:15px}.nm small{color:var(--mut);margin-left:6px;font-size:12px}
.px{font-size:12px;color:var(--mut);margin-top:1px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bar{height:6px;border-radius:3px;background:var(--line);margin-top:7px;position:relative;overflow:hidden}
.bar i{position:absolute;left:0;top:0;bottom:0;border-radius:3px}
.sc{min-width:52px;text-align:center;font-weight:800;font-size:17px;padding:6px 0;border-radius:10px}
.up{color:var(--buy)}.dn{color:var(--sell)}
.empty{color:var(--mut);text-align:center;padding:40px 0}
footer{color:var(--mut);font-size:11px;text-align:center;padding:0 20px 30px}
#detail{position:fixed;inset:0;z-index:20;background:var(--bg);overflow-y:auto;display:none;
padding-bottom:calc(30px + env(safe-area-inset-bottom))}
#detail.open{display:block}
.dh{position:sticky;top:0;z-index:20;background:var(--hdr);backdrop-filter:blur(10px);
padding:calc(10px + env(safe-area-inset-top)) 12px 8px;border-bottom:1px solid var(--line)}
.dh .top{display:flex;align-items:center;gap:8px}
.back{border:0;background:var(--card);color:var(--txt);width:38px;height:38px;border-radius:12px;font-size:22px;flex:none}
.dh .t{flex:1;min-width:0}.dh .t b{font-size:16px}.dh .t div{font-size:12px;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.box{margin:10px;background:var(--card);border-radius:16px;padding:10px 6px 6px;position:relative}
.box h3{font-size:13px;margin:2px 8px 6px;color:var(--mut);font-weight:600;display:flex;justify-content:space-between;align-items:center;gap:8px}
.mres{margin:2px 8px 6px;font-size:13px;height:20px;line-height:20px;color:var(--mut);white-space:nowrap;overflow:hidden;
text-overflow:ellipsis;font-variant-numeric:tabular-nums}
.mres b{font-size:14px}
.cw{position:relative;user-select:none;-webkit-user-select:none}
.cwrap{position:relative}
.axt{position:absolute;left:0;right:0;bottom:0;height:80px;z-index:6;touch-action:none;
background:linear-gradient(transparent,rgba(96,165,250,.07));border-top:1px solid rgba(96,165,250,.25)}
.axt span{position:absolute;right:8px;bottom:2px;font-size:9.5px;color:#60a5fa99;pointer-events:none}
.layer{position:absolute;inset:0;pointer-events:none;overflow:hidden;z-index:3}
.touch{position:absolute;inset:0;z-index:5;touch-action:none}
.vl{position:absolute;top:0;bottom:0;width:0;border-left:1px dashed}
.rect{position:absolute;border:1px solid}
.dot{position:absolute;width:10px;height:10px;margin:-5px 0 0 -5px;border-radius:50%;border:2px solid #fff}
.bub{font-variant-numeric:tabular-nums;position:absolute;transform:translate(-50%,-100%);background:var(--bubbg);border:1px solid var(--line);border-radius:10px;
padding:5px 9px;font-size:12px;white-space:nowrap;line-height:1.35;text-align:center;box-shadow:0 4px 14px #0008}
.bub b{font-size:14px}
.ctrl{display:flex;align-items:center;gap:10px;margin:10px 8px 4px;font-size:12px;color:var(--mut)}
.ctrl input[type=range]{flex:1;height:34px;accent-color:var(--acc)}
.ctrl .zl{min-width:86px;text-align:right}
.nav{position:relative;height:52px;margin:4px 8px 6px;border-radius:10px;background:var(--card2);touch-action:none;overflow:hidden;cursor:grab}
.nav canvas{position:absolute;inset:0;width:100%;height:100%}
.navw{position:absolute;top:0;bottom:0;background:rgba(96,165,250,.18);border-left:2px solid var(--acc);border-right:2px solid var(--acc)}
.navh{position:absolute;left:0;right:0;bottom:3px;text-align:center;font-size:10.5px;color:var(--mut);pointer-events:none}
.now{border:1px solid var(--line);background:var(--card2);color:var(--txt);border-radius:10px;padding:6px 10px;font-size:12px;font-weight:600}
.msg{color:var(--mut);font-size:13px;padding:6px 4px;text-align:center}
.sec{margin:10px;background:var(--card);border-radius:16px;padding:12px}
.sec h4{margin:0 0 8px;font-size:14px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.grid3{display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px}
.cat{background:var(--card2);border-radius:10px;padding:8px 10px;font-size:12px;color:var(--mut)}
.cat b{display:block;font-size:17px;color:var(--txt)}
.it{font-size:12px;background:var(--card2);border-radius:10px;padding:7px 9px;margin-bottom:6px}
.it b{font-size:13px;display:flex;justify-content:space-between;gap:6px}.it span{color:var(--mut)}
table{width:100%;border-collapse:collapse;font-size:12.5px}
td{padding:7px 4px;border-top:1px solid var(--line);vertical-align:middle}
td.v{color:var(--mut);text-align:right;white-space:nowrap}
.mini{width:50px;height:6px;border-radius:3px;background:var(--line);position:relative;display:inline-block}
.mini i{position:absolute;top:0;bottom:0;left:0;border-radius:3px}
details summary{cursor:pointer;font-weight:600;font-size:14px}
.exp p{font-size:12.5px;color:var(--mut);margin:6px 0}.exp b{color:var(--txt)}
.exp li{font-size:12px;color:var(--mut);margin:4px 0}.exp ul{padding:0 0 0 16px;list-style:disc}
.note{font-size:11px;color:var(--mut);margin:8px 12px 0;line-height:1.5}
.seg{display:inline-flex;background:var(--card2);border:1px solid var(--line);border-radius:999px;padding:2px;flex:none}
.seg button{border:0;background:none;color:var(--mut);font-size:12px;font-weight:700;padding:5px 10px;border-radius:999px}
.seg button.on{background:var(--acc);color:#06121f}
.plab{position:absolute;left:8px;top:4px;z-index:4;font-size:11px;color:var(--mut);pointer-events:none;
background:var(--bubbg);padding:1px 6px;border-radius:6px;font-variant-numeric:tabular-nums}
.plab b{color:var(--txt)}
.addb{border:1px dashed var(--line);background:none;color:var(--acc);border-radius:10px;padding:6px 10px;font-size:12.5px;font-weight:600}
#sheet{position:fixed;inset:0;z-index:40;background:#000a;display:none;align-items:flex-end;justify-content:center}
#sheet.open{display:flex}
#sheet .in{background:var(--card);width:100%;max-width:560px;max-height:82vh;overflow-y:auto;border-radius:18px 18px 0 0;
padding:14px 14px calc(14px + env(safe-area-inset-bottom))}
#sheet h4{margin:12px 0 6px;font-size:13px;color:var(--mut)}
#sheet label{display:flex;align-items:center;gap:10px;padding:9px 6px;border-top:1px solid var(--line);font-size:14px}
#sheet input{width:20px;height:20px;accent-color:var(--acc)}
.shead{display:flex;justify-content:space-between;align-items:center;position:sticky;top:-14px;background:var(--card);padding:4px 0 8px}
.grid4{display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;margin-top:8px}
#dmain{min-width:0}
@media (orientation:landscape) and (max-height:560px) and (max-width:999px){
  #detail.open{display:flex}
  #detail .dh{width:128px;flex:none;height:100vh;overflow-y:auto;border-bottom:0;border-right:1px solid var(--line);
    padding:calc(6px + env(safe-area-inset-top)) 6px 6px calc(6px + env(safe-area-inset-left))}
  #detail .dh .top{flex-direction:column;align-items:stretch;gap:6px}
  #detail .dh .t div{display:none}
  #detail .dh .t b{font-size:14px}
  #detail .dh .back{width:100%;height:32px}
  #detail .dh .sc{font-size:15px;padding:3px 0}
  #detail .dh .fresh{justify-content:center;padding:5px 6px}
  #tfc{flex-wrap:wrap;overflow:visible;gap:4px;margin-top:6px}
  #tfc .chip{padding:5px 8px;font-size:12px;flex:1 0 40%}
  #dmain{flex:1;height:100vh;overflow-y:auto}
  #dmain .box{margin:0;border-radius:0;padding:4px 4px 0}
  #dmain .box h3{margin:0 4px 2px}
  #dmain .mres{position:absolute;left:150px;right:260px;top:12px;margin:0;text-align:center;z-index:2}
  #dmain .box h3{min-height:40px}
  #dmain .sec,#dmain .note{display:none}
}
.touch.pany{touch-action:pan-y}
.pscroll{position:absolute;top:0;right:0;width:78px;z-index:7;touch-action:pan-y}
.kl{display:flex;gap:5px}
.sc2{min-width:42px;text-align:center;font-weight:800;font-size:16px;padding:3px 0 4px;border-radius:9px;opacity:.55;line-height:1.1}
.sc2.act{opacity:1}
.sc2 small{display:block;font-size:9px;font-weight:700;opacity:.8}
.opts{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:0 8px 4px}
.chip.on[style*="--c"]{background:var(--c);border-color:var(--c);color:#1a1405}
.thr{display:flex;align-items:center;gap:6px;font-size:11.5px;color:var(--mut)}
.thr input{width:92px;accent-color:var(--acc)}
.thr b{font-weight:600;min-width:64px;font-variant-numeric:tabular-nums}
.ptag{position:absolute;transform:translateX(-50%);font-size:10.5px;font-weight:700;padding:1px 5px;border-radius:5px;
white-space:nowrap;font-variant-numeric:tabular-nums}
.ptag.H{color:#fecaca;background:#7f1d1dcc}.ptag.T{color:#bbf7d0;background:#14532dcc}
.vl.cyc{border-left:2px solid #eab308;opacity:.85}
.ctag{position:absolute;top:2px;transform:translateX(4px);font-size:10px;line-height:1.25;color:#1a1405;background:#eab308e6;
padding:1px 5px;border-radius:5px;white-space:nowrap;font-weight:700}
.bub.sm{padding:3px 7px;font-size:11px}.bub.sm b{font-size:12px}
.bub.mid{transform:translate(-50%,-50%);padding:3px 8px}
@media (orientation:landscape) and (max-height:560px) and (max-width:999px){ .opts{margin:0 4px 2px} }
.bub i{position:absolute;right:3px;top:1px;font-style:normal;font-size:9px;opacity:.55}
.bub.sm{padding-right:14px}
.bub.grab{box-shadow:0 0 0 2px var(--acc),0 4px 14px #0008}
.ctag{overflow:hidden;text-overflow:ellipsis;transform:none}
.vl.cyc.T{border-left-color:#22d3ee}
.ctag.T{background:#22d3eee6;color:#04212a}
.chip.on[style*="--c"] span{color:#1a1405!important}
.chip.ma i{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:5px;vertical-align:1px}
.chip.ma.on{background:var(--card2);color:var(--txt);border-color:var(--acc)}
li.row.sel{outline:2px solid var(--acc)}
@media (min-width:1000px){
  header,.stats,#list,body>.sec,footer{width:400px}
  body>.sec{margin-left:10px!important;width:380px}
  #detail{display:block;left:400px;border-left:1px solid var(--line)}
  #detail .back{display:none}
  #tfc{flex-wrap:wrap}
  #dmain{display:grid;grid-template-columns:repeat(auto-fill,minmax(360px,1fr));align-items:start}
  #dmain .box,#dmain .note,#dmain .sec.exp,#dmain #allbox{grid-column:1/-1}
  .opts{gap:8px}
}
.simf{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:8px}
.simf label{display:flex;flex-direction:column;font-size:11.5px;color:var(--mut);gap:3px}
.simf input,.simf select,.trs select{background:var(--card2);color:var(--txt);border:1px solid var(--line);border-radius:8px;padding:7px 8px;font-size:14px;font-family:inherit}
.trs{display:inline-flex;align-items:center;gap:4px;font-size:12px}
.trs select{padding:3px 4px;font-size:12px}
.tradew{max-height:420px;overflow:auto;margin-top:6px}
#trades th{font-size:11px;color:var(--mut);text-align:left;padding:4px;position:sticky;top:0;background:var(--card)}
#trades td{font-size:12px;padding:6px 4px;vertical-align:top}
#trades small{color:var(--mut);font-size:10.5px}
.evt td{font-size:11.5px;padding:3px 4px}
#all .ih th{font-size:11px;color:var(--mut);font-weight:600;padding:4px;text-align:left;border-bottom:1px solid var(--line)}
#all .ih th.v{text-align:right}
#all .gh{color:var(--txt);font-weight:700;padding-top:12px}
#all .gh span{float:right;color:var(--mut);font-weight:600;font-size:11.5px}
.gtag{font-size:9.5px;color:var(--mut);border:1px solid var(--line);border-radius:5px;padding:0 4px;margin-left:3px}
.trg{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.trc{display:flex;flex-direction:column;gap:6px;background:var(--card2);border-radius:12px;padding:10px}
.trc label{display:flex;flex-direction:column;font-size:11.5px;color:var(--mut);gap:3px}
.trc label.chk{flex-direction:row;align-items:center;gap:6px}
.trc input,.trc select,.trg3 input{background:var(--card);color:var(--txt);border:1px solid var(--line);border-radius:8px;padding:6px 7px;font-size:14px;font-family:inherit;min-width:0}
.trc .r2{display:flex;gap:4px}.trc .r2 input{width:70px;flex:none}.trc .r2 select{flex:1;font-size:12px}
.trg3{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-top:10px;font-size:12.5px;color:var(--mut)}
.trg3 input{width:60px}.trg3 .mut{opacity:.7}
@media (max-width:420px){.trg{gap:6px}.trc{padding:8px;gap:5px}.trc label{font-size:10.5px}.trc .r2{flex-wrap:wrap}.trc .r2 input{width:100%}.trc input,.trc select{padding:5px 6px;font-size:13px}}
.sec>details>summary{font-weight:700;font-size:14px;list-style-position:outside}
.sec>details[open]>summary{margin-bottom:8px}
#all tr.irow,#all tr.grow,.mem tr{cursor:pointer}
#all tr.irow:active,#all tr.grow:active,.mem tr:active{background:var(--card2)}
.lnk{color:var(--txt)}
#all .gh .gs{float:right;color:var(--mut);font-weight:600;font-size:11.5px}
.fh{display:flex;align-items:center;gap:8px;margin-bottom:8px}.fh h4{margin:0;font-size:17px}
#ibox h5{margin:14px 0 4px;font-size:13.5px}
#ibox p{font-size:13px;line-height:1.55;color:#c3c9d6;margin:4px 0}
#ibox .grid4{margin-top:0}
.mem{width:100%;border-collapse:collapse;font-size:12.5px}.mem td{padding:7px 4px;border-top:1px solid var(--line)}
.mem small{color:var(--mut)}
.cycbar{position:absolute;right:84px;top:3px;z-index:6;display:flex;gap:4px}
.cyb{border:1px solid var(--c);background:transparent;color:var(--c);border-radius:7px;font-size:10.5px;font-weight:700;padding:2px 6px;opacity:.55}
.cyb.on{background:var(--c);color:#0b0e14;opacity:1}
.fav{background:none;border:0;color:#3a4252;font-size:15px;line-height:1;padding:0 0 2px;display:block;margin:0 auto}
.fav.on{color:#facc15}
.tw{overflow-x:auto;-webkit-overflow-scrolling:touch}
#all{min-width:600px}
#all td.cb{width:22px;padding-right:0}
#all tr.off td:not(.cb){opacity:.4}
#all .ld{font-size:11px;line-height:1.3}
#all .srcc{font-size:11px;color:var(--mut);max-width:110px}
.exbar{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center;font-size:12px;margin:2px 0 6px}
.exbar .mut{color:var(--mut)}
.evt th{font-size:11px;color:var(--mut);font-weight:600}
#all .gh span.lnk,#all .gh span.gs{float:none}
#all .gh{position:sticky;left:0;text-align:left}
#all{min-width:560px}
.ldot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:6px;vertical-align:1px;background:#475569}
.ldot.lv{background:#22d3ee}.ldot.lz{background:#94a3b8}.ldot.lh{background:#fb923c}
b.lv{color:#22d3ee}b.lz{color:#94a3b8}b.lh{color:#fb923c}
.leg{font-size:12px;display:flex;gap:4px 10px;flex-wrap:wrap;align-items:center}
.sw{position:relative;display:inline-block;width:30px;height:17px;vertical-align:middle}
.sw input{opacity:0;width:0;height:0;position:absolute}
.sw span{position:absolute;inset:0;background:#334155;border-radius:9px;transition:.15s}
.sw span:before{content:"";position:absolute;width:13px;height:13px;left:2px;top:2px;background:#cbd5e1;border-radius:50%;transition:.15s}
.sw input:checked+span{background:var(--acc)}
.sw input:checked+span:before{transform:translateX(13px);background:#fff}
#all td.cb{width:34px;padding-right:2px;text-align:center}
.ovt{display:block;font-size:9.5px;color:var(--mut);margin-top:1px}
#all .ih th{white-space:nowrap}
.srcline{font-size:11.5px;color:var(--mut);margin:2px 0 6px}
.srcline a,.fsrc a{color:var(--acc)}
.fsrc{font-size:12.5px}
.psrc{color:var(--mut);font-weight:400;font-size:10.5px}
.ovleg{left:6px;top:4px;display:flex;flex-wrap:wrap;gap:2px 8px;font-size:10.5px;max-width:80%;pointer-events:none}
.tft{width:100%;border-collapse:collapse;font-size:13px}.tft td,.tft th{padding:6px 4px;border-top:1px solid var(--line)}
.tft .v{text-align:right}.tft .mut,.mut{color:var(--mut)}.tft .gsum td{background:var(--card2)}
.ldot{width:15px;height:15px;border-radius:50%;font-style:normal;font-size:9.5px;font-weight:800;line-height:15px;text-align:center;color:#0b0e14;vertical-align:-2px}
.ph{display:flex;align-items:center;gap:6px;min-height:30px;padding:2px 4px 2px 8px;background:var(--chartbg);border-top:1px solid var(--line);font-size:11px;color:var(--mut);flex-wrap:wrap}
.ph .plab{position:static;flex:1 1 auto;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ph .cycbar{position:static;flex:0 0 auto}
.pnote{font-size:10px;color:#6b7280;white-space:nowrap}
.pbg{display:flex;gap:4px;margin-left:auto;flex:0 0 auto}
.pbt{min-width:36px;height:30px;border-radius:8px;border:1px solid var(--line);background:var(--card2);color:var(--txt);font-size:13px;line-height:1;padding:0 6px;touch-action:manipulation}
.pbt.x{color:#f87171;font-weight:700}
.pbt:disabled{opacity:.3}
.ovc{display:inline-flex;align-items:center;gap:4px;background:var(--card2);border:1px solid var(--line);border-radius:9px;padding:0 0 0 7px;margin:2px 0}
.ovn{display:inline-flex;align-items:center;gap:2px;font-size:11px;color:var(--txt)}
.ovn i{display:inline-block;width:9px;height:3px;border-radius:2px;margin-right:1px}
.ovc .pbt{height:28px;min-width:34px;border:0;background:transparent}
.vln{position:absolute;top:0;width:1px;background:#60a5fa;opacity:.75;pointer-events:none;z-index:6}
#cwrap{position:relative}
.sw.big{width:44px;height:24px}.sw.big span{border-radius:12px}
.sw.big span:before{width:20px;height:20px}.sw.big input:checked+span:before{transform:translateX(20px)}
.bigsw{flex-basis:100%;font-weight:600;color:var(--txt);gap:8px}
.ph .plab{flex:1 1 0}
.ph .pnote{order:9;flex-basis:100%;padding:0 0 3px}
.pnote0{font-size:10.5px;color:#6b7280}
.trkey{font-size:12.5px;color:var(--mut);margin:6px 0 8px;display:flex;flex-wrap:wrap;align-items:center;gap:6px}
.trkey b{color:var(--txt)}
.sseg button{font-size:12px;padding:5px 9px}
.zlb{display:flex;gap:4px;margin-left:auto;flex:0 0 auto}
.zlc{min-height:28px}
.optbox{font-size:12.5px;line-height:1.5;background:var(--card2);border:1px solid var(--line);border-radius:10px;padding:8px 10px;margin:0 0 10px}
.optbox .chip{margin-top:6px}
.rec{display:block;font-size:10.5px;color:#a78bfa;font-weight:600;margin-top:2px}
.fcset{display:inline-flex;gap:4px;align-items:center;flex-wrap:wrap}.fcset input[type=range]{width:110px;accent-color:#a78bfa}.fcset input[type=number]{width:46px;font-size:12px;padding:3px 4px;background:var(--card2);color:var(--txt);border:1px solid var(--line);border-radius:7px}.fcset small{color:var(--mut);font-size:11px}.fcset select{font-size:12px;padding:3px 4px;background:var(--card2);color:var(--txt);border:1px solid var(--line);border-radius:7px}
.taxbox{font-size:12px;line-height:1.5;background:var(--card2);border:1px solid var(--line);border-radius:10px;padding:8px 10px;margin:8px 0 0}
.pic{display:inline-flex;align-items:center;justify-content:center;width:32px;height:28px;border-radius:8px;border:1px solid var(--line);background:var(--card2);color:var(--mut);padding:0}
.pic.on{color:var(--txt);border-color:#c084fc;background:rgba(192,132,252,.14)}
#hint{position:fixed;left:50%;bottom:22px;transform:translateX(-50%) translateY(20px);opacity:0;pointer-events:none;background:#1e293b;color:#e2e8f0;border:1px solid #334155;border-radius:10px;padding:8px 12px;font-size:13px;max-width:88vw;z-index:99;transition:.25s}
#hint.on{opacity:1;transform:translateX(-50%) translateY(0)}

.mandbox{margin:10px 0;padding:8px 10px;border:1px solid var(--line);border-radius:10px;background:var(--card2);font-size:13px;display:flex;flex-direction:column;gap:4px}
.mandbox input[type=number]{width:54px;font-size:13px;padding:2px 4px;background:var(--card);color:var(--txt);border:1px solid var(--line);border-radius:6px}
.rec2{color:#facc15;font-size:11px;margin-left:24px}
.rank{width:100%;border-collapse:collapse;font-size:12.5px;margin-top:6px}.rank th,.rank td{padding:4px 5px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}.rank th:first-child,.rank td:first-child{text-align:left}
.rank tr.base td{color:var(--mut)}.rank tr.best td:first-child{font-weight:700}
.addb{white-space:nowrap}
.rankc{height:240px;margin:10px 0 6px;border-radius:8px;overflow:hidden}
.rdot{display:inline-block;flex:none;width:8px;height:8px;border-radius:50%;margin-right:5px;vertical-align:middle}
#rankLeg{display:flex;flex-wrap:wrap;gap:5px;margin:4px 0 8px}#rankLeg .chip:not(.on){opacity:.45}
.dsv{pointer-events:none;overflow:hidden;z-index:4}
.dsv text{paint-order:stroke;stroke:var(--chartbg);stroke-width:3px}
.drwbar{display:flex;flex-wrap:wrap;gap:5px;align-items:center;padding:6px 2px;font-size:12px}
.drwbar .dt.on{background:var(--c);color:#0b0f17;border-color:var(--c)}
.drwbar .lwl input{width:46px;font-size:12px;padding:2px 4px;background:var(--card2);color:var(--txt);border:1px solid var(--line);border-radius:6px}
.diag{margin-top:12px;padding:8px 10px;border:1px solid var(--line);border-radius:10px;background:var(--card2);font-size:13px}.diag ul{margin:6px 0 0;padding-left:18px}.diag li{margin:3px 0}
.rapply{padding:2px 7px;font-size:11px}
.fcinfo{flex-basis:100%;margin:6px 0;padding:8px 10px;border:1px solid var(--line);border-radius:10px;background:var(--card2);font-size:12.5px;line-height:1.45}.fcinfo p{margin:6px 0 0}
.manw{width:52px;font-size:12px;padding:2px 4px;background:var(--card2);color:var(--txt);border:1px solid #facc15;border-radius:6px;text-align:right}
.cwp{background:var(--chartbg)}.cwp .ch{position:relative;z-index:1}.usv{position:absolute;left:0;top:0;width:100%;height:100%;z-index:0;pointer-events:none}
.bestall{display:block;width:100%;margin:8px 0 10px;padding:13px 12px;font-size:16px;font-weight:700;color:#0b0f17;background:linear-gradient(90deg,#facc15,#fb923c);border:0;border-radius:12px;box-shadow:0 2px 12px rgba(250,204,21,.25)}
.sortable{cursor:pointer;white-space:nowrap}.sortable .sarr{font-size:9px;margin-left:3px;opacity:.45}.sortable.on .sarr{opacity:1;color:var(--acc)}
.manw:not(.on){border-color:var(--line)}
.wprof{display:inline-flex;gap:4px;align-items:center;flex-wrap:wrap}.wprof select,.wprof input{font-size:12px;padding:3px 5px;background:var(--card2);color:var(--txt);border:1px solid var(--line);border-radius:7px;max-width:130px}
.occ{margin-top:12px}.occ select{font-size:12px;padding:3px 5px;background:var(--card2);color:var(--txt);border:1px solid var(--line);border-radius:7px;margin:4px 4px 6px 0}
.occl{max-height:340px;overflow:auto;display:flex;flex-direction:column;gap:3px}
.occi{display:grid;grid-template-columns:1.2fr 1.4fr 1fr 1fr;gap:6px;text-align:left;font-size:12px;padding:6px 8px;background:var(--card2);color:var(--txt);border:1px solid var(--line);border-radius:8px}
.mtp{width:44px;font-size:12px;padding:2px 4px;background:var(--card2);color:var(--txt);border:1px solid var(--line);border-radius:6px}
.wmextra{display:flex;flex-direction:column;gap:6px;margin:2px 0 8px;font-size:12px}.wmrow{display:flex;gap:6px;flex-wrap:wrap}
.wpd summary{font-size:12px;color:var(--mut);cursor:pointer}.wpd .wprof{margin-top:6px}
.wcell{display:flex;flex-direction:column;align-items:flex-end;gap:1px}.wcell small{font-size:10px;white-space:nowrap}.rec3{color:#facc15}
.rank.per td,.rank.per th{padding:3px 4px;font-size:11.5px}.rank.per td small{font-size:9.5px;opacity:.8}
.ph{position:relative;z-index:6}.ph .pbt{touch-action:manipulation}
.rollsvg{width:100%;max-width:520px;height:auto;display:block;margin:6px 0}.rollw{margin:4px 0}
button,.chip,.pic,.pbt{transition:transform .08s ease,filter .12s ease,background-color .2s}
button:active,.chip:active,.pic:active,.pbt:active{transform:scale(.94);filter:brightness(1.35)}
.fbok{background:#16a34a!important;color:#fff!important;border-color:#16a34a!important}
/* deutliche Rückmeldung: blinkender Rahmen beim Drücken, dauerhaft markierter Zustand */
@keyframes fbBlink{0%{box-shadow:0 0 0 0 rgba(250,204,21,.9)}50%{box-shadow:0 0 0 4px rgba(250,204,21,.55)}100%{box-shadow:0 0 0 0 rgba(250,204,21,0)}}
.fbpress{animation:fbBlink .55s ease-out 1}
.chip.on,.pic.on{outline:2px solid var(--c,#facc15);outline-offset:1px;font-weight:600}
.chip:not(.on){opacity:.88}
.stbadge{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:6px 0;padding:6px 9px;border:1px solid #e879f9;border-radius:10px;background:rgba(232,121,249,.1);font-size:12.5px;cursor:pointer}
.stbadge b{color:#f0abfc}
/* ---- v32: Reiter, Einfach-/Profi-Modus, Übersichtskarte */
.tabhide{display:none!important}
#dmain{padding-bottom:calc(74px + env(safe-area-inset-bottom))}
.tabbar{position:fixed;left:0;right:0;bottom:0;z-index:25;display:flex;background:var(--hdr);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);
  border-top:1px solid var(--line);padding:4px 4px calc(4px + env(safe-area-inset-bottom))}
.tabbar button{flex:1;background:none;border:0;color:var(--mut);font:inherit;font-size:11px;font-weight:600;display:flex;flex-direction:column;align-items:center;gap:2px;padding:6px 0;border-radius:10px}
.tabbar button i{font-style:normal;font-size:19px;line-height:1;filter:grayscale(1);opacity:.7}
.tabbar button.on{color:var(--txt);background:var(--card2)}
.tabbar button.on i{filter:none;opacity:1}
.modebar{display:flex;align-items:center;justify-content:space-between;margin:8px 12px 0}
.tabtitle{font-size:17px;font-weight:800}
.modebar .seg button{padding:5px 10px;font-size:12px}
.sumcard{margin:8px 10px 0;background:var(--card);border-radius:16px;padding:12px 14px;cursor:pointer;border:1px solid var(--line)}
.sumcard small{display:block;font-size:11px;color:var(--mut);font-weight:600}
.sct{display:flex;justify-content:space-between;gap:10px;align-items:flex-start}
.scv{font-size:30px;font-weight:800;line-height:1.1;font-variant-numeric:tabular-nums}
.scz{font-weight:700;font-size:14px}
.scs{text-align:right}.scs b{display:block;font-size:15px}.scs .chip{margin-top:3px}
.sbar{position:relative;height:8px;border-radius:5px;margin:10px 0 16px;background:linear-gradient(90deg,#16a34a,#4ade80 20%,#64748b 50%,#f87171 80%,#dc2626)}
.sbar i{position:absolute;top:-4px;width:4px;height:16px;margin-left:-2px;background:#fff;border-radius:2px;box-shadow:0 0 0 2px #0008}
.sbar span{position:absolute;top:11px;font-size:10px;color:var(--mut)}.sbar span:last-child{right:0}
.scg{display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;text-align:center;background:var(--card2);border-radius:12px;padding:8px 4px}
.scg b{font-size:16px}
.scl{margin-top:8px;font-size:12.5px}
.opts:not(.x) .adv{display:none!important}
.simplehint{display:none;font-size:12px;color:var(--mut);margin:6px 0 8px;line-height:1.6}
body.simple .simplehint{display:block}
body.simple #simbox .simf > label:not(.kern), body.simple #taxbox, body.simple #trbox, body.simple .trg, body.simple .trg3, body.simple #trnote,
body.simple #rank1 .diag, body.simple #rollbox, body.simple #rankAll, body.simple #statbox, body.simple #fbox, body.simple #tpbox,
body.simple #wmextra, body.simple #isort, body.simple #exbar, body.simple #patevbox{display:none!important}
.clamp{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;cursor:pointer;position:relative}
.clamp:not(.full)::after{content:'ⓘ mehr';position:absolute;right:0;bottom:0;background:var(--card);color:var(--acc);padding-left:8px;font-weight:700}
.clamp.full{display:block}
@media (orientation:landscape) and (max-height:560px) and (max-width:999px){ .tabbar,.sumcard,.modebar{display:none!important} #dmain{padding-bottom:0} }
@media (min-width:1000px){ .tabbar{left:400px} #dmain .modebar,#dmain .sumcard{grid-column:1/-1} }

/* ================= v33: Premium-Design – dunkel und hell ================= */
:root,html[data-theme=dark]{--bg:#07080d;--bg2:#0c0f18;--card:rgba(22,26,38,.72);--card2:rgba(34,39,56,.75);--line:rgba(148,163,184,.12);--line2:rgba(148,163,184,.2);
  --txt:#eef1f8;--mut:#8a93a8;--buy:#22c55e;--sell:#f43f5e;--acc:#8b5cf6;--acc2:#3b82f6;--hdr:rgba(7,8,13,.78);
  --grad:linear-gradient(135deg,#8b5cf6 0%,#6366f1 45%,#3b82f6 100%);--glow:0 8px 32px rgba(99,102,241,.22);--shadow:0 10px 30px rgba(0,0,0,.35);
  --onacc:#fff;--chartbg:#0e1119;--bubbg:rgba(10,12,18,.92);--blob1:rgba(139,92,246,.16);--blob2:rgba(59,130,246,.12)}
html[data-theme=light]{--bg:#f3f5fb;--bg2:#e9edf7;--card:rgba(255,255,255,.82);--card2:rgba(241,244,251,.95);--line:rgba(15,23,42,.08);--line2:rgba(15,23,42,.14);
  --txt:#0f172a;--mut:#64748b;--buy:#16a34a;--sell:#e11d48;--acc:#7c3aed;--acc2:#2563eb;--hdr:rgba(243,245,251,.82);
  --grad:linear-gradient(135deg,#7c3aed 0%,#6366f1 45%,#2563eb 100%);--glow:0 8px 28px rgba(99,102,241,.18);--shadow:0 8px 24px rgba(15,23,42,.08);
  --onacc:#fff;--chartbg:#ffffff;--bubbg:rgba(255,255,255,.95);--blob1:rgba(139,92,246,.10);--blob2:rgba(59,130,246,.08)}
html,body{font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;font-feature-settings:"cv11","ss01";letter-spacing:-.005em;
  background:var(--bg);transition:background .3s,color .3s}
body::before{content:'';position:fixed;inset:0;pointer-events:none;z-index:0;background:radial-gradient(60% 45% at 90% 0%,var(--blob1),transparent 70%),radial-gradient(50% 40% at 0% 65%,var(--blob2),transparent 70%)}
#detail{background:var(--bg)}
#detail::before{content:'';position:fixed;inset:0;pointer-events:none;z-index:-1;background:radial-gradient(60% 45% at 100% 10%,var(--blob1),transparent 70%),radial-gradient(55% 40% at 0% 70%,var(--blob2),transparent 70%)}
header,.dh{background:var(--hdr)!important;backdrop-filter:saturate(1.6) blur(18px);-webkit-backdrop-filter:saturate(1.6) blur(18px);border-bottom:1px solid var(--line)!important}
h1{font-size:19px;white-space:nowrap;font-weight:800;letter-spacing:-.02em;display:flex;align-items:center;gap:8px}
h1 .brand{background:var(--grad);-webkit-background-clip:text;background-clip:text;color:transparent}
.pro-badge{font-size:10px;font-weight:800;letter-spacing:.08em;color:var(--onacc);background:var(--grad);padding:3px 7px;border-radius:999px;box-shadow:var(--glow)}
.thbtn{width:36px;height:36px;border-radius:12px;border:1px solid var(--line2);background:var(--card);color:var(--txt);font-size:17px;display:inline-flex;align-items:center;justify-content:center;cursor:pointer;flex:none}
.hrow .hr{display:flex;gap:8px;align-items:center}
.box,.sec,.sumcard,li.row,.stat{background:var(--card)!important;border:1px solid var(--line);box-shadow:var(--shadow);backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px)}
.box,.sec{border-radius:22px}.sec{padding:16px}
li.row{border-radius:18px;padding:12px 14px;transition:transform .15s,box-shadow .2s}
li.row:active{transform:scale(.985)}
.stat{border-radius:16px}
.cat{background:var(--card2);border:1px solid var(--line);border-radius:14px;padding:10px 12px}
.cat b{font-size:19px;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.sec>details>summary{font-size:15px;font-weight:700;letter-spacing:-.01em}
.chip{background:var(--card2);border-color:var(--line2);color:var(--txt);transition:background .2s,transform .1s}
.chip:active{transform:scale(.96)}
.chip.on:not([style*="--c"]){background:var(--grad);color:var(--onacc);border-color:transparent;box-shadow:var(--glow);outline:none}
.seg{background:var(--card2);border-color:var(--line)}
.seg button.on{background:var(--grad);color:var(--onacc);box-shadow:var(--glow)}
.bestall{background:var(--grad)!important;color:var(--onacc)!important;border-radius:16px!important;box-shadow:var(--glow)!important;letter-spacing:-.01em;position:relative;overflow:hidden}
.bestall::after{content:'';position:absolute;top:0;left:-60%;width:40%;height:100%;background:linear-gradient(100deg,transparent,rgba(255,255,255,.35),transparent);animation:shine 3.5s ease-in-out infinite}
@keyframes shine{0%,60%{left:-60%}100%{left:130%}}
.simf input,.simf select,.trs select,input[type=number],input[type=date],input.search,select{background:var(--card2)!important;color:var(--txt)!important;border:1px solid var(--line2)!important;border-radius:12px!important}
input.search{padding:12px 14px!important;font-size:15px}
input:focus,select:focus{outline:2px solid var(--acc);outline-offset:1px}
.sumcard{border-radius:24px!important;padding:16px 18px;position:relative;overflow:hidden}
.sumcard::before{content:'';position:absolute;inset:0;border-radius:inherit;padding:1px;background:var(--grad);-webkit-mask:linear-gradient(#000 0 0) content-box,linear-gradient(#000 0 0);-webkit-mask-composite:xor;mask-composite:exclude;opacity:.55;pointer-events:none}
.scv{font-size:44px;letter-spacing:-.04em}
.scg{background:var(--card2);border:1px solid var(--line)}
.scg b{font-size:18px;letter-spacing:-.02em}
.sbar{height:10px;border-radius:999px}
.sbar i{width:6px;height:20px;top:-5px;border-radius:4px;background:var(--txt);box-shadow:0 0 0 3px var(--bg),0 0 14px var(--acc)}
.tabbar{background:var(--hdr)!important;backdrop-filter:saturate(1.6) blur(18px);-webkit-backdrop-filter:saturate(1.6) blur(18px);border-top:1px solid var(--line)}
.tabbar button{border-radius:14px;transition:color .2s,background .2s}
.tabbar button.on{background:transparent;color:var(--txt)}
.tabbar button.on i{filter:none;opacity:1;transform:translateY(-1px)}
.tabbar button.on::after{content:'';display:block;width:22px;height:3px;border-radius:3px;background:var(--grad);margin-top:2px}
.tabtitle{font-size:24px;font-weight:800;letter-spacing:-.03em}
#dmain>:not(.tabhide){animation:fadeUp .38s cubic-bezier(.2,.7,.2,1) both}
#dmain>:nth-child(3){animation-delay:.04s}#dmain>:nth-child(4){animation-delay:.08s}#dmain>:nth-child(5){animation-delay:.12s}
@keyframes fadeUp{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}
#list li.row{animation:fadeUp .35s both}
.clogo{width:30px;height:30px;border-radius:50%;flex:none;display:inline-flex;align-items:center;justify-content:center;position:relative;overflow:hidden;
  background:var(--grad);color:#fff;font-weight:800;font-size:13px;vertical-align:middle;margin-right:8px;box-shadow:0 2px 8px rgba(0,0,0,.15)}
.clogo::before{content:attr(data-l)}
.clogo img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;background:#fff}
.nm{display:flex;flex-wrap:wrap;align-items:center}.nm .px,.nm .bar{flex-basis:100%}
.nm b{font-weight:700;letter-spacing:-.01em}
.fresh{background:var(--card)!important;border-color:var(--line2)!important;border-radius:12px!important}
.mb{background:var(--card)!important;border:1px solid var(--line);border-radius:12px}
.note,.mut{color:var(--mut)}
#splash{position:fixed;inset:0;z-index:100;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:14px;background:var(--bg);transition:opacity .5s,visibility .5s}
#splash.gone{opacity:0;visibility:hidden}
#splash .lg{width:76px;height:76px;border-radius:22px;background:var(--grad);display:flex;align-items:center;justify-content:center;box-shadow:var(--glow);animation:pulse 1.4s ease-in-out infinite}
#splash b{font-size:22px;font-weight:800;letter-spacing:-.02em}
#splash small{color:var(--mut);font-size:13px}
#splash .ld{width:120px;height:3px;border-radius:3px;background:var(--line2);overflow:hidden;position:relative}
#splash .ld::after{content:'';position:absolute;inset:0;width:40%;background:var(--grad);animation:ld 1.1s ease-in-out infinite}
@keyframes ld{from{transform:translateX(-100%)}to{transform:translateX(250%)}}
@keyframes pulse{50%{transform:scale(1.06)}}
html[data-theme=light] .chip.on[style*="--c"]{color:#111!important}
html[data-theme=light] .sc2{opacity:.7}
html[data-theme=light] .stbadge b{color:#a21caf}
.hrow{flex-wrap:nowrap;min-width:0}.hrow h1{min-width:0;flex-shrink:1}.hrow .hr{min-width:0;flex-shrink:1}.hrow .fresh{font-size:11.5px;padding:6px 10px;min-width:0;max-width:46vw;overflow:hidden;text-overflow:ellipsis}
html[data-theme=light] .tradew table td,html[data-theme=light] #trades th{background:transparent}
html[data-theme=light] #trades th{background:var(--card2)}
html[data-theme=light] .bub{box-shadow:0 2px 8px rgba(15,23,42,.18)}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}

/* ---- v36 */
.verline{font-size:11px;color:var(--mut);margin-top:6px;text-align:center}
#verline2{margin:12px 14px 0}
.rank.rk1 th:first-child,.rank.rk1 td.rnm{text-align:left;position:sticky;left:0;z-index:1;background:var(--card2);white-space:normal;min-width:150px;max-width:220px}
.rank.rk1 td.rnm .rapply{margin-top:5px}
.rank.rk1 td.rnm small{display:inline-block;line-height:1.35;margin-top:2px}
.phasecard{margin:10px 0;padding:12px;border-radius:16px;background:var(--card2);border:1px solid var(--line)}
.pcnow{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 10px}
.pcnow small{flex-basis:100%;color:var(--mut);font-size:11px;font-weight:600}
.pcnow b{font-size:22px;color:var(--pc);letter-spacing:-.02em}.pcnow span{font-size:12px;color:var(--mut)}.pcnow em{font-style:normal;font-weight:600;flex-basis:100%}
.pcrules{display:grid;grid-template-columns:1fr 1fr 1fr;gap:6px;margin-top:10px}
.pcrules div{padding:8px;border-radius:12px;border:1px solid var(--line);font-size:11.5px;display:flex;flex-direction:column;gap:2px;opacity:.75}
.pcrules div.on{opacity:1;border-color:var(--acc);box-shadow:var(--glow)}
.pcrules i{width:10px;height:10px;border-radius:50%;display:inline-block}
.pcrules b{font-size:12.5px}
@media (min-width:1000px){ #dmain .sec,#dmain .sumcard,#dmain .phasecard{grid-column:1/-1} .tradew{max-height:none} }
/* ---- v37: Tabellen als Karten auf dem Handy, Bericht */
#reportbox{border:1px solid var(--acc)}
@media (max-width:699px){
  .tradew:has(table.cards),.tw:has(table.cards){overflow:visible;max-height:none}
  table.cards,table.cards tbody{display:block;width:100%}
  table.cards tr:has(th){display:none}
  table.cards tr{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px 10px;padding:12px;margin:10px 0;border:1px solid var(--line);border-radius:16px;background:var(--card2)}
  table.cards td{display:block;text-align:left!important;border:0!important;padding:0!important;white-space:normal!important;position:static!important;min-width:0!important;max-width:none!important;background:none!important;font-size:12.5px}
  table.cards td[data-l]::before{content:attr(data-l);display:block;font-size:10.5px;color:var(--mut);font-weight:600;margin-bottom:1px}
  table.cards td.full,table.cards td.rnm{grid-column:1/-1}
  #all.cards td:nth-child(3){grid-column:1/-1;order:-1}
  #all.cards td.cb{display:flex;gap:6px;align-items:center}
  #all.cards td.srcc{grid-column:span 2}
  #all.cards tr.grow{display:block;background:none;border:0;padding:4px 0;margin:14px 0 0}
  table.rk1.cards td.rnm{font-size:14px}
  #all.cards{min-width:0!important;width:100%!important}
  table.cards tr{box-sizing:border-box;width:100%}
  #all.cards .wcell{align-items:flex-start}
  #all.cards td.cb small.ovt{margin-left:4px}
  #all.cards td{font-size:12px}
}

/* ---- v39: nichts darf die Seite seitlich verschieben */
html,body{overflow-x:hidden;max-width:100%}
#detail,#dmain{overflow-x:hidden}
#dmain>*{min-width:0;max-width:100%}
.sec,.box,.sumcard{min-width:0;max-width:100%;box-sizing:border-box}
.tradew,.tw,.diag,.tpa,#tpa,#pairs,#mgrid{max-width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch}
.sec table{max-width:none}
@media (max-width:699px){
  .per{font-size:10px}
  .per td,.per th{padding:3px 2px!important;min-width:0!important}
  #mgrid table.per{width:100%;table-layout:fixed}
  #mgrid table.per td:first-child,#mgrid table.per th:first-child{width:30px}
  .diag table{font-size:11px}
}

.patbar{margin:6px 10px 0;flex-wrap:nowrap;overflow-x:auto;padding-bottom:2px}
.patbar .chip{white-space:nowrap}.patbar small{opacity:.7;margin-left:2px}

.rprog{height:8px;border-radius:6px;background:var(--line,rgba(127,127,127,.25));overflow:hidden;margin:6px 0 4px}.rprog i{display:block;height:100%;background:linear-gradient(90deg,#22c55e,#38bdf8);transition:width .4s}
#repopt .chk{font-size:13px}

tr.weeded td{opacity:.5}
.wdtag{font-size:10px;padding:1px 5px;border-radius:6px;background:rgba(148,163,184,.18);color:var(--mut);white-space:nowrap}
.wdtag.up{background:rgba(74,222,128,.15);color:#4ade80}

.hrow h1{flex-wrap:wrap;row-gap:0}
.hver{flex-basis:100%;display:block;font-size:10px;font-weight:500;color:var(--mut);margin:-2px 0 0;padding:0;border:0;white-space:nowrap;letter-spacing:0;overflow:hidden;text-overflow:ellipsis}
.hver2{font-size:10px;color:var(--mut);margin-top:1px;white-space:nowrap}
.zbtn{position:absolute;left:6px;top:6px;z-index:8;display:flex;gap:4px}.zbtn button{min-width:34px;height:28px;border-radius:8px;border:1px solid var(--line);background:var(--card2);color:var(--txt);font-size:12px;opacity:.85;touch-action:manipulation}
body.novar .mseg,body.novar #wmodes,body.novar .chips:has(> .mseg){display:none!important}
.vl.cyc.prov{opacity:.45;border-left-style:dashed!important}
.ctag.prov{opacity:.85;border-style:dashed!important;font-weight:600;white-space:normal!important;height:auto!important;overflow:visible!important;text-overflow:clip!important}
.mkst{cursor:pointer}
.mkc{margin:6px 14px 4px;padding:10px;border-radius:12px;background:var(--card);border:1px solid var(--line)}
.mkh{display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;font-size:13px}
.mkh .seg button{font-size:11px;padding:3px 8px}
.mksvg{width:100%;height:170px;display:block}
.axtop{position:sticky;top:0;z-index:30;height:38px;margin:4px 0 2px;border-radius:10px;touch-action:none;user-select:none;-webkit-user-select:none;
background:linear-gradient(90deg,rgba(96,165,250,.22),rgba(96,165,250,.10),rgba(96,165,250,.22)),var(--card);border:1px solid rgba(96,165,250,.45);backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);
display:flex;align-items:center;justify-content:space-between;padding:0 10px;font-size:11px;color:#93c5fd}
.axtop span{pointer-events:none}.axtop b{pointer-events:none;font-weight:600;color:var(--txt);font-size:11px}
.ohlc{min-height:18px;font-size:11px;padding:2px 4px;white-space:nowrap;overflow-x:auto;scrollbar-width:none}
.ohlc b{font-weight:700;margin-right:4px}
.axtag{position:absolute;z-index:4;font-size:10.5px;font-weight:700;padding:2px 5px;border-radius:5px;background:#2563eb;color:#fff;white-space:nowrap;pointer-events:none;line-height:16px}
.axtag.py{right:0;min-width:70px;text-align:center}
.axtag.dx{min-width:110px;text-align:center}
.isearch{margin:6px 0 4px!important;width:100%}
@media (max-width:699px){
  #all.cards tr.irow:not(.open){grid-template-columns:minmax(0,1fr) auto;padding:9px 12px;margin:5px 0;align-items:center}
  #all.cards tr.irow:not(.open)>td{display:none}
  #all.cards tr.irow:not(.open)>td:nth-child(3){display:block;grid-column:auto;order:0}
  #all.cards tr.irow:not(.open)>td:nth-child(4){display:block;order:1}
  #all.cards tr.irow:not(.open)>td:nth-child(4)::before{display:none}
  #all.cards tr.irow:not(.open) .idesc,#all.cards tr.irow:not(.open) .idesc+br{display:none}
  #all.cards tr.irow:not(.open) td:nth-child(3) .lnk::after{content:" ▾";color:var(--mut)}
  #all.cards tr.irow.open td:nth-child(3) .lnk::after{content:" (Details)";color:var(--acc);font-size:11px}
}
@media (max-width:699px){#all.cards tr.irow:not(.open)>td:nth-child(3)::before{display:none}}
@media (max-width:699px){#dmain{overflow:visible!important;overflow-x:clip!important}}   /* v62: sonst klebt die Schiebe-Leiste nicht */
</style>
</head>
<body>
.ohtr{white-space:normal;margin-top:2px;line-height:1.35}
<div id="splash"><div class="lg"><svg viewBox="0 0 100 100" width="46" height="46"><path d="M14 72 L38 46 L54 60 L86 26" stroke="#fff" stroke-width="10" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg></div><b>Krypto Score</b><small>Daten werden geladen …</small><div class="ld"></div></div>
<header>
  <div class="hrow"><h1><span class="brand">Krypto Score</span><span class="pro-badge">PRO</span><span class="hver">V68<span class="hvd"></span></span></h1><div class="hr"><button class="thbtn" data-theme-tg aria-label="Hell/Dunkel umschalten">◐</button><button class="fresh" id="ref"></button></div></div>
  <div class="mbar" id="mbar"></div>
  <input class="search" id="q" type="search" placeholder="Coin suchen (z. B. BTC, Solana)…" autocomplete="off">
  <div class="chips"><span class="lbl">Währung:</span><div class="seg cseg"><button data-c="USD">$</button><button data-c="EUR">€</button></div></div>
  <div class="chips" id="sort"><span class="lbl">Sortieren:</span>
    <button class="chip" data-o="mc">Marktkap.</button>
    <button class="chip" data-o="hi">Kaufsignal zuerst</button>
    <button class="chip" data-o="lo">Verkaufssignal zuerst</button>
    <button class="chip" id="favTop">★ Favoriten oben</button>
  </div>
  <div class="chips" id="chips">
    <button class="chip on" data-f="all">Alle</button>
    <button class="chip b" data-f="buy">Kaufzone ≥80</button>
    <button class="chip" data-f="pos">Kauf 60–80</button>
    <button class="chip" data-f="neu">Neutral</button>
    <button class="chip" data-f="neg">Verkauf 30–40</button>
    <button class="chip s" data-f="sell">Verkaufszone ≤30</button>
  </div>
</header>
<div class="stats" id="stats"></div>
<ul id="list"></ul>
<div class="sec exp" style="margin:0 10px 14px"><details><summary>Wie entsteht der Score?</summary><div class="expc"></div></details></div>
<footer>Keine Anlageberatung.<div class="verline">Version 68 · 04.12.2026 01:20</div></footer>

<div id="detail">
  <div class="dh">
    <div class="top">
      <button class="back" id="back" aria-label="Zurück">‹</button>
      <div class="t"><b id="dt"></b><div id="ds"></div><div class="hver2">Version 68<span class="hvd"></span></div></div>
      <button class="fresh" id="ref2"></button>
      <div class="sc" id="dsc"></div>
    </div>
    <div class="chips" id="tfc"></div>
  </div>
  <div id="dmain">
  <div class="modebar" id="modebar"><span class="tabtitle" id="tabtitle">Übersicht</span><span style="display:flex;gap:8px;align-items:center"><button class="thbtn" data-rep="short" aria-label="Bericht für Claude kopieren" title="Bericht für Claude kopieren">📋</button><button class="thbtn" data-theme-tg aria-label="Hell/Dunkel umschalten">◐</button><div class="seg" id="proseg"><button data-pro="0">Einfach</button><button data-pro="1">Profi</button></div></span></div>
  <div class="sumcard" id="sumcard"></div>
  <div class="box"><h3><div class="seg sseg" id="sseg"><button data-s="L">Haupt</button><button data-s="T">Zeitrahmen</button></div>
    <span style="display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end"><button class="pic" id="tgPat" aria-label="Chartmuster und Trendlinien" title="Chartmuster und Trendlinien"><svg viewBox="0 0 24 24" width="18" height="18"><polyline points="2,17 7,9 11,14 16,5 22,11" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><line x1="2" y1="21" x2="22" y2="13" stroke="#c084fc" stroke-width="1.8" stroke-dasharray="3 2"/></svg></button><button class="pic" id="tgLine" aria-label="Kerzen oder Linie" title="Kerzen oder Linie"><svg viewBox="0 0 24 24" width="18" height="18" id="icLine"></svg></button><button class="pic" id="tgZov" aria-label="Score über den Kurs legen" title="Score über den Kurs legen"><svg viewBox="0 0 24 24" width="18" height="18"><polyline points="2,16 7,10 12,13 17,6 22,9" fill="none" stroke="#e2e8f0" stroke-width="1.6"/><polyline points="2,8 7,14 12,11 17,18 22,15" fill="none" stroke="#ef4444" stroke-width="1.6" stroke-dasharray="2 2"/></svg></button><button class="pic" id="tgMeas" aria-label="Messen" title="Messen"><svg viewBox="0 0 24 24" width="18" height="18"><rect x="2" y="8" width="20" height="8" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M6 8v4M10 8v3M14 8v4M18 8v3" stroke="currentColor" stroke-width="1.4"/></svg></button><button class="pic" id="tgAuto" aria-label="Preisskala automatisch" title="Preisskala automatisch" style="display:none;width:auto;padding:0 6px;font-size:11px">↕ Auto</button><button class="pic" id="tgDraw" aria-label="Linien zeichnen" title="Linien zeichnen"><svg viewBox="0 0 24 24" width="18" height="18"><path d="M4 20l4-1 11-11-3-3L5 16z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg></button><button class="addb" id="addp">+ Indikator</button><button class="chip sm" id="now">Jetzt ⇥</button></span></h3>
    <button class="bestall" id="bestAll">★ Alles auf die beste Einstellung</button>
    <div class="chips patbar" id="patbar" style="display:none"></div>
    <div class="opts" id="opts">
      <button class="chip sm" id="tgBZ" style="--c:#4ade80">Kaufzone</button><button class="chip sm" id="tgSZ" style="--c:#f87171">Verkaufszone</button><button class="chip sm" id="tgTZ" style="--c:#facc15" title="Statt der Score-Zonen die Zielzonen aus Chartmustern und Elliott (Preis × Zeitfenster) zeigen">Zielzonen</button>
      <button class="chip sm adv" id="tgFC" style="--c:#a78bfa">Prognose</button>
      <span class="fcset adv" id="fcset"><input type="range" id="fcR" min="0" max="1000" step="1" aria-label="Prognose-Weite"><input type="number" id="fcD" min="0" max="365" inputmode="numeric" aria-label="Tage"><small>T</small><input type="number" id="fcHh" min="0" max="23" inputmode="numeric" aria-label="Stunden"><small>Std</small><button class="pbt" id="fcInfo" aria-label="Erklärung zur Prognose">ⓘ</button><select id="fcP"><option value="50">50 %</option><option value="80">80 %</option><option value="90">90 %</option></select></span>
      <button class="chip sm" id="tgSim" style="--c:#e879f9">Simulation</button><button class="chip sm" id="tgZw" style="--c:#facc15">Score-Fenster</button>
      <button class="chip sm adv" id="tgPiv">Hochs/Tiefs</button>
      <span class="thr adv" id="thrw"><input type="range" id="thr" min="3" max="80" step="1"><b id="thrv"></b></span>
      <button class="chip sm adv" id="tgCyc" style="--c:#eab308">₿-Zyklus <span style="color:#eab308">▲</span><span style="color:#22d3ee">▼</span></button>
      <div class="seg cseg adv"><button data-c="USD">$</button><button data-c="EUR">€</button></div>
      <span id="mas" class="adv" style="display:none"></span>
      <button class="chip sm" id="optMore" aria-label="Weitere Chart-Optionen">⋯ mehr</button>
    </div>
    <div class="mres" id="mres"></div>
    <div class="srcline" id="srcline"></div>
    <div class="stbadge" id="stbadge" style="display:none"></div>
    <div class="drwbar" id="drwbar" style="display:none"></div>
    <div class="axtop" id="axtop"><span>◀ ziehen = schieben ▶</span><b id="axrng"></b></div>
    <div class="ohlc" id="ohlc"></div>
    <div class="cwrap" id="cwrap"></div>
    <div class="msg" id="noz" style="display:none">Für diesen Zeitrahmen gibt es zu wenige Kerzen für einen Score.</div>
  </div>
  <div class="sec" id="tfsbox"><details data-k="tfs"><summary>Scores je Zeitrahmen</summary><div id="tfs"></div>
    <p class="note">Das Score-Fenster zeigt immer den Gesamt-Score des gewählten Modus. Jeder Zeitrahmen hat zusätzlich einen eigenen Score – mit dem Schalter legst du seine Kurve ins Score-Fenster.</p></details></div>
  <div class="sec" id="ibox" style="display:none"><div id="ibody"></div></div>
  <div class="sec" id="simbox"><details data-k="sim" open><summary>Simulation (Backtest) mit diesen Signalen</summary>
    <div class="simplehint">Einfach-Modus: nur Strategie, Ziel, Start und Budget. Alle Feineinstellungen (Tranchen, Steuern, Hebel, Crash-Netz …) im <button class="chip sm" data-pro="1">Profi-Modus</button></div>
    <div class="simf">
      <label>Strategie<select id="simStrat"><option value="hhhl">Higher Lows (Kauf am höheren Tief, Stop darunter)</option><option value="trendxn">Trendfolge Plus ohne Zyklus-Verstärker</option><option value="lgap">Liquiditätslücke (Hebel in dünne Zonen, Dollar-Konto)</option><option value="lgapm">Liquiditätslücke mit Musterausbruch · mit Hebel</option><option value="lgapb">Bitcoin halten + Lücken-Trades (Sicherheit: BTC) · mit Hebel</option><option value="lgapu">Bitcoin halten + Lücken-Trades (Short gegen BTC, Long gegen Dollar) · mit Hebel</option><option value="trendx">Trendfolge Plus (Wochentrend, Stufen, Schwankung, Zyklus)</option><option value="trendxs">Trendfolge Plus Long + Short (Futures)</option><option value="anti">Antizyklisch (vom großen Tief abbauen, oben Bargeld)</option><option value="antis">Antizyklisch mit 5×-Tranchen (nach Liquidation neu) · mit Hebel</option><option value="antil">Antizyklisch mit 5×-Tranchen (höchstens 3 Versuche) · mit Hebel</option><option value="lline">Lange Trendlinien (Kauf an Mehrjahres-Unterstützung)</option><option value="tlr">Trendlinien-Retest (Futures, Fixrisiko, gleich voll) · mit Hebel</option><option value="tlrs">Trendlinien-Retest (Futures, Fixrisiko, hochskalieren) · mit Hebel</option><option value="trendf">Trendfolge + Filter (Bestätigung durch einen Indikator)</option><option value="combo">Kombi (Phasen + Top-Indikatoren + Wendepunkte + Crash-Netz)</option><option value="tranche">Tranchen (feste Beträge je Stufe)</option><option value="pyra">Pyramide (Futures, Retest + Nachkauf aus Gewinn) · mit Hebel</option><option value="tpyra">Trend-Pyramide (Futures, Hebel 1, Gewinne hochskalieren)</option><option value="short">Short-Tranchen (Futures) · mit Hebel</option><option value="trends">Trendfolge + Score (ohne Hebel)</option><option value="cross">Kreuzung zweier Durchschnitte</option><option value="trend">Trendfolge (Durchschnitt, mit Puffer)</option><option value="sbtx">Score kaufen, Trend verkaufen</option><option value="dcaw">Sparplan nach Score (wöchentlich, Betrag je nach Score)</option><option value="dual">Doppel-Szenario (Chartmuster: Long + Short, falsche Seite beim Ausbruch schließen)</option><option value="cyc">Zyklus-Stufen (je tiefer unter dem Hoch, desto mehr kaufen)</option><option value="grid">Grid-Trading (Kauf- und Verkaufsstufen in festen Abständen)</option><option value="rebal">Rebalancing (feste Aufteilung BTC/Bargeld)</option><option value="volt">Schwankungs-Steuerung (weniger investiert, wenn es wild wird)</option><option value="rand">Zufallssignale (Messlatte)</option><option value="dca">Sparplan wöchentlich (Messlatte)</option><option value="dpyra">Tief-Pyramide (Kauf weit unter dem Hoch, Nachkauf aus Gewinn) · mit Hebel</option><option value="hedge">Absicherung (BTC halten, Short bei Verkaufssignal)</option><option value="phase">Phasen (Verhalten je Marktphase)</option></select></label>
      <label class="chk"><span>Ziel</span><select id="simGoal"><option value="usd">Ziel Geld (Gewinn in €/$)</option><option value="btc">Ziel BTC (mehr Bitcoin als Halten)</option></select></label>
      <label class="stDP">Erster Kauf ab − % unter Allzeithoch<input type="number" id="simDEnt" min="5" max="95" step="5"></label>
      <label class="stDP">Nachkauf je weitere − %<input type="number" id="simDStep" min="2" max="60" step="1"></label>
      <label class="stDP">Erste Tranche % vom Budget<input type="number" id="simDT" min="1" max="100" step="1"></label>
      <label class="stDP">Wachstum je Nachkauf ×<input type="number" id="simDGrow" min="1" max="3" step="0.25"></label>
      <label class="stDP">Rücksetzer für Nachkauf aufwärts %<input type="number" id="simDRb" min="2" max="30" step="1"></label>
      <label class="stDP">Höchster Hebel ×<input type="number" id="simDLev" min="1" max="5" step="0.5"></label>
      <label class="stFR">Fixrisiko % vom Kapital je Trade (0 = aus)<input type="number" id="simFr" min="0" max="10" step="0.25"></label>
      <label class="stH">Absichern % des Bestands<input type="number" id="simHPct" min="10" max="100" step="5"></label>
      <label class="stH">Absicherung auslösen durch<select id="simHTrig"><option value="sig">Score-Signale</option><option value="trend">Trendbruch (Schluss unter dem Durchschnitt)</option><option value="both">beides</option></select></label>
      <label class="stK">Kombi: Phase aufwärts<select id="simKU"><option value="hold">halten</option><option value="pyr">halten + Nachkauf aus Gewinn</option></select></label>
      <label class="stK">Kombi: Phase abwärts<select id="simKD"><option value="hedge">BTC absichern (Short)</option><option value="cash">Bargeld</option><option value="short">Short (Futures)</option></select></label>
      <label class="stK">Kombi: Schwellen<select id="simKTp"><option value="1">aus Wendepunkten</option><option value="0">wie „Signale &amp; Tranchen“</option></select></label>
      <label class="stK">Kombi: Score<select id="simKTop"><option value="1">nur Top-Indikatoren</option><option value="0">normaler Score</option></select></label>
      <label class="stK">Kombi: Crash-Netz<select id="simKCn"><option value="1">an</option><option value="0">aus</option></select></label>
      <label class="stTF">Filter-Indikator<select id="simFInd"></select></label>
      <label class="stTF">Filter-Zone ab (Teil-Score)<input type="number" id="simFTh" min="50" max="90" step="5"></label>
      <label class="stTF">Filter wirkt<select id="simFMode"><option value="in">nur beim Einstieg</option><option value="both">beim Ein- und Ausstieg</option></select></label>
      <label class="stRB">BTC-Anteil Ziel %<input type="number" id="simRbW" min="5" max="95" step="5"></label>
      <label class="stRB">Zurücktauschen ab Abweichung %-Pkt<input type="number" id="simRbB" min="1" max="40" step="1"></label>
      <label class="stVT">Ziel-Schwankung % p. a.<input type="number" id="simVtT" min="10" max="150" step="5"></label>
      <label class="stVT">Messzeitraum (Kerzen)<input type="number" id="simVtN" min="5" max="200" step="5"></label>
      <label class="stDW">Score-Spanne für ×2 (Punkte)<input type="number" id="simDwK" min="5" max="60" step="5"></label>
      <label class="stDW">Höchstens ×<input type="number" id="simDwMax" min="1" max="10" step="0.5"></label>
      <label class="stSTP chk"><input type="checkbox" id="simSTp"> Verkaufsschwelle aus der Wendepunkt-Analyse (mit Bestätigung)</label>
      <label class="stDS">Einsatz je Muster % des Bargelds<input type="number" id="simDsS" min="5" max="100" step="5"></label>
      <label class="stDS">Muster<select id="simDsF"><option value="all">alle Muster</option><option value="good">nur Muster, die bisher ≥ 55 % trafen</option></select></label>
      <label class="stDS">Nach Retest hochskalieren<select id="simDsRt"><option value="1">ja</option><option value="0">nein</option></select></label>
      <label class="stDS">Hebel<input type="number" id="simDsL" min="1" max="5" step="1"></label>
      <label class="stCY">Zyklus-Maßstab<select id="simCyM"><option value="trend">Trend der bisherigen Zyklen fortgeschrieben</option><option value="avg">Durchschnitt der Zyklen</option><option value="last">nur letzter Zyklus</option></select></label>
      <label class="stCY">Kaufstufen wachsen um Faktor<input type="number" id="simCyG" min="1" max="4" step="0.5"></label>
      <label class="stCY">Start: Anteil sofort in BTC %<input type="number" id="simCyS" min="0" max="100" step="10"></label>
      <label class="stGR">Stufen-Abstand %<input type="number" id="simGStep" min="0.5" max="30" step="0.5"></label>
      <label class="stGR">Stufen je Richtung<input type="number" id="simGN" min="2" max="40" step="1"></label>
      <label class="stGR">Kurs verlässt das Grid<select id="simGRe"><option value="yes">Grid neu um den Kurs legen</option><option value="no">Grid bleibt stehen</option></select></label>
      <label class="stPH">Phase aufwärts<select id="simPhU"><option value="hold">halten</option><option value="sig">Score-Signale</option><option value="cash">Bargeld</option></select></label>
      <label class="stPH">Phase seitwärts<select id="simPhS"><option value="sig">Score-Signale</option><option value="hold">halten</option><option value="cash">Bargeld</option></select></label>
      <label class="stPH">Phase abwärts<select id="simPhD"><option value="cash">Bargeld</option><option value="sig">Score-Signale</option><option value="short">Short (Futures)</option><option value="hold">halten</option></select></label>
      <label class="stLS2">Long-Budget %<input type="number" id="simLsL" min="0" max="100" step="5"></label>
      <label class="stLS">Short-Budget %<input type="number" id="simLsS" min="0" max="100" step="5"></label>
      <label class="stLS">Tranche % vom Budget<input type="number" id="simLsT" min="0.5" max="100" step="0.5"></label>
      <label class="stLS">Schließen je Gegensignal %<input type="number" id="simLsC" min="5" max="100" step="5"></label>
      <label class="stT">Durchschnitt (Kerzen)<input type="number" id="simTrN" min="5" max="1000" step="5"></label>
      <label class="stTB">Puffer %<input type="number" id="simTrB" min="0" max="20" step="0.5"></label>
      <label class="stCR">schneller Durchschnitt (Kerzen)<input type="number" id="simTrF" min="3" max="500" step="1"></label>
      <label class="stTS">Grundposition beim Trendstart %<input type="number" id="simTsInit" min="0" max="100" step="5"></label>
      <label class="stTS">Nachkauf je Kaufsignal % vom Geld<input type="number" id="simTsAdd" min="0" max="100" step="5"></label>
      <label class="stTS">Teilverkauf je Verkaufssignal %<input type="number" id="simTsPart" min="0" max="100" step="5"></label>
      <label class="stRE">Wiedereinstieg ab + % über letztem Verkauf (0 = aus)<input type="number" id="simRe" min="0" max="100" step="1"></label>
      <label class="stRE">Rückkauf je Stufe % vom Geld<input type="number" id="simReAmt" min="5" max="100" step="5"></label>
      <label class="stBB">Tranchengröße bezogen auf<select id="simBBase"><option value="start">Startkapital (immer gleich)</option><option value="equity">aktuelles Gesamtvermögen</option><option value="cash">freies Bargeld (investierbar)</option></select></label>
      <label class="stBB">Wachstum je tieferem Kauf ×<input type="number" id="simBGrow" min="1" max="3" step="0.1"></label>
      <label class="chk stCN"><input type="checkbox" id="simCn"> Crash-Netz (Kauf-Stufen weit unter dem Kurs für Blitzcrashs)</label>
      <label class="stCN2">Netz-Budget % vom Kapital<input type="number" id="simCnBud" min="2" max="50" step="1"></label>
      <label class="stCN2">Stufenabstand × ATR<input type="number" id="simCnK" min="1" max="10" step="0.5"></label>
      <label class="stCN2">Wachstum je Stufe ×<input type="number" id="simCnF" min="1" max="3" step="0.1"></label>
      <label class="stCN2">Nach dem Kauf<select id="simCnX"><option value="b">Rückprall-Variante</option><option value="h">Halte-Variante (bis Verkaufssignal)</option></select></label>
      <label class="stCN2">Rückprall: verkaufen bei % aufgeholt<input type="number" id="simCnR" min="10" max="100" step="5"></label>
      <label class="chk stF"><input type="checkbox" id="simTf"> Trendfilter (nur long über, nur short unter dem Durchschnitt)</label>
      <label class="stF">Mindest-Chance/Risiko (0 = aus)<input type="number" id="simCrv" min="0" max="10" step="0.5"></label>
      <label class="stD">Anteil je Signal %<input type="number" id="simDPct" min="0.5" max="100" step="0.5"></label>
      <label class="stP">Einsatz vom Cash %<input type="number" id="simPStake" min="5" max="100" step="5"></label>
      <label class="stP">Stop unter Ausbruchslinie %<input type="number" id="simPStop" min="0.5" max="30" step="0.5"></label>
      <label class="stP">Nachkauf alle + %<input type="number" id="simPAdd" min="1" max="100" step="1"></label>
      <label class="stP">Max. Nachkäufe<input type="number" id="simPMax" min="0" max="10" step="1"></label>
      <label class="stP">Retest-Fenster Kerzen<input type="number" id="simPRet" min="2" max="200" step="1"></label>
      <label>Start<input type="date" id="simStart"></label>
      <label>Budget<input type="number" id="simBudget" min="1" step="100"></label>
      <label>Produkt<select id="simProd"><option value="spot">Spot (Krypto direkt)</option><option value="etpL">ETP mit Lieferanspruch (physisch, wie Spot)</option><option value="etp">ETP/ETN ohne Lieferanspruch</option><option value="fut">Futures (z. B. Bitget)</option></select></label>
      <label>Gebühr % pro Trade<input type="number" id="simFee" min="0" step="0.01"></label>
      <label>Schlupf % pro Trade<input type="number" id="simSlip" min="0" step="0.01"></label>
      <label class="futonly">Hebel<input type="number" id="simLev" min="1" max="20" step="1"></label>
      <label class="futonly">Finanzierung % p. a.<input type="number" id="simFund" min="0" step="0.5"></label>
      <label class="spotonly">Pers. Steuersatz % <small class="mut">(Grundeinstellung 35)</small><input type="number" id="simTaxP" min="0" max="60" step="0.5"></label>
      <label class="spotonly">Freigrenze € / Jahr<input type="number" id="simFreeP" min="0" step="100"></label>
      <label class="capOnly">Abgeltungsteuer %<input type="number" id="simTaxC" min="0" max="60" step="0.005"></label>
      <label class="capOnly">Sparerpauschbetrag €<input type="number" id="simFreeC" min="0" step="100"></label>
      <label>Steuerregel<select id="simRule"><option value="now">geltendes Recht (Haltefrist 1 Jahr)</option><option value="reform">Szenario Reform: Abgeltungsteuer ohne Haltefrist</option></select></label>
      <label>Kirchensteuer<select id="simKist"><option value="0">keine</option><option value="8">8 % (BY, BW)</option><option value="9">9 % (übrige Länder)</option></select></label>
      <label class="chk"><input type="checkbox" id="simMar"> verheiratet, Zusammenveranlagung</label>
    </div>
    <div class="phasecard" id="phasecard" style="display:none"></div>
    <div class="taxbox" id="taxbox"></div>
    <div class="msg" id="simoff" style="display:none">Die Simulation ist ausgeschaltet. Einschalten mit dem Schalter „Simulation“ über dem Chart.</div>
    <div class="grid3" id="simres" style="margin-top:10px"></div>
    <p class="note" id="simnote" style="margin:8px 0 0"></p>
    <details style="margin-top:8px" data-k="trades"><summary>Trade-Übersicht</summary><div class="tradew"><table id="trades"></table></div></details>
  </details></div>
  <div class="sec" id="trbox"><details data-k="tr" open><summary>Signale &amp; Tranchen</summary>
    <div class="trkey" id="trkey"></div>
    <div class="optbox" id="optbox"></div>
    <div class="trg">
      <div class="trc"><b class="up">▲ Kauf</b>
        <label>Anzahl Tranchen<input type="number" id="bN" min="1" max="20" step="1"></label>
        <label>Kaufsignal ab Score unter<input type="number" id="bStart" min="0" max="50" step="0.5"></label>
        <label>Abstand je Tranche<input type="number" id="bStep" min="0" max="20" step="0.5"></label>
        <label>Neues Kaufsignal erst, wenn Score über<input type="number" id="bRe" min="1" max="100" step="1"></label>
        <label>Volumen je Tranche<span class="r2"><input type="number" id="bSize" min="0" step="1"><select id="bMode"><option value="pct">% vom Startkapital</option><option value="abs">Betrag</option></select></span></label>
      </div>
      <div class="trc"><b class="dn">▼ Verkauf</b>
        <label>Anzahl Tranchen<input type="number" id="sN" min="1" max="20" step="1"></label>
        <label>Verkaufssignal ab Score über<input type="number" id="sStart" min="50" max="100" step="0.5"></label>
        <label>Abstand je Tranche<input type="number" id="sStep" min="0" max="20" step="0.5"></label>
        <label>Neues Verkaufssignal erst, wenn Score unter<input type="number" id="sRe" min="0" max="99" step="1"></label>
        <label>Volumen je Tranche<span class="r2"><input type="number" id="sSize" min="0" step="1"><select id="sMode"><option value="pct">% der Position</option><option value="abs">Betrag</option></select></span></label>
        <label>Verkauf verzögern bis … % unter Hoch (0 = sofort verkaufen)<input type="number" id="sTrail" min="0" max="60" step="0.5"></label>
        <label class="chk"><input type="checkbox" id="sAll"> letzte Tranche verkauft alles</label>
      </div>
    </div>
    <div class="trg3">Signal an der Wende: Score dreht um mindestens <input type="number" id="tTurn" min="0" max="20" step="0.5"> Punkte zurück <span class="mut">(0 = schon beim Erreichen der Stufe). Wende und Verkaufs-Verzögerung verzögern beide – meist reicht eines.</span></div>
    <p class="note" id="trnote" style="margin:8px 0 0"></p>
  </details></div>
  <div class="sec" id="rankbox"><details data-k="rank" open><summary>Strategien im Vergleich (Rangliste)</summary>
    <div id="rank1"></div>
    <div id="rollbox" class="diag" style="margin-top:12px"></div>
    <div id="rankAll" style="margin-top:12px"></div>
  </details></div>
  <div class="sec" id="reportbox"><b>📋 Bericht für Claude</b>
    <div class="mut" style="margin:4px 0 8px;font-size:12.5px">Legt alle Einstellungen, Ergebnisse, Rangliste und Indikatoren dieses Coins als Text in die Zwischenablage – einfach im Chat einfügen. Für das Aussehen der Seite zusätzlich lange Screenshots schicken.</div>
    <div class="chips"><button class="chip sm" data-rep="short">📋 Kurz kopieren</button><button class="chip sm" data-rep="full">📋 Vollständig kopieren</button><button class="chip sm" data-rep="file">💾 Als Datei speichern</button></div>
    <div id="repoptbox"></div>
    <button class="bestall" data-rep="all" style="margin-top:6px">⬇ Alle Daten abrufen (alle Zeitrahmen, als Datei)</button>
    <div class="mut" style="font-size:12px">Rechnet alles selbst und liest jeden Zeitrahmen dieses Coins aus: Indikatoren mit Trefferquoten, Simulation, Wendepunkte, Rangliste und rollierende Analyse (je nach Häkchen), Chartmuster-Auswertung, Vorlauf zwischen Coins, alle Coins und den Status der Datenquellen. Das kann 10–20 Minuten dauern – Seite dabei offen lassen. Die Datei dann hier im Chat anhängen.</div>
    <div class="mut" id="repinfo" style="font-size:12px;margin-top:6px"></div></div>
  <div class="sec" id="cdlbox"><details data-k="cdl"><summary>Lange Kerzen &amp; Dochte (was passiert danach?)</summary><div id="cdl"><span class="mut">Öffnen zum Berechnen.</span></div></details></div>
  <div class="sec" id="patevbox"><details data-k="patev"><summary>Chartmuster-Auswertung</summary>
    <div id="patfb"></div>
    <div class="chips" id="patevSel" style="margin:6px 0"><button class="chip sm" data-pe="BTC">Bitcoin</button><button class="chip sm" data-pe="cur">geöffneter Coin</button><button class="chip sm" data-pe="all">alle Coins</button></div>
    <div id="patev"><span class="mut">Auswahl antippen.</span></div>
  </details></div>
  <div class="sec" id="llbox"><details data-k="ll"><summary>Vorlauf zwischen Coins (läuft ein Coin einem anderen voraus?)</summary><div id="llsel" class="chips" style="margin:6px 0"></div><div id="ll"><span class="mut">Öffnen zum Anzeigen.</span></div></details></div>
  <div class="sec" id="poolbox"><details data-k="pool"><summary>Muster über alle Coins (Langzeit-Auswertung: was zählt, was fliegt raus)</summary><div id="pool"><span class="mut">Öffnen zum Anzeigen.</span></div></details></div>
  <div class="sec" id="paperbox"><details data-k="paper"><summary>Papierdepot (11 feste Strategien, je 10.000 – seit Start ohne Rückblick)</summary><div id="paper"><span class="mut">Öffnen zum Berechnen.</span></div></details></div>
  <div class="sec" id="livebox"><details data-k="live"><summary>Live-Protokoll (Score so gespeichert, wie er damals berechnet wurde – ohne Rückblick)</summary><div id="live"><span class="mut">Öffnen zum Berechnen.</span></div></details></div>
  <div class="sec" id="pairbox"><details data-k="pair"><summary>Indikator-Kombinationen (treffen zwei zusammen besser?)</summary><div id="pairs"><span class="mut">Öffnen zum Berechnen.</span></div></details></div>
  <div class="sec" id="tpbox"><details data-k="tp"><summary>Wendepunkt-Analyse (Score an großen Hochs und Tiefs)</summary><div id="tpa"><span class="mut">Öffnen zum Berechnen.</span></div></details></div>
  <div class="sec" id="statbox"><details data-k="stat" open><summary>Bilanz der Signale (gesamte Historie, Standard-Tranchen)</summary><div class="grid2" id="stat"></div><div class="grid4" id="stat2"></div></details></div>
  <div class="sec" id="fbox"><details data-k="filt" open><summary>Filter &amp; Zyklen</summary><div class="grid2" id="filt"></div></details></div>
  <div class="sec" id="allbox"><details data-k="all" open><summary id="allsum">Alle Indikatoren</summary>
    <div class="chips" id="wmodes" style="margin:8px 0 4px"></div><div id="wmextra" class="wmextra"></div>
    <div class="chips" id="isort" style="margin:8px 0 4px"><span class="lbl">Sortieren:</span>
      <button class="chip sm" data-s="group">Gruppe</button><button class="chip sm" data-s="weight">Gewichtung</button><button class="chip sm" data-s="score">Score</button><button class="chip sm" data-s="lead">Vorlauf</button><button class="chip sm" data-s="hit">Treffer</button></div>
    <input class="search isearch" id="isq" type="search" placeholder="Indikator suchen (Name oder Beschreibung, z. B. MVRV, Zins, Liquidität) …" autocomplete="off">
    <div class="exbar" id="exbar"></div>
    <div class="tw"><table id="all"></table></div><p class="note" style="margin:6px 0 0" id="allnote"></p></details></div>
  <div class="sec exp" id="expbox"><details data-k="exp"><summary>Wie entsteht der Score?</summary><div class="expc"></div></details></div>
  <p class="verline" id="verline2">Krypto-Dashboard Version 68 · erstellt 04.12.2026 01:20 · Daten: <span id="verdata"></span></p>
  <p class="note" id="dnote">▲ K = Kauf, ▼ V = Verkauf (mit Nummer der Tranche) laut „Signale &amp; Tranchen“. Lila Linie im Kurs-Chart = Wert der Simulation, umgerechnet auf den Kurs am Startdatum. Grüne gestrichelte Linien = Kaufzone: geschätzter Preisbereich des Tiefs, sobald sich der Score der Kaufstufe nähert (nur aus früheren Fällen berechnet). Tippe in der Indikator-Liste auf einen Indikator oder eine Gruppe für Chart und Erklärung.
  Der Score nutzt nur Daten bis zur jeweiligen Kerze. Senkrechte gestrichelte Linien = echte Hochs (rot) und Tiefs (grün),
  die erst im Nachhinein feststehen. Datenquelle: <span id="src"></span>. Keine Anlageberatung.</p>
  </div>
  <nav class="tabbar" id="tabbar">
    <button data-tab="chart"><i>📈</i>Chart</button><button data-tab="strat"><i>🎯</i>Strategie</button><button data-tab="cmp"><i>🏆</i>Vergleich</button><button data-tab="ind"><i>🧮</i>Indikatoren</button><button data-tab="more"><i>⋯</i>Mehr</button>
  </nav>
  
</div>

<div id="sheet"><div class="in">
  <div class="shead"><b>Indikatoren unter dem Chart</b><button class="chip sm" id="sheetok">Fertig</button></div>
  <div id="sheetl"></div>
</div></div>

<script>window.DATA = __DATA__;</script>
<script src="https://unpkg.com/lightweight-charts@4.2.0/dist/lightweight-charts.standalone.production.js"
 onerror="var s=document.createElement('script');s.src='https://cdn.jsdelivr.net/npm/lightweight-charts@4.2.0/dist/lightweight-charts.standalone.production.js';document.head.appendChild(s)"></script>
<script>
(function(){
const D = window.DATA, BUY = D.buy, SELLS = D.sells, SELL = SELLS[0];
// Anzeige umgedreht: intern bleibt „hoch = Kauf“, gezeigt wird 0 = stark kaufen (unten, grün), 100 = stark verkaufen (oben, rot)
const dv = v => v == null || !isFinite(v) ? v : 100 - v, sn = v => v == null || !isFinite(+v) ? '–' : Math.round(100 - v);
const TFL = Object.fromEntries(D.tfs);
const SEC = {'1h':3600,'4h':14400,'1d':86400,'5d':432000,'1w':604800,'2w':1209600,'1M':2629800,'6M':15778800,'1y':31557600};
const $ = id => document.getElementById(id);
const CHC = () => document.documentElement.dataset.theme === 'light'
  ? {bg: '#ffffff', txt: '#64748b', grid: '#eef1f6', border: '#e2e6ef', line: '#0f172a', grey: '#94a3b8', dot: '#ffffff'}
  : {bg: '#0e1119', txt: '#8a93a8', grid: '#161a25', border: '#232838', line: '#e2e8f0', grey: '#4b5563', dot: '#0b0f17'};
const store = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return null; } };
let filter = 'all', query = '', ltf = 'g', ctf = store('ctf') || '4h', sortBy = store('sort') || 'mc';
let mode = 'long';   // v62: nur noch ein Score (Kurz/Lang entfällt)
let ccy = store('ccy') === 'EUR' ? 'EUR' : 'USD';
const TRDEF = {bN: 1, bStart: 80, bStep: 5, bRe: 50, bSize: 100, bMode: 'pct',
               sN: 3, sStart: 30, sStep: 10, sRe: 50, sSize: 33.3, sMode: 'pct', sAll: true, sTrail: 0, tTurn: 3};
// Einstellungen getrennt je Signalquelle (Kurz-Gesamt, Lang-Gesamt, Zeitrahmen-Score je Modus) und je Zeitrahmen
let ssrc = store('ssrc') === 'T' ? 'T' : 'L';   // v62: L = Hauptscore (Tag + Woche), T = Score des gewählten Zeitrahmens
const TRBASE = Object.assign({}, TRDEF); try { Object.assign(TRBASE, JSON.parse(store('tr2') || '{}')); } catch (e) {}
let TRALL = {}; try { TRALL = JSON.parse(store('tr3') || '{}') || {}; } catch (e) {}
const trKey = () => ssrc === 'T' ? `T|${mode}|${ctf}` : `${ssrc}|${ctf}`;
let TR = Object.assign({}, TRBASE), trCur = null;
var minTP = +(store('minTP') || 2), minLT = +(store('minLT') || 2);
var patAuto = store('patAuto') !== '0', patW = store('patW') !== '0';   // schwache Mustertypen erst ab mehr Berührungen   // Mindest-Berührungen: Musterlinien / eigene Linien
const SRCNAME = () => ssrc === 'L' ? 'Hauptscore (Tag + Woche)' : `Score ${TFL[ctf] || ctf}`;
const buyLv = () => { const out = []; for (let k = 0; k < TR.bN; k++) { const v = TR.bStart + k * TR.bStep; if (v <= 100 && !out.includes(v)) out.push(v); } return out; };
const sellLv = () => { const out = []; for (let k = 0; k < TR.sN; k++) { const v = TR.sStart - k * TR.sStep; if (v >= 0 && !out.includes(v)) out.push(v); } return out; };
let nB = 1, nS = 1;   // tatsächliche Anzahl Stufen (nach Grenzen)
// Tranchengröße aus der Zahl der wirklich erreichbaren Kaufstufen (z. B. 5 Stufen ab 80 im Abstand 10 → nur 80/90/100 = 3)
const nBOf = tr => { let n = 0; const seen = new Set(); for (let k = 0; k < (tr.bN || 1); k++) { const v = tr.bStart + k * tr.bStep; if (v <= 100 && !seen.has(v)) { seen.add(v); n++; } } return Math.max(1, n); };
const FX = D.fx || [];
function fxAt(t){ if (!FX.length) return null; const d = Math.floor(t / 86400); let lo = 0, hi = FX.length - 1;
  if (d <= FX[0][0]) return FX[0][1]; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (FX[m][0] <= d) lo = m; else hi = m - 1; } return FX[lo][1]; }
const fxNow = () => FX.length ? FX[FX.length - 1][1] : null;
const toC = (usd, t) => { if (usd == null || ccy !== 'EUR') return usd; const f = t == null ? fxNow() : fxAt(t); return f ? usd / f : usd; };
let mas = []; try { mas = JSON.parse(store('mas') || '[]') || []; } catch (e) { mas = []; }
const MA = [['e20', 'EMA 20', '#60a5fa'], ['s50', 'SMA 50', '#f59e0b'], ['s200', 'SMA 200', '#a78bfa'], ['w200', '200W-Ø', '#f472b6']];
let showPiv = store('piv') !== '0', showCyc = store('cyc') !== '0', zsel = store('zsel') === 'tf' ? 'tf' : 'g';
const thrGet = () => +(store('thr_' + mode) || (mode === 'long' ? 40 : 20));
let panes = []; try { panes = JSON.parse(store('panes') || '[]') || []; } catch (e) { panes = []; }
let cur = null, G = null, view = null, liveTs = 0, liveMap = null, reqId = 0, loadingOld = false;
const cache = {}, indCache = {};
const AXH = () => 34;   // v62: Zeitachse unten nur noch für die Datumsskala (Schieben jetzt oben über dem Chart)
const sfx = () => mode === 'long' ? 'l' : '';

const color = s => s == null ? '#4b5563' : s >= BUY ? '#22c55e' : s >= 60 ? '#84cc16' : s > 40 ? '#eab308' : s > SELL ? '#f97316' : '#ef4444';
const label = s => s == null ? 'kein Score' : s >= BUY ? 'Kaufzone' : s >= 60 ? 'Kauf' : s > 40 ? 'Neutral' : s > SELL ? 'Verkauf' : 'Verkaufszone';
function price(p){
  if (p == null || !isFinite(p)) return '–';
  if (Math.abs(p) >= 1e9) { const big = Math.abs(p) >= 1e12, s = (p / (big ? 1e12 : 1e9)).toLocaleString('de-DE', {minimumFractionDigits: 3, maximumFractionDigits: 3}) + (big ? ' Bio.' : ' Mrd.');
    return ccy === 'EUR' ? s + ' €' : s + ' $'; }
  const a = Math.abs(p), d = a >= 1000 ? 0 : a >= 1 ? 2 : a >= 0.01 ? 4 : 8;
  const s = p.toLocaleString('de-DE', {minimumFractionDigits: d, maximumFractionDigits: d});
  return ccy === 'EUR' ? s + ' €' : '$' + s;
}
const money = p => p == null || !isFinite(p) ? '–' : (ccy === 'EUR' ? Math.round(p).toLocaleString('de-DE') + ' €' : '$' + Math.round(p).toLocaleString('de-DE'));
const pct = x => x == null || !isFinite(x) ? '' : (x >= 0 ? '+' : '') + x.toFixed(2).replace('.', ',') + ' %';
const num = x => x == null || !isFinite(x) ? '–' : Math.abs(x) >= 1000 ? Math.round(x).toLocaleString('de-DE') : String(+x.toPrecision(3)).replace('.', ',');
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const big = () => ['1d','5d','1w','2w','1M','6M','1y'].includes(ctf);
function fmtDate(t){
  const d = new Date(t * 1000);
  if (big()) return d.toLocaleDateString('de-DE', {day: '2-digit', month: '2-digit', year: 'numeric'});
  return d.toLocaleString('de-DE', {day: '2-digit', month: '2-digit', year: '2-digit', hour: '2-digit', minute: '2-digit'});
}
// Handel zum Schlusskurs: bei langen Kerzen (5 T, Woche, Monat, Jahr) das Datum des Kerzenendes zeigen, nicht den Kerzenbeginn
function candleSec(){ try { const c = G && G.T && G.T.c; if (!c || c.length < 3) return 0; return (c[c.length - 2][0] - c[c.length - 3][0]); } catch (e) { return 0; } }
function fmtTrade(t){ const d = candleSec(); return d > 1.5 * 86400 ? fmtDate(t + d - 86400) : fmtDate(t); }
function dur(sec){
  const a = Math.abs(sec), d = Math.floor(a / 86400), h = Math.round((a % 86400) / 3600);
  if (d >= 365) return '≈ ' + (a / 31557600).toFixed(1).replace('.', ',') + ' Jahre';
  if (d >= 60) return '≈ ' + (a / 2629800).toFixed(1).replace('.', ',') + ' Monate';
  if (d >= 1) return d + ' T' + (h ? ' ' + h + ' Std' : '');
  return h + ' Std';
}
const landscape = () => window.matchMedia('(orientation: landscape) and (max-height: 560px) and (max-width: 999px)').matches;
const desktop = () => window.matchMedia('(min-width: 1000px)').matches;

// ---------------- Kopfzeile: Markt + Frische
function mbar(){
  const m = D.mkt || {}, out = [];
  const fgc = v => v < 25 ? '#ef4444' : v < 45 ? '#f97316' : v <= 55 ? '#eab308' : v <= 75 ? '#84cc16' : '#22c55e';
  if (m.fng) out.push(`<div class="mb">Fear&Greed <b style="color:${fgc(m.fng[0])}">${Math.round(m.fng[0])}</b> ${esc(m.fng[1])}</div>`);
  if (m.dom != null) out.push(`<div class="mb">BTC-Dominanz <b>${m.dom.toFixed(1).replace('.', ',')} %</b></div>`);
  if (m.mcap) out.push(`<div class="mb">Marktkap. <b>${(toC(m.mcap) / 1e12).toFixed(2).replace('.', ',')} Bio. ${ccy === 'EUR' ? '€' : '$'}</b> <span class="${m.mcap_ch >= 0 ? 'up' : 'dn'}">${pct(m.mcap_ch)}</span></div>`);
  if (m.dxy) out.push(`<div class="mb">DXY <b>${m.dxy.toFixed(1).replace('.', ',')}</b></div>`);
  $('mbar').innerHTML = out.join('');
  if (!out.length) $('mbar').style.display = 'none';
}
mbar();
function freshness(){
  const t = Math.max(Date.parse(D.updated), liveTs), min = (Date.now() - t) / 60000;
  const txt = min < 1 ? 'gerade eben' : min < 60 ? `vor ${Math.round(min)} Min` : `vor ${Math.floor(min / 60)} Std ${Math.round(min % 60)} Min`;
  const col = min < 10 ? 'var(--buy)' : min < 70 ? '#eab308' : 'var(--sell)';
  $('ref').innerHTML = `<i style="background:${col}"></i>Preise ${txt} <span>⟳</span>`;
  $('ref2').innerHTML = `<i style="background:${col}"></i>${min < 1 ? 'jetzt' : min < 60 ? Math.round(min) + ' Min' : Math.floor(min / 60) + ' Std'} <span>⟳</span>`;
}
freshness(); setInterval(freshness, 15000);

// ---------------- Währung und Tranchen
function setCcy(c){
  if (c === 'EUR' && !FX.length) { alert('Wechselkurse gerade nicht verfügbar.'); return; }
  ccy = c; store('ccy', c);
  document.querySelectorAll('.cseg button').forEach(b => b.classList.toggle('on', b.dataset.c === c));
  mbar(); render(); if (cur && cur.data) show(true);
}
document.querySelectorAll('.cseg').forEach(s => s.addEventListener('click', e => { const b = e.target.closest('button'); if (b) setCcy(b.dataset.c); }));
document.querySelectorAll('.cseg button').forEach(b => b.classList.toggle('on', b.dataset.c === ccy));
function trSync(){
  nB = buyLv().length; nS = sellLv().length;
  const f = v => String(+(+v).toFixed(2)).replace('.', ',');
  $('trnote').innerHTML = `${buyLv().length < TR.bN || sellLv().length < TR.sN ? `<b class="dn">Achtung: Von ${TR.bN} Kauf-/${TR.sN} Verkaufsstufen sind nur ${buyLv().length}/${sellLv().length} erreichbar (Score geht nur bis 0 bzw. 100) – Abstand oder Startwert anpassen, sonst bleibt Geld ungenutzt.</b><br>` : ''}Kauf-Stufen: ${buyLv().map(v => '≤ ' + f(100 - v)).join(' · ')} – je ${TR.bMode === 'pct' ? f(TR.bSize) + ' % vom Startkapital' : money(TR.bSize)}.
    Verkauf-Stufen: ${sellLv().map(v => '≥ ' + f(100 - v)).join(' · ')} – je ${TR.sMode === 'pct' ? f(TR.sSize) + ' % der Position' : money(TR.sSize)}${TR.sAll ? ', letzte Stufe verkauft alles' : ''}.
    ${TR.sTrail > 0 ? `Verkauf verzögert: Nach einem Verkaufssignal wird erst verkauft, wenn der Kurs ${f(TR.sTrail)} % unter sein höchstes Niveau seit dem Signal fällt – Gewinne laufen weiter.` : 'Verkauf sofort beim Signal.'}
    ${+TR.tTurn > 0 ? `Signale kommen an der Wende: Der Score muss die Stufe erreicht haben und danach um ${f(TR.tTurn)} Punkte von seinem Tief (Kauf) bzw. Hoch (Verkauf) zurückdrehen.` : 'Signale kommen sofort beim Erreichen der Stufe.'}
    Die Farbe der Score-Kurve folgt den ersten Stufen: grün unter ${f(100 - buyLv()[0])}, rot über ${f(100 - sellLv()[0])}.
    Der Score ist so gedreht, dass er wie der Kurs aussieht: 0 = stark kaufen (unten), 100 = stark verkaufen (oben).
    Jede Stufe löst einmal aus und ist erst wieder scharf, wenn der Score über bzw. unter die Grenze für ein neues Signal kommt.
    Für häufigeres Nachkaufen die Grenze näher an die Stufen setzen (z. B. 30 statt 50).
    ${hasMand() ? '<br><b>Pflicht-Bedingungen:</b> ' + Object.entries(TR.mand).filter(([, m]) => m && (m.b != null || m.s != null))
      .map(([k, m]) => esc(k) + (m.b != null ? ` Kauf nur bis ${f(100 - m.b)}` : '') + (m.s != null ? ` Verkauf nur ab ${f(100 - m.s)}` : '')).join(' · ') + ' (Teil-Score des Indikators).' : ''}`;
}
// Pflicht-Bedingung je Indikator setzen (side 'b' / 's', thr = Zahl oder null) und für den aktuellen Schlüssel speichern
function setMand(name, side, thr){
  TR.mand = Object.assign({}, TR.mand || {}); const m = Object.assign({}, TR.mand[name] || {});
  if (thr == null || !isFinite(thr)) delete m[side]; else m[side] = Math.max(0, Math.min(100, thr));
  if (m.b == null && m.s == null) delete TR.mand[name]; else TR.mand[name] = m;
  TRALL[trCur || trKey()] = Object.assign({}, TR); store('tr3', JSON.stringify(TRALL)); trSync(); show(true);
}
function mandBox(name){
  const m = (TR.mand || {})[name] || {}, o = optGet(), r = o && o.mand ? o.mand[name] : undefined;
  const recTxt = side => { if (!o) return ''; const v = o.mand && o.mand[name] && o.mand[name][side];
    return `<small class="rec2">empfohlen: ${v != null ? (side === 'b' ? 'Pflicht bis ' : 'Pflicht ab ') + (100 - v) : 'keine Pflicht'}</small>`; };
  return `<div class="mandbox"><b>Pflicht-Bedingung</b> <span class="mut">– Signale kommen nur, wenn der Teil-Score dieses Indikators passt:</span>
    <label class="chk"><input type="checkbox" class="mand" data-n="${esc(name)}" data-s="b" ${m.b != null ? 'checked' : ''}> Kauf nur, wenn Teil-Score ≤
      <input type="number" class="mandv" data-n="${esc(name)}" data-s="b" min="0" max="100" step="1" value="${100 - (m.b ?? 55)}"></label>${recTxt('b')}
    <label class="chk"><input type="checkbox" class="mand" data-n="${esc(name)}" data-s="s" ${m.s != null ? 'checked' : ''}> Verkauf nur, wenn Teil-Score ≥
      <input type="number" class="mandv" data-n="${esc(name)}" data-s="s" min="0" max="100" step="1" value="${100 - (m.s ?? 45)}"></label>${recTxt('s')}
    <span class="mut">Gilt für ${esc(SRCNAME())}${ssrc !== 'T' ? ' · ' + TFL[ctf] : ''}. „Beste Einstellungen suchen“ prüft auch Pflicht-Bedingungen (Lern- und Prüfzeitraum).</span></div>`;
}
document.addEventListener('change', e => {
  const t = e.target; if (!t.classList || !(t.classList.contains('mand') || t.classList.contains('mandv'))) return;
  const name = t.dataset.n, side = t.dataset.s, box = t.closest('.mandbox');
  const cb = box.querySelector(`.mand[data-s="${side}"]`), val = box.querySelector(`.mandv[data-s="${side}"]`);
  setMand(name, side, cb.checked ? 100 - (+val.value) : null);
});
const TRIDS = ['bN', 'bStart', 'bStep', 'bRe', 'bSize', 'bMode', 'sN', 'sStart', 'sStep', 'sRe', 'sSize', 'sMode', 'sAll', 'sTrail', 'tTurn'];
const TR_FLIP = new Set(['bStart', 'bRe', 'sStart', 'sRe']);   // absolute Score-Grenzen: im Formular umgedreht
function trForm(){ TRIDS.forEach(id => { const el = $(id); if (el.type === 'checkbox') el.checked = !!TR[id]; else el.value = TR_FLIP.has(id) ? +(100 - TR[id]).toFixed(2) : TR[id]; }); }
function ensureTR(){
  const k = trKey(); if (k === trCur) return;
  trCur = k; TR = Object.assign({}, TRBASE, TRALL[k] || {}); trForm(); trSync();
  $('trkey').innerHTML = `Einstellungen für <b>${esc(SRCNAME())}</b>${ssrc !== 'T' ? ' · ' + (TFL[ctf] || ctf) : ''}
    <button class="chip sm" id="trAll">auf alle Zeitrahmen übertragen</button>`;
}
TRIDS.forEach(id => {
  const el = $(id);
  el.addEventListener('change', () => {
    TR[id] = el.type === 'checkbox' ? el.checked : el.tagName === 'SELECT' ? el.value : (+el.value || 0);
    if (TR_FLIP.has(id)) TR[id] = 100 - TR[id];
    if (id === 'bN' || id === 'sN') TR[id] = Math.max(1, Math.min(20, Math.round(TR[id])));
    TRALL[trCur || trKey()] = Object.assign({}, TR); store('tr3', JSON.stringify(TRALL)); trSync(); explain(); if (cur && cur.data) show(true); });
});
$('trkey').addEventListener('click', e => { if (e.target.id !== 'trAll') return;
  const pre = ssrc === 'T' ? `T|${mode}|` : `${ssrc}|`;
  D.tfs.forEach(([t]) => { TRALL[pre + t] = Object.assign({}, TR); }); store('tr3', JSON.stringify(TRALL));
  e.target.textContent = '✓ übertragen'; });
function setSsrc(v){ ssrc = v; store('ssrc', v); document.querySelectorAll('#sseg button').forEach(b => b.classList.toggle('on', b.dataset.s === v)); if (cur && cur.data) show(true); }
$('sseg').addEventListener('click', e => { const b = e.target.closest('button'); if (b) setSsrc(b.dataset.s); });
document.querySelectorAll('#sseg button').forEach(b => b.classList.toggle('on', b.dataset.s === ssrc));
ensureTR();

// ---------------- Modus
function setMode(m){
  mode = m; store('mode', m);
  if (ssrc !== 'T') { ssrc = m === 'long' ? 'L' : 'K'; store('ssrc', ssrc); document.querySelectorAll('#sseg button').forEach(b => b.classList.toggle('on', b.dataset.s === ssrc)); }
  document.querySelectorAll('.mseg button').forEach(b => b.classList.toggle('on', b.dataset.m === m));
  render(); explain();
  if (cur && cur.data) show(true);
}
document.querySelectorAll('.mseg').forEach(s => s.addEventListener('click', e => { const b = e.target.closest('button'); if (b) setMode(b.dataset.m); }));

// ---------------- Liste
// Durchgehende Nummerierung (Stablecoins und verpackte Coins sind herausgefiltert, daher ohne Lücken)
D.coins.slice().sort((a, b) => a.r - b.r).forEach((c, i) => { c.r0 = c.r; c.r = i + 1; });
const TFN = t => t === 'g' ? 'Gesamt' : TFL[t];
function setLtf(){ ltf = 'g'; render(); }
function setSort(o){ sortBy = o; store('sort', o); document.querySelectorAll('#sort .chip').forEach(b => b.classList.toggle('on', b.dataset.o === o)); render(); }
$('sort').addEventListener('click', e => { const b = e.target.closest('.chip'); if (b && b.dataset.o) setSort(b.dataset.o); });
const scoreOf = c => ltf === 'g' ? (mode === 'long' ? c.gl : c.g) : (mode === 'long' ? c.scl : c.sc)[ltf];
function match(c){
  if (query && !(c.s.toLowerCase().includes(query) || c.n.toLowerCase().includes(query))) return false;
  const s = scoreOf(c);
  if (filter !== 'all' && s == null) return false;
  switch (filter){
    case 'buy': return s >= BUY; case 'pos': return s >= 60 && s < BUY; case 'neu': return s > 40 && s < 60;
    case 'neg': return s > SELL && s <= 40; case 'sell': return s <= SELL;
  }
  return true;
}
// v62: Filter-Beschriftung in Anzeige-Richtung (niedrig = Kaufen), Grenzen aus den Zonen
(() => { const L = {buy: `Kaufzone ≤${100 - BUY}`, pos: `Kauf ${100 - BUY}–40`, neu: 'Neutral', neg: `Verkauf 60–${100 - SELL}`, sell: `Verkaufszone ≥${100 - SELL}`};
  document.querySelectorAll('#chips .chip').forEach(b => { if (L[b.dataset.f]) b.textContent = L[b.dataset.f]; }); })();
let favs = new Set(); try { favs = new Set(JSON.parse(store('favs') || '[]') || []); } catch (e) {}
let favTop = store('favTop') === '1';
$('favTop').addEventListener('click', () => { favTop = !favTop; store('favTop', favTop ? '1' : '0'); render(); });
function render(){
  const all = D.coins.map(scoreOf).filter(s => s != null);
  const avg = all.length ? all.reduce((a, b) => a + b, 0) / all.length : null;
  const mk = D.mks && D.mks.length ? D.mks[D.mks.length - 1][1] : avg;
  $('stats').innerHTML =
    `<div class="stat mkst" id="mkst" role="button" title="Verlauf zeigen"><b style="color:${color(mk)}">${sn(mk)}</b><span>Gesamtmarkt ${mkOpen ? '▴' : '▾'}</span></div>` +
    `<div class="stat"><b class="up">${all.filter(s => s >= BUY).length}</b><span>in Kaufzone</span></div>` +
    `<div class="stat"><b class="dn">${all.filter(s => s <= SELL).length}</b><span>in Verkaufszone</span></div>`;
  let rows = D.coins.filter(match);
  if (sortBy === 'mc') rows.sort((a, b) => a.r - b.r);
  else rows.sort((a, b) => { const x = scoreOf(a), y = scoreOf(b); if (x == null) return 1; if (y == null) return -1; return sortBy === 'hi' ? y - x : x - y; });
  if (favTop) rows = rows.filter(c => favs.has(c.s)).concat(rows.filter(c => !favs.has(c.s)));
  $('favTop').classList.toggle('on', favTop);
  $('list').innerHTML = rows.length ? rows.map(c => {
    const s = scoreOf(c), col = color(s);
    return `<li class="row" data-s="${esc(c.s)}"><div class="rk"><button class="fav${favs.has(c.s) ? ' on' : ''}" data-f="${esc(c.s)}" aria-label="Favorit">★</button>${c.idx ? '<small>Index</small>' : '#' + c.r}</div>
      <div class="nm"><span class="clogo" data-l="${esc((c.s || '?')[0])}">${c.idx ? '' : `<img src="https://cdn.jsdelivr.net/gh/spothq/cryptocurrency-icons@master/32/color/${esc(String(c.s).toLowerCase())}.png" loading="lazy" alt="" onerror="this.remove()">`}</span><b>${esc(c.s)}</b><small>${esc(c.n)}</small>
        <div class="px">${price(toC(c.p))} <span class="${c.ch >= 0 ? 'up' : 'dn'}">${pct(c.ch)}</span> · ${label(s)}</div>
        <div class="bar"><i style="width:${s == null ? 0 : 100 - s}%;background:${col}"></i></div></div>
      <div class="kl"><div class="sc2 act" style="color:${col};background:${col}22"><small>Score</small>${sn(s)}</div></div></li>`;
  }).join('') : '<div class="empty">Keine Coins in diesem Filter.</div>';
}
$('q').addEventListener('input', e => { query = e.target.value.trim().toLowerCase(); render(); });
// v62: Gesamtmarkt-Score (Hauptscore aller Coins, gewichtet nach heutiger Marktkapitalisierung) – Verlauf nur auf Antippen
var mkOpen = false, mkRange = store('mkR') || '4y';
$('stats').addEventListener('click', e => { if (!e.target.closest('#mkst')) return; mkOpen = !mkOpen; render(); mkDraw(); });
function mkDraw(){ let el = $('mkc'); if (!el) { el = document.createElement('div'); el.id = 'mkc'; el.className = 'mkc'; $('stats').after(el); }
  if (!mkOpen || !D.mks || !D.mks.length) { el.style.display = 'none'; return; } el.style.display = '';
  const now = D.mks[D.mks.length - 1][0], span = {'1y': 365, '4y': 1461, all: 1e9}[mkRange] * 86400, R = D.mks.filter(r => r[0] >= now - span);
  const W = 360, H = 170, P = 4, x = t => P + (t - R[0][0]) / Math.max(1, now - R[0][0]) * (W - 2 * P), y = v => P + v / 100 * (H - 2 * P);  // angezeigt: 0 oben = … wir zeigen Anzeige-Wert (0 = Kaufen unten)
  const yd = d => H - P - d / 100 * (H - 2 * P);   // Anzeige-Wert d = 100 − intern; Kaufen unten, Verkaufen oben
  const bz = 100 - BUY, sz = 100 - SELL;
  const line = R.map((r, i) => `${i ? 'L' : 'M'}${x(r[0]).toFixed(1)},${yd(100 - r[1]).toFixed(1)}`).join('');
  const bp = R.filter(r => r[3] > 0); let bl = '';
  if (bp.length > 1) { const lo = Math.log(Math.min(...bp.map(r => r[3]))), hi = Math.log(Math.max(...bp.map(r => r[3]))), yb = v => H - P - (Math.log(v) - lo) / Math.max(1e-9, hi - lo) * (H - 2 * P);
    bl = bp.map((r, i) => `${i ? 'L' : 'M'}${x(r[0]).toFixed(1)},${yb(r[3]).toFixed(1)}`).join(''); }
  const few = R.find(r => r[2] >= 10), fx = few && few[0] > R[0][0] ? x(few[0]) : null;
  el.innerHTML = `<div class="mkh"><b>Gesamtmarkt-Score</b><span class="seg">${[['1y', '1 J'], ['4y', '4 J'], ['all', 'alles']].map(([k, l]) => `<button data-r="${k}" class="${k === mkRange ? 'on' : ''}">${l}</button>`).join('')}</span></div>
    <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" class="mksvg"><rect x="0" y="${yd(bz)}" width="${W}" height="${H - yd(bz)}" fill="var(--buy)" opacity=".12"/><rect x="0" y="0" width="${W}" height="${yd(sz)}" fill="var(--sell)" opacity=".12"/>
      ${fx != null ? `<rect x="0" y="0" width="${fx}" height="${H}" fill="var(--mut)" opacity=".08"/>` : ''}
      ${bl ? `<path d="${bl}" fill="none" stroke="#f7931a" stroke-width="1" opacity=".55" vector-effect="non-scaling-stroke"/>` : ''}
      <path d="${line}" fill="none" stroke="var(--txt)" stroke-width="1.6" vector-effect="non-scaling-stroke"/></svg>
    <p class="note">Hauptscore aller ${R[R.length - 1][2]} Coins, gewichtet nach heutiger Marktkapitalisierung (Bitcoin zählt am meisten). Grün = Kaufzone (≤ ${bz}), rot = Verkaufszone (≥ ${sz}), orange dünn = Bitcoin-Kurs (log).${fx != null ? ' Grau hinterlegt: weniger als 10 Coins mit Daten – dort ist es vor allem ein Bitcoin-Score.' : ''}</p>`;
  el.querySelectorAll('[data-r]').forEach(b => b.onclick = () => { mkRange = b.dataset.r; store('mkR', mkRange); mkDraw(); }); }
$('chips').addEventListener('click', e => {
  const b = e.target.closest('.chip'); if (!b) return;
  document.querySelectorAll('#chips .chip').forEach(x => x.classList.toggle('on', x === b)); filter = b.dataset.f; render();
});
$('list').addEventListener('click', e => {
  const fb = e.target.closest('.fav');
  if (fb) { const k = fb.dataset.f; favs.has(k) ? favs.delete(k) : favs.add(k); store('favs', JSON.stringify([...favs])); render(); return; }
  const li = e.target.closest('li.row');
  if (li) { history.pushState({c: li.dataset.s}, '', '#' + encodeURIComponent(li.dataset.s)); openCoin(li.dataset.s); }
});
$('back').addEventListener('click', () => location.hash ? history.back() : closeCoin());
window.addEventListener('popstate', () => {
  const h = parseHash();
  if (!h.sym) return closeCoin();
  const f = h.kind ? {kind: h.kind, name: h.name} : null;
  if (cur && cur.data && cur.meta.s === h.sym) { focus = f; M = null; show(true); }
  else openCoin(h.sym, f);
});
document.querySelectorAll('#sort .chip').forEach(b => b.classList.toggle('on', b.dataset.o === sortBy));

// ---------------- Erklärung
function explain(){
  const MD = D.modes[mode], cal = D.cal.modes[mode], cfg = cal.cfg, r = cal.res, d0 = cal.default;
  const names = Object.keys(D.info), grp = g => names.filter(k => D.go[k] === g);
  const T0 = cur && cur.data && cur.data.tf[ctf] && cur.data.tf[ctf].b ? cur.data.tf[ctf].b : names.map(k => [k, D.go[k]]);
  const WS = weightShares(T0), inT = k => T0.some(x => x[0] === k);
  const gsum = g => T0.filter(x => x[1] === g).reduce((a, x) => a + (WS[x[0]] || 0), 0).toFixed(0);
  const li = k => `<li><b>${esc(k)}</b> (${inT(k) ? (WS[k] || 0).toFixed(1).replace('.', ',') + ' %' : 'hier nicht verfügbar'}): ${esc(D.info[k])}</li>`;
  const p = x => Math.round(x * 100) + ' %';
  const calTxt = r ? `<p><b>Auto-Kalibrierung</b> (${new Date(D.cal.date).toLocaleDateString('de-DE')}, wöchentlich):
    Die Einstellungen wurden an der Historie der Top-40-Coins (${mode === 'long' ? '1 T + 1 W, zusätzlich gemessen an den fest hinterlegten Bitcoin-Zyklus-Hochs und -Tiefs' : '4 Std + 1 T'}) so gewählt, dass Kaufsignale <b>möglichst selten
    und möglichst nah am echten Tief</b> liegen. Eingestellt an den ersten 70 % der Daten, kontrolliert an den letzten 30 %.
    ${cal.adopted ? 'Die neue Einstellung war auch im Kontrollzeitraum besser.' : 'Im Kontrollzeitraum war keine Einstellung besser – es gilt der Standard.'}
    Kontrollzeitraum: <b>${r.test.n} Kaufsignale</b>, Nähe zum Tief <b>${Math.round(r.test.near)} %</b>
    (100 % = genau am Tief, 0 % = ${MD.pivN}+ Kerzen daneben), Gewinn nach ${D.h} Kerzen in <b>${Math.round(r.test.hit)} %</b> der Fälle${d0 ? ` (Standard: ${d0.test.n} Signale, Nähe ${Math.round(d0.test.near)} %)` : ''}.</p>` : '';
  const ev = cal.events, seps = cal.seps || {}, ew = cal.ew || {}, ewb = ew.b || ew, ews = ew.s || ew;
  const sv = v => Array.isArray(v) ? v : [v, v];
  const top = Object.entries(seps).sort((a, b) => sv(b[1])[0] + sv(b[1])[1] - sv(a[1])[0] - sv(a[1])[1]);
  const bar = v => `<span class="mini"><i style="width:${Math.min(100, Math.max(0, v) * 200)}%;background:${v > 0.15 ? 'var(--buy)' : v > 0 ? '#eab308' : 'var(--sell)'}"></i></span> ${v.toFixed(2).replace('.', ',')}`;
  const fx = (W, k) => ((W[k] || 1) / ((D.basew[mode] || {})[k] || 1)).toFixed(2).replace('.', ',');
  const evTxt = ev ? `<p><b>Ereignisstudie</b> (Vorlauf): In der Historie der Top-Coins wurden ${ev.up} große Anstiege und ${ev.dn} große
    Rückgänge gesucht (oberstes bzw. unterstes Zehntel der Kursänderung über die nächsten ${ev.H} Kerzen, nur Trainingsdaten).
    Für jeden Indikator wurde <b>getrennt für Kauf und Verkauf</b> gemessen, wie deutlich er <i>vorher</i> richtig stand: vor Anstiegen höher als sonst
    (Kauf-Eignung), vor Rückgängen tiefer als sonst (Verkaufs-Eignung). 0 = kein Vorlauf, über 0,25 = deutlich.
    Gute Vorläufer bekamen auf ihrer Seite mehr Gewicht (höchstens das 2,5-Fache), schwache weniger – ein Indikator kann also für Käufe wichtig und für Verkäufe unwichtig sein. Verwendet: <b>${esc(cal.wset || 'Standard')}-Gewichte</b>
    ${cal.wset === 'Ereignisstudie' ? '(waren im unbekannten Testzeitraum besser)' : '(die Ereignis-Gewichte waren im Testzeitraum nicht besser)'}.</p>
    <table class="evt"><tr><th></th><th class="v">Kauf</th><th class="v">×</th><th class="v">Verkauf</th><th class="v">×</th></tr>${top.map(([k, v]) => `<tr><td>${esc(k)}</td><td class="v">${bar(sv(v)[0])}</td><td class="v">${fx(ewb, k)}</td><td class="v">${bar(sv(v)[1])}</td><td class="v">${fx(ews, k)}</td></tr>`).join('')}</table>` : '';
  const html = `
  <p><b>Modus ${esc(MD.label)}</b>: ${mode === 'long' ? 'sucht nur die großen Zyklus-Tiefs und -Hochs (echtes Hoch/Tief = Extrem über ±30 Kerzen), mit mehr Gewicht auf langfristigen Indikatoren und dem übergeordneten Zeitrahmen. Signale sind sehr selten.' : 'sucht die kleineren Tiefs und Hochs (Extrem über ±10 Kerzen) für kürzere Trades.'}</p>
  <p><b>Datenquellen:</b> Kerzen von Binance (Ersatz OKX/KuCoin). Ältere Historie: Bitcoin von Bitstamp (ab 2011) und
  Blockchain.com (Tagesdurchschnittskurse ab 2010, ohne Hoch/Tief/Volumen), ältere Altcoins von Bitfinex – nur übernommen,
  wenn die Kurse im Überlappungszeitraum übereinstimmen.</p>
  <p>Jeder Indikator wird für jede Kerze in einen <b>Teil-Score von 0 bis 100</b> umgerechnet (0 = Kaufen, 100 = Verkaufen – so gedreht, dass er wie der Kurs aussieht):</p>
  <p><b>Insgesamt ${names.length} Indikatoren</b> in vier Gruppen.</p>
  <p>Die Prozentangaben sind der ungefähre Anteil am Score${cur && cur.data ? ' für ' + esc(cur.meta.s) + ' im Zeitrahmen ' + TFL[ctf] : ''} – dieselben Werte wie in der Indikator-Tabelle.</p>
  <p><b>1. Lage (${grp('Lage').length}, ${gsum('Lage')} %)</b> – Wie weit unten oder oben steht der Kurs?</p><ul>${grp('Lage').map(li).join('')}</ul>
  <p><b>2. Markt (${grp('Markt').length}, ${gsum('Markt')} %)</b> (${p(cfg.wm / (1 + cfg.wm))} der Richtung) – Stimmung und Umfeld:</p><ul>${grp('Markt').map(li).join('')}</ul>
  <p><b>3. Wende (${grp('Wende').length}, ${gsum('Wende')} %)</b> – Gibt es Zeichen, dass der Kurs dreht?</p><ul>${grp('Wende').map(li).join('')}</ul>
  <p><b>4. Langfrist &amp; Zyklus (${grp('Zyklus').length}, ${gsum('Zyklus')} %)</b> – langfristige Bewertung: Bitcoin-Zyklus, feste 1- und 4-Jahres-Zyklen, Liquidität (M2, Fed-Bilanz, Stablecoins), On-Chain (MVRV, SOPR, Börsenflüsse), Miner und die Lage des Coins zu Allzeithoch, Trendkanal und Wochen-RSI:</p><ul>${grp('Zyklus').map(li).join('')}</ul>
  <p><b>Zeitpunkt × Stärke:</b> Lage, Markt und Wende bestimmen Richtung und Zeitpunkt. Wie weit der Score ausschlagen darf,
  bestimmt die Langfrist-Gruppe: Ohne Rückenwind bleibt er bei normalen Zwischenhochs und -tiefs gemäßigt (höchstens etwa
  ${Math.round(50 - 50 * (cfg.a0 ?? 0.6))}–${Math.round(50 + 50 * (cfg.a0 ?? 0.6))}). Nur wenn auch die Langfrist-Bewertung extrem in dieselbe Richtung zeigt,
  geht er bis nahe 0 oder 100 – so stechen die großen Wendepunkte heraus. Der Grundausschlag ${String(cfg.a0 ?? 0.6).replace('.', ',')} wird mitkalibriert.</p>
  <p><b>3 Säulen im Langfrist-Modus:</b> Makro-Liquidität und On-Chain-Daten bestimmen dort nicht nur die Stärke, sondern mit Anteil
  ${String(cfg.wz ?? 0).replace('.', ',')} (kalibriert, 0 = nur Stärke) auch die Richtung – zusammen mit der Technik (Lage) und der Stimmung (Markt).</p>
  <p><b>Verkäufe erst beim Trendbruch:</b> Hochs dauern oft länger, als „überkauft“-Werte vermuten lassen. Darum wird die Verkaufs-Seite
  gedämpft (auf ${p(cfg.ts ?? 1)}), solange der Kurs noch über seinem 20er-EMA läuft. Volle Verkaufsstärke gibt es erst, wenn der Kurs darunter fällt –
  und ganz tiefe Werte nur, wenn auch die Langfrist-Bewertung überhitzt ist. Kauf- und Verkaufs-Seite werden mit eigenen Gewichten gerechnet.
  Die Kalibrierung bestraft zusätzlich Verkäufe, nach denen der Kurs noch stark weiter stieg${r && r.test.miss != null ? ` (im Kontrollzeitraum im Schnitt noch +${Math.round(r.test.miss)} % nach dem ersten Verkauf)` : ''}.
  Optional verschiebt ein Nachlauf-Stopp (unter „Signale &amp; Tranchen“) jeden Verkauf, bis der Kurs um x % von seinem Hoch zurückfällt.</p>
  <p><b>Verbindung:</b> Lage und Markt bestimmen die <b>Richtung</b>, die Wende die <b>Bestätigung</b>. Fällt der Kurs noch
  („fallendes Messer“), wird das Signal auf ${p(Math.max(0.05, 2 * cfg.gb - 1))}–${p(cfg.gb)} gedämpft.
  Danach wird es mit dem <b>übergeordneten Zeitrahmen</b> (Stärke ${String(cfg.kh).replace('.', ',')}) und dem <b>Gesamtmarkt</b>
  (Top-20-Index, Stärke ${String(cfg.km).replace('.', ',')}) abgeglichen. Die Spreizung (Faktor ${cal.S.toFixed(2).replace('.', ',')})
  ist so gewählt, dass rund ${String(cfg.share * 100).replace('.', ',')} % der Kerzen in einer Zone liegen.</p>
  <p><b>Gesamt-Score:</b> unabhängig vom gewählten Chart. ${mode === 'long' ? '1 T (30 %), 1 W (45 %), 1 M (25 %)' : '1 Std (25 %), 4 Std (40 %), 1 T (35 %)'} –
  jeweils nur die zuletzt abgeschlossene Kerze, damit sich nichts nachträglich ändert. Weil das Mitteln den Wert Richtung 50 drückt, wird er wieder auf die übliche Schwankungsbreite gespreizt (Faktor ${String((D.overall_k || {})[mode] ?? 1).slice(0, 4).replace('.', ',')}). Im Score-Fenster kannst du zwischen
  „Zeitrahmen“ und „Gesamt“ wechseln; die Pfeile im Chart folgen dem angezeigten Score.</p>
  <p><b>Signale (einstellbar unter „Signale &amp; Tranchen“):</b> Kauf in ${buyLv().length} Tranche${buyLv().length > 1 ? 'n' : ''} bei Score ${buyLv().map(v => '≥ ' + String(+v.toFixed(1)).replace('.', ',')).join(', ')},
  Verkauf in ${sellLv().length} Tranche${sellLv().length > 1 ? 'n' : ''} bei ${sellLv().map(v => '≤ ' + String(+v.toFixed(1)).replace('.', ',')).join(', ')}. Jede Stufe zählt einmal
  je Runde; eine neue Kauf-Runde beginnt, wenn der Score wieder auf ${TR.bRe} fällt, eine neue Verkaufs-Runde ab ${TR.sRe}. Grün = kaufen, rot = verkaufen.</p>${calTxt}${evTxt}
  <p><b>Ehrlichkeit:</b> Jede Kerze nutzt nur Daten bis zu dieser Kerze – alte Signale ändern sich nicht. Die gestrichelten
  Hoch/Tief-Linien (Kursumkehr um mindestens die eingestellte Schwelle) und die ₿-Zyklus-Linien (Hoch gold, Tief türkis) (höchstes und tiefstes
  Bitcoin-Niveau je Halving-Zyklus, fest hinterlegt) stehen erst im Nachhinein fest und zeigen nur, wie gut der Score getroffen hätte. Kein Indikator kann
  Tiefs sicher vorhersagen. Keine Anlageberatung.</p>`;
  document.querySelectorAll('.expc').forEach(el => el.innerHTML = html);
}

// ---------------- Aktualisieren (Live von Binance im Browser)
const HOSTS = ['https://data-api.binance.vision', 'https://api.binance.com'];
async function bget(path){
  let err;
  for (const h of HOSTS){
    try { const r = await fetch(h + path, {cache: 'no-store'}); if (r.ok) return await r.json(); err = r.status; if (r.status === 400) break; }
    catch (e) { err = e; }
  }
  throw new Error(err);
}
async function refresh(){
  const btns = [$('ref'), $('ref2')]; btns.forEach(b => b.classList.add('spin'));
  try {
    try {
      const m = await (await fetch('meta.json?t=' + Date.now(), {cache: 'no-store'})).json();
      if (m.updated && m.updated !== D.updated) { location.reload(); return; }
    } catch (e) {}
    const all = await bget('/api/v3/ticker/24hr?type=MINI');
    liveMap = {}; all.forEach(t => liveMap[t.symbol] = t);
    D.coins.forEach(c => { const t = liveMap[c.s + 'USDT']; if (!t) return;
      const last = +t.lastPrice, open = +t.openPrice; c.p = last; if (open) c.ch = (last / open - 1) * 100; });
    liveTs = Date.now(); freshness(); render();
    if (cur && cur.data) await liveChart();
  } catch (e) {
    $('ref').innerHTML = '⚠️ Live-Preise nicht abrufbar <span>⟳</span>';
  } finally { btns.forEach(b => b.classList.remove('spin')); }
}
$('ref').addEventListener('click', refresh);
$('ref2').addEventListener('click', refresh);

const NATIVE = ['1h', '4h', '1d', '1w', '1M'];
function mergeRows(T, rows){
  restoreZ(T);
  rows.forEach(row => {
    const lastT = T.c[T.c.length - 1][0], t = row[0];
    if (t === lastT) T.c[T.c.length - 1] = row;
    else if (t > lastT) { T.c.push(row); if (T.z) T.z.push(null); if (T.zl) T.zl.push(null); }
  });
}
async function liveChart(){
  const meta = cur.meta, T = cur.data.tf[ctf]; if (!T) return;
  const sym = meta.s + 'USDT', atEnd = view && view.to >= T.c.length - 2;
  try {
    if (NATIVE.includes(ctf)){
      const k = await bget(`/api/v3/klines?symbol=${sym}&interval=${ctf}&limit=6`);
      mergeRows(T, k.map(r => [Math.floor(r[0] / 1000), +r[1], +r[2], +r[3], +r[4]]));
    } else {
      const t = liveMap && liveMap[sym];
      const p = t ? +t.lastPrice : +(await bget(`/api/v3/ticker/price?symbol=${sym}`)).price;
      const L = T.c[T.c.length - 1]; L[4] = p; L[2] = Math.max(L[2], p); L[3] = Math.min(L[3], p);
    }
    meta.p = T.c[T.c.length - 1][4];
    header();
    if (atEnd) view.to = T.c.length - 1 + 4;
    show(true);
  } catch (e) { $('mres').textContent = 'Live-Kerzen für ' + meta.s + ' nicht bei Binance verfügbar.'; }
}
async function loadOlder(){
  const T = cur && cur.data && cur.data.tf[ctf];
  if (!T || loadingOld || T.noMore || !['1h', '4h'].includes(ctf)) return;
  loadingOld = true; $('mres').innerHTML = '<span style="color:var(--acc)">Lade ältere Kerzen…</span>';
  try {
    const first = T.c[0][0];
    const k = await bget(`/api/v3/klines?symbol=${cur.meta.s}USDT&interval=${ctf}&endTime=${first * 1000 - 1}&limit=1000`);
    const rows = k.map(r => [Math.floor(r[0] / 1000), +r[1], +r[2], +r[3], +r[4]]).filter(r => r[0] < first);
    if (!rows.length) T.noMore = true;
    else {
      restoreZ(T);
      const pad = new Array(rows.length).fill(null);
      T.c = rows.concat(T.c); if (T.z) T.z = pad.concat(T.z); if (T.zl) T.zl = pad.concat(T.zl);
      T.pre = (T.pre || 0) + rows.length; view.to += rows.length; show(true);
    }
    $('mres').innerHTML = rows.length ? `${rows.length} ältere Kerzen geladen (ohne Score)` : 'Anfang der Historie erreicht.';
  } catch (e) { T.noMore = true; $('mres').textContent = 'Ältere Kerzen nicht verfügbar.'; }
  loadingOld = false;
}

// ---------------- Indikator-Auswahl
const REF = {'RSI (14)': [30, 70], 
  'MVRV Z-Score': [0, 7], 'Abstand zum Allzeithoch': [-85, -5], 'Log-Trendkanal': [-1.5, 1.5], 'Bollinger %B': [0, 1], 'Fear & Greed': [25, 75], 'Zyklen': [-0.7, 0.7],
  'Zyklus 4 Jahre': [-0.7, 0.7], 'Zyklus 1 Jahr': [-0.7, 0.7], 'Zyklus 60 Tage': [-0.7, 0.7], 'Zyklus 20 Tage': [-0.7, 0.7],
  'Wochen-RSI': [30, 80], 'MFI (Geld-Fluss)': [20, 80], 'Choppiness (Seitwärts)': [38.2, 61.8], 'STH-MVRV': [1], 'LTH-MVRV': [1], 'Volumen-Profil': [0, 1], 'SuperTrend': [0], 'Bull Market Support Band': [0], 'Puell-Multiple': [0.5, 3.5], 'SOPR': [1], 'Unterstützung/Widerstand': [0.1, 0.9], 'BTC Pi-Cycle-Boden': [1, 1.2],
  'Börsen-Nettozufluss': [], 'CVD-Divergenz': [-1, 1], 'Funding-Rate': [0.01], 'Liquidations-Zonen': [-0.25, 0.25], 'Top-Trader (Hyperliquid)': [-0.3, 0.3],
  'Score-Teil Lage': [40, 60], 'Score-Teil Wende': [40, 60], 'Score-Teil Markt': [40, 60], 'Score-Teil Zyklus': [40, 60],
  'BTC Mayer-Multiple': [0.8, 2.4], 'BTC Pi-Cycle': [0.45, 1], 'BTC 200-Wochen-Ø': [1, 4], 'Kreuz naht': [-0.3, 0.3],
  'Lage in 100-Kerzen-Spanne': [0.15, 0.85], 'Lage in 300-Kerzen-Spanne': [0.15, 0.85]};
function sheetList(){
  const names = Object.keys(D.info), grp = g => names.filter(k => D.go[k] === g);
  const box = k => `<label><input type="checkbox" value="${esc(k)}" ${isVis(k) ? 'checked' : ''}> ${esc(k)}${isOv(k) ? ' <small class="ovt">im Kurs-Chart</small>' : ''}</label>`;
  $('sheetl').innerHTML = `<h4>Im Kurs-Chart</h4><label><input type="checkbox" value="__ma" ${mas.length ? 'checked' : ''}> Durchschnitte (EMA 20, SMA 50, SMA 200, 200-Wochen-Ø)</label>` +
    `<p class="msg" style="text-align:left">Fenster unter dem Chart: bis zu 4. Jedes läuft synchron mit Chart, Zeitachse und Hoch/Tief-Linien.</p>` +
    `<h4>Score-Bestandteile (4)</h4>${['Score-Teil Lage', 'Score-Teil Wende', 'Score-Teil Markt', 'Score-Teil Zyklus'].map(box).join('')}` +
    `<h4>Zyklen-Fenster (4 Wellen + Ø)</h4>${box('Zyklen')}` +
    ['Lage', 'Wende', 'Markt', 'Zyklus'].map(g => { const l = grp(g);
      return `<h4>${GNAMES[g]} (${l.length})</h4>` + l.map(box).join(''); }).join('');
}
$('addp').addEventListener('click', () => { sheetList(); $('sheet').classList.add('open'); });
$('sheetl').addEventListener('change', e => {
  const k = e.target.value;
  if (k === '__ma') { mas = e.target.checked ? MA.map(x => x[0]) : []; store('mas', JSON.stringify(mas)); try { syncOpts(); } catch (x) {} return; }
  if (isOv(k)) { setVis(k, e.target.checked); return; }   // v66: Preislinien immer direkt in den Kurs-Chart
  if (e.target.checked) { if (panes.length >= 4) { e.target.checked = false; return; } panes.push(k); }
  else panes = panes.filter(x => x !== k);
  store('panes', JSON.stringify(panes));
});
const closeSheet = () => { $('sheet').classList.remove('open'); if (cur && cur.data) show(true); };
$('sheetok').addEventListener('click', closeSheet);
$('sheet').addEventListener('click', e => { if (e.target.id === 'sheet') closeSheet(); });

// ---------------- Optionen: Linien, Schwelle, Score-Art
const zArr = T => zBlend(T, zArr0(T));
// v60: risikofreier Zins (Treasury Bills, % p. a.) zum Zeitpunkt t – Wert gilt erst ab Veröffentlichung (Monatsende)
let RF_ = null;
const rfAt = t => { if (!RF_ || RF_.src !== D.rf) { RF_ = (D.rf || []).slice().sort((a, b) => a[0] - b[0]); RF_.src = D.rf; } if (!RF_.length) return 0; let lo = 0, hi = RF_.length - 1, r = null;
  while (lo <= hi) { const m = (lo + hi) >> 1; if (RF_[m][0] <= t) { r = RF_[m][1]; lo = m + 1; } else hi = m - 1; } return r == null ? 0 : r; };
// v59: Zyklus-Verstärker für den Score – je weiter unter dem Allzeithoch, desto stärker Kaufsignale; je weiter über dem letzten großen Tief,
// desto stärker Verkaufssignale. Stärke wächst mit der Zahl überstandener Zyklen (Absturz ≥ 70 % und danach neues Allzeithoch),
// Schwellen schrumpfen mit (aus den bisherigen Zyklen, nur was damals schon bekannt war). Ohne überstandenen Zyklus: keine Wirkung.
// v59: grobes Zyklus-Band in die Zukunft (nur Bitcoin, ab Tageschart): nächstes großes Tief und Hoch aus den bisherigen Zyklen,
// mit schrumpfenden Ausschlägen (Abstürze flacher, Anstiege kleiner). Nur Orientierung – beruht auf 3–4 Zyklen.
function cycBandZones(T){
  try { if (!cur || cur.meta.s !== 'BTC' || (SEC[ctf] || 0) < 86400 || !T || !T.c) return []; const c = T.c, n = c.length, spd = SEC[ctf];
    let ath = 0, athJ = 0, crash = false, low = Infinity, lowJ = 0; const peaks = [], lows = [];
    for (let j = 0; j < n; j++) { const hi = c[j][2], lo = c[j][3];
      if (hi > ath) { if (crash) { lows.push([lowJ, low]); crash = false; } ath = hi; athJ = j; }
      if (!crash && 1 - lo / ath >= 0.7) { crash = true; peaks.push([athJ, ath]); low = lo; lowJ = j; }
      if (crash && lo < low) { low = lo; lowJ = j; } }
    if (peaks.length < 2 || lows.length < 2) return [];
    const dds = peaks.slice(0, lows.length).map((p, k) => 1 - lows[k][1] / p[1]), ups = lows.slice(0, peaks.length - 1).map((l, k) => Math.log(peaks[k + 1][1] / l[1]));
    if (!crash) ups.push(Math.log(ath / lows[lows.length - 1][1]));
    const dN = Math.max(0.5, Math.min(dds[dds.length - 1], dds[dds.length - 1] * dds[dds.length - 1] / dds[dds.length - 2]));
    const uL = ups[ups.length - 1], uP = ups[ups.length - 2] || uL, uN = Math.max(Math.log(1.5), uL * Math.min(1, uL / uP));
    const avg = a => a.reduce((x, y) => x + y, 0) / a.length;
    const pk2lo = avg(lows.map((l, k) => l[0] - peaks[k][0])), lo2pk = avg(lows.slice(0, peaks.length - 1).map((l, k) => peaks[k + 1][0] - l[0]));
    const P0 = crash ? peaks[peaks.length - 1] : [athJ, ath];       // Bezug: letztes Zyklushoch (bzw. aktuelles Allzeithoch)
    const loP = P0[1] * (1 - dN), loJ = P0[0] + pk2lo, hiP = loP * Math.exp(uN), hiJ = loJ + lo2pk, out = [];
    const zone = (d, p, j, lab) => { if (j < n - 1 - 30 * 86400 / spd) return; out.push({t: 'C', d, j: n - 1, a: p * 0.85, b: p * 1.15, w0: Math.round(j - 0.25 * pk2lo), w1: Math.round(j + 0.25 * pk2lo), stop: null, key: null, lab}); };
    if (!crash || lowJ < P0[0]) zone(1, loP, loJ, `Zyklus-Band: nächstes großes Tief? (≈ −${Math.round(dN * 100)} % vom Hoch, grob)`);
    zone(-1, hiP, hiJ, `Zyklus-Band: nächstes großes Hoch? (≈ ${Math.exp(uN).toFixed(1).replace('.', ',')}× vom Tief, grob)`);
    return out; } catch (e) { return []; } }
function cycAmp(c, Z){
  if (!Z || !c) return Z; const out = Z.slice(); let ath = 0, crash = false, cyc = 0, mdd = 0, low = Infinity, lastLow = null, peakSince = 0; const dds = [], rises = [];
  for (let j = 0; j < c.length; j++) { const hi = c[j][2], lo = c[j][3], px = c[j][4];
    if (hi > ath) { if (crash) { cyc++; dds.push(mdd); lastLow = low; crash = false; peakSince = hi; } ath = hi; }
    if (lastLow && !crash) peakSince = Math.max(peakSince, hi);
    const dd = 1 - lo / ath; if (!crash && dd >= 0.7) { crash = true; mdd = dd; low = lo; if (lastLow && peakSince > 0) rises.push(Math.log(peakSince / lastLow)); }
    if (crash) { mdd = Math.max(mdd, dd); low = Math.min(low, lo); }
    if (Z[j] == null || !cyc) continue;
    const w = Math.min(1, cyc / 4), ddRef = 0.8 * dds.reduce((a, b) => a + b, 0) / dds.length, sDn = Math.max(0, Math.min(1, (1 - px / ath) / ddRef));
    const L = crash ? low : lastLow, rRef = rises.length ? 0.6 * rises[rises.length - 1] : Math.log(10), sUp = L ? Math.max(0, Math.min(1, Math.log(Math.max(1, px / L)) / rRef)) : 0;
    const fb = (1 + 0.5 * w * sDn) / (1 + 0.5 * w * sUp), z = Z[j];
    out[j] = Math.max(0, Math.min(100, 50 + (z - 50) * (z >= 50 ? fb : 1 / fb))); }
  return out; }
// Langfrist-Gesamt-Score besteht nur aus 1T/1W/1M – auf 1-Std- und 4-Std-Kerzen ändert er sich nur einmal am Tag.
// Dort wird deshalb automatisch der Kurzfrist-Gesamt-Score (1h/4h/1T) genommen.
const isIntra = T => { const c = T && T.c; if (!c || c.length < 3) return false; return (c[c.length - 1][0] - c[c.length - 3][0]) / 2 < 86400 * 0.9; };
const lAuto = T => false;   // v62: Hauptscore bleibt in jedem Zeitrahmen gleich (kein Umschalten auf Kurzfrist im 1-Std/4-Std-Chart)
// v62: Countdown bis zum erwarteten Zyklustief (letztes Zyklushoch + mittlerer Abstand Hoch→Tief)
function cycCount(){ if (!D.cycexp) return ''; const d = Math.round((D.cycexp - Date.now() / 1000) / 86400);
  return d >= 0 ? `erwartet in etwa ${d} Tagen (${fmtDate(D.cycexp)})` : `seit ${-d} Tagen über dem erwarteten Zeitpunkt (${fmtDate(D.cycexp)}), noch nicht bestätigt`; }
const zArr0 = T => ssrc === 'K' || lAuto(T) ? (T.zg || T.z || null) : ssrc === 'L' ? (T.zgl || T.zl || null) : (T['z' + sfx()] || null);
$('mas').innerHTML = MA.map(([k, l, c]) => `<button class="chip sm ma" data-k="${k}"><i style="background:${c}"></i>${l}</button>`).join('');
$('mas').addEventListener('click', e => { const b = e.target.closest('.ma'); if (!b) return; const k = b.dataset.k;
  mas = mas.includes(k) ? mas.filter(x => x !== k) : mas.concat(k); store('mas', JSON.stringify(mas)); syncOpts(); if (cur && cur.data) show(true); });
function maSeries(c, k){
  const n = c.length, out = new Array(n).fill(null);
  if (k === 'e20') { const a = 2 / 21; let e = null;
    for (let i = 0; i < n; i++) { e = e == null ? c[i][4] : a * c[i][4] + (1 - a) * e; if (i >= 19) out[i] = e; } return out; }
  const N = k === 's50' ? 50 : k === 's200' ? 200 : Math.round(200 * 604800 / SEC[ctf]);
  if (N < 2 || N > n) return null;
  let sum = 0; for (let i = 0; i < n; i++) { sum += c[i][4]; if (i >= N) sum -= c[i - N][4]; if (i >= N - 1) out[i] = sum / N; }
  return out;
}
function syncOpts(){
  document.querySelectorAll('#mas .ma').forEach(b => b.classList.toggle('on', mas.includes(b.dataset.k)));
  $('tgPiv').classList.toggle('on', showPiv); $('tgCyc').classList.toggle('on', showCyc); $('tgSim').classList.toggle('on', simOn); $('tgZw').classList.toggle('on', zWin); $('tgBZ').classList.toggle('on', showBZ && zoneMode !== 'ziel'); $('tgSZ').classList.toggle('on', showSZ && zoneMode !== 'ziel'); $('tgTZ').classList.toggle('on', zoneMode === 'ziel'); $('tgFC').classList.toggle('on', showFC); $('fcset').style.display = showFC ? '' : 'none';
  $('thrw').style.opacity = showPiv ? 1 : .35; $('thr').value = thrGet(); $('thrv').textContent = thrGet() + ' %';
}
// ---------------- Prognose-Trichter: frühere Situationen mit ähnlichem Score und ähnlichem Schwung suchen und schauen,
// wie sich der Kurs danach entwickelt hat. Daraus die Spanne, in der der Kurs mit x % Wahrscheinlichkeit nach h Kerzen lag.
// Weite der Prognose in Stunden (1 Stunde bis 1 Jahr); in Kerzen umgerechnet für den gewählten Zeitrahmen
const FC_MAXH = 8760, FC_CAP = 400;
let showFC = store('fc') === '1', fcHours = Math.min(FC_MAXH, Math.max(1, +(store('fcHours') || 72))), fcP = +(store('fcP') || 80);
const fcHraw = () => Math.max(1, Math.round(fcHours * 3600 / (SEC[ctf] || 3600)));
const fcHget = () => Math.min(FC_CAP, fcHraw());
let fcH = 20;   // wird vor dem Zeichnen aus fcHours berechnet
const fcSlider = h => Math.round(1000 * Math.log(h) / Math.log(FC_MAXH)), fcFromSlider = v => Math.max(1, Math.round(Math.exp(v / 1000 * Math.log(FC_MAXH))));
function fcSync(){ $('fcR').value = fcSlider(fcHours); $('fcD').value = Math.floor(fcHours / 24); $('fcHh').value = fcHours % 24; }
fcSync(); $('fcP').value = fcP;
$('fcInfo').addEventListener('click', () => { let b = $('fcInfoBox');
  if (b) { b.remove(); return; }
  $('fcset').insertAdjacentHTML('afterend', `<div class="fcinfo" id="fcInfoBox"><b>So funktioniert die Prognose</b>
    <p><b>Regler und Felder „T“ / „Std“ = Weite:</b> Wie weit in die Zukunft geschaut wird – von 1 Stunde bis 1 Jahr. Der Regler ist logarithmisch
    (links fein für Stunden, rechts grob für Monate); in den Feldern kannst du Tage und Stunden genau eintippen. Die Weite wird in Kerzen des
    gewählten Zeitrahmens umgerechnet (z. B. 3 Tage = 18 Kerzen bei 4 Std); mehr als 400 Kerzen gehen nicht – dann einen größeren Zeitrahmen wählen.</p>
    <p><b>Auswahl 50 / 80 / 90 % = Sicherheit:</b> Mit dieser Wahrscheinlichkeit soll der Kurs am Ende der Weite innerhalb des Bandes liegen.
    90 % ergibt ein breites Band (selten daneben), 50 % ein schmales (oft daneben). Die Mittellinie ist der mittlere Verlauf.</p>
    <p><b>Wie gerechnet wird:</b> Es werden bis zu 150 frühere Zeitpunkte gesucht, an denen Score und Kursschwung ähnlich waren wie heute.
    Wie sich der Kurs danach entwickelt hat, ergibt die Spanne – das ist eine Statistik aus der Vergangenheit, keine Vorhersage mit Gewissheit.</p>
    <p><b>Kräftiger Trichter</b> = Prognose von heute. <b>Blasses Band</b> = was jeweils eine Weite vorher vorhergesagt wurde; es läuft ohne Bruch in die
    Zukunft weiter (diese Prognosen gibt es schon). Liegt der Kurs meist im blassen Band, war die Prognose verlässlich – die Trefferquote steht in der Beschriftung.</p></div>`); });
let fcT = null;
const fcSet = (h, redraw) => { fcHours = Math.min(FC_MAXH, Math.max(1, Math.round(h) || 1)); store('fcHours', fcHours); fcSync();
  clearTimeout(fcT); if (redraw) fcT = setTimeout(() => { view = null; show(true); }, 250); };
$('tgFC').addEventListener('click', () => { showFC = !showFC; store('fc', showFC ? '1' : '0'); syncOpts(); view = null; show(true); });
$('fcR').addEventListener('input', () => { const h = fcFromSlider(+$('fcR').value); fcHours = h; $('fcD').value = Math.floor(h / 24); $('fcHh').value = h % 24; });
$('fcR').addEventListener('change', () => fcSet(fcFromSlider(+$('fcR').value), true));
['fcD', 'fcHh'].forEach(id => $(id).addEventListener('change', () => fcSet((+$('fcD').value || 0) * 24 + (+$('fcHh').value || 0), true)));
$('fcP').addEventListener('change', () => { fcP = +$('fcP').value; store('fcP', fcP); show(true); });
function fcFeat(c, Z){
  const n = c.length, lr = new Array(n).fill(0), mom = new Array(n).fill(null);
  for (let j = 1; j < n; j++) lr[j] = Math.log(c[j][4] / c[j - 1][4]);
  let s2 = 0;
  for (let j = 1; j < n; j++) { s2 += lr[j] * lr[j]; if (j > 100) s2 -= lr[j - 100] * lr[j - 100];
    if (j >= 100) { const sd = Math.sqrt(Math.max(s2, 0) / 100) * Math.sqrt(20); mom[j] = sd > 0 ? Math.log(c[j][4] / c[j - 20][4]) / sd : 0; } }
  return mom;
}
// Spanne für Kerze `now` aus Fällen j ≤ upto (deren Ergebnis nach H Kerzen schon bekannt war)
function fcBand(c, Z, mom, now, upto, H, P, lastOnly){
  const z0 = Z[now], m0 = mom[now]; if (z0 == null || m0 == null) return null;
  const cand = [];
  for (let j = 100; j <= upto; j++) { if (Z[j] == null || mom[j] == null) continue;
    cand.push([((Z[j] - z0) / 10) ** 2 + (mom[j] - m0) ** 2, j]); }
  if (cand.length < 40) return null;
  cand.sort((a, b) => a[0] - b[0]);
  const k = Math.max(30, Math.min(150, Math.round(cand.length * 0.08))), nb = cand.slice(0, k).map(x => x[1]);
  const lo = (1 - P / 100) / 2, q = (arr, p) => arr[Math.min(arr.length - 1, Math.max(0, Math.round(p * (arr.length - 1))))];
  const out = [];
  for (let h = lastOnly ? H : 1; h <= H; h++) { const r = nb.map(j => Math.log(c[j + h][4] / c[j][4])).sort((a, b) => a - b);
    out.push([q(r, lo), q(r, 0.5), q(r, 1 - lo)]); }
  return out;
}
const fcLabel = () => { const d = Math.floor(fcHours / 24), h = fcHours % 24; return [d ? d + (d === 1 ? ' Tag' : ' Tage') : '', h ? h + ' Std' : ''].filter(Boolean).join(' ') + ` (${fcH} Kerzen)`; };
function drawForecast(chart, T, Z, prec, timesX){
  if (!showFC || !Z) return '';
  const c = T.c, n = c.length, H = fcH, mom = fcFeat(c, Z);
  const band = H < n / 3 ? fcBand(c, Z, mom, n - 1, n - 1 - H, H, fcP) : null;
  if (!band) return `<span class="ovc"><span class="ovn">Prognose: zu wenig vergleichbare Fälle für ${fcLabel()} – kürzere Weite oder größeren Zeitrahmen wählen</span></span>`;
  const p0 = c[n - 1][4], t0 = c[n - 1][0];
  const mk = (k, col, st, w) => { const ls = chart.addLineSeries({color: col, lineWidth: w, lineStyle: st, priceLineVisible: false, lastValueVisible: true,
      crosshairMarkerVisible: false, priceFormat: {type: 'price', precision: prec, minMove: Math.pow(10, -prec)}});
    ls.setData([{time: t0, value: p0}].concat(band.map((b, h) => ({time: timesX[n + h] || t0 + (h + 1) * SEC[ctf], value: p0 * Math.exp(b[k])})))); };
  mk(2, '#a78bfa', 0, 2); mk(1, '#c4b5fd', 2, 1); mk(0, '#a78bfa', 0, 2);
  // Fläche zwischen den Linien (hinter den Kerzen): kräftig für heute, blass für das Band der früheren Prognosen
  const fut2 = [{time: t0, value: p0}].concat(band.map((b, h) => ({time: timesX[n + h] || t0 + (h + 1) * SEC[ctf], value: p0 * Math.exp(b[2])})));
  const futL = [{time: t0, value: p0}].concat(band.map((b, h) => ({time: timesX[n + h] || t0 + (h + 1) * SEC[ctf], value: p0 * Math.exp(b[0])})));
  UNDER.f.push({up: fut2, lo: futL, fill: 'url(#gFc)'});
  // Rückblick: für frühere Zeitpunkte i dieselbe Rechnung (nur mit damals bekannten Fällen) und die Spanne dort
  // einzeichnen, wo sie hingehört – H Kerzen später. So sieht man direkt, ob der Kurs im vorhergesagten Band lag.
  let hit = 0, tot = 0; const from = Math.max(150, Math.min(n - H - 20, 2 * H + 100)), stepN = Math.max(1, Math.floor((n - H - from) / 220));
  const pl = [[], [], []];
  // Das Band läuft ohne Bruch in die Zukunft weiter: Für die nächsten H Kerzen gibt es die Prognosen schon (gemacht in den
  // letzten H Kerzen). Der Trichter von heute endet genau dort, wo das Band mit der heutigen Prognose endet.
  const origins = []; for (let i = from; i < n; i += stepN) origins.push(i);
  if (origins[origins.length - 1] !== n - 1) origins.push(n - 1);
  for (const i of origins) { const b = fcBand(c, Z, mom, i, i - H, H, fcP, true); if (!b) continue;
    const e = b[b.length - 1], j = i + H, t = j < n ? c[j][0] : c[n - 1][0] + (j - (n - 1)) * SEC[ctf];
    if (j < n) { const r = Math.log(c[j][4] / c[i][4]); tot++; if (r >= e[0] && r <= e[2]) hit++; }
    for (let k = 0; k < 3; k++) pl[k].push({time: t, value: c[i][4] * Math.exp(e[k])}); }
  const fmtP = {type: 'price', precision: prec, minMove: Math.pow(10, -prec)};
  if (pl[0].length > 1) UNDER.f.unshift({up: pl[2], lo: pl[0], fill: 'rgba(167,139,250,.16)'});
  [[0, 'rgba(167,139,250,.38)', 0], [1, 'rgba(196,181,253,.28)', 2], [2, 'rgba(167,139,250,.38)', 0]].forEach(([k, col, st]) => { if (pl[k].length < 2) return;
    chart.addLineSeries({color: col, lineWidth: 1, lineStyle: st, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, priceFormat: fmtP}).setData(pl[k]); });
  const e = band[H - 1], capped = fcHraw() > FC_CAP ? ` (auf ${FC_CAP} Kerzen begrenzt)` : '';
  return `<span class="ovc"><span class="ovn"><i style="background:#a78bfa"></i>Prognose ${fcLabel()}${capped}, ${fcP} %: ${price(p0 * Math.exp(e[0]))} – ${price(p0 * Math.exp(e[2]))}${tot ? ` · blasses Band = frühere Vorhersagen, traf ${Math.round(100 * hit / tot)} % (${tot} Tests)` : ''}</span><button class="pbt x" id="fcx" aria-label="ausblenden">✕</button></span>`;
}
let showBZ = store('bz') === '1', showSZ = store('sz') === '1';
// Zonen-Art: 'score' = Kauf-/Verkaufszone aus dem Score, 'ziel' = Zielzonen aus Chartmustern und Elliott
var zoneMode = store('zoneMode') === 'ziel' ? 'ziel' : 'score';
$('tgTZ').addEventListener('click', () => { zoneMode = zoneMode === 'ziel' ? 'score' : 'ziel'; store('zoneMode', zoneMode); syncOpts(); zoneToggle('b'); zoneToggle('s'); try { drwRender(); } catch (e) {} });
$('tgBZ').addEventListener('click', () => { showBZ = !showBZ; store('bz', showBZ ? '1' : '0'); if (showBZ && zoneMode === 'ziel') { zoneMode = 'score'; store('zoneMode', zoneMode); try { drwRender(); } catch (e) {} } syncOpts(); zoneToggle('b'); zoneToggle('s'); });
$('tgSZ').addEventListener('click', () => { showSZ = !showSZ; store('sz', showSZ ? '1' : '0'); if (showSZ && zoneMode === 'ziel') { zoneMode = 'score'; store('zoneMode', zoneMode); try { drwRender(); } catch (e) {} } syncOpts(); zoneToggle('b'); zoneToggle('s'); });
// nur die Zone neu berechnen und die Flächen neu zeichnen – Chart, Simulation und Rangliste bleiben, wie sie sind
function zoneToggle(side){
  if (!G || !G.T || !G.leg) { show(true); return; }
  const Z = zArr(G.T); UNDER[side] = []; G.leg[side] = drawZones(null, G.T, Z, 0, side, G.tx); legRender(); usvRender(); }
function legRender(){ if (!G || !G.leg || !$('ph0')) return; const L = G.leg.ov + G.leg.b + G.leg.s + G.leg.f;
  $('ph0').innerHTML = L ? `<span class="pnote0">Im Kurs-Chart:</span>${L}` : (G.ph0base || ''); }
// Kaufzone: Sobald sich der Score der Kaufstufe nähert (10 Punkte davor), wird geschätzt, in welchem Preisbereich das
// Tief wahrscheinlich liegt – aus früheren Fällen dieses Coins: wie weit (in ATR) lag das Tief danach unter dem Kurs?
// Für jeden Fall werden nur frühere, schon abgeschlossene Fälle benutzt (keine Kenntnis der Zukunft).
function buyZones(T, Z, side){
  const sell = side === 's', c = T.c, n = c.length, b0 = sell ? (sellLv()[0] ?? 20) : (buyLv()[0] ?? 80), on = sell ? b0 + 10 : b0 - 10, H = Math.max(10, (D.modes[mode].pivN || 20) * 2);
  const atr = new Array(n).fill(null); let a = null;
  for (let j = 1; j < n; j++) { const tr = Math.max(c[j][2] - c[j][3], Math.abs(c[j][2] - c[j - 1][4]), Math.abs(c[j][3] - c[j - 1][4]));
    a = a == null ? tr : a + (tr - a) / 14; atr[j] = a; }
  const ev = []; let armed = true;
  for (let j = 1; j < n; j++) { const v = Z[j]; if (v == null) continue;
    if (sell ? v >= TR.sRe : v <= TR.bRe) armed = true;
    if (armed && (sell ? v <= on : v >= on) && atr[j]) { armed = false; let ex = sell ? -Infinity : Infinity;
      for (let k = j; k < Math.min(n, j + H); k++) ex = sell ? Math.max(ex, c[k][2]) : Math.min(ex, c[k][3]);
      ev.push({j, d: sell ? (ex - c[j][4]) / atr[j] : (c[j][4] - ex) / atr[j], done: j + H < n, end: Math.min(n - 1, j + H)}); } }
  const q = (arr, p) => { const s = arr.slice().sort((x, y) => x - y); return s[Math.min(s.length - 1, Math.max(0, Math.round(p * (s.length - 1))))]; };
  const zones = []; let hit = 0, tot = 0;
  ev.forEach((e, k) => { const past = ev.filter(f => f.done && f.end < e.j).map(f => f.d);
    const lo = past.length >= 5 ? q(past, 0.8) : 2.5, hi = past.length >= 5 ? q(past, 0.2) : 0.3;
    const z = sell ? {from: e.j, to: e.end, bot: c[e.j][4] + hi * atr[e.j], top: c[e.j][4] + lo * atr[e.j], n: past.length}
      : {from: e.j, to: e.end, top: c[e.j][4] - hi * atr[e.j], bot: c[e.j][4] - lo * atr[e.j], n: past.length};
    if (e.done) { let mn = sell ? -Infinity : Infinity; for (let k2 = e.j; k2 <= e.end; k2++) mn = sell ? Math.max(mn, c[k2][2]) : Math.min(mn, c[k2][3]);
      tot++; if (mn <= z.top && mn >= z.bot) hit++; }
    zones.push(z); });
  // Durchgehende Kurve: für jede Kerze Zone aus dem heutigen Kurs, der heutigen Schwankung (ATR) und den bisher
  // abgeschlossenen Fällen schätzen, leicht geglättet. Sichtbarkeit (3. Wert, 0…1) wächst, je näher der Score der Stufe kommt.
  const curve = new Array(n).fill(null), done = ev.filter(f => f.done).sort((x, y) => x.end - y.end); let di = 0; const dist = [];
  const near = sell ? b0 + 40 : b0 - 40; let sT = null, sB = null;
  for (let j = 1; j < n; j++) { while (di < done.length && done[di].end < j) dist.push(done[di++].d);
    const v = Z[j]; if (v == null || !atr[j]) { sT = sB = null; continue; }
    const lo = dist.length >= 5 ? q(dist, 0.8) : 2.5, hi = dist.length >= 5 ? q(dist, 0.2) : 0.3;
    const t0 = sell ? c[j][4] + hi * atr[j] : c[j][4] - hi * atr[j], b1 = sell ? c[j][4] + lo * atr[j] : c[j][4] - lo * atr[j];
    sT = sT == null ? t0 : sT + (t0 - sT) / 3; sB = sB == null ? b1 : sB + (b1 - sB) / 3;
    curve[j] = [sT, sB, sell ? Math.max(0, Math.min(1, (near - v) / 40)) : Math.max(0, Math.min(1, (v - near) / 40))]; }
  return {zones, hit, tot, curve, atrLast: atr[n - 1]};
}
// Zonen als Flächen mit Farbverlauf (hinter den Kerzen): Kaufzone hellgrün (oben, nahe am Kurs) → dunkelgrün,
// Verkaufszone hellrot (unten) → dunkelrot. Ränder gestrichelt.
function drawZones(chart, T, Z, prec, side, timesX){
  UNDER[side] = []; const on = (side === 's' ? showSZ : showBZ) && zoneMode !== 'ziel'; if (!on || !Z) return '';
  const {hit, tot, curve, atrLast} = buyZones(T, Z, side), col = side === 's' ? '#f87171' : '#4ade80';
  // 5 Farbstufen: vom Zonenrand am Kurs (blass) bis zum entferntesten Rand (kräftig)
  // kräftiger seit v49
  const STEPS = side === 's' ? ['rgba(252,165,165,.30)', 'rgba(248,113,113,.42)', 'rgba(239,68,68,.55)', 'rgba(220,38,38,.68)', 'rgba(185,28,28,.80)']
    : ['rgba(134,239,172,.30)', 'rgba(74,222,128,.42)', 'rgba(34,197,94,.55)', 'rgba(22,163,74,.68)', 'rgba(21,128,61,.80)'];
  // Abschnitte gleicher Sichtbarkeit (4 Stufen: kaum sichtbar … voll), lückenlos aneinander
  const VIS = [0.3, 0.5, 0.75, 1], visOf = p => p < 0.25 ? 0 : p < 0.5 ? 1 : p < 0.75 ? 2 : 3;
  const alpha = (c0, f) => c0.replace(/,([\d.]+)\)$/, (m, a) => ',' + (parseFloat(a) * f).toFixed(3) + ')');
  let run = [], rv = -1;
  const flush = (keepLast) => { if (run.length >= 2) {
      for (let k = 0; k < 5; k++) { const a = k / 5, b = (k + 1) / 5, f = run.fade ?? VIS[rv];
        UNDER[side].push({up: run.map(p => ({time: p.t, value: p.top + (p.bot - p.top) * a})), lo: run.map(p => ({time: p.t, value: p.top + (p.bot - p.top) * b})), fill: alpha(STEPS[k], f),
          edge: k === 0 && f >= 0.5 ? col : null, edgeLo: k === 4 && f >= 0.5 ? col : null}); } }
    run = keepLast && run.length ? [run[run.length - 1]] : []; };
  curve.forEach((v, j) => { if (!v) { flush(false); rv = -1; return; } const b = visOf(v[2]);
    if (b !== rv && run.length) { flush(true); } rv = b; run.push({t: T.c[j][0], top: v[0], bot: v[1]}); });
  flush(false);
  // Verlängerung in die Zukunft (so weit wie die Prognose, mindestens 10 Kerzen): wird nach rechts breiter und blasser
  const n = T.c.length, last = curve[n - 1];
  if (last && atrLast && timesX) { const Hf = Math.max(10, fcH || 10), lastV = VIS[visOf(last[2])];
    for (let k = 0; k < 5; k++) { const a = k / 5, b = (k + 1) / 5, up = [], lo = [];
      for (let h = 0; h <= Hf; h++) { const t = timesX[n - 1 + h]; if (t == null) break; const w = atrLast * 0.35 * Math.sqrt(h), tp = last[0], bt = side === 's' ? last[1] + w : last[1] - w;
        up.push({time: t, value: tp + (bt - tp) * a}); lo.push({time: t, value: tp + (bt - tp) * b}); }
      if (up.length > 1) UNDER[side].push({up, lo, fill: alpha(STEPS[k], Math.max(0.25, lastV) * 0.6), edge: k === 0 ? col : null, edgeLo: k === 4 ? col : null}); } }
  const nm = side === 's' ? 'Verkaufszone' : 'Kaufzone', what = side === 's' ? 'Hoch' : 'Tief';
  return `<span class="ovc"><span class="ovn"><i style="background:${col}"></i>${nm}${tot ? ` – ${what} lag in ${Math.round(100 * hit / tot)} % von ${tot} Fällen darin` : ` – Score kam der ${side === 's' ? 'Verkaufs' : 'Kauf'}schwelle bisher nie nahe (Schwelle prüfen)`}</span><button class="pbt x" id="${side === 's' ? 'szx' : 'bzx'}" aria-label="ausblenden">✕</button></span>`;
}
let UNDER = {f: [], b: [], s: []}, legTmp = null, ph0Tmp = '';
// Flächen hinter dem Kurs-Chart zeichnen (wird bei jedem Schieben/Zoomen neu berechnet)
function usvRender(){
  const sv = $('usv'); if (!sv || !G) return;
  const ts = G.pc.timeScale(), X = t => ts.timeToCoordinate(t), Y = v => G.cs.priceToCoordinate(v), W = sv.clientWidth;
  const defs = `<defs><linearGradient id="gBZ" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#86efac" stop-opacity=".55"/><stop offset="1" stop-color="#14532d" stop-opacity=".8"/></linearGradient>
    <linearGradient id="gSZ" x1="0" y1="1" x2="0" y2="0"><stop offset="0" stop-color="#fca5a5" stop-opacity=".55"/><stop offset="1" stop-color="#7f1d1d" stop-opacity=".8"/></linearGradient>
    <linearGradient id="gFc" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#a78bfa" stop-opacity=".45"/><stop offset="1" stop-color="#7c3aed" stop-opacity=".25"/></linearGradient></defs>`;
  const out = [];
  let vr = null; try { vr = ts.getVisibleRange(); } catch (e) {}
  const span = vr ? (vr.to - vr.from) * 0.05 + SEC[ctf] * 2 : 0, inV = p => !vr || (p.time >= vr.from - span && p.time <= vr.to + span);
  const cut = arr => { if (!vr) return arr; const a = arr.findIndex(inV); if (a < 0) return []; let b = arr.length - 1; while (b > a && !inV(arr[b])) b--;
    return arr.slice(Math.max(0, a - 1), Math.min(arr.length, b + 2)); };
  UNDER.f.concat(UNDER.b, UNDER.s).forEach(u0 => { const u = {up: cut(u0.up), lo: cut(u0.lo), fill: u0.fill, edge: u0.edge, edgeLo: u0.edgeLo};
    const up = u.up.map(p => [X(p.time), Y(p.value)]).filter(p => p[0] != null && p[1] != null), lo = u.lo.map(p => [X(p.time), Y(p.value)]).filter(p => p[0] != null && p[1] != null);
    if (up.length < 2 || lo.length < 2) return; if (Math.max(...up.map(p => p[0])) < -5 || Math.min(...up.map(p => p[0])) > W + 5) return;
    out.push(`<polygon points="${up.concat(lo.slice().reverse()).map(p => p[0].toFixed(1) + ',' + p[1].toFixed(1)).join(' ')}" fill="${u.fill}"/>`);
    const edge = (L, col) => out.push(`<polyline points="${L.map(p => p[0].toFixed(1) + ',' + p[1].toFixed(1)).join(' ')}" fill="none" stroke="${col}" stroke-width="1.6" stroke-opacity=".95"/>`);
    if (u.edge) edge(up, u.edge); if (u.edgeLo) edge(lo, u.edgeLo); });
  sv.innerHTML = defs + out.join('');
}
$('tgPiv').addEventListener('click', () => { showPiv = !showPiv; store('piv', showPiv ? '1' : '0'); syncOpts(); redraw(); });
$('tgCyc').addEventListener('click', () => { showCyc = !showCyc; store('cyc', showCyc ? '1' : '0'); syncOpts(); redraw(); });
$('thr').addEventListener('input', () => { store('thr_' + mode, $('thr').value); $('thrv').textContent = $('thr').value + ' %'; if (G) { G.zz = null; redraw(); } });
// Zusätzliche Linien im Score-Fenster (bleiben beim Wechsel des Zeitrahmens)
let zlines = new Set(); try { zlines = new Set(JSON.parse(store('zlines') || '[]') || []); } catch (e) {}
zlines.delete('K');   // v62: Kurzfrist-Score entfällt
function zlBar(){
  return `<span class="zlb">${[['L', 'Haupt', '#f472b6'], ['T', 'Zeitr.', '#facc15']].filter(([k]) => k !== ssrc)
    .map(([k, l, c]) => `<button class="cyb zlc${zlines.has(k) ? ' on' : ''}" data-zl="${k}" style="--c:${c}">+ ${l}</button>`).join('')}</span>`;
}
document.addEventListener('click', e => { const b = e.target.closest('.zlc'); if (!b) return;
  const k = b.dataset.zl; zlines.has(k) ? zlines.delete(k) : zlines.add(k); store('zlines', JSON.stringify([...zlines])); show(true); });
// Scores je Zeitrahmen: Übersicht + Schalter, um einzelne Kurven zusätzlich ins Score-Fenster zu legen
let tfc = new Set(); try { tfc = new Set(JSON.parse(store('tfc') || '[]') || []); } catch (e) {}
const TF_COL = ['#38bdf8', '#f472b6', '#facc15', '#4ade80', '#fb923c', '#c084fc', '#2dd4bf', '#f87171', '#a3e635'];
const lastV = a => { if (!a) return null; for (let i = a.length - 1; i >= 0; i--) if (a[i] != null) return a[i]; return null; };
function tfsTable(){
  if (!cur || !cur.data) return;
  const rows = D.tfs.map(([t, l], q) => { const T = cur.data.tf[t]; if (!T || !T.c) return '';
    const k = lastV(T._z0 ? T._z0.z : T.z), lv = lastV(T._z0 ? T._z0.zl : T.zl), has = !!(T['z' + sfx()]);
    const cell = v => v == null ? '<td class="v mut">–</td>' : `<td class="v"><b style="color:${color(v)}">${sn(v)}</b></td>`;
    return `<tr><td><i class="ldot" style="background:${TF_COL[q % 9]}"></i>${l}${t === ctf ? ' <small class="mut">(angezeigt)</small>' : ''}</td>${cell(k)}${cell(lv)}
      <td class="v">${has ? `<label class="sw"><input type="checkbox" class="tfsw" data-t="${t}" ${tfc.has(t) ? 'checked' : ''}><span></span></label>` : ''}</td></tr>`; }).join('');
  const G1 = lastV(cur.data.tf[ctf] && cur.data.tf[ctf].zg), G2 = lastV(cur.data.tf[ctf] && cur.data.tf[ctf].zgl);
  $('tfs').innerHTML = `<table class="tft"><tr class="ih"><th>Zeitrahmen</th><th class="v">Kurzfr.</th><th class="v">Langfr.</th><th class="v">Kurve</th></tr>
    <tr class="gsum"><td><b>Gesamt</b></td><td class="v"><b style="color:${color(G1)}">${sn(G1)}</b></td><td class="v"><b style="color:${color(G2)}">${sn(G2)}</b></td><td class="v mut">immer</td></tr>${rows}</table>`;
}
$('tfs').addEventListener('change', e => { const b = e.target.closest('.tfsw'); if (!b) return;
  b.checked ? tfc.add(b.dataset.t) : tfc.delete(b.dataset.t); store('tfc', JSON.stringify([...tfc])); show(true); });
// Score eines anderen Zeitrahmens auf die Kerzen des angezeigten Zeitrahmens legen (Wert der letzten abgeschlossenen Kerze)
function tfCurve(t2, T){
  const T2 = cur.data.tf[t2], z = T2 && T2['z' + sfx()]; if (!z) return null;
  const c2 = T2.c, s2 = SEC[t2], s1 = SEC[ctf]; let j = -1;
  return T.c.map(k => { const tEnd = k[0] + s1; while (j + 1 < c2.length && c2[j + 1][0] + s2 <= tEnd) j++; return j >= 0 ? z[j] : null; });
}
// Signale: Kauf-Tranche k beim ersten Eintritt über ihre Schwelle je Runde, Verkauf-Tranche k beim ersten Eintritt
// unter ihre Schwelle. Eine neue Runde beginnt, wenn der Score wieder die Mitte (50) erreicht.
// Signal an der Wende: Score war in der Zone (≥ Stufe bzw. ≤ Stufe) und dreht um mindestens TR.tTurn Punkte zurück
// Kontext für Pflicht-Bedingungen und Musterausbrüche: Teil-Scores (ind.s) und Ereignisse (ind.pat) des angezeigten Charts
var MCTX = {ind: null, pre: 0, lv: (j, v) => v};
// Pflicht-Bedingung: Ein Kauf- (Verkaufs-)Signal kommt nur, wenn alle als Pflicht markierten Indikatoren zu diesem
// Zeitpunkt mindestens (höchstens) ihren Schwellenwert haben. Fehlt ein Wert, gilt die Bedingung als erfüllt.
function mandOK(i, side){
  const m = TR.mand; if (!m) return true;
  for (const k in m) { const thr = m[k] && m[k][side]; if (thr == null) continue;
    const a = MCTX.ind && MCTX.ind.s && MCTX.ind.s[k]; if (!a) continue;
    const v = a[i - MCTX.pre]; if (v == null) continue;
    if (side === 'b' ? v < thr : v > thr) return false; }
  return true;
}
function hasMand(){ return !!(TR && TR.mand && Object.values(TR.mand).some(x => x && (x.b != null || x.s != null))); }
function signalsJS(z, from){
  const out = [], f0 = from || 0, tn = Math.max(0, +TR.tTurn || 0);
  const run = (lv, up, code) => { let armed = true, ext = null;
    for (let i = f0; i < z.length; i++) { const v = z[i]; if (v == null) continue;
      if (!armed) { if (up ? v <= TR.bRe : v >= TR.sRe) { armed = true; ext = null; } continue; }
      if (ext == null) { if (up ? v >= lv : v <= lv) ext = v; if (ext == null || tn > 0) continue; }
      ext = up ? Math.max(ext, v) : Math.min(ext, v);
      if ((up ? v <= ext - tn : v >= ext + tn) && mandOK(i, up ? 'b' : 's')) { out.push([i, code]); armed = false; ext = null; } } };
  buyLv().forEach((lv, k) => run(lv, true, 'B' + (k + 1)));
  sellLv().forEach((lv, k) => run(lv, false, 'S' + (k + 1)));
  return out.sort((a, b) => a[0] - b[0] || (a[1] < b[1] ? -1 : 1));
}
// Nachlauf-Stopp: Verkaufssignal erst ausführen, wenn der Kurs x % unter sein Hoch seit dem Signal fällt
function sigTrail(sg, c){
  const x = TR.sTrail / 100; if (!(x > 0)) return sg;
  const out = [];
  sg.forEach(([i, code]) => { if (code[0] !== 'S') { out.push([i, code]); return; }
    let peak = c[i][4];
    for (let j = i; j < c.length; j++) { peak = Math.max(peak, c[j][4]); if (c[j][4] <= peak * (1 - x)) { out.push([j, code]); return; } } });
  return out.sort((a, b) => a[0] - b[0] || (a[1] < b[1] ? -1 : 1));
}
// Echte Hochs/Tiefs (im Nachhinein): Kursumkehr um mindestens die eingestellte Schwelle
function zigzag(c, th){
  const out = []; if (c.length < 3) return out;
  let dir = 0, hiP = c[0][2], hiI = 0, loP = c[0][3], loI = 0;
  for (let i = 1; i < c.length; i++) {
    const h = c[i][2], l = c[i][3];
    if (dir === 0) {
      if (h > hiP) { hiP = h; hiI = i; } if (l < loP) { loP = l; loI = i; }
      if (hiP >= loP * (1 + th) && hiI > loI) { out.push([loI, 'T', loP]); dir = 1; }
      else if (loP <= hiP * (1 - th) && loI > hiI) { out.push([hiI, 'H', hiP]); dir = -1; }
    } else if (dir === 1) {
      if (h > hiP) { hiP = h; hiI = i; }
      if (l <= hiP * (1 - th)) { out.push([hiI, 'H', hiP]); dir = -1; loP = l; loI = i; }
    } else {
      if (l < loP) { loP = l; loI = i; }
      if (h >= loP * (1 + th)) { out.push([loI, 'T', loP]); dir = 1; hiP = h; hiI = i; }
    }
  }
  return out;
}
function idxAt(t){ const c = G.T.c; let lo = 0, hi = c.length - 1; if (t < c[0][0]) return -1;
  while (lo < hi) { const m = (lo + hi + 1) >> 1; if (c[m][0] <= t) lo = m; else hi = m - 1; } return lo; }


// ---------------- Simulation (Backtest) mit deutschen Steuer-Varianten (Schätzung)
const SIMDEF = {rpB: 0, txH: 0, hhN: 5, hhB: 1, hhH: 0, cyS: 0, gpW: 150, gpT: 0.3, gpR: 2, gpF: 1, gpH: 30, gpL: 0, wF: 1, stg: 3, cyA: 0, anSt: 1, anTr: 0.25, anSh: 4, anM: 10, llS: 5, llT: 0, tlR: 1, tlS: 1, tlBE: 1, tlTP: 'a', tlTr: 'swing', tlD: 'long', start: '2022-01-01', budget: 10000, prod: 'spot', fee: 0.1, lev: 2, fund: 10, taxP: 35, freeP: 1000, taxC: 26.375, freeC: 1000,
  rule: 'now', kist: '0', mar: false,
  strat: 'tranche', dPct: 5, pStake: 50, pStop: 3, pAdd: 10, pMax: 3, pRet: 20, slip: 0.05, lsL: 35, lsS: 35, lsT: 5, lsC: 50, trN: 200, tf: false, crv: 0, trB: 2, trF: 50, tsInit: 50, tsAdd: 25, tsPart: 25, re: 0, reAmt: 25, cn: 0, cnBud: 15, cnK: 3, cnF: 1.5, cnR: 50, cnX: 'b', bBase: 'start', bGrow: 1, rbW: 50, rbB: 10, vtT: 60, vtN: 30, fInd: 'Coinbase-Prämie', fTh: 60, fMode: 'in', kCn: 1, kTop: 1, gStep: 3, gN: 10, gRe: 'yes', cyM: 'trend', cyG: 2, cyS: 0, dsS: 50, dsF: 'all', dsRt: 1, dsL: 1, dwK: 15, dwMax: 3, sTp: false,
  goal: 'usd', fr: 0, dEnt: 50, dStep: 20, dGrow: 1.5, dT: 10, dRb: 8, dLev: 3, hPct: 100, hTrig: 'sig', phU: 'hold', phS: 'sig', phD: 'cash', kU: 'hold', kD: 'hedge', kTp: 1};
const STRATS = {r200t: '200-Tage + RP + Nachlauf-Stop + Warteregel (Favorit 1)', tilt: 'Neigung 60–100 % (200-Tage + RP)', r200: '200-Tage + Realized Price, Gewinne nach 1 Jahr', sma200: 'Messlatte 200-Tage-Ø (über = investiert)', kiss: 'Einfach-Regel (Treppe)', rtest: 'Ausbruch + Retest (halber Ausstieg)', mrat: 'Muster-Rating (früh ab 70, sonst Retest)', mrat20: 'Muster-Rating, nur Top 20 %', cfm2: 'Bestätigung Tag + Woche', cfm3: 'Bestätigung Tag + Woche + Gesamtmarkt', cashrf: 'Bargeld mit Zins (Messlatte)', trancheV: 'Tranchen (Score mit Zyklus-Verstärker)', comboV: 'Kombi (Score mit Zyklus-Verstärker)', mix: 'Mix der Besten (monatlich)', mixd: 'Mix der Besten (ab 10 % Abweichung)', mixk: 'Mix mit Kombi (monatlich)', hhhl: 'Higher Lows (Marktstruktur)', trendxn: 'Trendfolge Plus ohne Zyklus', lgap: 'Liquiditätslücke', lgapm: 'Liquiditätslücke + Musterausbruch', lgapb: 'BTC halten + Lücken (BTC-Sicherheit)', lgapu: 'BTC halten + Lücken (Short BTC / Long Dollar)', trendx: 'Trendfolge Plus', trendxs: 'Trendfolge Plus Long + Short', anti: 'Antizyklisch (oben Bargeld)', antis: 'Antizyklisch 5× (unbegrenzt neu)', antil: 'Antizyklisch 5× (max. 3 Versuche)', lline: 'Lange Trendlinien', tlr: 'Trendlinien-Retest (voll)', tlrs: 'Trendlinien-Retest (hochskalieren)', rot: 'Rotation Top 10 (geschönt)', carry: 'Funding-Carry (Spot long + Perp short)', phw: 'Phasen-Sieger', tranche: 'Tranchen', dauer: 'Dauer-Tranchen', pyra: 'Pyramide (Futures)', tpyra: 'Trend-Pyramide (Futures)', short: 'Short-Tranchen (Futures)', ls: 'Long + Short (Futures)', hedge: 'Absicherung', dpyra: 'Tief-Pyramide', phase: 'Phasen', combo: 'Kombi',
  trend: 'Trendfolge (Durchschnitt)', trendf: 'Trendfolge + Filter', rebal: 'Rebalancing', grid: 'Grid-Trading', cyc: 'Zyklus-Stufen', dual: 'Doppel-Szenario', sbtx: 'Score kaufen, Trend verkaufen', dcaw: 'Sparplan nach Score', volt: 'Schwankungs-Steuerung', trendb: 'Trendfolge mit Puffer', trends: 'Trendfolge + Score', cross: 'Kreuzung zweier Durchschnitte', rand: 'Zufallssignale', dca: 'Sparplan wöchentlich', hold: 'Kaufen & Halten'};
const BASES = new Set(['trend', 'rand', 'dca', 'hold', 'cashrf']);   // Messlatten
const EXTRA = new Set(['rot', 'carry', 'phw', 'mix', 'mixd', 'mixk', 'cfm2', 'cfm3', 'mrat', 'mrat20', 'sma200', 'kiss', 'rtest', 'r200', 'r200t', 'tilt']);              // eigene Rechnung außerhalb der Simulation (nicht „Anwenden“-fähig)
// § 23 EStG (private Veräußerungsgeschäfte): Krypto direkt und ETPs mit Lieferanspruch – nicht im Reform-Szenario
const priv23 = P => (P.prod === 'spot' || P.prod === 'etpL') && P.rule !== 'reform';
// Steuer-Vorgaben nach geltendem Recht (Stand November 2026)
function taxDefaults(P){
  const k = +P.kist / 100, abg = 1 / (4 + k);                    // Abgeltungsteuer mit Kirchensteuer: 25 % / (1 + 25 % · KiSt-Satz)
  return {taxP: SIMDEF.taxP, taxC: Math.round(abg * (1 + 0.055 + k) * 100000) / 1000, freeC: P.mar ? 2000 : 1000, freeP: 1000};
}
function taxBox(){
  const d = taxDefaults(SIM), f = v => String(v).replace('.', ',');
  const same = d.taxC === SIM.taxC && d.freeC === SIM.freeC && d.freeP === SIM.freeP && +SIM.taxP > 0;
  $('taxbox').innerHTML = `${+SIM.taxP > 0 ? '' : '<b class="dn">Persönlicher Steuersatz steht auf 0 % – Gewinne auf Spot-Käufe unter einem Jahr bleiben dann unversteuert. Grundeinstellung: 35 %.</b><br>'}<b>Steuer-Vorgaben (geltendes Recht, Stand Nov. 2026)</b>: persönlicher Steuersatz (Grundeinstellung) ${f(d.taxP)} %, Abgeltungsteuer ${f(d.taxC)} % (25 % + Soli${+SIM.kist ? ' + Kirchensteuer' : ''}),
    Sparerpauschbetrag ${d.freeC} €, Freigrenze private Veräußerungsgeschäfte ${d.freeP} € je Person.
    ${same ? '<span class="up">✓ übernommen</span>' : '<button class="chip sm" id="taxApply">Vorgaben übernehmen</button>'}
    <br><span class="mut">Den persönlichen Steuersatz (Grenzsteuersatz inkl. Soli) kennst nur du – typisch 30–45 %.
    ${SIM.rule === 'reform' ? 'Reform-Szenario: Die geplante Abschaffung der Haltefrist ist noch nicht beschlossen; gerechnet wird ohne Bestandsschutz für alle Verkäufe.' : 'Eine Abschaffung der Haltefrist ist geplant, aber noch nicht beschlossen – mit „Steuerregel“ kannst du sie durchspielen.'}</span>`;
}
document.addEventListener('click', e => { if (e.target.id !== 'taxApply') return;
  Object.assign(SIM, taxDefaults(SIM)); store('sim', JSON.stringify(SIM));
  ['simTaxP', 'simTaxC', 'simFreeC', 'simFreeP'].forEach(id => $(id).value = SIM[SIMF[id]]); simulate(); });
let SIM = Object.assign({}, SIMDEF); try { Object.assign(SIM, JSON.parse(store('sim') || '{}')); } catch (e) {}
// v36: entfernte Strategien auf ihre Nachfolger umstellen
if (SIM.strat === 'trendb') SIM.strat = 'trend'; else if (SIM.strat === 'dauer') { SIM.strat = 'tranche'; SIM.bBase = 'cash'; } else if (SIM.strat === 'ls') SIM.strat = 'tranche';
const SIMF = {simStart: 'start', simBudget: 'budget', simProd: 'prod', simFee: 'fee', simLev: 'lev', simFund: 'fund',
  simTaxP: 'taxP', simFreeP: 'freeP', simTaxC: 'taxC', simFreeC: 'freeC', simRule: 'rule', simKist: 'kist', simMar: 'mar',
  simStrat: 'strat', simDPct: 'dPct', simPStake: 'pStake', simPStop: 'pStop', simPAdd: 'pAdd', simPMax: 'pMax', simPRet: 'pRet',
  simSlip: 'slip', simLsL: 'lsL', simLsS: 'lsS', simLsT: 'lsT', simLsC: 'lsC', simTrN: 'trN', simTf: 'tf', simCrv: 'crv', simTrB: 'trB', simTrF: 'trF', simTsInit: 'tsInit', simTsAdd: 'tsAdd', simTsPart: 'tsPart', simRe: 're', simReAmt: 'reAmt', simCn: 'cn', simCnBud: 'cnBud', simCnK: 'cnK', simCnF: 'cnF', simCnR: 'cnR', simCnX: 'cnX', simBBase: 'bBase', simBGrow: 'bGrow',
  simGoal: 'goal', simFr: 'fr', simDEnt: 'dEnt', simDStep: 'dStep', simDGrow: 'dGrow', simDT: 'dT', simDRb: 'dRb', simDLev: 'dLev', simHPct: 'hPct', simHTrig: 'hTrig', simPhU: 'phU', simPhS: 'phS', simPhD: 'phD', simKU: 'kU', simKD: 'kD', simKTp: 'kTp', simKCn: 'kCn', simKTop: 'kTop', simRbW: 'rbW', simRbB: 'rbB', simFInd: 'fInd', simFTh: 'fTh', simFMode: 'fMode', simVtT: 'vtT', simVtN: 'vtN', simGStep: 'gStep', simGN: 'gN', simGRe: 'gRe', simCyM: 'cyM', simCyG: 'cyG', simCyS: 'cyS', simDsS: 'dsS', simDsF: 'dsF', simDsRt: 'dsRt', simDsL: 'dsL', simDwK: 'dwK', simDwMax: 'dwMax', simSTp: 'sTp'};
Object.entries(SIMF).forEach(([id, k]) => { const el = $(id); if (el.type === 'checkbox') el.checked = !!SIM[k]; else el.value = SIM[k];
  el.addEventListener('change', () => { SIM[k] = el.type === 'checkbox' ? el.checked : el.type === 'number' ? +el.value : el.value; store('sim', JSON.stringify(SIM));
    if (k === 'cn') SIM.cn = el.checked ? 1 : 0;
    stBadge(); hint('✓ übernommen', 1200);
    clearTimeout(simT); simT = setTimeout(() => { if (/^(strat|pRet|pStop|dPct|pStake|pAdd|pMax|slip|ls.|trN|tf|crv|trB|trF|ts.+|re|reAmt|cn.*|bBase|bGrow|goal|fr|dEnt|dStep|dGrow|dT|dRb|dLev|hPct|hTrig|phU|phS|phD|kU|kD|kTp|kCn|kTop|rbW|rbB|vtT|vtN|fInd|fTh|fMode|gStep|gN|gRe|cyM|cyG|cyS|dsS|dsF|dsRt|dsL|dwK|dwMax|sTp)$/.test(k)) show(true); else simulate(); }, 60); }); });
let simT = null;
// Schild über dem Kurs-Chart: welche Strategie gerade in der Simulation aktiv ist (antippen = zu den Einstellungen)
function stBadge(){ const b = $('stbadge'); if (!b) return; if (!simOn) { b.style.display = 'none'; return; }
  const st = SIM.strat || 'tranche', x = [];
  if (SIM.goal === 'btc') x.push('Ziel BTC'); if (SIM.tf && !BASES.has(st)) x.push('Trendfilter'); if (st === 'combo') x.push('Top-Indikatoren', 'Wendepunkt-Schwellen', 'Crash-Netz'); else if (SIM.cn) x.push('Crash-Netz'); if (SIM.re > 0) x.push('Wiedereinstieg');
  if (SIM.crv > 0) x.push('Chance/Risiko ≥ ' + SIM.crv); if (SIM.fr > 0) x.push('Fixrisiko ' + SIM.fr + ' %'); if (wmode !== 'std') x.push('Gewichtung ' + WMODES[wmode]);
  b.style.display = ''; b.innerHTML = `<span>▶ Pfeile, Linie „Sim.“ und Vorsprung zeigen:</span><b>${esc(STRATS[st] || st)}</b>${x.map(t => `<span class="chip sm on" style="--c:#e879f9">${esc(t)}</span>`).join('')}<span class="mut">› Einstellungen</span>`; }
$('stbadge').addEventListener('click', () => { goTab('strat'); const d = $('simbox').querySelector('details'); if (d) d.open = true; $('simbox').scrollIntoView({behavior: 'smooth', block: 'start'}); });
let simOn = store('simOn') !== '0';
// v68: Score-Fenster unter dem Kurs nur auf Wunsch – sonst zeigt das untere Fenster den Vorsprung der Simulation gegen Halten
let zWin = store('zWin') === '1';
document.addEventListener('click', e => { const b = e.target.closest('#tgZw,[data-zw]'); if (!b) return; zWin = !zWin; store('zWin', zWin ? '1' : '0'); try { syncOpts(); } catch (x) {} if (cur && cur.data) show(true); });
$('tgSim').addEventListener('click', () => { simOn = !simOn; store('simOn', simOn ? '1' : '0'); syncOpts(); simulate(); });
function eqClear(){ if (G && G.eqS) { try { G.pc.removeSeries(G.eqS); } catch (e) {} G.eqS = null; }
  if (G && G.vsS) { try { G.pc.removeSeries(G.vsS); } catch (e) {} G.vsS = null; }
  if (G && G.phS) { try { G.pc.removeSeries(G.phS); } catch (e) {} G.phS = null; } }
// Choppiness-Index (vom Server) an Kerze i: über 61,8 = Seitwärtsmarkt – die Phasen-Erkennung zählt das als „seitwärts“
const chopAt = i => { const x = MCTX && MCTX.ind && MCTX.ind.x && MCTX.ind.x.chop; if (!x) return -1; const v = x[i - (MCTX.pre || 0)]; return v == null ? -1 : v; };
// Marktphase je Kerze (wie in der Phasen-Strategie): u = aufwärts, d = abwärts, s = seitwärts
function phasesOf(c, N){ N = Math.max(5, N || 200); const out = new Array(c.length).fill('s'), sm = new Array(c.length).fill(null); let sum = 0;
  for (let i = 0; i < c.length; i++) { sum += c[i][4]; if (i >= N) sum -= c[i - N][4]; if (i >= N - 1) sm[i] = sum / N;
    const a = sm[i], b = i >= 20 ? sm[i - 20] : null; if (a != null && b != null) out[i] = chopAt(i) > 61.8 ? 's' : c[i][4] > a && a > b ? 'u' : c[i][4] < a && a < b ? 'd' : 's'; }
  return out; }
// Gleichmäßigkeit des Vorsprungs: Monat für Monat Rendite der Strategie minus Rendite des Kurses
function steadiness(ts, val, px, from){
  let pm = null, pv = null, pp = null; const ex = [];
  ts.forEach((t, j) => { if (t < (from || 0) || val[j] == null || px[j] == null) return; const d = new Date(t * 1000), m = d.getUTCFullYear() * 12 + d.getUTCMonth();
    if (pm == null) { pm = m; pv = val[j]; pp = px[j]; return; }
    if (m !== pm) { ex.push((val[j] / pv - 1) * 100 - (px[j] / pp - 1) * 100); pm = m; pv = val[j]; pp = px[j]; } });
  if (ex.length < 3) return null;
  const mean = ex.reduce((a, b) => a + b, 0) / ex.length, sd = Math.sqrt(ex.reduce((a, b) => a + (b - mean) * (b - mean), 0) / ex.length) || 1;
  // Kennzahl: Anteil Monate vorn und Verhältnis mittlerer Vorsprung / Schwankung des Vorsprungs (aufs Jahr gerechnet)
  return {months: ex.length, ahead: ex.filter(x => x > 0).length, share: ex.filter(x => x > 0).length / ex.length * 100, ir: mean / sd * Math.sqrt(12), mean};
}
// Kern der Simulation: von Kerze i0 bis i1, mit Einstellungen P (Simulation) und den aktuellen Tranchen (TR)
// Zufallszahlen mit festem Startwert (für die Zufalls-Messlatte reproduzierbar)
function rng(seed){ let a = seed >>> 0; return () => { a = (a + 0x6D2B79F5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1);
  t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }
// Gleich viele Kauf- und Verkaufssignale wie der Score, aber an zufälligen Kerzen
function randomSig(sig, i0, i1, seed){
  const r = rng(seed * 7919 + i0 * 31 + i1);
  return sig.map(([, code]) => [i0 + Math.floor(r() * (i1 - i0 + 1)), code]).sort((a, b) => a[0] - b[0] || (a[1] < b[1] ? -1 : 1));
}
// Kern der Simulation: von Kerze i0 bis i1, mit Einstellungen P (Simulation) und den aktuellen Tranchen (TR).
// Positionen (lots) haben eine Richtung d: +1 = long, −1 = short (nur Futures).
function simCore(c, Z, i0, i1, P){
  if (P.strat === 'trendxn') P = Object.assign({}, P, {strat: 'trendx', cyA: 0});    // Trendfolge Plus ohne Zyklus-Verstärker
  const strat = P.strat || 'tranche';
  if (strat === 'trendxs' || strat === 'antis' || strat === 'antil') P = Object.assign({}, P, {prod: 'fut', lev: 1});
  if (strat === 'cashrf' || strat === 'hhhl' || strat === 'trendx' || strat === 'anti' || strat === 'lline' || strat === 'lgapb' || strat === 'lgapu') P = Object.assign({}, P, {prod: 'spot', lev: 1});
  if (strat === 'lgap' || strat === 'lgapm') P = Object.assign({}, P, {prod: 'spot', lev: 1});   // Konto in Dollar, Trades als eigene Hebel-Position
  if (strat === 'tlr' || strat === 'tlrs' || strat === 'pyra' || strat === 'tpyra' || strat === 'dpyra' || strat === 'dual' || strat === 'short' || strat === 'ls' || (strat === 'phase' && P.phD === 'short') || (strat === 'combo' && (P.kU === 'pyr' || P.kD === 'short'))) P = Object.assign({}, P, {prod: 'fut'});
  if (strat === 'combo' && P.prod === 'fut' && !(P.kU === 'pyr' || P.kD === 'short')) P = Object.assign({}, P, {prod: 'spot'});   // Futures
  if (strat === 'tpyra' || strat === 'dpyra' || strat === 'phase' || strat === 'combo') P = Object.assign({}, P, {lev: 1});
  if (strat === 'dual') P = Object.assign({}, P, {lev: Math.max(1, +P.dsL || 1)});   // ohne Hebel starten, Hebel wächst nur aus Gewinnen
  if (strat === 'hedge') P = Object.assign({}, P, {prod: 'spot'});   // Absicherung: Bitcoin halten (Spot), Short als Termingeschäft getrennt
  if ((strat === 'dca' || strat === 'dcaw' || strat === 'sbtx' || strat === 'hold' || strat === 'trend' || strat === 'trendf') && P.prod === 'fut') P = Object.assign({}, P, {prod: 'spot'});   // Messlatten ohne Hebel
  if (strat === 'hold') return simCore(c, Z, i0, i1, Object.assign({}, P, {strat: 'dca', _hold: true}));
  const fut = P.prod === 'fut', fee = ((+P.fee || 0) + (+P.slip || 0)) / 100;    // Gebühr + Schlupf je Ausführung
  const L = fut ? Math.max(1, P.lev) : 1, fund = fut ? (+P.fund || 0) / 100 : 0, MIN = 5;
  const eurTo = t => ccy === 'EUR' ? 1 : (fxAt(t) || 1.1);        // Steuer-Freigrenzen sind in Euro
  let sig = strat === 'trend' || strat === 'trendf' || strat === 'dca' ? [] : P._sigAll ? P._sigAll.filter(x => x[0] >= i0 && x[0] <= i1) : sigTrail(signalsJS(Z, i0), c).filter(x => x[0] <= i1);
  if (strat === 'rand') sig = randomSig(sig, i0, i1, P.seed || 1);
  // Kombi: Kauf-/Verkaufsschwellen aus der Wendepunkt-Analyse – nur mit Wendepunkten, die vor dem Start schon feststanden
  let kTh = null;
  if (strat === 'combo' && +P.kTp > 0) { kTh = tpThresholds(c, Z, i0, 20);
    if (kTh) sig = withTR(Object.assign({}, TR, kTh), () => sigTrail(signalsJS(Z, i0), c)).filter(x => x[0] <= i1); }
  // Verkaufsschwelle aus der Wendepunkt-Analyse (nur Hochs, die beim Start schon feststanden), mit Bestätigung (Score dreht ≥ 3 Punkte zurück).
  // Kaufsignale bleiben wie eingestellt; nur die Verkaufssignale werden ersetzt.
  let sTh = null;
  if (+P.sTp > 0 && strat !== 'combo' && sig.length >= 0) { sTh = tpThresholds(c, Z, i0, 20);
    if (sTh) { const sells = withTR(Object.assign({}, TR, {sStart: sTh.sStart, sN: 1, sStep: 0, tTurn: Math.max(3, +TR.tTurn || 0)}), () => sigTrail(signalsJS(Z, i0), c))
        .filter(x => x[1][0] === 'S' && x[0] >= i0 && x[0] <= i1).map(x => [x[0], 'S' + nS]);
      sig = sig.filter(x => x[1][0] !== 'S').concat(sells).sort((a, b) => a[0] - b[0] || (a[1] < b[1] ? -1 : 1)); } }
  let cash = P.budget, lots = [], rows = [], fees = 0, fundTot = 0, taxes = 0, si = 0, invSum = 0, invN = 0, wins = [], losses = [], crvSkip = 0;
  const yr = {};   // Gewinne je Jahr: priv (privates Veräußerungsgeschäft) / cap (Kapitalerträge)
  const addGain = (t, kind, g) => { const y = new Date(t * 1000).getUTCFullYear(); yr[y] = yr[y] || {priv: 0, cap: 0, t}; yr[y][kind] += g; yr[y].t = t; };
  // Steuer je Jahr. § 23: Freigrenze (bis dahin steuerfrei, darüber alles steuerpflichtig), Verluste nur mit § 23-Gewinnen
  // verrechenbar und vortragbar. Kapitalerträge (ETP ohne Lieferanspruch, Futures): Verluste voll verrechenbar (die
  // 20.000-€-Grenze für Termingeschäfte ist seit dem Jahressteuergesetz 2024 abgeschafft), Vortrag, dann Sparerpauschbetrag.
  const carry = {priv: 0, cap: 0};
  const taxYear = y => { const g = yr[y]; if (!g || g.done) return 0; g.done = true; let tx = 0;
    if (g.priv > 0 && g.priv >= P.freeP * eurTo(g.t)) { const net = g.priv + carry.priv; if (net > 0) { tx += net * P.taxP / 100; carry.priv = 0; } else carry.priv = net; }
    else if (g.priv < 0) carry.priv += g.priv;
    const nc = g.cap + carry.cap;
    if (nc > 0) { tx += Math.max(0, nc - P.freeC * eurTo(g.t)) * P.taxC / 100; carry.cap = 0; } else carry.cap = nc;
    return tx; };
  // Finanzierung: Long-Positionen zahlen sie (vorsichtig gerechnet: Shorts bekommen nichts gutgeschrieben)
  const fundOf = (lt, t) => fut && lt.d > 0 && !lt.spot ? lt.margin * lt.lev * fund * (t - lt.t) / 31557600 : 0;
  const lotValue = (lt, px, t) => fut ? Math.max(0, lt.margin + lt.d * lt.units * (px - lt.entry) - fundOf(lt, t)) : lt.units * px;
  let curYear = new Date(c[i0][0] * 1000).getUTCFullYear();
  const eq = new Array(c.length).fill(null), snap = new Map(); let snapN = 0;
  const used = d => lots.reduce((a, lt) => a + (lt.d === d ? lt.cost : 0), 0);
  // Position eröffnen: Betrag amt (Marge bzw. Kaufbetrag); Gebühr auf den Positionswert (bei Futures inkl. Hebel)
  const openLot = (t, px, amt, d, label) => { amt = Math.min(amt, cash - netRes); if (amt < MIN) return false;
    const f = amt * L * fee / (1 + L * fee), inv = amt - f;
    fees += f; cash -= amt; lots.push({t, d, entry: px, units: inv * L / px, margin: inv, cost: amt, lev: L}); rows.push([t, label, px, amt, null, '']); return true; };
  // Einheiten einer Richtung schließen (älteste zuerst)
  const closeUnits = (t, px, need, d, label) => {
    for (let q = 0; q < lots.length && need > 1e-12;) { const lt = lots[q]; if (lt.d !== d) { q++; continue; }
      const u = Math.min(lt.units, need), fr = u / lt.units;
      const fc = fundOf(lt, t) * fr, val = lotValue(lt, px, t) * fr, f = u * px * fee, net = Math.max(0, val - f), basis = lt.cost * fr;
      const gain = net - basis, held = (t - lt.t) / 86400; fees += f; fundTot += fc; cash += net;
      if (d > 0) { lastSell = px; reStep = 0; }
      const kind = fut && !lt.spot ? 'cap' : (priv23(P) || lt.spot) ? (held > 365 ? null : 'priv') : 'cap';
      if (kind) addGain(t, kind, gain);
      if (basis > 0) (gain >= 0 ? wins : losses).push(Math.abs(gain) / basis);
      rows.push([t, label, px, net, basis ? (net / basis - 1) * 100 : 0,
        `${d > 0 ? 'Kauf' : 'Short'} ${fmtDate(lt.t)} @ ${price(lt.entry)} · ${Math.round(held)} T · ${kind ? 'steuerpflichtig' : 'steuerfrei (> 1 Jahr)'}`]);
      lt.units -= u; lt.margin *= (1 - fr); lt.cost -= basis; lt.t2 = t; need -= u;
      if (lt.units <= 1e-12) lots.splice(q, 1); else q++; } };
  const unitsOf = d => lots.reduce((a, lt) => a + (lt.d === d ? lt.units : 0), 0);
  // Crash-Netz: ein Teil des Budgets liegt als 5 Kauf-Stufen unter dem Hoch der letzten 10 Kerzen (Abstand = Vielfaches der
  // normalen Schwankung ATR, jede Stufe um den Faktor cnF größer). Ausführung im Docht zum Stufenpreis (bei Kurslücke zum
  // Eröffnungskurs). Ausstieg: Rückprall-Variante, wenn cnR % des Absturzes aufgeholt sind; Halte-Variante beim nächsten
  // Verkaufssignal des Scores. Danach wird das Netz neu gespannt. Läuft getrennt von der Strategie (eigenes Geld, eigene Positionen).
  const cnOn = (+P.cn > 0 || (strat === 'combo' && +P.kCn !== 0)) && !/^(dca|hold|rand)$/.test(strat);      // Kombi: Crash-Netz ist ein Baustein (an/aus)
  let netRes = cnOn ? P.budget * (+P.cnBud || 15) / 100 : 0, netLots = [], cnFill = [0, 0, 0, 0, 0].map(() => false), cnEp = null, cnN = 0, atrC = null;
  const cnW = [0, 1, 2, 3, 4].map(k => Math.pow(+P.cnF || 1.5, k)), cnWs = cnW.reduce((a, b) => a + b, 0), cnBase = netRes;
  const cnSell = new Set(cnOn && P.cnX === 'h' ? (P._sigAll || sigTrail(signalsJS(Z, i0), c)).filter(x => x[1][0] === 'S').map(x => x[0]) : []);
  const netVal = px => netLots.reduce((a, lt) => a + lt.units * px, 0);
  const netExit = (t, px, label) => { netLots.forEach(lt => { const val = lt.units * px, f = val * fee, net = val - f, gain = net - lt.cost, held = (t - lt.t) / 86400;
      fees += f; cash += net; netRes += net; const kind = fut ? 'cap' : priv23(P) ? (held > 365 ? null : 'priv') : 'cap'; if (kind) addGain(t, kind, gain);
      (gain >= 0 ? wins : losses).push(Math.abs(gain) / lt.cost);
      rows.push([t, label, px, net, (net / lt.cost - 1) * 100, `Crash-Netz ${fmtDate(lt.t)} @ ${price(lt.entry)} · ${Math.round(held)} T`]); });
    netLots = []; cnFill = cnFill.map(() => false); cnEp = null; };
  // Sparplan: gleicher Betrag jede Woche
  const weeks = Math.max(1, Math.round((c[i1][0] - c[i0][0]) / 604800) + 1), dcaAmt = P._hold ? P.budget : P.budget / weeks; let nextDca = c[i0][0];
  // Trendfolge: gleitender Durchschnitt über trN Kerzen
  const trN = Math.max(5, +P.trN || 200); let sma = null, ssum = 0, smaPrev = null;
  const TRS = new Set(['trend', 'trendb', 'trends', 'cross', 'trendf', 'sbtx']);
  const useT = TRS.has(strat) || strat === 'tpyra' || strat === 'phase' || strat === 'combo' || !!P.tf || (strat === 'hedge' && (P.hTrig || 'sig') !== 'sig');
  if (useT) { for (let k = Math.max(0, i0 - trN); k < i0; k++) ssum += c[k][4]; }
  // schneller Durchschnitt (Kreuzung zweier Durchschnitte)
  const trF = Math.max(3, Math.min(trN - 1, +P.trF || 50)); let fsum = 0, fma = null;
  if (strat === 'cross') { for (let k = Math.max(0, i0 - trF); k < i0; k++) fsum += c[k][4]; }
  // Wiedereinstieg: nach einem Verkauf läuft der Kurs weiter hoch → je größer der Abstand, desto mehr zurückkaufen
  const reOn = +P.re > 0 && !/^(short|pyra|tpyra|dca|hold|trend|trendb|cross|rebal|volt|grid|cyc|dual|dcaw|sbtx)$/.test(strat);
  let lastSell = null, reStep = 0, lastBuy = null, buyRow = 0;
  // Chance-Risiko-Verhältnis vor einem Einstieg (d = +1 long, −1 short). Ziel: höchstes Hoch der letzten 100 Kerzen
  // (liegt der Kurs schon darüber: Abstand zum Tief der letzten 20 Kerzen nach oben abgetragen); Risiko: Abstand zum Stop
  // (ohne eigenen Stop: Tief bzw. Hoch der letzten 20 Kerzen). Nur wenn Chance/Risiko ≥ P.crv, wird eingestiegen.
  const crvOK = (i, d, px, stopPx, tgtPx) => { if (!(P.crv > 0)) return true;
    let lo20 = Infinity, hi20 = -Infinity, hh = -Infinity, ll = Infinity;
    for (let k = Math.max(0, i - 99); k <= i; k++) { if (k >= i - 19) { lo20 = Math.min(lo20, c[k][3]); hi20 = Math.max(hi20, c[k][2]); } hh = Math.max(hh, c[k][2]); ll = Math.min(ll, c[k][3]); }
    const stp = stopPx != null ? stopPx : d > 0 ? lo20 : hi20;
    let tg = tgtPx != null ? tgtPx : d > 0 ? (hh > px * 1.001 ? hh : px + (px - lo20)) : (ll < px * 0.999 ? ll : px - (hi20 - px));
    const risk = d > 0 ? px - stp : stp - px, chance = d > 0 ? tg - px : px - tg;
    const ok = risk > 0 && chance / risk >= P.crv; if (!ok) crvSkip++; return ok; };
  const trendOK = d => !P.tf || sma == null || (d > 0 ? c[curI][4] > sma : c[curI][4] < sma);
  let curI = i0, grid = null;
  // Zyklus-Stufen: Maßstab sind die bisherigen großen Zyklen (Einbruch vom Allzeithoch ≥ 50 % und Anstieg vom Zyklustief zum nächsten Hoch).
  // Je Kerze nur Zyklen, die zu diesem Zeitpunkt schon abgeschlossen waren. Prognose: Trend fortgeschrieben, Durchschnitt oder letzter Zyklus.
  const cyc = strat === 'cyc' ? (() => {
    const dds = [], mul = []; let ath = 0, lowA = Infinity, bear = false, lastLow = null;
    for (let k = 0; k <= i1; k++) { const hi = c[k][2], lo = c[k][3];
      if (hi > ath) { if (bear) { dds.push([k, 1 - lowA / ath]); lastLow = lowA; } ath = hi; lowA = Infinity; bear = false; }
      lowA = Math.min(lowA, lo);
      if (!bear && lowA <= ath * 0.5) { bear = true; if (lastLow) mul.push([k, ath / lastLow]); } }
    const proj = (arr, i, mode, lg) => { const v = arr.filter(x => x[0] <= i).map(x => lg ? Math.log(x[1]) : x[1]); if (!v.length) return null;
      let r = mode === 'last' ? v[v.length - 1] : v.reduce((a, b) => a + b, 0) / v.length;
      if (mode === 'trend' && v.length >= 2) { const n = v.length, mx = (n - 1) / 2, my = r; let sxy = 0, sxx = 0; v.forEach((y, x) => { sxy += (x - mx) * (y - my); sxx += (x - mx) ** 2; }); r = my + sxy / sxx * (n - mx); }
      return lg ? Math.exp(r) : r; };
    return {D: i => Math.min(0.95, Math.max(0.3, proj(dds, i, P.cyM, false) ?? 0.75)), M: i => Math.max(1.5, proj(mul, i, P.cyM, true) ?? 5), dds, mul}; })() : null;
  let cy = null;
  // Pyramide: Musterausbruch nach oben → Retest der Ausbruchslinie → Einstieg; Stop unter der Linie;
  // Gewinne als Marge für Nachkäufe, Stop dann auf Einstand. Ausstieg bei Stop, Verkaufssignal oder Ausbruch nach unten.
  const pev = new Map(); let pend = null, stop = 0, adds = 0, lastAdd = 0;
  if (strat === 'pyra' && MCTX.ind && MCTX.ind.pat) MCTX.ind.pat.forEach(e => { if (!patOK(e)) return; const j = e[0] + MCTX.pre;
    if (j >= i0 && j <= i1) { if (!pev.has(j)) pev.set(j, []); pev.get(j).push({d: e[2], lvl: MCTX.lv(j, e[3]), tgt: e[4] == null ? null : MCTX.lv(j, e[4])}); } });
  // Doppel-Szenario: sobald ein Chartmuster erkennbar ist (Wendepunkte bestätigt), Long und Short gleichzeitig; beim Ausbruch die falsche Seite schließen
  const dsEv = new Map(), dsBrk = new Map(), dsDone = []; let ds = null; const dsStat = {};
  if (strat === 'dual' && MCTX.ind && MCTX.ind.pat) MCTX.ind.pat.forEach(e => { if (!patOK(e) || !e[2]) return; const j = e[0] + MCTX.pre, pts = e[5];
    if (j > i1) return; const kP = pts && pts.length ? Math.max(...pts.map(p => p[0])) + MCTX.pre + 5 : j;
    const ev = {code: e[1], d: e[2], j, kc: Math.min(kP, j), lvl: MCTX.lv(j, e[3]), tgt: e[4] == null ? null : MCTX.lv(j, e[4]),
      far: pts && pts.length ? MCTX.lv(j, e[2] > 0 ? Math.min(...pts.map(p => p[1])) : Math.max(...pts.map(p => p[1]))) : null,
      len: pts && pts.length ? j - (Math.min(...pts.map(p => p[0])) + MCTX.pre) : 20};
    if (!dsEv.has(ev.kc)) dsEv.set(ev.kc, []); dsEv.get(ev.kc).push(ev); dsDone.push(ev); });
  const sellIdx = new Set(/^(pyra|tpyra)$/.test(strat) ? sig.filter(x => x[1][0] === 'S').map(x => x[0])
    : strat === 'dpyra' ? sig.filter(x => x[1][0] === 'S' && +x[1].slice(1) >= nS).map(x => x[0]) : []);       // Tief-Pyramide: nur starke (letzte) Verkaufsstufe
  // Tief-Pyramide: Allzeithoch, Abwärts-Käufe, Rücksetzer im Aufwärtsteil
  let ath = 0; for (let k = 0; k < i0; k++) ath = Math.max(ath, c[k][2]);
  let dpDown = 0, dpLast = null, dpAth = null, dpPeak = 0, dpPull = null;
  // Absicherung (Short gegen gehaltene Bitcoin) und Phasen-Strategie
  let hedge = null, phPrev = null; const phSig = new Map(); sig.forEach(x => { if (!phSig.has(x[0])) phSig.set(x[0], []); phSig.get(x[0]).push(x[1]); });
  const smaHist = [];
  const hedgeOpen = (t, px, pctH) => { const u = unitsOf(1) * pctH / 100; if (u <= 0 || hedge) return; const f = u * px * fee; fees += f;
    hedge = {entry: px, units: u, t, f}; rows.push([t, 'Short (Absicherung)', px, u * px, null, `${Math.round(pctH)} % des Bestands`]); };
  const hedgeClose = (t, px, rebuy) => { if (!hedge) return; const pnl = (hedge.entry - px) * hedge.units, f = hedge.units * px * fee + hedge.f; fees += f - hedge.f;
    addGain(t, 'cap', pnl - f); cash += pnl - f;
    rows.push([t, 'Short geschlossen', px, pnl - f, (hedge.entry / px - 1) * 100, `Short ${fmtDate(hedge.t)} @ ${price(hedge.entry)} · Termingeschäft`]); hedge = null;
    if (rebuy && cash - netRes > MIN) openLot(t, px, cash - netRes, 1, 'Kauf (Gewinn → BTC)'); };
  let kStop = false;
  // Fixrisiko: Positionsgröße aus dem Abstand zum Stop, so dass ein Stop höchstens P.fr % des Vermögens kostet
  const frAmt = (px, st0, fallback) => { if (!(P.fr > 0) || !(st0 > 0) || st0 >= px) return fallback;
    const eqNow = cash + lots.reduce((a, lt) => a + lotValue(lt, px, t0g), 0), notional = eqNow * P.fr / 100 / ((px - st0) / px);
    return Math.min(cash - netRes, notional / Math.max(1, L)); };
  let t0g = c[i0][0];
  // ---- v56: Hilfen für Trendfolge Plus, Antizyklisch und lange Trendlinien
  const XS = new Set(['cashrf', 'hhhl', 'trendx', 'trendxs', 'anti', 'antis', 'antil', 'lline', 'lgap', 'lgapm', 'lgapb', 'lgapu']), xOn = XS.has(strat);
  // ---- v57: Liquiditätslücke – dünne Zonen im Volumenprofil (und offene Fair-Value-Gaps): läuft der Kurs hinein, Hebel-Trade in Laufrichtung
  const gpOn = strat.startsWith('lgap'); let gp = null, gpZ = [], gpZi = -99; const gpSt = {n: 0, tgt: 0, stop: 0, time: 0, liq: 0};
  const gpPev = new Map(); if (strat === 'lgapm' && MCTX.ind && MCTX.ind.pat) MCTX.ind.pat.forEach(e => { if (!e[2]) return; const j = e[0] + MCTX.pre; if (j >= i0 && j <= i1) gpPev.set(j, e[2]); });
  const gpZones = i => { const W = +P.gpW || 150, B = 40; if (i < W + 2) return [];
    let mn = Infinity, mx = -Infinity; for (let k = i - W; k < i; k++) { mn = Math.min(mn, c[k][3]); mx = Math.max(mx, c[k][2]); } if (!(mn > 0) || mx <= mn) return [];
    const lm = Math.log(mn), w = (Math.log(mx) - lm) / B, vol = new Array(B).fill(0);
    for (let k = i - W; k < i; k++) { const v = c[k][5] > 0 ? c[k][5] : 1, b0 = Math.max(0, Math.min(B - 1, Math.floor((Math.log(c[k][3]) - lm) / w))), b1 = Math.max(0, Math.min(B - 1, Math.floor((Math.log(c[k][2]) - lm) / w)));
      for (let b = b0; b <= b1; b++) vol[b] += v / (b1 - b0 + 1); }
    const med = vol.slice().sort((a, b) => a - b)[B >> 1], thr = (+P.gpT || 0.3) * med, Z_ = [], edge = b => Math.exp(lm + b * w);
    for (let b = 1; b < B - 1;) { if (vol[b] < thr) { let e = b; while (e + 1 < B - 1 && vol[e + 1] < thr) e++; if (e - b + 1 >= 2) Z_.push({lo: edge(b), hi: edge(e + 1), sLo: edge(b - 1), sHi: edge(e + 2)}); b = e + 1; } else b++; }
    if (+P.gpF) for (let k = Math.max(2, i - 50); k < i; k++) {   // offene Fair-Value-Gaps (3-Kerzen-Lücke, noch nicht gefüllt)
      if (c[k][3] > c[k - 2][2]) { const lo_ = c[k - 2][2], hi_ = c[k][3]; let open = true; for (let q = k + 1; q < i; q++) if (c[q][3] < hi_) { open = false; break; } if (open) Z_.push({lo: lo_, hi: hi_, sLo: lo_ * 0.99, sHi: hi_ * 1.01, fvg: 1}); }
      if (c[k][2] < c[k - 2][3]) { const hi_ = c[k - 2][3], lo_ = c[k][2]; let open = true; for (let q = k + 1; q < i; q++) if (c[q][2] > lo_) { open = false; break; } if (open) Z_.push({lo: lo_, hi: hi_, sLo: lo_ * 0.99, sHi: hi_ * 1.01, fvg: 1}); } }
    return Z_; };
  const slipFill = (d, st, op, hi, lo) => d > 0 ? (op < st ? op : Math.max(lo, st - 0.15 * (hi - lo))) : (op > st ? op : Math.min(hi, st + 0.15 * (hi - lo)));   // Stop: Schlupf je nach Kerzengröße
  const gpBtc = () => lots.filter(lt => lt.d > 0).reduce((a, lt) => a + lt.units, 0);
  const gpClose = (t, px, why) => { const pnl = gp.d * gp.units * (px - gp.entry), f = gp.units * px * fee; fees += f; cash += (gp.margin || 0) + pnl - f; addGain(t, 'cap', pnl - f);
    rows.push([t, `${gp.d > 0 ? 'Long' : 'Short'} zu (${why})`, px, pnl - f, null, '']); gpSt[why === 'Ziel' ? 'tgt' : why === 'Stop' ? 'stop' : 'time']++; gp = null;
    if (strat === 'lgapb' || strat === 'lgapu') { const eqN = cash + lots.reduce((a, lt) => a + lotValue(lt, px, t), 0), keep = strat === 'lgapu' ? 0.15 * eqN : 0;
      if (cash < 0) closeUnits(t, px, Math.min(gpBtc(), -cash / px * 1.002), 1, 'Verk. (Trade-Verlust ausgleichen)');
      else if (cash - keep > MIN) openLot(t, px, (cash - keep) / (1 + fee), 1, 'Kauf (Trade-Gewinn → BTC)'); } };
  const cpdX = 86400 / Math.max(60, (c[Math.min(c.length - 1, 1)][0] - c[0][0]) || 86400);
  const smaArr = N => { const o = new Array(c.length).fill(null); let sm = 0; for (let k = 0; k < c.length; k++) { sm += c[k][4]; if (k >= N) sm -= c[k - N][4]; if (k >= N - 1) o[k] = sm / N; } return o; };
  const rpArr = (() => { try { const o = MCTX.ind && MCTX.ind.ov && MCTX.ind.ov['Realized Price'], a = o && o['Realized Price']; if (!a) return null; const pre = MCTX.pre || 0, out = new Array(c.length).fill(null);
      for (let k = 0; k < a.length; k++) { const j = k + pre; if (j >= 0 && j < c.length && a[k] != null && isFinite(a[k])) out[j] = MCTX.lv ? MCTX.lv(j, a[k]) : a[k]; } return out; } catch (e) { return null; } })();
  const topArr = (() => { try { const o = MCTX.ind && MCTX.ind.ov && MCTX.ind.ov['Realized Price'], a = o && o['RP-Topzone Band unten']; if (!a || !+P.topB) return null; const pre = MCTX.pre || 0, out = new Array(c.length).fill(null);
      for (let k = 0; k < a.length; k++) { const j = k + pre; if (j >= 0 && j < c.length && a[k] != null && isFinite(a[k])) out[j] = a[k]; } return out; } catch (e) { return null; } })(); let topCut = false;
  const xN = Math.max(5, +P.trN || 100), xA = xOn ? smaArr(xN) : null, xW = xOn ? smaArr(Math.max(xN + 1, Math.round(210 * cpdX))) : null;   // Wochentrend ≈ 30-Wochen-Durchschnitt
  // spot-artige Positionen in Futures-Rechnung (ohne Finanzierung, ohne Liquidation, Hebel 1)
  const xOpen = (t, px, d, notional, lev, label, spot) => { const margin = notional / lev, f = notional * fee, amt = margin + f; if (amt > cash - netRes || margin < MIN) return false;
    fees += f; cash -= amt; lots.push({t, d, entry: px, units: notional / px, margin, cost: amt, lev, spot: !!spot, lv: lev > 1}); rows.push([t, label, px, amt, null, '']); return true; };
  // Ziel-Anteil setzen: e = gewünschter Nominalwert / Vermögen (+ long, − short). Gehandelt wird erst ab 10 % Abweichung.
  const setExp = (t, px, e, label) => { const eqN = cash + lots.reduce((a, lt) => a + lotValue(lt, px, t), 0); if (eqN <= 0) return;
    const cur = (unitsOf(1) - unitsOf(-1)) * px / eqN; if (Math.abs(e - cur) < 0.1 && !(e === 0 && cur !== 0)) return;
    // v61: Steuer-Variante – Gewinne erst nach 1 Jahr Haltedauer realisieren (steuerfrei); Verluste dürfen jederzeit raus
    const sellable = () => +P.txH ? lots.filter(lt => lt.d > 0 && (t - lt.t > 365 * 86400 || px <= lt.entry)).reduce((a, lt) => a + lt.units, 0) : unitsOf(1);
    if (e <= 0 && unitsOf(1) > 0) { const u = Math.min(unitsOf(1), sellable()); if (u > 0) closeUnits(t, px, u, 1, label + (u < unitsOf(1) - 1e-12 ? ' (nur Teile über 1 Jahr)' : ' (Long ab)')); if (unitsOf(1) > 0 && +P.txH) return; }
    if (e >= 0 && unitsOf(-1) > 0) closeUnits(t, px, unitsOf(-1), -1, label + ' (Short ab)');
    const d = e > 0 ? 1 : -1, have = unitsOf(d) * px / eqN, want = Math.abs(e);
    if (want > have + 0.05) { const add = (want - have) * eqN; if (fut) xOpen(t, px, d, add, 1, label, d > 0); else openLot(t, px, add / (1 + fee), 1, label); }
    else if (want < have - 0.05) { let u = (have - want) * eqN / px; if (d > 0) u = Math.min(u, sellable()); if (u > 0) closeUnits(t, px, u, d, label); } };
  // Halvings (für den Zyklus-Verstärker)
  const HALV_T = ['2012-11-28', '2016-07-09', '2020-05-11', '2024-04-20', '2028-04-15'].map(x => Date.parse(x) / 1000);
  const cycF = t => { const h = HALV_T.filter(x => x <= t).pop(); if (!h) return 1; const m = (t - h) / 2629800, weak = h >= HALV_T[3];
    const f = m < 18 ? 1.5 : m < 30 ? 0.5 : 1; return weak ? 1 + (f - 1) / 2 : f; };          // seit 2024 (ETFs) nur halb so stark
  // Große Wendepunkte (≈ 120 Tage links/rechts, erst danach bekannt) – für Antizyklisch und lange Trendlinien
  const MJ = Math.max(3, Math.round(120 * cpdX)), majL = [], majH = [];
  if (strat === 'lline' || strat.startsWith('anti')) for (let k = MJ; k + MJ < c.length; k++) { let lo_ = true, hi_ = true;
    for (let q = k - MJ; q <= k + MJ && (lo_ || hi_); q++) { if (q === k) continue; if (c[q][3] < c[k][3]) lo_ = false; if (c[q][2] > c[k][2]) hi_ = false; }
    if (lo_) majL.push([k, c[k][3], k + MJ]); if (hi_) majH.push([k, c[k][2], k + MJ]); }
  const lastMaj = (A, i) => { let r = null; for (const p of A) { if (p[2] <= i) r = p; else break; } return r; };
  const logLine = (A, i, rising) => { const P_ = A.filter(p => p[2] <= i); if (P_.length < 2) return null; const [k1, y1] = P_[P_.length - 2], [k2, y2] = P_[P_.length - 1];
    if (rising != null && (rising ? !(y2 > y1) : false)) return null; const a = Math.log(y1), b = (Math.log(y2) - a) / (k2 - k1); return x => Math.exp(a + b * (x - k1)); };
  let xLiq = 0, xRef = null, xLv = 0, llPos = null, hhPos = null; const hhH = [], hhL = []; const llEv = [], llLast = {};
  const closeSpot = (t, px, need, label) => { const keep = lots.filter(lt => lt.lv); lots = lots.filter(lt => !lt.lv); closeUnits(t, px, Math.min(need, unitsOf(1)), 1, label); lots = lots.concat(keep); };
  const closeLev = (t, px, label) => { const keep = lots.filter(lt => !lt.lv); lots = lots.filter(lt => lt.lv); closeUnits(t, px, unitsOf(1), 1, label); closeUnits(t, px, unitsOf(-1), -1, label); lots = lots.concat(keep); };
  // Trendlinien-Retest: Zustand und Eröffnen mit eigener Positionsgröße (Nominalwert), Marge = Nominalwert / 5 (Hebel höchstens 5-fach)
  const TLN = 5, tlOn = strat === 'tlr' || strat === 'tlrs', tlPH = [], tlPL = [], tlUsed = new Set(); let tlPend = null, tlPos = null;
  const tlOpen = (t, px, d, notional, label) => { const margin = notional / 5, f = notional * fee, amt = margin + f; if (amt > cash - netRes || margin < MIN) return false;
    fees += f; cash -= amt; lots.push({t, d, entry: px, units: notional / px, margin, cost: amt, lev: 5}); rows.push([t, label, px, amt, null, '']); return true; };
  const buyIdx = new Set(strat === 'tpyra' ? sig.filter(x => x[1][0] === 'B').map(x => x[0]) : []);
  const closeAll = (t, xp, label) => { closeUnits(t, xp, unitsOf(1), 1, label); closeUnits(t, xp, unitsOf(-1), -1, label); };
  // Long + Short: getrennte Budgets, der Rest ist Sicherheitsreserve
  const capL = P.budget * (strat === 'ls' ? P.lsL : 100) / 100, capS = P.budget * (strat === 'ls' ? P.lsS : P.lsL + P.lsS) / 100, tr0 = P.budget * P.lsT / 100;
  let bust = null, rfTot = 0, tPrev = c[i0] ? c[i0][0] : 0;
  for (let i = i0; i <= i1; i++) {
    const [t, op, hi, lo, px] = c[i], y = new Date(t * 1000).getUTCFullYear();
    // v60: Bargeld bringt den risikofreien Zins (kurzlaufende US-Staatsanleihen, Monatswert erst nach Veröffentlichung)
    if (t > tPrev && cash - netRes > 0) { const r = rfAt(tPrev) / 100 * (t - tPrev) / 31557600, add = (cash - netRes) * r; cash += add; rfTot += add; addGain(t, 'cap', add); } tPrev = t;
    curI = i; t0g = t; if (i > 0) ath = Math.max(ath, c[i - 1][2]);
    if (useT) { ssum += px; if (i - trN >= 0) ssum -= c[i - trN][4]; smaPrev = sma; sma = i >= trN - 1 ? ssum / trN : null; }
    if (strat === 'cross') { fsum += px; if (i - trF >= 0) fsum -= c[i - trF][4]; fma = i >= trF - 1 ? fsum / trF : null; }
    // Wiedereinstiegs-Regel: Abstand des Kurses zum letzten Verkauf in Stufen von P.re %
    let reGap = 0;
    if (reOn && lastSell) { reGap = Math.floor((px / lastSell - 1) * 100 / P.re);
      const eqNow = cash + lots.reduce((a, lt) => a + lotValue(lt, px, t), 0), posS = eqNow > 0 ? 1 - cash / eqNow : 1;
      if (reGap > reStep && posS < 0.9 && cash > MIN) { reStep = reGap; openLot(t, px, cash * (P.reAmt || 25) / 100, 1, `Wiedereinstieg (+${reGap * P.re} %)`); } }
    if (y !== curYear) { const tx = taxYear(curYear); if (tx) { cash -= tx; taxes += tx; rows.push([t, 'Steuer ' + curYear, null, tx, null, '']); } curYear = y; }
    if (fut) lots = lots.filter(lt => { if (lt.spot || lotValue(lt, lt.d > 0 ? lo : hi, t) > 0) return true; if (lt.lv) xLiq++;
      fundTot += fundOf(lt, t); if (lt.cost > 0) losses.push(1); rows.push([t, 'Liquidation', lt.d > 0 ? lo : hi, 0, -100, `${lt.d > 0 ? 'Kauf' : 'Short'} ${fmtDate(lt.t)} @ ${price(lt.entry)}`]); addGain(t, 'cap', -lt.cost); return false; });
    // Trendfilter: Kurs fällt unter den Durchschnitt → Longs schließen; steigt darüber → Shorts schließen
    if (P.tf && sma != null && smaPrev != null && strat !== 'trend' && strat !== 'tpyra') {
      if (px < sma && c[i - 1][4] >= smaPrev && unitsOf(1) > 0) closeUnits(t, px, unitsOf(1), 1, 'Verk. (Trendbruch)');
      if (px > sma && c[i - 1][4] <= smaPrev && unitsOf(-1) > 0) closeUnits(t, px, unitsOf(-1), -1, 'Eindecken (Trend)');
    }
    if (cnOn && i > 0) {
      const tr = Math.max(hi - lo, Math.abs(hi - c[i - 1][4]), Math.abs(lo - c[i - 1][4])); atrC = atrC == null ? tr : atrC + (tr - atrC) / 14;
      let h10 = -Infinity; for (let k = Math.max(0, i - 10); k < i; k++) h10 = Math.max(h10, c[k][2]);
      const ref = cnEp ? cnEp.ref : h10, aR = cnEp ? cnEp.atr : atrC;
      if (aR && isFinite(ref)) for (let k = 0; k < 5; k++) { if (cnFill[k]) continue; const Lk = ref - (k + 1) * (+P.cnK || 3) * aR; if (!(Lk > 0) || lo > Lk) continue;
        const fp = Math.min(op, Lk), amt = Math.min(netRes, cnBase * cnW[k] / cnWs); cnFill[k] = true; if (amt < MIN) continue;
        const f = amt * fee; fees += f; cash -= amt; netRes -= amt; netLots.push({t, entry: fp, units: (amt - f) / fp, cost: amt}); cnN++;
        if (!cnEp) cnEp = {ref, atr: aR, low: fp}; cnEp.low = Math.min(cnEp.low, fp);
        rows.push([t, `Crash-Netz Stufe ${k + 1}`, fp, amt, null, `${Math.round((1 - fp / ref) * 100)} % unter dem Hoch`]); }
      if (netLots.length && cnEp) {
        if (P.cnX === 'h') { if (cnSell.has(i)) netExit(t, px, 'Crash-Netz Verk. (Signal)'); }
        else if (px >= cnEp.low + (+P.cnR || 50) / 100 * (cnEp.ref - cnEp.low)) netExit(t, px, 'Crash-Netz Verk. (Rückprall)'); }
    }
    if (xOn) {
      if (strat === 'trendx' || strat === 'trendxs') {
        // ---- Trendfolge Plus: Durchschnitt + Steigung + Wochentrend, stufenweise, Größe nach Schwankung, optional Zyklus-Verstärker und Short
        const A = xA[i], A20 = i >= 20 ? xA[i - 20] : null, W = xW[i]; if (A != null && A20 != null) {
          const up = [px > A, A > A20, !(+P.wF) || (W != null && px > W)], dn = [px < A, A < A20, W != null && px < W];
          let e = +P.stg === 3 ? up.filter(Boolean).length / 3 : up.every(Boolean) ? 1 : 0;
          if (strat === 'trendxs' && dn.every(Boolean)) e = +P.stg === 3 ? -dn.filter(Boolean).length / 3 : -1;
          if (+P.vtT > 0 && i > 31) { let m = 0, q = 0; for (let k = i - 29; k <= i; k++) { const r = Math.log(c[k][4] / c[k - 1][4]); m += r; q += r * r; }
            const vol = Math.sqrt(Math.max(0, q / 30 - (m / 30) ** 2) * 365 * cpdX) * 100; e *= Math.min(1, +P.vtT / Math.max(1, vol)); }
          if (+P.cyA && e > 0) e = Math.min(1, e * cycF(t));
          // v61: Realized-Price-Baustein – unter dem Einstandspreis aller Bitcoin mindestens halb investiert, unter −30 % voll (Tranchen über die Stufen)
          if (+P.rpB && rpArr) { const rp = rpArr[i]; if (rp > 0) { if (px < 0.7 * rp) e = Math.max(e, 1); else if (px < rp) e = Math.max(e, 0.5); } }
          // v67: obere Realized-Price-Zone – ein Drittel verkaufen, bis der Kurs wieder unter den Durchschnitt fällt
          if (topArr) { if (topArr[i] > 0 && px >= topArr[i]) topCut = true; if (px < A) topCut = false; if (topCut) e = Math.min(e, 2 / 3); }
          if (strat === 'trendx') e = Math.max(0, e);
          setExp(t, px, Math.round(e * 20) / 20, e > 0 ? 'Trend Long' : e < 0 ? 'Trend Short' : 'Trend raus'); }
      } else if (strat === 'cashrf') {
        // Messlatte: nur Bargeld mit Zins, nie investiert
      } else if (strat === 'hhhl') {
        // ---- Higher Lows: Kauf, sobald ein höheres Tief bestätigt ist (optional auch höheres Hoch); Stop knapp unter dem letzten höheren Tief, mit jedem neuen nachgezogen
        const N_ = +P.hhN || 5, kq = i - N_, buf = (+P.hhB || 1) / 100;
        if (kq >= N_) { let isH = true, isL = true; for (let q = kq - N_; q <= i; q++) { if (q === kq) continue; if (c[q][2] > c[kq][2]) isH = false; if (c[q][3] < c[kq][3]) isL = false; }
          if (isH) { hhH.push(c[kq][2]); if (hhH.length > 3) hhH.shift(); }
          if (isL) { hhL.push(c[kq][3]); if (hhL.length > 3) hhL.shift();
            const hl = hhL.length >= 2 && hhL[hhL.length - 1] > hhL[hhL.length - 2], hh = hhH.length >= 2 && hhH[hhH.length - 1] > hhH[hhH.length - 2];
            if (hl && hhPos) hhPos.stop = Math.max(hhPos.stop, hhL[hhL.length - 1] * (1 - buf));
            if (hl && (!+P.hhH || hh) && !hhPos && cash - netRes > MIN && openLot(t, px, cash - netRes, 1, `Kauf (höheres Tief ${price(hhL[hhL.length - 1])})`)) hhPos = {stop: hhL[hhL.length - 1] * (1 - buf)}; } }
        if (hhPos && lo <= hhPos.stop) { closeUnits(t, slipFill(1, hhPos.stop, op, hi, lo), unitsOf(1), 1, 'Verk. (unter letztem höheren Tief)'); hhPos = null; }
      } else if (gpOn) {
        // Start: Bitcoin halten (Varianten b/u)
        if (i === i0 && (strat === 'lgapb' || strat === 'lgapu')) openLot(t, px, (cash - netRes) * (strat === 'lgapu' ? 0.85 : 1) / (1 + fee), 1, 'Kauf (Bitcoin halten)');
        if (gp) { const d = gp.d, btcV = gpBtc();
          // Liquidation: Verlust frisst die Sicherheit (Dollar-Marge bzw. Bitcoin-Bestand)
          const ex = d > 0 ? lo : hi, loss = -d * gp.units * (ex - gp.entry), col = gp.col === 'usd' ? gp.margin : btcV * ex;
          // Der Stop liegt meist vor dem Liquidationspreis und greift dann zuerst (auch mit Schlupf)
          const stopHit = d > 0 ? lo <= gp.stop : hi >= gp.stop, sf = stopHit ? slipFill(d, gp.stop, op, hi, lo) : null;
          if (stopHit && -d * gp.units * (sf - gp.entry) < col * 0.95) gpClose(t, sf, 'Stop');
          else if (loss >= col * 0.95) { gpSt.liq++; rows.push([t, 'Liquidation', ex, -col, null, '']);
            if (gp.col === 'usd') { cash += 0; } else { closeUnits(t, ex, btcV, 1, 'Liquidation (Bitcoin als Sicherheit weg)'); cash = Math.min(cash, 0) + 0; }
            gp = null; }
          else if (d > 0 ? hi >= gp.tgt : lo <= gp.tgt) gpClose(t, gp.tgt, 'Ziel');
          else if (d > 0 ? lo <= gp.stop : hi >= gp.stop) gpClose(t, slipFill(d, gp.stop, op, hi, lo), 'Stop');
          else if (i - gp.k >= (+P.gpH || 30)) gpClose(t, px, 'Zeit'); }
        if (!gp && i > 0) { if (i - gpZi >= 5) { gpZ = gpZones(i); gpZi = i; }
          const pc = c[i - 1][4];
          for (const z of gpZ) { let d = 0;
            if (pc < z.lo && px > z.lo && px < z.hi) d = 1; else if (pc > z.hi && px < z.hi && px > z.lo) d = -1;
            if (!d) continue;
            if (strat === 'lgapm' && ![i, i - 1, i - 2].some(j => gpPev.get(j) === d)) continue;
            if (strat === 'lgapb' && d > 0 && !(+P.gpL)) continue;
            const stop = d > 0 ? z.sLo * 0.998 : z.sHi * 1.002, tgt = d > 0 ? z.hi : z.lo, R = Math.abs(px - stop) + 0.1 * (hi - lo);
            if (!(R > 0) || d * (tgt - px) < 1.5 * Math.abs(px - stop)) continue;                       // mindestens 1,5 : 1
            const eqN = cash + lots.reduce((a, lt) => a + lotValue(lt, px, t), 0); if (eqN <= 0) break;
            let notional = eqN * (+P.gpR || 2) / 100 / (R / px), col = 'usd', margin = 0;
            // Hebel so begrenzt, dass der Stop (mit Schlupf) sicher vor der Liquidation greift: Verlust am Stop ≤ 70 % der Sicherheit
            const sd = (R / px), sPx = stop, V = gpBtc() * px;
            if (strat === 'lgap' || strat === 'lgapm') { const lev = Math.max(1, Math.min(10, 0.7 / sd)); notional = Math.min(notional, lev * (cash - netRes)); margin = notional / lev; }
            else if (d < 0) { notional = Math.min(notional, 2 * V, 0.7 * V * (sPx / px) / Math.max(1e-9, sd)); col = 'btc'; }   // Short gegen Bitcoin
            else if (strat === 'lgapb') { notional = Math.min(notional, 0.5 * V, 0.7 * V * (sPx / px) / Math.max(1e-9, sd)); col = 'btc'; }   // Long gegen Bitcoin: klein
            else { const pot = Math.max(0, cash - netRes); notional = Math.min(notional, 5 * pot, 0.7 * pot / Math.max(1e-9, sd)); margin = pot; }   // Long gegen Dollar-Topf
            if (notional * fee + margin > cash - netRes + (col === 'btc' ? Infinity : 0) || notional < MIN) continue;
            const f = notional * fee; fees += f; cash -= f + margin;
            gp = {d, entry: px, units: notional / px, stop, tgt, k: i, margin, col}; gpSt.n++;
            rows.push([t, `${d > 0 ? 'Long' : 'Short'} in dünne Zone${z.fvg ? ' (Gap)' : ''} · Ziel ${price(tgt)} · Stop ${price(stop)} · Hebel ${(notional / eqN).toFixed(1).replace('.', ',')}×${col === 'btc' ? ' (Sicherheit: BTC)' : ''}`, px, -f, null, '']); break; }
        }
      } else if (strat === 'lline') {
        // ---- Lange Trendlinien (Log-Skala, durch die letzten zwei großen Tiefs bzw. Hochs): Kauf an der Unterstützung, Verkauf am Widerstand
        const Ls = logLine(majL, i, true), Lr = logLine(majH, i, null), sl = (+P.llS || 5) / 100;
        // Berührung nur von der richtigen Seite (Vorkerze schloss oberhalb der Unterstützung bzw. unterhalb des Widerstands)
        if (Ls && i > 0 && c[i - 1][4] > Ls(i - 1) * 1.02 && lo <= Ls(i) * 1.02 && i - (llLast.U ?? -1e9) > 20) { llLast.U = i; llEv.push([i, 'U', Ls(i)]); }
        if (Lr && i > 0 && c[i - 1][4] < Lr(i - 1) * 0.98 && hi >= Lr(i) * 0.98 && i - (llLast.W ?? -1e9) > 20) { llLast.W = i; llEv.push([i, 'W', Lr(i)]); }
        if (llPos) { if (lo <= llPos.stop) { closeUnits(t, Math.min(op, llPos.stop), unitsOf(1), 1, 'Stop (Linie gebrochen)'); llPos = null; }
          else { llPos.pk = Math.max(llPos.pk, px);
            if (Lr && hi >= Lr(i) * 0.98) { closeUnits(t, px, unitsOf(1), 1, 'Verk. (lange Widerstandslinie)'); llPos = null; }
            else if (+P.llT > 0 && px < llPos.pk * (1 - P.llT / 100)) { closeUnits(t, px, unitsOf(1), 1, `Verk. (${P.llT} % unter Hoch)`); llPos = null; } } }
        else if (Ls && i > 0) { const v = Ls(i); if (c[i - 1][4] > Ls(i - 1) * 1.02 && lo <= v * 1.02 && px > v * (1 - sl) && cash - netRes > MIN && openLot(t, px, cash - netRes, 1, 'Kauf (lange Unterstützungslinie)')) llPos = {stop: v * (1 - sl), pk: px}; }
      } else {
        // ---- Antizyklisch: ab dem letzten großen Tief Long stufenweise abbauen, ganz oben Short (5×); nach großem Hoch spiegelbildlich
        const L_ = lastMaj(majL, i), H_ = lastMaj(majH, i); if (L_ || H_) {
          const fromLow = L_ && (!H_ || L_[0] > H_[0]), ref = fromLow ? L_ : H_, st = Math.log(1 + (+P.anSt || 1)), tr = +P.anTr || 0.25, sh = +P.anSh || 4;
          if (!xRef || xRef[0] !== ref[0]) { xRef = ref; xLiq = 0; }
          let eL, lvN = 0, lvD = 0;
          if (fromLow) { const g = px / ref[1], k = Math.max(0, Math.floor(Math.log(g) / st)); eL = Math.max(0, 1 - k * tr);
            if (strat !== 'anti' && g >= sh) { lvN = 1 + Math.floor(Math.log(g / sh) / st); lvD = -1; } }
          else { const g = ref[1] / px, k = Math.max(0, Math.floor(Math.log(g) / st)); eL = Math.min(1, k * tr);
            if (strat !== 'anti' && g >= sh) { lvN = 1 + Math.floor(Math.log(g / sh) / st); lvD = 1; } }
          // Grundposition (ohne Hebel, wie Spot)
          const eqN = cash + lots.reduce((a, lt) => a + lotValue(lt, px, t), 0), spotU = lots.filter(lt => !lt.lv && lt.d > 0).reduce((a, lt) => a + lt.units, 0), have = spotU * px / Math.max(1e-9, eqN);
          if (eL > have + 0.1 || (eL > 0 && have === 0 && eL > 0.05)) { const add = (eL - have) * eqN; if (fut) xOpen(t, px, 1, add, 1, `Long-Anteil ${Math.round(eL * 100)} %`, true); else openLot(t, px, add / (1 + fee), 1, `Long-Anteil ${Math.round(eL * 100)} %`); }
          else if (eL < have - 0.1) { closeSpot(t, px, (have - eL) * eqN / px, `Long-Anteil ${Math.round(eL * 100)} %`); }
          // Gehebelte Tranchen (5×): je Stufe eine Position mit gleicher Größe; nach Liquidation neu (antil: höchstens 3 je großem Wendepunkt)
          if (fut) { const open_ = lots.filter(lt => lt.lv), want = lvN;
            if (open_.length && (lvN === 0 || open_[0].d !== lvD)) { closeLev(t, px, 'Hebel-Tranchen zu'); }
            else if (want > open_.length && (strat === 'antis' || xLiq < 3)) { const m = (+P.anM || 10) / 100 * Math.max(eqN, 0);
              for (let q = open_.length; q < want; q++) xOpen(t, px, lvD, m * 5, 5, `${lvD < 0 ? 'Short' : 'Long'}-Tranche ${q + 1} (5×)`, false); } }
        }
      }
    }
    else if (strat === 'rebal' || strat === 'volt') {
      // Auf einen Ziel-Anteil Bitcoin bringen (Rest Bargeld); gehandelt wird nur bei merklicher Abweichung
      const u = unitsOf(1), val = u * px, tot = val + cash - netRes, share = tot > 0 ? val / tot : 0;
      let w = null;
      if (strat === 'rebal') { const W = Math.min(0.95, Math.max(0.05, (+P.rbW || 50) / 100)); if (i === i0 || Math.abs(share - W) * 100 > (+P.rbB || 10)) w = W; }
      else {
        // Schwankungs-Steuerung: Anteil = Ziel-Schwankung / gemessene Schwankung (höchstens 100 %); mit Trendfilter 0 unter dem Durchschnitt
        const N = Math.max(5, +P.vtN || 30), cpy = 31557600 / Math.max(60, (c[Math.min(i1, i0 + 1)][0] - c[i0][0]) || 86400);
        if (i - N >= 1) { let m = 0, q = 0; for (let k = i - N + 1; k <= i; k++) { const r = Math.log(c[k][4] / c[k - 1][4]); m += r; q += r * r; }
          const vol = Math.sqrt(Math.max(0, q / N - (m / N) ** 2) * cpy) * 100, ex = Math.min(1, (+P.vtT || 60) / Math.max(1, vol)) * (trendOK(1) ? 1 : 0);
          if (i === i0 || Math.abs(share - ex) > 0.1) w = ex; } }
      if (w != null && tot > MIN) { const d = tot * w - val;
        if (d > Math.max(MIN, tot * 0.01)) openLot(t, px, d, 1, strat === 'rebal' ? 'Kauf (Rebalancing)' : `Kauf (Anteil ${Math.round(w * 100)} %)`);
        else if (-d > Math.max(MIN, tot * 0.01)) closeUnits(t, px, (-d) / px, 1, strat === 'rebal' ? 'Verk. (Rebalancing)' : `Verk. (Anteil ${Math.round(w * 100)} %)`); }
    }
    else if (strat === 'cyc') {
      // Je tiefer unter dem Allzeithoch (gemessen am erwarteten Zyklus-Einbruch), desto größer die Kaufstufe; beim Anstieg vom Zyklustief
      // wird gestaffelt verkauft: erst wenig, nahe dem erwarteten Zyklushoch mehr.
      if (!cy) { let ath = 0, lowA = Infinity; for (let k = 0; k < i; k++) { if (c[k][2] > ath) { ath = c[k][2]; lowA = Infinity; } lowA = Math.min(lowA, c[k][3]); }
        cy = {ath, bear: false, athNew: false, low: Infinity, bF: [], sF: [], bBase: null, sBase: null};
        const D0 = cyc.D(i);
        if (ath > 0 && 1 - lowA / ath >= 0.5 * D0) { cy.bear = true; cy.low = lowA; }
        const w0 = Math.max(0, Math.min(100, +P.cyS || 0)) / 100; if (w0 > 0) openLot(t, px, (cash - netRes) * w0, 1, `Zyklus-Start (${Math.round(w0 * 100)} % in BTC)`); }
      const D = cyc.D(i), M = cyc.M(i), G = Math.max(1, +P.cyG || 2), FB = [0.25, 0.5, 0.75, 1], FS = [0.5, 0.75, 1, 1.25], WS = [0.1, 0.2, 0.3, 0.4];
      if (hi > cy.ath) { cy.ath = hi; cy.bF = []; cy.bBase = null; cy.athNew = true; }
      const dd = 1 - px / cy.ath, f = dd / D;
      if ((!cy.bear || cy.athNew) && f >= 0.5) { cy.bear = true; cy.athNew = false; cy.low = lo; cy.sF = []; cy.sBase = null; }
      if (cy.bear && lo < cy.low) { cy.low = lo; cy.sF = []; cy.sBase = null; }
      // Kaufen: Stufen bei 25/50/75/100 % des erwarteten Einbruchs, Beträge wachsen je Stufe um den Faktor G
      const wsum = FB.reduce((a, _, k) => a + G ** k, 0);
      FB.forEach((lv, k) => { if (f >= lv && !cy.bF[k]) { cy.bF[k] = true; if (cy.bBase == null) cy.bBase = cash - netRes;
        openLot(t, px, cy.bBase * G ** k / wsum, 1, `Zyklus-Kauf ${k + 1} (${Math.round(dd * 100)} % unter Hoch, Ziel-Tief −${Math.round(D * 100)} %)`); } });
      // Verkaufen: Fortschritt vom Zyklustief zum erwarteten Hoch (Tief × M, logarithmisch); 10/20/30/40 % des Bestands
      if (cy.bear && isFinite(cy.low)) { const g = Math.log(px / cy.low) / Math.log(M);
        FS.forEach((lv, k) => { if (g >= lv && !cy.sF[k]) { cy.sF[k] = true; if (cy.sBase == null) cy.sBase = unitsOf(1);
          const u = Math.min(unitsOf(1), cy.sBase * WS[k]); if (u * px > MIN) closeUnits(t, px, u, 1, `Zyklus-Verk. ${k + 1} (${Math.round(g * 100)} % des Wegs zum Ziel-Hoch ×${M.toFixed(1).replace('.', ',')})`); } }); }
    }
    else if (strat === 'dual') {
      // Trefferquote je Mustertyp nur aus Mustern, deren Ergebnis (20 Kerzen nach dem Ausbruch) zu diesem Zeitpunkt schon feststand
      dsDone.forEach(ev => { if (ev.j + 20 === i && ev.j >= 0) { const S = (dsStat[ev.code] = dsStat[ev.code] || {n: 0, ok: 0}); S.n++; if ((c[i][4] / c[ev.j][4] - 1) * ev.d > 0) S.ok++; } });
      const goodCode = code => { if (P.dsF !== 'good') return true; const S = dsStat[code]; return S && S.n >= 5 && S.ok / S.n >= 0.55; };
      const stakeOf = () => (cash - netRes) * Math.min(100, Math.max(5, +P.dsS || 50)) / 100;
      const closeSide = (dd, label) => { const u = unitsOf(dd); if (u > 0) closeUnits(t, px, u, dd, label); };
      // 1) neues Muster erkennbar → beide Seiten eröffnen (halber Einsatz je Seite)
      if (!ds) for (const ev of (dsEv.get(i) || [])) { if (!goodCode(ev.code) || ev.kc >= ev.j) continue;
        const st0 = stakeOf(); if (st0 < 2 * MIN) break;
        openLot(t, px, st0 / 2, 1, `Doppel: Long (${(D.patnames || {})[ev.code] || ev.code})`); openLot(t, px, st0 / 2, -1, `Doppel: Short (${(D.patnames || {})[ev.code] || ev.code})`);
        ds = Object.assign({}, ev, {stage: 'both', i0: i, rt: false}); break; }
      // Muster ohne Vorab-Erkennung: direkt beim Ausbruch einsteigen (nur eine Seite)
      if (!ds) for (const ev of dsDone) { if (ev.j !== i || ev.kc < ev.j || !goodCode(ev.code)) continue;
        const st0 = stakeOf(); if (st0 < MIN) break; openLot(t, px, st0 / 2, ev.d, `Ausbruch ${ev.d > 0 ? 'Long' : 'Short'} (${(D.patnames || {})[ev.code] || ev.code})`);
        ds = Object.assign({}, ev, {stage: 'one', i0: i, rt: false}); break; }
      if (ds) {
        if (ds.stage === 'both') {
          if (i === ds.j) { closeSide(-ds.d, 'Falsches Szenario geschlossen'); ds.stage = 'one'; }
          else if (i - ds.i0 > 60) { closeSide(1, 'Doppel: kein Ausbruch'); closeSide(-1, 'Doppel: kein Ausbruch'); ds = null; }
        } else if (ds.stage === 'one') {
          const d = ds.d, u = unitsOf(d);
          // Retest: Kurs kommt an die Ausbruchslinie zurück und hält – Position einmal hochskalieren
          if (+P.dsRt && !ds.rt && i > ds.j && i - ds.j <= 20 && (d > 0 ? lo <= ds.lvl * 1.01 && px > ds.lvl : hi >= ds.lvl * 0.99 && px < ds.lvl)) {
            ds.rt = true; openLot(t, px, Math.min(cash - netRes, u * px), d, 'Retest: hochskaliert'); }
          const hitT = ds.tgt != null && (d > 0 ? hi >= ds.tgt : lo <= ds.tgt), stopX = ds.far != null && (d > 0 ? px < ds.far : px > ds.far);
          const late = i - ds.j > Math.max(20, 3 * (ds.len || 20));
          if (hitT || stopX || late || unitsOf(d) <= 0) { closeSide(d, hitT ? 'Kursziel erreicht' : stopX ? 'Gegenausbruch (Stop)' : 'Zeit abgelaufen'); ds = null; }
        }
      }
    }
    else if (strat === 'grid') {
      // Grid-Trading: Stufen im festen Prozent-Abstand um einen Mittelkurs; je Stufe abwärts eine Scheibe kaufen, je Stufe aufwärts eine verkaufen
      const N = Math.max(2, Math.round(+P.gN || 10)), Lg = Math.log(1 + Math.max(0.5, +P.gStep || 3) / 100);
      if (P.tf && sma != null && px < sma) { if (unitsOf(1) > 0) closeUnits(t, px, unitsOf(1), 1, 'Verk. (Grid-Pause, Trend)'); grid = null; }
      else if (!P.tf || sma != null) {
        const lvl = j => grid.mid * Math.exp(j * Lg);
        if (grid && P.gRe !== 'no' && (px < lvl(-N - 1) || px > lvl(N + 1))) grid = null;
        if (!grid) { const u = unitsOf(1), tot = u * px + cash - netRes; if (tot > MIN) {
            grid = {mid: px, k: 0, q: tot / 2 / N / px}; const d = tot / 2 - u * px;
            if (d > Math.max(MIN, tot * 0.01)) openLot(t, px, d, 1, 'Grid-Start (Kauf)'); else if (-d > Math.max(MIN, tot * 0.01)) closeUnits(t, px, -d / px, 1, 'Grid-Start (Verk.)'); } }
        else { let k = grid.k;
          // Kauf erst eine Stufe unter der letzten, Verkauf erst eine Stufe darüber – so bringt jedes Hin und Her einen Stufen-Abstand Gewinn
          while (k > -N && px <= lvl(k - 1)) k--;
          if (k < grid.k) openLot(t, px, (grid.k - k) * grid.q * px, 1, `Grid-Kauf (Stufe ${k})`);
          else { while (k < N && px >= lvl(k + 1)) k++;
            if (k > grid.k) { const u = Math.min(unitsOf(1), (k - grid.k) * grid.q); if (u * px > MIN) closeUnits(t, px, u, 1, `Grid-Verk. (Stufe ${k > 0 ? '+' : ''}${k})`); } }
          grid.k = k; } }
    }
    else if (strat === 'sbtx') {
      // Score kaufen, Trend verkaufen: Käufe nur bei Score-Kaufsignalen (Tranchen), verkauft wird alles erst, wenn der Kurs
      // unter den Durchschnitt fällt (Kreuzung nach unten, mit Puffer). Position, die unter dem Durchschnitt gekauft wurde, bleibt bis zur nächsten Abwärts-Kreuzung.
      const bf = Math.max(0, +P.trB || 0) / 100;
      (phSig.get(i) || []).forEach(code => { if (code[0] === 'B') openLot(t, px, P.budget * TR.bSize / 100, 1, `Kauf ${code.slice(1)}/${nB} (Score)`); });
      if (sma != null && smaPrev != null && i > 0 && px < sma * (1 - bf) && c[i - 1][4] >= smaPrev * (1 - bf) && unitsOf(1) > 0) closeUnits(t, px, unitsOf(1), 1, 'Verk. (Trendbruch)');
    }
    else if (strat === 'dcaw') {
      // Score-gewichteter Sparplan: jede Woche ein Betrag, der mit dem Score wächst (Kaufzone = mehr, Verkaufszone = weniger bis nichts)
      if (t >= nextDca && cash >= 1) { const z = Z[i], w = z == null ? 1 : Math.max(0, Math.min(+P.dwMax || 3, 1 + (z - 50) / Math.max(1, +P.dwK || 15)));
        if (w > 0.02) openLot(t, px, Math.min(cash, dcaAmt * w), 1, `Sparplan ×${w.toFixed(1).replace('.', ',')} (Score ${z == null ? '–' : Math.round(100 - z)})`); nextDca += 604800; }
    }
    else if (strat === 'dca') { if (t >= nextDca && cash >= 1) { openLot(t, px, Math.min(cash, dcaAmt), 1, 'Sparplan'); nextDca += 604800; } }
    else if (strat === 'trend' || strat === 'trendb') {
      // Trendfolge; mit Puffer (trendb): kaufen erst P.trB % über, verkaufen erst P.trB % unter dem Durchschnitt
      const bf = strat === 'trendb' ? (+P.trB || 2) / 100 : Math.max(0, +P.trB || 0) / 100;      // Trendfolge mit einstellbarem Puffer (0 = ohne)
      if (sma != null) { const inv = lots.length > 0;
        if (!inv && px > sma * (1 + bf)) openLot(t, px, cash, 1, 'Kauf (Trend)');
        else if (inv && px < sma * (1 - bf)) closeUnits(t, px, unitsOf(1), 1, 'Verk. (Trend)'); }
    }
    else if (strat === 'trendf') {
      // Trendfolge mit Bestätigung: Kauf über dem Durchschnitt nur, wenn der Filter-Indikator in den letzten 5 Kerzen in der Kaufzone war;
      // mit fMode 'both' zusätzlich Verkauf, wenn der Filter in der Verkaufszone ist
      const bf = Math.max(0, +P.trB || 0) / 100, fa = P.fInd && MCTX && MCTX.ind && MCTX.ind.s ? MCTX.ind.s[P.fInd] : null, pre = MCTX ? MCTX.pre || 0 : 0, th = +P.fTh || 60;
      const fv = k => fa ? fa[k - pre] : null;
      let okB = !fa, okS = false; if (fa) for (let k = Math.max(0, i - 4); k <= i; k++) { const v = fv(k); if (v != null && v >= th) okB = true; }
      if (fa && P.fMode === 'both') { const v = fv(i); okS = v != null && v <= 100 - th; }
      if (sma != null) { const inv = lots.length > 0;
        if (!inv && px > sma * (1 + bf) && okB) openLot(t, px, cash, 1, `Kauf (Trend + ${P.fInd || 'ohne Filter'})`);
        else if (inv && (px < sma * (1 - bf) || okS)) closeUnits(t, px, unitsOf(1), 1, okS && px >= sma * (1 - bf) ? `Verk. (Filter ${P.fInd})` : 'Verk. (Trend)'); }
    }
    else if (strat === 'cross') {
      if (sma != null && fma != null) { const inv = lots.length > 0;
        if (!inv && fma > sma) openLot(t, px, cash, 1, 'Kauf (Kreuzung)');
        else if (inv && fma < sma) closeUnits(t, px, unitsOf(1), 1, 'Verk. (Kreuzung)'); }
    }
    else if (strat === 'trends') {
      // Trend + Score ohne Hebel: über dem Durchschnitt Grundposition, Kaufsignale = nachkaufen, Verkaufssignale = nur Teilverkauf;
      // unter dem Durchschnitt alles verkaufen
      if (sma != null) {
        if (px < sma) { if (unitsOf(1) > 0) closeUnits(t, px, unitsOf(1), 1, 'Verk. (Trendbruch)'); }
        else { if (smaPrev != null && c[i - 1][4] <= smaPrev && cash > MIN) openLot(t, px, cash * (P.tsInit || 50) / 100, 1, 'Kauf (Trend)');
          while (si < sig.length && sig[si][0] < i) si++;
          while (si < sig.length && sig[si][0] === i) { const code = sig[si][1]; si++;
            if (code[0] === 'B') openLot(t, px, cash * (P.tsAdd || 25) / 100 * (1 + 0.5 * Math.max(0, reGap)), 1, 'Nachkauf (Signal)');
            else { const u = unitsOf(1); if (u > 0) closeUnits(t, px, u * (P.tsPart || 25) / 100, 1, 'Teilverkauf (Signal)'); } } }
      }
    }
    else if (strat === 'dpyra') {
      // 1) Abwärts: erster Kauf, wenn der Kurs P.dEnt % unter dem Allzeithoch liegt; jeder weitere Rückgang um P.dStep % unter den
      //    letzten Kauf kauft P.dGrow-mal so viel nach (ohne Hebel, aus der Reserve)
      // 2) Aufwärts: liegt die Position im Plus und kommt nach einem neuen Hoch ein Rücksetzer von P.dRb %, der wieder dreht,
      //    wird Buchgewinn als Marge herausgezogen und nachgekauft – Hebel höchstens 1 + 0,5 je 20 % Gewinn (max. P.dLev);
      //    Stop auf den Einstand der Gesamtposition, sicher über dem Liquidationspreis
      // 3) Ausstieg: Stop, altes Allzeithoch erreicht oder starkes Verkaufssignal
      const val = lots.reduce((a, lt) => a + lotValue(lt, px, t), 0), mar = lots.reduce((a, lt) => a + lt.margin, 0), cost = lots.reduce((a, lt) => a + lt.cost, 0);
      if (lots.length && stop > 0 && lo <= stop) { closeAll(t, Math.min(op, stop), 'Stop'); dpDown = 0; dpLast = null; stop = 0; }
      else if (lots.length && dpAth && px >= dpAth) { closeAll(t, px, 'Verk. (altes Hoch)'); dpDown = 0; dpLast = null; stop = 0; }
      else if (lots.length && sellIdx.has(i) && val > cost) { closeAll(t, px, 'Verk. (starkes Signal)'); dpDown = 0; dpLast = null; stop = 0; }
      else {
        const below = px <= ath * (1 - (+P.dEnt || 50) / 100);
        if (below && stop === 0 && (dpLast == null || px <= dpLast * (1 - (+P.dStep || 20) / 100)) && cash - netRes > MIN) {
          const amt = P.budget * (+P.dT || 10) / 100 * Math.pow(+P.dGrow || 1.5, dpDown);
          if (openLot(t, px, amt, 1, `Tief-Kauf ${dpDown + 1} (−${Math.round((1 - px / ath) * 100)} % vom Hoch)`)) { if (!dpLast) dpAth = ath; dpLast = px; dpDown++; dpPeak = px; dpPull = null; } }
        if (lots.length && val > cost * 1.05) {
          if (px > dpPeak) { dpPeak = px; dpPull = null; }
          else if (px <= dpPeak * (1 - (+P.dRb || 8) / 100)) dpPull = dpPull == null ? px : Math.min(dpPull, px);
          if (dpPull != null && px > dpPull * (1 + (+P.dRb || 8) / 300) && px > c[i - 1][4] && adds < (P.pMax || 3)) {
            const profPct = (val / Math.max(1, cost) - 1) * 100, maxLev = Math.min(+P.dLev || 3, 1 + 0.5 * Math.floor(profPct / 20));
            const notional = lots.reduce((a, lt) => a + lt.units * px, 0), U = Math.min(val - mar, maxLev * val - notional);
            if (U > MIN && mar > 0) {
              const keep = lots.map(lt => lt.margin); lots.forEach(lt => lt.margin -= U * lt.margin / mar);
              const f = U * fee; lots.push({t, d: 1, entry: px, units: (U - f) / px, margin: U - f, cost: 0, lev: 1});
              const su = lots.reduce((a, lt) => a + lt.units, 0), sc = lots.reduce((a, lt) => a + lt.cost, 0), sm = lots.reduce((a, lt) => a + lt.margin, 0), se = lots.reduce((a, lt) => a + lt.units * lt.entry, 0);
              const ns = Math.max(stop, (sc - sm + se) / su * (1 + 2 * fee)), liq = Math.max(...lots.map(lt => lt.entry - lt.margin / lt.units));
              if (ns <= liq * 1.01 || ns >= px * 0.995) { lots.pop(); lots.forEach((lt, q) => lt.margin = keep[q]); }
              else { fees += f; stop = ns; adds++; rows.push([t, 'Nachkauf (nach Rücksetzer)', px, U, null, `Hebel ≈ ${((notional + U) / val).toFixed(1).replace('.', ',')}× · Stop ${price(ns)} · Liquidation ${price(liq)}`]); }
            }
            dpPull = null; dpPeak = px;
          }
        }
      }
    }
    else if (strat === 'hedge') {
      // Bitcoin halten; Verkaufssignal → 1×-Short über P.hPct % des Bestands (Sicherheit sind die Bitcoin), Kaufsignal → Short schließen.
      // Gewinne des Shorts werden in Bitcoin umgewandelt, Verluste durch Verkauf von Bitcoin bezahlt.
      if (!lots.length && i === i0) openLot(t, px, cash - netRes, 1, 'Kauf (Bestand)');
      // Auslöser: Score-Signale (sig), Trend (Schluss unter/über dem Durchschnitt) oder beides
      const hT = P.hTrig || 'sig', codes = hT === 'trend' ? [] : (phSig.get(i) || []).slice();
      if (hT !== 'sig' && sma != null) { if (px < sma && !hedge) codes.push('S-T'); else if (px > sma && hedge) codes.push('B-T'); }
      codes.forEach(code => {
        if (code[0] === 'S' && !hedge && trendOK(-1)) { const u = unitsOf(1) * (+P.hPct || 100) / 100, f = u * px * fee; fees += f;
          hedge = {entry: px, units: u, t, f};   /* Gebühr wird beim Schließen verrechnet */ rows.push([t, code === 'S-T' ? 'Short (Absicherung, Trendbruch)' : 'Short (Absicherung)', px, u * px, null, `${Math.round(+P.hPct || 100)} % des Bestands`]); }
        else if (code[0] === 'B' && hedge) { const pnl = (hedge.entry - px) * hedge.units, f = hedge.units * px * fee + hedge.f; fees += f - hedge.f;
          addGain(t, 'cap', pnl - f); cash += pnl - f;
          rows.push([t, 'Short geschlossen', px, pnl - f, (hedge.entry / px - 1) * 100, `Short ${fmtDate(hedge.t)} @ ${price(hedge.entry)} · Termingeschäft`]); hedge = null;
          if (cash - netRes > MIN) openLot(t, px, cash - netRes, 1, 'Kauf (Gewinn → BTC)'); } });
      if (cash < -1) closeUnits(t, px, (-cash) / px * 1.002, 1, 'Verk. (Verlust ausgleichen)');
    }
    else if (strat === 'combo') {
      // Kombi: Phase aus Durchschnitt + Steigung. Aufwärts halten (und mit „Pyramide“ nach Rücksetzern aus Buchgewinn nachkaufen),
      // seitwärts mit Score-Signalen (Score nur aus Top-Indikatoren, Schwellen aus Wendepunkten), abwärts Bargeld,
      // Absicherung (Short gegen die gehaltenen BTC) oder Short. Crash-Netz läuft immer mit.
      smaHist.push(sma); const s20 = smaHist.length > 20 ? smaHist[smaHist.length - 21] : null;
      const ph = sma == null || s20 == null || chopAt(i) > 61.8 ? 's' : px > sma && sma > s20 ? 'u' : px < sma && sma < s20 ? 'd' : 's';
      if (ph !== phPrev) {
        if (phPrev === 'd') { if (unitsOf(-1) > 0) closeUnits(t, px, unitsOf(-1), -1, 'Eindecken (Phase)'); hedgeClose(t, px, false); }
        if (phPrev === 'u' && stop > 0) stop = 0;
        if (ph === 'd') { const nm = 'Verk. (Phase abwärts)';
          if (P.kD === 'hedge') hedgeOpen(t, px, +P.hPct || 100);
          else { if (unitsOf(1) > 0) closeUnits(t, px, unitsOf(1), 1, nm); if (P.kD === 'short' && cash - netRes > MIN) openLot(t, px, (cash - netRes) * 0.95, -1, 'Short (Phase abwärts)'); } }
        if (ph === 'u') { dpPeak = px; dpPull = null; adds = 0; kStop = false; }
        phPrev = ph; }
      if (ph === 'u') {
        if (lots.length && stop > 0 && lo <= stop) { closeUnits(t, Math.min(op, stop), unitsOf(1), 1, 'Stop (Einstand)'); stop = 0; kStop = true; }
        else if (!kStop && unitsOf(1) === 0 && cash - netRes > MIN) openLot(t, px, cash - netRes, 1, 'Kauf (Phase aufwärts)');
        else if (P.kU === 'pyr' && fut && lots.length && adds < (P.pMax || 3)) {
          const val = lots.reduce((a, lt) => a + lotValue(lt, px, t), 0), mar = lots.reduce((a, lt) => a + lt.margin, 0), cost = lots.reduce((a, lt) => a + lt.cost, 0);
          if (px > dpPeak) { dpPeak = px; dpPull = null; } else if (px <= dpPeak * (1 - (+P.dRb || 8) / 100)) dpPull = dpPull == null ? px : Math.min(dpPull, px);
          if (val > cost * 1.05 && dpPull != null && px > dpPull * (1 + (+P.dRb || 8) / 300) && px > c[i - 1][4]) {
            const profPct = (val / Math.max(1, cost) - 1) * 100, maxLev = Math.min(+P.dLev || 3, 1 + 0.5 * Math.floor(profPct / 20));
            const notional = lots.reduce((a, lt) => a + lt.units * px, 0), U = Math.min(val - mar, maxLev * val - notional);
            if (U > MIN && mar > 0) {
              const keep = lots.map(lt => lt.margin); lots.forEach(lt => lt.margin -= U * lt.margin / mar);
              const f = U * fee; lots.push({t, d: 1, entry: px, units: (U - f) / px, margin: U - f, cost: 0, lev: 1});
              const su = lots.reduce((a, lt) => a + lt.units, 0), sc = lots.reduce((a, lt) => a + lt.cost, 0), sm = lots.reduce((a, lt) => a + lt.margin, 0), se = lots.reduce((a, lt) => a + lt.units * lt.entry, 0);
              const ns = Math.max(stop, (sc - sm + se) / su * (1 + 2 * fee)), liq = Math.max(...lots.map(lt => lt.entry - lt.margin / lt.units));
              if (ns <= liq * 1.01 || ns >= px * 0.995) { lots.pop(); lots.forEach((lt, q) => lt.margin = keep[q]); }
              else { fees += f; stop = ns; adds++; rows.push([t, 'Nachkauf (nach Rücksetzer)', px, U, null, `Hebel ≈ ${((notional + U) / val).toFixed(1).replace('.', ',')}× · Stop ${price(ns)} · Liquidation ${price(liq)}`]); } }
            dpPull = null; dpPeak = px; } }
      } else if (ph === 's') (phSig.get(i) || []).forEach(code => { const k = +code.slice(1);
        if (code[0] === 'B') openLot(t, px, P.budget * TR.bSize / 100, 1, `Kauf ${nB > 1 ? k + '/' + nB : ''}`);
        else { const u = unitsOf(1); if (u > 0) closeUnits(t, px, TR.sAll && k === nS ? u : u * TR.sSize / 100, 1, `Verk. ${nS > 1 ? k + '/' + nS : ''}`); } });
      if (cash < -1) closeUnits(t, px, (-cash) / px * 1.002, 1, 'Verk. (Verlust ausgleichen)');
    }
    else if (strat === 'phase') {
      // Marktphase aus dem Durchschnitt (trN) und seiner Steigung über 20 Kerzen: aufwärts / seitwärts / abwärts.
      // Je Phase ein Verhalten (von der Suche gewählt): halten, Score-Signale, Bargeld oder Short.
      smaHist.push(sma); const s20 = smaHist.length > 20 ? smaHist[smaHist.length - 21] : null;
      const ph = sma == null || s20 == null || chopAt(i) > 61.8 ? 's' : px > sma && sma > s20 ? 'u' : px < sma && sma < s20 ? 'd' : 's';
      const beh = ph === 'u' ? (P.phU || 'hold') : ph === 'd' ? (P.phD || 'cash') : (P.phS || 'sig');
      if (ph !== phPrev) { if (beh !== 'short' && unitsOf(-1) > 0) closeUnits(t, px, unitsOf(-1), -1, 'Eindecken (Phase)');
        if ((beh === 'cash' || beh === 'short') && unitsOf(1) > 0) closeUnits(t, px, unitsOf(1), 1, `Verk. (Phase ${ph === 'd' ? 'abwärts' : ph === 'u' ? 'aufwärts' : 'seitwärts'})`); phPrev = ph; }
      if (beh === 'hold' && cash - netRes > MIN && unitsOf(1) === 0) openLot(t, px, cash - netRes, 1, 'Kauf (Phase aufwärts)');
      else if (beh === 'short' && unitsOf(-1) === 0 && cash - netRes > MIN) openLot(t, px, (cash - netRes) * 0.95, -1, 'Short (Phase abwärts)');
      else if (beh === 'sig') (phSig.get(i) || []).forEach(code => { const k = +code.slice(1);
        if (code[0] === 'B') openLot(t, px, P.budget * TR.bSize / 100, 1, `Kauf ${nB > 1 ? k + '/' + nB : ''}`);
        else { const u = unitsOf(1); if (u > 0) closeUnits(t, px, TR.sAll && k === nS ? u : u * TR.sSize / 100, 1, `Verk. ${nS > 1 ? k + '/' + nS : ''}`); } });
    }
    else if (tlOn) {
      // ---- Trendlinien-Retest: Wendepunkte bestätigen (TLN Kerzen links/rechts – erst TLN Kerzen später bekannt)
      const kq = i - TLN;
      if (kq >= TLN) { let isH = true, isL = true; for (let q = kq - TLN; q <= i; q++) { if (q === kq) continue; if (c[q][2] > c[kq][2]) isH = false; if (c[q][3] < c[kq][3]) isL = false; }
        if (isH) { tlPH.push([kq, c[kq][2]]); if (tlPH.length > 4) tlPH.shift(); } if (isL) { tlPL.push([kq, c[kq][3]]); if (tlPL.length > 4) tlPL.shift(); } }
      const lineOf = (A, d) => { if (A.length < 2) return null; const [k1, y1] = A[A.length - 2], [k2, y2] = A[A.length - 1];
        if (k2 - k1 < 5 || (d > 0 ? !(y2 < y1) : !(y2 > y1)) || i > k2 + 3 * (k2 - k1) + 10) return null;
        return {key: k2, f: x => y1 + (y2 - y1) / (k2 - k1) * (x - k1)}; };
      const units = unitsOf(tlPos ? tlPos.d : 1);
      if (tlPos && units <= 1e-12) tlPos = null;
      if (tlPos) { const d = tlPos.d, R = tlPos.R;
        if (i === tlPos.k) { /* Einstiegskerze: Stop erst ab der nächsten Kerze prüfen */ }
        // 1) Stop (Kurslücke: Ausführung zum Eröffnungskurs)
        if (d > 0 ? lo <= tlPos.stop : hi >= tlPos.stop) { closeUnits(t, d > 0 ? Math.min(op, tlPos.stop) : Math.max(op, tlPos.stop), units, d, tlPos.be ? 'Stop (nachgezogen)' : 'Stop'); tlPos = null; }
        else {
          // 2) Gewinn-Tranchen zum Zielkurs
          while (tlPos.tp.length && (d > 0 ? hi >= tlPos.entry + tlPos.tp[0][0] * R : lo <= tlPos.entry - tlPos.tp[0][0] * R)) { const [m, fr] = tlPos.tp.shift(), u = unitsOf(d) * fr / tlPos.rem; tlPos.rem -= fr;
            closeUnits(t, tlPos.entry + d * m * R, u, d, `Gewinn-Tranche ${String(m).replace('.', ',')}R`); }
          // 3) Stop auf Einstieg
          if (!tlPos.be && d * ((d > 0 ? hi : lo) - tlPos.entry) >= (+P.tlBE || 1) * R) { tlPos.be = true; tlPos.stop = d > 0 ? Math.max(tlPos.stop, tlPos.entry * (1 + 2 * fee)) : Math.min(tlPos.stop, tlPos.entry * (1 - 2 * fee)); rows.push([t, 'Stop auf Einstieg', px, null, null, '']); }
          // 4) Hochskalieren aus dem Buchgewinn (nur Variante „hochskalieren“, erst wenn der Stop auf Einstieg steht)
          if (strat === 'tlrs' && tlPos.be && tlPos.adds < 2 && d * (px - tlPos.entry) >= (tlPos.adds + 1) * R) { const eqN = cash + lots.reduce((a, lt) => a + lotValue(lt, px, t), 0);
            const posN = unitsOf(d) * px, addN = Math.min(tlPos.part, 5 * eqN - posN);
            if (addN > MIN && tlOpen(t, px, d, addN, `Nachlegen ${tlPos.adds + 2}/3 (aus Buchgewinn)`)) { tlPos.adds++;
              const U = lots.filter(lt => lt.d === d), su = U.reduce((a, lt) => a + lt.units, 0), avg = U.reduce((a, lt) => a + lt.units * lt.entry, 0) / su;
              tlPos.stop = d > 0 ? Math.max(tlPos.stop, avg * (1 + 2 * fee)) : Math.min(tlPos.stop, avg * (1 - 2 * fee)); } }
          // 5) Stop nachziehen (erst ab Stop auf Einstieg)
          if (tlPos.be) { const buf = (+P.tlS || 1) / 100; let ns = null;
            if (P.tlTr === 'pct') { tlPos.ext = d > 0 ? Math.max(tlPos.ext, px) : Math.min(tlPos.ext, px); ns = tlPos.ext * (1 - d * 0.10); }
            else if (P.tlTr === 'line') { const A = (d > 0 ? tlPL : tlPH).filter(p => p[0] > tlPos.k); if (A.length >= 2) { const [k1, y1] = A[A.length - 2], [k2, y2] = A[A.length - 1];
                if (d > 0 ? y2 > y1 : y2 < y1) ns = (y1 + (y2 - y1) / (k2 - k1) * (i - k1)) * (1 - d * buf); } }
            else { const A = (d > 0 ? tlPL : tlPH).filter(p => p[0] > tlPos.k); if (A.length) ns = A[A.length - 1][1] * (1 - d * buf); }
            if (ns != null && (d > 0 ? ns > tlPos.stop && ns < px : ns < tlPos.stop && ns > px)) tlPos.stop = ns; }
        }
      } else {
        // Wartet auf den Retest einer gebrochenen Linie
        if (tlPend) { const L0 = tlPend.f(i), d = tlPend.d;
          if (i > tlPend.until || d * (px - L0) < -0.01 * L0) tlPend = null;
          else if (d > 0 ? lo <= L0 * 1.003 && px > L0 && px <= L0 * (1 + 3 * (+P.tlS || 1) / 100) : hi >= L0 * 0.997 && px < L0 && px >= L0 * (1 - 3 * (+P.tlS || 1) / 100)) {   // Schluss nah an der Linie, sonst wäre der Stop nicht knapp
            const stop0 = L0 * (1 - d * (+P.tlS || 1) / 100), R = Math.abs(px - stop0);      // knapper Stop: tlS % jenseits der Linie
            const eqN = cash + lots.reduce((a, lt) => a + lotValue(lt, px, t), 0), full = Math.min(5 * eqN, eqN * (+P.tlR || 1) / 100 / (R / px));
            const first = strat === 'tlrs' ? full / 3 : full;
            if (R > 0 && tlOpen(t, px, d, first, `${d > 0 ? 'Long' : 'Short'} nach Retest${strat === 'tlrs' ? ' (1/3)' : ''} · Stop ${price(stop0)} · Hebel ${(first / eqN).toFixed(1).replace('.', ',')}×`)) {
              const plan = {a: [[1, 1 / 3], [2, 1 / 3]], b: [[2, 1 / 2]], c: [[1.5, 1 / 3], [3, 1 / 3]]}[P.tlTP] || [[1, 1 / 3], [2, 1 / 3]];
              tlPos = {d, entry: px, R, stop: stop0, be: false, tp: plan.map(x => x.slice()), rem: 1, adds: 0, part: full / 3, k: i, ext: px}; }
            tlPend = null; } }
        // Neuer Ausbruch durch eine Trendlinie?
        if (!tlPend && i > 0) for (const [d, A] of [[1, tlPH], [-1, tlPL]]) { if (d < 0 && P.tlD !== 'both') continue; const Ln = lineOf(A, d); if (!Ln || tlUsed.has(d + ':' + Ln.key)) continue;
          const a1 = Ln.f(i - 1), a0 = Ln.f(i); if (!(a0 > 0)) continue;
          if (d > 0 ? c[i - 1][4] <= a1 && px > a0 * 1.002 : c[i - 1][4] >= a1 && px < a0 * 0.998) { tlUsed.add(d + ':' + Ln.key); tlPend = {d, f: Ln.f, until: i + 10}; break; } }
      }
    }
    else if (strat === 'pyra' || strat === 'tpyra') {
      if (strat === 'pyra') (pev.get(i) || []).forEach(e => { if (e.d > 0) pend = {lvl: e.lvl, tgt: e.tgt, from: i, until: i + P.pRet}; else if (lots.length) closeAll(t, px, 'Verk. (Muster ↓)'); });
      if (lots.length) {
        if (lo <= stop) closeAll(t, Math.min(op, stop), 'Stop');     // Kurslücke unter den Stop: Ausführung zum Eröffnungskurs
        else if (strat === 'tpyra' && sma != null && px < sma) closeAll(t, px, 'Verk. (Trendbruch)');
        else if (sellIdx.has(i)) closeAll(t, px, 'Verk. (Signal)');
        else if (adds < P.pMax && px >= lastAdd * (1 + P.pAdd / 100)) {
          const val = lots.reduce((a, lt) => a + lotValue(lt, px, t), 0), mar = lots.reduce((a, lt) => a + lt.margin, 0), U = val - mar;
          if (U > MIN && mar > 0) {
            const keep = lots.map(lt => lt.margin);
            lots.forEach(lt => lt.margin -= U * lt.margin / mar);              // Buchgewinn als Marge herausziehen …
            const f = U * L * fee;
            lots.push({t, d: 1, entry: px, units: (U - f) * L / px, margin: U - f, cost: 0, lev: L});   // … und damit nachkaufen
            const su = lots.reduce((a, lt) => a + lt.units, 0), sc = lots.reduce((a, lt) => a + lt.cost, 0);
            const sm = lots.reduce((a, lt) => a + lt.margin, 0), se = lots.reduce((a, lt) => a + lt.units * lt.entry, 0);
            const ns = Math.max(stop, (sc - sm + se) / su * (1 + 2 * fee));          // Stop auf Einstand der Gesamtposition
            // Liquidationspreis je Teilposition: Stop muss sicher darüber liegen, sonst wird nicht nachgekauft
            const liq = Math.max(...lots.map(lt => lt.entry - lt.margin / lt.units));
            if (ns <= liq * 1.01 || ns >= px * 0.995) { lots.pop(); lots.forEach((lt, q) => lt.margin = keep[q]); adds = P.pMax; }
            else { fees += f; rows.push([t, 'Nachkauf', px, U, null, `aus Buchgewinn · Stop ${price(ns)} · Liquidation ${price(liq)}`]); stop = ns; adds++; lastAdd = px; }
          }
        }
      } else if (strat === 'pyra' && pend && i > pend.from && i <= pend.until && lo <= pend.lvl * 1.005 && px >= pend.lvl && cash >= 1) {
        const st0 = pend.lvl * (1 - P.pStop / 100);
        if (trendOK(1) && crvOK(i, 1, px, st0, pend.tgt) && openLot(t, px, frAmt(px, st0, cash * P.pStake / 100), 1, 'Kauf (Retest)')) { stop = st0; adds = 0; lastAdd = px; } pend = null;
      } else if (strat === 'tpyra' && buyIdx.has(i) && sma != null && px > sma && cash >= 1) {
        const st0 = px * (1 - P.pStop / 100);
        if (crvOK(i, 1, px, st0, null) && openLot(t, px, frAmt(px, st0, cash * P.pStake / 100), 1, 'Kauf (Trend)')) { stop = st0; adds = 0; lastAdd = px; }
      }
      if (pend && i > pend.until) pend = null;
    }
    else while (si < sig.length && sig[si][0] === i) {
      const code = sig[si][1], k = +code.slice(1); si++;
      if (strat === 'short' || strat === 'ls') {
        // Short: Verkaufssignal eröffnet eine Short-Tranche, Kaufsignal deckt einen Teil ein (bei Long + Short umgekehrt genauso)
        if (code[0] === 'B') { closeUnits(t, px, unitsOf(-1) * P.lsC / 100, -1, 'Eindecken');
          if (strat === 'ls' && trendOK(1) && crvOK(i, 1, px, null, null)) { if (lastBuy != null && px >= lastBuy) buyRow = 0;
            const g2 = Math.pow(+P.bGrow || 1, buyRow), eq2 = cash + lots.reduce((a, lt) => a + lotValue(lt, px, t), 0), b2 = P.bBase === 'equity' ? eq2 / P.budget : P.bBase === 'cash' ? Math.max(0, cash - netRes) / P.budget : 1;
            if (openLot(t, px, Math.min(tr0 * b2 * g2, capL * (P.bBase === 'equity' ? eq2 / P.budget : 1) - used(1)), 1, 'Kauf')) { lastBuy = px; buyRow++; } } }
        else { if (strat === 'ls' && !P.noSell) closeUnits(t, px, unitsOf(1) * P.lsC / 100, 1, 'Verk.');
          if (trendOK(-1) && crvOK(i, -1, px, null, null)) openLot(t, px, Math.min(tr0, capS - used(-1)), -1, 'Short'); }
        continue;
      }
      if (code[0] === 'B') {
        // Basis der Tranche: Startkapital, aktuelles Gesamtvermögen oder freies Bargeld; jede weitere Tranche unter dem
        // letzten Kaufpreis wird um den Faktor bGrow größer (steigt der Kurs darüber, beginnt die Reihe wieder klein)
        const eqNow = cash + lots.reduce((a, lt) => a + lotValue(lt, px, t), 0), base = P.bBase === 'equity' ? eqNow : P.bBase === 'cash' ? Math.max(0, cash - netRes) : P.budget;
        if (lastBuy != null && px >= lastBuy) buyRow = 0;
        const grow = Math.pow(+P.bGrow || 1, buyRow);
        const want = (strat === 'dauer' ? cash * P.dPct / 100 * grow : TR.bMode === 'pct' ? base * TR.bSize / 100 * grow : TR.bSize * grow * (P.bBase === 'equity' ? eqNow / P.budget : 1)) * (1 + 0.5 * Math.max(0, reGap));   // großer Abstand verstärkt Kaufsignale
        if (trendOK(1) && crvOK(i, 1, px, null, null) && openLot(t, px, want, 1, `Kauf ${nB > 1 ? k + '/' + nB : ''}${grow > 1.01 ? ' ×' + grow.toFixed(2).replace('.', ',') : ''}`)) { lastBuy = px; buyRow++; }
      } else {
        const total = unitsOf(1); if (total <= 0 || P.noSell) continue;
        let need = strat === 'dauer' ? total * P.dPct / 100 : TR.sMode === 'pct' ? total * TR.sSize / 100 : TR.sSize / px;
        if (strat !== 'dauer' && TR.sAll && k === nS) need = total;
        closeUnits(t, px, Math.min(need, total), 1, `Verk. ${nS > 1 ? k + '/' + nS : ''}`);
      }
    }
    // v52: Absicherung nie größer als der Bestand (sonst wäre es ein ungedeckter Short) – Überhang wird glattgestellt
    if (hedge && strat === 'hedge') { const u = unitsOf(1); if (hedge.units > u * 1.0001) { const x = hedge.units - u, pnl = (hedge.entry - px) * x, f = x * px * fee;
        fees += f; cash += pnl - f; addGain(t, 'cap', pnl - f); hedge.units = u; rows.push([t, 'Short verkleinert (Bestand gesunken)', px, pnl - f, null, '']); if (u <= 0) hedge = null; } }
    const pos = lots.reduce((a, lt) => a + lotValue(lt, px, t), 0) + (gp ? (gp.margin || 0) + gp.d * gp.units * (px - gp.entry) : 0) + netVal(px) + (hedge ? (hedge.entry - px) * hedge.units - hedge.f : 0); eq[i] = cash + pos;
    if (rows.length !== snapN) { snap.set(i, [pos, cash]); snapN = rows.length; }
    if (eq[i] > 0) { invSum += Math.min(1, pos / eq[i]); invN++; }
    // v52: Konto bei null → alles weg, Rechnung endet (kein Weiterrechnen mit negativem Vermögen)
    if (eq[i] <= 0) { bust = t; rows.push([t, 'Konto bei null – alles verloren', px, 0, -100, '']); lots = []; netLots = []; hedge = null; cash = 0; for (let j = i; j <= i1; j++) eq[j] = 0; break; }
  }
  const tN = c[i1][0], pN = c[i1][4]; let taxOpen0 = 0;
  const due = taxYear(curYear); cash -= due; taxes += due;            // Steuer des laufenden Jahres (bereits realisiert)
  const open = lots.reduce((a, lt) => a + lotValue(lt, pN, tN), 0) + netVal(pN) + (hedge ? (hedge.entry - pN) * hedge.units - hedge.f : 0);
  if (hedge && (hedge.entry - pN) * hedge.units > 0) taxOpen0 += (hedge.entry - pN) * hedge.units * P.taxC / 100;
  netLots.forEach(lt => { const g = lt.units * pN - lt.cost, held = (tN - lt.t) / 86400; if (g > 0) taxOpen0 += !fut && priv23(P) ? (held > 365 ? 0 : g * P.taxP / 100) : g * P.taxC / 100; });
  lots.forEach(lt => fundTot += fundOf(lt, tN));
  // Steuer, falls die offenen Positionen heute verkauft würden (Schätzung)
  let taxOpen = taxOpen0;
  lots.forEach(lt => { const g = lotValue(lt, pN, tN) - lt.cost, held = (tN - lt.t) / 86400;
    if (g > 0) taxOpen += !fut && priv23(P) ? (held > 365 ? 0 : g * P.taxP / 100) : g * P.taxC / 100; });
  const value = cash + open, after = value - taxOpen;
  // Vergleich: am Startdatum alles kaufen und halten (ohne Hebel)
  const p0 = c[i0][4], hold = P.budget * (1 - fee) / p0 * pN * (1 - fee), hg = hold - P.budget, heldD = (tN - c[i0][0]) / 86400;
  const holdTax = hg > 0 ? (priv23(P) ? (heldD > 365 ? 0 : (hg > P.freeP * eurTo(tN) ? hg * P.taxP / 100 : 0)) : Math.max(0, hg - P.freeC * eurTo(tN)) * P.taxC / 100) : 0;
  let pk = -Infinity, mdd = 0; for (let i = i0; i <= i1; i++) { const v = eq[i]; if (v == null) continue; pk = Math.max(pk, v); if (pk > 0) mdd = Math.max(mdd, 1 - v / pk); }
  const nTr = rows.filter(r => r[2] != null).length, nOwn = rows.filter(r => r[2] != null && !/^Crash-Netz/.test(r[1])).length;
  const avgW = wins.length ? wins.reduce((a, b) => a + b, 0) / wins.length : 0, avgL = losses.length ? losses.reduce((a, b) => a + b, 0) / losses.length : 0;
  const llStat = {U: [0, 0], W: [0, 0]}; llEv.forEach(([j, ty, v]) => { if (j + 20 >= c.length) return; const sl = (+P.llS || 5) / 100; let br = false;
    for (let q = j + 1; q <= j + 20; q++) if (ty === 'U' ? c[q][4] < v * (1 - sl) : c[q][4] > v * (1 + sl)) { br = true; break; } llStat[ty][br ? 1 : 0]++; });
  return {snap, rfTot, gpSt, llStat, bust, eq, rows, fees, fund: fundTot, taxes, taxOpen, open, lots, after, hold: hold - holdTax, holdRaw: hold, fee, L, tN, i0, mdd: mdd * 100, nTr, nOwn,
    inv: invN ? invSum / invN * 100 : 0, cnN, nW: wins.length, nL: losses.length, avgW, avgL, payoff: avgL > 0 ? avgW / avgL : null, crvSkip};
}
function simulate(){
  if (!G) return;
  ['simres', 'simnote'].forEach(id => $(id).style.display = simOn ? '' : 'none');
  $('simoff').style.display = simOn ? 'none' : '';
  document.querySelectorAll('.simf, #simbox details[data-k="trades"]').forEach(e => e.style.display = simOn ? '' : 'none');
  stBadge();
  if (!simOn) { eqClear(); renderRank(); sumCard(null); return; }
  const st = SIM.strat, P = /^(pyra|tpyra|dpyra|short|ls)$/.test(st) || (st === 'combo' && (SIM.kU === 'pyr' || SIM.kD === 'short')) ? Object.assign({}, SIM, {prod: 'fut'}) : st === 'combo' ? Object.assign({}, SIM, {prod: 'spot'}) : /^(dca|trend)$/.test(st) && SIM.prod === 'fut' ? Object.assign({}, SIM, {prod: 'spot'}) : SIM;
  const T = G.T, c = T.c, n = c.length; let Z = zArr(T);
  if (st === 'combo' && Z && +SIM.kTop !== 0) { const zt = zTopArr(); if (zt && zt.length === Z.length) Z = zt; }
  if (+SIM.cyS && Z) Z = cycAmp(c, Z);
  document.querySelectorAll('.futonly').forEach(e => e.style.display = P.prod === 'fut' ? '' : 'none');
  if (/^(tpyra|dpyra|phase|combo)$/.test(st)) $('simLev').closest('label').style.display = 'none';   // Hebel wächst dort nur aus Gewinnen
  document.querySelectorAll('.stD').forEach(e => e.style.display = SIM.strat === 'dauer' ? '' : 'none');
  document.querySelectorAll('.stP').forEach(e => e.style.display = st === 'pyra' || (st === 'tpyra' && e.querySelector('#simPRet') == null) ? '' : 'none');
  document.querySelectorAll('.stF').forEach(e => e.style.display = BASES.has(st) ? 'none' : '');
  document.querySelectorAll('.stLS').forEach(e => e.style.display = st === 'short' || st === 'ls' ? '' : 'none');
  document.querySelectorAll('.stLS2').forEach(e => e.style.display = st === 'ls' ? '' : 'none');
  document.querySelectorAll('.stT').forEach(e => e.style.display = /^(trend|trendb|trends|cross|tpyra|phase|combo|trendf|sbtx)$/.test(st) || (SIM.tf && !BASES.has(st)) ? '' : 'none');
  document.querySelectorAll('.stTB').forEach(e => e.style.display = /^(trend|trendb|trendf|sbtx)$/.test(st) ? '' : 'none');
  document.querySelectorAll('.stCR').forEach(e => e.style.display = st === 'cross' ? '' : 'none');
  document.querySelectorAll('.stTS').forEach(e => e.style.display = st === 'trends' ? '' : 'none');
  document.querySelectorAll('.stDP').forEach(e => e.style.display = st === 'dpyra' ? '' : 'none');
  document.querySelectorAll('.stFR').forEach(e => e.style.display = /^(pyra|tpyra)$/.test(st) ? '' : 'none');
  document.querySelectorAll('.stH').forEach(e => e.style.display = st === 'hedge' ? '' : 'none');
  document.querySelectorAll('.stPH').forEach(e => e.style.display = st === 'phase' ? '' : 'none');
  document.querySelectorAll('.stTF').forEach(e => e.style.display = st === 'trendf' ? '' : 'none');
  { const fs = $('simFInd'); if (fs && !fs.options.length) { fs.innerHTML = FILTER_CANDS.map(k => `<option value="${esc(k)}">${esc(k)}</option>`).join(''); fs.value = SIM.fInd; } }
  document.querySelectorAll('.stRB').forEach(e => e.style.display = st === 'rebal' ? '' : 'none');
  document.querySelectorAll('.stVT').forEach(e => e.style.display = st === 'volt' ? '' : 'none');
  document.querySelectorAll('.stGR').forEach(e => e.style.display = st === 'grid' ? '' : 'none');
  document.querySelectorAll('.stCY').forEach(e => e.style.display = st === 'cyc' ? '' : 'none');
  document.querySelectorAll('.stDS').forEach(e => e.style.display = st === 'dual' ? '' : 'none');
  document.querySelectorAll('.stDW').forEach(e => e.style.display = st === 'dcaw' ? '' : 'none');
  document.querySelectorAll('.stSTP').forEach(e => e.style.display = /^(tranche|hedge|dpyra|phase|short|trends)$/.test(st) ? '' : 'none');
  document.querySelectorAll('.stK').forEach(e => e.style.display = st === 'combo' ? '' : 'none');
  document.querySelectorAll('.stH').forEach(e => e.style.display = st === 'hedge' || (st === 'combo' && SIM.kD === 'hedge') ? '' : 'none');
  document.querySelectorAll('.stDP').forEach(e => e.style.display = st === 'dpyra' || (st === 'combo' && SIM.kU === 'pyr' && /simDRb|simDLev/.test(e.innerHTML)) ? '' : 'none');
  document.querySelectorAll('.stBB').forEach(e => e.style.display = /^(tranche|dauer|ls|rand)$/.test(st) ? '' : 'none');
  document.querySelectorAll('.stCN').forEach(e => e.style.display = /^(dca|hold|rand)$/.test(st) ? 'none' : '');
  document.querySelectorAll('.stCN2').forEach(e => e.style.display = SIM.cn && !/^(dca|hold|rand)$/.test(st) ? '' : 'none');
  document.querySelectorAll('.stRE').forEach(e => e.style.display = /^(tranche|dauer|ls|trends|rand)$/.test(st) ? '' : 'none');
  $('simProd').closest('label').style.display = /^(pyra|tpyra|dpyra|short|ls|hedge|combo)$/.test(st) ? 'none' : '';
  document.querySelectorAll('.spotonly').forEach(e => e.style.display = priv23(P) ? '' : 'none');
  document.querySelectorAll('.capOnly').forEach(e => e.style.display = priv23(P) ? 'none' : '');
  taxBox();
  if (!Z) { $('simres').innerHTML = '<div class="cat">Kein Score für diesen Zeitrahmen.</div>'; $('trades').innerHTML = ''; $('simnote').textContent = ''; return; }
  const t0 = Date.parse(P.start + 'T00:00:00Z') / 1000;
  let i0 = c.findIndex(k => k[0] >= t0); if (i0 < 0) i0 = n - 1;
  const R = simCore(c, Z, i0, n - 1, P), {eq, rows, fees, taxes, taxOpen, open, lots, after, L, tN} = R;
  // Wert der Simulation als Linie im Kurs-Chart, umgerechnet auf den Kurs am Startdatum (gleiche Skala wie der Coin)
  eqClear();
  try {
    const p0c = c[i0][4], prec = p0c >= 1000 ? 2 : p0c >= 1 ? 3 : p0c >= 0.01 ? 5 : 8;
    G.eqS = G.pc.addLineSeries({color: '#e879f9', lineWidth: 2, priceLineVisible: false, lastValueVisible: true, title: 'Sim.',
      crosshairMarkerVisible: false, priceFormat: {type: 'price', precision: prec, minMove: Math.pow(10, -prec)}});
    // v59: Linie abschnittsweise einfärben – grün: schlägt Bitcoin (letzte 20 Kerzen ≥ 2 % besser), rot: fällt zurück, grau: läuft gleich
    const relC = j => { const k0 = j - 20; if (k0 < i0 || eq[j] == null || eq[k0] == null || !(eq[k0] > 0)) return null; return Math.log(eq[j] / eq[k0]) - Math.log(c[j][4] / c[k0][4]); };
    G.eqS.setData(c.map((k, j) => { if (eq[j] == null) return {time: k[0]}; const r = relC(j);
      return {time: k[0], value: eq[j] / P.budget * p0c, color: r == null ? '#e879f9' : r > 0.02 ? '#22c55e' : r < -0.02 ? '#ef4444' : '#94a3b8'}; }));
    simPaint(c, eq, P, p0c, R);   // v68: Vorsprung im eigenen Fenster, Pfeile = Trades der Simulation
    if (st === 'phase' || st === 'combo') {      // Marktphasen als Hintergrund: grün = aufwärts, grau = seitwärts, rot = abwärts
      const ph = phasesOf(c, SIM.trN), col = {u: 'rgba(34,197,94,.75)', s: 'rgba(148,163,184,.45)', d: 'rgba(239,68,68,.75)'};
      G.phS = G.pc.addHistogramSeries({priceScaleId: 'ph', priceLineVisible: false, lastValueVisible: false, base: 0});
      G.pc.priceScale('ph').applyOptions({scaleMargins: {top: 0.965, bottom: 0}, visible: false});
      G.phS.setData(c.map((k, j) => ({time: k[0], value: 1, color: col[ph[j]]})));
    }
  } catch (e) {}
  const STD = steadiness(c.map(k => k[0]), eq, c.map(k => k[4]), c[i0][0]);
  const hold = R.holdRaw, holdTax = R.holdRaw - R.hold;
  const card = (l, v, sub, col) => `<div class="cat">${l}<b style="color:${col || 'var(--txt)'}">${v}</b>${sub || ''}</div>`;
  const gp = (after / P.budget - 1) * 100, hp = ((hold - holdTax) / P.budget - 1) * 100;
  $('simres').innerHTML =
    card('Wert heute (nach Steuer)', money(after), pct(gp), gp >= 0 ? 'var(--buy)' : 'var(--sell)') +
    card('Kaufen & Halten', money(hold - holdTax), pct(hp), hp >= 0 ? 'var(--buy)' : 'var(--sell)') +
    (goalBTC() ? (() => { const p0 = c[i0][4], pN = c[n - 1][4], b0 = P.budget / p0, b1 = after / pN, bh = (hold - holdTax) / pN, d = (b1 / bh - 1) * 100;
      return card('Bitcoin-Bestand (Ziel BTC)', `${b1.toLocaleString('de-DE', {maximumFractionDigits: 4})} ${cur.meta.s || ''}`, `Start ${b0.toLocaleString('de-DE', {maximumFractionDigits: 4})} · Halten ${bh.toLocaleString('de-DE', {maximumFractionDigits: 4})} · ${pct(d)} gegenüber Halten`, d >= 0 ? 'var(--buy)' : 'var(--sell)'); })() : '') +
    card('Davon offen investiert', money(open), lots.length ? `${lots.length} Position${lots.length > 1 ? 'en' : ''}` : 'alles verkauft') +
    card('Steuern', money(taxes + taxOpen), taxOpen ? `inkl. ${money(taxOpen)} bei Verkauf heute` : 'bezahlt') +
    (STD ? card('Gleichmäßiger Vorsprung', `${STD.ahead}/${STD.months} Monate`, `vor dem Kurs (${Math.round(STD.share)} %) · Gleichmäßigkeit ${STD.ir.toFixed(2).replace('.', ',')}`, STD.share >= 50 ? 'var(--up)' : 'var(--dn)') : '') +
    card('Gebühren, Schlupf, Finanzierung', money(fees + (R.fund || 0)), `${rows.filter(r => r[2] != null).length} Trades · max. Rückgang −${Math.round(R.mdd)} %`) +
    card('Zeitraum', `${fmtDate(c[i0][0])}`, `bis ${fmtDate(tN)} · ${TFL[ctf]}`);
  let phNow = null;
  if (st === 'phase' || st === 'combo') { try { const ph = phasesOf(c, SIM.trN); phNow = ph[n - 1];
      const NM = {u: 'aufwärts', s: 'seitwärts', d: 'abwärts'}, COL = {u: 'var(--buy)', s: 'var(--mut)', d: 'var(--sell)'};
      const beh = st === 'combo' ? {u: SIM.kU === 'pyr' ? 'halten, nach Rücksetzern aus Gewinn nachkaufen' : 'voll investiert halten', s: 'kaufen/verkaufen nach Score-Signalen',
          d: {hedge: 'Bitcoin behalten und per Short absichern', cash: 'alles verkaufen, Bargeld', short: 'verkaufen und short gehen'}[SIM.kD]}
        : {u: {hold: 'halten', sig: 'Score-Signale', cash: 'Bargeld'}[SIM.phU], s: {hold: 'halten', sig: 'Score-Signale', cash: 'Bargeld'}[SIM.phS], d: {hold: 'halten', sig: 'Score-Signale', cash: 'Bargeld', short: 'Short'}[SIM.phD]};
      let since = n - 1; while (since > 0 && ph[since - 1] === phNow) since--;
      $('phasecard').style.display = ''; $('phasecard').innerHTML = `<div class="pcnow" style="--pc:${COL[phNow]}"><small>Marktphase jetzt</small><b>${NM[phNow]}</b><span>seit ${fmtDate(c[since][0])}</span><em>→ ${esc(beh[phNow])}</em></div>
        <div class="pcrules">${['u', 's', 'd'].map(k => `<div class="${k === phNow ? 'on' : ''}"><i style="background:${COL[k]}"></i><b>${NM[k]}</b><span>${esc(beh[k])}</span></div>`).join('')}</div>
        <div class="mut" style="font-size:11.5px;margin-top:6px">Phase aus dem ${SIM.trN}er-Durchschnitt, seiner Steigung und dem Choppiness-Index. Im Kurs-Chart als farbiger Streifen am unteren Rand.${st === 'combo' ? ' ' + esc(comboTxt(SIM)) : ''}</div>`; } catch (e) {} }
  else $('phasecard').style.display = 'none';
  try { const b1 = after / c[n - 1][4], bh = (hold - holdTax) / c[n - 1][4];
    sumCard({st, gp, hp, btc: (b1 / bh - 1) * 100, b1, last: rows.filter(r => r[2] != null && /^(Kauf|Verk|Short|Nachkauf|Tief|Eindecken|Stop)/.test(r[1])).pop(), Z, ph: phNow}); } catch (e) {}
  const f_ = v => String(v).replace('.', ',');
  const p23 = `Gewinne nach über 1 Jahr Haltedauer steuerfrei, sonst persönlicher Steuersatz ${f_(P.taxP)} % (Freigrenze ${P.freeP} € pro Jahr und Person: darunter steuerfrei, darüber alles steuerpflichtig). Verluste nur mit privaten Veräußerungsgewinnen verrechenbar und vortragbar, Verkauf nach First in, First out.`;
  const kap = `Abgeltungsteuer ${f_(P.taxC)} % auf Gewinne über dem Sparerpauschbetrag von ${P.freeC} €, keine Haltefrist, Verluste werden verrechnet und vorgetragen.`;
  const prodTxt = P.rule === 'reform' && P.prod !== 'fut' ? `Reform-Szenario: ${kap}` : {spot: `Spot: ${p23}`, etpL: `ETP mit Lieferanspruch (physisch hinterlegt, Auslieferung möglich) – steuerlich wie Krypto direkt (BMF-Schreiben, analog Xetra-Gold): ${p23}`,
    etp: `ETP/ETN ohne Lieferanspruch: ${kap}`,
    fut: `Futures mit Hebel ${L}× (Termingeschäft): ${kap} Die frühere Grenze von 20.000 € für Verluste aus Termingeschäften gilt seit dem Jahressteuergesetz 2024 nicht mehr. Finanzierung ${f_(P.fund)} % p. a. auf den Hebelbetrag, Liquidation bei Totalverlust der Position.`}[P.prod];
  const kTh0 = st === 'combo' && +SIM.kTp ? tpThresholds(c, Z, i0, 20) : null;
  const stTxt = {tranche: 'Strategie Tranchen: feste Beträge je Kauf-/Verkaufsstufe wie unter „Signale &amp; Tranchen“.',
    dauer: `Strategie Dauer-Tranchen: Jedes Kaufsignal kauft ${f_(SIM.dPct)} % des freien Geldes, jedes Verkaufssignal verkauft ${f_(SIM.dPct)} % des Bestands – das Budget geht nie ganz aus, die Beträge werden aber kleiner.`,
    pyra: `Strategie Pyramide (Futures, Hebel ${L}×): Nach einem Chartmuster-Ausbruch nach oben wird bis zu ${SIM.pRet} Kerzen auf einen Retest der Ausbruchslinie gewartet; hält sie (Schluss darüber), Einstieg mit ${f_(SIM.pStake)} % des Geldes, Stop ${f_(SIM.pStop)} % unter der Linie. Steigt der Kurs je ${f_(SIM.pAdd)} %, wird der Buchgewinn als Marge für einen Nachkauf genutzt (höchstens ${SIM.pMax}×) und der Stop auf den Einstand der Gesamtposition gezogen. Ausstieg bei Stop, Verkaufssignal oder Ausbruch nach unten.
      Ehrlich gesagt: Gestoppt wird zum Stop-Kurs abzüglich 0,3 % Schlupf, bei Kurslücken schlechter; Dochte innerhalb der Kerze lösen den Stop aus, auch wenn der Schlusskurs darüber liegt. Mit Hebel und Nachkäufen liegt der Einstand nah am Kurs – ein normaler Rücksetzer kann die Pyramide beenden. Ohne Ausbruchsdaten (Chartmuster) gibt es keine Trades.`,
    lgap: `Strategie Liquiditätslücke: sucht im Volumenprofil der letzten ${SIM.gpW} Kerzen dünne Preisbereiche (unter ${Math.round(+SIM.gpT * 100)} % des üblichen Volumens)${+SIM.gpF ? ' und offene Fair-Value-Gaps' : ''}. Läuft der Kurs hinein, Trade in Laufrichtung bis ans andere Ende der Zone; Stop knapp hinter dem dicken Volumenbereich davor (beim Stop Schlupf je nach Kerzengröße eingerechnet). Größe so, dass ein Stop ${SIM.gpR} % kostet (mit Puffer), Hebel höchstens 10-fach; spätestens nach ${SIM.gpH} Kerzen raus.`,
    lgapm: `Strategie Liquiditätslücke mit Musterausbruch: wie Liquiditätslücke, aber nur, wenn in den letzten 3 Kerzen ein Chartmuster in dieselbe Richtung ausgebrochen ist.`,
    lgapb: `Strategie Bitcoin halten + Lücken-Trades: das ganze Geld in Bitcoin; Trades in den dünnen Zonen laufen obendrauf mit den Bitcoin als Sicherheit – Short bis 2× des Bestands (gleicht sich mit dem Bestand aus), Long ${+SIM.gpL ? 'höchstens 0,5×' : 'gar nicht'}. Gewinne werden in Bitcoin getauscht, Verluste mit Bitcoin bezahlt. Achtung: Liquidation kostet den Bestand.`,
    lgapu: `Strategie Bitcoin halten + Lücken-Trades, getrennte Sicherheit: 85 % Bitcoin, 15 % Dollar-Topf. Shorts mit Bitcoin als Sicherheit (bis 2×), Longs nur mit dem Dollar-Topf als Sicherheit (bis 5× des Topfs) – fällt der Kurs, bleibt die Sicherheit gleich viel wert. Was über 15 % hinaus gewonnen wird, wandert in Bitcoin.`,
    hhhl: `Strategie Higher Lows: Wendepunkte mit ${SIM.hhN} Kerzen links/rechts (erst danach bekannt). Ist ein neues Tief höher als das vorige${+SIM.hhH ? ' und auch das letzte Hoch höher als das vorige' : ''}, wird gekauft; Stop ${SIM.hhB} % unter diesem höheren Tief, mit jedem neuen höheren Tief nachgezogen. Fällt der Kurs darunter, wird verkauft (mit Schlupf).`,
    trendxn: `Strategie Trendfolge Plus ohne Zyklus-Verstärker: wie Trendfolge Plus, aber ohne die Halving-Regel – die ist aus denselben wenigen Bitcoin-Zyklen abgeleitet, auf denen getestet wird, und schönt den Rückblick.`,
    trendx: `Strategie Trendfolge Plus: Anteil in Bitcoin nach drei Bedingungen – Kurs über dem ${SIM.trN}er-Durchschnitt, Durchschnitt steigt, ${+SIM.wF ? 'Wochentrend (≈ 30-Wochen-Durchschnitt) aufwärts' : 'ohne Wochentrend-Filter'}. ${+SIM.stg === 3 ? 'Stufenweise: je erfüllter Bedingung ein Drittel.' : 'Alles oder nichts: nur wenn alle erfüllt sind.'}${+SIM.vtT > 0 ? ` Bei hoher Schwankung kleiner (Ziel ${SIM.vtT} % p. a.).` : ''}${+SIM.cyA ? ' Zyklus: in der schwachen Phase (18–30 Monate nach dem Halving) nur halber Anteil, seit 2024 (ETFs) abgeschwächt.' : ''}${+SIM.rpB ? ' Realized Price: darunter mindestens halb, unter −30 % voll investiert.' : ''}${+SIM.txH ? ' Steuer: Gewinne erst nach 1 Jahr Haltedauer verkaufen (steuerfrei), Verluste jederzeit.' : ''}`,
    trendxs: `Strategie Trendfolge Plus Long + Short (Futures, ohne Hebel): wie Trendfolge Plus; Short nur, wenn Kurs unter dem Durchschnitt, der Durchschnitt fällt und der Wochentrend abwärts zeigt.`,
    anti: `Strategie Antizyklisch: ab dem letzten großen Tief (≈ 120 Tage links/rechts bestätigt) wird je +${Math.round(+SIM.anSt * 100)} % Kursanstieg ein Anteil von ${Math.round(+SIM.anTr * 100)} % verkauft (oben Bargeld); nach einem großen Hoch wird je −${Math.round(100 - 100 / (1 + +SIM.anSt))} % wieder ein Anteil gekauft.`,
    antis: `Strategie Antizyklisch mit 5×-Tranchen (Futures): wie Antizyklisch, zusätzlich ab dem ${SIM.anSh}-Fachen vom großen Tief je Stufe eine Short-Position mit 5-fachem Hebel (Marge ${SIM.anM} % des Vermögens); nach großem Hoch spiegelbildlich Long-Tranchen ab einem Fall auf 1/${SIM.anSh}. Nach einer Liquidation wird dieselbe Position neu eröffnet – ohne Grenze.`,
    antil: `Strategie Antizyklisch mit 5×-Tranchen, begrenzt: wie die unbegrenzte Variante, aber höchstens 3 Liquidationen je großem Wendepunkt – danach keine neuen Hebel-Tranchen bis zum nächsten.`,
    lline: `Strategie Lange Trendlinien: Linie (logarithmisch) durch die letzten zwei großen Tiefs bzw. Hochs (≈ 120 Tage links/rechts bestätigt). Berührt der Kurs die steigende Unterstützungslinie, wird alles gekauft; Stop ${SIM.llS} % unter der Linie; Verkauf an der langen Widerstandslinie${+SIM.llT > 0 ? ` oder ${SIM.llT} % unter dem Hoch` : ''}.`,
    tlr: `Strategie Trendlinien-Retest (Futures): Trendlinie durch zwei Wendepunkte (fallende Hochs für Long${SIM.tlD === 'both' ? ', steigende Tiefs für Short' : ''}). Bricht der Kurs sie, wird bis zu 10 Kerzen auf den Retest an der Linie gewartet, dann Einstieg mit knappem Stop ${f_(SIM.tlS)} % hinter dem Retest. Positionsgröße so, dass ein Stop ${f_(SIM.tlR)} % des Vermögens kostet (Hebel höchstens 5-fach). Ab ${f_(SIM.tlBE)} × Risiko Gewinn wandert der Stop auf den Einstieg; Gewinne in Tranchen (${{a: '⅓ bei 1R, ⅓ bei 2R', b: '½ bei 2R', c: '⅓ bei 1,5R, ⅓ bei 3R'}[SIM.tlTP] || SIM.tlTP}), Rest mit nachgezogenem Stop (${{swing: 'unter dem letzten Zwischentief', line: 'an der neuen Trendlinie', pct: '10 % unter dem Hoch'}[SIM.tlTr] || SIM.tlTr}). Gebühren, Schlupf und Finanzierung werden mitgerechnet.`,
    tlrs: `Strategie Trendlinien-Retest, hochskalieren (Futures): wie „voll“, aber der Einstieg am Retest nur mit einem Drittel der Größe. Steht der Stop auf Einstieg, wird bei +1R und +2R je ein weiteres Drittel aus dem Buchgewinn nachgelegt; der Stop wandert dabei mindestens auf den Einstand der Gesamtposition. Risiko pro Trade höchstens ${f_(SIM.tlR)} % (anfangs ein Drittel davon), Hebel höchstens 5-fach.`,
    tpyra: `Strategie Trend-Pyramide (Futures, Start ohne Hebel): Einstieg mit ${f_(SIM.pStake)} % des Geldes, wenn der Kurs über dem ${SIM.trN}er-Durchschnitt liegt und der Score ein Kaufsignal gibt; Stop ${f_(SIM.pStop)} % darunter. Liegt der Trade je ${f_(SIM.pAdd)} % im Plus, wird der Buchgewinn als Marge herausgezogen und damit nachgekauft (höchstens ${SIM.pMax}×) – die Position wird größer, der Hebel steigt, und der Stop rückt auf den Einstand der Gesamtposition. Nachgekauft wird nur, wenn der Stop sicher über dem Liquidationspreis liegt. Ausstieg bei Stop, Trendbruch (Kurs unter dem Durchschnitt) oder Verkaufssignal.
      Ehrlich gesagt: „Nie im Verlust“ gilt nur ohne Kurslücken – springt der Kurs unter den Stop, wird zum schlechteren Eröffnungskurs verkauft.`,
    short: `Strategie Short-Tranchen (Futures, Hebel ${L}×): Jedes Verkaufssignal eröffnet eine Short-Position über ${f_(SIM.lsT)} % des Budgets (zusammen höchstens ${f_(SIM.lsL + SIM.lsS)} %), jedes Kaufsignal deckt ${f_(SIM.lsC)} % davon ein. Short verdient an fallenden Kursen, verliert bei steigenden – Liquidation, wenn die Marge aufgebraucht ist.`,
    ls: `Strategie Long + Short (Futures, Hebel ${L}×): Kaufsignal = Long-Tranche (Budget ${f_(SIM.lsL)} %) und ${f_(SIM.lsC)} % der Shorts eindecken; Verkaufssignal = Short-Tranche (Budget ${f_(SIM.lsS)} %) und ${f_(SIM.lsC)} % der Longs schließen. Je Tranche ${f_(SIM.lsT)} % des Budgets, ${f_(100 - SIM.lsL - SIM.lsS)} % bleiben als Sicherheitsreserve. Ist ein Seitenbudget voll, wird nicht weiter nachgekauft.`,
    trendb: `Trendfolge mit Puffer: kaufen, wenn der Schlusskurs ${f_(SIM.trB)} % über dem ${SIM.trN}er-Durchschnitt liegt, verkaufen erst ${f_(SIM.trB)} % darunter – spart in Seitwärtsphasen viele Hin-und-her-Trades.`,
    cross: `Kreuzung zweier Durchschnitte: kaufen, wenn der ${SIM.trF}er-Durchschnitt über den ${SIM.trN}er steigt, verkaufen, wenn er darunter fällt – reagiert später, ist aber ruhiger.`,
    trends: `Trendfolge + Score (ohne Hebel): steigt der Kurs über den ${SIM.trN}er-Durchschnitt, ${f_(SIM.tsInit)} % des Geldes als Grundposition; im Aufwärtstrend kauft jedes Kaufsignal ${f_(SIM.tsAdd)} % des freien Geldes nach, jedes Verkaufssignal verkauft nur ${f_(SIM.tsPart)} % der Position; fällt der Kurs unter den Durchschnitt, wird alles verkauft.`,
    trend: `Trendfolge: Schlusskurs ${+SIM.trB > 0 ? f_(SIM.trB) + ' % ' : ''}über dem ${SIM.trN}er-Durchschnitt = alles kaufen, ${+SIM.trB > 0 ? f_(SIM.trB) + ' % ' : ''}darunter = alles verkaufen${+SIM.trB > 0 ? ' (der Puffer spart Hin-und-her-Trades)' : ''}. Ganz ohne Score – schlägt der Score diese einfache Regel nicht, bringt er wenig.`,
    rand: 'Messlatte Zufall: genauso viele Kauf- und Verkaufssignale wie der Score, aber an zufälligen Tagen, sonst gleiche Tranchen. Liegt der Score nicht klar über Zufall, hat er keinen echten Vorsprung.',
    dca: 'Messlatte Sparplan: jede Woche derselbe Betrag (Budget geteilt durch die Wochen bis heute), nie verkauft.',
    trendf: `Trendfolge + Filter: wie die Trendfolge (Schlusskurs über dem ${SIM.trN}er-Durchschnitt), aber gekauft wird nur, wenn „${esc(SIM.fInd)}“ in den letzten 5 Kerzen in der Kaufzone war (Teil-Score ≥ ${SIM.fTh}).${SIM.fMode === 'both' ? ' Zusätzlich wird verkauft, sobald der Filter in der Verkaufszone ist.' : ' Verkauft wird wie bei der Trendfolge.'} Welcher Filter am besten passt, sucht die Rangliste nur im Lernzeitraum aus ${FILTER_CANDS.length} Kandidaten – die Prüfung zeigt, ob er wirklich hilft.`,
    sbtx: `Score kaufen, Trend verkaufen: Gekauft wird bei Score-Kaufsignalen in Tranchen (auch im Abwärtstrend, also nah am Tief). Verkauft wird nicht nach Score, sondern erst, wenn der Kurs von oben unter den ${SIM.trN}er-Durchschnitt fällt${+SIM.trB ? ' (Puffer ' + f_(SIM.trB) + ' %)' : ''} – dann alles. So laufen Gewinne im Aufwärtstrend weiter.`,
    dcaw: `Sparplan nach Score: Jede Woche wird gekauft, der Betrag hängt vom Score ab – bei Score 50 der normale Sparplan-Betrag, je ${f_(SIM.dwK)} Punkte tiefer (Kaufzone) einmal mehr (höchstens ×${f_(SIM.dwMax)}), in der Verkaufszone weniger bis gar nichts. Es wird nur gekauft, nie verkauft. Ist das Geld vorzeitig aufgebraucht, endet der Sparplan.`,
    dual: `Doppel-Szenario: Sobald ein Chartmuster erkennbar ist (seine Wendepunkte stehen fest), aber noch nicht ausgebrochen ist, werden Long und Short gleichzeitig eröffnet (je die Hälfte von ${f_(SIM.dsS)} % des Bargelds${+SIM.dsL > 1 ? ', Hebel ' + SIM.dsL : ''}). Beim Ausbruch wird die falsche Seite geschlossen.${+SIM.dsRt ? ' Kommt der Kurs danach an die Ausbruchslinie zurück und hält (Retest), wird die richtige Seite einmal verdoppelt.' : ''} Ausstieg am Kursziel des Musters, beim Gegenausbruch (andere Seite des Musters) oder nach 3 × Musterlänge.${SIM.dsF === 'good' ? ' Nur Mustertypen, die bis dahin in mindestens 55 % der Fälle (ab 5 Fällen) richtig lagen – gezählt nur, was damals schon feststand.' : ''}`,
    cyc: `Zyklus-Stufen: Maßstab sind die bisherigen großen Bitcoin-Zyklen – wie tief der Kurs vom Allzeithoch bis zum Zyklustief fiel und wie weit er danach bis zum nächsten Hoch stieg (${{trend: 'Trend der bisherigen Zyklen fortgeschrieben', avg: 'Durchschnitt', last: 'nur der letzte Zyklus'}[SIM.cyM] || SIM.cyM}; je Zeitpunkt nur Zyklen, die damals schon abgeschlossen waren). Gekauft wird bei 25, 50, 75 und 100 % des erwarteten Einbruchs, jede Stufe ${f_(SIM.cyG)}× so groß wie die vorige. Steigt der Kurs vom Zyklustief, wird gestaffelt verkauft: bei 50, 75, 100 und 125 % des Wegs zum erwarteten Hoch je 10, 20, 30 und 40 % des Bestands – unten wenig, oben mehr.${+SIM.cyS ? ` Zu Beginn kommen ${f_(SIM.cyS)} % sofort in Bitcoin.` : ''} Ohne Score.`,
    grid: `Grid-Trading: Um den Startkurs liegen je ${f_(SIM.gN)} Stufen nach oben und unten, Abstand ${f_(SIM.gStep)} %. Zu Beginn ist die Hälfte des Geldes in Bitcoin. Fällt der Kurs eine Stufe, wird eine Scheibe gekauft, steigt er eine Stufe, wird eine verkauft – so verdient die Strategie an jedem Hin und Her. ${SIM.gRe === 'no' ? 'Verlässt der Kurs das Grid, bleibt es stehen (ganz in Bitcoin oder ganz in Bargeld).' : 'Verlässt der Kurs das Grid, wird es neu um den aktuellen Kurs gelegt (wieder halb/halb).'} Gerechnet wird mit Schlusskursen, Bewegungen innerhalb einer Kerze zählen nicht. Mit Trendfilter: unter dem Durchschnitt wird alles verkauft und pausiert. Schwäche: im Crash kauft sie bis ganz unten nach, in einer Rally verkauft sie früh.`,
    rebal: `Rebalancing: ${f_(SIM.rbW)} % des Geldes in Bitcoin, der Rest bleibt Bargeld. Weicht der Bitcoin-Anteil um mehr als ${f_(SIM.rbB)} Prozentpunkte ab, wird zurückgetauscht – nach Anstiegen wird also automatisch verkauft, nach Rückgängen gekauft. Ganz ohne Score.`,
    volt: `Schwankungs-Steuerung: Investiert wird der Anteil „Ziel-Schwankung ${f_(SIM.vtT)} % ÷ gemessene Schwankung der letzten ${SIM.vtN} Kerzen“ (höchstens 100 %). Ist der Markt ruhig, ist man voll dabei; wird er hektisch, nur noch teilweise.${SIM.tf ? ' Mit Trendfilter: unter dem Durchschnitt 0 %.' : ''} Gehandelt wird erst ab 10 Prozentpunkten Abweichung.`,
    dpyra: `Tief-Pyramide: Erster Kauf erst, wenn der Kurs ${f_(SIM.dEnt)} % unter dem Allzeithoch liegt (${f_(SIM.dT)} % des Budgets). Jeder weitere Rückgang um ${f_(SIM.dStep)} % unter den letzten Kauf kauft das ${f_(SIM.dGrow)}-Fache nach – ohne Hebel, aus dem Bargeld. Auf dem Weg nach oben: nach einem Rücksetzer von ${f_(SIM.dRb)} % unter ein neues Hoch, der wieder dreht, wird Buchgewinn als Marge herausgezogen und nachgekauft. Der Hebel steigt nur mit dem Gewinn (+20 % → 1,5×, +40 % → 2×, … höchstens ${f_(SIM.dLev)}×); der Stop liegt dann auf dem Einstand der ganzen Position und muss über dem Liquidationspreis liegen, sonst wird nicht nachgekauft. Ausstieg am Stop, am alten Allzeithoch oder bei einem starken Verkaufssignal.
      Ehrlich gesagt: Bis −${f_(SIM.dEnt)} % kommt es nur in großen Bärenmärkten – es gibt wenige Trades, und ohne neuen Absturz liegt das Geld lange als Bargeld.`,
    hedge: `Absicherung: Die Bitcoin werden gehalten. ${(SIM.hTrig || 'sig') === 'trend' ? `Schließt der Kurs unter dem ${SIM.trN}er-Durchschnitt, wird ein Short ohne Hebel über ${f_(SIM.hPct)} % des Bestands eröffnet (die Bitcoin dienen als Sicherheit), über dem Durchschnitt wieder geschlossen.` : `Bei einem Verkaufssignal${SIM.hTrig === 'both' ? ' oder Schluss unter dem ' + SIM.trN + 'er-Durchschnitt' : ''} wird ein Short ohne Hebel über ${f_(SIM.hPct)} % des Bestands eröffnet (die Bitcoin dienen als Sicherheit), beim nächsten Kaufsignal${SIM.hTrig === 'both' ? ' bzw. Schluss über dem Durchschnitt' : ''} geschlossen.`} Gewinne des Shorts werden in Bitcoin umgewandelt, Verluste durch Verkauf von Bitcoin bezahlt.
      Steuer: Short-Gewinne sind Termingeschäfte (Abgeltungsteuer). Werden Verluste mit Bitcoin bezahlt, ist das ein Verkauf (innerhalb eines Jahres steuerpflichtig) – <b>steuerlich nicht geklärt</b>, hier vereinfacht so gerechnet.`,
    combo: `Kombi: Die Marktphase kommt aus dem ${SIM.trN}er-Durchschnitt und seiner Steigung. <b>Aufwärts</b> ${SIM.kU === 'pyr' ? `halten und nach jedem Rücksetzer von ${f_(SIM.dRb)} %, der wieder dreht, Buchgewinn als Marge herausziehen und nachkaufen (Hebel wächst nur mit dem Gewinn, höchstens ${f_(SIM.dLev)}×, Stop auf Einstand)` : 'voll investiert halten'}.
      <b>Seitwärts</b> kaufen und verkaufen nach Score-Signalen – der Score kommt nur aus den Top-Indikatoren (Indikatoren, die bis dahin nicht klar über 50 % trafen, zählen 0 %)${+SIM.kTp ? ', die Schwellen aus der Wendepunkt-Analyse (nur Wendepunkte, die beim Start schon feststanden)' : ''}.
      <b>Abwärts</b> ${{hedge: `die Bitcoin behalten und ${f_(SIM.hPct)} % per Short absichern (Short-Gewinn wird wieder BTC)`, cash: 'alles verkaufen, Bargeld', short: 'alles verkaufen und short gehen'}[SIM.kD]}. Das Crash-Netz läuft immer mit.
      ${kTh0 ? `Schwellen heute aus Wendepunkten: kaufen ab Score ≤ ${100 - kTh0.bStart}, verkaufen ab ≥ ${100 - kTh0.sStart}${kTh0.tTurn ? ', mit Bestätigung' : ''}. ` : ''}${zTopArr() || wmode === 'top' ? '' : 'Score aus Top-Indikatoren nur mit Quelle „Zeitrahmen“ – sonst normaler Score. '}
      Ehrlich gesagt: viele Stellschrauben – entscheidend ist das Ergebnis in den Prüffenstern der Rangliste, nicht im Rückblick.`,
    phase: `Phasen: Aus dem ${SIM.trN}er-Durchschnitt und seiner Steigung (20 Kerzen) wird die Marktphase bestimmt – aufwärts (Kurs und Durchschnitt steigen), abwärts (beide fallen) oder seitwärts. Verhalten: aufwärts ${{hold: 'halten', sig: 'Score-Signale', cash: 'Bargeld'}[SIM.phU]}, seitwärts ${{hold: 'halten', sig: 'Score-Signale', cash: 'Bargeld'}[SIM.phS]}, abwärts ${{hold: 'halten', sig: 'Score-Signale', cash: 'Bargeld', short: 'Short'}[SIM.phD]}. Die Rangliste sucht die beste Kombination nur im Lernzeitraum. Die Phase ist als Hintergrundfarbe im Chart zu sehen (grün/grau/rot).`}[SIM.strat || 'tranche'] || '';
 const fTxt = ((SIM.bBase !== 'start' || SIM.bGrow > 1) && /^(tranche|dauer|ls|rand)$/.test(st) ? ` Tranchengröße: ${{start: 'vom Startkapital', equity: 'vom aktuellen Gesamtvermögen (wächst mit dem Depot – Gewinne und Verluste werden größer)', cash: 'vom freien Bargeld (wird kleiner, je mehr schon investiert ist)'}[SIM.bBase || 'start']}${SIM.bGrow > 1 ? `; jede weitere Tranche unter dem letzten Kaufpreis ${f_(SIM.bGrow)}-mal so groß, begrenzt durch das vorhandene Geld` : ''}.` : '') + (SIM.cn && !/^(dca|hold|rand)$/.test(st) ? ` Crash-Netz an: ${f_(SIM.cnBud)} % des Kapitals liegen als 5 Kauf-Stufen ${f_(SIM.cnK)}, ${f_(2 * SIM.cnK)}, … ${f_(5 * SIM.cnK)} × ATR unter dem Hoch der letzten 10 Kerzen, jede Stufe ${f_(SIM.cnF)}-mal so groß wie die vorige; ${SIM.cnX === 'h' ? 'gehalten bis zum nächsten Verkaufssignal' : 'verkauft, wenn ' + f_(SIM.cnR) + ' % des Absturzes aufgeholt sind'}. Griff ${R.cnN || 0}×. Kein Stop-Loss – bei einem echten Absturz bleibt die Position liegen.` : '') + (SIM.re > 0 && /^(tranche|dauer|ls|trends|rand)$/.test(st) ? ` Wiedereinstieg an: liegt der Kurs nach einem Verkauf ${f_(SIM.re)} %, ${f_(2 * SIM.re)} %, … über dem Verkaufspreis, werden je Stufe ${f_(SIM.reAmt)} % des Geldes zurückgekauft; der Abstand verstärkt außerdem die Kaufsignale. Vorsicht: Das läuft dem Kurs hinterher und kann am Ende eines Anstiegs ins Hoch kaufen.` : '') + (BASES.has(st) ? '' : (SIM.tf ? ` Trendfilter an: neue Longs nur über, Shorts nur unter dem ${SIM.trN}er-Durchschnitt; kreuzt der Kurs ihn, wird die Gegenrichtung geschlossen.` : '') +
    (SIM.fr > 0 && /^(pyra|tpyra)$/.test(st) ? ` Fixrisiko: Positionsgröße so, dass ein Stop höchstens ${f_(SIM.fr)} % des Vermögens kostet (begrenzt durch das freie Geld).` : '') +
    (goalBTC() ? ' Ziel BTC: Ergebnis, Rangliste und Suche messen die Anzahl Bitcoin – Kaufen & Halten ist die Nulllinie.' : '') +
    (SIM.crv > 0 ? ` Einstieg nur bei Chance/Risiko ≥ ${f_(SIM.crv)} (Ziel: letztes großes Hoch bzw. Tief, Risiko: Abstand zum Stop) – ${R.crvSkip} Einstiege deshalb ausgelassen.` : ''));
  $('simnote').innerHTML = `${stTxt}${fTxt} ${prodTxt} Ausführung zum Schlusskurs der Signal-Kerze.
    Steuern nur grob geschätzt – keine Steuerberatung. Die Einstellungen des Scores wurden mit Wissen über die Vergangenheit kalibriert, daher wirkt der Backtest eher zu gut.`;
  const show_ = rows.slice().reverse().slice(0, 300);
  $('trades').innerHTML = show_.length ? `<tr><th>Datum</th><th>Aktion</th><th>Preis</th><th>Betrag</th><th>Ergebnis</th></tr>` + show_.map(r =>
    `<tr><td>${fmtTrade(r[0])}</td><td class="${/^(Kauf|Sparplan|Nachkauf|Eindecken)/.test(r[1]) ? 'up' : 'dn'}">${esc(r[1])}</td><td>${r[2] == null ? '' : price(r[2])}</td>
     <td>${money(r[3])}</td><td>${r[4] == null ? '' : `<b class="${r[4] >= 0 ? 'up' : 'dn'}">${pct(r[4])}</b>`}<br><small>${esc(r[5])}</small></td></tr>`).join('')
    : '<tr><td>Keine Signale im gewählten Zeitraum.</td></tr>';
  renderRank(); try { tpRender(); } catch (e) {}
}

// ---------------- Ranglisten: welche Strategie hätte am besten funktioniert?
// Fair gerechnet als „Walk-forward“: Die Daten werden in 4 aufeinanderfolgende Prüffenster geteilt (40–55 %, 55–70 %,
// 70–85 %, 85–100 % der Historie). Für jedes Fenster wird jede Strategie NUR mit den Daten davor optimiert (Lernzeitraum)
// und dann im Fenster geprüft. Die Prüffenster werden aneinandergehängt: Das ist das ehrliche Ergebnis ohne Rückblick.
// „+“ = dieselbe Strategie mit Trendfilter
// Kandidaten für den Bestätigungs-Filter: beständig gute Indikatoren mit vielen Fällen (Tages-, 4-Std- und Wochenchart)
const FILTER_CANDS = ['Bodenbildung', 'Coinbase-Prämie', 'Stablecoin-Menge', 'Börsen-Nettozufluss', 'COT: Vermögensverwalter', 'Kerzenmuster', 'Marktstruktur', 'OBV-Divergenz', 'TD Sequential', 'Unterstützung/Widerstand'];
// v60: kein Hebel in der Rangliste (Pyramiden, Short-Tranchen, Trendlinien-Retest, Liquiditätslücke bleiben in der Simulation wählbar)
const RANK_S = ['hhhl', 'trendx', 'trendxn', 'trendxs', 'anti', 'trendf', 'combo', 'tranche', 'tranche+', 'hedge', 'hedge+', 'phase', 'sbtx', 'dcaw', 'cyc', 'grid', 'grid+', 'rebal', 'volt', 'volt+', 'trends', 'cross', 'trend', 'rand', 'dca', 'cashrf', 'hold'];
const RANK_COL = {r200t: '#f59e0b', tilt: '#4ade80', r200: '#facc15', sma200: '#fbbf24', kiss: '#a3e635', rtest: '#22d3ee', mrat: '#38bdf8', mrat20: '#0ea5e9', cfm2: '#f0abfc', cfm3: '#c026d3', cashrf: '#cbd5e1', mix: '#fde047', mixd: '#facc15', mixk: '#fb7185', hhhl: '#60a5fa', trendxn: '#34d399', lgap: '#14b8a6', lgapm: '#0d9488', lgapb: '#f59e0b', lgapu: '#d97706', trendx: '#10b981', trendxs: '#059669', anti: '#eab308', antis: '#ef4444', antil: '#f97316', lline: '#6366f1', tlr: '#0ea5e9', tlrs: '#a855f7', rot: '#06b6d4', carry: '#d946ef', phw: '#f43f5e', tranche: '#22c55e', dauer: '#38bdf8', pyra: '#c084fc', tpyra: '#e879f9', dpyra: '#f472b6', combo: '#fb923c', trendf: '#2dd4bf', rebal: '#93c5fd', grid: '#a78bfa', cyc: '#f97316', dual: '#14b8a6', sbtx: '#84cc16', dcaw: '#e5e7eb', volt: '#fde047', hedge: '#facc15', phase: '#818cf8', trendb: '#2dd4bf', trends: '#a3e635', cross: '#fb7185', short: '#ef4444', ls: '#f59e0b', trend: '#94a3b8', rand: '#64748b', dca: '#cbd5e1', hold: '#e2e8f0'};
const sBase = st => st.replace('+', '').replace(/V$/, ''), sFlt = st => st.endsWith('+');
const sName = st => (STRATS[st.replace('+', '')] || STRATS[sBase(st)]) + (sFlt(st) ? ' + Trendfilter' : '');
const sCol = st => RANK_COL[sBase(st)];
const FOLDS = [0.4, 0.55, 0.7, 0.85, 1];
const NSEED = 5;
// Kleine Suchgitter je Strategie: ['tr', Feld] = Signal-Einstellung, ['sp', Feld] = Simulations-Einstellung, ['lev'] = Hebel
const RANK_GRID = {
  cashrf: [],
  lgap: [['sp', 'gpR', [1, 2, 5]], ['sp', 'gpT', [0.2, 0.3, 0.45]], ['sp', 'gpW', [100, 200]], ['sp', 'gpF', [1, 0]], ['sp', 'gpH', [10, 30]]],
  lgapm: [['sp', 'gpR', [1, 2, 5]], ['sp', 'gpT', [0.2, 0.3, 0.45]], ['sp', 'gpW', [100, 200]], ['sp', 'gpF', [1, 0]], ['sp', 'gpH', [10, 30]]],
  lgapb: [['sp', 'gpR', [1, 2, 5]], ['sp', 'gpT', [0.2, 0.3, 0.45]], ['sp', 'gpW', [100, 200]], ['sp', 'gpF', [1, 0]], ['sp', 'gpL', [0, 1]]],
  lgapu: [['sp', 'gpR', [1, 2, 5]], ['sp', 'gpT', [0.2, 0.3, 0.45]], ['sp', 'gpW', [100, 200]], ['sp', 'gpF', [1, 0]]],
  hhhl: [['sp', 'hhN', [3, 5, 10]], ['sp', 'hhB', [0.5, 1, 3]], ['sp', 'hhH', [0, 1]]],
  trendxn: [['sp', 'trN', [50, 100, 200]], ['sp', 'wF', [1, 0]], ['sp', 'stg', [3, 1]], ['sp', 'vtT', [0, 60, 90]], ['sp', 'rpB', [0, 1]], ['sp', 'txH', [0, 1]]],
  trendx: [['sp', 'trN', [50, 100, 200]], ['sp', 'wF', [1, 0]], ['sp', 'stg', [3, 1]], ['sp', 'vtT', [0, 60, 90]], ['sp', 'cyA', [0, 1]], ['sp', 'rpB', [0, 1]], ['sp', 'txH', [0, 1]]],
  trendxs: [['sp', 'trN', [50, 100, 200]], ['sp', 'wF', [1, 0]], ['sp', 'stg', [3, 1]], ['sp', 'vtT', [0, 60, 90]], ['sp', 'cyA', [0, 1]]],
  anti: [['sp', 'anSt', [0.5, 1]], ['sp', 'anTr', [0.2, 0.25, 0.34]]],
  antis: [['sp', 'anSt', [0.5, 1]], ['sp', 'anTr', [0.2, 0.25, 0.34]], ['sp', 'anSh', [4, 5]], ['sp', 'anM', [5, 10]]],
  antil: [['sp', 'anSt', [0.5, 1]], ['sp', 'anTr', [0.2, 0.25, 0.34]], ['sp', 'anSh', [4, 5]], ['sp', 'anM', [5, 10]]],
  lline: [['sp', 'llS', [3, 5, 10]], ['sp', 'llT', [0, 25, 40]]],
  tlr: [['sp', 'tlD', ['long', 'both']], ['sp', 'tlS', [0.5, 1, 2]], ['sp', 'tlR', [1, 2, 5]], ['sp', 'tlBE', [1, 1.5]], ['sp', 'tlTP', ['a', 'b', 'c']], ['sp', 'tlTr', ['swing', 'line', 'pct']]],
  tlrs: [['sp', 'tlD', ['long', 'both']], ['sp', 'tlS', [0.5, 1, 2]], ['sp', 'tlR', [1, 2, 5]], ['sp', 'tlBE', [1, 1.5]], ['sp', 'tlTP', ['a', 'b', 'c']], ['sp', 'tlTr', ['swing', 'line', 'pct']]],
  tranche: [['sp', 'sTp', [0, 1]], ['tr', 'bStart', [60, 70, 80, 90]], ['tr', 'sStart', [10, 20, 30, 40]], ['tr', 'tTurn', [0, 3, 8]], ['tr', 'sTrail', [0, 10, 20]]],
  dauer: [['sp', 'dPct', [3, 5, 10, 20]], ['tr', 'bStart', [60, 70, 80, 90]], ['tr', 'sStart', [10, 20, 30, 40]]],
  pyra: [['sp', 'pStop', [2, 4, 8]], ['sp', 'pAdd', [10, 20, 40]], ['sp', 'pRet', [10, 30]], ['lev', null, [2, 3]], ['sp', 'crv', [0, 2]]],
  tpyra: [['sp', 'pStop', [2, 4, 8]], ['sp', 'pAdd', [5, 10, 20]], ['sp', 'pMax', [1, 3]], ['sp', 'trN', [50, 100, 200]], ['sp', 'crv', [0, 2]], ['tr', 'bStart', [60, 70, 80]]],
  short: [['sp', 'sTp', [0, 1]], ['sp', 'lsT', [2, 5, 10]], ['sp', 'lsC', [50, 100]], ['lev', null, [1, 2, 3]], ['tr', 'sStart', [10, 20, 30, 40]], ['tr', 'bStart', [60, 70, 80]], ['sp', 'crv', [0, 2]]],
  ls: [['sp', 'lsT', [2, 5, 10]], ['sp', 'lsC', [50, 100]], ['lev', null, [1, 2, 3]], ['tr', 'sStart', [10, 20, 30, 40]], ['tr', 'bStart', [60, 70, 80]], ['sp', 'crv', [0, 2]]],
  dpyra: [['sp', 'dEnt', [30, 50, 70]], ['sp', 'dStep', [10, 20, 30]], ['sp', 'dGrow', [1, 1.5, 2]], ['sp', 'dT', [5, 10, 20]], ['sp', 'dRb', [5, 8, 12]], ['sp', 'dLev', [1, 2, 3]]],
  hedge: [['sp', 'sTp', [0, 1]], ['sp', 'hTrig', ['sig', 'trend', 'both']], ['sp', 'trN', [50, 100, 200]], ['sp', 'hPct', [50, 100]], ['tr', 'sStart', [10, 20, 30, 40]], ['tr', 'bStart', [60, 70, 80]], ['tr', 'tTurn', [0, 3, 8]]],
  // v56: Kombi vereinfacht – weniger Stellschrauben (ohne Top-Indikator-Auswahl, Crash-Netz-Feinheiten und Nachkauf-Abstand), weniger Rückblick
  combo: [['sp', 'trN', [100, 200]], ['sp', 'kU', ['hold', 'pyr']], ['sp', 'kD', ['hedge', 'cash', 'short']], ['sp', 'kTp', [1, 0]]],
  phase: [['sp', 'sTp', [0, 1]], ['sp', 'trN', [50, 100, 200]], ['sp', 'phU', ['hold', 'sig']], ['sp', 'phS', ['sig', 'cash', 'hold']], ['sp', 'phD', ['cash', 'sig', 'short']], ['tr', 'bStart', [60, 70, 80]]],
  trend: [['sp', 'trN', [50, 100, 200]], ['sp', 'trB', [0, 1, 2, 4]]],
  trendf: [['sp', 'fInd', FILTER_CANDS], ['sp', 'trN', [50, 100, 200]], ['sp', 'fTh', [55, 65]], ['sp', 'fMode', ['in', 'both']], ['sp', 'trB', [0, 2]]], rebal: [['sp', 'rbW', [30, 50, 70]], ['sp', 'rbB', [5, 10, 20]]],
  sbtx: [['sp', 'trN', [50, 100, 200]], ['sp', 'trB', [0, 2]], ['tr', 'bStart', [60, 70, 80]], ['tr', 'tTurn', [0, 3]]],
  dcaw: [['sp', 'dwK', [10, 20, 40]], ['sp', 'dwMax', [2, 3, 5]]],
  dual: [['sp', 'dsF', ['all', 'good']], ['sp', 'dsRt', [1, 0]], ['sp', 'dsS', [30, 60, 100]], ['sp', 'dsL', [1, 2]]],
  cyc: [['sp', 'cyM', ['trend', 'avg', 'last']], ['sp', 'cyG', [1, 2, 3]], ['sp', 'cyS', [0, 50]]],
  grid: [['sp', 'gStep', [2, 4, 8, 15]], ['sp', 'gN', [5, 10, 20]], ['sp', 'gRe', ['yes', 'no']]],
  volt: [['sp', 'vtT', [30, 60, 90]], ['sp', 'vtN', [20, 60]]], trendb: [['sp', 'trN', [50, 100, 200]], ['sp', 'trB', [1, 2, 4]]],
  trends: [['sp', 'trN', [50, 100, 200]], ['sp', 'tsAdd', [10, 25]], ['sp', 'tsPart', [25, 50]], ['sp', 're', [0, 10, 20]]],
  cross: [['sp', 'trF', [20, 50]], ['sp', 'trN', [100, 200]]], rand: [], dca: [], hold: []};
// Wiedereinstiegs-Regel wird bei diesen Strategien mitgetestet (0 = aus)
['tranche', 'dauer', 'ls'].forEach(k => RANK_GRID[k].push(['sp', 're', [0, 10, 20]]));
['tranche', 'ls'].forEach(k => RANK_GRID[k].push(['sp', 'bBase', ['start', 'equity', 'cash']], ['sp', 'bGrow', [1, 1.5]]));
RANK_GRID.dauer.push(['sp', 'bGrow', [1, 1.5]]);
['pyra', 'tpyra'].forEach(k => RANK_GRID[k].push(['sp', 'fr', [0, 1, 2]]));
// Crash-Netz bei allen eigenen Strategien mittesten (aus / Rückprall / Halten)
Object.keys(RANK_GRID).filter(k => !/^(dca|hold|rand|combo|rebal|volt|trend|grid|cyc|dual|dcaw|sbtx|tlr|tlrs|trendx|trendxs|anti|antis|antil|lline|lgap|lgapm|lgapb|lgapu|trendxn|hhhl)$/.test(k)).forEach(k => RANK_GRID[k].push(['sp', 'cn', [0, 1]], ['sp', 'cnX', ['b', 'h']], ['sp', 'cnK', [2, 3, 4]]));
let COMBO_Z0 = null;      // normaler Score – für die Kombi-Variante „ohne Top-Indikatoren“
function runCfg(c, Z, a, b, st, cfg, seed){
  const P = Object.assign({}, SIM, {tf: sFlt(st), crv: 0, re: 0, cn: 0, sTp: 0, bBase: 'start', bGrow: 1, noSell: false}, cfg.sp, {strat: sBase(st), seed: seed || 1}); if (cfg.lev) P.lev = cfg.lev;
  if (P.strat === 'combo' && +P.kTop === 0 && COMBO_Z0 && COMBO_Z0.length === Z.length) Z = COMBO_Z0;
  return withTR(Object.assign({}, TR, cfg.tr, {bSize: Math.round(1000 / nBOf(Object.assign({}, TR, cfg.tr))) / 10, bMode: 'pct', sMode: 'pct'}), () => simCore(c, Z, a, b, P));
}
// Kennzahl der Suche: Gewinn in % – oder bei „Ziel BTC“ der Zuwachs an Bitcoin gegenüber Kaufen & Halten (Nulllinie)
const goalBTC = () => SIM.goal === 'btc';
const retOf = r => goalBTC() ? (r.after / Math.max(1e-9, r.hold) - 1) * 100 : (r.after / SIM.budget - 1) * 100;
// Eine Runde Koordinaten-Suche im Lernzeitraum [a, b]
// kurze Pause, damit das Handy zwischendurch Eingaben verarbeiten kann (höchstens alle ~25 ms)
let yT = 0; const yieldUI = () => { const t = performance.now(); if (t - yT < 25) return null; return new Promise(r => setTimeout(() => { yT = performance.now(); r(); }, 0)); };
async function fitCfg(c, Z, a, b, st, base){
  if (st === 'rand' && base) return base;          // Zufall bekommt die Einstellungen der Tranchen (gleich viele Signale)
  let cfg = {tr: {}, sp: {}, lev: null}, bestV = retOf(runCfg(c, Z, a, b, st, cfg));
  const grid = (RANK_GRID[sBase(st)] || []).concat(sFlt(st) ? [['sp', 'trN', [100, 200]]] : []);
  for (const [kind, k, vals] of grid) for (const x of vals) {
    const y = yieldUI(); if (y) await y;
    const t = {tr: Object.assign({}, cfg.tr), sp: Object.assign({}, cfg.sp), lev: cfg.lev};
    if (kind === 'lev') t.lev = x; else t[kind][k] = x;
    // Crash-Netz nur als Zusatz: handelt die Strategie selbst gar nicht, darf das Netz allein sie nicht „gewinnen“ lassen
    const R = runCfg(c, Z, a, b, st, t), v = +t.sp.cn > 0 && !R.nOwn ? -Infinity : retOf(R); if (v > bestV + 0.01) { bestV = v; cfg = t; } }
  return cfg;
}
// Eine Strategie komplett: Walk-forward über alle Fenster; liefert Kennzahlen und eine Wertkurve (100 = Start)
// Hinweis, wenn eine Strategie selbst nicht gehandelt hat (Zahlen stammen dann nur vom Crash-Netz oder es gab gar keinen Trade)
const rowFlag = r => EXTRA.has(sBase(r.st)) ? '' : r.trades < 0.5 && !BASES.has(sBase(r.st)) ? 'kein Trade' : r.own != null && r.own < 0.5 && r.trades >= 0.5 ? 'nur Crash-Netz – Strategie selbst hat nicht gehandelt' : '';
// Gleiche Ergebnisse bei verschiedenen Strategien finden (gleicher Ertrag, gleiche Trades, gleiche Trefferquote)
function dupGroups(rows){ const m = new Map();
  rows.forEach(r => { if (r.trades < 0.5) return; const k = [r.oos.toFixed(2), r.trades.toFixed(1), r.hit == null ? '-' : r.hit.toFixed(1), r.dd.toFixed(2)].join('|'); if (!m.has(k)) m.set(k, []); m.get(k).push(r); });
  return [...m.values()].filter(g => g.length > 1); }
async function rankStrat(c, Z, st, i0, tranCfgs){
  const n1 = c.length - 1, idx = FOLDS.map(f => i0 + Math.floor((n1 - i0) * f));
  const seeds = st === 'rand' ? NSEED : 1, curve = new Array(c.length).fill(null), cfgs = [];
  let liqN = 0, minEq = Infinity, bustAt = null, fac70 = 1, own = 0, fac = 1, sumR = 0, maxDD = 0, trades = 0, cost = 0, win = 0, nf = 0, isEnd = 1, sW = 0, nW = 0, sL = 0, nL = 0, inv = 0, cnS = 0;
  for (let k = 0; k + 1 < idx.length; k++) {
    const a = idx[k], b = idx[k + 1]; if (b - a < 20 || a - i0 < 60) continue;
    const cfg = await fitCfg(c, Z, i0, a, st, tranCfgs && tranCfgs[k]); cfgs[k] = cfg;
    if (k === 0 || !nf) {      // Lernzeitraum des ersten Fensters als Kurve (mit dessen Einstellungen, also mit Rückblick)
      const avgEq = new Array(c.length).fill(0); let last = 1;
      for (let s = 1; s <= seeds; s++) { const r = runCfg(c, Z, i0, a, st, cfg, s); for (let j = i0; j <= a; j++) avgEq[j] += (r.eq[j] ?? SIM.budget) / SIM.budget / seeds / (goalBTC() ? c[j][4] / c[i0][4] : 1); }
      for (let j = i0; j <= a; j++) curve[j] = avgEq[j] * 100; last = avgEq[a]; isEnd = last;
    }
    let r = 0, dd = 0, ntr = 0, cs = 0; const avgEq = new Array(c.length).fill(0);
    for (let s = 1; s <= seeds; s++) { const R = runCfg(c, Z, a, b, st, cfg, s);
      if (R.bust && !bustAt) bustAt = R.bust;
      liqN += R.rows.filter(x => x[1] === 'Liquidation').length / seeds; { let mn = Infinity; for (let j = a; j <= b; j++) if (R.eq[j] != null) mn = Math.min(mn, R.eq[j]); if (isFinite(mn)) minEq = Math.min(minEq, mn / SIM.budget * 100); }
      r += Math.max(-100, retOf(R)) / seeds; dd += Math.min(100, R.mdd) / seeds; ntr += R.nTr / seeds; own += (R.nOwn ?? R.nTr) / seeds; cs += (R.fees + (R.fund || 0)) / SIM.budget * 100 / seeds;
      sW += R.avgW * R.nW; nW += R.nW; sL += R.avgL * R.nL; nL += R.nL; inv += R.inv / seeds; cnS += (R.cnN || 0) / seeds;
      for (let j = a; j <= b; j++) avgEq[j] += (R.eq[j] ?? SIM.budget) / SIM.budget / seeds / (goalBTC() ? c[j][4] / c[a][4] : 1); }
    const hold = goalBTC() ? 0 : (c[b][4] / c[a][4] - 1) * 100;
    for (let j = a + 1; j <= b; j++) curve[j] = isEnd * fac * avgEq[j] * 100;
    fac *= 1 + r / 100; if (FOLDS[k] >= 0.7 - 1e-9) fac70 *= 1 + r / 100; sumR += r; maxDD = Math.max(maxDD, dd); trades += ntr; cost += cs; nf++; if (r > hold) win++;
  }
  if (!nf) return null;
  const lastCfg = cfgs.filter(Boolean).pop() || null;
  return {st, oos: (fac - 1) * 100, avg: sumR / nf, dd: maxDD, trades, cost: cost / nf, win, nf, curve, cfgs, split: c[idx[0]][0],
    pay: nL && nW ? (sW / nW) / (sL / nL) : null, hit: nW + nL ? nW / (nW + nL) * 100 : null, inv: inv / nf, cfg: lastCfg, cn: cnS, own, bust: bustAt, oos70: (fac70 - 1) * 100, liqN, minEq: isFinite(minEq) ? minEq : null};
}
// Alle Strategien für einen Coin, in kleinen Schritten (damit die Seite bedienbar bleibt)
async function rankCoin(c, Z, onStep){
  const i0 = Z.findIndex(v => v != null); if (i0 < 0 || c.length - i0 < 300) return null;
  const out = []; let tranCfgs = null;
  for (const st of RANK_S) {
    if (onStep) onStep(st); await new Promise(r => setTimeout(r, 0));
    let Zs = Z; if (st === 'combo') { COMBO_Z0 = Z; const zt = zTopArr(); if (zt && zt.length === Z.length) Zs = zt; }
    const R = await rankStrat(c, Zs, st, i0, tranCfgs); if (!R) continue;
    if (st === 'tranche') tranCfgs = R.cfgs;
    out.push(R);
    // v59: dieselbe Strategie mit Zyklus-Verstärker im Score – zum direkten Vergleich mit/ohne
    if (st === 'tranche' || st === 'combo') { await new Promise(r => setTimeout(r, 0)); const Zv = cycAmp(c, Zs), RV = await rankStrat(c, Zv, st, i0, st === 'tranche' ? R.cfgs : null);
      if (RV) { RV.st = st + 'V'; RV.cfg = Object.assign({}, RV.cfg || {}, {sp: Object.assign({}, (RV.cfg || {}).sp || {}, {cyS: 1})}); out.push(RV); } }
  }
  return out.length ? out : null;
}
const pc1 = v => { if (v == null || !isFinite(v)) return '–'; const r = Math.round(v) || 0; return `<b class="${r >= 0 ? 'up' : 'dn'}">${r > 0 ? '+' : r < 0 ? '−' : '±'}${Math.abs(r).toLocaleString('de-DE')} %</b>`; };
const ratio = r => r.dd > 0.5 ? (r.oos / r.dd).toFixed(1).replace('.', ',') : '–';
const f1 = v => v == null || !isFinite(v) ? '–' : v.toFixed(1).replace('.', ',');
let rankSort = store('rankSort') || 'oos';
// Tabellen fürs Handy: jede Zelle bekommt die Spaltenüberschrift als Beschriftung, CSS macht daraus Karten
new MutationObserver(() => document.querySelectorAll('#rank1 table.rk1:not(.cards)').forEach(cardify)).observe(document.getElementById('rank1'), {childList: true, subtree: true});
function cardify(tb){ if (!tb) return; tb.classList.add('cards'); const hr = [...tb.querySelectorAll('tr')].find(r => r.querySelector('th')); if (!hr) return;
  const H = [...hr.children].map(th => (th.textContent || '').replace(/[▲▼]/g, '').trim());
  tb.querySelectorAll('tr').forEach(r => { if (r === hr) return; let k = 0; [...r.children].forEach(td => { const cs = +td.getAttribute('colspan') || 1;
    if (cs > 1) td.classList.add('full'); else if (H[k]) td.dataset.l = H[k]; k += cs; }); }); }
document.addEventListener('rankdrawn', () => document.querySelectorAll('table.rk1').forEach(cardify));
// ---------------- Bericht für Claude: alles Wichtige als Text
let PAIRS_TXT = '';
function srcStatusTxt(){ const st = D.srcstat || {}; const k = Object.keys(st); if (!k.length) return 'Quellen-Status: (erst ab Version 38 nach dem nächsten GitHub-Lauf)';
  return 'Datenquellen beim letzten GitHub-Lauf:\n' + k.map(x => `- ${x}: ${st[x]}`).join('\n'); }
function reportText(full, part){
  const L = [], p1 = v => v == null || !isFinite(v) ? '–' : (Math.round(v * 10) / 10).toString().replace('.', ',');
  const now = new Date();
  if (!part) {
  L.push(`# Krypto-Dashboard Bericht (${full ? 'vollständig' : 'kurz'})`);
  L.push(`Seite: Version 68 · Daten berechnet: ${(() => { try { const u = D.updated, d = new Date(typeof u === 'number' && u < 1e12 ? u * 1000 : u); return isNaN(d) ? u : d.toLocaleString('de-DE'); } catch (e) { return '?'; } })()} · Bericht: ${now.toLocaleString('de-DE')}`);
  L.push(`Gerät: ${innerWidth}×${innerHeight} px · ${/Mobi|Android/.test(navigator.userAgent) ? 'Handy' : 'PC'} · Design ${document.documentElement.dataset.theme} · ${pro ? 'Profi' : 'Einfach'}-Modus · Reiter ${curTab}`);
  if (full) L.push(srcStatusTxt());
  if (full) { const ll = llReport(); if (ll) L.push('\n## Vorlauf zwischen Coins\n' + ll); }
  }
  if (!cur || !cur.data) { L.push('Kein Coin geöffnet.'); return L.join('\n'); }
  const T = cur.data.tf[ctf], m = cur.meta;
  L.push(`\n## Coin ${m.s} (${m.n}) · Zeitrahmen ${TFL[ctf] || ctf} · Modus ${mode === 'long' ? 'langfristig' : 'kurzfristig'} · Quelle ${ssrc} · Währung ${ccy}`);
  L.push(`Kurs ${price(toC(m.p))} (${pct(m.ch)} / 24 h) · Hauptscore ${sn(m.gl)} (Tag + Woche; 0 = starkes Kaufen, 100 = starkes Verkaufen)${D.mks && D.mks.length ? ' · Gesamtmarkt ' + sn(D.mks[D.mks.length - 1][1]) : ''}`);
  L.push(`Gewichtung: ${WMODES[wmode]} · abgewählt: ${excl.size ? [...excl].join(', ') : 'keine'}`);
  // Simulation
  L.push(`\n## Simulation: ${STRATS[SIM.strat] || SIM.strat}${simOn ? '' : ' (ausgeschaltet)'}`);
  const words = el => { const w = [], tw = document.createTreeWalker(el, NodeFilter.SHOW_TEXT); while (tw.nextNode()) { const v = tw.currentNode.nodeValue.trim(); if (v) w.push(v); } return w.join(' '); };
  if (simOn) { const sr = $('simres'); if (sr) [...sr.children].forEach(cd => L.push('- ' + words(cd)));
    const pc = $('phasecard'); if (pc && pc.style.display !== 'none') L.push('Phase: ' + words(pc)); }
  L.push('Einstellungen Simulation: ' + JSON.stringify(Object.fromEntries(Object.entries(SIM).filter(([k]) => !k.startsWith('_')))));
  L.push('Einstellungen Signale/Tranchen: ' + JSON.stringify(TR));
  if (full && simOn) { const tr = [...document.querySelectorAll('#trades tr')].slice(1, 26).map(r => r.innerText.replace(/\s+/g, ' ').trim()); if (tr.length) L.push('Letzte Trades:\n' + tr.join('\n')); }
  // Rangliste
  let o = null; try { o = getJ(rank1Key()); } catch (e) {}
  const smallTf = (SEC[ctf] || 0) < 86400;   // v60: Ranglisten nur noch ab Tageschart (Handel auf Tages-/Wochenbasis)
  if (smallTf) { L.push('\n## Rangliste: nur ab Tageschart (wir handeln auf Tages- und Wochenbasis)'); o = null; }
  else if (o && o.rows) {
    if (o.px) o.rows.forEach(r => { try { const S = steadiness(o.ts, r.curve, o.px, o.split); r.st1 = S ? S.share : null; r.st2 = S ? S.ir : null; } catch (e) {} });
    L.push(`\n## Rangliste (Prüffenster ab ${fmtDate(o.split)}, Gewichtung ${WMODES[wmode]}${goalBTC() ? ', Ziel BTC' : ''})`);
    L.push('Platz | Strategie | Prüfung gesamt % | Monate vorn % | Gleichm. | max. Rückgang % | Gewinn:Verlust | Treffer % | investiert % | Trades | Kosten % | schlägt Halten | Einstellungen');
    o.rows.slice().sort((a, b) => b.oos - a.oos).forEach((r, k) => L.push([k + 1, sName(r.st) + (rowFlag(r) ? ` (${rowFlag(r)})` : ''), p1(r.oos), p1(r.st1), p1(r.st2), p1(-r.dd), r.pay == null ? '–' : p1(r.pay), p1(r.hit), p1(r.inv), Math.round(r.trades), p1(r.cost), `${r.win}/${r.nf}`,
      full ? JSON.stringify(r.cfg || {}) : (sBase(r.st) === 'combo' && r.cfg ? comboTxt(Object.assign({}, SIM, r.cfg.sp || {})) : '')].join(' | ')));
    if (o.modes) L.push('Gewichtungen (Tranchen): ' + o.modes.map(x => `${WMODES[x.m]} ${p1(x.oos)} %`).join(' · '));
    { const H = o.rows.find(r => r.st === 'hold'); if (H) { const btc = r => ((1 + r.oos / 100) / (1 + H.oos / 100) - 1) * 100;
        const top = o.rows.filter(r => r.st !== 'hold' && r.trades >= 0.5).sort((a, b) => b.oos - a.oos).slice(0, 5);
        L.push('In Bitcoin gerechnet (mehr/weniger BTC als Halten, ohne Steuer-Unterschiede): ' + top.map(r => `${sName(r.st)} ${btc(r) >= 0 ? '+' : ''}${p1(btc(r))} %`).join(' · '));
        // v54: Gegenprobe ohne Lernzeit der Score-Kalibrierung – die Score-Gewichte werden auf den ersten 70 % der Historie eingestellt,
        // die ersten beiden Prüffenster (40–70 %) liegen darin. Sauber sind nur die letzten beiden (70–100 %).
        if (H.oos70 != null) { const b70 = r => ((1 + r.oos70 / 100) / (1 + H.oos70 / 100) - 1) * 100;
          const t70 = o.rows.filter(r => r.oos70 != null && r.st !== 'hold' && r.trades >= 0.5).sort((a, b) => b.oos70 - a.oos70).slice(0, 6);
          L.push(`Gegenprobe nur letzte 2 Prüffenster (ab 70 % der Historie, außerhalb der Lernzeit der Score-Kalibrierung): Halten ${p1(H.oos70)} % · ` + t70.map(r => `${sName(r.st)} ${p1(r.oos70)} % (${b70(r) >= 0 ? '+' : ''}${p1(b70(r))} % BTC)`).join(' · '));
          const K = o.rows.find(r => r.st === 'combo'); if (K && K.oos70 != null) L.push(`Kombi-Prüfung: alle 4 Fenster ${btc(K) >= 0 ? '+' : ''}${p1(btc(K))} % BTC, nur saubere Fenster ${b70(K) >= 0 ? '+' : ''}${p1(b70(K))} % BTC – ${b70(K) > 5 ? 'hält auch ohne Lernzeit' : b70(K) > -5 ? 'ohne Lernzeit kaum besser als Halten' : 'ohne Lernzeit schlechter als Halten – Vorsprung stammt aus der Lernzeit'}.`); }
        const hg = o.rows.filter(r => /^hedge/.test(r.st)).sort((a, b) => b.oos - a.oos)[0];
        if (hg) L.push(`Absicherung (beste Variante ${sName(hg.st)}${hg.cfg && hg.cfg.sp && hg.cfg.sp.hTrig === 'trend' ? ', Auslöser Trend' : ''}): ${btc(hg) >= 0 ? '+' : ''}${p1(btc(hg))} % mehr Bitcoin als Halten · schlägt Halten in ${hg.win}/${hg.nf} Prüffenstern${(hg.own ?? hg.trades) <= hg.nf ? ' · hat im Prüfzeitraum NIE abgesichert (kein passendes Verkaufssignal) – deshalb identisch mit Halten' : ''}`); } }
    if (o.phTab) { const PN = {u: 'aufwärts', s: 'seitwärts', d: 'abwärts'};
      L.push('Sieger je Marktphase (Prüfzeitraum, Summe der Ergebnisse in Kerzen dieser Phase): ' + o.phTab.map(t => `${PN[t.p]} (${t.n} Kerzen): ` + t.top.map(([st, v]) => `${sName(st)} ${v >= 0 ? '+' : ''}${p1(v)} %`).join(', ')).join(' · ')); }
    o.rows.filter(r => r.note).forEach(r => L.push(`${sName(r.st)}: ${r.note}`));
    // v59: rollierende Prüfung – 1-Jahres-Fenster, alle 3 Monate verschoben (überlappend, also keine unabhängigen Tests)
    try { const T = G.T, Z0 = zArr(T), c = T.c, n = c.length, spd = SEC[ctf] || 86400; if (T && Z0 && spd >= 3600) {
        const i0 = Math.max(0, Z0.findIndex(v => v != null)), W = Math.round(365 * 86400 / spd), S_ = Math.round(91 * 86400 / spd), wins = [];
        for (let a = i0 + 60; a + W < n; a += S_) wins.push([a, a + W]);
        if (wins.length >= 4) { const hold = wins.map(([a, b]) => c[b][4] / c[a][4]);
          const cand = o.rows.filter(r => !EXTRA.has(r.st) && r.st !== 'hold' && r.cfg).sort((x, y) => y.oos - x.oos).slice(0, 8), out = [];
          cand.forEach(r => { const st = r.st.replace(/V$/, ''), Z = /V$/.test(r.st) ? cycAmp(c, Z0) : Z0; let w = 0; const rel = [];
            wins.forEach(([a, b], q) => { try { const R = runCfg(c, Z, a, b, st, r.cfg); const x = (R.after / SIM.budget) / hold[q]; rel.push(x); if (x > 1) w++; } catch (e) {} });
            if (rel.length) { const sr = rel.slice().sort((p, q) => p - q), med = sr[sr.length >> 1]; out.push(`${sName(r.st)} ${w}/${rel.length} (Median ${med >= 1 ? '+' : ''}${p1((med - 1) * 100)} %)`); } });
          L.push(`Rollierende Prüfung (${wins.length} Fenster à 1 Jahr, alle 3 Monate verschoben; schlägt Halten in … Fenstern, Median mehr Coins als Halten; Einstellung aus dem letzten Lernfenster – leicht geschönt, Fenster überlappen): ` + out.join(' · ')); } } } catch (e) {}
    try { const T = G.T, Z = zArr(T), lr = o.rows.find(r => r.st === 'lline'); if (lr && T && Z) { const i0 = Z.findIndex(v => v != null), R = runCfg(T.c, Z, Math.max(0, i0), T.c.length - 1, 'lline', lr.cfg || {tr: {}, sp: {}, lev: null}), S = R.llStat;
        if (S) L.push(`Lange Trendlinien – Berührungen (ganze Historie, hält = in den 20 Kerzen danach kein Schluss ${(SIM.llS || 5)} % jenseits der Linie): Unterstützung ${S.U[0]}× gehalten, ${S.U[1]}× gebrochen · Widerstand ${S.W[0]}× gehalten, ${S.W[1]}× gebrochen`); } } catch (e) {}
    try { const T = G.T, Z = zArr(T); if (T && Z) { const i0 = Z.findIndex(v => v != null);
        ['lgap', 'lgapm', 'lgapb', 'lgapu'].forEach(st => { const rr = o.rows.find(r => r.st === st); if (!rr) return; const R = runCfg(T.c, Z, Math.max(0, i0), T.c.length - 1, st, rr.cfg || {tr: {}, sp: {}, lev: null}), S = R.gpSt;
          if (S && S.n) L.push(`${sName(st)} (ganze Historie): ${S.n} Trades · Ziel erreicht (durchgerauscht) ${S.tgt} = ${Math.round(100 * S.tgt / S.n)} % · Stop ${S.stop} · nach Zeit raus ${S.time} · Liquidationen ${S.liq}`); }); } } catch (e) {}
    o.rows.filter(r => /^anti|^tlr|^lgap/.test(r.st) && r.liqN != null).forEach(r => L.push(`${sName(r.st)}: ${Math.round(r.liqN)} Liquidationen in den Prüffenstern · tiefster Kontostand ${Math.round(r.minEq ?? 0)} % des Startwerts je Fenster`));
    o.rows.filter(r => r.bust).forEach(r => L.push(`⚠ ${sName(r.st)}: Konto in einem Prüffenster auf null gefallen (${fmtDate(r.bust)}) – Rechnung dort beendet (−100 %).`));
    if (o.rotInfo) L.push(`Rotation Top 10 – NICHT in der Rangliste, nur zur Info: Prüfung ${p1(o.rotInfo.oos)} %, max. Rückgang ${p1(-o.rotInfo.dd)} %. ${o.rotInfo.note}`);
    if (o.weedCmp) L.push(`Schwache Indikatoren aussortieren (Tranchen, gleiche Rechnung): ohne ${p1(o.weedCmp.off)} % · mit ${p1(o.weedCmp.on)} %`);
    if (o.rows.some(r => r.own == null)) L.push('Hinweis: Rangliste stammt aus einer älteren Version (ohne Zählung der eigenen Trades) – neu berechnen lassen.');
    const dg = dupGroups(o.rows);
    L.push('Prüfung auf gleiche Ergebnisse: ' + (dg.length ? dg.map(g => g.map(r => sName(r.st)).join(' = ') + (g.every(r => r.own != null && r.own < 0.5) ? ' → Ursache: nur das Crash-Netz hat gehandelt, die Strategien selbst nicht'
      : g.every(r => r.own != null && Math.abs(r.own - g[0].own) < 0.5) ? ' → gleiche Trades; wahrscheinlich gleiches Verhalten in diesem Markt (z. B. alle voll investiert)' : ' → unklar')).join(' · ') : 'keine'));
    if (full) o.rows.filter(r => r.cfgs && r.cfgs.length).forEach(r => L.push(`Einstellungen je Prüffenster – ${sName(r.st)}: ${r.cfgs.map((x, j) => x ? `${j + 1}: ${JSON.stringify(Object.assign({}, x.tr && Object.keys(x.tr).length ? {tr: x.tr} : {}, x.sp && Object.keys(x.sp).length ? {sp: x.sp} : {}, x.lev ? {lev: x.lev} : {}))}` : null).filter(Boolean).join(' · ')}`));
  } else if (!smallTf) L.push('\n## Rangliste: noch nicht berechnet (Reiter „Vergleich“ öffnen und warten).');
  // Indikatoren
  if (T && T.b) {
    const H = hitTab() || {}, inT = new Set(T.b.map(x => x[0]));
    L.push(`\n## Indikatoren (${T.b.length} im Zeitrahmen)`);
    L.push(full ? 'Name | Gruppe | Score | Wert | Bedeutung | Gewicht % | Treffer Kauf % (Prüfung/alle, Anzahl) | Treffer Verkauf % | Quelle' : 'Name | Score | Wert | Treffer Kauf % | Treffer Verkauf %');
    const ws = weightShares(T.b), hq = (n, sd) => { const h = H[n] && H[n][sd]; if (!h || !h.all) return '–'; return `${h.test ? h.test[0] : '–'}/${h.all[0]} (${h.all[1]}×${h.base ? `, Zufall ${h.base[1] ?? '–'}/${h.base[0] ?? '–'}` : ''})`; };
    T.b.forEach(x => L.push(full ? [x[0], x[1], sn(x[2]), x[3], x[4], p1(ws[x[0]]), hq(x[0], 'b'), hq(x[0], 's'), srcOf(x[0])].join(' | ') : [x[0], sn(x[2]), x[3], hq(x[0], 'b'), hq(x[0], 's')].join(' | ')));
    const miss = Object.keys(D.go || {}).filter(k => !inT.has(k));
    L.push('Fehlen in diesem Zeitrahmen (Quelle ausgefallen oder zu wenig Daten): ' + (miss.length ? miss.join(', ') : 'keine'));
    { const I = cur && indCache[cur.meta.f + '_' + ctf]; if (I && !I._hit) try { hitStats(T, I); } catch (e) {}
      if (I && I._hit) { const tg = T.b.map(x => [x[0], weedNow(I, x[0])]).filter(x => x[1]), f0 = v => v == null ? '–' : (v > 0 ? '+' : '') + v.toFixed(0);
        const ls = pred => tg.filter(([, q]) => pred(q)).map(([k, q]) => `${k} (${f0(q.eb)}/${f0(q.es)})`).join(', ') || 'keine';
        L.push(`Aussortieren ${weed ? 'AN' : 'AUS'} – Stand heute, Vorsprung vor Zufall Kauf/Verkauf in Punkten, ab ${WEED_N} Fällen:`);
        L.push('  ganz aussortiert: ' + ls(q => q.b <= WEED_OFF && q.s <= WEED_OFF));
        L.push('  nur eine Seite aussortiert: ' + ls(q => (q.b <= WEED_OFF) !== (q.s <= WEED_OFF)));
        L.push('  verstärkt (1,5-fach): ' + ls(q => q.b > 1 || q.s > 1)); }
      if (full) { const cl = candleText(T); if (cl.length) { L.push('\n## Lange Kerzen und Dochte'); cl.forEach(x => L.push(x)); } }
      if (full && I) { const ct = cdlText(I, T); if (ct.length > 1) { L.push('\n## Kerzenmuster (Treffer = 5 Kerzen später in erwarteter Richtung; Lage in der 50-Kerzen-Spanne)'); ct.forEach(x => L.push(x)); } }
      if (I) { const sc = scenNow(I, T), X0 = {}; try { tgtCollect(I, T, ctf, X0); } catch (e) {} const SS = X0[ctf] || {};
        L.push(`\n## Kursziel-Szenarien jetzt (${sc.filter(o => o.t !== 'X').length || 'keine'})`);
        sc.forEach(o => { const st = SS[o.key]; L.push('- ' + o.txt + (st && st.n ? ` · bisher Ziel erreicht in ${Math.round(100 * (st.wende + st.durch) / st.n)} % von ${st.n} Fällen${st.n < 10 ? ' (zu wenige)' : ''}` : '')); }); } }
  }
  if (full) {
    // Chart-Daten in Zahlen
    try { const c = G.T.c, n = c.length, Z = zArr(G.T);
      L.push('\n## Letzte 40 Kerzen (Datum | Schluss | Score)'); for (let i = Math.max(0, n - 40); i < n; i++) L.push(`${fmtDate(c[i][0])} | ${price(c[i][4])} | ${Z && Z[i] != null ? Math.round(100 - Z[i]) : '–'}`);
      const sg = sigTrail(signalsJS(Z, Math.max(0, n - 1500)), c).slice(-20); L.push('Letzte Signale (Datum = Kerzenende): ' + sg.map(x => `${fmtTrade(c[x[0]][0])} ${x[1]} @ ${price(c[x[0]][4])}`).join(' · '));
    } catch (e) {}
    let rr = null; try { rr = getJ(rollKey()); } catch (e) {}
    if (rr && rr.rows) { L.push('\n## Rollierende Analyse (Ø Ergebnis je Laufzeit, %)'); L.push('Strategie | ' + rr.wins.join(' | '));
      rr.rows.forEach(r => L.push(r.nm + (r.nb ? ` (Ø ${p1(r.tr / r.nb)} Trades je Fenster)` : '') + ' | ' + r.w.map(w => w ? p1(w.mean) : '–').join(' | ')));
      rr.rows.filter(r => r.nb && r.tr === 0 && !/^(hold)/.test(r.st)).forEach(r => L.push(`Kein einziger Trade bei „${r.nm}“: ${r.nSB} Kaufsignale in der ganzen Historie (Kaufschwelle Score ≥ ${r.bS})`
        + (r.nSB ? ' – die Signale fallen also nicht in die Fenster oder werden von der Strategie verworfen (z. B. Kurs unter dem Durchschnitt).' : ' – die Kaufschwelle wurde nie erreicht.') + (r.tpOk === false ? ' Wendepunkt-Schwelle: zu wenige große Hochs/Tiefs (mind. 3 je Seite).' : ''))); }
    if (PAIRS_TXT) L.push('\n## Indikator-Kombinationen\n' + PAIRS_TXT);
    try { tpRender(true); const tp0 = $('tpa'); if (tp0 && /Große/.test(tp0.textContent)) { const tp = tp0.cloneNode(true), tb = tp.querySelector('table'); if (tb) tb.remove();
      tp.querySelectorAll('.chips, button').forEach(e => e.remove());
      const w = []; const tw = document.createTreeWalker(tp, NodeFilter.SHOW_TEXT); while (tw.nextNode()) { const v = tw.currentNode.nodeValue.trim(); if (v) w.push(v); }
      const tx = w.join(' ').replace(/\s+/g, ' ').replace(/ (Große|davon|Vorschlag|Je Indikator|Ein Wendepunkt)/g, '\n$1'), cut = tx.indexOf('\nEin Wendepunkt');
      L.push('\n## Wendepunkt-Analyse (Wende ab ' + tpPct + ' %)\n' + (cut >= 0 ? tx.slice(0, cut) : tx));
      if (tb) tb.querySelectorAll('tr').forEach(r => L.push([...r.children].map(td => td.textContent.replace(/\s+/g, ' ').trim()).join(' | ')));
      if (cut >= 0) L.push(tx.slice(cut + 1)); } } catch (e) {}
  }
  return L.join('\n');
}
let allBusy = false;
// „Alle Daten abrufen“: rechnet alles selbst (Rangliste, rollierende Analyse, Muster-Auswertung, Wendepunkte) und speichert eine Datei.
// Drei Häkchen: Rangliste rechnen · rollierende Analyse · nur Tages- und Wochenchart (für die beiden aufwendigen Teile).
var REPOPT = {rk: true, rl: true, dw: true}; try { Object.assign(REPOPT, JSON.parse(store('repOpt') || '{}')); } catch (e) {}
function repOptHtml(){ return `<div class="chips" id="repopt" style="margin:8px 0 2px">${[['rk', 'Rangliste rechnen'], ['rl', 'Rollierende Analyse'], ['dw', 'Nur Tages- und Wochenchart']]
  .map(([k, t]) => `<label class="chk"><input type="checkbox" data-ro="${k}"${REPOPT[k] ? ' checked' : ''}> ${t}</label>`).join('')}</div>`; }
document.addEventListener('change', e => { const k = e.target.dataset && e.target.dataset.ro; if (!k) return; REPOPT[k] = e.target.checked; store('repOpt', JSON.stringify(REPOPT)); });
function repProgress(p, t){ const info = $('repinfo'); if (!info) return;
  info.innerHTML = `<div class="rprog"><i style="width:${Math.round(Math.max(0, Math.min(1, p)) * 100)}%"></i></div><span>${esc(t)}</span>`; }
async function reportAll(){
  if (allBusy || !cur || !cur.data) { if (!cur) hint('Erst einen Coin öffnen.'); return null; }
  allBusy = true; const keepTf = ctf, keepTab = curTab, out = [], t0 = Date.now();
  try {
    out.push(reportText(true).split('\n## Coin')[0]);
    out.push('\n## Alle Coins (Kurs, 24 h, Hauptscore)');
    D.coins.slice().sort((a, b) => (a.r || 999) - (b.r || 999)).forEach(m => out.push(`${m.r || '–'} | ${m.s} | ${price(toC(m.p))} | ${pct(m.ch)} | ${sn(m.gl)}${m.idx ? ' | Index' : ''}`));
    if (D.mks && D.mks.length) { const M = D.mks, last = M[M.length - 1], at = d => { const t = last[0] - d * 86400; let r = null; for (const x of M) { if (x[0] <= t) r = x; else break; } return r; };
      out.push('\n## Gesamtmarkt-Score (Hauptscore aller Coins nach Marktkapitalisierung)\n' + [['heute', last], ['vor 1 Woche', at(7)], ['vor 1 Monat', at(30)], ['vor 3 Monaten', at(91)], ['vor 1 Jahr', at(365)]]
        .filter(x => x[1]).map(([l, r]) => `${l}: ${sn(r[1])} (${r[2]} Coins)`).join(' · ')); }
    const tfs = (D.tfs || []).map(x => x[0]).filter(t => cur.data.tf[t]);
    const heavy = tf => (SEC[tf] || 0) >= 86400 && (!REPOPT.dw || tf === '1d' || tf === '1w');
    // Fortschritt: je Zeitrahmen 1 Schritt, aufwendige Zeitrahmen mehr (Rangliste ≈ 4, rollierende Analyse ≈ 3), dazu Muster-Auswertung
    const wOf = tf => 1 + (heavy(tf) ? (REPOPT.rk ? 4 : 0) + (REPOPT.rl ? 3 : 0) : 0), tot = tfs.reduce((a, tf) => a + wOf(tf), 0) + 2; let doneW = 0;
    const say = (t, part) => repProgress((doneW + (part || 0)) / tot, `${t} · ${Math.round((Date.now() - t0) / 1000)} s – Seite bitte offen lassen`);
    for (let q = 0; q < tfs.length; q++) {
      const tf = tfs[q], nm = `${TFL[tf] || tf} (${q + 1}/${tfs.length})`; say(`Zeitrahmen ${nm} wird ausgelesen …`);
      ctf = tf; chartStale = true; await show(true); await new Promise(r => setTimeout(r, 50));
      if (G && G.T) { const ind = await ensureInd(G.T); if (ind) { try { hitStats(G.T, ind); } catch (e) {} if (G) G.ind = ind; } }
      if (heavy(tf) && REPOPT.rk) { const key = rank1Key(); const o = getJ(key);
        if (!o || Date.now() - o.at > RANK_DAYS * 864e5) { try { await rankCompute(key, t => say(`${nm}: ${t}`, 1)); } catch (e) {} } }
      if (heavy(tf) && REPOPT.rl && getJ(rank1Key()) && !getJ(rollKey())) { say(`${nm}: rollierende Analyse …`, REPOPT.rk ? 5 : 1);
        try { await rollCalc(); } catch (e) {} }
      try { simulate(); } catch (e) {}
      out.push(`\n\n==================== Zeitrahmen ${TFL[tf] || tf} ====================`);
      out.push(reportText(true, true));
      // Speicher schonen: Teil-Scores dieses Zeitrahmens wieder freigeben (außer dem ursprünglichen)
      if (tf !== keepTf) { const ik = cur.meta.f + '_' + tf; if (G && G.ind === indCache[ik]) G.ind = null; delete indCache[ik]; }
      doneW += wOf(tf); await new Promise(r => setTimeout(r, 30));
    }
    // Chartmuster-Auswertung dieses Coins über alle Zeitrahmen (Trefferquote, Ausgänge, Fehlfälle)
    try { const pt = poolText(); out.push('\n\n## Muster über alle Coins (Langzeit-Auswertung)\n' + (pt || 'noch nicht verfügbar (läuft in den stündlichen Läufen an)')); } catch (e) {}
    say('Prüfung über die großen Coins …');
    try { out.push('\n\n## Prüfung über die großen Coins (Tageschart)\n' + await crossText(m => say(m))); } catch (e) { out.push('\nPrüfung über die großen Coins fehlgeschlagen: ' + e); }
    say('Papierdepot …');
    try { out.push('\n\n## Papierdepot (11 feste Strategien, Bitcoin Tages- und Wochenchart, ohne Rückblick)\n' + paperTable(await paperCalc(), true)); } catch (e) { out.push('\nPapierdepot: ' + e); }
    try { if (D.rpstats && D.rpstats.length) out.push('\n\n## Realized Price – frühere Unterschreitungen (nach mind. 90 Tagen darüber)\nDatum | Ereignis | Kurs | nach 90 Tagen | nach 1 Jahr | tiefster Kurs im Jahr danach\n' +
        D.rpstats.map(([t, nm, p, r90, r365, mn]) => `${fmtDate(t)} | ${nm} | ${price(p)} | ${r90 == null ? '–' : (r90 >= 0 ? '+' : '') + Math.round(r90 * 100) + ' %'} | ${r365 == null ? '–' : (r365 >= 0 ? '+' : '') + Math.round(r365 * 100) + ' %'} | ${mn == null ? '–' : Math.round(mn * 100) + ' %'}`).join('\n')); } catch (e) {}
    say('Harte Prüfung der Favoriten …');
    try { out.push('\n\n## Harte Prüfung – Favoriten und Neigungs-Strategie (Stetigkeit, 1-Jahres-Fenster, späte Jahre, große Coins, Reform-Szenario)\n' + await hardReport(t => say(t))); } catch (e) { out.push('\nHarte Prüfung: ' + e); }
    say('Zusatz-Tests …');
    try { out.push('\n\n## Zusatz-Tests – 1 Jahr halten zum Start, Verlustvortrag, Verlustverkäufe, Makro als Kaufgrund (Bitcoin Tageschart)\n' + await extraTests(t => say(t))); } catch (e) { out.push('\nZusatz-Tests: ' + e); }
    say('Einfache Regel …');
    try { out.push('\n\n## Einfache Regel – Bremsen, Realized-Price-Käufe und Risikomanagement (nach Steuern)\n' + await ruleReport()); } catch (e) { out.push('\nEinfache Regel: ' + e); }
    say('Trendfolge Plus …');
    try { out.push('\n\n## Trendfolge Plus – Verbesserungen nach Steuern\n' + await tfpReport()); } catch (e) { out.push('\nTrendfolge Plus: ' + e); }
    say('Golden/Death Cross …');
    try { out.push('\n\n## Golden und Death Cross (Bitcoin)\n' + await crossReport()); } catch (e) { out.push('\nCross: ' + e); }
    say('Steuer-Vergleich …');
    try { out.push('\n\n## Steuer-Vergleich nach Steuern – sofort verkaufen oder Gewinne erst nach 1 Jahr (Bitcoin Tageschart)\n' + await taxReport()); } catch (e) { out.push('\nSteuer-Vergleich: ' + e); }
    say('Einfach-Regel …');
    try { out.push('\n\n## Keep it simple – 200-Tage-Regel und Treppe aus Ja-Nein-Bedingungen\n' + await kissReport()); } catch (e) { out.push('\nEinfach-Regel: ' + e); }
    say('Konfluenz …');
    try { out.push('\n\n## Konfluenz – halten Zonen besser, wenn mehrere Methoden dorthin zeigen? (Bitcoin)\n' + await confReport()); } catch (e) { out.push('\nKonfluenz: ' + e); }
    try { if (D.rptop && D.rptop.length) { const now_ = D.rptop[D.rptop.length - 1];
      out.push('\n\n## Realized Price oben – erwartetes Top-Vielfaches (schrumpft je Zyklus, Untergrenze 2×; nur damals bekannte Hochs)\nZyklushoch | erwartet (damals) | tatsächlich | Abweichung\n' +
        D.rptop.filter(r => r[2] != null).map(([t, e, a]) => `${fmtDate(t)} | ${String(e).replace('.', ',')}× | ${String(a).replace('.', ',')}× | ${a >= e ? '+' : ''}${Math.round((a / e - 1) * 100)} %`).join('\n') +
        `\nHeute erwartet für das nächste Zyklushoch: ${String(now_[1]).replace('.', ',')}× Realized Price (Band ±15 %).`); } } catch (e) {}
    say('Live-Protokoll …');
    try { const lt = liveTable(await liveCalc(), true); out.push('\n\n## Live-Protokoll (Score wie damals berechnet, ohne Rückblick)\n' + (lt || 'noch keine Einträge (beginnt mit Version 54)')); } catch (e) {}
    say('Chartmuster-Auswertung …');
    try { await patEval('cur'); const pe = $('patev');
      if (pe) { out.push('\n\n## Chartmuster-Auswertung (' + cur.meta.s + ', alle Zeitrahmen)');
        const cellTxt = td => { const d = document.createElement('div'); d.innerHTML = td.innerHTML.replace(/<br\s*\/?>/gi, ' · '); return d.textContent.replace(/\s+/g, ' ').trim(); };
        pe.querySelectorAll('table:not(.tpb):not(.tgtb)').forEach((tb, q) => { out.push(q === 0 ? 'Trefferquote je Muster und Zeitrahmen (Anzahl · ✓/✗ · Quote · Ø-Bewegung · Kursziel erreicht):' : 'Was danach passiert (20 Kerzen nach dem Ausbruch, alle Zeitrahmen):');
          tb.querySelectorAll('tr').forEach(r => out.push([...r.children].map(cellTxt).join(' | '))); out.push(''); });
        const tpS = patEval.tpS || {}, rS = patEval.ruleS || {}, nm = D.patnames || {};
        if (Object.keys(tpS).length) { out.push('Trefferquote nach Berührungen je Zeitrahmen (Quote, Anzahl; unter 10 = zu wenige):');
          PE_TFS().filter(tf => rS[tf]).forEach(tf => { const r = rS[tf]; out.push(`${TFL[tf] || tf}: ohne Regel ${tpTxt([r[0], r[1]])} · mit Regel ${tpTxt([r[2], r[3]])}`);
            Object.keys(tpS).filter(cd => tpS[cd][tf]).forEach(cd => out.push(`  ${nm[cd] || cd}: ` + TP_B.map(b => `${b} Ber. ${tpTxt(tpS[cd][tf][b])}`).join(' · '))); }); }
        const TGS = patEval.TGS || {};
        if (Object.keys(TGS).length) { out.push('\nZielzonen je Szenario (Ziel erreicht = Wende in der Zone + weitergelaufen; vorher gedreht/Stop; Ø Anläufe an die Zone):');
          out.push('Alle Zeitrahmen:'); const A = tgtSum(TGS); Object.keys(A).sort().forEach(k => out.push(`  ${tgtName(k, nm)}: ${tgtTxt(A[k])}`));
          PE_TFS().filter(tf => TGS[tf]).forEach(tf => { out.push(`${TFL[tf] || tf}:`); Object.keys(TGS[tf]).sort().forEach(k => out.push(`  ${tgtName(k, nm)}: ${tgtTxt(TGS[tf][k])}`)); }); }
      } } catch (e) {}
    doneW = tot; say('Fertig');
  } finally { ctf = keepTf; chartStale = true; allBusy = false; try { await show(true); goTab(keepTab); } catch (e) {} }
  return out.join('\n');
}
try { const rb = document.getElementById('repoptbox'); if (rb) rb.innerHTML = repOptHtml(); } catch (e) {}
async function copyText(t){ try { await navigator.clipboard.writeText(t); return true; } catch (e) {}
  try { const ta = document.createElement('textarea'); ta.value = t; ta.style.cssText = 'position:fixed;top:0;opacity:0'; document.body.appendChild(ta); ta.focus(); ta.select(); const ok = document.execCommand('copy'); ta.remove(); if (ok) return true; } catch (e) {}
  return false; }
function saveText(t){ const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([t], {type: 'text/plain;charset=utf-8'}));
  a.download = `krypto-bericht-${cur ? cur.meta.s : 'liste'}-${ctf}-${new Date().toISOString().slice(0, 16).replace(/[:T]/g, '-')}.txt`; document.body.appendChild(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000); }
document.addEventListener('click', async e => { const b = e.target.closest('[data-rep]'); if (!b) return;
  if (b.dataset.rep === 'all') { const t = await reportAll(); if (!t) return; saveText(t); const ok = await copyText(t);
    hint(`✓ Alle Daten gesammelt (${t.length.toLocaleString('de-DE')} Zeichen) – als Datei gespeichert${ok ? ' und kopiert' : ''}`, 4000);
    const info = $('repinfo'); if (info) info.textContent = `Fertig: ${t.length.toLocaleString('de-DE')} Zeichen, als Datei gespeichert${ok ? ' und in der Zwischenablage' : ''}. Die Datei im Chat anhängen.`; return; }
  const full = b.dataset.rep !== 'short', t = reportText(full), info = $('repinfo');
  if (b.dataset.rep === 'file') { saveText(t); hint('Bericht als Datei gespeichert', 2000); if (info) info.textContent = `Gespeichert: ${t.length.toLocaleString('de-DE')} Zeichen.`; return; }
  const ok = await copyText(t);
  if (ok) { hint(`✓ Bericht kopiert (${t.length.toLocaleString('de-DE')} Zeichen) – im Chat einfügen`, 3000); if (info) info.textContent = `Kopiert: ${t.length.toLocaleString('de-DE')} Zeichen${t.length > 40000 ? ' – sehr lang, eventuell lieber „Kurz“ oder als Datei' : ''}.`; }
  else { saveText(t); hint('Kopieren nicht erlaubt – Bericht stattdessen als Datei gespeichert', 3500); } });
// Kombi in Worten: Verhalten je Phase und eingeschaltete Bausteine
const comboTxt = p => `aufwärts ${p.kU === 'pyr' ? 'halten + Nachkauf' : 'halten'} · seitwärts Score-Signale · abwärts ${{hedge: 'absichern', cash: 'Bargeld', short: 'Short'}[p.kD] || p.kD} · Score ${+p.kTop !== 0 ? 'Top-Ind.' : 'normal'} · Schwellen ${+p.kTp ? 'Wendepunkte' : 'Tranchen'} · Crash-Netz ${+p.kCn !== 0 ? 'an' : 'aus'}`;
// kurze Zahlen für Achsen: 1.200 → 1,2 Tsd., 3.400.000 → 3,4 Mio.
const shortNum = v => { const a = Math.abs(v), f = (x, u) => (x >= 100 ? Math.round(x) : x.toFixed(1).replace('.', ',')) + u;
  return a >= 1e12 ? f(v / 1e12, ' Bio.') : a >= 1e9 ? f(v / 1e9, ' Mrd.') : a >= 1e6 ? f(v / 1e6, ' Mio.') : a >= 1e4 ? f(v / 1e3, ' Tsd.') : String(Math.round(v)); };
function rankTable(rows, many){
  rows = rows.slice().sort((a, b) => rankSort === 'steady' ? ((b.st2 ?? -99) - (a.st2 ?? -99)) : b.oos - a.oos);
  const best = rows.find(r => !BASES.has(sBase(r.st)));
  return `<div class="tradew"><table class="rank rk1"><tr><th>Strategie</th><th>${goalBTC() ? 'mehr BTC als Halten (Prüfung)' : 'Prüfung gesamt'}</th><th title="Monate vor dem Kurs im Prüfzeitraum · Gleichmäßigkeit = mittlerer Vorsprung / Schwankung des Vorsprungs">Monate vorn</th><th>max. Rückgang</th><th>Ertrag je Risiko</th><th>Gewinn : Verlust</th><th>Treffer</th><th>investiert</th><th>Trades</th><th>Kosten</th><th>schlägt Halten</th></tr>` +
    rows.map((r, k) => `<tr class="${BASES.has(sBase(r.st)) ? 'base' : ''}${r === best ? ' best' : ''}">
      <td class="rnm"><i class="rdot" style="background:${sCol(r.st)}${sFlt(r.st) ? ';outline:2px dotted ' + sCol(r.st) + ';outline-offset:1px' : ''}"></i>${k + 1}. ${esc(sName(r.st))}${r.note ? `<br><small class="mut">${esc(r.note)}</small>` : ''}${rowFlag(r) ? `<br><small class="mut">⚠ ${esc(rowFlag(r))}</small>` : ''}${sBase(r.st) === 'combo' && r.cfg ? `<br><small class="mut">${esc(comboTxt(Object.assign({}, SIM, r.cfg.sp || {})))}</small>` : ''}${r.cfg && r.cfg.sp && +r.cfg.sp.sTp ? '<br><small class="mut">Verkauf an der Wendepunkt-Schwelle (mit Bestätigung)</small>' : ''}${sBase(r.st) === 'dual' && r.cfg && r.cfg.sp ? `<br><small class="mut">${(r.cfg.sp.dsF || SIM.dsF) === 'good' ? 'nur bewährte Muster' : 'alle Muster'} · Einsatz ${r.cfg.sp.dsS || SIM.dsS} % · ${+(r.cfg.sp.dsRt ?? SIM.dsRt) ? 'mit' : 'ohne'} Retest · Hebel ${r.cfg.sp.dsL || SIM.dsL}</small>` : ''}${sBase(r.st) === 'cyc' && r.cfg && r.cfg.sp ? `<br><small class="mut">${{trend: 'Trend fortgeschrieben', avg: 'Durchschnitt', last: 'letzter Zyklus'}[r.cfg.sp.cyM || SIM.cyM]} · Stufen ×${String(r.cfg.sp.cyG || SIM.cyG).replace('.', ',')} · Start ${r.cfg.sp.cyS != null ? r.cfg.sp.cyS : SIM.cyS} % BTC</small>` : ''}${sBase(r.st) === 'grid' && r.cfg && r.cfg.sp ? `<br><small class="mut">Abstand ${String(r.cfg.sp.gStep || SIM.gStep).replace('.', ',')} % · ${r.cfg.sp.gN || SIM.gN} Stufen · ${(r.cfg.sp.gRe || SIM.gRe) === 'no' ? 'bleibt stehen' : 'wandert mit'}</small>` : ''}${sBase(r.st) === 'trendf' && r.cfg && r.cfg.sp ? `<br><small class="mut">Filter: ${esc(r.cfg.sp.fInd || SIM.fInd)} · ${r.cfg.sp.trN || SIM.trN}er-Ø · ${(r.cfg.sp.fMode || SIM.fMode) === 'both' ? 'Ein- und Ausstieg' : 'nur Einstieg'}</small>` : ''}${many ? '' : (r.cfg || /^(hold|dca|rand)$/.test(sBase(r.st)) ? `<br><button class="chip sm rapply" data-st="${r.st}">Anwenden</button>` : '')}${r.cfg && r.cfg.sp && r.cfg.sp.re > 0 ? `<br><small class="mut">mit Wiedereinstieg ab +${r.cfg.sp.re} %</small>` : ''}${r.cfg && r.cfg.sp && (r.cfg.sp.bBase && r.cfg.sp.bBase !== 'start' || r.cfg.sp.bGrow > 1) ? `<br><small class="mut">Tranchen ${{equity: 'vom Vermögen', cash: 'vom Bargeld', start: 'vom Start'}[r.cfg.sp.bBase || 'start']}${r.cfg.sp.bGrow > 1 ? ', ×' + String(r.cfg.sp.bGrow).replace('.', ',') + ' tiefer' : ''}</small>` : ''}${r.cfg && r.cfg.sp && r.cfg.sp.cn ? `<br><small class="mut">mit Crash-Netz (${r.cfg.sp.cnX === 'h' ? 'Halten' : 'Rückprall'}${r.cn != null ? ', griff ' + Math.round(r.cn) + '×' : ''})</small>` : ''}</td>
      <td>${r.trades === 0 && !BASES.has(sBase(r.st)) ? '<span class="mut">keine Signale</span>' : pc1(r.oos)}</td><td>${r.st1 == null ? '–' : `<b class="${r.st1 >= 50 ? 'up' : 'dn'}">${Math.round(r.st1)} %</b><br><small class="mut">${f1(r.st2)}</small>`}</td><td>−${Math.round(r.dd)} %</td><td>${ratio(r)}</td><td>${r.pay == null ? '–' : f1(r.pay) + ' : 1'}</td><td>${r.hit == null ? '–' : Math.round(r.hit) + ' %'}</td>
      <td>${r.inv == null ? '–' : Math.round(r.inv) + ' %'}</td><td>${Math.round(r.trades)}</td><td>${f1(r.cost)} %</td>
      <td>${r.win}/${r.nf}${many ? '' : ' Fenster'}</td></tr>`).join('') + '</table></div>';
}
// ---------------- Großer Knopf: alles auf die beste Einstellung (persönliche Angaben wie Budget, Startdatum und Steuern bleiben)
async function bestAll(){
  if (!cur) return; const done = [];
  // Signale & Tranchen: Grundeinstellung, dann die Empfehlung der Suche, wenn sie im Prüfzeitraum besser war
  Object.keys(TR).forEach(k => delete TR[k]); Object.assign(TR, TRBASE, {mand: {}});
  const o = optGet(); if (o && o.test >= o.cur) { Object.assign(TR, o.rec, {mand: Object.assign({}, o.mand || {})}); done.push('Signale laut Suche'); } else done.push('Signale auf Grundeinstellung');
  TRALL[trCur || trKey()] = Object.assign({}, TR); store('tr3', JSON.stringify(TRALL)); try { trForm(); trSync(); } catch (e) {}
  // Indikatoren: alle aktiv; Gewichtung: beste laut Rangliste (sonst Standard)
  const wPrev = wmode; excl.clear(); saveExcl(); const bw = bestWMode(); wmode = bw || 'std'; store('wmode', wmode); done.push('Gewichtung ' + WMODES[wmode]);
  // Linien und Muster
  LW = 15; store('lw', 15); minLT = 2; store('minLT', 2); minTP = 2; store('minTP', 2); DRW.ver++;
  // Prognose
  fcHours = 72; store('fcHours', 72); fcP = 80; store('fcP', 80); try { fcSync(); $('fcP').value = 80; } catch (e) {}
  prOv = null;
  // Steuern: Grundeinstellungen eintragen, wenn der persönliche Satz auf 0 steht (sonst würden Gewinne unversteuert gerechnet)
  if (!(+SIM.taxP > 0)) { Object.assign(SIM, taxDefaults(SIM)); done.push('Steuersatz 35 %'); }
  // Strategie: beste laut Rangliste (ohne Messlatten), mit deren Einstellungen
  ['strat', 'tf', 'crv', 're', 'reAmt', 'bBase', 'bGrow', 'cn', 'cnBud', 'cnK', 'cnF', 'cnR', 'cnX', 'trB', 'trF', 'tsInit', 'tsAdd', 'tsPart', 'dPct', 'pStake', 'pStop', 'pAdd', 'pMax', 'pRet', 'slip', 'lsL', 'lsS', 'lsT', 'lsC', 'trN', 'lev', 'prod', 'rpB', 'txH', 'cyS', 'hhN', 'hhB', 'hhH', 'gpW', 'gpT', 'gpR', 'gpF', 'gpH', 'gpL', 'wF', 'stg', 'cyA', 'anSt', 'anTr', 'anSh', 'anM', 'llS', 'llT', 'tlR', 'tlS', 'tlBE', 'tlTP', 'tlTr', 'tlD'].forEach(k => SIM[k] = SIMDEF[k]);
  let r1 = null; try { r1 = [wmode, wPrev, 'std'].map(m => getJ(rank1KeyFor(m))).find(Boolean) || null; } catch (e) {}
  const best = r1 && r1.rows ? r1.rows.filter(r => !BASES.has(sBase(r.st))).sort((a, b) => b.oos - a.oos)[0] : null;
  if (best) { const cfg = best.cfg || {}; SIM.strat = sBase(best.st); SIM.tf = sFlt(best.st); Object.assign(SIM, cfg.sp || {}); if (cfg.lev) SIM.lev = cfg.lev;
    if (cfg.tr && Object.keys(cfg.tr).length) { Object.assign(TR, cfg.tr); TRALL[trCur || trKey()] = Object.assign({}, TR); store('tr3', JSON.stringify(TRALL)); try { trForm(); trSync(); } catch (e) {} }
    done.push('Strategie ' + sName(best.st)); }
  else done.push('Strategie Tranchen (Rangliste fehlt noch)');
  // v59: in die Simulation übernehmen – Startbudget immer 10.000, Simulation einschalten
  SIM.budget = 10000; done.push('Simulation mit 10.000 Startbudget');
  if (!simOn) { simOn = true; store('simOn', '1'); try { syncOpts(); } catch (x) {} }
  store('sim', JSON.stringify(SIM)); Object.entries(SIMF).forEach(([id, k]) => { const el = $(id); if (!el) return; if (el.type === 'checkbox') el.checked = !!SIM[k]; else el.value = SIM[k]; });
  try { picSync(); } catch (e) {}
  hint('Beste Einstellung: ' + done.join(' · ') + (r1 ? '' : ' – Rangliste rechnet, danach nochmal tippen für Strategie und Gewichtung'), 5000);
  view = null; show(true);
}
$('bestAll').addEventListener('click', bestAll);
// ---- Chartmuster-Auswertung: je Muster und Zeitrahmen, wie oft es vorkam und wie oft die Erwartung erfüllt wurde
// (a) Richtung: Kurs 20 Kerzen nach dem Ausbruch in Musterrichtung; (b) Kursziel (Measured Move) innerhalb von 3 × Musterlänge erreicht
const PE_TFS = () => (D.tfs || []).map(x => Array.isArray(x) ? x[0] : x);
async function patEval(which){
  const box = $('patev'); document.querySelectorAll('#patevSel .chip').forEach(b => b.classList.toggle('on', b.dataset.pe === which));
  const tfs = PE_TFS(), names = D.patnames || {}, res = {}, occ = [], out3 = {}, tpS = {}, ruleS = {}, TGS = {};      // res[code][tf] = {n, ok, tn, tok, mv}; out3[code] = Ausgänge
  patEval.last = which; let msym = null;
  if (which === 'all') {
    Object.entries(D.patstats || {}).forEach(([code, m]) => { if (code.startsWith('RSI-')) return;
      Object.entries(m).forEach(([tf, v]) => { (res[code] = res[code] || {})[tf] = {n: v[0], ok: Math.round(v[0] * v[1] / 100), tq: v[3]}; }); });
  } else {
    const meta = which === 'BTC' ? D.coins.find(c => c.s === 'BTC') : cur && cur.meta; if (!meta) { box.innerHTML = '<span class="mut">Coin nicht gefunden.</span>'; return; }
    msym = meta.s;
    box.innerHTML = `<span class="mut">Lade ${esc(meta.s)} …</span>`;
    try { if (!cache[meta.f]) { const r = await fetch('data/' + meta.f + '.json?v=' + encodeURIComponent(D.updated)); cache[meta.f] = await r.json(); } } catch (e) { box.innerHTML = '<span class="mut">Laden fehlgeschlagen.</span>'; return; }
    for (const tf of tfs) { const T = cache[meta.f].tf && cache[meta.f].tf[tf]; if (!T || !T.ind) continue;
      const ik = meta.f + '_' + tf; box.innerHTML = `<span class="mut">Werte ${esc(meta.s)} ${TFL[tf] || tf} aus …</span>`;
      if (!indCache[ik]) { try { const r = await fetch('data/ind/' + ik + '.json?v=' + encodeURIComponent(D.updated)); indCache[ik] = r.ok ? await r.json() : {v: {}}; } catch (e) { indCache[ik] = {v: {}}; } }
      const ind = indCache[ik], c = T.c, n = c.length, pre = T.pre || 0; patTP(ind, T); try { tgtCollect(ind, T, tf, TGS); } catch (e) { console.log('tgt', e); }
      // „Seitwärts“-Grenze: halbe typische 20-Kerzen-Bewegung in diesem Zeitrahmen (Median der Beträge)
      const mvs = []; for (let q = Math.max(0, n - 3000); q + 20 < n; q += 5) mvs.push(Math.abs(c[q + 20][4] / c[q][4] - 1) * 100); mvs.sort((a, b) => a - b);
      const sideB = mvs.length ? Math.max(1, mvs[Math.floor(mvs.length / 2)] / 2) : 3;
      (ind.pat || []).forEach(e => { const [i, code, d, lvl, tgt, pts] = e; if (!d) return; const j0 = i + pre; if (j0 < 0 || j0 + 20 >= n) return;
        // Trefferquote nach Anzahl Berührungen (alle Muster, ohne Berührungs-Regel) und mit/ohne Regel im Vergleich
        { const ok0 = (c[j0 + 20][4] / c[j0][4] - 1) * d > 0, b = tpBucket(e.tp), T2 = ((tpS[code] = tpS[code] || {})[tf] = tpS[code][tf] || {}), B = (T2[b] = T2[b] || [0, 0]);
          B[0]++; if (ok0) B[1]++; const RS = (ruleS[tf] = ruleS[tf] || [0, 0, 0, 0]); RS[0]++; if (ok0) RS[1]++; if (patOK(e)) { RS[2]++; if (ok0) RS[3]++; } }
        if (!patOK(e)) return; const j = j0;
        const R = ((res[code] = res[code] || {})[tf] = res[code][tf] || {n: 0, ok: 0, tn: 0, tok: 0, mv: 0});
        const mv = (c[j + 20][4] / c[j][4] - 1) * 100 * d, ok = mv > 0;
        R.n++; R.mv += mv; if (ok) R.ok++;
        const k0 = pts ? Math.min(...pts.map(p => p[0])) + pre : j - 10; let hit = null;
        if (tgt != null && pts) { const w = Math.min(200, Math.max(20, 3 * (j - k0)));
          if (j + 1 < n) { hit = false; for (let q = j + 1; q <= Math.min(n - 1, j + w); q++) if (d > 0 ? c[q][2] >= tgt : c[q][3] <= tgt) { hit = true; break; }
            R.tn++; if (hit) R.tok++; } }
        // Ausgang: nach oben / Absturz / seitwärts (in echter Kursrichtung); bei Fehlfällen: Gegenausbruch über/unter die andere Seite des Musters?
        const raw = mv * d, cat = raw >= sideB ? 'up' : raw <= -sideB ? 'dn' : 'side', O = (out3[code] = out3[code] || {n: 0, up: 0, dn: 0, side: 0, fail: 0, gegen: 0, failSide: 0});
        O.n++; O[cat]++;
        if (!ok) { O.fail++; let gg = false;
          if (pts && pts.length) { const far = d > 0 ? Math.min(...pts.map(p => p[1])) : Math.max(...pts.map(p => p[1]));
            for (let q = j + 1; q <= Math.min(n - 1, j + 20); q++) if (d > 0 ? c[q][3] < far : c[q][2] > far) { gg = true; break; } }
          if (gg) O.gegen++; else if (cat === 'side') O.failSide++; }
        occ.push({tf, t: c[j][0], t0: c[Math.max(0, k0)][0], code, ok, mv, hit, tp: e.tp}); });
    }
    Object.values(res).forEach(m => Object.values(m).forEach(R => R.tq = R.tn ? Math.round(100 * R.tok / R.tn) : null));
  }
  const codes = Object.keys(res).sort((a, b) => Object.values(res[b]).reduce((x, r) => x + r.n, 0) - Object.values(res[a]).reduce((x, r) => x + r.n, 0));
  if (!codes.length) { box.innerHTML = '<span class="mut">Keine Chartmuster gefunden.</span>'; return; }
  const usedTf = tfs.filter(tf => codes.some(c2 => res[c2][tf]));
  const cell = R => { if (!R || !R.n) return '<td class="v"><span class="mut">–</span></td>'; const q = Math.round(100 * R.ok / R.n);
    const mv = R.mv != null && R.n ? R.mv / R.n : null;
    return `<td class="v"><b>${R.n}×</b><br><span class="up">✓${R.ok}</span> <span class="dn">✗${R.n - R.ok}</span><br><b class="${q >= 55 ? 'up' : q <= 45 ? 'dn' : ''}">${q} %</b>${mv != null ? `<br><small class="${mv >= 0 ? 'up' : 'dn'}">Ø ${mv >= 0 ? '+' : '−'}${Math.abs(mv).toFixed(1).replace('.', ',')} %</small>` : ''}${R.tq != null ? `<br><small class="mut">Ziel ${R.tq} %</small>` : ''}</td>`; };
  const tot = code => { const a = Object.values(res[code]); const n = a.reduce((x, r) => x + r.n, 0), ok = a.reduce((x, r) => x + r.ok, 0), mvS = a.some(r => r.mv == null) ? null : a.reduce((x, r) => x + r.mv, 0);
    const tn = a.reduce((x, r) => x + (r.tn ?? (r.tq != null ? r.n : 0)), 0), tok = a.reduce((x, r) => x + (r.tok ?? (r.tq != null ? r.n * r.tq / 100 : 0)), 0);
    return {n, ok, mv: mvS, tq: tn ? Math.round(100 * tok / tn) : null}; };
  box.innerHTML = `<div class="tradew"><table class="rank pe"><tr><th>Muster</th><th>gesamt</th>${usedTf.map(tf => `<th>${TFL[tf] || tf}</th>`).join('')}</tr>
    ${codes.map(code => { const dir = (PAT_DIR[code] ?? 0); return `<tr><td>${esc(names[code] || code)}<br><small class="mut">${code} · ${dir > 0 ? 'erwartet steigend' : dir < 0 ? 'erwartet fallend' : 'Richtung = Ausbruch'}</small></td>${cell(tot(code))}${usedTf.map(tf => cell(res[code][tf])).join('')}</tr>`; }).join('')}</table></div>
    <span class="mut">Je Zelle: wie oft das Muster vorkam (mit Ausbruch), ✓ = Erwartung erfüllt (Kurs 20 Kerzen später in Ausbruchsrichtung), ✗ = nicht erfüllt, dazu die Quote (50 % = Zufall)
    und darunter, wie oft das klassische Kursziel innerhalb von 3 × Musterlänge erreicht wurde. ${which === 'all' ? 'Alle Coins zusammen, aus der stündlichen Server-Auswertung.' : 'Nur dieser Coin – bei wenigen Fällen (unter ~20) ist die Quote stark vom Zufall geprägt.'}
    Ø = durchschnittliche Kursbewegung 20 Kerzen nach dem Ausbruch in erwarteter Richtung (positiv = wie erwartet aufgelöst).
    Die Muster werden automatisch erkannt; ein geübtes Auge zeichnet manche anders ein.${which === 'all' ? ' Der Berührungs-Filter gilt hier nicht (Server-Auswertung).' : ''}</span>
    ${Object.keys(out3).length ? outTable(out3, names) : ''}
    ${occ.length ? occList(occ, msym, codes) : ''}`;
  if (Object.keys(tpS).length) box.insertAdjacentHTML('beforeend', tpTable(tpS, ruleS, names));
  if (Object.keys(TGS).length) box.insertAdjacentHTML('beforeend', tgtTable(TGS, names));
  patEval.occ = occ; patEval.sym = msym; patEval.tpS = tpS; patEval.ruleS = ruleS; patEval.TGS = TGS;
}
// ---------------- Kursziele je Szenario (Chartmuster: Ausbruch oben/unten; Elliott: Welle 3, Welle 5, Korrektur)
// Gefragt ist nicht die Richtung, sondern: WENN das Szenario eintritt, wird das Kursziel erreicht, bevor die Gegenseite (Stop) fällt?
// Ausgewertet: Ziel vor Stop, Stop zuerst, Zeit abgelaufen; dazu „Zielstrecke“ = wie weit der Kurs in Zielrichtung kam (100 % = genau am Ziel).
const EW_KIND = {3: 'Welle 3', 5: 'Welle 5', 7: 'Korrektur'}, EW_DEG = {3: 'klein', 6: 'mittel', 12: 'groß'};
// Auswertung einer Zielzone: Kurs läuft ab Kerze j in Richtung d. Innerhalb des Zeitfensters (bis j + W) wird verfolgt:
//  wende  – das Extrem der Bewegung liegt IN der Zone und danach läuft der Kurs mindestens ⅓ der Strecke zurück (Wende gefunden)
//  durch  – Zone erreicht, Kurs läuft darüber hinaus (bzw. konsolidiert dort und läuft weiter) – Ziel erfüllt, aber keine Wende
//  vorher – Kurs dreht, bevor er die Zone erreicht (oder der Stop fällt zuerst)
//  offen  – Zeitfenster reicht über das Datenende hinaus und noch nichts entschieden
// Mehrfaches Anlaufen der Zone ist erlaubt: gezählt wird, wie oft der Kurs vor dem endgültigen Extrem in die Zone lief.
function zoneScan(c, j, d, near, far, stop, W){
  const n = c.length, e0 = c[j][4]; if (!(Math.abs(near - e0) > 0)) return null;
  const end = Math.min(n - 1, j + W); if (j + 1 > end) return null;
  let ext = e0, ei = j, touch = 0, inZ = false, reached = false, stopped = false;
  for (let q = j + 1; q <= end; q++) { const hi = c[q][2], lo = c[q][3], x = d > 0 ? hi : lo;
    if (!reached && stop != null && (d > 0 ? lo <= stop : hi >= stop)) { stopped = true; break; }
    if (d > 0 ? x > ext : x < ext) { ext = x; ei = q; }
    const nowIn = d > 0 ? hi >= near : lo <= near; if (nowIn && !inZ) touch++; inZ = nowIn; if (nowIn) reached = true; }
  if (stopped) return {res: 'vorher', touch: 0, reach: Math.abs(ext - e0) / Math.abs(near - e0)};
  if (!reached) return {res: j + W > n - 1 ? 'offen' : 'vorher', touch: 0, reach: Math.abs(ext - e0) / Math.abs(near - e0)};
  const beyond = d > 0 ? ext > far : ext < far;
  if (beyond) return {res: 'durch', touch, reach: Math.abs(ext - e0) / Math.abs(near - e0)};
  // Wende? Nach dem Extrem mindestens ⅓ der Strecke zurück (innerhalb nochmal W Kerzen)
  const back = Math.abs(ext - e0) / 3; let rev = false;
  for (let q = ei + 1; q <= Math.min(n - 1, ei + W); q++) { if (d > 0 ? ext - c[q][3] >= back : c[q][2] - ext >= back) { rev = true; break; }
    if (d > 0 ? c[q][2] > far : c[q][3] < far) break; }
  if (rev) return {res: 'wende', touch, reach: Math.abs(ext - e0) / Math.abs(near - e0)};
  return {res: ei + W > n - 1 ? 'offen' : 'durch', touch, reach: Math.abs(ext - e0) / Math.abs(near - e0)};
}
const TG0 = () => ({n: 0, wende: 0, durch: 0, vorher: 0, offen: 0, tch: 0});
function tgtAdd(S, key, r){ if (!r) return; const o = (S[key] = S[key] || TG0()); o[r.res]++; if (r.res !== 'offen') { o.n++; if (r.res !== 'vorher') o.tch += r.touch; } }
function tgtCollect(ind, T, tf, TGS){
  const c = T.c, pre = T.pre || 0, S = (TGS[tf] = TGS[tf] || {});
  const pat = (ind.pat || []).filter(e => e[2] && e[4] != null).map(e => [e, false]).concat((ind.palt || []).map(e => [e, true]));
  pat.forEach(([e, alt]) => { const [i, code, d, lvl, tgt, pts, ln] = e, j = i + pre; if (j < 0 || j >= c.length) return;
    const ys = (ln || []).map(x => x[3]), k0 = pts && pts.length ? Math.min(...pts.map(p => p[0])) + pre : j - 10;
    let stop = ys.length > 1 ? (d > 0 ? Math.min(...ys) : Math.max(...ys)) : pts && pts.length ? (d > 0 ? Math.min(...pts.map(p => p[1])) : Math.max(...pts.map(p => p[1]))) : null;
    if (stop != null && (d > 0 ? stop >= c[j][4] : stop <= c[j][4])) stop = null;
    const meas = Math.abs(tgt - lvl), Dm = Math.max(3, j - k0), hl = lvl > 0 ? Math.log(1 + meas / lvl) : 0; if (!(hl > 0)) return;
    tgtAdd(S, `M|${code}|${d > 0 ? 'up' : 'dn'}|${alt ? 1 : 0}`, zoneScan(c, j, d, lvl * Math.exp(d * 0.8 * hl), lvl * Math.exp(d * 1.2 * hl), stop, Math.min(400, Math.max(10, Math.round(2.5 * Dm))))); });
  (ind.ewt || []).forEach(([i, deg, kind, a, b, inv, res, qe, st]) => { const j = i + pre; if (j < 0 || j >= c.length) return;
    const d = (kind > 0 ? 1 : -1) * (Math.abs(kind) === 7 ? -1 : 1), near = d > 0 ? Math.min(a, b) : Math.max(a, b);
    const far = d > 0 ? Math.max(a, b) : Math.min(a, b);
    tgtAdd(S, `E|${Math.abs(kind)}|${d > 0 ? 'up' : 'dn'}|${deg}`, zoneScan(c, j, d, near, far, inv, Math.min(400, Math.max(10, 2 * EW_DREF(kind, i, st))))); });
}
const pc0 = (a, b) => Math.round(100 * a / b);
const tgtTxt = o => !o || !o.n ? '–' : `Ziel erreicht ${pc0(o.wende + o.durch, o.n)} % (davon Wende in der Zone ${pc0(o.wende, o.n)} %, weitergelaufen ${pc0(o.durch, o.n)} %) · vorher gedreht/Stop ${pc0(o.vorher, o.n)} %${o.wende + o.durch ? ` · Ø ${(o.tch / (o.wende + o.durch)).toFixed(1).replace('.', ',')} Anläufe` : ''} (${o.n}×${o.n < 10 ? ', zu wenige' : ''}${o.offen ? `, ${o.offen} offen` : ''})`;
const tgtName = (k, names) => { const [t, a, dir, x] = k.split('|');
  return t === 'M' ? `${names[a] || a}: Ausbruch ${dir === 'up' ? 'oben' : 'unten'}${x === '1' ? ' (Gegen-Szenario)' : ''}` : `Elliott ${EW_KIND[a]} ${dir === 'up' ? '↑' : '↓'} (${EW_DEG[x] || x})`; };
function tgtSum(TGS){ const all = {}; Object.values(TGS).forEach(S => Object.entries(S).forEach(([k, o]) => { const A = (all[k] = all[k] || TG0()); Object.keys(A).forEach(x => A[x] += o[x] || 0); })); return all; }
function tgtTable(TGS, names){
  const all = tgtSum(TGS), keys = Object.keys(all).sort((a, b) => a[0] === b[0] ? all[b].n - all[a].n : a < b ? 1 : -1);
  const cell = (o, v, good) => { if (!o || !o.n) return '<td class="v"><span class="mut">–</span></td>'; const q = pc0(v, o.n);
    return `<td class="v"><b class="${o.n < 10 ? '' : good ? (q >= 50 ? 'up' : q <= 25 ? 'dn' : '') : ''}">${q} %</b></td>`; };
  return `<h4 style="margin:12px 0 4px">Zielzonen je Szenario (alle Zeitrahmen zusammen)</h4><div class="tradew"><table class="rank pe tgtb"><tr><th>Szenario</th><th>Fälle</th><th>Ziel erreicht</th><th>Wende in Zone</th><th>weiter­gelaufen</th><th>vorher gedreht</th><th>Ø Anläufe</th></tr>
    ${keys.map(k => { const o = all[k]; return `<tr><td>${esc(tgtName(k, names))}</td><td class="v">${o.n}${o.n < 10 ? '<br><small class="mut">zu wenige</small>' : ''}</td>${cell(o, o.wende + o.durch, true)}${cell(o, o.wende, true)}${cell(o, o.durch)}${cell(o, o.vorher)}<td class="v">${o.wende + o.durch ? (o.tch / (o.wende + o.durch)).toFixed(1).replace('.', ',') : '–'}</td></tr>`; }).join('')}</table></div>
    <span class="mut">Nicht die Richtung wird bewertet, sondern die Zielzone, falls das Szenario eintritt. Chartmuster: Zone 0,8–1,2 × Musterhöhe ab Ausbruch, Zeitfenster bis 2,5 × Musterlänge, Stop = andere Seite des Musters.
    Elliott: Welle 3 ≈ 1,0–1,618 × Welle 1, Welle 5 ≈ 0,618–1,0 × Welle 1, Korrektur 38,2–61,8 % des Impulses; Zeitfenster bis 2 × Dauer der Vergleichswelle, Stop = Ende der Vorwelle.
    „Wende in Zone“ = das Hoch bzw. Tief lag in der Zone und der Kurs lief danach mindestens ⅓ der Strecke zurück. „Weitergelaufen“ = Ziel erreicht, Kurs lief (evtl. nach einer Pause) darüber hinaus – für Chartmuster ebenfalls ein Erfolg. Mehrere Anläufe an die Zone sind erlaubt. Gegen-Szenario = Muster brach zur „falschen“ Seite aus.</span>`;
}
// ---------------- Lange Kerzen und lange Dochte: wie oft, wie stark, was passiert danach (getrennt nach Richtung und Docht)
// Lang = Körper ≥ 2 × ATR(14) bzw. Docht ≥ 1,5 × ATR und ≥ 50 % der Kerzenspanne. ATR nur aus den Kerzen davor.
function candleStats(T){
  const c = T.c, n = c.length; if (n < 200) return null; const H = [1, 5, 20], atr = new Array(n).fill(null); let a = null;
  for (let i = 1; i < n; i++) { const tr = Math.max(c[i][2] - c[i][3], Math.abs(c[i][2] - c[i - 1][4]), Math.abs(c[i][3] - c[i - 1][4])); a = a == null ? tr : a + (tr - a) / 14; atr[i] = a; }
  const G = {}, add = (k, i, sz) => { const g = (G[k] = G[k] || {n: 0, sz: 0, f: H.map(() => [0, 0, 0])}); g.n++; g.sz += sz;
    H.forEach((h, q) => { if (i + h < n) { const r = (c[i + h][4] / c[i][4] - 1) * 100; g.f[q][0]++; g.f[q][1] += r; if (r > 0) g.f[q][2]++; } }); };
  for (let i = 20; i < n; i++) { const A = atr[i - 1]; if (!A) continue; const [, , hi, lo, cl] = c[i], op = c[i][1], body = Math.abs(cl - op), rg = hi - lo; if (!(rg > 0)) continue;
    add('alle Kerzen', i, rg / c[i - 1][4] * 100);
    const uw = hi - Math.max(op, cl), lw = Math.min(op, cl) - lo, big = body >= 2 * A, longU = uw >= 1.5 * A && uw >= 0.5 * rg, longL = lw >= 1.5 * A && lw >= 0.5 * rg;
    if (big) { const up = cl > op, wick = up ? uw >= 0.5 * body : lw >= 0.5 * body;
      add(`lange ${up ? 'grüne' : 'rote'} Kerze${wick ? ` mit Gegendocht (${up ? 'oben' : 'unten'})` : ' ohne Gegendocht'}`, i, body / op * 100); }
    if (longU) add('langer Docht oben', i, uw / c[i - 1][4] * 100);
    if (longL) add('langer Docht unten', i, lw / c[i - 1][4] * 100); }
  return {H, G, n};
}
function candleRows(S){ if (!S) return [];
  const base = S.G['alle Kerzen'], f = (g, q) => g.f[q][0] ? `${g.f[q][1] / g.f[q][0] >= 0 ? '+' : ''}${(g.f[q][1] / g.f[q][0]).toFixed(2).replace('.', ',')} % (${Math.round(100 * g.f[q][2] / g.f[q][0])} % steigend)` : '–';
  return Object.keys(S.G).map(k => { const g = S.G[k];
    return {k, n: g.n, per: g.n / S.n * 1000, sz: g.sz / g.n, cols: S.H.map((h, q) => f(g, q)), base: k === 'alle Kerzen'}; }); }
function candleText(T){ const S = candleStats(T); if (!S) return []; const L = [`Art | Anzahl | je 1000 Kerzen | Ø Größe % | danach ${S.H.map(h => h + ' Kerze' + (h > 1 ? 'n' : '')).join(' | danach ')}`];
  candleRows(S).forEach(r => L.push([r.k, r.n, r.per.toFixed(1).replace('.', ','), r.sz.toFixed(1).replace('.', ','), ...r.cols].join(' | ')));
  L.push('Zum Vergleich steht „alle Kerzen“ (normaler Verlauf). Nur sinnvoll, wenn eine Art mehrere Dutzend Fälle hat.'); return L; }
function candleRender(){ const box = $('cdl'); if (!box || !G || !G.T) return; const S = candleStats(G.T);
  if (!S) { box.innerHTML = '<span class="mut">Zu wenig Kerzen.</span>'; return; }
  box.innerHTML = `<div class="tradew"><table class="rank pe"><tr><th>Art</th><th>Anzahl</th><th>Ø Größe</th>${S.H.map(h => `<th>nach ${h}</th>`).join('')}</tr>
    ${candleRows(S).map(r => `<tr${r.base ? ' class="mut"' : ''}><td>${esc(r.k)}</td><td class="v">${r.n}<br><small class="mut">${r.per.toFixed(1).replace('.', ',')} / 1000</small></td><td class="v">${r.sz.toFixed(1).replace('.', ',')} %</td>${r.cols.map(x => `<td class="v">${x.replace(' (', '<br><small class="mut">(').replace(')', ')</small>')}</td>`).join('')}</tr>`).join('')}</table></div>
    <span class="mut">Zeitrahmen ${TFL[ctf] || ctf}. Lang = Körper ≥ 2 × ATR bzw. Docht ≥ 1,5 × ATR und mindestens halbe Kerzenspanne. „Nach h“ = Ø Kursänderung h Kerzen später und wie oft der Kurs dann höher stand. Vergleich mit „alle Kerzen“ zeigt, ob danach wirklich etwas Besonderes passiert.</span>`; }
// Szenarien an der letzten Kerze: je offenem Chartmuster zwei Ziele (Ausbruch oben/unten), je laufender Elliott-Zählung eine Zielzone
// Zielzonen: Preisbereich × großzügiges Zeitfenster (½ bis 2 × Vergleichsdauer). Chartmuster: Zone 0,8–1,2 × Musterhöhe ab Ausbruchslinie,
// Vergleichsdauer = Musterlänge. Elliott: Fibonacci-Zone, Vergleichsdauer = geschätzte Dauer der Vergleichswelle (Welle 1 bzw. Impuls).
const EW_DREF = (kind, i, st) => Math.max(3, Math.round((i - st) / ({3: 2, 5: 4, 7: 1}[Math.abs(kind)] || 2)));
function scenNow(ind, T){
  const out = [], pre = (T && T.pre) || 0, names = D.patnames || {}, n = T ? T.c.length : 0;
  (ind.popen || []).filter(o => !patHide.has(o[0])).forEach(([code, dir, k0, up, lo, meas]) => {
    const nm = names[code] || code, Dm = Math.max(3, n - 1 - (k0 + pre)), w0 = n - 1 + Math.round(0.5 * Dm), w1 = n - 1 + Math.round(2.5 * Dm);
    const hl = Math.log(1 + meas / Math.max(1e-12, Math.min(up, lo)));   // Höhe prozentual (auch bei großen Mustern nie unter null)
    [[1, up, lo], [-1, lo, up]].forEach(([d, trig, stop]) => { const a = trig * Math.exp(d * 0.8 * hl), b = trig * Math.exp(d * 1.2 * hl), tg = trig * Math.exp(d * hl);
      if (!(trig > 0) || !(Math.min(a, b) > 0)) return;
      out.push({t: 'M', key: `M|${code}|${d > 0 ? 'up' : 'dn'}|${dir === d || !dir ? 0 : 1}`, d, j: k0 + pre, a, b, tgt: tg, trig, stop, w0, w1, lab: `${nm}: ${d > 0 ? '↑' : '↓'} Ziel ${price(Math.min(a, b))}–${price(Math.max(a, b))}`,
        txt: `${nm} – Ausbruch ${d > 0 ? 'oben über' : 'unten unter'} ${price(trig)} → Zielzone ${price(Math.min(a, b))}–${price(Math.max(a, b))} (klassisch ${price(tg)}), Stop ${d > 0 ? 'unter' : 'über'} ${price(stop)}${dir === d ? ' · erwartete Richtung' : ''}`}); }); });
  (ind.ewt || []).filter(e => e[6] === -2).sort((x, y) => y[0] - x[0]).slice(0, 6).forEach(([i, deg, kind, a, b, inv, res, qe, st]) => { const d = (kind > 0 ? 1 : -1) * (Math.abs(kind) === 7 ? -1 : 1), lo = Math.min(a, b), hi = Math.max(a, b);
    const nm = `Elliott ${EW_KIND[Math.abs(kind)]} ${d > 0 ? '↑' : '↓'} (${EW_DEG[deg] || deg})`, Dr = EW_DREF(kind, i, st), w0 = i + pre + Math.round(0.5 * Dr), w1 = i + pre + 2 * Dr;
    const px = T.c[n - 1][4]; if (!(lo > 0) || hi > 3 * px || lo < px / 3) { out.push({t: 'X', txt: `${nm} – Ziel ${price(lo)}–${price(hi)} liegt mehr als Faktor 3 vom Kurs entfernt, nicht eingezeichnet (bei so großen Wellen ist die Zählung nicht belastbar)`}); return; }
    out.push({t: 'E', key: `E|${Math.abs(kind)}|${d > 0 ? 'up' : 'dn'}|${deg}`, d, j: i + pre, a, b, stop: inv, w0, w1, lab: `${nm}: ${price(lo)}–${price(hi)}`, txt: `${nm} – Wendezone ${price(lo)}–${price(hi)}, ungültig ${d > 0 ? 'unter' : 'über'} ${price(inv)}`}); });
  return out;
}
// Berührungen in Gruppen: 2 (nur die zwei Wendepunkte), 3, 4, 5+ (0/1 = Linie ohne Zusatzberührung → wie 2)
const TP_B = ['2', '3', '4', '5+'];
const tpBucket = t => { t = t || 0; return t >= 5 ? '5+' : t <= 2 ? '2' : String(t); };
const tpTxt = B => !B || !B[0] ? '–' : `${Math.round(100 * B[1] / B[0])} % (${B[0]}×${B[0] < 10 ? ', zu wenige' : ''})`;
function tpTable(tpS, ruleS, names){
  const sum = code => { const o = {}; Object.values(tpS[code]).forEach(T2 => Object.entries(T2).forEach(([b, B]) => { const S = (o[b] = o[b] || [0, 0]); S[0] += B[0]; S[1] += B[1]; })); return o; };
  const codes = Object.keys(tpS).sort((a, b) => Object.values(sum(b)).reduce((x, B) => x + B[0], 0) - Object.values(sum(a)).reduce((x, B) => x + B[0], 0));
  const all = {}; codes.forEach(cd => Object.entries(sum(cd)).forEach(([b, B]) => { const S = (all[b] = all[b] || [0, 0]); S[0] += B[0]; S[1] += B[1]; }));
  const rs = Object.values(ruleS).reduce((a, r) => a.map((x, k) => x + r[k]), [0, 0, 0, 0]);
  const cell = B => { if (!B || !B[0]) return '<td class="v"><span class="mut">–</span></td>'; const q = Math.round(100 * B[1] / B[0]);
    return `<td class="v"><b class="${B[0] < 10 ? '' : q >= 55 ? 'up' : q <= 45 ? 'dn' : ''}">${q} %</b><br><small class="mut">${B[0]}×${B[0] < 10 ? ' · zu wenige' : ''}</small></td>`; };
  return `<h4 style="margin:12px 0 4px">Trefferquote nach Berührungen (alle Zeitrahmen zusammen)</h4><div class="tradew"><table class="rank pe tpb"><tr><th>Muster</th>${TP_B.map(b => `<th>${b} Ber.</th>`).join('')}</tr>
    <tr><td><b>alle Muster</b></td>${TP_B.map(b => cell(all[b])).join('')}</tr>
    ${codes.map(cd => `<tr><td>${esc(names[cd] || cd)}</td>${TP_B.map(b => cell(sum(cd)[b])).join('')}</tr>`).join('')}</table></div>
    <span class="mut">Berührungen = kleinste Zahl je Musterlinie (Docht innerhalb 0,3 ATR). Mit Berührungs-Regel ${tpTxt([rs[2], rs[3]])} gegenüber ohne ${tpTxt([rs[0], rs[1]])}. Unter 10 Fällen ist die Quote kaum aussagekräftig.</span>`;
}
// Was nach einem Muster passiert (alle Zeitrahmen dieses Coins zusammen) und was in den Fehlfällen geschah
function outTable(o3, names){
  const pc = (a, n) => n ? Math.round(100 * a / n) + ' %' : '–';
  const rows = Object.entries(o3).sort((a, b) => b[1].n - a[1].n);
  return `<b style="display:block;margin-top:12px">Was danach passiert (20 Kerzen nach dem Ausbruch, alle Zeitrahmen)</b>
    <div class="tradew"><table class="rank pe"><tr><th>Muster</th><th>Fälle</th><th>nach oben</th><th>seitwärts</th><th>Absturz</th><th>Fehlfälle</th><th>davon Gegen­ausbruch</th><th>davon nur seitwärts</th></tr>
    ${rows.map(([code, O]) => `<tr><td>${esc(names[code] || code)}</td><td class="v">${O.n}</td><td class="v up">${pc(O.up, O.n)}</td><td class="v">${pc(O.side, O.n)}</td><td class="v dn">${pc(O.dn, O.n)}</td>
      <td class="v">${O.fail}</td><td class="v">${pc(O.gegen, O.fail)}</td><td class="v">${pc(O.failSide, O.fail)}</td></tr>`).join('')}</table></div>
    <span class="mut">„Seitwärts“ = Kurs nach 20 Kerzen weniger als die halbe typische 20-Kerzen-Bewegung des Zeitrahmens verändert. Fehlfall = Kurs nicht in erwarteter Richtung;
    Gegenausbruch = der Kurs durchbrach innerhalb von 20 Kerzen die andere Seite des Musters (z. B. bei einem Doppelboden unter die beiden Tiefs).
    Ist der Gegenausbruch bei einem Muster häufig, ist er ein wiederkehrendes Szenario – genau das nutzt die Strategie „Doppel-Szenario“. Unter ~20 Fällen ist alles stark vom Zufall geprägt.</span>`;
}
// ---- Vorlauf zwischen Coins (Server-Auswertung): Rendite des Vorläufers in Kerze t gegen die des Folgers in Kerze t+Versatz
let llTf = store('llTf') || '1h';
const LLTF = {'1h': 3600, '4h': 14400, '1d': 86400};
const llOK = r => Math.sign(r[3]) === Math.sign(r[4]) && Math.abs(r[4]) >= 0.03;
function llRender(){
  const box = $('ll'), sel = $('llsel'); if (!box) return; const LL = D.leadlag || {};
  if (!Object.keys(LL).length) { box.innerHTML = '<span class="mut">Noch keine Daten – erst nach dem nächsten GitHub-Lauf mit Version 44.</span>'; sel.innerHTML = ''; return; }
  if (!LL[llTf]) llTf = Object.keys(LL)[0];
  sel.innerHTML = Object.keys(LL).map(tf => `<button class="chip sm${tf === llTf ? ' on' : ''}" data-ll="${tf}">${TFL[tf] || tf}</button>`).join('');
  const rows = LL[llTf] || [], f2 = v => (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(2).replace('.', ',');
  const ok = rows.filter(llOK).length;
  box.innerHTML = `<div class="tradew"><table class="rank"><tr><th>Vorläufer</th><th>Folger</th><th>Versatz</th><th>Lernzeitraum</th><th>Prüfzeitraum</th><th>Gleichlauf</th><th>bestätigt</th></tr>
    ${rows.map(r => `<tr><td><b>${esc(r[0])}</b></td><td>${esc(r[1])}</td><td class="v">${r[2]} ${r[2] === 1 ? 'Kerze' : 'Kerzen'}<br><small class="mut">${dur(r[2] * LLTF[llTf])}</small></td>
      <td class="v">${f2(r[3])}</td><td class="v ${llOK(r) ? 'up' : 'dn'}">${f2(r[4])}</td><td class="v mut">${f2(r[5])}</td><td class="v">${llOK(r) ? '<span class="up">✓</span>' : '<span class="dn">✗</span>'}</td></tr>`).join('')}</table></div>
    <span class="mut">${ok} von ${rows.length} Paaren bestätigt (gleiches Vorzeichen und mindestens 0,03 auch im Prüfzeitraum).
    Lesart: Korrelation der Rendite des Vorläufers in einer Kerze mit der Rendite des Folgers so viele Kerzen später. Positiv = der Folger zieht nach, negativ = er dreht eher zurück.
    Zum Vergleich „Gleichlauf“: wie stark beide in derselben Kerze zusammen laufen (meist 0,5–0,9). Werte um 0,05 sind schwach – ob sie nach Gebühren handelbar sind,
    zeigt der Indikator „Vorlauf durch Bitcoin“ mit seinen Trefferquoten.</span>`;
}
document.addEventListener('click', e => { const b = e.target.closest('[data-ll]'); if (!b) return; llTf = b.dataset.ll; store('llTf', llTf); llRender(); });
document.addEventListener('toggle', e => { if (e.target && e.target.dataset && e.target.dataset.k === 'll' && e.target.open) llRender(); }, true);
document.addEventListener('toggle', e => { if (e.target && e.target.dataset && e.target.dataset.k === 'pool' && e.target.open) { const b = $('pool'); if (b) b.innerHTML = poolHtml(); } }, true);
document.addEventListener('toggle', e => { if (e.target && e.target.dataset && e.target.dataset.k === 'live' && e.target.open) liveRender(); }, true);
document.addEventListener('toggle', e => { if (e.target && e.target.dataset && e.target.dataset.k === 'paper' && e.target.open) paperRender(); }, true);
// ---- v60: Papierdepot – sechs feste Strategien laufen ab dem ersten gespeicherten Live-Score (Bitcoin, Tageschart) mit,
// mit FESTEN Einstellungen (nicht nachträglich optimiert). Die Kombi nutzt nur die Scores, die der Server damals wirklich ausgegeben hat.
// v61: Trendfolge mit Realized-Price-Baustein; zusätzlich Trendfolge Plus auf dem Wochenchart (dort hielt sie auch ohne Zyklus)
const PAPER = [['hold', 'Halten (Messlatte)', {}], ['cashrf', 'Bargeld mit Zins', {}], ['trendx', 'Trendfolge Plus mit Zyklus (Tag)', {trN: 100, wF: 1, stg: 3, vtT: 0, cyA: 1, rpB: 1}],
  ['trendxn', 'Trendfolge Plus ohne Zyklus (Tag)', {trN: 100, wF: 1, stg: 3, vtT: 0, rpB: 1}], ['trendxw', 'Trendfolge Plus ohne Zyklus (Woche)', {trN: 30, wF: 0, stg: 3, vtT: 0, rpB: 1}],
  ['mix', 'Mix der Besten (monatlich)', {}], ['combo', 'Kombi (Live-Score)', {trN: 100}], ['r200', '200-Tage + Realized Price, Gewinne nach 1 Jahr (ab v66)', {}],
  ['r200t', 'Favorit 1: 200-Tage + RP + Nachlauf-Stop 25 % + Warteregel (ab v67)', {rp: 1, trail: 1, txH: 1, rate: 0}], ['tfpv', 'Favorit 2: Trendfolge Plus ohne Zyklus + Warteregel + RP + Schwankung (ab v67)', {trN: 100, wF: 1, stg: 3, vtT: 60, rpB: 1, txH: 1}],
  ['tilt', 'Neigung 60–100 % (200-Tage + RP, Warteregel, ab v67)', {tilt: 0.6, rp: 1, txH: 1, rate: 0}]];
async function paperCalc(){
  const m = D.coins.find(x => x.s === 'BTC'); if (!m) return null;
  if (!cache[m.f]) { const r = await fetch('data/' + m.f + '.json?v=' + encodeURIComponent(D.updated)); if (!r.ok) return null; cache[m.f] = await r.json(); }
  const X = cache[m.f].tf && cache[m.f].tf['1d']; if (!X || !X.c) return null; const c = X.c.slice(0, -1), n = c.length;   // nur abgeschlossene Tage
  let L = null; try { const r = await fetch('data/livelog.json?v=' + encodeURIComponent(D.updated)); if (r.ok) L = await r.json(); } catch (e) {}
  const rows = L && L.e && L.e.BTC && L.e.BTC['1d']; if (!rows || !rows.length) return {wait: true};
  const zm = new Map(rows.map(x => [x[0], x[1]])), t0 = rows[0][0], i0 = c.findIndex(k => k[0] >= t0); if (i0 < 0 || i0 >= n - 1) return {wait: true, start: t0};
  const Zl = new Array(n).fill(null); let last = null; for (let j = i0; j < n; j++) { if (zm.has(c[j][0])) last = zm.get(c[j][0]); Zl[j] = last ?? 50; }
  const Z50 = new Array(n).fill(50), base = Object.assign({}, SIMDEF, {budget: 10000, taxP: 0, taxC: 0, freeC: 0, freeP: 0, start: new Date(c[i0][0] * 1000).toISOString().slice(0, 10)});
  const loadInd = async tf => { const ik = m.f + '_' + tf; if (!indCache[ik]) { try { const r = await fetch('data/ind/' + ik + '.json?v=' + encodeURIComponent(D.updated)); indCache[ik] = r.ok ? await r.json() : {v: {}}; } catch (e) { indCache[ik] = {v: {}}; } } return indCache[ik]; };
  const ind1d = await loadInd('1d'), keepM = MCTX;
  const run = (st, sp, Z) => { MCTX = {ind: ind1d, pre: X.pre || 0, lv: (j, v) => v}; try { return simCore(c, Z, i0, n - 1, Object.assign({}, base, sp, {strat: st})); } finally { MCTX = keepM; } };
  // Wochenchart: eigene Kerzen (nur abgeschlossene Wochen), Wert am letzten Wochenschluss
  const XW = cache[m.f].tf['1w'], cw = XW && XW.c ? XW.c.slice(0, -1) : null, ind1w = cw ? await loadInd('1w') : null;
  // v62: Start = letzte Woche, die bis zum Starttag schon abgeschlossen war; danach nur abgeschlossene Wochen
  let iw = -1; if (cw) cw.forEach((k, q) => { if (k[0] + 604800 <= c[i0][0] + 86400) iw = q; });
  const runW = sp => { if (!cw || iw < 0 || iw >= cw.length - 1) return null;
    MCTX = {ind: ind1w, pre: XW.pre || 0, lv: (j, v) => v}; try { return simCore(cw, new Array(cw.length).fill(50), iw, cw.length - 1, Object.assign({}, base, sp, {strat: 'trendxn'})); } finally { MCTX = keepM; } };
  const out = {start: c[i0][0], days: n - 1 - i0, res: []}, eqs = {};
  for (const [st, nm, sp] of PAPER) { try {
      if (st === 'mix') { const parts = ['trendx', 'trend', 'hold'].map(x => run(x, x === 'trendx' ? PAPER[2][2] : {trN: 100}, Z50).eq), K = 3, Lm = 30; let p = null, lastR = i0; const eq = new Array(n).fill(null);
        for (let j = i0; j < n; j++) { if (parts.some(a => a[j] == null)) continue; if (!p) { p = [10000 / K, 10000 / K, 10000 / K]; eq[j] = 10000; continue; }
          p = p.map((v, q) => v * (parts[q][j] / parts[q][j - 1])); const tot = p.reduce((a, b) => a + b, 0); eq[j] = tot; if (j - lastR >= Lm) { p = [tot / K, tot / K, tot / K]; lastR = j; } }
        eqs[st] = eq; out.res.push({st, nm, v: eq[n - 1], tr: null, rows: []}); continue; }
      if (st === 'r200' || st === 'r200t' || st === 'tilt') { const R = ruleSim({c, pre: X.pre || 0}, ind1d, '1d', i0, 10000, st === 'r200' ? {rp: 1, txH: 1, rate: 0} : sp); eqs[st] = R.eq; out.res.push({st, nm, v: R.eq[n - 1], tr: R.trades, rows: []}); continue; }
      if (st === 'trendxw') { if (!cw) { out.res.push({st, nm, err: 'keine Wochendaten'}); continue; }
        const R = runW(sp); if (!R) { const nx = iw >= 0 ? cw[iw][0] + 2 * 604800 : null; out.res.push({st, nm, v: 10000, btc: 0, tr: 0, rows: [], note: 'wartet auf die erste abgeschlossene Woche' + (nx ? ' (' + fmtDate(nx) + ')' : '')}); continue; }
        const v = R.eq[R.eq.length - 1], hv = cw[cw.length - 1][4] / cw[iw][4];
        out.res.push({st, nm, v, btcW: (v / 10000 / hv - 1) * 100, tr: R.rows.length, rows: R.rows.slice(-4), note: 'Wochenkerzen – Vergleich mit Halten über dieselben Wochen'}); continue; }
      const R = run(st === 'tfpv' ? 'trendxn' : st, sp, st === 'combo' ? Zl : Z50); eqs[st] = R.eq; out.res.push({st, nm, v: R.eq[n - 1], tr: R.rows.length, rows: R.rows.slice(-4)}); } catch (e) { out.res.push({st, nm, err: String(e)}); } }
  const H = out.res.find(r => r.st === 'hold'); out.res.forEach(r => { if (r.btcW != null) r.btc = r.btcW; else if (r.v != null && H && H.v) r.btc = (r.v / H.v - 1) * 100; });
  return out; }
function paperTable(o, txt){
  if (!o) return txt ? 'keine Daten' : '<p class="note">Keine Daten.</p>';
  if (o.wait) return (txt ? '' : '<p class="note">') + 'Das Papierdepot startet mit dem ersten gespeicherten Tages-Score und braucht mindestens einen abgeschlossenen Tag danach.' + (txt ? '' : '</p>');
  const f = v => v == null ? '–' : Math.round(v).toLocaleString('de-DE'), g = v => v == null ? '–' : (v >= 0 ? '+' : '') + v.toFixed(1).replace('.', ',') + ' %';
  const head = `Start ${fmtDate(o.start)}, ${o.days} abgeschlossene Tage, je 10.000 Startbudget, feste Einstellungen, ohne Steuern. Aussagekräftig erst nach vielen Monaten – mit einer Auf- und einer Abwärtsphase.`;
  if (txt) return head + '\n' + o.res.map(r => `${r.nm}: ${f(r.v)} · ${r.btc == null ? '' : 'gegen Halten ' + g(r.btc) + ' BTC'}${r.tr != null ? ` · ${r.tr} Buchungen` : ''}${r.rows && r.rows.length ? ' · zuletzt: ' + r.rows.map(x => `${fmtDate(x[0])} ${x[1]}`).join('; ') : ''}${r.note ? ' · ' + r.note : ''}${r.err ? ' · Fehler: ' + r.err : ''}`).join('\n');
  return `<p class="note">${head}</p><div class="tradew"><table class="mem"><tr class="ih"><th>Strategie</th><th class="v">Wert</th><th class="v">gegen Halten (BTC)</th><th>zuletzt</th></tr>` +
    o.res.map(r => `<tr><td>${esc(r.nm)}</td><td class="v">${f(r.v)}</td><td class="v"><b class="${(r.btc || 0) > 0 ? 'up' : (r.btc || 0) < 0 ? 'dn' : ''}">${g(r.btc)}</b></td><td>${r.rows && r.rows.length ? esc(r.rows.map(x => `${fmtDate(x[0])}: ${x[1]}`).join(' · ')) : esc(r.note || r.err || '–')}</td></tr>`).join('') + '</table></div>'; }
async function paperRender(){ const b = $('paper'); if (!b) return; b.innerHTML = '<span class="mut">rechnet …</span>'; try { b.innerHTML = paperTable(await paperCalc(), false); } catch (e) { b.innerHTML = '<span class="mut">Fehler: ' + esc(String(e)) + '</span>'; } }
// ---- v54: Langzeit-Auswertung der Muster über alle Coins (Server). Es zählen nur Muster mit ≥ 20 Fällen und ≥ 10 Punkten über Zufall.
const AMP_L = {tf: k => TFL[k] || k, qb: k => ({0: 'klein', 1: 'mittel', 2: 'groß'})[k] || k, tb: k => k === '5' ? '5+ Berührungen' : k + ' Berührungen'};
function poolRows(kind){ const P = D.patpool, NM = kind === 'C' ? D.cdlnames || {} : D.patnames || {}; if (!P || !P[kind]) return [];
  return Object.entries(P[kind]).map(([code, v]) => { const base = kind === 'C' ? code : code.slice(0, -1), d = kind === 'C' ? (NM[code] || [0, 0])[1] : code.endsWith('-') ? -1 : 1;
    const nm = kind === 'C' ? (NM[code] || [code])[0] : (NM[base] || base) + (code.endsWith('-') ? ' ↓' : ' ↑');
    return {code, nm, d, n: v[0], q: v[1], edge: v[2], w: v[3], tf: v[4] || {}}; }).sort((a, b) => b.w - a.w || b.edge - a.edge); }
function poolHtml(){ const P = D.patpool; if (!P) return '<p class="note">Die Langzeit-Auswertung läuft stückweise in den stündlichen Läufen an (etwa 10–20 Coins je Lauf) – nach einigen Stunden steht sie hier.</p>';
  const tab = kind => { const R = poolRows(kind); if (!R.length) return '<p class="note">noch keine Fälle</p>';
    return `<div class="tradew"><table class="mem"><tr class="ih"><th>Muster</th><th class="v">Fälle</th><th class="v">Treffer</th><th class="v">vs. Zufall</th><th class="v">Status</th><th class="v">bester Zeitrahmen</th></tr>
      ${R.map(r => { const bt = Object.entries(r.tf).filter(([, v]) => v[0] >= 20).sort((a, b) => b[1][1] - a[1][1])[0];
        return `<tr${r.w > 0 ? '' : ' class="mut"'}><td>${r.d > 0 ? '▲' : '▼'} ${esc(r.nm)}</td><td class="v">${r.n.toLocaleString('de-DE')}</td><td class="v">${Math.round(r.q)} %</td><td class="v"><b class="${r.edge >= 10 ? 'up' : r.edge <= -10 ? 'dn' : ''}">${r.edge >= 0 ? '+' : ''}${Math.round(r.edge)}</b></td>
        <td class="v">${r.w > 0 ? `<b class="up">zählt ×${r.w.toFixed(1).replace('.', ',')}</b>` : r.n < 20 ? 'zu wenige' : 'raus'}</td><td class="v">${bt ? `${TFL[bt[0]] || bt[0]} ${bt[1][1] >= 0 ? '+' : ''}${Math.round(bt[1][1])}` : '–'}</td></tr>`; }).join('')}</table></div>`; };
  const amp = kind => { const A = (P.amp || {})[kind]; if (!A) return ''; return Object.entries(A).filter(([, d]) => Object.keys(d).length).map(([dim, d]) =>
      `<p class="note"><b>${{tf: 'Zeitrahmen', qb: 'Ausprägung', tb: 'Berührungen'}[dim]}:</b> ` + Object.entries(d).map(([k, v]) => `${AMP_L[dim](k)} ${v[1] >= 0 ? '+' : ''}${String(v[1]).replace('.', ',')} Pkt. (${v[0].toLocaleString('de-DE')})`).join(' · ') + '</p>').join(''); };
  return `<p class="note">${P.coins} Coins ausgewertet, Zeitrahmen 4 Std bis 1 Monat, Jahre ${P.years[0] || '–'}–${P.years[1] || '–'}. Treffer: Kerzenmuster = Kurs 5 Kerzen später in erwarteter Richtung, Chartmuster = 20 Kerzen nach dem Ausbruch. Es zählen nur Muster mit mindestens 20 Fällen und mindestens 10 Prozentpunkten über Zufall – im Score immer nur mit Fällen aus den Jahren <i>vor</i> der jeweiligen Kerze.</p>
    <h5>Kerzenmuster</h5>${tab('C')}<p class="note">Verstärker-Prüfung (zählende Muster: Abweichung vom eigenen Durchschnitt, Fälle):</p>${amp('C')}
    <h5>Chartmuster</h5>${tab('P')}<p class="note">Verstärker-Prüfung:</p>${amp('P')}
    <p class="note">Verstärker wirken nur so weit, wie sie bisher wirklich mehr Treffer brachten (0,5- bis 1,5-fach).</p>`; }
function poolText(){ const P = D.patpool; if (!P) return ''; const L = [`${P.coins} Coins, Jahre ${P.years[0]}–${P.years[1]}, Zeitrahmen 4 Std–1 M. Zählt nur bei ≥ 20 Fällen und ≥ +10 Punkten über Zufall.`];
  ['C', 'P'].forEach(kind => { L.push(kind === 'C' ? '\nKerzenmuster | Fälle | Treffer % | vs. Zufall | Status | je Zeitrahmen (Fälle, vs. Zufall)' : '\nChartmuster | Fälle | Treffer % | vs. Zufall | Status | je Zeitrahmen (Fälle, vs. Zufall)');
    poolRows(kind).forEach(r => L.push([r.nm, r.n, Math.round(r.q), (r.edge >= 0 ? '+' : '') + Math.round(r.edge), r.w > 0 ? 'zählt ×' + r.w.toFixed(2).replace('.', ',') : r.n < 20 ? 'zu wenige' : 'raus',
      Object.entries(r.tf).map(([k, v]) => `${TFL[k] || k} ${v[0]}/${v[1] >= 0 ? '+' : ''}${Math.round(v[1])}`).join(', ')].join(' | ')));
    const A = (P.amp || {})[kind]; if (A) Object.entries(A).forEach(([dim, d]) => { if (Object.keys(d).length) L.push(`Verstärker ${{tf: 'Zeitrahmen', qb: 'Ausprägung', tb: 'Berührungen'}[dim]}: ` + Object.entries(d).map(([k, v]) => `${AMP_L[dim](k)} ${v[1] >= 0 ? '+' : ''}${v[1]} Pkt. (${v[0]})`).join(' · ')); }); });
  return L.join('\n'); }
// ---- v56: Kursregel-Strategien über die 10 größten Coins prüfen (walk-forward wie in der Rangliste, ohne Score)
const CROSS_S = ['combo', 'trendx', 'trendxn', 'trend', 'hhhl', 'lgap', 'hold'];
async function crossText(say){
  const coins = D.coins.filter(m => !m.idx).slice().sort((a, b) => (a.r || 999) - (b.r || 999)).slice(0, 10), res = {};
  for (const m of coins) { try { say && say(`Prüfung über die großen Coins … ${m.s}`);
      if (!cache[m.f]) { const r = await fetch('data/' + m.f + '.json?v=' + encodeURIComponent(D.updated)); if (!r.ok) continue; cache[m.f] = await r.json(); }
      const X = cache[m.f].tf && cache[m.f].tf['1d']; if (!X || !X.c || X.c.length < 400) continue; const c = X.c, Z = new Array(c.length).fill(50);
      // Score dieses Coins für die Kombi (wie in „Rangliste über alle Coins“)
      let Zc = null, ind = null; const ik = m.f + '_1d';
      if (X.ind) { if (!indCache[ik]) { try { const r = await fetch('data/ind/' + ik + '.json?v=' + encodeURIComponent(D.updated)); indCache[ik] = r.ok ? await r.json() : {v: {}}; } catch (e) { indCache[ik] = {v: {}}; } } ind = indCache[ik]; }
      try { Zc = zArr(X); } catch (e) { Zc = null; }
      for (const st of CROSS_S) { await new Promise(r => setTimeout(r, 0)); if (st === 'combo' && !Zc) continue;
        const keepM = MCTX; if (st === 'combo') MCTX = {ind, pre: X.pre || 0, lv: (j, v) => v};
        const i0c = st === 'combo' ? Math.max(0, Zc.findIndex(v => v != null)) : 0;
        let R = null; try { R = await rankStrat(c, st === 'combo' ? Zc : Z, st, i0c, null); } finally { MCTX = keepM; } if (R) { (res[m.s] = res[m.s] || {})[st] = R.oos; (res[m.s]._t = res[m.s]._t || {})[st] = R.trades; } } } catch (e) { console.log('cross', m.s, e); } }
  const syms = Object.keys(res); if (!syms.length) return 'keine Daten';
  const rel = (s_, st) => res[s_][st] == null || res[s_].hold == null ? null : ((1 + res[s_][st] / 100) / (1 + res[s_].hold / 100) - 1) * 100;
  const L = ['Strategie | schlägt Halten bei | Median mehr Coins als Halten | je Coin (mehr/weniger Coins als Halten)'];
  CROSS_S.filter(st => st !== 'hold').forEach(st => { const v = syms.map(s_ => [s_, rel(s_, st)]).filter(x => x[1] != null), srt = v.map(x => x[1]).sort((a, b) => a - b);
    L.push(`${sName(st)} | ${v.filter(x => x[1] > 0).length}/${v.length} Coins | ${srt.length ? (srt[srt.length >> 1] >= 0 ? '+' : '') + Math.round(srt[srt.length >> 1]) + ' %' : '–'} | ` + v.map(([s_, x]) => `${s_} ${x >= 0 ? '+' : ''}${Math.round(x)}${(res[s_]._t || {})[st] < 1 ? '°' : ''}`).join(', ')); });
  L.push('° = kaum gehandelt (draußen geblieben) – der Vorsprung kommt dann nur daher, dass der Coin selbst gefallen ist.');
  L.push('Was auf vielen Coins vorn liegt, ist glaubwürdiger als ein Sieg nur bei Bitcoin. Die Kombi läuft hier mit dem Score des jeweiligen Coins (ohne Top-Indikator-Auswahl).');
  return L.join('\n'); }
// ---- v54: Live-Protokoll – was passierte nach den Scores, die der Server damals wirklich ausgegeben hat?
// Anzeige wie überall auf der Seite: niedrig = Kaufen (angezeigt = 100 − intern)
const LIVE_Z = [['Kaufzone (≤ 20)', z => z >= 80], ['eher Kauf (20–40)', z => z >= 60 && z < 80], ['neutral (40–60)', z => z > 40 && z < 60], ['eher Verkauf (60–80)', z => z > 20 && z <= 40], ['Verkaufszone (≥ 80)', z => z <= 20]];
async function liveCalc(){
  let L = null; try { const r = await fetch('data/livelog.json?v=' + encodeURIComponent(D.updated)); if (r.ok) L = await r.json(); } catch (e) {}
  if (!L || !L.e) return null; const out = {start: L.start, tf: {}};
  for (const [sym, byTf] of Object.entries(L.e)) { const m = D.coins.find(x => x.s === sym); if (!m) continue;
    try { if (!cache[m.f]) { const r = await fetch('data/' + m.f + '.json?v=' + encodeURIComponent(D.updated)); if (!r.ok) continue; cache[m.f] = await r.json(); } } catch (e) { continue; }
    for (const [tf, rows] of Object.entries(byTf)) { const X = cache[m.f].tf && cache[m.f].tf[tf]; if (!X || !X.c) continue; const pos = new Map(X.c.map((k, j) => [k[0], j]));
      const S = (out.tf[tf] = out.tf[tf] || LIVE_Z.map(() => ({n: 0, r: [[0, 0, 0], [0, 0, 0], [0, 0, 0]]})));
      rows.forEach(([t, z, zl, px]) => { const j = pos.get(t); if (j == null || z == null) return; const b = LIVE_Z.findIndex(([, f]) => f(z)); if (b < 0) return; S[b].n++;
        [1, 5, 20].forEach((h, q) => { if (j + h < X.c.length - 1) { const r = (X.c[j + h][4] / px - 1) * 100; S[b].r[q][0]++; S[b].r[q][1] += r; S[b].r[q][2] += r > 0; } }); }); } }
  return out; }
function liveTable(o, txt){ if (!o) return txt ? '' : '<p class="note">Noch kein Live-Protokoll – es beginnt mit dem ersten Lauf von Version 54.</p>';
  const f = (x) => !x[0] ? '–' : `${(x[1] / x[0] >= 0 ? '+' : '') + (x[1] / x[0]).toFixed(1).replace('.', ',')} % (${Math.round(100 * x[2] / x[0])} % höher, ${x[0]})`;
  const L = [], H = []; Object.entries(o.tf).forEach(([tf, S]) => { L.push(`${TFL[tf] || tf}:`); H.push(`<h5>${TFL[tf] || tf}</h5><div class="tradew"><table class="mem"><tr class="ih"><th>Score damals</th><th class="v">Kerzen</th><th class="v">nach 1</th><th class="v">nach 5</th><th class="v">nach 20</th></tr>`);
    S.forEach((x, b) => { L.push(`  ${LIVE_Z[b][0]}: ${x.n} Kerzen · nach 1: ${f(x.r[0])} · nach 5: ${f(x.r[1])} · nach 20: ${f(x.r[2])}`); H.push(`<tr><td>${LIVE_Z[b][0]}</td><td class="v">${x.n}</td><td class="v">${f(x.r[0])}</td><td class="v">${f(x.r[1])}</td><td class="v">${f(x.r[2])}</td></tr>`); });
    H.push('</table></div>'); });
  const head = `Seit ${fmtDate(o.start)} (Top 20 Coins, 4 Std/1 T/1 W). Werte: Ø Kursänderung danach, Anteil höher, Anzahl.`;
  return txt ? head + '\n' + L.join('\n') : `<p class="note">${head} Erst nach einigen Wochen aussagekräftig.</p>` + H.join(''); }
async function liveRender(){ const b = $('live'); if (!b) return; b.innerHTML = '<span class="mut">lädt …</span>'; try { b.innerHTML = liveTable(await liveCalc(), false); } catch (e) { b.innerHTML = '<span class="mut">Fehler: ' + esc(String(e)) + '</span>'; } }
document.addEventListener('toggle', e => { if (e.target && e.target.dataset && e.target.dataset.k === 'cdl' && e.target.open) setTimeout(candleRender, 30); }, true);
try { const dl = document.querySelector('details[data-k=ll]'); if (dl && dl.open) setTimeout(llRender, 0); } catch (e) {}
function llReport(){ const LL = D.leadlag || {}; if (!Object.keys(LL).length) return '';
  return Object.entries(LL).map(([tf, rows]) => `Zeitrahmen ${TFL[tf] || tf} (Vorläufer | Folger | Versatz | Lern | Prüf | Gleichlauf | bestätigt):\n` + rows.slice(0, 30).map(r => `${r[0]} | ${r[1]} | ${r[2]} | ${r[3]} | ${r[4]} | ${r[5]} | ${llOK(r) ? 'ja' : 'nein'}`).join('\n')).join('\n'); }
// Liste der einzelnen Muster zum Antippen: Chart springt hin (Zeitrahmen wird umgestellt, Muster eingeblendet)
function occList(occ, sym, codes){
  const sel = patEval.fc || '', tsel = patEval.ft || '', names = D.patnames || {};
  const L = occ.map((o, q) => Object.assign({q}, o)).filter(o => (!sel || o.code === sel) && (!tsel || o.tf === tsel)).sort((a, b) => b.t - a.t).slice(0, 300);
  return `<div class="occ"><b>Einzelne Muster (${esc(sym)})</b> <select id="occC"><option value="">alle Muster</option>${codes.map(c2 => `<option value="${c2}"${c2 === sel ? ' selected' : ''}>${esc(names[c2] || c2)}</option>`).join('')}</select>
    <select id="occT"><option value="">alle Zeitrahmen</option>${PE_TFS().map(tf => `<option value="${tf}"${tf === tsel ? ' selected' : ''}>${TFL[tf] || tf}</option>`).join('')}</select>
    <div class="occl">${L.map(o => `<button class="occi" data-q="${o.q}"><span>${fmtDate(o.t)} · ${TFL[o.tf] || o.tf}</span><span>${esc(names[o.code] || o.code)}</span>
      <span class="${o.ok ? 'up' : 'dn'}">${o.ok ? '✓' : '✗'} ${o.mv >= 0 ? '+' : '−'}${Math.abs(o.mv).toFixed(1).replace('.', ',')} %</span><span class="mut">${o.hit == null ? '' : o.hit ? 'Ziel ✓' : 'Ziel ✗'}${o.tp != null ? ' · ' + o.tp + ' Ber.' : ''}</span></button>`).join('')}</div>
    <span class="mut">Antippen = Chart springt zu diesem Muster (Zeitrahmen wird umgestellt).</span></div>`;
}
let pendFocus = null;
document.addEventListener('change', e => { if (e.target.id === 'occC') { patEval.fc = e.target.value; patEval(patEval.last); } if (e.target.id === 'occT') { patEval.ft = e.target.value; patEval(patEval.last); } });
document.addEventListener('click', async e => { const b = e.target.closest('.occi'); if (!b || !patEval.occ) return; const o = patEval.occ[+b.dataset.q]; if (!o) return;
  pendFocus = {sym: patEval.sym, tf: o.tf, t0: o.t0, t1: o.t};
  if (!ovs.has('Chartmuster')) { ovs.add('Chartmuster'); store('ovs', JSON.stringify([...ovs])); try { picSync(); } catch (x) {} }
  goTab('chart');
  if (!cur || cur.meta.s !== patEval.sym) { history.pushState({c: patEval.sym}, '', '#' + encodeURIComponent(patEval.sym)); ctf = o.tf; store('ctf', ctf); await openCoin(patEval.sym); }
  else { ctf = o.tf; store('ctf', ctf); view = null; prOv = null; show(); }
  $('dmain').scrollTop = 0; $('detail').scrollTop = 0; try { $('cwrap').scrollIntoView({block: 'start'}); } catch (x) {} });
// Muster-Filter: Mindest-Berührungen je Musterlinie
function patFilterBar(){ return `<div class="chips" style="margin:4px 0"><span class="lbl">Muster nur mit mind.</span><input type="number" id="minTP" min="2" max="8" step="1" value="${minTP}" class="mtp"> <span class="lbl">Berührungen je Linie</span>
  <button class="chip sm" id="minTPdef">⟲ Grundeinstellung</button>
  <label class="chk" style="flex-basis:100%"><input type="checkbox" id="patAuto"${patAuto ? ' checked' : ''}> Schwache Mustertypen erst ab mehr Berührungen (bisher unter 55 % getroffen → 3, unter 45 % → 4; nur aus Mustern, deren Ergebnis damals schon feststand)</label><span class="mut" style="flex-basis:100%">Jede Musterlinie läuft durch 2 Wendepunkte; weitere Berührungen (Docht innerhalb 0,3 ATR) machen sie aussagekräftiger. Gilt für Anzeige, Auswertung und Pyramide.</span>
  <label class="chk" style="flex-basis:100%"><input type="checkbox" id="patW"${patW ? ' checked' : ''}> Im Score nach Berührungen gewichten (treffen Muster mit so vielen Berührungen bisher mehr als 5 Punkte besser → 1,5-fach, schlechter → halb; ab 10 bekannten Fällen)</label></div>`; }
document.addEventListener('change', e => { if (e.target.id !== 'patW') return; patW = e.target.checked; store('patW', patW ? '1' : '0'); show(true); });
document.addEventListener('change', e => { if (e.target.id !== 'patAuto') return; patAuto = e.target.checked; store('patAuto', patAuto ? '1' : '0'); if (patEval.last) patEval(patEval.last); show(true); });
document.addEventListener('change', e => { if (e.target.id !== 'minTP') return; minTP = Math.max(2, Math.min(8, +e.target.value || 2)); store('minTP', minTP); if (patEval.last) patEval(patEval.last); show(true); });
document.addEventListener('click', e => { if (e.target.id !== 'minTPdef') return; minTP = 2; store('minTP', 2); $('minTP').value = 2; if (patEval.last) patEval(patEval.last); show(true); });
const PAT_DIR = {DB: 1, DT: -1, SKS: -1, iSKS: 1, AD: 1, ABD: -1, SD: 0, BF: 1, BeF: -1, CH: 1, SK: -1, FK: 1, BW: 1, BeW: -1, TB: 1, TT: -1, RE: 0, iCH: -1, RB: 1, RT: -1, KAU: 0, KAD: 0, MEG: 0, VB: 1, VT: -1, DCB: -1};
$('patfb').innerHTML = patFilterBar();
$('patevSel').addEventListener('click', e => { const b = e.target.closest('[data-pe]'); if (b) patEval(b.dataset.pe); });
// ---- Ursachen-Analyse: Warum schneiden die Tranchen ab, wie sie abschneiden? (mit deinen aktuellen Einstellungen, ganze Historie)
function diagnose(c, Z){
  const i0 = Z.findIndex(v => v != null), n1 = c.length - 1; if (i0 < 0 || n1 - i0 < 100) return null;
  const P = Object.assign({}, SIM, {strat: 'tranche', tf: false, crv: 0, noSell: false}); if (P.prod === 'fut') P.prod = 'spot';
  const R0 = simCore(c, Z, i0, n1, P), R1 = simCore(c, Z, i0, n1, Object.assign({}, P, {noSell: true})), R2 = simCore(c, Z, i0, n1, Object.assign({}, P, {tf: true}));
  const H = simCore(c, Z, i0, n1, Object.assign({}, P, {strat: 'hold'}));
  // Wie lief der Kurs in den h Kerzen nach einem Kauf- bzw. Verkaufssignal – im Vergleich zu irgendeiner Kerze?
  const h = 20, sig = sigTrail(signalsJS(Z, i0), c), fwd = i => i + h <= n1 ? (c[i + h][4] / c[i][4] - 1) * 100 : null;
  const mean = a => { const v = a.filter(x => x != null); return v.length ? v.reduce((p, q) => p + q, 0) / v.length : null; };
  const all = []; for (let i = i0; i + h <= n1; i++) all.push(fwd(i));
  const bS = sig.filter(x => x[1][0] === 'B').map(x => fwd(x[0])), sS = sig.filter(x => x[1][0] === 'S').map(x => fwd(x[0]));
  const ret = R => (R.after / P.budget - 1) * 100;
  return {r0: ret(R0), r1: ret(R1), r2: ret(R2), hold: ret(H), inv: R0.inv, base: mean(all), afterB: mean(bS), afterS: mean(sS), nB: bS.filter(x => x != null).length, nS: sS.filter(x => x != null).length, h,
    pay: R0.payoff, hit: R0.nW + R0.nL ? R0.nW / (R0.nW + R0.nL) * 100 : null, from: c[i0][0]};
}
// Ergebnis je Jahr und je Kalendermonat – für den Kurs selbst und die besten Strategien (aus den Wertkurven der Rangliste)
function periodHtml(o){
  if (!o || !o.ts || !o.px) return '';
  const rows = [{nm: 'Kurs (Kaufen & Halten)', v: o.px, col: CHC().line}].concat(o.rows.filter(r => sBase(r.st) !== 'hold' && sBase(r.st) !== 'dca').slice().sort((a, b) => b.oos - a.oos).slice(0, 6)
    .map(r => ({nm: sName(r.st), v: r.curve, col: sCol(r.st)})));
  const D8 = t => new Date(t * 1000), years = [...new Set(o.ts.map(t => D8(t).getUTCFullYear()))];
  // Rendite eines Zeitraums: letzter Wert im Zeitraum / letzter Wert davor
  const per = (arr, keyOf) => { const res = {}; let prev = null, prevKey = null;
    o.ts.forEach((t, j) => { const v = arr[j]; if (v == null) return; const k = keyOf(D8(t));
      if (k !== prevKey) { res[k] = {start: prev != null ? prev : v, end: null}; prevKey = k; }
      res[k].last = v; prev = v; });
    Object.values(res).forEach(x => x.end = x.last);
    const out = {}; Object.entries(res).forEach(([k, x]) => { if (x.start != null && x.start > 0) out[k] = (x.end / x.start - 1) * 100; }); return out; };
  const cellC = v => v == null ? '<td class="v"><span class="mut">–</span></td>' : `<td class="v" style="background:${v >= 0 ? `rgba(34,197,94,${Math.min(0.45, Math.abs(v) / 150 + 0.06)})` : `rgba(239,68,68,${Math.min(0.45, Math.abs(v) / 100 + 0.06)})`}">${v >= 0 ? '+' : '−'}${Math.abs(Math.round(v))}</td>`;
  const yr = rows.map(r => ({r, y: per(r.v, d => d.getUTCFullYear())}));
  const MN = ['Jan', 'Feb', 'Mär', 'Apr', 'Mai', 'Jun', 'Jul', 'Aug', 'Sep', 'Okt', 'Nov', 'Dez'];
  const mo = rows.map(r => { const m = per(r.v, d => d.getUTCFullYear() * 100 + d.getUTCMonth()), agg = MN.map(() => []);
    Object.entries(m).forEach(([k, v]) => agg[k % 100].push(v)); return {r, agg}; });
  const splitY = D8(o.split).getUTCFullYear();
  return `<div class="diag"><b>Ergebnis je Jahr</b> <span class="mut">(in %, Strategien mit den Einstellungen der Rangliste; vor ${splitY} Lernzeitraum mit Rückblick)</span>
    <div class="tradew"><table class="rank per"><tr><th>Strategie</th>${years.map(y => `<th>${y}</th>`).join('')}<th>Ø/Jahr</th></tr>
    ${yr.map(({r, y}) => { const vals = years.map(Y => y[Y]); const ok = vals.filter(v => v != null); return `<tr><td><i class="rdot" style="background:${r.col}"></i>${esc(r.nm)}</td>${vals.map(cellC).join('')}${cellC(ok.length ? ok.reduce((a, b) => a + b, 0) / ok.length : null)}</tr>`; }).join('')}</table></div>
    <b style="display:block;margin-top:10px">Je Kalendermonat</b> <span class="mut">(Durchschnitt über alle Jahre in %, darunter: in wie vielen Jahren positiv)</span>
    <div class="tradew"><table class="rank per"><tr><th>Strategie</th>${MN.map(m => `<th>${m}</th>`).join('')}</tr>
    ${mo.map(({r, agg}) => `<tr><td><i class="rdot" style="background:${r.col}"></i>${esc(r.nm)}</td>${agg.map(a => { if (!a.length) return cellC(null); const av = a.reduce((p, q) => p + q, 0) / a.length;
      return cellC(av).replace('</td>', `<br><small>${a.filter(v => v > 0).length}/${a.length}</small></td>`); }).join('')}</tr>`).join('')}</table></div>
    <span class="mut">Bei Krypto gibt es nur gut zehn Jahre Daten – pro Monat also höchstens etwa zehn Werte. Das ist eher ein Hinweis als eine verlässliche Regel.</span>
    <div id="mgrid">${monthGrid(o, rows)}</div></div>`;
}
// Monats-Raster: Zeilen = Jahre, Spalten = Monate, für eine gewählte Strategie oder den Kurs; unten der Durchschnitt je Monat
let mgSel = store('mgSel') || 'px', mgLast = null;
function monthGrid(o, rows){
  if (o) mgLast = {o, rows}; if (!mgLast) return ''; o = mgLast.o; rows = mgLast.rows;
  const opts = [{k: 'px', nm: 'Kurs', v: o.px, col: CHC().line}].concat(rows.slice(1).map((r, q) => ({k: 'r' + q, nm: r.nm, v: r.v, col: r.col})));
  const sel = opts.find(x => x.k === mgSel) || opts[0];
  const D8 = t => new Date(t * 1000), MN = ['Jan', 'Feb', 'Mär', 'Apr', 'Mai', 'Jun', 'Jul', 'Aug', 'Sep', 'Okt', 'Nov', 'Dez'];
  const m = {}, yv = {}; let prev = null, pk = null, py = null, yStart = null;
  o.ts.forEach((t, j) => { const v = sel.v[j]; if (v == null) return; const d = D8(t), k = d.getUTCFullYear() * 100 + d.getUTCMonth(), Y = d.getUTCFullYear();
    if (k !== pk) { m[k] = {s: prev != null ? prev : v}; pk = k; } m[k].e = v;
    if (Y !== py) { yv[Y] = {s: prev != null ? prev : v}; py = Y; } yv[Y].e = v; prev = v; });
  const ret = x => x && x.s > 0 ? (x.e / x.s - 1) * 100 : null, years = Object.keys(yv).map(Number).sort();
  const cellC = v => v == null ? '<td class="v"><span class="mut">–</span></td>' : `<td class="v" style="background:${v >= 0 ? `rgba(34,197,94,${Math.min(0.45, Math.abs(v) / 60 + 0.06)})` : `rgba(239,68,68,${Math.min(0.45, Math.abs(v) / 40 + 0.06)})`}">${v >= 0 ? '+' : '−'}${Math.abs(Math.round(v))}</td>`;
  const colAvg = MN.map((_, q) => { const a = years.map(Y => ret(m[Y * 100 + q])).filter(v => v != null); return a.length ? [a.reduce((x, y) => x + y, 0) / a.length, a.filter(v => v > 0).length, a.length] : null; });
  return `<b style="display:block;margin-top:10px">Monats-Raster</b> <span class="mut">(Jahre × Monate in %, ${goalBTC() && sel.k !== 'px' ? 'Strategie gemessen in Bitcoin' : 'Wert der Auswahl'})</span>
    <div class="chips" style="margin:4px 0">${opts.map(x => `<button class="chip sm${x.k === sel.k ? ' on' : ''}" style="--c:${x.col}" data-mg="${x.k}"><i class="rdot" style="background:${x.col}"></i>${esc(x.nm)}</button>`).join('')}</div>
    <div class="tradew"><table class="rank per"><tr><th>Jahr</th>${MN.map(q => `<th>${q}</th>`).join('')}<th>Jahr</th></tr>
    ${years.map(Y => `<tr><td>${Y}</td>${MN.map((_, q) => cellC(ret(m[Y * 100 + q]))).join('')}${cellC(ret(yv[Y]))}</tr>`).join('')}
    <tr class="base"><td>Ø</td>${colAvg.map(a => a ? cellC(a[0]).replace('</td>', `<br><small>${a[1]}/${a[2]}</small></td>`) : cellC(null)).join('')}<td></td></tr></table></div>`;
}
document.addEventListener('click', e => { const b = e.target.closest('[data-mg]'); if (!b) return; mgSel = b.dataset.mg; store('mgSel', mgSel); const g = $('mgrid'); if (g) g.innerHTML = monthGrid(); });
function modesHtml(M){
  if (!M || !M.length) return '';
  const rows = M.slice().sort((a, b) => b.oos - a.oos);
  return `<div class="diag"><b>Gewichtungs-Modi im Vergleich</b> <span class="mut">(Strategie Tranchen, Zeitrahmen-Score, gleiche 4 Prüffenster)</span>
    <div class="tradew"><table class="rank"><tr><th>Gewichtung</th><th>Prüfung gesamt</th><th>max. Rückgang</th><th>Gewinn : Verlust</th><th>Treffer</th><th>Trades</th><th>schlägt Halten</th></tr>
    ${rows.map((r, k) => `<tr class="${r.m === wmode ? 'best' : ''}"><td>${k + 1}. ${WMODES[r.m]}${r.m === wmode ? ' (aktiv)' : ''}</td><td>${pc1(r.oos)}</td><td>−${Math.round(r.dd)} %</td>
      <td>${r.pay == null ? '–' : f1(r.pay) + ' : 1'}</td><td>${r.hit == null ? '–' : Math.round(r.hit) + ' %'}</td><td>${Math.round(r.trades)}</td><td>${r.win}/${r.nf}</td></tr>`).join('')}</table></div>
    <span class="mut">Die Trefferquoten-Gewichtung nutzt zu jedem Zeitpunkt nur Fälle, deren Ergebnis da schon feststand. Umschalten über „Gewichtung“ über der Indikator-Tabelle.</span></div>`;
}
function diagHtml(d){
  if (!d) return '';
  const p = v => v == null ? '–' : `${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(1).replace('.', ',')} %`, out = [];
  out.push(`Die Tranchen waren im Schnitt zu <b>${Math.round(d.inv)} %</b> investiert (Kaufen &amp; Halten: 100 %). Ergebnis seit ${fmtDate(d.from)}: Tranchen ${pc1(d.r0)}, Kaufen &amp; Halten ${pc1(d.hold)}.`);
  if (d.afterB != null && d.base != null) out.push(`Nach einem <b>Kaufsignal</b> lief der Kurs in ${d.h} Kerzen im Schnitt ${p(d.afterB)} – nach einer beliebigen Kerze ${p(d.base)}. ${d.afterB > d.base + 0.3 ? 'Die Käufe haben also einen echten Vorsprung.' : 'Die Käufe sind damit nicht besser als Zufall.'} (${d.nB} Signale)`);
  if (d.afterS != null && d.base != null) out.push(`Nach einem <b>Verkaufssignal</b> lief der Kurs im Schnitt ${p(d.afterS)}. ${d.afterS < d.base - 0.3 ? 'Die Verkäufe treffen also eher schwache Phasen.' : 'Der Kurs stieg danach also eher weiter – die Verkäufe kommen zu früh und lassen Gewinne liegen.'} (${d.nS} Signale)`);
  out.push(`Gegenprobe: <b>ohne Verkäufe</b> (nur kaufen und halten) ${pc1(d.r1)}; <b>mit Trendfilter</b> ${pc1(d.r2)}.`);
  const best = [['ohne Verkäufe', d.r1], ['mit Trendfilter', d.r2], ['wie eingestellt', d.r0]].sort((a, b) => b[1] - a[1])[0];
  out.push(`Fazit: Am besten schneidet die Variante <b>${best[0]}</b> ab.${d.r1 > d.r0 + 5 ? ' Die Verkaufssignale verderben das Ergebnis mehr als die Käufe – längeres Halten (Verkauf verzögern, Trendfilter) ist der naheliegende Hebel.' : ''}${d.inv < 50 && d.hold > d.r0 ? ' Ein großer Teil des Geldes lag meist ungenutzt herum – in Aufwärtsphasen kostet das viel.' : ''}`);
  if (d.pay != null) out.push(`Abgeschlossene Trades: ${Math.round(d.hit)} % Gewinner, durchschnittlicher Gewinn zu Verlust ${d.pay.toFixed(1).replace('.', ',')} : 1.`);
  return `<div class="diag"><b>Ursachen-Analyse (Tranchen mit deinen Einstellungen)</b><ul>${out.map(x => `<li>${x}</li>`).join('')}</ul></div>`;
}
// „Anwenden“: Strategie mit den Einstellungen übernehmen, die vor dem letzten Prüffenster am besten waren
document.addEventListener('click', e => {
  const b = e.target.closest('.rapply'); if (!b || !cur) return;
  let o = null; try { o = getJ(rank1Key()); } catch (x) {} if (!o) return;
  const r = o.rows.find(x => x.st === b.dataset.st); if (!r) return;
  const cfg = r.cfg || {tr: {}, sp: {}, lev: null};
  SIM.strat = sBase(r.st); SIM.tf = sFlt(r.st); SIM.crv = 0; Object.assign(SIM, cfg.sp || {}); if (cfg.lev) SIM.lev = cfg.lev;
  if (cfg.tr && Object.keys(cfg.tr).length) { Object.assign(TR, cfg.tr); TRALL[trCur || trKey()] = Object.assign({}, TR); store('tr3', JSON.stringify(TRALL)); trForm(); trSync(); }
  store('sim', JSON.stringify(SIM));
  Object.entries(SIMF).forEach(([id, k]) => { const el = $(id); if (!el) return; if (el.type === 'checkbox') el.checked = !!SIM[k]; else el.value = SIM[k]; });
  if (!simOn) { simOn = true; store('simOn', '1'); try { syncOpts(); } catch (x) {} }
  hint(`${sName(r.st)} übernommen – Simulation und Pfeile zeigen jetzt diese Strategie`); show(true);
});
// ---- Rückmeldung bei Knöpfen: kurzes Aufleuchten (CSS), kurzes Vibrieren und bei Aktions-Knöpfen ein grünes „✓ …“
const FB = [['#bestAll', '✓ übernommen'], ['#optApply', '✓ übernommen'], ['.rapply', '✓ angewendet'], ['[data-w=psave]', '✓ gespeichert'], ['[data-w=pdel]', '✓ gelöscht'],
  ['[data-w=reset]', '✓ zurückgesetzt'], ['[data-w=best]', '✓ übernommen'], ['#minTPdef', '✓ zurückgesetzt'], ['[data-da=ltdef]', '✓ zurückgesetzt'], ['[data-da=copy]', '✓ kopiert'],
  ['[data-da=del]', '✓ gelöscht'], ['#tgAuto', '✓'], ['#rank1Go', 'rechnet …'], ['#rankGo', 'rechnet …'], ['#optGo', 'rechnet …'], ['#rollGo', 'rechnet …'], ['#sheetok', '✓']];
document.addEventListener('pointerdown', e => { const b = e.target.closest('button, .chip, .pic, select, summary'); if (!b) return;
  b.classList.remove('fbpress'); void b.offsetWidth; b.classList.add('fbpress'); setTimeout(() => b.classList.remove('fbpress'), 600);
  if (navigator.vibrate) try { navigator.vibrate(10); } catch (x) {} }, true);
document.addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return;
  const m = FB.find(([sel]) => b.matches(sel)); if (!m) return;
  const keep = b.innerHTML, w = b.offsetWidth; b.style.minWidth = w + 'px'; b.classList.add('fbok'); b.textContent = m[1];
  setTimeout(() => { if (b.isConnected && b.classList.contains('fbok')) { b.innerHTML = keep; b.classList.remove('fbok'); b.style.minWidth = ''; } }, 2600); }, true);
// ---- Rollierende Analyse: Strategie an vielen Startpunkten neu starten (frisches Budget) und jeweils eine feste Länge laufen
// lassen; je Länge Durchschnitt, Median, Anteil im Plus, Anteil vor Kaufen & Halten, schlechtestes Fenster und Vorsprung
// gegenüber dem Halten des Coins bzw. von Bitcoin. Bis zu 150 gleichmäßig verteilte Startpunkte je Länge.
const ROLL_W = [['1 Tag', 1], ['3 Tage', 3], ['5 Tage', 5], ['1 Woche', 7], ['2 Wochen', 14], ['3 Wochen', 21], ['1 Monat', 30], ['2 Monate', 61], ['3 Monate', 91],
  ['6 Monate', 182], ['9 Monate', 274], ['1 Jahr', 365], ['2 Jahre', 730], ['3 Jahre', 1095], ['4 Jahre', 1461], ['5 Jahre', 1826], ['7 Jahre', 2557], ['10 Jahre', 3652]];
let rollCustom = +(store('rollC') || 0), rollSel = null, rollBusy = false, rollHide = new Set();
try { rollHide = new Set(JSON.parse(store('rollHide') || '[]')); } catch (e) {}
const rollKey = () => rank1Key() + '|roll|' + rollCustom;
async function rollCalc(){
  if (rollBusy || !G || !cur) return; let o = null; try { o = getJ(rank1Key()); } catch (e) {}
  if (!o) { hint('Erst die Rangliste rechnen lassen (oben in diesem Bereich).'); return; }
  rollBusy = true; const box = $('rollbox');
  try {
    const T = G.T, c = T.c, n = c.length, Z = zArr(T), i0 = Z.findIndex(v => v != null); if (i0 < 0) return;
    // Bitcoin-Kurs zum Vergleich (bei Bitcoin selbst = Kaufen & Halten)
    let btc = null; if (cur.meta.s !== 'BTC') { const bm = D.coins.find(x => x.s === 'BTC');
      try { if (bm && !cache[bm.f]) { const r = await fetch('data/' + bm.f + '.json?v=' + encodeURIComponent(D.updated)); cache[bm.f] = await r.json(); }
        const BT = bm && cache[bm.f].tf && cache[bm.f].tf[ctf]; if (BT) { btc = new Map(BT.c.map(k => [k[0], k[4]])); } } catch (e) {} }
    const cpd = 86400 / (SEC[ctf] || 86400), wins = ROLL_W.map(([nm, d]) => [nm, Math.round(d * cpd)]);
    if (rollCustom > 0) wins.push([rollCustom + ' Kerzen', rollCustom]);
    const Ws = wins.filter(([, L]) => L >= 5 && L <= (n - i0) * 0.75).sort((a, b) => a[1] - b[1]);      // höchstens ¾ der Historie
    let strats = o.rows.filter(r => !BASES.has(sBase(r.st)) && !EXTRA.has(sBase(r.st))).sort((a, b) => b.oos - a.oos).slice(0, 6);
    // die drei Neuen aus Version 45 immer mitrechnen (mit ihren Ranglisten-Einstellungen)
    o.rows.filter(r => /^(sbtx|dcaw)$/.test(sBase(r.st))).forEach(r => { if (!strats.includes(r)) strats.push(r); });
    const trR = o.rows.find(r => r.st === 'tranche');
    if (trR) strats.push(Object.assign({}, trR, {_nm: 'Tranchen + Verkauf an Wendepunkt-Schwelle', cfg: Object.assign({}, trR.cfg || {tr: {}, lev: null}, {sp: Object.assign({}, (trR.cfg || {}).sp || {}, {sTp: 1})})}));
    strats = strats.concat(o.rows.filter(r => /^(hold|trend)$/.test(sBase(r.st))));
    const res = {wins: Ws.map(w => w[0]), lens: Ws.map(w => w[1]), rows: [], btc: !!btc};
    for (const r of strats) {
      const cfg = r.cfg || {tr: {}, sp: {}, lev: null}, trC = Object.assign({}, TR, cfg.tr, {bSize: Math.round(1000 / nBOf(Object.assign({}, TR, cfg.tr))) / 10, bMode: 'pct', sMode: 'pct'});
      const P = Object.assign({}, SIM, {tf: sFlt(r.st), crv: 0, re: 0, cn: 0, bBase: 'start', bGrow: 1}, cfg.sp, {strat: sBase(r.st)}); if (cfg.lev) P.lev = cfg.lev;
      P._sigAll = withTR(trC, () => sigTrail(signalsJS(Z, i0), c));
      const row = {nm: r._nm || sName(r.st), col: sCol(r.st), st: r.st + (r._nm ? '~tp' : ''), w: [], nSB: P._sigAll.filter(x => x[1][0] === 'B').length,
        bS: (cfg.tr && cfg.tr.bStart) ?? TR.bStart, tpOk: +P.sTp > 0 ? !!tpThresholds(c, Z, n - 1, 20) : null};
      for (const [nm, L] of Ws) {
        box.innerHTML = `<span class="mut">Rollierende Analyse … ${esc(row.nm)} · ${nm}</span>`;
        const last = n - 1 - L, N = Math.min(L > 365 * cpd ? 60 : 150, last - i0 + 1), out = [];      // lange Fenster: weniger Starts (Rechenzeit)
        for (let q = 0; q < N; q++) { const s0 = i0 + Math.round(q * (last - i0) / Math.max(1, N - 1)), s1 = s0 + L;
          const y = yieldUI(); if (y) await y;
          const R = withTR(trC, () => simCore(c, Z, s0, s1, P)), ret = (R.after / P.budget - 1) * 100, hold = (c[s1][4] / c[s0][4] - 1) * 100; row.tr = (row.tr || 0) + R.nTr; row.nb = (row.nb || 0) + 1;
          let bt = hold; if (btc) { const a = btc.get(c[s0][0]), b = btc.get(c[s1][0]); bt = a && b ? (b / a - 1) * 100 : null; }
          out.push([ret, hold, bt]); }
        const rets = out.map(x => x[0]).sort((a, b) => a - b), mean = a => a.length ? a.reduce((p, q) => p + q, 0) / a.length : null;
        const bts = out.filter(x => x[2] != null);
        row.w.push({n: out.length, mean: mean(rets), med: rets[rets.length >> 1], pos: out.filter(x => x[0] > 0).length / out.length * 100,
          beat: out.filter(x => x[0] > x[1]).length / out.length * 100, worst: rets[0], best: rets[rets.length - 1], vsC: mean(out.map(x => x[0] - x[1])), vsB: bts.length ? mean(bts.map(x => x[0] - x[2])) : null});
      }
      res.rows.push(row);
    }
    // Zusatz-Strategien (Rotation, Funding-Carry, Phasen-Sieger): Depotkurve einmal rechnen, dann Fenster daraus ablesen
    try { let ex = T._extra;
      if (!ex || !ex.curves) { let q = 0; const full = arr => c.map(k => { while (q + 1 < o.ts.length && o.ts[q + 1] <= k[0]) q++; return k[0] < o.ts[0] ? null : arr[q]; });
        const pres = o.rows.filter(r => !EXTRA.has(sBase(r.st)) && r.curve).map(r => { q = 0; return {st: r.st, curve: full(r.curve), split: o.split}; });
        ex = await extraStrats(T, pres, m => { box.innerHTML = `<span class="mut">${esc(m)}</span>`; }); }
      Object.entries(ex.curves || {}).forEach(([st, eq]) => { const row = {nm: sName(st), col: sCol(st), st, w: []};
        for (const [nm, L] of Ws) { const out = [];
          for (let s0 = i0; s0 + L < n; s0 += Math.max(1, Math.floor((n - 1 - L - i0) / 150))) { const s1 = s0 + L; if (eq[s0] == null || eq[s1] == null) continue;
            const ret = (eq[s1] / eq[s0] - 1) * 100, hold = (c[s1][4] / c[s0][4] - 1) * 100; let bt = hold; if (btc) { const a = btc.get(c[s0][0]), b = btc.get(c[s1][0]); bt = a && b ? (b / a - 1) * 100 : null; }
            out.push([ret, hold, bt]); }
          if (!out.length) { row.w.push(null); continue; }
          const rets = out.map(x => x[0]).sort((a, b) => a - b), mean = a => a.length ? a.reduce((p, q) => p + q, 0) / a.length : null, bts = out.filter(x => x[2] != null);
          row.w.push({n: out.length, mean: mean(rets), med: rets[rets.length >> 1], pos: out.filter(x => x[0] > 0).length / out.length * 100,
            beat: out.filter(x => x[0] > x[1]).length / out.length * 100, worst: rets[0], best: rets[rets.length - 1], vsC: mean(out.map(x => x[0] - x[1])), vsB: bts.length ? mean(bts.map(x => x[0] - x[2])) : null}); }
        res.rows.push(row); }); } catch (e) { console.log('roll extra', e); }
    putJ(rollKey(), Object.assign(res, {at: Date.now()}));
    rollShow(res);
  } finally { rollBusy = false; }
}
function rollShow(res){
  const box = $('rollbox'); if (!box) return;
  if (!res) { box.innerHTML = `<button class="chip sm" id="rollGo">Rollierende Analyse berechnen</button> <label class="mut">eigene Länge <input type="number" id="rollC" class="mtp" min="0" step="1" value="${rollCustom || ''}" placeholder="Kerzen"></label>
    <div class="mut">Startet jede der besten Strategien an bis zu 150 Zeitpunkten neu (frisches Budget) und lässt sie 1 Tag bis 10 Jahre laufen (höchstens ¾ der Historie; über 1 Jahr 60 Starts). Dauert einige Sekunden.</div>`; return; }
  if (rollSel == null || rollSel >= res.wins.length) rollSel = Math.min(res.wins.length - 1, Math.max(0, res.wins.indexOf('1 Monat')));
  const i = rollSel, p = v => v == null || !isFinite(v) ? '–' : `<b class="${v >= 0 ? 'up' : 'dn'}">${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(1).replace('.', ',')} %</b>`;
  const rows = res.rows.slice().sort((a, b) => (b.w[i] ? b.w[i].mean : -1e9) - (a.w[i] ? a.w[i].mean : -1e9));
  // kleine Kurve: Fensterlänge (waagerecht, logarithmisch) gegen durchschnittliches Ergebnis
  const Wd = 340, Hd = 150, xs = res.lens.map(L => Math.log(L)), x0 = Math.min(...xs), x1 = Math.max(...xs);
  const all = res.rows.flatMap(r => r.w.map(w => w ? w.mean : null)).filter(v => v != null && isFinite(v)), y0 = Math.min(0, ...all), y1 = Math.max(0, ...all);
  const X = k => 30 + (xs[k] - x0) / Math.max(1e-9, x1 - x0) * (Wd - 40), Y = v => 10 + (y1 - v) / Math.max(1e-9, y1 - y0) * (Hd - 30);
  const svg = `<svg viewBox="0 0 ${Wd} ${Hd}" class="rollsvg"><line x1="30" x2="${Wd - 10}" y1="${Y(0)}" y2="${Y(0)}" stroke="#475569" stroke-dasharray="3 3"/>
 ${res.rows.filter(r => !rollHide.has(r.st)).map(r => `<polyline fill="none" stroke="${r.col}" stroke-width="${/^(hold|trend)$/.test(sBase(r.st)) ? 1.2 : 2}" ${/^(hold|trend)$/.test(sBase(r.st)) ? 'stroke-dasharray="4 3"' : ''} points="${r.w.map((w, k) => !w || w.mean == null ? '' : X(k).toFixed(1) + ',' + Y(w.mean).toFixed(1)).join(' ')}"/>`).join('')}
    ${res.wins.map((nm, k) => k % 2 === 0 || res.wins.length < 8 ? `<text x="${X(k)}" y="${Hd - 4}" font-size="8" fill="#8b93a5" text-anchor="middle">${esc(nm)}</text>` : '').join('')}
    <text x="2" y="${Y(y1) + 3}" font-size="8" fill="#8b93a5">${Math.round(y1)} %</text><text x="2" y="${Y(y0) + 3}" font-size="8" fill="#8b93a5">${Math.round(y0)} %</text></svg>`;
  const nOf = k => res.rows[0] && res.rows[0].w[k] ? res.rows[0].w[k].n : 0;
  box.innerHTML = `<b>Rollierende Analyse</b> <span class="mut">– Durchschnitt über viele Startzeitpunkte je Laufzeit</span>${svg}
    <div class="chips rlg">${res.rows.map(r => `<button class="chip sm${rollHide.has(r.st) ? '' : ' on'}" style="--c:${r.col}" data-rh="${esc(r.st)}"><i class="rdot" style="background:${r.col}"></i>${esc(r.nm)}</button>`).join('')}</div>
    <div class="chips rollw">${res.wins.map((nm, k) => `<button class="chip sm${k === i ? ' on' : ''}" data-rw="${k}">${esc(nm)}${res.lens[k] > 365 * 86400 / (SEC[ctf] || 86400) ? ` <small>(${nOf(k)} Starts)</small>` : ''}</button>`).join('')}</div>
    <div class="tradew"><table class="rank"><tr><th>Strategie (${esc(res.wins[i])})</th><th>Ø</th><th>Median</th><th>im Plus</th><th>schlägt Halten</th><th>schlechtestes</th><th>bestes</th><th>Vorsprung vs. Coin</th>${res.btc ? '<th>Vorsprung vs. BTC</th>' : ''}</tr>
    ${rows.map(r => { const w = r.w[i]; if (!w) return ''; return `<tr class="${/^(hold|trend)$/.test(sBase(r.st)) ? 'base' : ''}"><td><i class="rdot" style="background:${r.col}"></i>${esc(r.nm)}</td><td>${p(w.mean)}</td><td>${p(w.med)}</td>
      <td>${Math.round(w.pos)} %</td><td>${Math.round(w.beat)} %</td><td>${p(w.worst)}</td><td>${p(w.best)}</td><td>${p(w.vsC)}</td>${res.btc ? `<td>${p(w.vsB)}</td>` : ''}</tr>`; }).join('')}</table></div>
    <span class="mut">Je Laufzeit bis zu 150 Starts (${res.rows[0] && res.rows[0].w[i] ? res.rows[0].w[i].n : 0} hier), jeweils mit frischem Budget, nach Steuern. Vorsprung = Ergebnis der Strategie minus Kaufen &amp; Halten im selben Zeitraum
    ${res.btc ? '(„vs. BTC“: minus Halten von Bitcoin)' : '(bei Bitcoin dasselbe wie „vs. Coin“)'}. Einstellungen je Strategie wie in der Rangliste (vor dem letzten Prüffenster eingestellt) – für ältere Startpunkte also mit Rückblick.</span>
    <div style="margin-top:6px"><button class="chip sm" id="rollGo">Neu rechnen</button> <label class="mut">eigene Länge <input type="number" id="rollC" class="mtp" min="0" step="1" value="${rollCustom || ''}" placeholder="Kerzen"></label></div>`;
}
document.addEventListener('click', e => { const h = e.target.closest('[data-rh]'); if (h) { const k = h.dataset.rh; rollHide.has(k) ? rollHide.delete(k) : rollHide.add(k);
    store('rollHide', JSON.stringify([...rollHide])); let r = null; try { r = getJ(rollKey()); } catch (x) {} rollShow(r); return; }
  const b = e.target.closest('[data-rw]'); if (b) { rollSel = +b.dataset.rw; let r = null; try { r = getJ(rollKey()); } catch (x) {} rollShow(r); return; }
  if (e.target.id === 'rollGo') rollCalc(); });
document.addEventListener('change', e => { if (e.target.id !== 'rollC') return; rollCustom = Math.max(0, Math.round(+e.target.value || 0)); store('rollC', rollCustom); });
// ---- Wendepunkt-Analyse: Wo stand der Score an großen Hochs und Tiefs (Kurswende ≥ tpPct %) und an Allzeithochs?
// Anzeige wie überall: 0 = starkes Kaufen, 100 = starkes Verkaufen. Schwellen-Vorschlag nur aus dem Lernzeitraum (erste 70 %).
let tpPct = +(store('tpPct') || 20), tpSug = null;
// ohne Kauf-/Verkaufsrichtung (stehen immer auf 50) – in der Wendepunkt-Tabelle sinnlos
const TP_NEUTRAL = /^(ADX|Choppiness|Volatilität \(Squeeze\))/;
function tpRender(force){
  const box = $('tpa'), det = box && box.closest('details'); if (!box || !det || (!det.open && !force) || !G || !G.T) return;
  const T = G.T, c = T.c, n = c.length, Z = zArr(T); if (!Z) { box.innerHTML = '<span class="mut">Kein Score für diesen Zeitrahmen.</span>'; return; }
  const pv = pivotsOf(c, tpPct), split = Math.floor(n * 0.7), W = 30;
  let athMax = 0; const athAt = new Array(n); for (let i = 0; i < n; i++) { athAt[i] = c[i][2] >= athMax; athMax = Math.max(athMax, c[i][2]); }
  const ev = pv.map(([i, typ, conf]) => { let best = null, bo = 0, near = null;
      for (let q = Math.max(0, i - W); q <= Math.min(n - 1, i + 10); q++) { const v = Z[q]; if (v == null) continue;
        if (best == null || (typ < 0 ? v > best : v < best)) { best = v; bo = q - i; }
        if (Math.abs(q - i) <= 5) near = near == null ? v : typ < 0 ? Math.max(near, v) : Math.min(near, v); }
      return near == null ? null : {i, typ, conf, near, ext: best, off: bo, ath: typ > 0 && athAt[i]}; }).filter(Boolean);
  const lows = ev.filter(e => e.typ < 0), highs = ev.filter(e => e.typ > 0), aths = highs.filter(e => e.ath);
  const dv = v => Math.round(100 - v), cnt = (A, f) => A.filter(f).length;
  const line = (A, nm, up) => !A.length ? `<li>${nm}: keine im Zeitraum.</li>` : `<li><b>${nm}</b> (${A.length}): Score ${up ? '≤ 20' : '≥ 80'} an <b>${cnt(A, e => up ? e.near >= 80 : e.near <= 20)} von ${A.length}</b>,
      ${up ? '≤ 30' : '≥ 70'} an ${cnt(A, e => up ? e.near >= 70 : e.near <= 30)}, ${up ? '≤ 40' : '≥ 60'} an ${cnt(A, e => up ? e.near >= 60 : e.near <= 40)}. Extrem des Scores im Schnitt
      <b>${(() => { const o = A.reduce((a, e) => a + e.off, 0) / A.length; return Math.abs(o) < 1.5 ? 'genau am Wendepunkt' : o < 0 ? Math.round(-o) + ' Kerzen zu früh' : Math.round(o) + ' Kerzen zu spät'; })()}</b>
      (Ø Score am Punkt ${Math.round(A.reduce((a, e) => a + dv(e.near), 0) / A.length)}).</li>`;
  // Vorschlag aus dem Lernzeitraum: Schwelle, die ~75 % der Tiefs bzw. Hochs erreicht hätten; Bestätigung, wenn das Extrem früh kommt
  const q = (a, p) => { if (!a.length) return null; const b = a.slice().sort((x, y) => x - y); return b[Math.min(b.length - 1, Math.floor(p * (b.length - 1)))]; };
  const LL = lows.filter(e => e.conf < split), LH = highs.filter(e => e.conf < split);
  const bS = q(LL.map(e => e.near), 0.25), sS = q(LH.map(e => e.near), 0.75);
  const early = [...LL, ...LH].length ? [...LL, ...LH].reduce((a, e) => a + e.off, 0) / [...LL, ...LH].length < -2 : false;
  tpSug = bS != null && sS != null ? {bStart: Math.round(Math.min(95, Math.max(55, bS))), sStart: Math.round(Math.min(45, Math.max(5, sS))), tTurn: early ? 3 : 0} : null;
  const TL = lows.filter(e => e.i >= split), TH = highs.filter(e => e.i >= split);
  const chk = tpSug ? `Prüfzeitraum (letzte 30 %): Kauf-Schwelle an ${cnt(TL, e => e.near >= tpSug.bStart)} von ${TL.length} Tiefs erreicht, Verkaufs-Schwelle an ${cnt(TH, e => e.near <= tpSug.sStart)} von ${TH.length} Hochs.` : '';
  // je Indikator (Kaufzone/Verkaufszone, ±5 Kerzen, Kurswende ≥ 20 %)
  const ind = curInd(); let it = '';
  try { const H = ind && pivStats(T, ind);
    if (H) { const rows = Object.keys(H.tab).filter(k => !TP_NEUTRAL.test((D.names && D.names[k]) || k)).map(k => ({k, b: H.tab[k].b, s: H.tab[k].s})).filter(r => r.b.all || r.s.all)
        .map(r => Object.assign(r, {sc: ((r.b.all ? r.b.all[0] : 0) + (r.s.all ? r.s.all[0] : 0)) / 2})).sort((a, b) => b.sc - a.sc);
      const pc = x => !x ? '–' : x[1] < 5 ? `<span class="mut">zu wenige (${x[1]})</span>` : `${x[0]} % <small class="mut">(${x[1]})</small>`;
      it = `<b style="display:block;margin-top:10px">Je Indikator</b> <span class="mut">Kaufzone an Tiefs / Verkaufszone an Hochs (Wende ≥ 20 %), in Klammern Anzahl; „Prüfung“ = letzte 30 %</span>
        <div class="tradew"><table class="rank"><tr><th>Indikator</th><th>an Tiefs</th><th>an Hochs</th><th>Prüfung Tiefs</th><th>Prüfung Hochs</th></tr>
        ${rows.map(r => `<tr><td>${esc((D.names && D.names[r.k]) || r.k)}</td><td>${pc(r.b.all)}</td><td>${pc(r.s.all)}</td><td>${pc(r.b.test)}</td><td>${pc(r.s.test)}</td></tr>`).join('')}</table></div>`; } } catch (e) {}
  box.innerHTML = `<div class="chips"><span class="lbl">Wende ab</span>${[15, 20, 30, 50].map(p => `<button class="chip sm${p === tpPct ? ' on' : ''}" data-tpp="${p}">${p} %</button>`).join('')}</div>
    <ul class="diag">${line(lows, 'Große Tiefs', true)}${line(highs, 'Große Hochs', false)}${line(aths, 'davon Allzeithochs', false)}</ul>
    ${tpSug ? `<div class="diag"><b>Vorschlag aus dem Lernzeitraum</b>: kaufen ab Score ≤ ${100 - tpSug.bStart}, verkaufen ab Score ≥ ${100 - tpSug.sStart}${tpSug.tTurn ? ', mit Bestätigung (erst kaufen/verkaufen, wenn der Score 3 Punkte zurückdreht – das Extrem kam meist zu früh)' : ', ohne Bestätigung'}.
      <br><span class="mut">${chk}</span><br><button class="chip sm" id="tpApply">Schwellen übernehmen</button></div>` : '<div class="mut">Zu wenige Wendepunkte im Lernzeitraum für einen Vorschlag.</div>'}
    ${it}
    <div class="mut">Ein Wendepunkt steht erst fest, wenn der Kurs ${tpPct} % zurückgelaufen ist – der Score sieht ihn vorher nicht. Für die Gewichtung nach Treffsicherheit an Wendepunkten: Gewichtung „Wendepunkte“ (ohne Rückblick).</div>`;
}
document.addEventListener('toggle', e => { if (e.target.closest && e.target.closest('#tpbox') && e.target.open) setTimeout(tpRender, 30); }, true);
document.addEventListener('click', e => { const b = e.target.closest('[data-tpp]'); if (b) { tpPct = +b.dataset.tpp; store('tpPct', tpPct); tpRender(); return; }
  if (e.target.id === 'tpApply' && tpSug) { Object.assign(TR, tpSug); TRALL[trCur || trKey()] = Object.assign({}, TR); store('tr3', JSON.stringify(TRALL)); trForm(); trSync(); hint('Schwellen aus der Wendepunkt-Analyse übernommen'); show(true); } });
FB.push(['#tpApply', '✓ übernommen']);
// ---------------- Design: hell/dunkel umschalten (gespeichert), Startbildschirm
function setTheme(t){ document.documentElement.dataset.theme = t; store('theme', t);
  const m = document.getElementById('mtheme'); if (m) m.content = t === 'light' ? '#f3f5fb' : '#07080d';
  document.querySelectorAll('[data-theme-tg]').forEach(b => b.textContent = t === 'light' ? '☾' : '☀');
  if (cur && cur.data) { chartStale = curTab !== 'chart'; if (curTab === 'chart') show(true); else simulate(); } try { renderRank(); } catch (e) {} }
document.addEventListener('click', e => { if (!e.target.closest('[data-theme-tg]')) return; setTheme(document.documentElement.dataset.theme === 'light' ? 'dark' : 'light'); });
document.querySelectorAll('[data-theme-tg]').forEach(b => b.textContent = document.documentElement.dataset.theme === 'light' ? '☾' : '☀');
{ const m = document.getElementById('mtheme'); if (m) m.content = document.documentElement.dataset.theme === 'light' ? '#f3f5fb' : '#07080d'; }
setTimeout(() => { const sp = $('splash'); if (sp) { sp.classList.add('gone'); setTimeout(() => sp.remove(), 600); } }, 650);
// ---------------- Aufbau: Reiter unten, Einfach-/Profi-Modus, Übersichtskarte
const TABS = {chart: ['sumcard', 'tfsbox', 'ibox'], strat: ['trbox', 'simbox'], cmp: ['rankbox'], ind: ['allbox', 'pairbox', 'tpbox', 'statbox', 'fbox'], more: ['reportbox', 'patevbox', 'cdlbox', 'expbox', 'dnote', 'verline2']};
const TABNM = {chart: 'Übersicht', strat: 'Strategie', cmp: 'Vergleich', ind: 'Indikatoren', more: 'Mehr'};
var curTab = 'chart', chartStale = false;
function goTab(t){
  if (!TABS[t]) t = 'chart'; const changed = t !== curTab; curTab = t; store('tab', t);
  Object.entries(TABS).forEach(([k, ids]) => ids.forEach(id => { const e = $(id); if (e) e.classList.toggle('tabhide', k !== t); }));
  const bx = document.querySelector('#dmain > .box'); if (bx) bx.classList.toggle('tabhide', t !== 'chart');
  document.querySelectorAll('#tabbar button').forEach(b => b.classList.toggle('on', b.dataset.tab === t));
  $('tabtitle').textContent = TABNM[t];
  if (changed) { $('dmain').scrollTop = 0; $('detail').scrollTop = 0; }
  if (t === 'chart' && chartStale && cur && cur.data) { chartStale = false; setTimeout(() => show(true), 0); }
  if (t === 'ind') setTimeout(() => { try { tpRender(); } catch (e) {} }, 30);
  if (t === 'more') verData();
}
$('tabbar').addEventListener('click', e => { const b = e.target.closest('[data-tab]'); if (b) goTab(b.dataset.tab); });
let pro = store('pro') === '1';
function setPro(v){ pro = v; store('pro', v ? '1' : '0'); document.body.classList.toggle('simple', !v);
  document.querySelectorAll('#proseg button').forEach(b => b.classList.toggle('on', (b.dataset.pro === '1') === v)); }
document.addEventListener('click', e => { const b = e.target.closest('[data-pro]'); if (!b) return; setPro(b.dataset.pro === '1'); hint(pro ? 'Profi-Modus: alle Einstellungen sichtbar' : 'Einfach-Modus: nur das Wichtigste', 1500); });
['simStrat', 'simGoal', 'simStart', 'simBudget'].forEach(id => { const l = $(id) && $(id).closest('label'); if (l) l.classList.add('kern'); });
setPro(pro);
$('optMore').addEventListener('click', () => { const o = $('opts'), x = !o.classList.contains('x'); o.classList.toggle('x', x); store('optX', x ? '1' : '0'); $('optMore').textContent = x ? '× weniger' : '⋯ mehr'; });
if (store('optX') === '1') { $('opts').classList.add('x'); $('optMore').textContent = '× weniger'; }
$('simnote').classList.add('clamp'); $('simnote').addEventListener('click', () => $('simnote').classList.toggle('full'));
// Übersichtskarte: Score jetzt, Zone, aktive Strategie, Ergebnis gegenüber Halten, BTC-Bestand, letztes Signal
function verData(){ try { const e = $('verdata'), u = typeof D !== 'undefined' && D ? D.updated : null; if (u) { const d = new Date(typeof u === 'number' && u < 1e12 ? u * 1000 : u), t = isNaN(d) ? String(u) : d.toLocaleString('de-DE', {dateStyle: 'short', timeStyle: 'short'}) + ' Uhr';
  if (e) e.textContent = t; document.querySelectorAll('.hvd').forEach(x => x.textContent = ' · Lauf ' + t); } } catch (x) {} }
setTimeout(verData, 0);
function sumCard(o){
  const el = $('sumcard'); if (!el || !G || !G.T) return;
  const Z = (o && o.Z) || zArr(G.T); let z = null; if (Z) for (let i = Z.length - 1; i >= 0; i--) if (Z[i] != null) { z = Z[i]; break; }
  if (ssrc === 'L' && cur && cur.meta && cur.meta.gl != null) z = cur.meta.gl;   // v62: überall dieselbe Zahl wie in der Liste
  const dv = z == null ? null : Math.round(100 - z), zone = z == null ? '' : z >= TR.bStart ? 'Kaufzone' : z <= TR.sStart ? 'Verkaufszone' : 'neutral';
  const zc = zone === 'Kaufzone' ? 'var(--buy)' : zone === 'Verkaufszone' ? 'var(--sell)' : 'var(--mut)';
  const p = v => v == null || !isFinite(v) ? '–' : `<b class="${v >= 0 ? 'up' : 'dn'}">${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(Math.abs(v) < 10 ? 1 : 0).replace('.', ',')} %</b>`;
  el.innerHTML = `<div class="sct"><div><small>${ssrc === 'L' ? 'Hauptscore (Tag + Woche)' : 'Score jetzt (' + esc(TFL[ctf] || ctf) + ')'}</small><span class="scv" style="color:${zc}">${dv == null ? '–' : dv}</span> <span class="scz" style="color:${zc}">${zone}</span></div>
      <div class="scs"><small>Strategie</small><b>${o ? esc(STRATS[o.st] || o.st) : 'Simulation aus'}</b>${goalBTC() ? '<span class="chip sm on" style="--c:#f7931a">Ziel BTC</span>' : ''}</div></div>
    <div class="sbar">${dv == null ? '' : `<i style="left:${Math.max(0, Math.min(100, dv))}%"></i>`}<span>Kaufen</span><span>Verkaufen</span></div>
    ${o ? `<div class="scg"><div><small>Strategie</small>${p(o.gp)}</div><div><small>Halten</small>${p(o.hp)}</div><div><small>${goalBTC() ? 'mehr BTC' : 'Vorsprung'}</small>${goalBTC() ? p(o.btc) : p(o.gp - o.hp)}</div></div>
      ${o.ph ? `<div class="scl">Marktphase: <b style="color:${{u: 'var(--buy)', s: 'var(--mut)', d: 'var(--sell)'}[o.ph]}">${{u: 'aufwärts', s: 'seitwärts', d: 'abwärts'}[o.ph]}</b></div>` : ''}
      <div class="scl">${o.last ? `Letzte Aktion: <b class="${/^(Kauf|Nachkauf|Tief|Eindecken)/.test(o.last[1]) ? 'up' : 'dn'}">${esc(o.last[1])}</b> am ${fmtDate(o.last[0])} zu ${price(o.last[2])}` : 'Noch keine Aktion im Zeitraum.'} <span class="mut">› Strategie</span></div>` : '<div class="scl mut">Simulation einschalten, um Strategie und Ergebnis hier zu sehen.</div>'}`;
}
$('sumcard').addEventListener('click', () => goTab('strat'));
// ---- Indikator-Kombinationen: Signal nur, wenn ZWEI Indikatoren gleichzeitig in der Kauf- bzw. Verkaufszone sind.
// Ereignis = Eintritt in die gemeinsame Zone; Treffer = Kurs H Kerzen später in der richtigen Richtung.
// Auswahl nur im Lernzeitraum (erste 70 %), die Prüfquote (letzte 30 %) zeigt, ob es auf neuen Daten hält.
let pairH = +(store('pairH') || 20), pairTh = +(store('pairTh') || 65), pairBusy = false;
async function pairCalc(){
  const box = $('pairs'), det = box && box.closest('details'); if (!box || !det || !det.open || pairBusy || !G || !G.T) return;
  const ind = curInd(); if (!ind || !ind.s) { box.innerHTML = '<span class="mut">Teil-Scores werden noch geladen – gleich nochmal öffnen.</span>'; return; }
  pairBusy = true;
  try {
    const T = G.T, c = T.c, n = c.length, pre = T.pre || 0, split = Math.floor(n * 0.7), H = pairH, th = pairTh;
    const names = Object.keys(ind.s).filter(k => D.go && D.go[k] && !excl.has(k));
    const sm = (h, m) => (h + 1) / (m + 2);
    // Zone je Indikator und Seite als Bit-Arrays: 1 = in der Zone
    const LN = Math.max(0, ...names.map(k => ind.s[k].length));
    const zone = {}; names.forEach(k => { const a = ind.s[k], b = new Uint8Array(a.length), sl = new Uint8Array(a.length);
      for (let i = 0; i < a.length; i++) { const v = a[i]; if (v == null) continue; if (v >= th) b[i] = 1; if (v <= 100 - th) sl[i] = 1; } zone[k] = {b, s: sl}; });
    const evalZ = (Zf, up) => { let lh = 0, lm = 0, th2 = 0, tm = 0, prev = 0;
      for (let i = 1; i < LN; i++) { const z = Zf(i); if (z && !prev) { const j = i + pre; if (j >= 0 && j + H < n) {
            const ok = up ? c[j + H][4] > c[j][4] : c[j + H][4] < c[j][4]; if (j + H < split) { lm++; lh += ok; } else if (j >= split) { tm++; th2 += ok; } } } prev = z; }
      return {lr: lm ? sm(lh, lm) : null, lm, tr: tm ? th2 / tm : null, tm}; };
    // Basisquote: irgendeine Kerze (wie oft steigt der Kurs in H Kerzen überhaupt?)
    let bu = 0, bn = 0; for (let j = 0; j + H < split; j++) { bn++; if (c[j + H][4] > c[j][4]) bu++; } const baseUp = bn ? bu / bn : 0.5;
    const single = {}; names.forEach(k => ['b', 's'].forEach(sd => { single[k + sd] = evalZ(i => zone[k][sd][i], sd === 'b'); }));
    const res = []; let cnt = 0;
    for (let x = 0; x < names.length; x++) for (let y = x + 1; y < names.length; y++) {
      if (++cnt % 40 === 0) { box.innerHTML = `<span class="mut">Prüfe Kombinationen … ${cnt} von ${names.length * (names.length - 1) / 2}</span>`; await new Promise(r => setTimeout(r, 0)); }
      const A = names[x], B = names[y];
      ['b', 's'].forEach(sd => { const za = zone[A][sd], zb = zone[B][sd], r = evalZ(i => za[i] & zb[i], sd === 'b'); if (r.lm < 10) return;
        const sa = single[A + sd], sb = single[B + sd], best = Math.max(sa.lr || 0, sb.lr || 0);
        res.push({A, B, sd, r, best, gain: r.lr - best, sa, sb}); }); }
    const fmt = v => v == null ? '–' : Math.round(v * 100) + ' %';
    const show = sd => { const L = res.filter(q => q.sd === sd && q.gain > 0.03).sort((a, b) => (b.r.lr - 0.5) * Math.sqrt(b.r.lm) - (a.r.lr - 0.5) * Math.sqrt(a.r.lm)).slice(0, 12);      // Quote und Fallzahl zusammen
      if (!L.length) return '<div class="mut">Keine Kombination trifft im Lernzeitraum klar besser als ihr bester Einzel-Indikator.</div>';
      return `<div class="tradew"><table class="rank"><tr><th>Kombination</th><th>Lernen</th><th>Prüfung</th><th>einzeln (Lernen)</th></tr>
        ${L.map(q => { const hold = q.r.tr != null && q.r.tm >= 5 && q.r.tr >= Math.max(q.sa.tr || 0, q.sb.tr || 0);
          return `<tr><td><b>${esc(q.A)}</b> + <b>${esc(q.B)}</b></td><td><b class="up">${fmt(q.r.lr)}</b> <small class="mut">(${q.r.lm}×)</small></td>
          <td>${q.r.tm ? `<b class="${hold ? 'up' : 'dn'}">${fmt(q.r.tr)}</b> <small class="mut">(${q.r.tm}×)</small>` : '<span class="mut">keine Fälle</span>'}</td>
          <td><small>${fmt(q.sa.lr)} / ${fmt(q.sb.lr)}</small></td></tr>`; }).join('')}</table></div>`; };
    const nb = res.filter(q => q.gain > 0.03).length, tested = res.filter(q => q.gain > 0.03 && q.r.tm >= 5), held = tested.filter(q => q.r.tr >= Math.max(q.sa.tr || 0, q.sb.tr || 0)).length;
    box.innerHTML = `<div class="chips"><span class="lbl">Prüfabstand</span>${[5, 10, 20, 50].map(h => `<button class="chip sm${h === H ? ' on' : ''}" data-ph="${h}">${h} K</button>`).join('')}
        <span class="lbl" style="margin-left:6px">Zone ab</span>${[60, 65, 70].map(t => `<button class="chip sm${t === th ? ' on' : ''}" data-pt="${t}">${100 - t}/${t}</button>`).join('')}</div>
      <div class="diag">Geprüft: ${names.length} Indikatoren, ${cnt} Paare je Seite (${res.length} Paar-Seiten mit mind. 10 Fällen im Lernzeitraum). Zum Vergleich: Der Kurs stieg in ${H} Kerzen bei ${Math.round(baseUp * 100)} % aller Kerzen.
        <b>${nb}</b> Paare trafen im Lernzeitraum mindestens 3 Punkte besser als ihr bester Einzel-Indikator; davon hielten <b>${held} von ${tested.length}</b> das auch im Prüfzeitraum.</div>
      <b style="display:block;margin-top:10px">▲ Kauf: beide in der Kaufzone</b>${show('b')}${(() => { PAIRS_TXT = ['b', 's'].map(sd => (sd === 'b' ? 'Kauf: ' : 'Verkauf: ') + res.filter(q => q.sd === sd && q.gain > 0.03).sort((a, b) => (b.r.lr - 0.5) * Math.sqrt(b.r.lm) - (a.r.lr - 0.5) * Math.sqrt(a.r.lm)).slice(0, 12)
          .map(q => `${q.A} + ${q.B}: Lernen ${Math.round(q.r.lr * 100)} % (${q.r.lm}×), Prüfung ${q.r.tr == null ? '–' : Math.round(q.r.tr * 100) + ' %'} (${q.r.tm}×), einzeln ${Math.round((q.sa.lr || 0) * 100)}/${Math.round((q.sb.lr || 0) * 100)} %`).join('; ')).join('\n') + `\n(Prüfabstand ${H} Kerzen, Zone ${100 - th}/${th}; ${held} von ${tested.length} hielten in der Prüfung)`; return ''; })()}
      <b style="display:block;margin-top:10px">▼ Verkauf: beide in der Verkaufszone</b>${show('s')}
      <div class="mut" style="margin-top:6px">Grün in „Prüfung“ = die Kombination trifft auch auf neuen Daten mindestens so gut wie beide Einzel-Indikatoren. Ehrlich gesagt: Bei über tausend getesteten Paaren sehen einige allein durch Zufall gut aus – zählen sollten nur die, die in der Prüfung grün bleiben und viele Fälle haben.</div>`;
  } catch (e) { box.innerHTML = '<span class="mut">Berechnung fehlgeschlagen.</span>'; console.log(e); } finally { pairBusy = false; }
}
document.addEventListener('toggle', e => { if (e.target.closest && e.target.closest('#pairbox') && e.target.open) setTimeout(pairCalc, 30); }, true);
document.addEventListener('click', e => { const h = e.target.closest('[data-ph]'), t = e.target.closest('[data-pt]');
  if (h) { pairH = +h.dataset.ph; store('pairH', pairH); pairCalc(); } else if (t) { pairTh = +t.dataset.pt; store('pairTh', pairTh); pairCalc(); } });
// ---- Rangliste für den geöffneten Coin (Ergebnis 7 Tage gemerkt)
const RANK_DAYS = 7;
const simSig = () => JSON.stringify([SIM.goal, SIM.budget, SIM.prod, SIM.lev, SIM.fee, SIM.slip, SIM.fund, SIM.dPct, SIM.pStake, SIM.pMax, SIM.lsL, SIM.lsS, SIM.rule, SIM.taxP, SIM.taxC, SIM.freeP, SIM.freeC, TR.mand || {}, TR.bN, TR.sN, TR.bStep, TR.sStep, TR.bRe, TR.sRe, TR.sSize]);
const linesSig = () => { if (!cur) return ''; const a = JSON.stringify(linesGet(cur.meta.s, ctf)); let h = 0; for (let i = 0; i < a.length; i++) h = (h * 31 + a.charCodeAt(i)) | 0; return h.toString(36); };
const rank1Key = () => rank1KeyFor(wmode);
// Ranglisten und rollierende Analysen: zusätzlich im Speicher halten – der Browser-Speicher ist klein (ca. 5 MB) und lief voll,
// dann fehlte die Rangliste im „Alle Daten“-Bericht. Alte Einträge früherer Versionen werden beim Start gelöscht.
var MEMJ = {};
var getJ = k => { if (k in MEMJ) return MEMJ[k]; try { return JSON.parse(store(k) || 'null'); } catch (e) { return null; } };
var putJ = (k, o) => { MEMJ[k] = o; try { localStorage.setItem(k, JSON.stringify(o)); } catch (e) { cleanOld(true); try { localStorage.setItem(k, JSON.stringify(o)); } catch (e2) {} } };
function cleanOld(hard){ try { const ks = []; for (let q = 0; q < localStorage.length; q++) ks.push(localStorage.key(q));
  ks.forEach(k => { if (/^rank4\|v/.test(k) && !k.startsWith('rank4|v68|')) localStorage.removeItem(k); });
  if (hard) ks.filter(k => k && k.startsWith('rank4|v68|') && !(k in MEMJ)).forEach(k => localStorage.removeItem(k)); } catch (e) {} }
cleanOld(false);
const rank1KeyFor = wm => cur ? `rank4|v68|${wm}${weed ? '~w' : ''}${patW ? '~p' : ''}|${wm === 'man' ? JSON.stringify(manW).length : ''}|${LW}|${linesSig()}|${cur.meta.s}|${trKey()}|${ctf}|${simSig()}` : null;
let rankBusy = null, rankChart = null, rankHide = new Set();
try { rankHide = new Set(JSON.parse(store('rankHide') || '[]')); } catch (e) {}
let rankPending = false, rankSeen = false;
function rankVisible(){ const d = $('rankbox') && $('rankbox').querySelector('details'); return !!(d && d.open && rankSeen); }
try { new IntersectionObserver(es => { rankSeen = es.some(e => e.isIntersecting); if (rankSeen && rankPending) renderRank(); }, {rootMargin: '200px'}).observe($('rankbox')); } catch (e) { rankSeen = true; }
document.addEventListener('toggle', e => { if (e.target.closest && e.target.closest('#rankbox') && e.target.open && rankPending) setTimeout(renderRank, 50); }, true);
function renderRank(){
  if (!G || !cur) return;
  const key = rank1Key(); let o = getJ(key);
  if (o && Date.now() - o.at < RANK_DAYS * 864e5) { rankShow1(o); rankAllShow(); return; }
  if (rankBusy === key) return;
  // erst rechnen, wenn der Bereich offen und auf dem Bildschirm ist – sonst bremst es beim Umschalten im Chart
  if (!rankVisible()) { $('rank1').innerHTML = '<span class="mut">Die Rangliste wird berechnet, sobald du hierher scrollst.</span>'; rankPending = true; return; }
  rankPending = false;
  clearTimeout(renderRank.t); renderRank.t = setTimeout(async () => {
    if (!G || !cur || rank1Key() !== key) return;
    const o2 = await rankCompute(key, t => { if (rank1Key() === key) $('rank1').innerHTML = `<span class="mut">${esc(t)}</span>`; });
    if (!o2 || rank1Key() !== key) return;
    rankShow1(o2); rankAllShow();
  }, 400);
}
// Rangliste für den aktuellen Coin und Zeitrahmen rechnen und speichern (liefert das Ergebnis)
// ---------------- Zusatz-Strategien außerhalb der Einzel-Coin-Simulation (v49)
// Rotation: alle 7 Tage die k stärksten der 10 größten Coins halten (Stärke = Kursänderung über L Tage), nur wenn positiv – sonst Bargeld.
// Funding-Carry: Bitcoin kaufen und gleich viel Perpetual short → kursneutral, man kassiert die Funding-Rate (nur wenn sie positiv ist).
// Phasen-Sieger: je Marktphase (aufwärts/seitwärts/abwärts) die Strategie nehmen, die in dieser Phase BISHER am besten lief.
// Alle drei liefern eine Depotkurve in denselben Einheiten wie „Kaufen & Halten“ (gleicher Startwert).
// v62: „Bestätigung über mehrere Ebenen“ – kaufen nur, wenn Tages-Score, Wochen-Score (und optional Gesamtmarkt) alle auf Kaufen
// stehen (Anzeige ≤ 30), verkaufen nur, wenn alle auf Verkaufen stehen (≥ 70). Feste Schwellen, nichts optimiert. Werte wie damals
// berechnet: Wochen- und Marktwert = letzter abgeschlossener Stand zum Schluss der jeweiligen Kerze.
let CFM_B = 60, CFM_S = 40;   // intern (hoch = Kauf) – v63: 40/60 statt 30/70 (mit 30/70 standen Tag und Woche nie gleichzeitig auf Verkaufen)
function mapZ(T, X, arr, sx, sT){ const out = new Array(T.c.length).fill(null); if (!X || !arr) return out; let k = -1; const off = X.c.length - arr.length;   // v65: Score-Reihe kann kürzer sein (am Ende ausgerichtet)
  for (let j = 0; j < T.c.length; j++) { const cl = T.c[j][0] + sT; while (k + 1 < X.c.length && X.c[k + 1][0] + sx <= cl) k++; out[j] = k - off >= 0 ? arr[k - off] ?? null : null; } return out; }
function mktZ(T, sT){ const out = new Array(T.c.length).fill(null), M = D.mks || []; let k = -1;
  for (let j = 0; j < T.c.length; j++) { const cl = T.c[j][0] + sT; while (k + 1 < M.length && M[k + 1][0] <= cl) k++; out[j] = k >= 0 ? M[k][1] : null; } return out; }
function cfmSeries(data, T, withMkt, tf){ const t1 = data.tf['1d'], t7 = data.tf['1w'], sT = SEC[tf || ctf] || 86400; if (!t1 || !t7 || !t1.zl || !t7.zl) return null;
  const a = mapZ(T, t1, t1.zl, 86400, sT), b = mapZ(T, t7, t7.zl, 604800, sT), m = withMkt ? mktZ(T, sT) : null; return {a, b, m, sT}; }
// v66: relative Zonen – jede Ebene zählt als „Kaufen“, wenn sie unter den kaufstärksten 20 % ihrer bisherigen Werte liegt (nur Vergangenheit),
// als „Verkaufen“ unter den schwächsten 20 %. Der gedämpfte Wochen-Score kommt so überhaupt in beide Zonen.
var CFM_REL = true;
function pctRank(a){ const out = new Array(a.length).fill(null), sorted = []; for (let j = 0; j < a.length; j++) { const v = a[j]; if (v == null) continue;
    let lo = 0, hi = sorted.length; while (lo < hi) { const md = (lo + hi) >> 1; if (sorted[md] < v) lo = md + 1; else hi = md; } if (sorted.length >= 100) out[j] = lo / sorted.length * 100; sorted.splice(lo, 0, v); } return out; }
function cfmRun(T, S0, j0, base){ const c = T.c, n = c.length, eq = new Array(n).fill(null), ev = []; let cash = base, units = 0, fees = 0, inv = 0, tIn = 0;
  const S = CFM_REL ? (S0._rel = S0._rel || {a: pctRank(S0.a), b: pctRank(S0.b), m: S0.m ? pctRank(S0.m) : null, sT: S0.sT}) : S0, B_ = CFM_REL ? 80 : CFM_B, S_ = CFM_REL ? 20 : CFM_S;
  const all = (j, f) => [S.a[j], S.b[j]].concat(S.m ? [S.m[j]] : []).every(v => v != null && f(v));
  for (let j = j0; j < n; j++) { const px = c[j][4];
    if (j > j0 && cash > 0) cash *= 1 + rfAt(c[j][0]) / 100 * S.sT / 31557600;
    if (!units && all(j, v => v >= B_)) { const fe = cash * 0.0015; units = (cash - fe) / px; fees += fe; cash = 0; ev.push([j, 'Kauf', px]); }
    else if (units && all(j, v => v <= S_)) { const g = units * px, fe = g * 0.0015; cash = g - fe; fees += fe; units = 0; ev.push([j, 'Verkauf', px]); }
    eq[j] = cash + units * px; tIn++; if (units) inv++; }
  return {eq, ev, fees, inv: tIn ? inv / tIn * 100 : 0}; }
// ---------------- v63: Muster-Rating (0–100) aus Zeitrahmen, bisheriger Trefferquote des Mustertyps (alle Coins) und Berührungen
const MR_TF = {'1h': 10, '4h': 25, '1d': 50, '5d': 60, '1w': 75, '2w': 85, '1M': 100};
function mrEdge(code, tf){ const P = D.patpool && D.patpool.P, v = P && P[code + '+']; if (!v) return 0; const t = v[4] && v[4][tf]; return t && t[0] >= 20 ? t[1] : (v[2] || 0); }
// v64: Berührungen auch nur aus Schlusskursen (Schluss innerhalb 0,3 ATR an der Linie; Dochte dürfen durchstechen)
function touchesC(T, lineAt, from, to){ const c = T.c, atr = atrArr(T), out = []; let last = -99;
  for (let k = Math.max(1, Math.ceil(from)); k <= Math.min(c.length - 1, Math.floor(to)); k++) { const y = lineAt(k), tol = 0.3 * (atr[k] || 0); if (!(y > 0) || !tol) continue;
    const d = Math.abs(c[k][4] - y); if (d <= tol && k - last >= 3) { out.push([k, 1 - d / tol]); last = k; } } return out; }
var MR_CLOSE = false;
function mrRating(e, tf){ const tp = MR_CLOSE ? e.tpC : e.tp, ac = MR_CLOSE ? e.accC : e.acc;
  const tfp = MR_TF[tf] ?? 50, hit = Math.max(0, Math.min(100, 50 + 2.5 * mrEdge(e[1], tf))), tch = Math.max(0, Math.min(100, ((tp || 0) - 1) * 25 + (ac || 0) * 25));
  return Math.round(0.3 * tfp + 0.35 * hit + 0.35 * tch); }
function mrEvents(T, ind, tf){ const pre = T.pre || 0, n = T.c.length; if (!ind || !ind.pat) return []; patTP(ind, T);
  if (ind._tpcN !== T.c.length) { ind._tpcN = T.c.length; ind.pat.forEach(e => { const ln = e[6] || []; let mn = Infinity, aS = 0, aN = 0;
      ln.forEach(([a, ya, b, yb]) => { const f = k => ya + (yb - ya) * (b === a ? 0 : (k - pre - a) / (b - a)); const t = touchesC(T, f, a + pre, e[0] + pre - 1); mn = Math.min(mn, t.length); t.forEach(q => { aS += q[1]; aN++; }); });
      e.tpC = mn === Infinity ? 0 : mn; e.accC = aN ? aS / aN : 0; }); }
  return ind.pat.filter(e => e[6] && e[6].length >= 2 && e[5] && e[5].length).map(e => { const j = e[0] + pre;
      const lines = e[6].map(([a, ya, b, yb]) => k => ya + (yb - ya) * (b === a ? 0 : (k - pre - a) / (b - a)));
      const lowF = lines.reduce((x, f) => f(j) < x(j) ? f : x), upF = lines.reduce((x, f) => f(j) > x(j) ? f : x);
      const k0 = Math.min(...e[6].map(l => l[0])) + pre, kc = Math.min(j, Math.max(...e[5].map(p => p[0])) + pre + 3);
      return {e, j, kc, lowF, upF, len: Math.max(5, j - k0), r: mrRating(e, tf)}; }).filter(x => x.j > 0 && x.j < n).sort((a, b) => a.kc - b.kc); }
// Hohes Rating: Einstieg schon an der Berührung der unteren Musterlinie (knapper Stop 1 ATR darunter, Größe so, dass ein Stop ≈ 5 % kostet, höchstens 3×).
// Niedrigeres Rating: erst Ausbruch nach oben, Einstieg beim Retest der Ausbruchsmarke (ohne Hebel). top20: nur Muster mit Rating in den besten 20 %
// der bis dahin bekannten Ratings. Hinweis: Muster stehen erst beim Ausbruch fest – der frühe Einstieg ist dadurch leicht geschönt.
function mrSim(T, ind, j0, base, o){ const c = T.c, n = c.length, atr = atrArr(T), tf = o.tf || ctf, eq = new Array(n).fill(null), tr = [];
  const evs = mrEvents(T, ind, tf).filter(x => x.j > j0), seen = [];
  for (const x of evs) { let ok = true; if (o.top20) { if (seen.length < 10) ok = false; else { const s2 = seen.slice().sort((a, b) => a - b); ok = x.r >= s2[Math.floor(s2.length * 0.8)]; } } seen.push(x.r); x.ok = ok; x.used = false; }
  const cpy = 31557600 / (SEC[tf] || 86400), fee = 0.0015; let cash = base, pos = null, fees = 0, inv = 0, tIn = 0;
  for (let j = j0; j < n; j++) { const [t, op, hi, lo, cl] = c[j];
    if (j > j0 && !pos) cash *= 1 + rfAt(t) / 100 / cpy;
    if (pos) { if (pos.lev > 1) pos.fund += (pos.lev - 1) * pos.m * 0.10 / cpy;
      let ex = null, why = ''; if (lo <= pos.stop) { ex = Math.min(op, pos.stop); why = 'Stop'; } else if (hi >= pos.tgt) { ex = Math.max(op, pos.tgt); why = 'Ziel'; } else if (j >= pos.until) { ex = cl; why = 'Zeit'; }
      if (ex != null) { const fe = pos.m * pos.lev * (ex / pos.px) * fee; fees += fe; cash = Math.max(0, pos.m * (1 + pos.lev * (ex / pos.px - 1)) - pos.fund - fe); tr.push({j0: pos.j0, j, kind: pos.kind, ret: pos.lev * (ex / pos.px - 1), why, lev: pos.lev, r: pos.r}); pos = null; } }
    if (!pos && j < n - 1) for (const x of evs) { if (!x.ok || x.used || j < x.kc) continue; const a = atr[j] || 0; if (!a) continue;
      if (x.r >= o.rhi) { if (j > x.j) { x.used = true; continue; } const L = x.lowF(j), U = x.upF(j); if (!(L > 0) || !(U > cl * 1.01)) continue;
        if (lo <= L + 0.3 * a && cl >= L) { const stop = L - a, risk = (cl - stop) / cl; if (!(risk > 0)) continue; const lev = Math.max(0.25, Math.min(3, 0.05 / risk));
          const fe = cash * lev * fee; fees += fe; pos = {m: cash - fe, px: cl, stop, tgt: U, until: j + x.len, lev, fund: 0, j0: j, kind: 'früh', r: x.r}; cash = 0; x.used = true; break; } }
      else { if (x.e[2] !== 1 || j <= x.j) continue; if (j > x.j + 10) { x.used = true; continue; } const lvl = x.e[3];
        if (lo <= lvl + 0.5 * a && cl > lvl) { const stop = lvl - a, tg = x.e[4] > cl * 1.01 ? x.e[4] : cl * 1.1, fe = cash * fee; fees += fe;
          pos = {m: cash - fe, px: cl, stop, tgt: tg, until: j + 3 * x.len, lev: 1, fund: 0, j0: j, kind: 'Retest', r: x.r}; cash = 0; x.used = true; break; } } }
    eq[j] = pos ? Math.max(0, pos.m * (1 + pos.lev * (cl / pos.px - 1)) - pos.fund) : cash; tIn++; if (pos) inv++; }
  return {eq, tr, fees, inv: tIn ? inv / tIn * 100 : 0}; }
async function mrReport(){ const m = D.coins.find(x => x.s === 'BTC'); if (!m) return 'kein Bitcoin';
  if (!cache[m.f]) { const r = await fetch('data/' + m.f + '.json?v=' + encodeURIComponent(D.updated)); cache[m.f] = await r.json(); }
  const out = ['Rating 0–100 = 30 % Zeitrahmen + 35 % Trefferquote des Mustertyps (alle Coins, Langzeit) + 35 % Berührungen (Anzahl und Genauigkeit). Ab der Rating-Grenze Einstieg an der unteren Linie (Stop 1 ATR darunter, Hebel so, dass ein Stop ≈ 5 % kostet, max. 3×), sonst Ausbruch + Retest ohne Hebel. ⚠ Muster stehen erst beim Ausbruch fest → der frühe Einstieg ist leicht geschönt; die Trefferquoten aller Coins enthalten auch spätere Jahre.'];
  for (const tf of ['1d', '1w']) { const T = cache[m.f].tf[tf]; if (!T || !T.c) continue; const ik = m.f + '_' + tf;
    if (!indCache[ik]) { try { const r = await fetch('data/ind/' + ik + '.json?v=' + encodeURIComponent(D.updated)); indCache[ik] = r.ok ? await r.json() : null; } catch (e) {} }
    const ind = indCache[ik]; if (!ind) continue; const c = T.c, n = c.length, j0 = Math.max(0, n - Math.round(9 * 31557600 / SEC[tf])), evs = mrEvents(T, ind, tf);
    const rs = evs.map(x => x.r).sort((a, b) => a - b), q = p => rs.length ? rs[Math.floor(rs.length * p)] : '–';
    out.push(`\n${TFL[tf]} (letzte 9 Jahre ab ${fmtDate(c[j0][0])}): ${evs.length} Muster mit Linien, Rating Median ${q(0.5)}, oberstes Fünftel ab ${q(0.8)}.`);
    out.push('Rating-Grenze für frühen Einstieg | nur Top 20 % | Trades | Treffer % | Ø je Trade | mehr/weniger BTC als Halten');
    for (const [rhi, top20, cl] of [[101, false, 0], [101, true, 0], [70, false, 0], [70, true, 0], [55, false, 0], [55, true, 0], [0, false, 0], [0, true, 0], [70, false, 1], [70, true, 1], [55, false, 1], [55, true, 1]]) { MR_CLOSE = !!cl; const R = mrSim(T, ind, j0, 10000, {rhi, top20, tf}); MR_CLOSE = false;
      const w = R.tr.filter(t => t.ret > 0).length, av = R.tr.length ? R.tr.reduce((a, t) => a + t.ret, 0) / R.tr.length * 100 : null;
      const btc = ((R.eq[n - 1] / c[n - 1][4]) / (R.eq[j0] / c[j0][4]) - 1) * 100;
      out.push(`${rhi > 100 ? 'nie (nur Retest)' : rhi === 0 ? 'immer früh' : 'ab ' + rhi}${cl ? ' (Berührungen per Schluss)' : ''} | ${top20 ? 'ja' : 'nein'} | ${R.tr.length} | ${R.tr.length ? Math.round(w / R.tr.length * 100) : '–'} | ${av == null ? '–' : (av >= 0 ? '+' : '') + av.toFixed(1).replace('.', ',') + ' %'} | ${(btc >= 0 ? '+' : '') + Math.round(btc)} %`); } }
  return out.join('\n'); }

// ---------------- v63: Konfluenz – Preiszonen, auf die mehrere Methoden gleichzeitig zeigen (nur damals bekannte Werte)
function confPrep(T, ind, tf){ const c = T.c, n = c.length, dd = new Array(n).fill(null); let ath = 0, crash = false, low = Infinity; const dds = [];
  for (let j = 0; j < n; j++) { const h = c[j][2], l = c[j][3]; if (h > ath) { if (crash) { dds.push(1 - low / ath); crash = false; } ath = h; low = Infinity; }
    if (l < low) low = l; if (!crash && 1 - l / ath >= 0.7) crash = true;
    if (dds.length >= 2) { const a = dds[dds.length - 1], b = dds[dds.length - 2], dN = Math.max(0.5, Math.min(a, a * a / b)); dd[j] = ath * (1 - dN); } }
  return {dd, pats: mrEvents(T, ind, tf)}; }
function confLevels(T, ind, j, P){ const L = [], pre = T.pre || 0, ov = (ind && ind.ov) || {}, g = (grp, lab) => { const a = ov[grp] && ov[grp][lab], v = a ? a[j - pre] : null; return v > 0 ? v : null; };
  const add = (m, v, w) => { if (v > 0 && isFinite(v)) L.push({m, v, w}); };
  add('Realized Price', g('Realized Price', 'Realized Price'), 1); add('Realized −30 %', g('Realized Price', 'Realized Price −30 %'), 1);
  const bu = g('Realized Price', 'RP-Topzone Band unten'), bo = g('Realized Price', 'RP-Topzone Band oben'); if (bu && bo) add('RP-Topzone', (bu + bo) / 2, 1);
  add('200-Wochen-Ø', g('BTC 200-Wochen-Ø', '200-Wochen-Ø'), 1); add('Mayer 0,8×', g('BTC Mayer-Multiple', '0,8 × SMA 200'), 1); add('Mayer 2,4×', g('BTC Mayer-Multiple', '2,4 × SMA 200'), 1);
  add('Pi-Cycle-Boden', g('BTC Pi-Cycle-Boden', '0,745 × SMA 471'), 1); add('Pi-Cycle-Top', g('BTC Pi-Cycle', '2 × SMA 350'), 1); add('Absturz-Ziel (schrumpfend)', P.dd[j], 1);
  add('Volumen-Profil POC', g('Volumen-Profil', 'POC'), 0.75); add('VWAP ab Tief', g('Anchored VWAP', 'VWAP ab Tief'), 0.75); add('VWAP ab Hoch', g('Anchored VWAP', 'VWAP ab Hoch'), 0.75);
  add('Unterstützung', g('Unterstützung/Widerstand', 'Unterstützung'), 0.75); add('Widerstand', g('Unterstützung/Widerstand', 'Widerstand'), 0.75);
  add('Elliott Ziel A', g('Elliott-Wellen', 'Ziel A'), 0.5); add('Elliott Ziel B', g('Elliott-Wellen', 'Ziel B'), 0.5);
  for (const x of P.pats) { if (x.j > j || j > x.j + 2 * x.len || x.e[4] == null) continue; add('Musterziel', x.e[4], Math.max(0.3, x.r / 100)); }
  return L; }
function confClusters(L){ const s = L.slice().sort((a, b) => a.v - b.v), out = []; let cur = null;
  for (const x of s) { if (cur && x.v <= cur.lo * 1.06) { cur.it.push(x); cur.hi = x.v; } else { cur = {lo: x.v, hi: x.v, it: [x]}; out.push(cur); } }
  return out.map(z => { const ms = new Set(z.it.map(x => x.m)), w = z.it.reduce((a, x) => a + x.w, 0); return {lo: z.lo * 0.985, hi: z.hi * 1.015, mid: z.it.reduce((a, x) => a + x.v * x.w, 0) / w, k: ms.size, w, ms: [...ms]}; }); }
function confEval(T, ind, tf){ const c = T.c, n = c.length, P = confPrep(T, ind, tf), spd = SEC[tf] || 86400, step = Math.max(1, Math.round(7 * 86400 / spd)), H = Math.round(365 * 86400 / spd), mem = Math.round(30 * 86400 / spd);
  const B = {s: {}, r: {}}, last = {s: [], r: []};
  for (let j = 0; j < n - 1; j += step) { const L = confLevels(T, ind, j, P); if (L.length < 3) continue; const px = c[j][4];
    for (const z of confClusters(L)) { const side = z.mid < px * 0.97 && z.mid > px * 0.6 ? 's' : z.mid > px * 1.03 && z.mid < px * 1.6 ? 'r' : null; if (!side) continue;
      if (last[side].some(o => j - o.j < mem && Math.abs(o.mid / z.mid - 1) < 0.04)) continue; last[side].push({j, mid: z.mid}); last[side] = last[side].filter(o => j - o.j < mem);
      const kb = Math.min(4, z.k), b = (B[side][kb] = B[side][kb] || {n: 0, re: 0, ok: 0, open: 0}); b.n++; let q = -1;
      for (let r = j + 1; r < Math.min(n, j + H); r++) if (side === 's' ? c[r][3] <= z.hi : c[r][2] >= z.lo) { q = r; break; }
      if (q < 0) { if (j + H >= n) b.open++; continue; } b.re++; let res = null;
      for (let r = q; r < Math.min(n, q + H); r++) { if (side === 's') { if (c[r][2] >= z.mid * 1.2) { res = true; break; } if (c[r][4] < z.lo * 0.95) { res = false; break; } }
        else { if (c[r][3] <= z.mid * 0.85) { res = true; break; } if (c[r][4] > z.hi * 1.05) { res = false; break; } } }
      if (res === true) b.ok++; else if (res == null) b.open++; } }
  return {B, P}; }
async function confReport(){ const m = D.coins.find(x => x.s === 'BTC'); if (!m) return 'kein Bitcoin'; if (!cache[m.f]) { const r = await fetch('data/' + m.f + '.json?v=' + encodeURIComponent(D.updated)); cache[m.f] = await r.json(); }
  const out = ['Methoden: Realized Price, −30 %, RP-Topzone, 200-Wochen-Ø, Mayer 0,8×/2,4×, Pi-Cycle Boden/Top, schrumpfendes Absturz-Ziel (voll) · Volumen-Profil, VWAP, Unterstützung/Widerstand (¾) · Elliott, Musterziele nach Rating (schwach). Zone = Werte innerhalb 6 %. Unterstützung (unter dem Kurs) „hält“, wenn der Kurs nach dem Erreichen 20 % steigt, bevor er 5 % darunter schließt; Widerstand „hält“, wenn er 15 % fällt, bevor er 5 % darüber schließt. Wöchentlich geprüft, gleiche Zone höchstens einmal je 30 Tage. Bitcoin in Euro oder zu Gold liefern umgerechnet dieselben Preise (keine unabhängige Methode); Dollar-Index, M2 und Liquidität geben keine Preisziele – noch nicht drin.'];
  for (const tf of ['1d', '1w']) { const T = cache[m.f].tf[tf]; if (!T || !T.c) continue; const ik = m.f + '_' + tf;
    if (!indCache[ik]) { try { const r = await fetch('data/ind/' + ik + '.json?v=' + encodeURIComponent(D.updated)); indCache[ik] = r.ok ? await r.json() : null; } catch (e) {} }
    const ind = indCache[ik]; if (!ind) continue; const {B, P} = confEval(T, ind, tf);
    out.push(`\n${TFL[tf]} – Methoden in der Zone | Fälle | erreicht (in 1 Jahr) | gehalten (von erreicht, ohne offene)`);
    for (const [side, nm] of [['s', 'Unterstützung'], ['r', 'Widerstand']]) for (const k of [1, 2, 3, 4]) { const b = B[side][k]; if (!b) continue; const dec = b.re - b.open;
      out.push(`${nm} ${k === 4 ? '4+' : k} | ${b.n} | ${Math.round(b.re / b.n * 100)} % | ${dec > 0 ? Math.round(b.ok / dec * 100) + ' %' : '–'}${b.open ? ` (${b.open} offen)` : ''}`); }
    const j = T.c.length - 1, L = confLevels(T, ind, j, P), all = new Set(L.map(x => x.m)).size, px = T.c[j][4];
    const z = confClusters(L).filter(x => x.k >= 2 && x.mid > px * 0.5 && x.mid < px * 2).sort((a, b) => b.k - a.k || b.w - a.w).slice(0, 5);
    out.push(`Aktuelle Zonen (${TFL[tf]}): ` + (z.length ? z.map(x => `${price(x.lo)}–${price(x.hi)}: ${x.k} von ${all} (${x.ms.join(', ')})`).join(' · ') : 'keine mit mindestens 2 Methoden')); }
  return out.join('\n'); }
// ---------------- v64: „Keep it simple“ – 200-Tage-Regel als Messlatte und eine Treppe aus Ja-Nein-Bedingungen
function smaN(c, N){ const out = new Array(c.length).fill(null); let s = 0; for (let j = 0; j < c.length; j++) { s += c[j][4]; if (j >= N) s -= c[j - N][4]; if (j >= N - 1) out[j] = s / N; } return out; }
// Rollen: 'buy' = darf trotz Kurs unter dem Durchschnitt kaufen (Teil-Score in der Kaufzone ≥ 70), 'veto' = verbietet das Halten (Teil-Score in der Verkaufszone ≤ 30)
const KISS = [['Realized Price', 'buy'], ['Halving-Phase', 'veto'], ['Fear & Greed', 'veto'], ['US-Zinsen 10J', 'veto'], ['Netto-Liquidität', 'veto']];
function kissRun(T, ind, tf, j0, base, rules){ const c = T.c, n = c.length, pre = T.pre || 0, N = Math.max(5, Math.round(200 * 86400 / (SEC[tf] || 86400))), ma = smaN(c, N), cpy = 31557600 / (SEC[tf] || 86400);
  const S = rules.map(([k, role]) => [ind && ind.s && ind.s[k], role]).filter(x => x[0]); const eq = new Array(n).fill(null); let cash = base, u = 0, trades = 0, inv = 0, tIn = 0;
  for (let j = j0; j < n; j++) { const px = c[j][4]; if (j > j0 && !u) cash *= 1 + rfAt(c[j][0]) / 100 / cpy;
    let want = ma[j] != null && px > ma[j];
    for (const [a, role] of S) { const v = a[j - pre]; if (v == null) continue; if (role === 'buy' && v >= 70) want = true; }
    for (const [a, role] of S) { const v = a[j - pre]; if (v == null) continue; if (role === 'veto' && v <= 30) want = false; }
    if (want && !u) { u = cash * 0.9985 / px; cash = 0; trades++; } else if (!want && u) { cash = u * px * 0.9985; u = 0; trades++; }
    eq[j] = cash + u * px; tIn++; if (u) inv++; }
  return {eq, trades, inv: tIn ? inv / tIn * 100 : 0}; }
const btcVs = (eq, c, a, b) => eq[a] && eq[b] ? ((eq[b] / c[b][4]) / (eq[a] / c[a][4]) - 1) * 100 : null;
const SLIM_IND = {};
const SLIM_T = {};
async function loadCoinInd(m, tf, slim){ if (slim) { const ik = m.f + '_' + tf;   // nur die Teil-Scores der Treppe behalten (Speicher schonen)
    // v66: fremde Coins nicht komplett im Speicher halten – nur den benötigten Zeitrahmen (sonst stürzt der Browser bei vielen Coins ab)
    let T = SLIM_T[ik] || (cache[m.f] && cache[m.f].tf && cache[m.f].tf[tf]);
    if (!T) { const r = await fetch('data/' + m.f + '.json?v=' + encodeURIComponent(D.updated)); if (!r.ok) return null; const J = await r.json(); T = J.tf && J.tf[tf];
      if (cur && cur.meta && cur.meta.f === m.f) cache[m.f] = J; else if (T) SLIM_T[ik] = {c: T.c, pre: T.pre}; T = SLIM_T[ik] || T; }
    if (!T || !T.c) return null;
    if (!SLIM_IND[ik]) { let J = indCache[ik]; if (!J) { try { const r = await fetch('data/ind/' + ik + '.json?v=' + encodeURIComponent(D.updated)); J = r.ok ? await r.json() : null; } catch (e) {} }
      const sub = {}; if (J && J.s) KISS.forEach(([k]) => { if (J.s[k]) sub[k] = J.s[k]; }); SLIM_IND[ik] = {s: sub}; }
    return {T, ind: SLIM_IND[ik]}; }
  if (!cache[m.f]) { const r = await fetch('data/' + m.f + '.json?v=' + encodeURIComponent(D.updated)); if (!r.ok) return null; cache[m.f] = await r.json(); }
  const T = cache[m.f].tf && cache[m.f].tf[tf]; if (!T || !T.c) return null; const ik = m.f + '_' + tf;
  if (!indCache[ik]) { try { const r = await fetch('data/ind/' + ik + '.json?v=' + encodeURIComponent(D.updated)); indCache[ik] = r.ok ? await r.json() : null; } catch (e) {} }
  return {T, ind: indCache[ik]}; }
// Treppe: Basis 200-Tage-Regel, dann je ein Indikator dazu. Bleibt nur, wenn er in ≥ 3 von 4 Zeitfenstern mehr BTC bringt (davon mindestens eins der
// letzten beiden) und – falls auch bei anderen Coins vorhanden – bei der Mehrheit der großen Coins nicht schlechter ist.
async function kissStair(tf){ const big = D.coins.filter(m => !m.idx).sort((a, b) => (a.r || 999) - (b.r || 999)).slice(0, 9), B = await loadCoinInd(big[0], tf); if (!B) return null;
  const c = B.T.c, n = c.length, j0 = Math.max(0, n - Math.round(9 * 31557600 / (SEC[tf] || 86400))), W = [0, 1, 2, 3, 4].map(q => j0 + Math.round((n - 1 - j0) * q / 4));
  const others = []; for (const m of big.slice(1)) { const X = await loadCoinInd(m, tf, true); if (X && X.ind) others.push([m.s, X]); }
  const score = rules => { const R = kissRun(B.T, B.ind, tf, j0, 10000, rules); return {R, win: [0, 1, 2, 3].map(q => btcVs(R.eq, c, W[q], W[q + 1])), tot: btcVs(R.eq, c, j0, n - 1)}; };
  const coinTot = rules => others.map(([s, X]) => { const cc = X.T.c, nn = cc.length, a = Math.max(0, nn - Math.round(9 * 31557600 / (SEC[tf] || 86400))); const R = kissRun(X.T, X.ind, tf, a, 10000, rules); return btcVs(R.eq, cc, a, nn - 1); });
  let rules = [], cur_ = score(rules), curC = coinTot(rules); const rows = [{nm: 'Basis: über dem 200-Tage-Ø investiert, sonst Bargeld', s: cur_, keep: true}];
  for (const r of KISS) { if (!(B.ind && B.ind.s && B.ind.s[r[0]])) { rows.push({nm: '+ ' + r[0] + ' (keine Daten)', keep: false}); continue; }
    const tr = rules.concat([r]), s = score(tr), better = s.win.map((v, q) => v != null && cur_.win[q] != null && v > cur_.win[q] + 0.5), nb = better.filter(Boolean).length, late = better[2] || better[3];
    const cc = coinTot(tr), has = others.filter(([, X]) => X.ind && X.ind.s && X.ind.s[r[0]]).length, cOk = has < 3 ? null : cc.filter((v, q) => v != null && curC[q] != null && v >= curC[q] - 0.5).length / cc.length >= 0.5;
    const keep = nb >= 3 && late && cOk !== false; rows.push({nm: `+ ${r[0]} (${r[1] === 'buy' ? 'kauft in seiner Kaufzone auch unter dem Ø' : 'verbietet das Halten in seiner Verkaufszone'})`, s, nb, cOk, keep});
    if (keep) { rules = tr; cur_ = s; curC = cc; } }
  return {rows, rules, W: W.map(j => c[j][0]), hold: btcVs(c.map(k => k[4]), c, j0, n - 1)}; }
var KISS_OK = {};
async function kissReport(){ const out = ['Die Treppe startet mit der einfachsten Regel und nimmt je Stufe genau einen Indikator als Ja-Nein-Bedingung dazu. Er bleibt nur, wenn er in mindestens 3 von 4 Zeitfenstern mehr Bitcoin bringt (eins davon aus den letzten beiden) und bei der Mehrheit der großen Coins nicht schadet (wo er dort vorhanden ist). Fenster = die letzten 9 Jahre in 4 gleichen Teilen. Werte = mehr/weniger BTC als Halten.'];
  for (const tf of ['1d', '1w']) { const K = await kissStair(tf); if (!K) continue; out.push(`\n${TFL[tf]} – Fenster ab ${K.W.slice(0, 4).map(t => fmtDate(t)).join(' · ')}\nStufe | gesamt | Fenster 1–4 | besser in | große Coins | bleibt`);
    const f = v => v == null ? '–' : (v >= 0 ? '+' : '') + Math.round(v) + ' %';
    K.rows.forEach(r => out.push(`${r.nm} | ${r.s ? f(r.s.tot) : '–'} | ${r.s ? r.s.win.map(f).join(' / ') : '–'} | ${r.nb == null ? '–' : r.nb + '/4'} | ${r.cOk == null ? '–' : r.cOk ? 'ok' : 'schlechter'} | ${r.keep ? 'ja' : 'nein'}`));
    KISS_OK[tf] = K.rules; out.push(`Ergebnis ${TFL[tf]}: 200-Tage-Regel${K.rules.length ? ' + ' + K.rules.map(r => r[0]).join(' + ') : ' allein'}.`); }
  return out.join('\n'); }

// ---------------- v64: Ausbruch + Retest per Schlusskurs, halber Ausstieg auf halbem Weg, Stop auf Einstieg, Rest kurz vor bzw. am Ziel
// Ausbruch = Musterausbruch nach oben (Kerze schließt über der Marke). Retest = eine der nächsten 10 Kerzen kommt an die Marke (Docht ≤ Marke + 0,3 ATR)
// und schließt wieder darüber → Einstieg zu diesem Schluss. Stop knapp unter der Marke (0,2 ATR): 'docht' löst schon per Docht aus, 'schluss' erst per Schlusskurs.
function rtSim(T, ind, tf, j0, base, o){ const c = T.c, n = c.length, atr = atrArr(T), cpy = 31557600 / (SEC[tf] || 86400), fee = 0.0015, eq = new Array(n).fill(null), tr = [];
  const evs = mrEvents(T, ind, tf).filter(x => x.e[2] === 1 && x.j > j0 && x.e[4] != null), P = o.conf ? confPrep(T, ind, tf) : null; let cash = base, pos = null, used = new Set();
  for (let j = j0; j < n; j++) { const [t, op, hi, lo, cl] = c[j]; if (j > j0 && !pos) cash *= 1 + rfAt(t) / 100 / cpy;
    if (pos) { if (pos.lev > 1) pos.fund += (pos.lev - 1) * pos.m * pos.q * 0.10 / cpy;
      const val = px => pos.m * pos.q * (1 + pos.lev * (px / pos.px - 1));
      const liq = pos.lev > 1 && lo <= pos.px * (1 - 0.9 / pos.lev); let close = null, why = '';
      if (liq) { close = 0; why = 'Liquidation'; }
      else if (o.stop === 'docht' || pos.be ? lo <= pos.stop : cl < pos.stop) { close = o.stop === 'docht' || pos.be ? Math.min(op, pos.stop) : cl; why = pos.be ? 'Stop auf Einstieg' : 'Stop'; }
      else { if (!pos.be && hi >= pos.half) { const g = val(pos.half) * 0.5, fe = pos.m * pos.q * 0.5 * pos.lev * fee; pos.bank += g - fe; pos.q *= 0.5; pos.be = true; pos.stop = pos.px; }
        if (hi >= pos.fin) { close = pos.fin; why = 'Ziel'; } else if (j >= pos.until) { close = cl; why = 'Zeit'; } }
      if (close != null) { const g = close === 0 ? 0 : Math.max(0, val(close) - pos.m * pos.q * pos.lev * fee); cash = pos.bank + g - pos.fund; tr.push({ret: cash / pos.m0 - 1, why, conf: pos.conf}); pos = null; } }
    if (!pos && j < n - 1) for (const x of evs) { if (used.has(x) || j <= x.j) continue; if (j > x.j + 10) { used.add(x); continue; } const lvl = x.e[3], a = atr[j] || 0; if (!a) continue;
      if (cl < lvl) { used.add(x); continue; }                       // Ausbruch gescheitert (Schluss unter der Marke)
      if (lo <= lvl + 0.3 * a && cl > lvl && x.e[4] > cl * 1.02) { const tg = x.e[4]; let conf = null;
        if (P) { const L = confLevels(T, ind, j, P).filter(z => z.m !== 'Musterziel'); conf = new Set(L.filter(z => Math.abs(z.v / tg - 1) <= 0.06).map(z => z.m)).size >= 2; }
        const fe = cash * o.lev * fee; pos = {m: cash - fe, m0: cash, q: 1, px: cl, lev: o.lev, fund: 0, bank: 0, be: false, stop: lvl - 0.2 * a, half: cl + 0.5 * (tg - cl), fin: cl + o.fin * (tg - cl), until: j + 3 * x.len, conf};
        cash = 0; used.add(x); break; } }
    eq[j] = pos ? pos.bank + Math.max(0, pos.m * pos.q * (1 + pos.lev * (cl / pos.px - 1))) - pos.fund : cash; }
  return {eq, tr}; }
async function rtReport(){ const m = D.coins.find(x => x.s === 'BTC'); if (!m) return 'kein Bitcoin'; const out = ['Ausbruch nach oben (Schluss über der Marke), Retest = Rückkehr an die Marke mit Schluss darüber → Einstieg. Halbe Position auf halbem Weg zum Musterziel verkaufen, Stop auf Einstieg; Rest bei 95 % bzw. 100 % des Weges. Stop 0,2 ATR unter der Marke – „Docht“ löst schon per Docht aus, „Schluss“ erst per Schlusskurs. Hauptvariante ohne Hebel (Robin: keine Hebel), Hebel nur zum Vergleich. „Ziel bestätigt“ = mindestens 2 andere Methoden zeigen auf ±6 % ums Musterziel (Konfluenz).'];
  const f = v => v == null ? '–' : (v >= 0 ? '+' : '') + v.toFixed(1).replace('.', ',') + ' %';
  for (const tf of ['1d', '1w']) { const X = await loadCoinInd(m, tf); if (!X || !X.ind) continue; const c = X.T.c, n = c.length, j0 = Math.max(0, n - Math.round(9 * 31557600 / SEC[tf]));
    out.push(`\n${TFL[tf]} (ab ${fmtDate(c[j0][0])}) – Stop | Rest bei | Hebel | Trades | Treffer % | Ø je Trade | Liquidationen | mehr/weniger BTC als Halten`);
    for (const stop of ['docht', 'schluss']) for (const fin of [0.95, 1]) for (const lev of [1, 3]) { const R = rtSim(X.T, X.ind, tf, j0, 10000, {stop, fin, lev, conf: lev === 1 && fin === 0.95});
      const w = R.tr.filter(t => t.ret > 0).length, av = R.tr.length ? R.tr.reduce((a, t) => a + t.ret, 0) / R.tr.length * 100 : null;
      out.push(`${stop === 'docht' ? 'Docht' : 'Schluss'} | ${Math.round(fin * 100)} % | ${lev}× | ${R.tr.length} | ${R.tr.length ? Math.round(w / R.tr.length * 100) : '–'} | ${f(av)} | ${R.tr.filter(t => t.why === 'Liquidation').length} | ${f(btcVs(R.eq, c, j0, n - 1))}`);
      if (lev === 1 && fin === 0.95) for (const cf of [true, false]) { const S = R.tr.filter(t => t.conf === cf); if (!S.length) continue; const ww = S.filter(t => t.ret > 0).length;
        out.push(`   davon Ziel ${cf ? 'bestätigt' : 'nicht bestätigt'}: ${S.length} Trades, Treffer ${Math.round(ww / S.length * 100)} %, Ø ${f(S.reduce((a, t) => a + t.ret, 0) / S.length * 100)}`); } } }
  return out.join('\n'); }

// ---------------- v64: Hebel-Wette am Zyklustief – ab −60 % bzw. −68 % vom Allzeithoch mit festem Einsatz je Versuch (1 % des Kontos),
// nach jeder Liquidation sofort neu, höchstens 10 Versuche je Zyklus. Vergleich: dieselben 10 % des Kontos einfach als Bitcoin kaufen und zum gleichen Zeitpunkt verkaufen.
function betRun(c, start, L, exitMode){ const out = []; let ath = 0, active = null, lock = false;
  for (let j = 0; j < c.length; j++) { const [t, op, hi, lo, cl] = c[j];
    if (hi > ath && !active) { ath = hi; lock = false; }
    if (active) { const A = active, p = A.pos;
      if (p) { if (lo <= p.px * (1 - 0.95 / L)) { A.liq++; A.pnl -= 1; A.pos = null; }
        else { if (exitMode === 'halb' && !p.half && hi >= p.px * 1.25) { A.pnl += 0.5 * L * 0.25; p.half = true; p.q = 0.5; }
          const tgt = exitMode === 'alles' ? 1.5 : 2.0; if (p.half && lo <= p.px) { A.pnl += 0; A.done = j; }
          else if (hi >= p.px * tgt) { A.pnl += p.q * L * (tgt - 1); A.done = j; } } }
      if (!A.done && !A.pos) { if (A.tries < 10) { A.tries++; A.pos = {px: cl, q: 1, half: false}; } else A.done = j; }
      if (A.done) { A.endPx = c[A.done][4]; A.spot = 10 * (A.endPx / A.px0 - 1); out.push(A); active = null; lock = true; }
      continue; }
    if (!lock && ath > 0 && 1 - cl / ath >= start) active = {t0: t, px0: cl, ath, tries: 1, liq: 0, pnl: 0, pos: {px: cl, q: 1, half: false}, done: null}; }
  if (active) { active.open = true; active.endPx = c[c.length - 1][4]; active.spot = 10 * (active.endPx / active.px0 - 1); out.push(active); }
  return out; }
async function betReport(){ const m = D.coins.find(x => x.s === 'BTC'); if (!m) return 'kein Bitcoin'; const X = await loadCoinInd(m, '1d'); if (!X) return 'kein Tageschart'; const c = X.T.c;
  const out = ['Einsatz je Versuch = 1 % des Kontos (Ergebnis in Einsätzen: +5 = fünf Einsätze Gewinn). Liquidation bei −95 % / Hebel. „alles“ = komplett raus bei +50 %; „halb“ = die Hälfte bei +25 %, Stop auf Einstieg, Rest bei +100 %. Vergleich „Spot“ = 10 Einsätze ohne Hebel zum ersten Einstieg gekauft und am selben Tag verkauft. ⚠ Futures: steuerlich und beim Zugang heikel (Robin) – nur als Rechenbeispiel.'];
  for (const st of [0.6, 0.68]) for (const L of [5, 10]) for (const ex of ['alles', 'halb']) { const R = betRun(c, st, L, ex);
    out.push(`\nab −${Math.round(st * 100)} %, ${L}× Hebel, Ausstieg ${ex}: ` + (R.length ? R.map(A => `${fmtDate(A.t0)} (${price(A.px0)}): ${A.tries} Versuche, ${A.liq} Liquidationen, Wette ${A.pnl >= 0 ? '+' : ''}${A.pnl.toFixed(1).replace('.', ',')} Einsätze vs. Spot ${A.spot >= 0 ? '+' : ''}${A.spot.toFixed(1).replace('.', ',')}${A.open ? ' (läuft noch)' : ''}`).join(' · ') : 'nie ausgelöst')); }
  return out.join('\n'); }
// ---------------- v65: Steuer-Vergleich nach Steuern – sofort verkaufen vs. Gewinne erst nach 1 Jahr (steuerfrei nach § 23 EStG)
// 200-Tage-Regel mit eigener Steuerrechnung: Gewinne aus Verkäufen innerhalb eines Jahres werden je Kalenderjahr verrechnet; liegt die Summe
// unter der Freigrenze, ist sie steuerfrei, sonst voll mit dem persönlichen Satz versteuert (Steuer am Jahresende aus dem Konto).
function smaTax(T, j0, base, txH, rate, free){ const c = T.c, n = c.length, N = Math.max(5, Math.round(200 * 86400 / (SEC['1d']))), ma = smaN(c, N), cpy = 365.25;
  let cash = base, u = 0, cost = 0, tBuy = 0, yr = null, yGain = 0, taxes = 0, trades = 0;
  const yearEnd = () => { if (yGain > free) { const tx = yGain * rate; taxes += tx; cash -= tx; } yGain = 0; };
  for (let j = j0; j < n; j++) { const [t, , , , px] = c[j], y = new Date(t * 1000).getUTCFullYear(); if (yr == null) yr = y; if (y !== yr) { yearEnd(); yr = y; }
    if (j > j0 && !u) cash *= 1 + rfAt(t) / 100 / cpy;
    const want = ma[j] != null && px > ma[j];
    if (want && !u) { u = cash * 0.9985 / px; cost = cash; cash = 0; tBuy = t; trades++; }
    else if (!want && u) { const pr = u * px * 0.9985, g = pr - cost, held = t - tBuy >= 365 * 86400;
      if (!txH || g <= 0 || held) { if (!held) yGain += g; cash = pr; u = 0; trades++; } } }
  yearEnd(); const val = cash + u * c[n - 1][4];
  // offene Position: Steuer, falls heute verkauft würde (innerhalb eines Jahres)
  const open = u && c[n - 1][0] - tBuy < 365 * 86400 ? Math.max(0, u * c[n - 1][4] - cost) * rate : 0;
  return {val, taxes, open, trades}; }
async function taxReport(){ const m = D.coins.find(x => x.s === 'BTC'); if (!m) return 'kein Bitcoin'; const X = await loadCoinInd(m, '1d'); if (!X) return 'kein Tageschart';
  const T = X.T, c = T.c, n = c.length, j0 = Math.max(0, n - Math.round(9 * 365.25)), rate = (+SIM.taxP || 35) / 100, free = +SIM.freeP || 1000, base = 10000, hold = base * c[n - 1][4] / c[j0][4];
  const f = v => Math.round(v).toLocaleString('de-DE'), out = [`Zeitraum ${fmtDate(c[j0][0])} – heute, Start 10.000, persönlicher Steuersatz ${Math.round(rate * 100)} %, Freigrenze ${f(free)} je Jahr (Einstellungen der Simulation). Halten über 1 Jahr ist steuerfrei: ${f(hold)}.`,
    'Strategie | Variante | Endwert nach Steuern | bezahlte Steuern | Steuer, falls heute verkauft | mehr/weniger als Halten'];
  for (const txH of [0, 1]) { const R = smaTax(T, j0, base, txH, rate, free), net = R.val - R.open;
    out.push(`200-Tage-Regel | ${txH ? 'Gewinne erst nach 1 Jahr' : 'sofort verkaufen'} | ${f(net)} | ${f(R.taxes)} | ${f(R.open)} | ${(net / hold - 1 >= 0 ? '+' : '') + Math.round((net / hold - 1) * 100)} %`); }
  const keepM = MCTX, Z50 = new Array(n).fill(50);
  for (const [st, nm, sp] of [['trendx', 'Trendfolge Plus mit Zyklus', {trN: 100, wF: 1, stg: 3, vtT: 0, cyA: 1, rpB: 1}], ['trendxn', 'Trendfolge Plus ohne Zyklus', {trN: 100, wF: 1, stg: 3, vtT: 0, rpB: 1}]]) for (const txH of [0, 1]) {
    try { MCTX = {ind: X.ind, pre: T.pre || 0, lv: (j, v) => v}; const R = runCfg(c, Z50, j0, n - 1, st, {tr: {}, sp: Object.assign({}, sp, {txH, prod: 'spot', rule: 'now', budget: base, start: new Date(c[j0][0] * 1000).toISOString().slice(0, 10)})}, 1);
      const net = R.after; out.push(`${nm} | ${txH ? 'Gewinne erst nach 1 Jahr' : 'sofort verkaufen'} | ${f(net)} | ${f(R.taxes || 0)} | ${f(R.taxOpen || 0)} | ${(net / hold - 1 >= 0 ? '+' : '') + Math.round((net / hold - 1) * 100)} %`); }
    catch (e) { out.push(`${nm} | Fehler ${e}`); } finally { MCTX = keepM; } }
  out.push('Hinweis: Rechnung nach § 23 EStG (private Veräußerungsgeschäfte, Haltefrist 1 Jahr). Keine Steuerberatung – vor echten Entscheidungen mit einem Steuerberater klären.');
  return out.join('\n'); }
// ---------------- v66: Regel-Baukasten (nur Spot) mit Steuer (FIFO-Lose, § 23 EStG) und Risikomanagement
// Grundsignal: Kurs über dem 200-Tage-Ø = investiert. Bremsen: band (Abstand), conf (Tage Bestätigung), staged (in Dritteln).
// rp: unter dem Ø trotzdem Drittel kaufen – unter Realized Price, unter 200-Wochen-Ø, unter Realized −30 %.
// Risiko: vol (Anteil nach Schwankung, Ziel 60 % p. a.), trail (Nachlauf-Stop 25 % vom Hoch seit Einstieg), ddb (Depot −30 % vom Höchststand → halbieren).
function ruleSim(T, ind, tf, j0, base, o){ const c = T.c, n = c.length, pre = T.pre || 0, spd = SEC[tf] || 86400, cpy = 31557600 / spd, N = Math.max(5, Math.round(200 * 86400 / spd)), ma = smaN(c, N);
  const ov = (ind && ind.ov) || {}, g = (grp, lab, j) => { if (o.rpArr && grp === 'Realized Price') { const v = o.rpArr[j]; return lab === 'Realized Price' && v > 0 ? v : null; } const a = ov[grp] && ov[grp][lab], v = a ? a[j - pre] : null; return v > 0 ? v : null; };
  const confN = Math.max(1, Math.round((o.conf || 1) * 86400 / spd)), rate = o.rate ?? 0.35, free = o.free ?? 1000, fee = 0.0015;
  let cash = base, lots = [], st = 0, run = 0, stage = 0, lock = false, peakPx = 0, eqPk = base, ddHalf = false, taxes = 0, yGain = 0, yr = null, trades = 0, mdd = 0, lastE = 0, topCut = false, carry = 0, bust = false; const eq = new Array(n).fill(null), rets = [];
  const units = () => lots.reduce((a, l) => a + l.u, 0), yearEnd = () => { if (o.reform) { const g2 = yGain + carry; if (g2 < 0) carry = g2; else { carry = 0; const tx = Math.max(0, g2 - free) * rate; taxes += tx; cash -= tx; } }
    else { const g2 = yGain + (o.carry ? carry : 0); if (o.carry && g2 < 0) carry = g2; else { if (o.carry) carry = 0; if (g2 > free) { const tx = g2 * rate; taxes += tx; cash -= tx; } } } yGain = 0; };
  for (let j = j0; j < n; j++) { const [t, , , , px] = c[j], y = new Date(t * 1000).getUTCFullYear(); if (yr == null) yr = y; if (y !== yr) { yearEnd(); yr = y; }
    if (bust) { eq[j] = 0; continue; }
    if (j > j0) { if (cash > 0) cash *= 1 + rfAt(t) / 100 / cpy; else if (cash < 0) cash *= 1 + (rfAt(t) / 100 + 0.04) / cpy; rets.push(Math.log(px / c[j - 1][4])); }
    if (cash < 0 && cash + units() * c[j][3] <= 0) { bust = true; lots = []; cash = 0; eq[j] = 0; continue; }   // Hebel: Liquidation
    const m = ma[j]; if (m == null) { eq[j] = cash + units() * px; continue; }
    const up = px > m * (1 + (o.band || 0)), dn = px < m * (1 - (o.band || 0)); run = up ? Math.max(1, run + 1) : dn ? Math.min(-1, run - 1) : 0;
    if (run >= confN && st === 0) { st = 1; stage = 0; lock = false; peakPx = px; } else if (run <= -confN && st === 1) { st = 0; stage = 0; }
    let e = st; if (o.staged) { stage = Math.min(3, stage + 1 / (5 * 86400 / spd)); e = st ? Math.min(1, Math.ceil(stage) / 3) : 0; }
    if (st) { peakPx = Math.max(peakPx, px); if (o.trail && px < peakPx * 0.75) lock = true; if (lock) e = 0; }
    if (o.rp) { const rp = g('Realized Price', 'Realized Price', j), w2 = g('BTC 200-Wochen-Ø', '200-Wochen-Ø', j); let fl = 0; if (rp && px < rp) fl += 1 / 3; if (w2 && px < w2) fl += 1 / 3; if (rp && px < 0.7 * rp) fl += 1 / 3; e = Math.max(e, fl); }
    if (o.vol && rets.length > 30) { const r = rets.slice(-30), mu = r.reduce((a, b) => a + b, 0) / r.length, sd = Math.sqrt(r.reduce((a, b) => a + (b - mu) ** 2, 0) / r.length) * Math.sqrt(cpy); if (sd > 0) e *= Math.min(1, 0.6 / sd); }
    // v67: Neigung – nie ganz raus (mind. o.tilt), unter Realized Price voll; Hebel nur über dem 200-Tage-Ø; obere RP-Zone = ein Drittel raus bis unter den Ø
    if (o.tilt) { e = Math.max(o.tilt, e); const rp = g('Realized Price', 'Realized Price', j); if (rp && px < rp) e = 1; }
    if (o.lev && st && !lock) e = Math.max(e, o.lev);
    if (o.top) { const bu = g('Realized Price', 'RP-Topzone Band unten', j); if (bu && px >= bu) topCut = true; if (!st) topCut = false; if (topCut) e = Math.min(e, o.tilt ? Math.max(o.tilt, 2 / 3) : 2 / 3); }
    // v68: Makro/Stimmung als zusätzlicher Kaufgrund (Teil-Score in seiner Kaufzone ≥ 70) – ein Drittel, bei der Neigung voll
    if (o.buyK) for (const k of o.buyK) { const a = ind && ind.s && ind.s[k], v = a ? a[j - pre] : null; if (v != null && v >= 70) e = Math.max(e, o.tilt ? 1 : 1 / 3); }
    if (o.hold1 && t - c[j0][0] < 365 * 86400) e = 1;   // v68: erstes Jahr nur halten
    const val = cash + units() * px; eqPk = Math.max(eqPk, val); if (o.ddb) { if (val < eqPk * 0.7) ddHalf = true; else if (val > eqPk * 0.9) ddHalf = false; if (ddHalf) e *= 0.5; }
    const cur = val > 0 ? units() * px / val : 0;
    if (Math.abs(e - cur) > 0.1 || (e === 0 && cur > 0) || (e >= 0.99 && cur < 0.9)) {
      if (e > cur) { const spend = o.lev ? (e - cur) * val : Math.min(cash, (e - cur) * val); if (spend > 1) { lots.push({u: spend * (1 - fee) / px, cost: spend, t}); cash -= spend; trades++; } }
      else { let need = (cur - e) * val / px; for (const l of lots) { if (need <= 0) break; const held = t - l.t >= 365 * 86400, gain = l.u * px * (1 - fee) - l.cost;
          if (o.txH && !o.reform && !held && gain > 0 && cash >= 0) continue; const q = Math.min(l.u, need), part = q / l.u, pr = q * px * (1 - fee), cs = l.cost * part; if (!held || o.reform) yGain += pr - cs; cash += pr; l.u -= q; l.cost -= cs; need -= q; trades++; }
        lots = lots.filter(l => l.u > 1e-12); } }
    // v68: gezielte Verlustverkäufe – am letzten Tag des Jahres Lose im Minus (unter 1 Jahr) verkaufen und sofort zurückkaufen
    if (o.tlh && j + 1 < n && new Date(c[j + 1][0] * 1000).getUTCFullYear() !== y && (yGain > 0 || o.carry)) for (const l of lots) { const held = t - l.t >= 365 * 86400, v = l.u * px * (1 - fee);
      if ((!held || o.reform) && v < l.cost) { yGain += v - l.cost; l.u *= (1 - fee) ** 2; l.cost = v; l.t = t; trades += 2; } }
    const v2 = cash + units() * px; eq[j] = v2; mdd = Math.min(mdd, v2 / eqPk - 1); lastE = e; }
  yearEnd(); const pxN = c[n - 1][4], tN = c[n - 1][0], open = Math.max(0, lots.filter(l => o.reform || tN - l.t < 365 * 86400).reduce((a, l) => a + l.u * pxN - l.cost, 0)) * rate;
  return {eq, val: cash + units() * pxN, net: cash + units() * pxN - open, taxes, open, trades, mdd: mdd * 100, bust}; }
const RULE_VARS = [['Basis 200-Tage-Ø', {}], ['+ Abstand 3 %', {band: 0.03}], ['+ 3 Tage Bestätigung', {conf: 3}], ['+ stufenweise (Drittel)', {staged: 1}], ['+ Realized-Price-Käufe darunter', {rp: 1}],
  ['+ RP-Käufe + 3 Tage', {rp: 1, conf: 3}], ['+ RP-Käufe + Schwankungs-Anteil', {rp: 1, vol: 1}], ['+ RP-Käufe + Nachlauf-Stop 25 %', {rp: 1, trail: 1}], ['+ RP-Käufe + Notbremse (−30 % → halbieren)', {rp: 1, ddb: 1}]];
async function ruleReport(){ const m = D.coins.find(x => x.s === 'BTC'); if (!m) return 'kein Bitcoin'; const rate = (+SIM.taxP || 35) / 100, free = +SIM.freeP || 1000;
  const out = [`Nur Spot, Start 10.000, Steuer ${Math.round(rate * 100)} % (Freigrenze ${free}), Endwert nach Steuern inkl. Steuer auf noch offene Gewinne unter 1 Jahr. Vergleich: Halten (nach 1 Jahr steuerfrei). Letzte 9 Jahre.`];
  const pc = v => (v >= 0 ? '+' : '') + Math.round(v) + ' %';
  for (const tf of ['1d', '1w']) { const X = await loadCoinInd(m, tf); if (!X) continue; const c = X.T.c, n = c.length, j0 = Math.max(0, n - Math.round(9 * 31557600 / SEC[tf])), hold = 10000 * c[n - 1][4] / c[j0][4];
    let hpk = 0, hdd = 0; for (let j = j0; j < n; j++) { hpk = Math.max(hpk, c[j][4]); hdd = Math.min(hdd, c[j][4] / hpk - 1); }
    out.push(`\n${TFL[tf]} – Halten: ${Math.round(hold).toLocaleString('de-DE')}, max. Rückgang ${Math.round(hdd * 100)} %\nVariante | sofort verkaufen: gegen Halten / max. Rückgang / Trades | Gewinne erst nach 1 Jahr: gegen Halten / max. Rückgang / Steuern`);
    for (const [nm, o] of RULE_VARS) { const a = ruleSim(X.T, X.ind, tf, j0, 10000, Object.assign({rate, free}, o)), b = ruleSim(X.T, X.ind, tf, j0, 10000, Object.assign({rate, free, txH: 1}, o));
      out.push(`${nm} | ${pc((a.net / hold - 1) * 100)} / ${Math.round(a.mdd)} % / ${a.trades} | ${pc((b.net / hold - 1) * 100)} / ${Math.round(b.mdd)} % / ${Math.round(b.taxes + b.open).toLocaleString('de-DE')}`); } }
  // große Coins (ohne Realized Price – den gibt es nur für Bitcoin)
  try { const big = D.coins.filter(x => !x.idx).sort((a, b) => (a.r || 999) - (b.r || 999)).slice(0, 9), row = [];
    for (const [nm, o] of [['Basis', {}], ['3 Tage Bestätigung', {conf: 3}], ['Basis, Gewinne nach 1 Jahr', {txH: 1}], ['3 Tage + nach 1 Jahr', {conf: 3, txH: 1}]]) { let w = 0, k = 0; const det = [];
      for (const cm of big) { const X = await loadCoinInd(cm, '1d', true); if (!X) continue; const cc = X.T.c, nn = cc.length, a = Math.max(0, nn - Math.round(9 * 365.25)); if (nn - a < 300) continue;
        const R = ruleSim(X.T, null, '1d', a, 10000, Object.assign({rate, free}, o)), h = 10000 * cc[nn - 1][4] / cc[a][4]; k++; if (R.net > h) w++; det.push(`${cm.s} ${pc((R.net / h - 1) * 100)}`); }
      row.push(`${nm}: schlägt Halten bei ${w}/${k} (${det.join(', ')})`); }
    out.push('\nGroße Coins (Tageschart, nach Steuern, ohne Realized Price): ' + row.join(' · ')); } catch (e) { out.push('Große Coins: ' + e); }
  return out.join('\n'); }
// ---------------- v67: Harte Prüfung – Stetigkeit (Quartale, Jahre, rollierende 1-Jahres-Fenster), späte Jahre, Wochenchart, große Coins, Reform-Szenario
function steady(eq, c, j0, spd){ const n = c.length, pc = v => (v >= 0 ? '+' : '') + Math.round(v * 100) + ' %';
  const per = key => { let w = 0, k = 0, a = j0; for (let j = j0 + 1; j < n; j++) if (key(c[j][0]) !== key(c[j - 1][0])) { const b = j - 1; if (b > a && eq[a] > 0 && eq[b] != null) { k++; if (eq[b] / eq[a] > c[b][4] / c[a][4] + 1e-9) w++; } a = b; } return k ? `${Math.round(w / k * 100)} % (${w}/${k})` : '–'; };
  const q = t => { const d = new Date(t * 1000); return d.getUTCFullYear() * 4 + (d.getUTCMonth() / 3 | 0); }, y = t => new Date(t * 1000).getUTCFullYear();
  const L = Math.round(365 * 86400 / spd), stp = Math.max(1, Math.round(30 * 86400 / spd)), d = [];
  for (let j = j0; j + L < n; j += stp) if (eq[j] > 0 && eq[j + L] != null) d.push(eq[j + L] / eq[j] / (c[j + L][4] / c[j][4]) - 1);
  d.sort((a, b) => a - b);
  return {q: per(q), y: per(y), roll: d.length ? `${Math.round(d.filter(x => x > 0.001).length / d.length * 100)} % · Median ${pc(d[d.length >> 1])} · schlechtestes ${pc(d[0])}` : '–'}; }
const HARD_C = [
  {k: 'A', nm: 'Favorit 1: 200-Tage + RP-Käufe + Nachlauf-Stop 25 % + Warteregel', rs: {rp: 1, trail: 1, txH: 1}},
  {k: 'B', nm: 'Favorit 2: Trendfolge Plus ohne Zyklus + Warteregel + RP + Schwankung 60', tf: {trN: 100, wF: 1, stg: 3, vtT: 60, rpB: 1, txH: 1}, tfW: {trN: 30, wF: 0}},
  {k: 'C', nm: 'Neigung 60–100 % (200-Tage + RP, Warteregel)', rs: {tilt: 0.6, rp: 1, txH: 1}},
  {k: 'D', nm: 'Neigung mit bis 1,5× Hebel über dem 200-Tage-Ø (nur Vergleich)', rs: {tilt: 0.6, rp: 1, txH: 1, lev: 1.5}},
  {k: 'R', nm: 'Messlatte: 200-Tage-Regel allein + Warteregel', rs: {txH: 1}}];
async function hardReport(msg){ const m = D.coins.find(x => x.s === 'BTC'); if (!m) return 'kein Bitcoin';
  const rate = (+SIM.taxP || 35) / 100, rateR = (+SIM.taxC || 26.375) / 100, free = +SIM.freeP || 1000, keepM = MCTX, pc = v => v == null || !isFinite(v) ? '–' : (v >= 0 ? '+' : '') + Math.round(v) + ' %';
  const holdOf = (TT, a, ref) => { const c = TT.c, h = 10000 * c[c.length - 1][4] / c[a][4]; return ref ? h - Math.max(0, h - 10000 - free) * rateR : h; };
  const tfRun = (TT, ind, a, tf, sp, ref) => { MCTX = {ind, pre: TT.pre || 0, lv: (j, v) => v}; try { const R = runCfg(TT.c, new Array(TT.c.length).fill(50), a, TT.c.length - 1, 'trendxn', {tr: {}, sp: Object.assign({prod: 'spot', rule: ref ? 'reform' : 'now', budget: 10000, start: new Date(TT.c[a][0] * 1000).toISOString().slice(0, 10)}, sp, ref ? {txH: 0} : {})}, 1);
      return {eq: R.eq, net: R.after, mdd: -Math.abs(R.mdd || 0), trades: R.nTr}; } finally { MCTX = keepM; } };
  const runC = (C, TT, ind, tf, a, ref, extra) => C.rs ? (R => ({eq: R.eq, net: R.net, mdd: R.mdd, trades: R.trades, bust: R.bust}))(ruleSim(TT, ind, tf, a, 10000, Object.assign({rate: ref ? rateR : rate, free}, C.rs, ref ? {reform: 1} : {}, extra || {})))
    : tfRun(TT, ind, a, tf, Object.assign({}, C.tf, tf === '1w' ? C.tfW : {}, extra || {}), ref);
  const X = await loadCoinInd(m, '1d'); if (!X) return 'kein Tageschart'; const T = X.T, c = T.c, n = c.length, spd = SEC['1d'], j0 = Math.max(0, n - Math.round(9 * 365.25)), j4 = Math.max(0, n - Math.round(4 * 365.25));
  let hpk = 0, hdd = 0; for (let j = j0; j < n; j++) { hpk = Math.max(hpk, c[j][4]); hdd = Math.min(hdd, c[j][4] / hpk - 1); }
  const out = [`Bitcoin Tageschart ${fmtDate(c[j0][0])} – heute, Start 10.000, alles nach Steuern (persönlich ${Math.round(rate * 100)} %, Reform-Szenario ${String(Math.round(rateR * 1000) / 10).replace('.', ',')} % Abgeltungsteuer ohne Haltefrist, dort ohne Warteregel; Halten wird jeweils genauso besteuert). Halten: max. Rückgang ${Math.round(hdd * 100)} %.`,
    'Stetigkeit = Anteil der Quartale bzw. Kalenderjahre, in denen die Strategie mehr gebracht hat als Halten. 1-Jahres-Fenster = jeden Monat ein neues Jahr gestartet: wie oft vorn, typischer Vorsprung, schlechtestes Jahr. Späte Jahre = frisch gestartet vor 4 Jahren (die frühen Zyklen zählen dort nicht).',
    'Strategie | gegen Halten | Reform-Szenario | max. Rückgang | Trades je Jahr | Quartale vorn | Jahre vorn | 1-Jahres-Fenster vorn · Median · schlechtestes | nur letzte 4 Jahre | Wochenchart'];
  const XW = await loadCoinInd(m, '1w'); const jw = XW ? Math.max(0, XW.T.c.length - Math.round(9 * 52.18)) : -1;
  for (const C of HARD_C) { msg && msg('Harte Prüfung: ' + C.k + ' …'); await new Promise(r => setTimeout(r, 0));
    try { const R = runC(C, T, X.ind, '1d', j0, false), Rr = runC(C, T, X.ind, '1d', j0, true), R4 = runC(C, T, X.ind, '1d', j4, false), S = steady(R.eq, c, j0, spd);
      let wk = '–'; if (XW && jw >= 0) { const Rw = runC(C, XW.T, XW.ind, '1w', jw, false); wk = pc((Rw.net / holdOf(XW.T, jw, false) - 1) * 100); }
      out.push(`${C.nm} | ${pc((R.net / holdOf(T, j0, false) - 1) * 100)}${R.bust ? ' (liquidiert)' : ''} | ${pc((Rr.net / holdOf(T, j0, true) - 1) * 100)} | ${Math.round(R.mdd)} % | ${String(Math.round(R.trades / ((n - j0) / 365.25) * 10) / 10).replace('.', ',')} | ${S.q} | ${S.y} | ${S.roll} | ${pc((R4.net / holdOf(T, j4, false) - 1) * 100)} | ${wk}`); }
    catch (e) { out.push(`${C.nm} | Fehler ${e}`); } }
  // große Coins (Realized Price gibt es nur für Bitcoin – dort fallen die RP-Bausteine weg)
  try { const big = D.coins.filter(x => !x.idx).sort((a, b) => (a.r || 999) - (b.r || 999)).slice(0, 9), Ys = [];
    for (const cm of big) { msg && msg('Harte Prüfung: lade ' + cm.s + ' …'); const Y = cm.s === 'BTC' ? X : await loadCoinInd(cm, '1d', true); if (!Y) continue; const nn = Y.T.c.length, a = Math.max(0, nn - Math.round(9 * 365.25)); if (nn - a < 300) continue; Ys.push({s: cm.s, Y, a}); }
    out.push('\nGroße Coins (Tageschart, bis 9 Jahre, nach Steuern; ohne Realized Price außer bei Bitcoin):');
    for (const C of HARD_C) { let w = 0, k = 0; const det = [];
      for (const {s, Y, a} of Ys) { try { const R = runC(C, Y.T, Y.ind, '1d', a, false), h = holdOf(Y.T, a, false); k++; if (R.net > h) w++; det.push(`${s} ${pc((R.net / h - 1) * 100)}${R.bust ? ' liq.' : ''}`); } catch (e) { det.push(s + ' Fehler'); } }
      out.push(`${C.nm}: schlägt Halten bei ${w}/${k} (${det.join(', ')})`); } } catch (e) { out.push('Große Coins: ' + e); }
  // obere Realized-Price-Zone als Teilverkauf (ein Drittel) – bleibt nur, wenn sie in mindestens 3 von 4 Zeitfenstern mehr Bitcoin bringt
  try { const W = 4, len = Math.floor((n - 1 - j0) / W); out.push(`\nObere Realized-Price-Zone (ein Drittel verkaufen, sobald der Kurs das untere Band der Topzone erreicht; zurück erst nach einem Fall unter den Durchschnitt). Prüfung in ${W} gleichen Zeitfenstern, je frisch gestartet; Wert = mehr/weniger BTC als ohne Zone. Bleibt nur bei mindestens 3 von 4 Fenstern mit Vorteil.`);
    for (const C of HARD_C.filter(x => 'ABC'.includes(x.k))) { const cells = []; let help = 0, hurt = 0;
      for (let q = 0; q < W; q++) { const a = j0 + q * len, b = q === W - 1 ? n - 1 : a + len, R0 = runC(C, T, X.ind, '1d', a, false), R1 = runC(C, T, X.ind, '1d', a, false, C.rs ? {top: 1} : {topB: 1});
        const d = R0.eq[b] > 0 ? (R1.eq[b] / R0.eq[b] - 1) * 100 : 0; if (d > 0.5) help++; else if (d < -0.5) hurt++; cells.push(`${fmtDate(c[a][0]).slice(-4)}–${fmtDate(c[b][0]).slice(-4)} ${Math.abs(d) <= 0.5 ? '±0 (nicht ausgelöst)' : pc(d)}`); }
      const F0 = runC(C, T, X.ind, '1d', j0, false), F1 = runC(C, T, X.ind, '1d', j0, false, C.rs ? {top: 1} : {topB: 1});
      out.push(`${C.nm}: ${cells.join(' · ')} → hilft ${help}/4, schadet ${hurt}/4 · ganze 9 Jahre ${pc((F1.net / F0.net - 1) * 100)} · ${help >= 3 ? '✓ bleibt' : '✗ fällt durch'}`); } } catch (e) { out.push('Obere Zone: ' + e); }
  out.push('Hinweis: Reform-Szenario = Entwurf, Haltefrist für Käufe ab 2027 abzuschaffen (noch nicht beschlossen; Bestandsschutz für ältere Käufe ist hier nicht abgebildet). Keine Steuerberatung.');
  return out.join('\n'); }
// ---------------- v68: Zusatz-Tests (nur Bericht – Papierdepot bleibt eingefroren)
let RPX = null;
async function rpxLoad(){ if (RPX) return RPX; try { const r = await fetch('data/rpx.json?v=' + encodeURIComponent(D.updated)); RPX = r.ok ? await r.json() : {rp: {}, info: {}}; } catch (e) { RPX = {rp: {}, info: {}}; } return RPX; }
// Realized Price je Kerze für einen anderen Coin: Coin Metrics (wöchentliche Punkte, jeweils letzter bekannter Wert) – sonst Ersatz: 2-Jahres-Durchschnitt des Kurses
function rpFor(sym, TT){ const c = TT.c, n = c.length, P = RPX && RPX.rp && RPX.rp[sym];
  if (P && P.length > 50) { const a = new Array(n).fill(null); let q = 0, last = null; for (let j = 0; j < n; j++) { while (q < P.length && P[q][0] <= c[j][0]) { last = P[q][1]; q++; } if (last != null && c[j][0] - P[Math.max(0, q - 1)][0] < 21 * 86400) a[j] = last; } return {a, src: 'Coin Metrics'}; }
  return {a: smaN(c, 730), src: '2-Jahres-Ø'}; }
async function extraTests(msg){ const m = D.coins.find(x => x.s === 'BTC'); if (!m) return 'kein Bitcoin';
  const rate = (+SIM.taxP || 35) / 100, free = +SIM.freeP || 1000, pc = v => v == null || !isFinite(v) ? '–' : (v >= 0 ? '+' : '') + Math.round(v) + ' %', f0 = v => Math.round(v).toLocaleString('de-DE');
  const X = await loadCoinInd(m, '1d'); if (!X) return 'kein Tageschart'; const T = X.T, c = T.c, n = c.length, j0 = Math.max(0, n - Math.round(9 * 365.25)), hold = a => 10000 * c[n - 1][4] / c[a][4];
  const CS = [['Favorit 1', {rp: 1, trail: 1, txH: 1}], ['Neigung', {tilt: 0.6, rp: 1, txH: 1}]], sim = (a, o, TT, ind) => ruleSim(TT || T, ind === undefined ? X.ind : ind, '1d', a, 10000, Object.assign({rate, free}, o));
  const out = ['Nur Favorit 1 und Neigung (eigene Rechnung mit Steuer-Losen). Trendfolge Plus läuft im Simulationskern, dort sind diese Bausteine noch nicht eingebaut. Alles nach Steuern.'];
  // a) Start mit einem Jahr Halten
  msg && msg('Zusatz-Tests: 1 Jahr halten …'); out.push('\na) Erst 1 Jahr nur halten, dann Strategie mit Warteregel – gegen sofortigen Start. Je ein Start alle 3 Monate (bis vor 2 Jahren), jeweils bis heute gerechnet.');
  out.push('Strategie | Starts | 1 Jahr halten besser | Median Unterschied | schlechtester | bester | schlägt Halten: sofort / mit Haltejahr');
  for (const [nm, o] of CS) { const d = []; let hs = 0, hh = 0, k = 0;
    for (let a = j0; a < n - 730; a += 91) { const A = sim(a, o), B = sim(a, Object.assign({hold1: 1}, o)), h = hold(a); k++; d.push((B.net / A.net - 1) * 100); if (A.net > h) hs++; if (B.net > h) hh++; }
    d.sort((x, y) => x - y); out.push(`${nm} | ${k} | ${d.filter(x => x > 0.5).length}/${k} | ${pc(d[d.length >> 1])} | ${pc(d[0])} | ${pc(d[d.length - 1])} | ${hs}/${k} · ${hh}/${k}`); }
  // b) Verlustvortrag und gezielte Verlustverkäufe
  msg && msg('Zusatz-Tests: Verluste …'); out.push('\nb) Verlustvortrag (Jahresverlust ins nächste Jahr) und gezielte Verlustverkäufe (am Jahresende Lose im Minus unter 1 Jahr verkaufen und sofort zurückkaufen). 9 Jahre, gegen Halten / bezahlte Steuern.');
  out.push('Strategie | Variante | ohne Verlust-Regeln | + Verlustvortrag | + Vortrag + Verlustverkäufe');
  for (const [nm, o] of CS) for (const txH of [0, 1]) { const cell = x => { const R = sim(j0, Object.assign({}, o, {txH}, x)); return `${pc((R.net / hold(j0) - 1) * 100)} / ${f0(R.taxes + R.open)}`; };
    out.push(`${nm} | ${txH ? 'Gewinne erst nach 1 Jahr' : 'sofort verkaufen'} | ${cell({})} | ${cell({carry: 1})} | ${cell({carry: 1, tlh: 1})}`); }
  // c) Makro und Stimmung als zusätzlicher Kaufgrund
  msg && msg('Zusatz-Tests: Makro …'); const W = 4, len = Math.floor((n - 1 - j0) / W);
  out.push(`\nc) Zusätzlicher Kaufgrund, wenn der Teil-Score in seiner Kaufzone steht (Fear & Greed = extreme Angst, Zinsen fallend, Liquidität steigend): Favorit 1 kauft ein Drittel, die Neigung geht auf 100 %. ${W} Zeitfenster, je frisch gestartet; Wert = mehr/weniger BTC als ohne. Bleibt nur bei mindestens 3 von 4 Fenstern mit Vorteil.`);
  for (const k of ['Fear & Greed', 'US-Zinsen 10J', 'Netto-Liquidität']) { if (!(X.ind && X.ind.s && X.ind.s[k])) { out.push(`${k}: keine Daten`); continue; }
    for (const [nm, o] of CS) { const cells = []; let help = 0, hurt = 0;
      for (let q = 0; q < W; q++) { const a = j0 + q * len, b = q === W - 1 ? n - 1 : a + len, R0 = sim(a, o), R1 = sim(a, Object.assign({buyK: [k]}, o)), dd = R0.eq[b] > 0 ? (R1.eq[b] / R0.eq[b] - 1) * 100 : 0;
        if (dd > 0.5) help++; else if (dd < -0.5) hurt++; cells.push(Math.abs(dd) <= 0.5 ? '±0' : pc(dd)); }
      const F0 = sim(j0, o), F1 = sim(j0, Object.assign({buyK: [k]}, o));
      out.push(`${k} → ${nm}: ${cells.join(' / ')} · hilft ${help}/4, schadet ${hurt}/4 · 9 Jahre ${pc((F1.net / F0.net - 1) * 100)} · ${help >= 3 ? '✓ bleibt' : '✗ fällt durch'}`); } }
  // d) Realized Price auch für andere Coins
  msg && msg('Zusatz-Tests: Realized Price andere Coins …'); await rpxLoad();
  out.push(`\nd) Große Coins mit Realized Price (Coin Metrics, wo frei verfügbar – sonst Ersatz: 2-Jahres-Durchschnitt des Kurses). Tageschart bis 9 Jahre, nach Steuern, gegen Halten. Abruf beim Server: ${Object.entries((RPX && RPX.info) || {}).map(([k, v]) => k + ' ' + v).join(', ') || 'noch kein Abruf (kommt mit dem nächsten Lauf)'}.`);
  try { const big = D.coins.filter(x => !x.idx && x.s !== 'BTC').sort((a, b) => (a.r || 999) - (b.r || 999)).slice(0, 8), rows = {};
    const tfr = (Y, a, rpa) => { const keepM = MCTX, ind = {ov: {'Realized Price': {'Realized Price': rpa ? rpa.slice(Y.T.pre || 0) : []}}};
      MCTX = {ind, pre: Y.T.pre || 0, lv: (j, v) => v}; try { return runCfg(Y.T.c, new Array(Y.T.c.length).fill(50), a, Y.T.c.length - 1, 'trendxn', {tr: {}, sp: {prod: 'spot', rule: 'now', budget: 10000, start: new Date(Y.T.c[a][0] * 1000).toISOString().slice(0, 10), trN: 100, wF: 1, stg: 3, vtT: 60, rpB: rpa ? 1 : 0, txH: 1, cyA: 0, topB: 0}}, 1).after; } finally { MCTX = keepM; } };
    const V = [['Favorit 1', o => o], ['Favorit 2', null], ['Neigung', o => o]], cnt = {};
    for (const cm of big) { const Y = await loadCoinInd(cm, '1d', true); if (!Y) continue; const nn = Y.T.c.length, a = Math.max(0, nn - Math.round(9 * 365.25)); if (nn - a < 400) continue;
      const R = rpFor(cm.s, Y.T), h = 10000 * Y.T.c[nn - 1][4] / Y.T.c[a][4];
      for (const [nm] of V) { let without, withRp; if (nm === 'Favorit 2') { without = tfr(Y, a, null); withRp = tfr(Y, a, R.a); }
        else { const o = nm === 'Favorit 1' ? {rp: 1, trail: 1, txH: 1} : {tilt: 0.6, rp: 1, txH: 1}; without = ruleSim(Y.T, null, '1d', a, 10000, Object.assign({rate, free}, o)).net; withRp = ruleSim(Y.T, null, '1d', a, 10000, Object.assign({rate, free, rpArr: R.a}, o)).net; }
        (rows[nm] = rows[nm] || []).push(`${cm.s} ${pc((without / h - 1) * 100)} → ${pc((withRp / h - 1) * 100)}${R.src === 'Coin Metrics' ? ' (CM)' : ''}`); cnt[nm] = cnt[nm] || [0, 0, 0]; cnt[nm][2]++; if (without > h) cnt[nm][0]++; if (withRp > h) cnt[nm][1]++; } }
    for (const [nm] of V) if (rows[nm]) out.push(`${nm}: schlägt Halten ohne RP ${cnt[nm][0]}/${cnt[nm][2]}, mit RP ${cnt[nm][1]}/${cnt[nm][2]} (${rows[nm].join(', ')})`);
    out.push('(CM) = echter Realized Price von Coin Metrics, sonst Ersatz.'); } catch (e) { out.push('Andere Coins: ' + e); }
  out.push('Keine Steuerberatung – vor echten Entscheidungen mit einem Steuerberater klären.');
  return out.join('\n'); }
// Trendfolge Plus: Grundform und Verbesserungen nach Steuern (Bitcoin) und über die großen Coins
async function tfpReport(){ const m = D.coins.find(x => x.s === 'BTC'); if (!m) return 'kein Bitcoin'; const X = await loadCoinInd(m, '1d'); if (!X) return 'kein Tageschart';
  const T = X.T, c = T.c, n = c.length, j0 = Math.max(0, n - Math.round(9 * 365.25)), hold = 10000 * c[n - 1][4] / c[j0][4], keepM = MCTX, pc = v => (v >= 0 ? '+' : '') + Math.round(v) + ' %', Z50 = new Array(n).fill(50);
  const run = (TT, ind, a, st, sp) => { MCTX = {ind, pre: TT.pre || 0, lv: (j, v) => v}; try { return runCfg(TT.c, new Array(TT.c.length).fill(50), a, TT.c.length - 1, st, {tr: {}, sp: Object.assign({prod: 'spot', rule: 'now', budget: 10000, txH: 0, rpB: 0, vtT: 0, cyA: 0, topB: 0, start: new Date(TT.c[a][0] * 1000).toISOString().slice(0, 10)}, sp)}, 1); } finally { MCTX = keepM; } };
  const V = [['Grundform', {}], ['+ Gewinne erst nach 1 Jahr', {txH: 1}], ['+ Realized-Price-Baustein', {rpB: 1}], ['+ beides', {txH: 1, rpB: 1}], ['+ beides + Schwankungs-Steuerung', {txH: 1, rpB: 1, vtT: 60}]];
  const out = ['Bitcoin Tageschart, letzte 9 Jahre, nach Steuern (Steuer auf offene Gewinne unter 1 Jahr abgezogen). Grundeinstellung wie im Papierdepot (100er Ø, Wochenfilter, 3 Stufen).', 'Variante | mit Zyklus: gegen Halten / max. Rückgang | ohne Zyklus: gegen Halten / max. Rückgang'];
  for (const [nm, sp] of V) { const a = run(T, X.ind, j0, 'trendx', Object.assign({trN: 100, wF: 1, stg: 3, vtT: 0, cyA: 1}, sp)), b = run(T, X.ind, j0, 'trendxn', Object.assign({trN: 100, wF: 1, stg: 3, vtT: 0}, sp));
    const f = R => `${pc((R.after / hold - 1) * 100)} / ${Math.round(R.mdd != null ? -Math.abs(R.mdd) : 0)} %`; out.push(`${nm} | ${f(a)} | ${f(b)}`); }
  try { const big = D.coins.filter(x => !x.idx).sort((a, b) => (a.r || 999) - (b.r || 999)).slice(0, 9);
    for (const [nm, sp] of [['ohne Zyklus, Grundform', {}], ['ohne Zyklus, Gewinne nach 1 Jahr', {txH: 1}]]) { let w = 0, k = 0; const det = [];
      for (const cm of big) { const Y = await loadCoinInd(cm, '1d', true); if (!Y) continue; const nn = Y.T.c.length, a = Math.max(0, nn - Math.round(9 * 365.25)); if (nn - a < 300) continue;
        const R = run(Y.T, Y.ind, a, 'trendxn', Object.assign({trN: 100, wF: 1, stg: 3, vtT: 0}, sp)), h = 10000 * Y.T.c[nn - 1][4] / Y.T.c[a][4], net = R.after; k++; if (net > h) w++; det.push(`${cm.s} ${pc((net / h - 1) * 100)}`); }
      out.push(`Große Coins – ${nm}: schlägt Halten bei ${w}/${k} (${det.join(', ')})`); } } catch (e) { out.push('Große Coins: ' + e); }
  return out.join('\n'); }
// Golden/Death Cross (50/200 Kerzen) auf 4 Std, Tag, Woche
async function crossReport(){ const m = D.coins.find(x => x.s === 'BTC'); if (!m) return 'kein Bitcoin'; const out = ['Golden Cross = 50er-Ø kreuzt den 200er-Ø nach oben, Death Cross nach unten (je in Kerzen des Zeitrahmens). Treffer = Kurs 3 Monate später in der erwarteten Richtung.'];
  const pc = v => v == null ? '–' : (v >= 0 ? '+' : '') + Math.round(v) + ' %';
  for (const tf of ['4h', '1d', '1w']) { const X = await loadCoinInd(m, tf, true); if (!X) continue; const c = X.T.c, n = c.length, a = smaN(c, 50), b = smaN(c, 200), spd = SEC[tf], L = [];
    const after = (j, d) => { const k = j + Math.round(d * 86400 / spd); return k < n ? (c[k][4] / c[j][4] - 1) * 100 : null; };
    for (let j = 1; j < n; j++) { if (a[j] == null || b[j] == null || a[j - 1] == null || b[j - 1] == null) continue; const s0 = Math.sign(a[j - 1] - b[j - 1]), s1 = Math.sign(a[j] - b[j]); if (s0 && s1 && s0 !== s1) L.push({j, g: s1 > 0}); }
    if (!L.length) { out.push(`\n${TFL[tf]}: keine Kreuzung in den Daten`); continue; }
    const gaps = L.slice(1).map((x, q) => (c[x.j][0] - c[L[q].j][0]) / 86400), hit = x => { const r = after(x.j, 91); return r == null ? null : x.g ? r > 0 : r < 0; };
    const st = g => { const S = L.filter(x => x.g === g), h = S.map(hit).filter(v => v != null); return `${S.length}× · Treffer ${h.length ? Math.round(h.filter(Boolean).length / h.length * 100) : '–'} % (${h.length} bewertbar)`; };
    out.push(`\n${TFL[tf]} (Daten ab ${fmtDate(c[0][0])}): Golden ${st(true)} · Death ${st(false)} · Abstand zwischen Kreuzen: Median ${gaps.length ? Math.round(gaps.slice().sort((x, y) => x - y)[Math.floor(gaps.length / 2)]) : '–'} Tage, kürzester ${gaps.length ? Math.round(Math.min(...gaps)) : '–'}, längster ${gaps.length ? Math.round(Math.max(...gaps)) : '–'}`);
    out.push('Datum | Art | Tage seit letztem | Kurs | nach 1 Monat | 3 Monaten | 1 Jahr');
    L.slice(-15).forEach((x, q, arr) => { const i = L.indexOf(x), gap = i ? Math.round((c[x.j][0] - c[L[i - 1].j][0]) / 86400) : '–';
      out.push(`${fmtDate(c[x.j][0])} | ${x.g ? 'Golden' : 'Death'} | ${gap} | ${price(c[x.j][4])} | ${pc(after(x.j, 30))} | ${pc(after(x.j, 91))} | ${pc(after(x.j, 365))}`); }); }
  return out.join('\n'); }
// Auswertung je Zyklus (von Zyklustief zu Zyklustief): wann gekauft/verkauft, Abstand zu Tief/Hoch, mehr oder weniger BTC als Halten
async function cfmCycles(){ const m = D.coins.find(x => x.s === 'BTC'); if (!m) return 'kein Bitcoin';
  if (!cache[m.f]) { const r = await fetch('data/' + m.f + '.json?v=' + encodeURIComponent(D.updated)); cache[m.f] = await r.json(); }
  const data = cache[m.f], T = data.tf['1d']; if (!T || !T.c) return 'kein Tageschart'; const c = T.c, n = c.length;
  const P = (D.btcc || []).filter(x => x[3]).map(x => ({t: x[0], k: x[1], p: x[2]})), lows = P.filter(x => x.k === 'T'), highs = P.filter(x => x.k === 'H');
  const jAt = t => { let lo = 0, hi = n - 1; while (lo < hi) { const md = (lo + hi) >> 1; if (c[md][0] < t) lo = md + 1; else hi = md; } return lo; };
  const pc = v => (v >= 0 ? '+' : '') + Math.round(v) + ' %', out = [`Kaufen = jede Ebene liegt unter den kaufstärksten 20 % ihrer bisherigen Werte (relative Zonen, nur Vergangenheit), Verkaufen = jede unter den schwächsten 20 %. Zyklus = von Zyklustief bis zum nächsten Zyklustief (der laufende bis heute). Vorsicht: frühe Zyklen sind geschönt, der letzte ist am ehrlichsten.`];
  // v65: Diagnose – wie verteilen sich Tages- und Wochen-Score (Anzeige) und wie oft stehen beide gleichzeitig auf Kaufen/Verkaufen?
  try { const S = cfmSeries(data, T, true, '1d'), q = (a, p) => { const v = a.filter(x => x != null).map(x => 100 - x).sort((x, y) => x - y); return v.length ? Math.round(v[Math.floor((v.length - 1) * p)]) : '–'; };
    const dist = a => [0, 0.1, 0.5, 0.9, 1].map(p => q(a, p)).join('/'), both = f2 => { let k = 0, m = 0; for (let j = 0; j < n; j++) if (S.a[j] != null && S.b[j] != null) { m++; if (f2(100 - S.a[j]) && f2(100 - S.b[j])) k++; } return m ? Math.round(k / m * 1000) / 10 : 0; };
    out.push(`Verteilung (Min/10 %/Median/90 %/Max) Tag ${dist(S.a)} · Woche ${dist(S.b)}${S.m ? ' · Markt ' + dist(S.m) : ''}. Beide ≤ 40 an ${both(v => v <= 40)} % der Tage, beide ≥ 60 an ${both(v => v >= 60)} %, beide ≤ 30 an ${both(v => v <= 30)} %, beide ≥ 70 an ${both(v => v >= 70)} %.`); } catch (e) { out.push('Diagnose: ' + e); }
  // v63: Schwellen-Vergleich über die ganze Zeit (mehr/weniger BTC als Halten ab dem ersten Score)
  try { const keep = [CFM_B, CFM_S], g = []; CFM_REL = false;
    for (const [bD, sD] of [[20, 80], [30, 70], [40, 60], [45, 55]]) for (const wm of [false, true]) { if (wm && !(D.mks && D.mks.length)) continue;
      CFM_B = 100 - bD; CFM_S = 100 - sD; const S = cfmSeries(data, T, wm, '1d'); if (!S) continue; const j0 = Math.max(0, S.a.findIndex(v => v != null)), R = cfmRun(T, S, j0, 10000);
      const btc = ((R.eq[n - 1] / c[n - 1][4]) / (R.eq[j0] / c[j0][4]) - 1) * 100; g.push(`${bD}/${sD}${wm ? ' + Markt' : ''}: ${R.ev.length} Aktionen, ${pc(btc)} BTC`); }
    [CFM_B, CFM_S] = keep; CFM_REL = true; out.push('Feste Schwellen zum Vergleich (Kaufen ≤ / Verkaufen ≥) über die ganze Zeit: ' + g.join(' · ')); } catch (e) {}
  for (const [nm, wm] of [['Tag + Woche', false], ['Tag + Woche + Gesamtmarkt', true]]) {
    if (wm && !(D.mks && D.mks.length)) { out.push(nm + ': Gesamtmarkt-Verlauf fehlt'); continue; }
    const S = cfmSeries(data, T, wm, '1d'); if (!S) { out.push(nm + ': keine Scores'); continue; }
    const j0 = Math.max(0, S.a.findIndex(v => v != null)), R = cfmRun(T, S, j0, 10000);
    out.push(`\n${nm} (gesamt ${R.ev.length} Aktionen, investiert ${Math.round(R.inv)} % der Zeit):\nZyklus | Käufe (erster: Abstand zum Tief) | Verkäufe (der dem Hoch nächste: Abstand zum Hoch) | mehr/weniger BTC als Halten`);
    for (let q = 0; q < lows.length; q++) { const ta = lows[q].t, tb = q + 1 < lows.length ? lows[q + 1].t : c[n - 1][0], ja = jAt(ta), jb = Math.min(n - 1, jAt(tb)); if (ja < j0 || jb <= ja) continue;
      const hi = highs.find(h => h.t > ta && h.t < tb), ev = R.ev.filter(e => e[0] >= ja && e[0] <= jb), buys = ev.filter(e => e[1] === 'Kauf'), sells = ev.filter(e => e[1] === 'Verkauf');
      const b0 = buys[0], s0 = hi && sells.length ? sells.reduce((x, y) => Math.abs(c[y[0]][0] - hi.t) < Math.abs(c[x[0]][0] - hi.t) ? y : x) : sells[0];
      const btc = R.eq[ja] && R.eq[jb] ? ((R.eq[jb] / c[jb][4]) / (R.eq[ja] / c[ja][4]) - 1) * 100 : null;
      out.push(`${fmtDate(ta)} – ${q + 1 < lows.length ? fmtDate(tb) : 'heute'}${hi ? ` (Hoch ${fmtDate(hi.t)})` : ''} | ${buys.length}× ${b0 ? `${fmtDate(c[b0[0]][0])} zu ${price(b0[2])} (${pc((b0[2] / lows[q].p - 1) * 100)} über dem Tief)` : 'kein Kauf'} | ${sells.length}× ${s0 ? `${fmtDate(c[s0[0]][0])} zu ${price(s0[2])}${hi ? ` (${pc((s0[2] / hi.p - 1) * 100)} zum Hoch)` : ''}` : 'kein Verkauf'} | ${btc == null ? '–' : pc(btc)}`); }
  }
  return out.join('\n'); }
async function extraStrats(T, res, msg){
  const c = T.c, n = c.length, H = res.find(r => r.st === 'hold'); if (!H) return {rows: [], curves: {}, phTab: null};
  const j0 = H.curve.findIndex(v => v != null), split = res[0].split, js = Math.max(j0, c.findIndex(k => k[0] >= split)); if (j0 < 0 || js < 0) return {rows: [], curves: {}, phTab: null};
  const cpd = 86400 / (SEC[ctf] || 86400), base = H.curve[j0], curves = {}, extraInfo = {};
  // --- Rotation
  try {
    const coins = D.coins.filter(m => !m.idx).slice().sort((a, b) => (a.r || 999) - (b.r || 999)).slice(0, 10), px = [];
    for (const m of coins) { try { if (!cache[m.f]) { msg && msg(`Rotation: lade ${m.s} …`); const r = await fetch('data/' + m.f + '.json?v=' + encodeURIComponent(D.updated)); if (!r.ok) continue; cache[m.f] = await r.json(); }
        const X = cache[m.f].tf && cache[m.f].tf[ctf]; if (!X || !X.c) continue; const mp = new Map(X.c.map(k => [k[0], k[4]])); px.push({s: m.s, a: c.map(k => mp.get(k[0]) ?? null)}); } catch (e) {} }
    if (px.length >= 5) {
      const R = cpd >= 1 ? Math.max(1, Math.round(7 * cpd)) : 1;
      const run = (L, k) => { const eq = new Array(n).fill(null); let v = base, hold = [], turns = 0, inv = 0, tIn = 0, fees = 0;
        for (let j = j0; j < n; j++) {
          if (j > j0 && hold.length) { const rs = hold.map(q => px[q].a[j] != null && px[q].a[j - 1] != null ? px[q].a[j] / px[q].a[j - 1] : 1); v *= rs.reduce((a, b) => a + b, 0) / rs.length; }
          if ((j - j0) % R === 0) { const mom = px.map((p, q) => [q, j >= L && p.a[j] != null && p.a[j - L] != null ? p.a[j] / p.a[j - L] - 1 : null]).filter(x => x[1] != null && x[1] > 0).sort((a, b) => b[1] - a[1]).slice(0, k).map(x => x[0]);
            const chg = mom.filter(q => !hold.includes(q)).length + hold.filter(q => !mom.includes(q)).length; if (chg) { const fe = v * 0.001 * chg / Math.max(1, k); v -= fe; if (j >= js) { turns += chg; fees += fe / v; } } hold = mom; }
          if (j >= js) { tIn++; if (hold.length) inv++; } eq[j] = v; }
        return {eq, turns, fees, inv: tIn ? inv / tIn * 100 : 0}; };
      let best = null;
      for (const Ld of [30, 90]) for (const k of [1, 3]) { const L = Math.max(3, Math.round(Ld * cpd)), r = run(L, k), learn = r.eq[js] / r.eq[j0];
        if (!best || learn > best.learn) best = Object.assign(r, {learn, Ld, k}); }
      curves.rot = best.eq; extraInfo.rot = {trades: best.turns, inv: best.inv, fees: best.fees, txt: `⚠ geschönt: Auswahl aus den HEUTIGEN Top 10 – abgestürzte Coins fehlen, deshalb nicht mit den anderen vergleichbar (historische Marktkapitalisierung liegt uns nicht vor). Stärkste ${best.k} von ${px.length} Coins, Stärke über ${best.Ld} Tage, Wechsel alle 7 Tage`};
    }
  } catch (e) { console.log('rot', e); }
  // --- Funding-Carry (nur Bitcoin – die Funding-Rate gilt für BTC-Perpetuals)
  try { const ind = indCache[cur.meta.f + '_' + ctf], fr = cur.meta.s === 'BTC' && ind && ind.v && ind.v['Funding-Rate'], pre = T.pre || 0;
    if (fr) { const eq = new Array(n).fill(null), h8 = (SEC[ctf] || 86400) / 28800, Lm = Math.max(1, Math.round(7 * cpd)); let v = null, on = false, turns = 0, inv = 0, tIn = 0, sm = null, fees = 0;
      for (let j = j0; j < n; j++) { const f = fr[j - pre]; if (v == null) { if (f == null) continue; v = H.curve[j] ?? base; }
        if (on && f != null) v *= 1 + f / 100 * h8;
        if (f != null) sm = sm == null ? f : sm + (f - sm) / Lm;            // geglättet (≈ 7 Tage), damit nicht ständig gewechselt wird
        const want = sm != null && (on ? sm > 0 : sm > 0.003); if (want !== on) { v *= 1 - 0.002; on = want; if (j >= js) { turns++; fees += 0.002; } }
        if (j >= js) { tIn++; if (on) inv++; } eq[j] = v; }
      if (eq.some(x => x != null)) { curves.carry = eq; extraInfo.carry = {trades: turns * 2, fees, inv: tIn ? inv / tIn * 100 : 0, txt: 'kursneutral: Spot long + Perp short, nur bei positiver Funding-Rate; Gewinn = Funding minus Gebühren'}; } } } catch (e) { console.log('carry', e); }
  // --- v62: Bestätigung über mehrere Ebenen (nur Tages- und Wochenchart)
  try { if (false && (ctf === '1d' || ctf === '1w') && cur && cur.data) for (const [st, wm] of [['cfm2', false], ['cfm3', true]]) {   // v67: aus der Rangliste genommen (durchgefallen)
      if (wm && !(D.mks && D.mks.length)) continue; const S = cfmSeries(cur.data, T, wm); if (!S) continue; const R = cfmRun(T, S, j0, base);
      curves[st] = R.eq; extraInfo[st] = {trades: R.ev.filter(e => e[0] >= js).length, fees: R.fees / base, inv: R.inv, txt: `kaufen nur, wenn Tages- und Wochen-Score${wm ? ' und Gesamtmarkt-Score' : ''} alle in ihren kaufstärksten 20 % (relativ zur eigenen Vergangenheit) stehen, verkaufen nur in den schwächsten 20 %; Bargeld mit Zins`}; } } catch (e) { console.log('cfm', e); }
  // --- v64: Messlatte 200-Tage-Ø, Einfach-Regel (Treppe, Regeln aus dem Bericht-Lauf bzw. alle Kandidaten der Treppe, die für Bitcoin bestanden) und Retest-Trade
  try { if ((SEC[ctf] || 0) >= 86400) { const ind = cur && indCache[cur.meta.f + '_' + ctf];
      const R0 = kissRun(T, ind, ctf, j0, base, []); curves.sma200 = R0.eq; extraInfo.sma200 = {trades: R0.trades, fees: R0.trades * 0.0015, inv: R0.inv, txt: 'über dem 200-Tage-Durchschnitt investiert, darunter Bargeld mit Zins – nichts optimiert (Robins „so simpel wie möglich“)'};
      { const R4 = ruleSim(T, ind, ctf, j0, base, {rp: 1, trail: 1, txH: 1, rate: 0}); curves.r200t = R4.eq; extraInfo.r200t = {trades: R4.trades, fees: R4.trades * 0.0015, inv: null, txt: 'Favorit 1: 200-Tage-Ø + Realized-Price-Käufe + Nachlauf-Stop 25 % + Gewinne erst nach 1 Jahr (vor Steuern gerechnet)'};
        const R5 = ruleSim(T, ind, ctf, j0, base, {tilt: 0.6, rp: 1, txH: 1, rate: 0}); curves.tilt = R5.eq; extraInfo.tilt = {trades: R5.trades, fees: R5.trades * 0.0015, inv: null, txt: 'Neigung: über dem 200-Tage-Ø oder unter Realized Price 100 % Bitcoin, sonst 60 % – nie ganz raus; Gewinne erst nach 1 Jahr (vor Steuern gerechnet)'}; }
      { const R3 = ruleSim(T, ind, ctf, j0, base, {rp: 1, txH: 1, rate: 0}); curves.r200 = R3.eq; extraInfo.r200 = {trades: R3.trades, fees: R3.trades * 0.0015, inv: null, txt: 'über dem 200-Tage-Ø investiert; darunter Drittel-Käufe unter Realized Price, 200-Wochen-Ø und Realized −30 %; Gewinne erst nach 1 Jahr verkaufen (hier vor Steuern gerechnet)'}; }
      if (!KISS_OK[ctf] && (ctf === '1d' || ctf === '1w')) { try { const K = await kissStair(ctf); if (K) KISS_OK[ctf] = K.rules; } catch (e) {} }
      const rules = KISS_OK[ctf] || []; const R1 = kissRun(T, ind, ctf, j0, base, rules); curves.kiss = R1.eq; extraInfo.kiss = {trades: R1.trades, fees: R1.trades * 0.0015, inv: R1.inv, txt: `200-Tage-Regel${rules.length ? ' + ' + rules.map(r => r[0]).join(' + ') : ''} (Stufen aus der Treppe im Bericht; vor dem ersten Bericht nur die Basis)`};
      if (!KISS_OK[ctf] && (ctf === '1d' || ctf === '1w')) { try { const K = await kissStair(ctf); if (K) KISS_OK[ctf] = K.rules; } catch (e) {} }
      if (false && ind && ind.pat) { const R2 = rtSim(T, ind, ctf, j0, base, {stop: 'docht', fin: 0.95, lev: 1}); curves.rtest = R2.eq; extraInfo.rtest = {trades: R2.tr.length * 2, fees: 0, inv: null, txt: 'Musterausbruch nach oben, Einstieg beim Retest-Schluss, halbe Position auf halbem Weg zum Ziel, Stop auf Einstieg, Rest bei 95 % – ohne Hebel'}; } } } catch (e) { console.log('kiss', e); }
  // --- v63: Muster-Rating (eigene Rechnung)
  try { const ind = cur && indCache[cur.meta.f + '_' + ctf]; if (false && ind && ind.pat) for (const [st, top20] of [['mrat', false], ['mrat20', true]]) {
      const R = mrSim(T, ind, j0, base, {rhi: 70, top20, tf: ctf}); curves[st] = R.eq;
      extraInfo[st] = {trades: R.tr.filter(t => t.j0 >= js).length * 2, fees: R.fees / base, inv: R.inv, txt: `Rating ≥ 70: Einstieg an der unteren Musterlinie (Stop 1 ATR darunter, Hebel so, dass ein Stop ≈ 5 % kostet, max. 3×), sonst Ausbruch + Retest ohne Hebel${top20 ? '; nur Muster im besten Fünftel der bis dahin bekannten Ratings' : ''} · leicht geschönt (Muster stehen erst beim Ausbruch fest)`}; } } catch (e) { console.log('mrat', e); }
  // --- Phasen-Sieger
  let phTab = null;
  try { const ph = phasesOf(c, SIM.trN || 200), cand = res.filter(r => r.curve && !/^(rand|dca)$/.test(sBase(r.st)));
    const ret = (r, j) => r.curve[j] != null && r.curve[j - 1] != null && r.curve[j - 1] > 0 ? Math.log(r.curve[j] / r.curve[j - 1]) : 0;
    const acc = {u: new Array(cand.length).fill(0), s: new Array(cand.length).fill(0), d: new Array(cand.length).fill(0)}, tst = {u: new Array(cand.length).fill(0), s: new Array(cand.length).fill(0), d: new Array(cand.length).fill(0)}, cnt = {u: 0, s: 0, d: 0};
    const eq = new Array(n).fill(null); let v = base, prevW = -1, turns = 0, lastSw = -1e9, phFees = 0; eq[j0] = v; const hi = cand.findIndex(r => r.st === 'hold');
    // v52: Bilanz je Phase erst ab der Prüfmarke sammeln – die Kurven davor sind mit Rückblick eingestellt und würden die Wahl schönen.
    // Bis eine Phase mindestens 30 Tage Prüf-Erfahrung hat, wird in ihr einfach gehalten.
    const minN = Math.max(10, Math.round(30 * cpd)), seen = {u: 0, s: 0, d: 0};
    for (let j = j0 + 1; j < n; j++) { const p = ph[j - 1], A = acc[p]; let w = hi, bv = -Infinity; A.forEach((x, q) => { if (x > bv + 1e-12) { bv = x; w = q; } }); if (!A.some(x => x !== 0) || seen[p] < minN) w = hi;
      if (prevW >= 0 && w !== prevW && (A[w] - A[prevW] < 0.1 || j - lastSw < Math.max(3, Math.round(7 * cpd)))) w = prevW;   // nur wechseln, wenn klar (> 10 %) vorn und frühestens nach 7 Tag
      if (w !== prevW) lastSw = j;
      if (w !== prevW && prevW >= 0) { v *= 1 - 0.002; if (j >= js) { turns++; phFees += 0.002; } } prevW = w; v *= Math.exp(ret(cand[w], j)); eq[j] = v;
      if (j >= js) { cand.forEach((r, q) => { const x = ret(r, j); A[q] += x; tst[p][q] += x; }); cnt[p]++; seen[p]++; } }
    curves.phw = eq; extraInfo.phw = {trades: turns, fees: phFees, inv: null, txt: 'je Marktphase die bis dahin beste Strategie – Bilanz erst ab der Prüfmarke gesammelt (ohne Rückblick), vorher und bis 30 Tage Erfahrung je Phase wird gehalten'};
    phTab = ['u', 's', 'd'].map(p => ({p, n: cnt[p], top: cand.map((r, q) => [r.st, (Math.exp(tst[p][q]) - 1) * 100]).sort((a, b) => b[1] - a[1]).slice(0, 3)}));
  } catch (e) { console.log('phw', e); }
  // --- v59: Mix der Besten – feste Drittel, Rebalancing monatlich oder ab 10 Prozentpunkten Abweichung (keine optimierten Anteile)
  try { const ret = (r, j) => r && r.curve[j] != null && r.curve[j - 1] != null && r.curve[j - 1] > 0 ? r.curve[j] / r.curve[j - 1] : 1;
    const MIXES = {mix: [['trendx', 'trend', 'hold'], 'm'], mixd: [['trendx', 'trend', 'hold'], 'd'], mixk: [['trendx', 'combo', 'hold'], 'm']};
    Object.entries(MIXES).forEach(([key, [names, rb]]) => { const cand = names.map(nm => res.find(r => r.st === nm)); if (cand.some(x => !x || !x.curve)) return;
      const eq = new Array(n).fill(null), K = cand.length, Lm = Math.max(1, Math.round(30 * cpd)); let parts = null, turns = 0, fees = 0, last = j0;
      for (let j = j0; j < n; j++) { if (parts == null) { if (cand.some(r => r.curve[j] == null)) continue; const v0 = H.curve[j] ?? base; parts = new Array(K).fill(v0 / K); eq[j] = v0; last = j; continue; }
        parts = parts.map((p, q) => p * ret(cand[q], j)); const tot = parts.reduce((a, b) => a + b, 0); eq[j] = tot;
        const dev = Math.max(...parts.map(p => Math.abs(p / tot - 1 / K)));
        if (tot > 0 && (rb === 'm' ? j - last >= Lm : dev > 0.10)) { const turn = parts.reduce((a, p) => a + Math.abs(p - tot / K), 0) / 2, f = turn * 0.002;   // Gebühr auf den umgeschichteten Teil
          const t2 = tot - f; parts = new Array(K).fill(t2 / K); eq[j] = t2; last = j; if (j >= js && turn > tot * 0.001) { turns++; fees += f / tot; } } }
      curves[key] = eq; extraInfo[key] = {trades: turns, fees, inv: null, txt: `je ⅓ ${names.map(x => sName(x)).join(' + ')}, Rebalancing ${rb === 'm' ? 'monatlich' : 'ab 10 Prozentpunkten Abweichung'} – Anteile fest, nicht optimiert`}; });
  } catch (e) { console.log('mix', e); }
  // --- Zeilen für die Rangliste
  const rows = Object.entries(curves).map(([st, eq]) => { let ja = js; while (ja < n && eq[ja] == null) ja++; const a = eq[ja], z = eq[n - 1]; if (a == null || z == null || ja > n - 20) return null;
    let pk = a, dd = 0; for (let j = ja; j < n; j++) { if (eq[j] == null) continue; pk = Math.max(pk, eq[j]); dd = Math.max(dd, (1 - eq[j] / pk) * 100); }
    const segs = 4, L = Math.floor((n - 1 - ja) / segs); let win = 0;
    for (let q = 0; q < segs; q++) { const s0 = ja + q * L, s1 = q === segs - 1 ? n - 1 : s0 + L; if (eq[s0] == null || eq[s1] == null || H.curve[s0] == null || H.curve[s1] == null) continue;
      if (eq[s1] / eq[s0] > H.curve[s1] / H.curve[s0]) win++; }
    const I = Object.assign({}, extraInfo[st] || {});
    if (ja > js) I.txt = (I.txt || '') + ` · Daten erst ab ${fmtDate(c[ja][0])} – Prüfung ab dort`;
    return {st, oos: (z / a - 1) * 100, avg: null, dd, trades: I.trades || 0, own: I.trades || 0, cost: (I.fees || 0) * 100 / segs, win, nf: segs, pay: null, hit: null, inv: I.inv ?? 100, cfg: null, cn: null, cfgs: null, curve: eq, note: I.txt}; }).filter(Boolean);
  const rot = rows.find(r => r.st === 'rot');
  return {rows: rows.filter(r => r.st !== 'rot'), rotInfo: rot ? {oos: rot.oos, dd: rot.dd, note: rot.note} : null, curves, phTab, js};
}
async function rankCompute(key, msg){
  msg = msg || (() => {});
    const T = G.T, Z = zArr(T); if (!Z) { msg('Kein Score für diesen Zeitrahmen.'); return null; }
    rankBusy = key; await ensureInd(T);
    const res = await rankCoin(T.c, Z, st => msg(`Vergleiche Strategien … ${sName(st)}`));
    rankBusy = null;
    if (!res) { msg('Zu wenig Daten für einen fairen Vergleich (mindestens 300 Kerzen mit Score).'); return null; }
    // Gewichtungs-Modi im Vergleich (Tranchen, Zeitrahmen-Score, gleiche faire Rechnung)
    let modes = null;
    try { const raw = cur.data.tf[ctf], ind = indCache[cur.meta.f + '_' + ctf], keepW = wmode;
      if (raw && ind && ind.s && ind.x && raw['z' + sfx()]) { modes = [];
        for (const m of Object.keys(WMODES)) {
          msg(`Vergleiche Gewichtungen … ${WMODES[m]}`); await new Promise(r => setTimeout(r, 0));
          wmode = m; if (m === 'hit') hitStats(raw, ind); recompute(raw, ind);
          const Zm = raw['z' + sfx()].slice(), i0 = Zm.findIndex(v => v != null);
          const R = i0 >= 0 ? await rankStrat(T.c, Zm, 'tranche', i0, null) : null;
          if (R) modes.push({m, oos: R.oos, dd: R.dd, trades: R.trades, win: R.win, nf: R.nf, pay: R.pay, hit: R.hit}); }
        wmode = keepW; recompute(raw, ind); }
    } catch (e) { console.log('modes', e); }
    // Aussortieren im Vergleich: gleiche Gewichtung, einmal ohne und einmal mit
    let weedCmp = null;
    try { const raw = cur.data.tf[ctf], ind = indCache[cur.meta.f + '_' + ctf], keepWd = weed;
      if (raw && ind && ind.s && ind.x && raw['z' + sfx()]) { const r2 = {};
        for (const on of [false, true]) { msg(`Vergleiche … Aussortieren ${on ? 'an' : 'aus'}`); await new Promise(r => setTimeout(r, 0));
          weed = on; recompute(raw, ind); const Zm = raw['z' + sfx()].slice(), i0 = Zm.findIndex(v => v != null);
          const R = i0 >= 0 ? await rankStrat(T.c, Zm, 'tranche', i0, null) : null; r2[on ? 'on' : 'off'] = R ? R.oos : null; }
        weed = keepWd; recompute(raw, ind); weedCmp = r2; }
    } catch (e) { console.log('weed', e); }
    let ex = {rows: [], phTab: null}; try { ex = await extraStrats(T, res, msg); T._extra = ex; } catch (e) { console.log('extra', e); }
    // Kurven kompakt speichern (jede k-te Kerze, höchstens ~600 Punkte)
    const n = T.c.length, step = Math.max(1, Math.ceil(n / 600)), ts = [];
    for (let j = 0; j < n; j += step) ts.push(T.c[j][0]); if ((n - 1) % step) ts.push(T.c[n - 1][0]);
    const pick = arr => { const o2 = []; for (let j = 0; j < n; j += step) o2.push(arr[j] == null ? null : +arr[j].toFixed(2)); if ((n - 1) % step) o2.push(arr[n - 1] == null ? null : +arr[n - 1].toFixed(2)); return o2; };
    const o2 = {at: Date.now(), sym: cur.meta.s, ts, split: res[0].split, from: T.c[Z.findIndex(v => v != null)][0], to: T.c[n - 1][0],
      rows: res.concat(ex.rows).map(r => ({st: r.st, oos: r.oos, avg: r.avg, dd: r.dd, trades: r.trades, cost: r.cost, win: r.win, nf: r.nf, pay: r.pay, hit: r.hit, inv: r.inv, cfg: r.cfg, cn: r.cn, own: r.own, cfgs: r.cfgs, note: r.note, bust: r.bust || null, oos70: r.oos70 ?? null, liqN: r.liqN ?? null, minEq: r.minEq ?? null, curve: pick(r.curve)})),
      diag: diagnose(T.c, Z), modes, weedCmp, phTab: ex.phTab, rotInfo: ex.rotInfo, px: pick(T.c.map(k => k[4]))};
    putJ(key, o2);
    return o2;
}
function rankShow1(o){
  setTimeout(() => { let r = null; try { r = getJ(rollKey()); } catch (e) {} if (!rollBusy) rollShow(r); }, 0);
  // Gleichmäßigkeit je Strategie im Prüfzeitraum aus den gespeicherten Kurven
  if (o.px) o.rows.forEach(r => { const S = steadiness(o.ts, r.curve, o.px, o.split); r.st1 = S ? S.share : null; r.st2 = S ? S.ir : null; });
  $('rank1').innerHTML = `<b>${esc(o.sym)}</b> · ${esc(SRCNAME())}${ssrc !== 'T' ? ' · ' + TFL[ctf] : ''} – sortiert nach dem Ergebnis in den Prüffenstern
    (${fmtDate(o.split)}–${fmtDate(o.to)}, nach Steuern).
    <div class="chips" style="margin:6px 0"><span class="lbl">Sortieren nach:</span><button class="chip sm${rankSort === 'oos' ? ' on' : ''}" data-rs="oos">höchstem Gewinn</button><button class="chip sm${rankSort === 'steady' ? ' on' : ''}" data-rs="steady">gleichmäßigem Vorsprung</button></div>
    ${rankTable(o.rows)}
    ${o.rotInfo ? `<p class="note">Rotation Top 10 (nicht in der Rangliste): Prüfung ${pc1(o.rotInfo.oos)}, max. Rückgang −${Math.round(o.rotInfo.dd)} %. ${esc(o.rotInfo.note)}</p>` : ''}
    <div class="chips" style="margin:6px 0 2px"><button class="chip sm" id="rkTop5">Top 5 + Bitcoin</button><button class="chip sm" id="rkAll">Alle</button><button class="chip sm" id="rkFit">Alles zeigen</button><span class="mut" style="font-size:11px">zwei Finger = zoomen, ein Finger = schieben</span></div>
    <div id="rankChart" class="rankc"></div><div class="chips" id="rankLeg"></div>
    <span class="mut">So wird gerechnet: 4 aufeinanderfolgende Prüffenster. Vor jedem Fenster wird jede Strategie nur mit den Daten davor eingestellt
    (kleine Suche), dann im Fenster geprüft. „Prüfung gesamt“ hängt die Fenster aneinander. Im Chart: links der senkrechten Marke der erste Lernzeitraum (mit Rückblick, wirkt zu gut),
    rechts nur Prüffenster. Grau = Messlatten (Trendfolge, Zufall, Sparplan, Kaufen &amp; Halten). Ertrag je Risiko = Prüfungs-Ertrag geteilt durch den größten Rückgang.
    Kosten = Gebühren, Schlupf und Finanzierung je Fenster in % des Budgets. Gerechnet am ${new Date(o.at).toLocaleDateString('de-DE')}, 7 Tage gemerkt.</span>
    <button class="chip sm" id="rank1Go">Neu rechnen</button>${periodHtml(o)}${modesHtml(o.modes)}${diagHtml(o.diag)}`;
  rankDraw(o);
}
function rankDraw(o){
  if (rankChart) { try { rankChart.remove(); } catch (e) {} rankChart = null; }
  const L = window.LightweightCharts, el = $('rankChart'); if (!L || !el) return;
  rankChart = L.createChart(el, {autoSize: true, layout: {background: {type: 'solid', color: CHC().bg}, textColor: CHC().txt, fontSize: 11, fontFamily: 'Inter, -apple-system, sans-serif'},
    grid: {vertLines: {color: CHC().grid}, horzLines: {color: CHC().grid}}, rightPriceScale: {borderColor: CHC().border, mode: 1, minimumWidth: 64},
    timeScale: {borderColor: CHC().border, timeVisible: false}, handleScroll: {mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false},
    handleScale: {mouseWheel: true, pinch: true, axisPressedMouseMove: {time: true, price: false}}, crosshair: {mode: 0}});
  const ser = {};
  o.rows.forEach(r => { const base = BASES.has(sBase(r.st));
    const s = rankChart.addLineSeries({color: sCol(r.st), lineWidth: base ? 1 : 2, lineStyle: base ? 2 : sFlt(r.st) ? 1 : 0, priceLineVisible: false, lastValueVisible: false,
      crosshairMarkerVisible: false, visible: !rankHide.has(r.st), priceFormat: {type: 'custom', formatter: shortNum}});
    s.setData(o.ts.map((t, j) => r.curve[j] == null ? {time: t} : {time: t, value: Math.max(0.5, r.curve[j])}));
    ser[r.st] = s; });
  const h = ser.hold || Object.values(ser)[0];
  if (h) { const t = o.ts.find(x => x >= o.split); if (t) h.setMarkers([{time: t, position: 'aboveBar', color: '#facc15', shape: 'arrowDown', text: 'ab hier Prüfung'}]); }
  // Bitcoin-Kurs als Vergleichslinie (auf den Startwert von „Kaufen & Halten“ normiert)
  try { const bm = D.coins.find(m => m.s === 'BTC'), BT = bm && cache[bm.f] && cache[bm.f].tf && cache[bm.f].tf[ctf], H = o.rows.find(r => r.st === 'hold');
    if (BT && BT.c && H) { const bc = BT.c, at = t => { let lo = 0, hi = bc.length - 1; if (t < bc[0][0]) return null; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (bc[m][0] <= t) lo = m; else hi = m - 1; } return bc[lo][4]; };
      const j0 = H.curve.findIndex(v => v != null), p0 = j0 >= 0 ? at(o.ts[j0]) : null;
      if (p0) { const s = rankChart.addLineSeries({color: '#f7931a', lineWidth: 2, lineStyle: 0, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
          visible: !rankHide.has('~btc'), priceFormat: {type: 'custom', formatter: shortNum}});
        s.setData(o.ts.map((t, j) => { const p = j >= j0 ? at(t) : null; return p == null ? {time: t} : {time: t, value: Math.max(0.5, H.curve[j0] * p / p0)}; })); ser['~btc'] = s; } } } catch (e) {}
  rankChart.timeScale().fitContent();
  const legRows = o.rows.map(r => [r.st, sName(r.st), sCol(r.st)]).concat(ser['~btc'] ? [['~btc', 'Bitcoin-Kurs', '#f7931a']] : []);
  $('rankLeg').innerHTML = legRows.map(([st, nm, col]) => `<button class="chip sm rl${rankHide.has(st) ? '' : ' on'}" data-st="${st}" style="--c:${col}"><i class="rdot" style="background:${col}"></i>${esc(nm)}</button>`).join('');
  const applyVis = () => { Object.entries(ser).forEach(([st, sr]) => sr.applyOptions({visible: !rankHide.has(st)})); store('rankHide', JSON.stringify([...rankHide]));
    document.querySelectorAll('#rankLeg .rl').forEach(b => b.classList.toggle('on', !rankHide.has(b.dataset.st))); };
  $('rkTop5').onclick = () => { const top = o.rows.filter(r => r.st !== 'hold').slice().sort((a, b) => rankSort === 'steady' ? (b.st1 ?? -1e9) - (a.st1 ?? -1e9) : b.oos - a.oos).slice(0, 5).map(r => r.st);
    rankHide = new Set(Object.keys(ser).filter(st => !top.includes(st) && st !== '~btc')); applyVis(); rankChart.timeScale().fitContent(); };
  $('rkAll').onclick = () => { rankHide = new Set(); applyVis(); };
  $('rkFit').onclick = () => { rankChart.timeScale().fitContent(); try { rankChart.priceScale('right').applyOptions({autoScale: true}); } catch (e) {} };
  $('rankLeg').onclick = e => { const b = e.target.closest('.rl'); if (!b) return; const st = b.dataset.st;
    rankHide.has(st) ? rankHide.delete(st) : rankHide.add(st); store('rankHide', JSON.stringify([...rankHide]));
    b.classList.toggle('on', !rankHide.has(st)); if (ser[st]) ser[st].applyOptions({visible: !rankHide.has(st)}); };
}
// ---- Rangliste über die 20 größten Coins (im Browser gerechnet, 7 Tage gemerkt)
const rankAllKey = () => `rankall3|${trKey()}|${ctf}|${simSig()}`;
let rankRun = false;
function rankAllShow(){
  let o = null; try { o = JSON.parse(store(rankAllKey()) || 'null'); } catch (e) {}
  if (!o || Date.now() - o.at > RANK_DAYS * 864e5) { if (!rankRun) $('rankAll').innerHTML = `<b>Über die 20 größten Coins</b><br><button class="chip sm" id="rankGo">Top 20 vergleichen</button>
    <span class="mut">gleiche faire Rechnung je Coin, im Browser (je nach Datenmenge bis zu 2 Minuten), Ergebnis 7 Tage gemerkt</span>`; return; }
  $('rankAll').innerHTML = `<b>Über die 20 größten Coins</b> (${o.coins.length} mit genug Daten · ${esc(SRCNAME())}${ssrc !== 'T' ? ' · ' + TFL[ctf] : ''} · gerechnet am ${new Date(o.at).toLocaleDateString('de-DE')}) –
    Durchschnitt je Strategie, sortiert nach der Prüfung: ${rankTable(o.rows, true)}
    <span class="mut">„Schlägt Halten“ = bei wie vielen Coins die Strategie über alle Prüffenster mehr gebracht hat als Kaufen &amp; Halten.
    Daneben der Median (typischer Coin): ${o.rows.slice().sort((a, b) => b.oos - a.oos).map(r => `${esc(sName(r.st))} ${pc1(r.med)}`).join(' · ')}.
    Durchschnitte über Coins verdecken große Unterschiede – ein Coin mit +900 % zieht den Schnitt stark hoch. Coins: ${o.coins.join(', ')}.</span>
    <button class="chip sm" id="rankGo">Neu rechnen</button>`;
}
async function rankAll(){
  if (rankRun) return; rankRun = true;
  const coins = D.coins.slice().sort((a, b) => (a.r || 999) - (b.r || 999)).slice(0, 20), key = rankAllKey(), keepM = MCTX, per = {}, done = [];
  try {
    for (const m of coins) {
      try {
        $('rankAll').innerHTML = `<span class="mut">Rechne ${esc(m.s)} … (${done.length + 1}/${coins.length})</span>`;
        if (!cache[m.f]) { const r = await fetch('data/' + m.f + '.json?v=' + encodeURIComponent(D.updated)); if (!r.ok) continue; cache[m.f] = await r.json(); }
        const T = cache[m.f].tf && cache[m.f].tf[ctf]; if (!T) continue; const Z = zArr(T); if (!Z) continue;
        let ind = null; const ik = m.f + '_' + ctf;
        if (T.ind) { if (!indCache[ik]) { try { const r = await fetch('data/ind/' + ik + '.json?v=' + encodeURIComponent(D.updated)); indCache[ik] = r.ok ? await r.json() : {v: {}}; } catch (e) { indCache[ik] = {v: {}}; } } ind = indCache[ik]; }
        MCTX = {ind, pre: T.pre || 0, lv: (j, v) => v}; try { patTP(ind, T); } catch (e) {}
        T._sym = m.s;
        const res = await rankCoin(T.c, zArr(T), st => { $('rankAll').innerHTML = `<span class="mut">Rechne ${esc(m.s)} (${done.length + 1}/${coins.length}) · ${esc(sName(st))}</span>`; });
        MCTX = keepM; if (!res) continue;
        const hold = res.find(x => x.st === 'hold');
        res.forEach(x => { (per[x.st] = per[x.st] || []).push({oos: x.oos, dd: x.dd, trades: x.trades, cost: x.cost, pay: x.pay, hit: x.hit, inv: x.inv, beat: hold ? x.oos > hold.oos + 0.01 : false}); });
        done.push(m.s);
      } catch (e) {}
    }
  } finally { MCTX = keepM; rankRun = false; }
  if (!done.length) { $('rankAll').innerHTML = '<span class="mut">Keine Coins mit genug Daten für diesen Zeitrahmen.</span>'; return; }
  const med = a => { const s = a.slice().sort((x, y) => x - y), m2 = s.length >> 1; return s.length % 2 ? s[m2] : (s[m2 - 1] + s[m2]) / 2; };
  const avg = (a, k) => a.reduce((x, y) => x + y[k], 0) / a.length;
  const avgN = (a, k) => { const v = a.map(x => x[k]).filter(x => x != null && isFinite(x)); return v.length ? v.reduce((p, q) => p + q, 0) / v.length : null; };
  const rows = Object.entries(per).map(([st, a]) => ({st, oos: avg(a, 'oos'), med: med(a.map(x => x.oos)), dd: avg(a, 'dd'), trades: avg(a, 'trades'), cost: avg(a, 'cost'),
    pay: avgN(a, 'pay'), hit: avgN(a, 'hit'), inv: avgN(a, 'inv'),
    win: a.filter(x => x.beat).length, nf: a.length}));
  try { store(key, JSON.stringify({at: Date.now(), coins: done, rows})); } catch (e) {}
  rankAllShow();
}
document.addEventListener('click', e => {
  const rs = e.target.closest('[data-rs]'); if (rs) { rankSort = rs.dataset.rs; store('rankSort', rankSort); renderRank(); rankAllShow(); return; }
  if (e.target.id === 'rankGo') rankAll();
  if (e.target.id === 'rank1Go') { delete MEMJ[rank1Key()]; store(rank1Key(), ''); renderRank(); }
});

// ---------------- Beste Einstellungen suchen (im Browser, je Coin, Signalquelle und Zeitrahmen; Ergebnis 7 Tage gemerkt)
// Ziel: größter Vorsprung der Simulation vor dem reinen Kurs (Kaufen & Halten). Gesucht wird auf den ersten 70 % der
// Daten (Lernzeitraum), geprüft auf den letzten 30 % (Prüfzeitraum) – nur dieser zeigt, ob es auch „neu“ funktioniert.
const OPT_GRID = {bStart: [60, 65, 70, 75, 80, 85, 90], bN: [1, 2, 3, 4], bStep: [3, 5, 8, 12], bRe: [30, 40, 50, 60],
  sStart: [10, 15, 20, 25, 30, 35, 40], sN: [1, 2, 3, 4], sStep: [3, 5, 8, 12], sRe: [40, 50, 60, 70],
  sSize: [25, 33.3, 50, 100], sAll: [true, false], tTurn: [0, 2, 3, 5, 8], sTrail: [0, 5, 10, 15, 25]};
const SIM_GRID = [['spot', 1], ['etpL', 1], ['etp', 1], ['fut', 2], ['fut', 3]];
const OPT_DAYS = 7;
let optRun = null;
const optKey = () => cur ? `opt|${cur.meta.s}|${trKey()}|${SIM.strat || 'tranche'}|${optGoal}` : null;
function optGet(){ try { const o = JSON.parse(store(optKey()) || 'null'); return o && Date.now() - o.at < OPT_DAYS * 864e5 ? o : null; } catch (e) { return null; } }
function withTR(tr, f){ const s0 = TR, b0 = nB, s1 = nS; TR = tr; nB = buyLv().length; nS = sellLv().length; try { return f(); } finally { TR = s0; nB = b0; nS = s1; } }
// Teil-Scores (für Pflicht-Bedingungen und Pyramide) laden, auch wenn keine Indikator-Fenster offen sind
async function ensureInd(T){
  if (!T.ind || !cur) return null;
  const key = cur.meta.f + '_' + ctf;
  if (!indCache[key]) { try { const r = await fetch('data/ind/' + key + '.json?v=' + encodeURIComponent(D.updated)); indCache[key] = r.ok ? await r.json() : {v: {}}; } catch (e) { indCache[key] = {v: {}}; } }
  const ind = indCache[key]; try { patTP(ind, cur.data.tf[ctf]); } catch (e) {} MCTX = Object.assign({}, MCTX, {ind, pre: T.pre || 0}); return ind;
}
const PYRA_GRID = {pStake: [25, 50, 75, 100], pStop: [1, 2, 3, 5, 8], pAdd: [5, 10, 20, 40], pMax: [0, 1, 2, 3, 5], pRet: [5, 10, 20, 40], lev: [2, 3, 5]};
const DAUER_GRID = {dPct: [2, 3, 5, 10, 15, 25]};
const LS_GRID = {lsT: [2, 5, 10, 20], lsC: [25, 50, 100], lev: [1, 2, 3, 5]};
const CRV_G = {crv: [0, 1.5, 2, 3]}, TF_G = {tf: [false, true]};
const STRAT_GRID = {tranche: TF_G, pyra: Object.assign({}, PYRA_GRID, CRV_G, TF_G), dauer: Object.assign({}, DAUER_GRID, TF_G), short: Object.assign({}, LS_GRID, CRV_G, TF_G),
  ls: Object.assign({lsL: [20, 35, 50], lsS: [20, 35, 50]}, LS_GRID, CRV_G, TF_G), trend: {trN: [50, 100, 150, 200, 300]},
  tpyra: {pStake: [50, 100], pStop: [2, 4, 8], pAdd: [5, 10, 20], pMax: [1, 2, 3, 5], trN: [50, 100, 200], crv: [0, 1.5, 2, 3]},
  trendb: {trN: [50, 100, 150, 200], trB: [0.5, 1, 2, 4, 6]}, cross: {trF: [10, 20, 50, 100], trN: [100, 150, 200, 300]},
  trendf: {fInd: FILTER_CANDS, trN: [50, 100, 150, 200], fTh: [55, 60, 65, 70], fMode: ['in', 'both'], trB: [0, 1, 2]},
  trends: {trN: [50, 100, 200], tsInit: [25, 50, 100], tsAdd: [10, 25, 50], tsPart: [10, 25, 50], re: [0, 10, 20]},
  dpyra: {dEnt: [30, 40, 50, 60, 70], dStep: [10, 15, 20, 30], dGrow: [1, 1.25, 1.5, 2], dT: [5, 10, 15, 25], dRb: [5, 8, 10, 15], dLev: [1, 1.5, 2, 3], pMax: [1, 3, 5]},
  hedge: {hTrig: ['sig', 'trend', 'both'], trN: [50, 100, 200], hPct: [25, 50, 75, 100], tf: [false, true]}, sbtx: {trN: [50, 100, 150, 200], trB: [0, 1, 2, 4]}, dcaw: {dwK: [10, 15, 20, 30, 40], dwMax: [1.5, 2, 3, 5]}, dual: {dsF: ['all', 'good'], dsRt: [0, 1], dsS: [20, 40, 60, 100], dsL: [1, 2, 3]}, cyc: {cyM: ['trend', 'avg', 'last'], cyG: [1, 1.5, 2, 3], cyS: [0, 25, 50, 75]}, grid: {gStep: [1.5, 2, 3, 4, 6, 8, 12, 20], gN: [4, 6, 10, 15, 25], gRe: ['yes', 'no'], tf: [false, true]},
  combo: {trN: [100, 150, 200], kU: ['hold', 'pyr'], kD: ['hedge', 'cash', 'short'], kTp: [0, 1], dRb: [5, 8, 12], dLev: [1.5, 2, 3], hPct: [50, 100], cnX: ['b', 'h'], cnK: [2, 3, 4]},
  phase: {trN: [50, 100, 150, 200], phU: ['hold', 'sig'], phS: ['sig', 'cash', 'hold'], phD: ['cash', 'sig', 'short']}};
['pyra', 'tpyra'].forEach(k => STRAT_GRID[k] = Object.assign({}, STRAT_GRID[k], {fr: [0, 0.5, 1, 2]}));
['tranche', 'dauer', 'ls'].forEach(k => STRAT_GRID[k] = Object.assign({}, STRAT_GRID[k], {re: [0, 10, 20], reAmt: [25, 50]}));
['tranche', 'dauer', 'ls'].forEach(k => STRAT_GRID[k] = Object.assign({}, STRAT_GRID[k], {bBase: ['start', 'equity', 'cash'], bGrow: [1, 1.25, 1.5, 2]}));
Object.keys(STRAT_GRID).forEach(k => STRAT_GRID[k] = Object.assign({}, STRAT_GRID[k], {cn: [0, 1], cnX: ['b', 'h'], cnK: [2, 3, 4], cnF: [1, 1.5, 2], cnBud: [10, 15, 20]}));
const FUT_S = new Set(['pyra', 'tpyra', 'dpyra', 'short', 'ls', 'tlr', 'tlrs', 'trendxs', 'antis', 'antil']);
const MAND_CAND = {b: ['Erholung vom Tief', 'MACD dreht', 'RSI-Schwung (3)', 'Chartmuster', 'RSI (14)', 'Trend (ADX)'],
                   s: ['Erholung vom Tief', 'MACD dreht', 'MVRV Z-Score', 'BTC Mayer-Multiple', 'RSI (14)', 'Chartmuster']};
const MAND_THR = {b: [55, 60, 65], s: [45, 40, 35]};
function optEval(c, Z, a, b, tr, prod, sp){
  const P = Object.assign({}, SIM, {prod: prod[0], lev: prod[1]}, sp || {});
  const r = withTR(Object.assign({}, tr, {bSize: Math.round(1000 / nBOf(tr)) / 10, bMode: 'pct', sMode: 'pct'}), () => simCore(c, Z, a, b, P));
  if (optGoal === 'steady') {   // gleichmäßiger Vorsprung: Monate vorn und Verhältnis Vorsprung/Schwankung
    const ts = [], ev = [], px = []; for (let j = a; j <= b; j++) { ts.push(c[j][0]); ev.push(r.eq[j]); px.push(c[j][4]); }
    const S = steadiness(ts, ev, px, 0); if (!S) return -999; return S.ir * 20 + (S.share - 50) + Math.max(-20, Math.min(20, ((r.after / SIM.budget) / (c[b][4] / c[a][4]) - 1) * 10)); }
  if (optGoal === 'btc' || goalBTC()) return (r.after / Math.max(1e-9, r.hold) - 1) * 100;   // mehr Bitcoin als Kaufen & Halten
  return (r.after / SIM.budget - 1) * 100 - (c[b][4] / c[a][4] - 1) * 100;       // Vorsprung in Prozentpunkten
}
let optGoal = store('optGoal') || 'profit';
const goalSel = () => `<span class="lbl">Ziel:</span><button class="chip sm${optGoal === 'profit' ? ' on' : ''}" data-og="profit">höchster Gewinn</button><button class="chip sm${optGoal === 'steady' ? ' on' : ''}" data-og="steady">gleichmäßiger Vorsprung</button><button class="chip sm${optGoal === 'btc' ? ' on' : ''}" data-og="btc">mehr BTC</button> `;
document.addEventListener('click', e => { const b = e.target.closest('[data-og]'); if (!b) return; optGoal = b.dataset.og; store('optGoal', optGoal); optShow(); });
async function optimize(force){
  if (!G || !cur || optRun) return;
  const T = G.T, c = T.c, Z = zArr(T); if (!Z) return;
  if (!force && optGet()) { optShow(); return; }
  const ind = await ensureInd(T);
  if (!G || G.T !== T) return;
  const strat = SIM.strat || 'tranche';
  if (/^(rand|dca|hold)$/.test(strat)) { $('optbox').innerHTML = '<span class="mut">Diese Strategie ist eine Messlatte – da gibt es nichts einzustellen. Den fairen Vergleich zeigt die Rangliste.</span>'; return; }
  const i0 = Z.findIndex(v => v != null); if (i0 < 0 || c.length - i0 < 120) { $('optbox').innerHTML = '<span class="mut">Zu wenig Daten für die Suche.</span>'; return; }
  const split = i0 + Math.floor((c.length - 1 - i0) * 0.7), key = optKey();
  const G2 = STRAT_GRID[strat] || {};
  let best = Object.assign({}, TR, {mand: {}}), bestP = FUT_S.has(strat) ? ['fut', SIM.lev] : [SIM.prod, SIM.prod === 'fut' ? SIM.lev : 1];
  let bestS = {}; Object.keys(G2).filter(k => k !== 'lev').forEach(k => bestS[k] = SIM[k]);
  const ev = (tr, p, sp) => optEval(c, Z, i0, split, tr, p, Object.assign({}, bestS, sp || {}));
  let bestV = ev(best, bestP);
  // Pflicht-Kandidaten: nur Indikatoren, deren Teil-Scores für diesen Zeitrahmen vorliegen
  const mandJobs = [];
  if (ind && ind.s && strat !== 'trend') ['b', 's'].forEach(side => MAND_CAND[side].filter(k => ind.s[k]).forEach(k => mandJobs.push(['mand', side, k])));
  const trKeys = strat === 'trend' ? [] : strat === 'pyra' ? ['sStart', 'sN', 'sStep', 'sRe', 'tTurn'] : Object.keys(OPT_GRID).filter(k => strat === 'tranche' || !/Size|sAll/.test(k));
  const jobs = [];
  for (let pass = 0; pass < 2; pass++) {
    trKeys.forEach(k => jobs.push(k));
    Object.keys(G2).forEach(k => jobs.push(['g', k]));
    if (strat === 'tranche' || strat === 'dauer') jobs.push('prod');
    mandJobs.forEach(j => jobs.push(j));
  }
  let done = 0; const total = jobs.length;
  optRun = true; $('optbox').innerHTML = '<span class="mut">Suche läuft … 0 %</span>';
  const step = () => {
    if (!cur || optKey() !== key) { optRun = null; return; }
    const k = jobs.shift();
    if (k === 'prod') SIM_GRID.forEach(p => { const v = ev(best, p); if (v > bestV + 0.01) { bestV = v; bestP = p; } });
    else if (Array.isArray(k) && k[0] === 'g') G2[k[1]].forEach(x => { if (k[1] === 'lev') { const p = ['fut', x], v = ev(best, p); if (v > bestV + 0.01) { bestV = v; bestP = p; } }
      else { const v = ev(best, bestP, {[k[1]]: x}); if (v > bestV + 0.01) { bestV = v; bestS = Object.assign({}, bestS, {[k[1]]: x}); } } });
    else if (Array.isArray(k) && k[0] === 'mand') { const [, side, name] = k;
      // Pflicht nur übernehmen, wenn sie den Lernzeitraum um mindestens 1 Punkt verbessert (sonst eher Zufall)
      [null].concat(MAND_THR[side]).forEach(x => { const m = Object.assign({}, best.mand), e = Object.assign({}, m[name] || {});
        if (x == null) delete e[side]; else e[side] = x;
        if (e.b == null && e.s == null) delete m[name]; else m[name] = e;
        const tr = Object.assign({}, best, {mand: m}), v = ev(tr, bestP), had = best.mand[name] && best.mand[name][side] != null;
        if (v > bestV + (x == null || had ? 0.01 : 1)) { bestV = v; best = tr; } }); }
    else OPT_GRID[k].forEach(x => { const tr = Object.assign({}, best, {[k]: x}); const v = ev(tr, bestP); if (v > bestV + 0.01) { bestV = v; best = tr; } });
    done++; $('optbox').innerHTML = `<span class="mut">Suche läuft … ${Math.round(100 * done / total)} %</span>`;
    if (jobs.length) return setTimeout(step, 0);
    const test = optEval(c, Z, split, c.length - 1, best, bestP, bestS), cur0 = optEval(c, Z, split, c.length - 1, TR, FUT_S.has(strat) ? ['fut', SIM.lev] : [SIM.prod, SIM.prod === 'fut' ? SIM.lev : 1]);
    // Pflicht-Empfehlung zusätzlich im Prüfzeitraum gegenprüfen: hilft sie dort nicht, wird sie verworfen
    let mand = best.mand;
    if (Object.keys(mand).length) { const noM = optEval(c, Z, split, c.length - 1, Object.assign({}, best, {mand: {}}), bestP, bestS); if (noM > test + 0.01) mand = {}; }
    const rec = {}; trKeys.forEach(k2 => rec[k2] = best[k2]); if (strat === 'tranche') rec.bSize = Math.round(1000 / nBOf(Object.assign({}, TR, best))) / 10;
    store(key, JSON.stringify({at: Date.now(), strat, rec, sim: bestS, mand, prod: bestP[0], lev: bestP[1], train: bestV, test, cur: cur0,
      from: c[i0][0], split: c[split][0], to: c[c.length - 1][0]}));
    optRun = null; optShow();
  };
  setTimeout(step, 30);
}
function optShow(){
  document.querySelectorAll('.rec').forEach(e => e.remove());
  const o = optGet(); if (!o) { $('optbox').innerHTML = `<div class="chips">${goalSel()}</div><button class="chip sm" id="optGo">Beste Einstellungen suchen</button>`; return; }
  const f = v => String(+(+v).toFixed(1)).replace('.', ',');
  const add = (id, txt) => { const el = $(id); if (!el) return; const lab = el.closest('label'); if (lab) lab.insertAdjacentHTML('beforeend', `<small class="rec">empfohlen: ${txt}</small>`); };
  Object.entries(o.rec).forEach(([k, v]) => add(k, typeof v === 'boolean' ? (v ? 'ja' : 'nein') : f(TR_FLIP.has(k) ? 100 - v : v)));
  if (!FUT_S.has(o.strat || 'tranche') && o.strat !== 'trend') add('simProd', {spot: 'Spot', etpL: 'ETP mit Lieferanspruch', etp: 'ETP ohne Lieferanspruch', fut: 'Futures'}[o.prod]);
  if (o.prod === 'fut') add('simLev', o.lev + '×');
  const SIMID = {bBase: 'simBBase', bGrow: 'simBGrow', cn: 'simCn', cnX: 'simCnX', cnK: 'simCnK', cnF: 'simCnF', cnBud: 'simCnBud', re: 'simRe', reAmt: 'simReAmt', trB: 'simTrB', trF: 'simTrF', tsInit: 'simTsInit', tsAdd: 'simTsAdd', tsPart: 'simTsPart', tf: 'simTf', crv: 'simCrv', dPct: 'simDPct', pStake: 'simPStake', pStop: 'simPStop', pAdd: 'simPAdd', pMax: 'simPMax', pRet: 'simPRet', lsL: 'simLsL', lsS: 'simLsS', lsT: 'simLsT', lsC: 'simLsC', trN: 'simTrN'};
  Object.entries(o.sim || {}).forEach(([k, v]) => SIMID[k] && add(SIMID[k], typeof v === 'boolean' ? (v ? 'an' : 'aus') : f(v)));
  const mTxt = Object.entries(o.mand || {}).map(([k, m]) => esc(k) + (m.b != null ? ' Kauf bis ' + (100 - m.b) : '') + (m.s != null ? ' Verkauf ab ' + (100 - m.s) : '')).join(' · ');
  const pp = v => `<b class="${v >= 0 ? 'up' : 'dn'}">${v >= 0 ? '+' : ''}${f(v)} Pkt</b>`;
  $('optbox').innerHTML = `<b>Empfehlung</b> für ${esc(cur.meta.s)} · ${esc(SRCNAME())}${ssrc !== 'T' ? ' · ' + TFL[ctf] : ''} (gesucht am ${new Date(o.at).toLocaleDateString('de-DE')})<br>
    Vorsprung vor Kaufen &amp; Halten: Lernzeitraum ${fmtDate(o.from)}–${fmtDate(o.split)} ${pp(o.train)} · Prüfzeitraum bis ${fmtDate(o.to)} ${pp(o.test)}
    (deine Einstellungen im Prüfzeitraum: ${pp(o.cur)})<br>
    Strategie: ${esc(STRATS[o.strat || 'tranche'])} · Pflicht-Bedingungen: ${mTxt || 'keine empfohlen'} <span class="mut">(Details je Indikator in seiner Ansicht)</span><br>
    ${o.test < o.cur ? '<span class="dn"><b>Achtung:</b> Im Prüfzeitraum schneidet die Empfehlung schlechter ab als deine jetzigen Einstellungen – sie ist vermutlich an die Vergangenheit überangepasst. Übernehmen eher nicht.</span><br>' : ''}
    <span class="mut">Nur der Prüfzeitraum zeigt, ob die Empfehlung auch auf unbekannten Daten funktioniert. Was früher am besten war, muss es künftig nicht sein.</span><br>
    <div class="chips">${goalSel()}</div><button class="chip sm" id="optApply">Empfehlung übernehmen</button> <button class="chip sm" id="optGo">Neu suchen</button>
    ${optGoal === 'steady' ? '<br><span class="mut">Ziel „gleichmäßiger Vorsprung“: Zahlen oben sind Punkte (Monate vorn, Vorsprung im Verhältnis zu seiner Schwankung), nicht Prozent.</span>' : ''}`;
}
document.addEventListener('click', e => {
  if (e.target.id === 'optGo') optimize(true);
  if (e.target.id === 'optApply') { const o = optGet(); if (!o) return;
    Object.assign(TR, o.rec, {mand: Object.assign({}, o.mand || {})}); if ((o.strat || 'tranche') === 'tranche') Object.assign(TR, {bMode: 'pct', sMode: 'pct'});
    TRALL[trCur || trKey()] = Object.assign({}, TR); store('tr3', JSON.stringify(TRALL)); trForm(); trSync();
    if (!FUT_S.has(o.strat || 'tranche') && o.strat !== 'trend') SIM.prod = o.prod; if (o.prod === 'fut') SIM.lev = o.lev; Object.assign(SIM, o.sim || {}); store('sim', JSON.stringify(SIM));
    Object.entries(SIMF).forEach(([id, k]) => { const el = $(id); if (!el) return; if (el.type === 'checkbox') el.checked = !!SIM[k]; else el.value = SIM[k]; });
    show(true); }
});

// ---------------- Ausführliche Erklärungen zu jedem Indikator und jeder Gruppe
const DOC = {
 'RSI (14)': ['Der Relative-Stärke-Index vergleicht die Aufwärts- mit den Abwärtsbewegungen der letzten 14 Kerzen und rechnet das in eine Zahl von 0 bis 100 um.',
   'Unter 30 gilt der Kurs als überverkauft (zu stark gefallen), über 70 als überkauft. In starken Trends kann der RSI aber lange im Extrem bleiben – er zeigt eher an, dass eine Bewegung überdehnt ist, als wann sie endet.',
   'RSI 25 → Teil-Score 100 (Kauf), RSI 75 → 0 (Verkauf), dazwischen gleitend. Er steht stellvertretend für die ganze Familie ähnlicher Oszillatoren (Stochastic, Williams %R, CCI, MFI), die sich fast gleich verhalten und deshalb entfernt wurden.'],
 'Bollinger %B': ['Die Bollinger-Bänder liegen zwei Standardabweichungen über und unter dem 20er-Durchschnitt. %B sagt, wo der Kurs zwischen den Bändern steht: 0 = unteres Band, 1 = oberes Band.',
   'Am unteren Band ist der Kurs im Verhältnis zur aktuellen Schwankung weit gefallen, am oberen weit gestiegen. Bei Ausbrüchen läuft der Kurs aber oft am Band entlang.',
   '%B 0 → Teil-Score 100, %B 1 → 0.'],
 'Abstand EMA 50': ['Wie weit ist der Kurs vom exponentiellen 50er-Durchschnitt entfernt – gemessen in ATR (der typischen Schwankung je Kerze)?',
   'Weit darunter = stark gefallen, oft folgt eine Rückkehr zum Durchschnitt. Weit darüber = überhitzt. Durchschnitte laufen dem Kurs hinterher, der Abstand ist deshalb eher ein Lage- als ein Zeitpunkt-Indikator.',
   '−5 ATR → 100, +5 ATR → 0.'],
 'Abstand SMA 200': ['Abstand zum einfachen 200er-Durchschnitt, dem bekanntesten Langfrist-Durchschnitt, ebenfalls in ATR.',
   'Ein Kurs deutlich unter dem 200er gilt als günstig, deutlich darüber als heiß gelaufen. Bei Coins mit wenig Historie fehlt er anfangs.',
   '−12 ATR → 100, +12 ATR → 0.'],
 'Lage in 100-Kerzen-Spanne': ['Wo liegt der Schlusskurs zwischen dem tiefsten Tief und dem höchsten Hoch der letzten 100 Kerzen?',
   '0 % = am Tief, 100 % = am Hoch. Einfach und robust, aber rein rückblickend: Ein neues Tief zeigt immer 0 %.',
   '0 % → 100, 100 % → 0. Einer der stärksten Bausteine der Lage-Gruppe.'],
 'Lage in 300-Kerzen-Spanne': ['Wie oben, aber über 300 Kerzen – erkennt also die größeren Tiefs und Hochs.',
   'Auf dem Tageschart entspricht das etwa einem Jahr. Ein Wert nahe 0 % bedeutet: so günstig wie seit langem nicht.',
   '0 % → 100, 100 % → 0. Im Modus „Langfristig“ besonders stark gewichtet.'],
 'Zyklen': ['Das Zyklen-Fenster zeigt die vier festen Zyklen (4 Jahre, 1 Jahr, 60 Tage, 20 Tage) als Wellen von −1 (Tief) bis +1 (Hoch) und ihren Durchschnitt (gewichtet nach der Stärke jeder Welle), nach vorne fortgeschrieben.',
   'Mit den Schaltern blendest du einzelne Wellen und den Durchschnitt ein und aus. Wellen, die im gewählten Zeitrahmen zu kurz sind, werden ausgeblendet (z. B. der 20-Tage-Zyklus im Wochenchart). Für die Vergangenheit sind die Wellen mit der heutigen Phase gezeichnet – im Score steckt dagegen nur, was damals bekannt war.',
   'Die vier Zyklen sind einzelne Indikatoren: 20 und 60 Tage in der Wende-Gruppe (Zeitpunkt), 1 und 4 Jahre in der Langfrist-Gruppe (Stärke).'],
 'Zyklus 4 Jahre': ['Der klassische Halving-Zyklus von Bitcoin: Tief zu Tief etwa 1.430 Tage. Gemessen am Bitcoin-Kurs, gilt für alle Coins.',
   'Die Phase der Welle wird alle ~70 Tage aus den letzten drei Wellen (bis zu 12 Jahre, logarithmischer Kurs, ohne Trend) neu bestimmt – nur mit Daten bis dahin. Welle nahe Tief = großer Kaufzeitpunkt laut Zyklus.',
   'Welle −1 → 100, +1 → 0. Gruppe Langfrist: verstärkt die Ausschläge an großen Wendepunkten.'],
 'Zyklus 1 Jahr': ['Der Jahreszyklus (ca. 365 Tage, eng mit der Saisonalität verknüpft) aus den Tageskerzen des Coins.',
   'Zeigt große Zwischenhochs und -tiefs innerhalb eines Bullen- oder Bärenmarkts. Braucht mindestens 1,5 Jahre Historie.',
   'Welle −1 → 100, +1 → 0. Gruppe Langfrist.'],
 'Zyklus 60 Tage': ['Der bekannte Swing-Zyklus: Bitcoin bildet sehr oft alle 50–70 Tage ein markantes Tief. Aus den Tageskerzen des Coins, Phase alle 3 Tage neu bestimmt.',
   'Nahe am Wellen-Tief ist ein Swing-Tief „zeitlich fällig“, nahe am Hoch eine Korrektur. Zyklen verschieben sich aber – die Welle sagt „wann ungefähr“, nicht „ob“.',
   'Welle −1 → 100, +1 → 0. Gruppe Wende (Zeitpunkt).'],
 'Zyklus 20 Tage': ['Der Hurst-Trading-Zyklus von etwa 20 Tagen aus den Tageskerzen, Phase täglich neu bestimmt.',
   'Hilft im Kurzfrist-Modus einzuschätzen, ob eine 2- bis 3-wöchige Bewegung zeitlich schon „reif“ für eine Gegenbewegung ist.',
   'Welle −1 → 100, +1 → 0. Gruppe Wende, im Langfrist-Modus kaum gewichtet.'],
 'Unterstützung/Widerstand': ['Wie ein Trader Linien einzeichnen würde: Aus bestätigten Wendepunkten (je 5 Kerzen links und rechts) entstehen waagerechte Unterstützungen und Widerstände, dazu eine steigende Unterstützungslinie durch die letzten zwei höheren Tiefs und eine fallende Widerstandslinie durch die letzten zwei tieferen Hochs.',
   'Gemessen wird, wo der Kurs zwischen der nächsten Unterstützung darunter und dem nächsten Widerstand darüber steht (0 % = auf der Unterstützung, 100 % = am Widerstand). Ein Wendepunkt zählt erst, wenn er bestätigt ist – also 5 Kerzen später.',
   '10 % → 100, 90 % → 0. Gruppe Lage.'],
 'CVD-Divergenz': ['Das Cumulative Volume Delta: Anteil der aggressiven Käufe (Market-Buys) minus der aggressiven Verkäufe am Volumen, über 20 Kerzen. Quelle: das Taker-Kaufvolumen in den Binance-Kerzen.',
   'Fällt oder stagniert der Kurs, während die Käufer immer aggressiver werden, kauft jemand die Verkäufe auf (Absorption) – oft vor einem Anstieg. Steigt der Kurs bei schwächer werdenden Käufen, wird im Anstieg verkauft (Distribution).',
   'Abstand von CVD-Stärke und Kursbewegung (beide in Standardabweichungen) → über 50 bullisch, unter 50 bärisch. Fehlt bei Coins ohne Binance-Daten.'],
 'US-Zinsen 10J': ['Rendite der 10-jährigen US-Staatsanleihen (FRED DGS10) und ihre Veränderung über 60 Tage.',
   'Steigende Zinsen machen sichere Anlagen attraktiver und Kredit teurer – Gegenwind für Krypto. Fallende Zinsen lockern die Bedingungen.',
   '+0,5 Prozentpunkte → etwa 12, −0,5 → etwa 88.'],
 'Fed-Bilanz': ['Bilanzsumme der US-Notenbank (FRED WALCL, wöchentlich) und ihr Wachstum über 13 Wochen.',
   'Kauft die Notenbank Anleihen (Bilanz wächst), kommt Liquidität in die Märkte; schrumpft sie (Quantitative Tightening), wird Geld entzogen. Läuft Krypto oft 1–3 Monate voraus.',
   '+4 % → 100, −3 % → 0.'],
 'Puell-Multiple': ['Tägliche Einnahmen aller Bitcoin-Miner in Dollar geteilt durch ihren 365-Tage-Durchschnitt (Blockchain.com).',
   'Unter 0,5 stehen Miner finanziell unter Druck – historisch Akkumulationszonen am Boden. Über 3,5–4 verdienen sie extrem und verkaufen verstärkt – historisch nahe Zyklus-Hochs.',
   'Logarithmisch: 0,5 → 100, 3,5 → 0.'],
 'SOPR': ['Spent Output Profit Ratio (Coin Metrics): Verkaufspreis geteilt durch Einstandspreis aller an diesem Tag bewegten Bitcoins, 7-Tage-Schnitt.',
   'Über 1 wird mit Gewinn verkauft, unter 1 mit Verlust. Bleibt der Wert wochenlang unter 1, verkaufen Anleger panisch (Kapitulation) – typisch am Boden. Sehr hohe Werte zeigen große Gewinnmitnahmen.',
   '0,97 → 100, 1,04 → 0. Nur verfügbar, wenn die kostenlose Coin-Metrics-Schnittstelle den Wert liefert.'],
 'Börsen-Nettozufluss': ['Bitcoin, die in 30 Tagen netto auf Börsen eingezahlt wurden (Zuflüsse minus Abflüsse, Coin Metrics), verglichen mit dem letzten Jahr.',
   'Hohe Zuflüsse bedeuten, dass Anleger Coins zum Verkaufen bereitstellen (Verkaufsdruck). Abflüsse in eigene Wallets zeigen Akkumulation.',
   'Zufluss +1,5 σ → etwa 12, Abfluss −1,5 σ → etwa 88. Nur verfügbar, wenn Coin Metrics die Werte kostenlos liefert.'],
 'BTC Pi-Cycle-Boden': ['Das Gegenstück zum Pi-Cycle-Top: 150-Tage-EMA im Verhältnis zum 471-Tage-Durchschnitt × 0,745.',
   'Fällt der EMA unter die Linie (Wert unter 1), markierte das in der Vergangenheit sehr genau die Zyklus-Tiefs. Darüber sagt er nichts.',
   'Reines Kaufsignal: Wert 1 oder darunter → 100, ab 1,2 → 50 (neutral).'],
 'Muster im RSI': ['Dieselbe Mustersuche wie beim Indikator „Chartmuster“ – aber im Verlauf des RSI (14) statt im Kurs. Trader zeichnen Trendlinien, Doppelböden und Dreiecke oft auch in Oszillatoren ein.',
   'Bricht der RSI aus einem Muster aus, bevor der Kurs es tut, kündigt sich die Wende früh an – zum Beispiel ein Doppelboden im RSI, während der Kurs noch ein tieferes Tief macht. Andere Indikatoren eignen sich dafür weniger: Gleitende Durchschnitte und Abstände bilden nur den Kurs nach, und Werte wie Funding oder Fear & Greed sind zu sprunghaft für saubere Wendepunkte.',
   'Ausbruch nach oben → bis 95, nach unten → bis 5, klingt über 15 Kerzen ab. Die Tabelle zeigt, wie gut jedes Muster im RSI bei allen Coins funktioniert hat.'],
 'Token-Angebot': ['Die Menge der umlaufenden Token eines Coins (CoinGecko) und wie schnell sie wächst, hochgerechnet auf 90 Tage. Dazu: welcher Anteil der Gesamtmenge schon im Umlauf ist.',
   'Bei vielen Altcoins werden laufend neue Token an Gründer und frühe Investoren freigeschaltet (Unlocks) – das drückt den Kurs, auch wenn der Chart gut aussieht. Ist erst ein kleiner Teil der Gesamtmenge im Umlauf, steht noch viel Angebot bevor. Bei Bitcoin wächst die Menge nur noch sehr langsam.',
   'Wachstum 0 % → 60, +25 % in 90 Tagen → 0, schrumpfende Menge bis 70. Rückwirkende Daten gibt es kostenlos nicht – die Historie wird ab jetzt täglich gesammelt, bis dahin zählt der Indikator nicht im Score.'],
 'Chartmuster': ['Sucht klassische Chartformationen in den bestätigten Wendepunkten (Hochs und Tiefs mit je 5 Kerzen links und rechts – sie sind erst 5 Kerzen später bekannt): Doppelboden (DB) und Doppeltop (DT), Schulter-Kopf-Schulter (SKS) und die umgekehrte Form (iSKS), aufsteigendes (AD), absteigendes (ABD) und symmetrisches Dreieck (SD), Bullen- und Bären-Flaggen (BF, BeF), Bullen- und Bären-Wimpel (BW, BeW), steigende und fallende Keile (SK, FK – auch Ending Diagonal genannt) sowie Tasse mit Henkel (CH). Im Chart wird jedes Muster als Form gezeichnet, mit Ausbruchspunkt und klassischem Kursziel (gestrichelt).',
   'Ein Muster zählt erst, wenn der Kurs aus ihm ausbricht – beim Doppelboden über die Nackenlinie, beim Dreieck über bzw. unter die Begrenzung. Vorher gibt es nur einen schwachen Hinweis. Mit dem Schalter „Chart“ siehst du die Musterlinien im Kurs-Chart und das Kürzel am Ausbruch. Die Tabelle unten zeigt, wie oft jedes Muster bei allen Coins in diesem Zeitrahmen gehalten hat, was es verspricht.',
   'Ausbruch nach oben → bis 95, nach unten → bis 5, klingt über 15 Kerzen ab. Wie stark das Muster insgesamt zählt, bestimmt die Ereignisstudie.'],
 'Anchored VWAP': ['Der volumengewichtete Durchschnittspreis (VWAP) – „verankert“ am letzten großen Tief und am letzten großen Hoch (Wendepunkt mit 10 Kerzen links und rechts, erst 10 Kerzen später bestätigt). Er zeigt den durchschnittlichen Einstiegspreis aller, die seit diesem Punkt gekauft haben.',
   'Institutionelle Trader nutzen ihn als dynamische Unterstützung bzw. Widerstand: Der VWAP ab Tief stützt oft, der VWAP ab Hoch bremst. Mit dem Schalter „Chart“ siehst du beide Linien im Kurs-Chart.',
   'Lage zwischen den beiden Linien: am VWAP ab Tief → 100, am VWAP ab Hoch → 0. Gruppe Lage, bewusst niedrig gewichtet.'],
 'ADX (Trendstärke)': ['Der Average Directional Index misst, wie stark ein Trend ist – unabhängig von der Richtung (0 = kein Trend, über 30 = starker, über 45 = sehr starker Trend). Die Richtung kommt aus +DI und −DI.',
   'In einem starken Abwärtstrend ist „überverkauft“ kein gutes Kaufsignal – der Kurs kann weiter crashen (fallendes Messer). Deshalb arbeitet der ADX als Filter: Signale gegen einen starken Trend werden abgeschwächt.',
   'Kein eigener Anteil am Score. Ab ADX 30 wird ein Signal gegen die Trendrichtung schrittweise gedämpft, ab ADX 50 auf die Hälfte.'],
 'Volatilität (Squeeze)': ['Die Breite der Bollinger-Bänder im Vergleich zum letzten Jahr (Rang in Prozent: 0 % = so eng wie nie, 100 % = so weit wie nie).',
   'In sehr ruhigen Seitwärtsphasen („Squeeze“) pendeln Oszillatoren wie der RSI ständig hin und her und erzeugen viele Fehlsignale. Danach folgt oft eine starke Bewegung – nur die Richtung ist offen.',
   'Kein eigener Anteil am Score. In den ruhigsten 10 % der Zeit wird der Score um 30 % gedämpft.'],
 'OI-Veränderung': ['Kurs- und Open-Interest-Veränderung der letzten 24 Stunden bzw. 3 Tage zusammen betrachtet (Binance-Futures-Archiv).',
   'Kurs ↑ + OI ↑: neue Long-Positionen, der Anstieg ist echt (stark). Kurs ↑ + OI ↓: nur Short-Eindeckung (schwach). Kurs ↓ + OI ↑: neue Shorts drücken (schwach). Kurs ↓ + OI ↓: Longs werden ausverkauft – der Druck lässt nach (oft nahe am Tief).',
   'Gleichlauf → über 50, Gegenlauf → unter 50. Wie die Top-Trader-Werte erst im Score, wenn genug Historie gesammelt ist.'],
 'Liquidations-Zonen': ['Eine Schätzung, wo gehebelte Positionen liquidiert würden – ohne echte Liquidationsdaten. Jede der letzten 100 Kerzen gilt als Einstieg, gewichtet nach Volumen bzw. (bei den großen Coins, 4 Std und 1 Tag) nach dem Zuwachs des Open Interest auf Binance. Für typische Hebel (10×, 25×, 50×, 100×) liegen die Liquidationen von Longs 1/Hebel unter und von Shorts 1/Hebel über dem Einstieg. Zonen, die der Kurs seitdem erreicht hat, gelten als abgeräumt.',
   'Liegen über dem Kurs mehr ungeräumte Liquidationen als darunter, wird der Kurs oft dorthin „gezogen“ (Sog nach oben) – und umgekehrt. Mit dem Schalter „Chart“ siehst du die stärkste geschätzte Zone oben und unten als Linien im Kurs-Chart. Wichtig: Welcher Hebel wirklich benutzt wurde und ob die Positionen noch offen sind, ist unbekannt – die Zonen zeigen, wo Liquidationen wahrscheinlich wären, nicht, wo sie tatsächlich liegen.',
   'Ungleichgewicht +1 (alles oben) → 95, −1 (alles unten) → 5. Nur für 1 Std, 4 Std und 1 Tag.'],
 'Top-Trader (Binance)': ['Vergleicht das Long/Short-Verhältnis der Top-Trader auf Binance (die 20 % Konten mit dem größten Guthaben, nach Positionsgröße) mit dem aller Konten. Beide werden mit ihren letzten 90 Tagen verglichen (Standardabweichungen).',
   'Sind die Top-Trader deutlich longer als die Masse, setzt das „große Geld“ auf steigende Kurse, während Kleinanleger skeptisch sind – oft ein gutes Zeichen. Sind sie shorter als die Masse, umgekehrt.',
   'Differenz +1,5 σ → etwa 88, −1,5 σ → etwa 12. Die Historie stammt aus dem öffentlichen Binance-Archiv (seit Ende 2021) und wird bei jedem Lauf ergänzt. Bis genug Historie gesammelt ist, wird er nur angezeigt. Coins ohne eigene Binance-Futures-Daten verwenden die Werte von Bitcoin.'],
 'Top-Trader (Hyperliquid)': ['Hyperliquid ist eine Börse, bei der alle Positionen öffentlich auf der Blockchain liegen. Einmal am Tag werden die 40 profitabelsten Trader der Bestenliste ausgewählt (im letzten Monat und insgesamt im Gewinn, mindestens 100.000 $ Konto), jede Stunde ihre Positionen ausgelesen.',
   'Wert +1 = alle diese Trader sind in dem Coin long, −1 = alle short. Erfolgreiche Trader zu beobachten heißt nicht, dass sie auch diesmal recht haben – deshalb soll erst die Ereignisstudie zeigen, ob der Indikator etwas taugt.',
   '+1 → 95, −1 → 5. Rückwirkende Daten gibt es nicht – die Historie wächst stündlich. Bis genug gesammelt ist, wird er nur angezeigt.'],
 'COT: Vermögensverwalter': ['Der wöchentliche Commitments-of-Traders-Bericht der US-Aufsicht CFTC: Netto-Position der Vermögensverwalter (Asset Manager) in den Bitcoin-Futures der CME, in Prozent des offenen Interesses, verglichen mit dem letzten Jahr.',
   'Bauen große Profis ihre Long-Positionen aus, ist das Rückenwind; reduzieren sie, Gegenwind. Die Hedgefonds (Leveraged Funds) sind bewusst nicht dabei, weil ihre Short-Positionen meist Absicherungen eines Basis-Handels sind und nichts über die Richtung sagen.',
   '+1,5 σ → etwa 88, −1,5 σ → etwa 12. Stand dienstags, veröffentlicht freitags – zählt deshalb erst 4 Tage nach dem Stichtag. Historie seit 2017.'],
 'Wochen-RSI': ['RSI (14) auf Wochenkerzen des Coins, erst nach Wochenschluss gültig.',
   'Unter 30 passiert das fast nur am Ende eines Bärenmarkts, über 80–85 an Zyklus-Hochs. Macht der Kurs ein neues Hoch, der Wochen-RSI aber ein tieferes (bärische Divergenz), verliert der Aufwärtstrend an Kraft.',
   '30 → 100, 85 → 0; bärische Divergenz über 65 zieht 12 Punkte ab.'],
 'MACD dreht': ['Der MACD ist der Abstand zwischen 12er- und 26er-Durchschnitt, das Histogramm dessen Abstand zu seiner Signallinie. Hier zählt nur, ob das Histogramm gerade wächst oder schrumpft.',
   'Dreht das Histogramm im Minus nach oben, verliert der Abwärtsdruck an Kraft – ein frühes Wendezeichen.',
   'Starkes Hochdrehen → bis 100, Runterdrehen → bis 0. Gruppe Wende (Bestätigung).'],
 'RSI-Divergenz': ['Vergleicht die letzten 14 Kerzen mit den 14 davor: Macht der Kurs ein tieferes Tief, der RSI aber ein höheres, ist das eine bullische Divergenz (umgekehrt am Hoch bärisch).',
   'Divergenzen zeigen nachlassende Kraft einer Bewegung und gehören zu den wenigen eher vorauslaufenden Signalen – sie können aber mehrfach hintereinander auftreten, bevor der Kurs dreht.',
   'Bullische Divergenz → bis 95, bärische → bis 5, sonst 50.'],
 'Stoch-RSI Kreuzung': ['Der Stochastic RSI zeigt, wo der RSI in seiner eigenen Spanne steht. Er hat eine schnelle Linie (K) und eine langsame (D).',
   'Kreuzt K die D-Linie nach oben, dreht das kurzfristige Momentum hoch – sehr früh, aber auch oft falsch.',
   'K über D → über 50, K unter D → unter 50. Gruppe Wende.'],
 'RSI-Schwung (3)': ['Wie stark hat sich der RSI in den letzten 3 Kerzen verändert?',
   'Steigt der RSI wieder, kommt Kaufdruck zurück. Zusammen mit einer tiefen Lage ist das ein typisches Wendezeichen.',
   '+8 RSI-Punkte → etwa 88, −8 → etwa 12.'],
 'Erholung vom Tief': ['Hat sich der Kurs schon vom Tief der letzten 6 Kerzen gelöst (bzw. vom Hoch), gemessen in ATR?',
   'Verhindert das „Greifen ins fallende Messer“: Ein Kaufsignal soll erst kommen, wenn der Kurs nicht mehr weiter fällt.',
   'Deutlich vom Tief abgehoben → über 50, vom Hoch abgerutscht → unter 50. Wichtigster Baustein der Wende-Gruppe.'],
 'Volumen-Klimax': ['Sucht Kerzen mit sehr hohem Volumen (mehr als 1,3-fach des 20er-Schnitts).',
   'Eine rote Kerze mit Rekordvolumen ist oft ein Ausverkauf (Kapitulation) nahe am Tief, eine grüne mit Rekordvolumen ein Kaufrausch nahe am Hoch.',
   'Ausverkauf → über 50, Kaufrausch → unter 50.'],
 'Kreuz naht': ['Beobachtet, ob sich EMA 20 und SMA 50 bzw. SMA 50 und SMA 200 aufeinander zubewegen und bald kreuzen werden (Golden Cross / Death Cross).',
   'Ein absehbares bullisches Kreuz zeigt, dass der kurzfristige Trend den langfristigen einholt. Kreuzungen selbst laufen dem Kurs hinterher – darum zählt hier schon die Annäherung.',
   'Bullisches Kreuz in Sicht → über 50, bärisches → unter 50.'],
 'Kerzenmuster': ['Erkennt rund 75 klassische Kerzenformationen aus 1–5 Kerzen (Hammer, Engulfing, Morning Star, Three White Soldiers, lange Dochte …).',
   'Jedes Muster zählt nur so stark, wie es bei diesem Coin und Zeitrahmen bisher getroffen hat (Kurs 5 Kerzen später in erwarteter Richtung, verglichen mit Zufall). Antippen zeigt die Auswertung je Muster.',
   'Kaufmuster mit guter Bilanz → über 50, Verkaufsmuster → unter 50.'],
 'Fear & Greed': ['Der Crypto Fear & Greed Index (alternative.me) fasst Stimmung, Volatilität, Volumen und soziale Medien in einer Zahl von 0 (extreme Angst) bis 100 (extreme Gier) zusammen.',
   'Antizyklisch gelesen: Wenn alle Angst haben, ist oft viel Schlechtes eingepreist; bei extremer Gier ist der Markt anfällig.',
   'Index 15 → Teil-Score 100, Index 85 → 0. Gilt für alle Coins gleich.'],
 'Dollar-Index (DXY)': ['Der Dollar-Index misst den US-Dollar gegen einen Korb großer Währungen. Hier zählt der Abstand zu seinem 50-Tage-Durchschnitt.',
   'Ein steigender Dollar entzieht riskanten Anlagen wie Krypto meist Geld, ein fallender hilft.',
   'Dollar deutlich über Schnitt → unter 50, darunter → über 50.'],
 'US-Geldmenge M2': ['M2 ist die Geldmenge in den USA (Bargeld, Konten, Spareinlagen), monatlich von der US-Notenbank veröffentlicht (FRED). Gemessen wird das Wachstum gegenüber dem Vorjahr.',
   'Mehr Geld im System sucht Anlagemöglichkeiten – Bitcoin folgte dem Geldmengenwachstum in der Vergangenheit oft mit einigen Wochen bis Monaten Verzögerung. Das ist aber umstritten.',
   '+10 % pro Jahr → 100, −2 % → 0. Jeder Monatswert zählt erst ab ca. 8 Wochen nach Monatsbeginn (Veröffentlichungsverzug).'],
 'Stablecoin-Menge': ['Gesamtwert aller Stablecoins (DefiLlama) und sein Wachstum in 30 Tagen.',
   'Stablecoins sind „geparktes“ Geld im Kryptomarkt. Wächst ihre Menge, steht frische Kaufkraft bereit; schrumpft sie, fließt Geld ab.',
   '+6 % in 30 Tagen → 100, −4 % → 0.'],
 'Hash Ribbons': ['Vergleicht den 30- und 60-Tage-Durchschnitt der Bitcoin-Hashrate (Rechenleistung der Miner, Blockchain.com).',
   'Fällt der 30er unter den 60er, geben unrentable Miner auf („Kapitulation“). Kreuzt er wieder nach oben, ist die Kapitulation vorbei – historisch oft nahe an großen Tiefs.',
   'Während der Kapitulation 65, direkt nach der Erholung bis 90 (klingt über ca. 3 Monate ab), sonst 50.'],
 'MVRV Z-Score': ['Abstand zwischen Marktwert und realisiertem Wert (Coin Metrics), geteilt durch die Schwankung des Marktwerts. Der realisierte Wert bewertet jeden Bitcoin zu dem Preis, zu dem er zuletzt bewegt wurde – ungefähr der durchschnittliche Einstandspreis aller Anleger.',
   'Unter 0 sind die Anleger im Schnitt im Verlust (historisch Kaufzonen). Über 6–7 sitzen fast alle auf großen Buchgewinnen – historisch die rote Zone an Zyklus-Hochs.',
   'Z −0,3 → 100, Z 7 → 0. Fehlt der Marktwert, wird ersatzweise das MVRV-Verhältnis (1 → 100, 3,5 → 0) benutzt.'],
 'MFI (Geld-Fluss)': ['Der Money Flow Index ist ein RSI, der zusätzlich das Volumen berücksichtigt: Kerzen mit viel Handel zählen stärker.',
   'Unter 20 ist viel Geld abgeflossen (oft nahe Tiefs), über 80 ist der Markt überhitzt. Er ähnelt dem RSI, reagiert aber auf Ausverkäufe mit hohem Volumen deutlicher.',
   'MFI 20 → Teil-Score 100 (Kauf), MFI 80 → 0 (Verkauf). Bewusst niedrig gewichtet, weil er dem RSI ähnelt.'],
 'OBV-Divergenz': ['On-Balance-Volumen zählt das Volumen von Aufwärts-Kerzen dazu und das von Abwärts-Kerzen ab. Verglichen wird, wie stark sich dieses Volumen und der Kurs in 20 Kerzen bewegt haben (jeweils im Vergleich zu den letzten 200 Kerzen).',
   'Fließt mehr Volumen hinein, als der Kurs zeigt, sammeln Käufer still (bullisch); steigt der Kurs ohne Volumen, fehlt die Kraft (bärisch). Ähnlich der CVD-Divergenz, aber für alle Coins verfügbar.',
   'Unterschied +1,5 σ → Teil-Score ≈ 88, −1,5 σ → ≈ 12.'],
 'SuperTrend': ['Eine Trendlinie im Abstand von 3 × ATR (Schwankungsbreite der letzten 10 Kerzen). Schließt der Kurs über der oberen Linie, dreht der Trend nach oben, unter der unteren nach unten.',
   'Ein klassischer Trendfolger: Er erkennt Trends spät, bleibt dafür lange dabei. Frische Wechsel bekommen mehr Gewicht, nach etwa 20 Kerzen nur noch die Grundrichtung.',
   'Aufwärtstrend → Teil-Score 75–95, Abwärtstrend → 5–25. Linie im Kurs-Chart einblendbar.'],
 'Bull Market Support Band': ['Das Band aus 20-Wochen-Durchschnitt und 21-Wochen-EMA (auf den Zeitrahmen umgerechnet) – bei Bitcoin eine bekannte Grenze zwischen Bullen- und Bärenmarkt.',
   'Im Bullenmarkt prallt der Kurs oft daran nach oben ab; im Bärenmarkt wirkt es als Widerstand. Weit darüber ist der Markt überhitzt.',
   'Kurs 15 % unter dem Band → Teil-Score 100, 50 % darüber → 0. Beide Linien im Kurs-Chart einblendbar.'],
 'Coinbase-Prämie': ['Preisunterschied zwischen Coinbase (US-Börse, in Dollar) und Binance (in USDT), als 7-Tage-Schnitt und verglichen mit den letzten 90 Tagen.',
   'Eine hohe Prämie heißt: US-Anleger und Institutionen kaufen kräftig – oft Rückenwind. Ein Abschlag zeigt Verkaufsdruck aus den USA. Schwankungen des USDT-Kurses können das leicht verzerren.',
   '+1,5 σ → Teil-Score ≈ 88, −1,5 σ → ≈ 12. Gilt wie die anderen Markt-Daten für alle Coins.'],
 'Netto-Liquidität': ['Fed-Bilanz minus das Konto der US-Regierung bei der Fed (TGA) minus die Reverse-Repo-Fazilität – das Geld, das tatsächlich im Finanzsystem arbeitet (FRED).',
   'Viele Analysten halten diese Netto-Liquidität für einen der stärksten Treiber von Bitcoin: wächst sie, steigt oft auch der Kurs, mit einigen Wochen Verzögerung. Sie ersetzt die reine Fed-Bilanz, damit nichts doppelt zählt.',
   'Wachstum +5 % in 13 Wochen → Teil-Score 100, −4 % → 0.'],
 'Hochzins-Spreads': ['Zinsaufschlag schwacher Unternehmensanleihen gegenüber Staatsanleihen (ICE BofA US High Yield, FRED).',
   'Steigt der Aufschlag schnell, ziehen Anleger Geld aus riskanten Anlagen ab – ein Frühwarnzeichen für Krisen, die auch Bitcoin treffen. Fallende Aufschläge zeigen Risikobereitschaft.',
   'Veränderung über ca. 3 Monate: −0,8 %-Pkt → Teil-Score ≈ 88, +0,8 → ≈ 12.'],
 'Stablecoin-Kaufkraft (SSR)': ['Stablecoin Supply Ratio: Bitcoin-Marktwert geteilt durch alle Stablecoins, als Oszillator gegen die letzten 200 Tage.',
   'Ist das Verhältnis niedrig, liegt im Vergleich viel Geld in Stablecoins bereit, das in Bitcoin fließen könnte. Hoch heißt: Die Kaufkraft ist schon großteils investiert.',
   '−1,5 σ → Teil-Score ≈ 88, +1,5 σ → ≈ 12.'],
 'ETH/BTC': ['Kurs von Ethereum in Bitcoin, Veränderung über 30 Tage im Vergleich zum letzten Jahr (Binance).',
   'Steigt ETH/BTC, sind Anleger risikofreudiger – meist gut für Altcoins und den Gesamtmarkt. Fällt er stark, flüchtet Geld in Bitcoin.',
   '+1,5 σ → Teil-Score ≈ 88, −1,5 σ → ≈ 12. Für Altcoins meist aussagekräftiger als für Bitcoin.'],
 'TD Sequential': ['Nach Tom DeMark: Gezählt werden Kerzen in Folge, die tiefer schließen als vier Kerzen davor (Kauf-Zählung) bzw. höher (Verkaufs-Zählung).',
   'Eine volle 9 zeigt einen erschöpften Trend; oft folgt eine Gegenbewegung von einigen Kerzen. In sehr starken Trends kann die Zählung aber auch mehrmals hintereinander auslaufen.',
   'Kauf-9 → Teil-Score 95 (klingt über 6 Kerzen ab), Verkaufs-9 → 5; davor steigt der Ausschlag mit der Zählung.'],
 'Choppiness (Seitwärts)': ['Choppiness-Index über 14 Kerzen: Wie viel der Kurs hin und her läuft im Verhältnis zur Netto-Strecke.',
   'Über 61,8 ist der Markt seitwärts, unter 38,2 in einem klaren Trend. Er gibt keine Richtung an.',
   'Zählt nicht im Score. Die Strategien „Phasen“ und „Kombi“ werten Kerzen mit Wert über 61,8 als Seitwärtsphase.'],
 'Volumen-Profil': ['Verteilung des Handelsvolumens auf Preisstufen in den letzten 200 Kerzen: Point of Control (meistgehandelter Preis) und Value Area (Bereich mit 70 % des Volumens).',
   'Preise, an denen viel gehandelt wurde, wirken oft als Unterstützung oder Widerstand. Unter der Value Area ist der Kurs im Vergleich günstig, darüber teuer.',
   '25 % unter der Value Area → Teil-Score 100, 25 % darüber → 0. POC und Grenzen im Kurs-Chart einblendbar.'],
 'STH-MVRV': ['Kurs geteilt durch den durchschnittlichen Einstandspreis der Kurzzeithalter (Coins jünger als 155 Tage, BGeometrics).',
   'Im Bullenmarkt ist der Einstand der Kurzzeithalter oft eine Unterstützung: Fällt der Kurs darunter (Wert unter 1), verkaufen viele mit Verlust – häufig gute Einstiege. Über 1,3 sind sie stark im Gewinn.',
   '0,85 → Teil-Score 100, 1,35 → 0. Kostenlos nur für etwa 4 Jahre, der Backtest ist daher kurz. Einstandslinie im BTC-Chart einblendbar.'],
 'LTH-MVRV': ['Kurs geteilt durch den durchschnittlichen Einstandspreis der Langzeithalter (BGeometrics).',
   'Langzeithalter verkaufen vor allem an Zyklus-Spitzen. Ein niedriger Wert zeigt historisch günstige Phasen, ein sehr hoher eine überhitzte Spitze.',
   '1,3 → Teil-Score 100, 6 → 0 (logarithmisch). Kostenlos nur für etwa 4 Jahre.'],
 'Funding-Rate': ['Die Finanzierungsgebühr, die Inhaber von Bitcoin-Futures (Binance) alle 8 Stunden zahlen. Ist sie positiv, zahlen die Käufer (Long) an die Verkäufer.',
   'Sehr hohe Funding-Rates zeigen, dass viele mit Hebel auf steigende Kurse setzen – das endet oft in einer Liquidationswelle nach unten. Negative Rates zeigen das Gegenteil.',
   '7-Tage-Mittel −0,01 % → 100, +0,05 % → 0. Fehlt, wenn Binance-Futures vom Server aus gesperrt sind.'],
 'Bitcoin/Gold': ['Der Bitcoin-Preis gemessen in Unzen Gold, verglichen mit seinem Durchschnitt des letzten Jahres (Standardabweichungen).',
   'Bitcoin billig im Vergleich zu Gold = relativ günstig, teuer = relativ heiß gelaufen.',
   '−1,5 σ → etwa 90, +1,5 σ → etwa 10.'],
 'BTC-Dominanz': ['Nur für Altcoins: Wie entwickelt sich Bitcoin gegenüber einem Index der größten Altcoins (Näherung für die Bitcoin-Dominanz)?',
   'Steigt die Dominanz, fließt Geld aus Altcoins in Bitcoin – schlecht für Altcoins. Fällt sie, beginnt oft eine „Altcoin-Saison“.',
   'Dominanz deutlich steigend → unter 50, fallend → über 50.'],
 'BTC 200-Wochen-Ø': ['Bitcoin-Kurs geteilt durch seinen 200-Wochen-Durchschnitt (ca. 4 Jahre).',
   'Der 200-Wochen-Durchschnitt war in allen bisherigen Bärenmärkten ungefähr der Boden. Das 4- bis 15-Fache davon lag nahe an Zyklus-Hochs.',
   '1× → 100, 4× → 0 (logarithmisch). Gilt für alle Coins.'],
 'BTC Mayer-Multiple': ['Bitcoin-Kurs geteilt durch seinen 200-Tage-Durchschnitt.',
   'Unter 0,8 war Bitcoin historisch günstig, über 2,4 überhitzt.',
   '0,8 → 100, 2,4 → 0.'],
 'BTC Pi-Cycle': ['Verhältnis des 111-Tage-Durchschnitts zum doppelten 350-Tage-Durchschnitt.',
   'Erreichte der Wert 1 (die Linien kreuzten sich), lag das in früheren Zyklen nur wenige Tage neben dem Zyklus-Hoch. Ob das künftig so bleibt, ist offen.',
   '0,45 → 100, 1,0 → 0.'],
 'Halving-Phase': ['Tage seit dem letzten Bitcoin-Halving (Halbierung der Mining-Belohnung, etwa alle 4 Jahre).',
   'Bisher kamen die Zyklus-Hochs etwa 1–1,5 Jahre nach dem Halving und die Tiefs etwa 2,5 Jahre danach. Das beruht auf nur 3–4 Zyklen – entsprechend vorsichtig zu sehen.',
   'Typische Hoch-Phase → unter 50, typische Tief-Phase → über 50. Nur bereits stattgefundene Halvings zählen.'],
 'Abstand zum Allzeithoch': ['Wie weit liegt der Coin unter seinem bisherigen Höchststand (nur bis zum jeweiligen Tag)?',
   'Bei −70 % bis −85 % lagen viele Coins in früheren Bärenmärkten am Boden. Nahe am Allzeithoch ist der Kurs langfristig teuer – kann aber natürlich weiter steigen.',
   '−85 % → 100, −5 % → 0. Wird aus den Tageskerzen des Coins selbst berechnet.'],
 'Log-Trendkanal': ['Ein langfristiger Trendkanal: Der logarithmierte Kurs wird gegen die logarithmierte Zeit eingepasst (wie das bekannte Bitcoin-„Power-Law“), jeweils nur mit den Daten bis zum Tag.',
   'Liegt der Kurs weit unter der Trendlinie, ist er gemessen an seiner bisherigen Entwicklung günstig, weit darüber teuer.',
   '−1,5 Standardabweichungen → 100, +1,5 → 0. Braucht mindestens ein Jahr Historie.'],
};
const GDOC = {
 Lage: ['Die Lage-Gruppe beantwortet: Wie weit unten oder oben steht der Kurs gerade – im Vergleich zu den letzten Wochen und Monaten?',
   'Zusammen mit der Markt-Gruppe bestimmt sie die Richtung des Scores (Kaufen oder Verkaufen). Sie misst eher den Zustand als den Zeitpunkt: Ein Kurs kann lange „günstig“ bleiben.'],
 Markt: ['Die Markt-Gruppe misst das Umfeld außerhalb des einzelnen Coins: Stimmung (Fear & Greed), Hebel am Futures-Markt (Funding), den Dollar, Bitcoin gegenüber Gold und bei Altcoins die Bitcoin-Dominanz.',
   'Sie fließt mit dem kalibrierten Anteil in die Richtung des Scores ein. Für alle Coins gleich – außer der Dominanz.'],
 Wende: ['Die Wende-Gruppe beantwortet: Gibt es erste Zeichen, dass der Kurs dreht? (MACD, Divergenzen, Erholung vom Tief, Volumen, Zyklen, nahende Kreuzungen.)',
   'Sie bestimmt den Zeitpunkt: Zeigt die Lage „günstig“, aber der Kurs fällt noch, wird das Signal gedämpft („fallendes Messer“). Erst wenn die Wende bestätigt, zählt es voll.'],
 Zyklus: ['Die Langfrist-Gruppe (Bitcoin-Zyklus, Liquidität und langfristige Bewertung des Coins) beantwortet: Ist gerade ein großer Wendepunkt möglich?',
   'Sie bestimmt die Stärke des Ausschlags: Ohne langfristigen Rückenwind bleibt der Score bei normalen Zwischenhochs und -tiefs gemäßigt. Nur wenn auch diese Gruppe extrem in dieselbe Richtung zeigt, geht er bis nahe 0 oder 100 – so sollen die großen Wendepunkte herausstechen.'],
};

const GNAMES = {Lage: 'Lage', Markt: 'Markt', Wende: 'Wende', Zyklus: 'Langfrist & Zyklus'};
// Auf- und Zuklappen merken
document.querySelectorAll('details[data-k]').forEach(d => {
  const v = store('open_' + d.dataset.k); if (v != null) d.open = v === '1';
  d.addEventListener('toggle', () => store('open_' + d.dataset.k, d.open ? '1' : '0'));
});
// Eigene Seite für einen Indikator oder eine Gruppe
let focus = null;
function parseHash(){
  const p = decodeURIComponent(location.hash.slice(1)).split('|');
  return {sym: p[0] || null, kind: p[1] || null, name: p[2] || null};
}
function openFocus(kind, name){
  if (!cur) return;
  history.pushState(null, '', '#' + encodeURIComponent(cur.meta.s + '|' + kind + '|' + name));
  focus = {kind, name}; M = null; $('detail').scrollTop = 0; $('dmain').scrollTop = 0; show(true);
}
$('all').addEventListener('click', e => {
  if (e.target.classList.contains('vis')) { setVis(e.target.dataset.n, e.target.checked); return; }
  if (e.target.closest('label.sw')) return;
  if (e.target.classList.contains('exc')) { const k = e.target.dataset.n; if (e.target.checked) excl.delete(k); else excl.add(k);
    saveExcl(); show(true); return; }
  if (e.target.closest('td.cb, th, input, select, button, .wcell')) return;
  const r = e.target.closest('tr.irow'), g = e.target.closest('tr.grow');
  if (r && !desktop() && !(r.classList.contains('open') && e.target.closest('.lnk'))) { const k = r.dataset.n; iopen.has(k) ? iopen.delete(k) : iopen.add(k); r.classList.toggle('open', iopen.has(k)); return; }
  if (r) openFocus('ind', r.dataset.n); else if (g) openFocus('grp', g.dataset.g);
});
$('ibody').addEventListener('click', e => { if (e.target.closest('a, label')) return; const a = e.target.closest('tr[data-n]'); if (a) openFocus('ind', a.dataset.n); });
$('ibody').addEventListener('change', e => { if (e.target.classList.contains('vis')) setVis(e.target.dataset.n, e.target.checked); });
// ---------------- Kerzenmuster: Auswertung je Muster (dieser Coin, dieser Zeitrahmen)
// Treffer = Kurs 5 Kerzen später in der erwarteten Richtung (neutrale Muster: höher). Lage = Position in der Spanne der 50 Kerzen davor:
// am Tief (unteres Viertel), am Hoch (oberes Viertel), dazwischen.
function cdlStats(ind, T){
  const ev = ind && ind.cdl; if (!ev || !T) return null; const c = T.c, n = c.length, pre = T.pre || 0, NM = D.cdlnames || {}, H = [1, 5, 20];
  const S = {}, base = {up: 0, n: 0};
  for (let j = 5; j + 5 < n; j++) { base.n++; if (c[j + 5][4] > c[j][4]) base.up++; }
  ev.forEach(([i, code, d]) => { const j = i + pre; if (j < 50 || j >= n) return;
    let hi = -Infinity, lo = Infinity; for (let q = j - 50; q < j; q++) { hi = Math.max(hi, c[q][2]); lo = Math.min(lo, c[q][3]); }
    const pos = hi > lo ? (c[j][4] - lo) / (hi - lo) : 0.5, ctx = pos <= 0.25 ? 'tief' : pos >= 0.75 ? 'hoch' : 'mitte';
    const o = (S[code] = S[code] || {d, n: 0, hit: 0, mv: [0, 0, 0], mn: [0, 0, 0], cx: {tief: [0, 0], mitte: [0, 0], hoch: [0, 0]}, last: -1});
    o.last = Math.max(o.last, j);
    if (j + 5 >= n) return; const dd = d || 1;
    const ok = (c[j + 5][4] - c[j][4]) * dd > 0; o.n++; if (ok) o.hit++; o.cx[ctx][0]++; if (ok) o.cx[ctx][1]++;
    H.forEach((h, q) => { if (j + h < n) { o.mv[q] += (c[j + h][4] / c[j][4] - 1) * 100 * dd; o.mn[q]++; } }); });
  const bu = base.n ? base.up / base.n : 0.5;
  return {S, NM, bu, n};
}
function cdlRows(st){ if (!st) return [];
  return Object.entries(st.S).map(([code, o]) => { const nm = (st.NM[code] || [code])[0], bz = o.d > 0 ? st.bu : o.d < 0 ? 1 - st.bu : st.bu;
    return {code, nm, d: o.d, n: o.n, q: o.n ? o.hit / o.n * 100 : null, edge: o.n ? (o.hit / o.n - bz) * 100 : null, mv: o.mv.map((v, k) => o.mn[k] ? v / o.mn[k] : null),
      cx: Object.fromEntries(Object.entries(o.cx).map(([k, v]) => [k, v[0] ? [Math.round(100 * v[1] / v[0]), v[0]] : null])), now: o.last >= st.n - 3}; })
    .sort((a, b) => (b.n >= 10) - (a.n >= 10) || (b.edge ?? -99) - (a.edge ?? -99)); }
function cdlTable(){
  const ind = cur && indCache[cur.meta.f + '_' + ctf], st = cdlStats(ind, G && G.T); if (!st) return '<p class="note">Kerzenmuster werden nach dem nächsten GitHub-Lauf ausgewertet.</p>';
  const rows = cdlRows(st), f = v => v == null ? '–' : (v >= 0 ? '+' : '') + v.toFixed(1).replace('.', ',') + ' %', cx = v => v ? `${v[0]} % <small class="mut">(${v[1]})</small>` : '–';
  const now = rows.filter(r => r.now).map(r => esc(r.nm)).join(', ');
  return `<h5>Kerzenmuster im Detail (${TFL[ctf]}, dieser Coin)</h5>${now ? `<p class="note">Gerade aktiv: <b>${now}</b></p>` : ''}
    <div class="tradew"><table class="mem"><tr class="ih"><th>Muster</th><th class="v">Fälle</th><th class="v">Treffer</th><th class="v">vs. Zufall</th><th class="v">nach 1</th><th class="v">nach 5</th><th class="v">nach 20</th><th class="v">am Tief</th><th class="v">dazwischen</th><th class="v">am Hoch</th><th class="v">alle Coins</th></tr>
    ${rows.map(r => `<tr${r.n < 10 ? ' class="mut"' : ''}><td>${r.d > 0 ? '▲' : r.d < 0 ? '▼' : '•'} ${esc(r.nm)}${r.now ? ' <b>●</b>' : ''}</td><td class="v">${r.n}${r.n < 10 ? '<br><small>zu wenige</small>' : ''}</td><td class="v">${r.q == null ? '–' : Math.round(r.q) + ' %'}</td>
      <td class="v">${r.edge == null ? '–' : `<b class="${r.n < 10 ? '' : r.edge >= 5 ? 'up' : r.edge <= -5 ? 'dn' : ''}">${r.edge >= 0 ? '+' : ''}${Math.round(r.edge)}</b>`}</td><td class="v">${f(r.mv[0])}</td><td class="v">${f(r.mv[1])}</td><td class="v">${f(r.mv[2])}</td><td class="v">${cx(r.cx.tief)}</td><td class="v">${cx(r.cx.mitte)}</td><td class="v">${cx(r.cx.hoch)}</td><td class="v">${(() => { const p = D.patpool && D.patpool.C && D.patpool.C[r.code]; return !p ? '–' : p[3] > 0 ? `<b class="up">zählt</b><br><small>${p[0]}× ${p[2] >= 0 ? '+' : ''}${Math.round(p[2])}</small>` : `raus<br><small>${p[0]}× ${p[2] >= 0 ? '+' : ''}${Math.round(p[2])}</small>`; })()}</td></tr>`).join('')}</table></div>
    <p class="note">▲ Kaufmuster, ▼ Verkaufsmuster, • neutral. Treffer = Kurs 5 Kerzen später in der erwarteten Richtung (neutral: höher); „vs. Zufall“ in Prozentpunkten. „nach h“ = Ø Kursbewegung in erwarteter Richtung. Lage = wo in der Spanne der 50 Kerzen davor das Muster auftrat. Im Score zählen nur Muster, die über alle Coins (Spalte „alle Coins“: Fälle, Punkte über Zufall) mindestens 20 Fälle und 10 Punkte Vorsprung haben – nur mit Fällen aus den Jahren vor der jeweiligen Kerze.</p>`;
}
function cdlText(ind, T){ const st = cdlStats(ind, T); if (!st) return []; const rows = cdlRows(st).filter(r => r.n > 0);
  const f = v => v == null ? '–' : (v >= 0 ? '+' : '') + v.toFixed(1).replace('.', ',') + ' %', cx = v => v ? `${v[0]} % (${v[1]})` : '–';
  const L = ['Muster | Richtung | Fälle | Treffer % | vs. Zufall | nach 1 | nach 5 | nach 20 | am Tief | dazwischen | am Hoch'];
  rows.forEach(r => L.push([r.nm + (r.now ? ' (aktiv)' : ''), r.d > 0 ? 'Kauf' : r.d < 0 ? 'Verkauf' : 'neutral', r.n + (r.n < 10 ? ' zu wenige' : ''), r.q == null ? '–' : Math.round(r.q), r.edge == null ? '–' : (r.edge >= 0 ? '+' : '') + Math.round(r.edge), f(r.mv[0]), f(r.mv[1]), f(r.mv[2]), cx(r.cx.tief), cx(r.cx.mitte), cx(r.cx.hoch)].join(' | ')));
  return L; }
function patTable(pre){
  const rows = Object.entries(D.patnames || {}).filter(([k]) => pre ? k.startsWith(pre) : !k.includes('-')).map(([k, nm]) => { const s0 = (D.patstats[k] || {})[ctf];
    return `<tr><td><b>${esc(k.replace(pre || '', ''))}</b> ${esc(nm)}</td><td class="v">${s0 ? s0[0] : 0}</td><td class="v">${s0 ? `<b class="${s0[1] >= 55 ? 'up' : s0[1] <= 45 ? 'dn' : ''}">${s0[1]} %</b>` : '–'}</td>
      <td class="v">${s0 ? (s0[2] >= 0 ? '+' : '') + String(s0[2]).replace('.', ',') + ' %' : '–'}</td><td class="v">${s0 && s0[3] != null ? s0[3] + ' %' : '–'}</td></tr>`; }).join('');
  return `<h5>Wie gut haben die Muster funktioniert? (alle Coins, ${TFL[ctf]})</h5>
    <table class="mem"><tr class="ih"><th>Muster</th><th class="v">Fälle</th><th class="v">Treffer</th><th class="v">Ø Ergebnis</th><th class="v">Ziel erreicht</th></tr>${rows}</table>
    <p class="note">Treffer = Kurs stand 20 Kerzen nach dem Ausbruch in der erwarteten Richtung. Ø Ergebnis = mittlere Kursbewegung in diese Richtung. Unter 50 % war das Muster schlechter als Zufall.
      Ziel erreicht = wie oft das klassische Kursziel (z. B. Fahnenmast-Länge bei Flaggen, Kopf bis Nackenlinie bei SKS, Tassentiefe bei Tasse mit Henkel) innerhalb von 3 × Musterlänge erreicht wurde.</p>`;
}
function renderFocus(T){
  const b = T.b || [], ws = weightShares(b), K = T['k' + sfx()] || {};
  const sec = (t, x) => x ? `<h5>${t}</h5><p>${x}</p>` : '';
  let html;
  if (focus.kind === 'ind') {
    const x = b.find(r => r[0] === focus.name), d = DOC[focus.name] || [D.info[focus.name] || '', '', ''], g = D.go[focus.name];
    html = `<div class="fh"><h4>${esc(focus.name)}</h4><span class="gtag">${GNAMES[g] || ''}</span></div>
      <div class="grid4">
        <div class="cat">Wert<b>${x ? esc(x[3]) : '–'}</b>${x ? esc(x[4]) : 'hier nicht verfügbar'}</div>
        <div class="cat">Teil-Score<b style="color:${color(x && x[2])}">${x ? sn(x[2]) : '–'}</b>${x ? label(x[2]) : ''}</div>
        <div class="cat">Anteil am Score<b>${x ? (ws[x[0]] || 0).toFixed(1).replace('.', ',') + ' %' : '–'}</b>${TFL[ctf]} · ${esc(D.modes[mode].label)}</div>
      </div>
      <p class="fsrc">${ldot(focus.name)}${leadTxt(focus.name).replace('<br>', ' ')} ·
        Quelle: ${esc(srcOf(focus.name))} · <a href="${linkOf(focus.name)}" target="_blank" rel="noopener">Original-Chart ↗</a></p>
      <label class="chk"><input type="checkbox" class="vis" data-n="${esc(focus.name)}" ${isOv(focus.name) && ovs.has(focus.name) ? 'checked' : ''} ${isOv(focus.name) ? '' : 'disabled'}>
        ${isOv(focus.name) ? 'Linien zusätzlich im Kurs-Chart zeigen' : 'wird als Fenster unter dem Kurs-Chart gezeigt'}</label>
      ${D.young && D.young[focus.name] != null ? `<p class="msg">Noch in der Aufbauphase: ${D.young[focus.name]} von ${D.minHist} Tagen Historie gesammelt. Bis dahin wird er nur angezeigt und zählt nicht im Score – danach bekommt er über die Ereignisstudie automatisch ein Gewicht.</p>` : ''}
      ${x ? mandBox(focus.name) : ''}
      ${sec('Was misst er?', d[0])}${sec('Wie liest man ihn?', d[1])}${sec('So fließt er in den Score ein', d[2])}
      ${focus.name === 'Chartmuster' && D.patstats ? patTable('') : focus.name === 'Muster im RSI' && D.patstats ? patTable('RSI-') : focus.name === 'Kerzenmuster' ? cdlTable() : ''}
      <p class="note">Im Chart: lila Linie = der Indikator selbst, Hintergrund = sein Teil-Score (grün ab ${buyLv()[0]}, rot unter ${sellLv()[0]} – wie die erste Kauf- und Verkaufsstufe).
      Die gestrichelten Linien markieren die echten Hochs und Tiefs – so siehst du, ob er dort ausgeschlagen hat.</p>`;
  } else {
    const g = focus.name, mem = b.filter(r => r[1] === g).sort((p, q) => (ws[q[0]] || 0) - (ws[p[0]] || 0)), d = GDOC[g] || ['', ''];
    const share = mem.reduce((a, r) => a + (ws[r[0]] || 0), 0);
    html = `<div class="fh"><h4>${GNAMES[g]}</h4><span class="gtag">Gruppe · ${mem.length} Indikatoren</span></div>
      <div class="grid4">
        <div class="cat">Gruppen-Score<b style="color:${color(K[g])}">${sn(K[g])}</b>${label(K[g])}</div>
        <div class="cat">Anteil am Score<b>${share.toFixed(0)} %</b>${TFL[ctf]} · ${esc(D.modes[mode].label)}</div>
      </div>
      ${sec('Was macht diese Gruppe?', d[0])}${sec('Welche Rolle spielt sie im Score?', d[1])}
      <h5>Indikatoren dieser Gruppe</h5>
      <table class="mem">${mem.map(r => `<tr data-n="${esc(r[0])}"><td><span class="lnk">${esc(r[0])} ›</span><br><small>${esc(r[4])}</small></td>
        <td class="v">${(ws[r[0]] || 0).toFixed(1).replace('.', ',')} %</td><td class="v"><b style="color:${color(r[2])}">${sn(r[2])}</b></td></tr>`).join('')}</table>
      <p class="note">Im Chart: Verlauf des Gruppen-Scores (grün ab ${buyLv()[0]}, rot unter ${sellLv()[0]}).</p>`;
  }
  $('ibody').innerHTML = html;
}

// ---------------- Detail
function destroy(){ if (G) G.charts.forEach(c => c.chart.remove()); G = null; }
function closeCoin(){ if (desktop() && D.coins.length) { openCoin(D.coins[0].s); return; }
  destroy(); cur = null; $('detail').classList.remove('open'); document.body.style.overflow = ''; }
$('tfc').innerHTML = D.tfs.map(([k, l]) => `<button class="chip" data-t="${k}">${l}</button>`).join('');
$('tfc').addEventListener('click', e => { const b = e.target.closest('.chip'); if (b && !b.disabled) { ctf = b.dataset.t; store('ctf', ctf); view = null; M = null; prOv = null; picSync(); show(); } });
function header(){
  const meta = cur.meta;
  $('dt').textContent = focus ? meta.s + ' · ' + (focus.kind === 'grp' ? GNAMES[focus.name] : focus.name) : landscape() ? meta.s : meta.s + ' · ' + meta.n;
  $('ds').innerHTML = price(toC(meta.p)) + ' <span class="' + (meta.ch >= 0 ? 'up' : 'dn') + '">' + pct(meta.ch) + '</span> · ' + (meta.idx ? 'Index (Marktkap.)' : '#' + meta.r);
}
async function openCoin(sym, f){
  focus = f || null;
  const meta = D.coins.find(x => x.s === sym); if (!meta) return closeCoin();
  destroy(); view = null; M = null; prOv = null; try { picSync(); } catch (e) {}
  $('detail').classList.add('open'); goTab('chart'); $('dmain').scrollTop = 0; $('detail').scrollTop = 0;
  document.body.style.overflow = desktop() ? '' : 'hidden';
  document.querySelectorAll('li.row').forEach(li => li.classList.toggle('sel', li.dataset.s === sym));
  cur = {meta, data: null}; header(); $('src').textContent = meta.src; $('mres').textContent = 'Lade Daten…';
  const id = ++reqId;
  try {
    if (!cache[meta.f]) {
      const r = await fetch('data/' + meta.f + '.json?v=' + encodeURIComponent(D.updated));
      if (!r.ok) throw new Error(r.status);
      cache[meta.f] = await r.json();
    }
  } catch (e) { if (id === reqId) $('mres').textContent = 'Daten konnten nicht geladen werden.'; return; }
  if (id !== reqId) return;
  cur.data = cache[meta.f]; $('mres').textContent = '';
  show();
}
function convT(T){
  if (ccy !== 'EUR' || !FX.length) return T;
  if (!T._eur || T._eurN !== T.c.length || T._eurF !== T.c[0][0]) {
    T._eur = T.c.map(k => { const f = fxAt(k[0]) || 1; return [k[0], k[1] / f, k[2] / f, k[3] / f, k[4] / f]; });
    T._eurN = T.c.length; T._eurF = T.c[0][0];
  }
  return Object.assign({}, T, {c: T._eur});
}
function waitLib(cb, n){ if (window.LightweightCharts) cb(); else if ((n || 0) < 100) setTimeout(() => waitLib(cb, (n || 0) + 1), 100); }
// ---------------- Indikatoren abwählen: Score im Browser neu berechnen (gleiche Formel wie auf dem Server)
let excl = new Set(); try { excl = new Set(JSON.parse(store('excl') || '[]') || []); } catch (e) {}
const saveExcl = () => store('excl', JSON.stringify([...excl]));
// ---------------- Trefferquoten der Indikatoren (im Browser, aus den Teil-Scores)
// Ereignis: Teil-Score tritt in die Kaufzone (≥ Schwelle) bzw. Verkaufszone (≤ 100 − Schwelle) ein – oder, mit „Wende“,
// er dreht dort um 3 Punkte von seinem Extrem zurück. Treffer: Kurs H Kerzen später in der richtigen Richtung.
// Je Indikator und Seite werden Prüfabstand H, Schwelle und Wende gesucht; Marktphase: Trend (ADX ≥ 25) oder seitwärts.
const HIT_H = [5, 10, 20, 50], HIT_THR = [60, 65, 70], HIT_TURN = [0, 1], HIT_CP = 20;
const HIT_CFGS = []; HIT_H.forEach(h => HIT_THR.forEach(th => HIT_TURN.forEach(tu => HIT_CFGS.push({h, th, tu}))));
const cfgTxt = g => `${g.h} K · ${g.tu ? 'Wende ' : ''}${g.th}`;
function hitEvents(s, c, pre, adx, side, g){
  const out = [], n = s.length, up = side === 'b', thr = up ? g.th : 100 - g.th;
  let armed = true, ext = null;
  for (let i = 1; i < n; i++) {
    const v = s[i], v0 = s[i - 1]; if (v == null || v0 == null) continue;
    const inZ = up ? v >= thr : v <= thr;
    let ev = false;
    if (!g.tu) ev = inZ && (up ? v0 < thr : v0 > thr);
    else { if (inZ && armed) { ext = ext == null ? v : up ? Math.max(ext, v) : Math.min(ext, v);
        if (up ? v <= ext - 3 : v >= ext + 3) { ev = true; armed = false; } }
      if (!inZ && (up ? v < 50 : v > 50)) { armed = true; ext = null; } }
    if (!ev) continue;
    const j = i + pre; if (j + g.h >= c.length || j < 0) continue;
    const ok = up ? c[j + g.h][4] > c[j][4] : c[j + g.h][4] < c[j][4];
    out.push([j, j + g.h, ok ? 1 : 0, adx && adx[i] != null && adx[i] >= 25 ? 1 : 0]);     // [Kerze, bekannt ab, Treffer, Trend?]
  }
  return out;
}
const smooth = (h, n) => (h + 1) / (n + 2);
// Alles für einen Zeitrahmen: Ereignisse je Indikator/Seite/Einstellung, Tabellenwerte (Lern/Prüf 70/30) und
// zeitabhängige Gewichte (nur aus Fällen, deren Ergebnis zu dem Zeitpunkt schon feststand)
function hitStats(T, ind){
  if (!ind || !ind.s) return null;
  if (ind._hit && ind._hit.n === T.c.length) return ind._hit;
  const c = T.c, n = c.length, pre = T.pre || 0, adx = ind.x && ind.x.adx, split = Math.floor(n * 0.7);
  const tab = {}, wt = {}, ncp = Math.ceil(n / HIT_CP) + 1;
  // Grundquote je Prüfabstand: wie oft lag der Kurs h Kerzen später höher (Kauf) bzw. tiefer (Verkauf) – über alle Kerzen bzw. im Prüfzeitraum
  const j0 = Math.max(0, pre), baseC = {};
  const baseOf = (h, up) => { const key = h + (up ? 'u' : 'd'); if (baseC[key]) return baseC[key]; let a = 0, an = 0, t = 0, tn = 0;
    for (let j = j0; j + h < n; j++) { const ok = up ? c[j + h][4] > c[j][4] : c[j + h][4] < c[j][4]; a += ok; an++; if (j >= split) { t += ok; tn++; } }
    return baseC[key] = [an ? Math.round(100 * a / an) : null, tn ? Math.round(100 * t / tn) : null]; };
  // Zufalls-Quote zeitabhängig: Anteil der Kerzen bis t, nach denen der Kurs h Kerzen später höher (bzw. tiefer) stand – nur bis t bekannt
  const cumC = {}, cumOf = (h, up) => { const key = h + (up ? 'u' : 'd'); if (cumC[key]) return cumC[key]; const a = new Uint32Array(n + 1);
      for (let j = 0; j < n; j++) a[j + 1] = a[j] + (j >= j0 && j + h < n && (up ? c[j + h][4] > c[j][4] : c[j + h][4] < c[j][4]) ? 1 : 0);
      return cumC[key] = a; },
    baseAt = (h, up, t) => { const e = Math.min(n - h, t - h + 1); if (e - j0 < 20) return null; return cumOf(h, up)[e] / (e - j0); };
  Object.keys(ind.s).forEach(k => {
    if (!D.go || !D.go[k]) return;
    tab[k] = {}; wt[k] = {};
    ['b', 's'].forEach(side => {
      const evs = HIT_CFGS.map(g => hitEvents(ind.s[k], c, pre, adx, side, g));
      // Tabelle: Einstellung im Lernzeitraum wählen, im Prüfzeitraum messen
      let best = -1, bq = -1;
      evs.forEach((E, q) => { const L = E.filter(e => e[1] < split), h = L.reduce((a, e) => a + e[2], 0);
        if (L.length >= 8) { const sc = smooth(h, L.length); if (sc > bq) { bq = sc; best = q; } } });
      if (best < 0) best = HIT_CFGS.findIndex(g => g.h === 20 && g.th === 60 && !g.tu);
      const E = evs[best], P = E.filter(e => e[0] >= split), all = E;
      const rate = A => A.length ? [Math.round(100 * A.reduce((a, e) => a + e[2], 0) / A.length), A.length] : null;
      tab[k][side] = {g: HIT_CFGS[best], test: rate(P), all: rate(all), tr: rate(all.filter(e => e[3])), rg: rate(all.filter(e => !e[3])), base: baseOf(HIT_CFGS[best].h, side === 'b')};
      // Gewichte zeitabhängig: an jedem Prüfpunkt beste Einstellung (bisher) und Quote je Marktphase
      const W = [new Float32Array(ncp), new Float32Array(ncp)];     // [seitwärts, Trend]
      const RT = new Float32Array(ncp), RN = new Uint16Array(ncp);   // beste Quote bisher und Anzahl Fälle (für „Top-Indikatoren“)
      const ED = new Float32Array(ncp).fill(1), EG = new Float32Array(ncp).fill(NaN);   // Aussortieren: Faktor und Vorsprung vor Zufall (Prozentpunkte)
      const cnt = evs.map(() => [0, 0, 0, 0, 0, 0]), ptr = evs.map(() => 0), sorted = evs.map(E2 => E2.slice().sort((a, b) => a[1] - b[1]));
      for (let p = 0; p < ncp; p++) { const t = p * HIT_CP;
        let bi = -1, bs = -1;
        sorted.forEach((E2, q) => { while (ptr[q] < E2.length && E2[ptr[q]][1] <= t) { const e = E2[ptr[q]++], C = cnt[q];
            C[0]++; C[1] += e[2]; C[2 + 2 * e[3]]++; C[3 + 2 * e[3]] += e[2]; }
          if (cnt[q][0] >= 8) { const sc = smooth(cnt[q][1], cnt[q][0]); if (sc > bs) { bs = sc; bi = q; } } });
        if (bi < 0) { W[0][p] = W[1][p] = 0.3; continue; }
        RT[p] = smooth(cnt[bi][1], cnt[bi][0]); RN[p] = Math.min(65535, cnt[bi][0]);
        // Vorsprung vor Zufall: Mittel über alle Einstellungen (nicht nur die beste – sonst sähe fast jeder Indikator gut aus)
        { let se = 0, sn = 0, mx = 0; cnt.forEach((C2, q) => { if (C2[0] < 8) return; const bz = baseAt(HIT_CFGS[q].h, side === 'b', t); if (bz == null) return;
            se += (C2[1] / C2[0] - bz) * C2[0]; sn += C2[0]; mx = Math.max(mx, C2[0]); });
          if (sn) { const eg = se / sn * 100; EG[p] = eg; if (mx >= WEED_N) ED[p] = eg < -WEED_TOL ? WEED_OFF : eg >= 5 ? 1.5 : 1; } }
        // Gewicht wächst quadratisch mit dem Abstand zu 50 %: 55 % → 0,25 · 60 % → 1 · 70 % → 4; wenige Fälle gedämpft
        const C = cnt[bi], wOf = (h, m) => 0.01 + Math.pow(Math.max(0, smooth(h, m) - 0.5) * 10, 2) * Math.sqrt(m / (m + 20));
        const all2 = wOf(C[1], C[0]);
        W[0][p] = C[2] >= 8 ? wOf(C[3], C[2]) : all2; W[1][p] = C[4] >= 8 ? wOf(C[5], C[4]) : all2;
      }
      W.rt = RT; W.rn = RN; W.ed = ED; W.eg = EG; wt[k][side] = W;
    });
  });
  ind._hit = {n, tab, wt, split, adx, pre};
  return ind._hit;
}
// aktuelle (heutige) Gewichte des gewählten Modus je Indikator
function curW(list, m){
  m = m || wmode; const ind = curInd(), H = ind && ind._hit, w = {};
  list.forEach(x => { const k = x[0];
    if (m === 'hit' && H && H.wt[k]) { const a = H.wt[k].b, b = H.wt[k].s, p = a[0].length - 1; w[k] = (a[0][p] + a[1][p] + b[0][p] + b[1][p]) / 4; }
    else { const fb = weightFn0(m, ind, 'b'), fs = weightFn0(m, ind, 's'); w[k] = (fb(k, 0) + fs(k, 0)) / 2; }
    if (weed && m !== 'man') { const q = weedNow(ind, k); if (q) w[k] *= (q.b + q.s) / 2; } });
  return w;
}
// ---------------- Gewichtungs-Modi
// v60: „Schlank“ – nur die Bausteine, die über Tage/Wochen tragen: Zyklus, Zinsen/Liquidität, Stimmung, Trend
const SLIM = new Set(['Abstand SMA 200', 'Bull Market Support Band', 'Kreuz naht', 'Marktstruktur', 'US-Zinsen 10J', 'Dollar-Index (DXY)', 'Fear & Greed', 'SuperTrend',
  'Hochzins-Spreads', 'Halving-Phase', 'Zyklus 4 Jahre', 'MVRV Z-Score', 'Realized Price', 'Netto-Liquidität', 'US-Geldmenge M2', 'Fed-Bilanz', 'BTC Mayer-Multiple',
  'BTC 200-Wochen-Ø', 'Abstand zum Allzeithoch', 'Log-Trendkanal', 'Puell-Multiple', 'STH-MVRV', 'LTH-MVRV']);
const WMODES = {slim: 'Schlank (Zyklus, Makro, Stimmung, Trend)', std: 'Standard', hit: 'Trefferquote', top: 'Top-Indikatoren', piv: 'Wendepunkte', lead: 'Vorlauf', eq: 'Gleich', man: 'Manuell'};
// ---------------- Wendepunkte: große Hochs/Tiefs (Zickzack ≥ pct %) – jeder Punkt ist erst bekannt, wenn der Kurs pct % zurückgelaufen ist
function pivotsOf(c, pct){
  pct = (pct || 20) / 100; const out = []; let dir = 0, hi = 0, lo = 0;
  for (let i = 1; i < c.length; i++) { const p = c[i][4];
    if (dir === 0) { if (p > c[hi][4]) hi = i; if (p < c[lo][4]) lo = i;
      if (p <= c[hi][4] * (1 - pct)) { out.push([hi, 1, i]); dir = -1; lo = i; } else if (p >= c[lo][4] * (1 + pct)) { out.push([lo, -1, i]); dir = 1; hi = i; } }
    else if (dir > 0) { if (p > c[hi][4]) hi = i; else if (p <= c[hi][4] * (1 - pct)) { out.push([hi, 1, i]); dir = -1; lo = i; } }
    else { if (p < c[lo][4]) lo = i; else if (p >= c[lo][4] * (1 + pct)) { out.push([lo, -1, i]); dir = 1; hi = i; } } }
  return out;      // [Kerze, +1 Hoch / −1 Tief, bekannt ab Kerze]
}
function tpThresholds(c, Z, upto, pct){
  const pv = pivotsOf(c, pct || 20).filter(q => q[2] <= upto), lo = [], hi = []; let off = 0, no = 0;
  pv.forEach(([i, typ]) => { let near = null, best = null, bo = 0;
    for (let q = Math.max(0, i - 30); q <= Math.min(upto, i + 10); q++) { const v = Z[q]; if (v == null) continue;
      if (Math.abs(q - i) <= 5) near = near == null ? v : typ < 0 ? Math.max(near, v) : Math.min(near, v);
      if (best == null || (typ < 0 ? v > best : v < best)) { best = v; bo = q - i; } }
    if (near == null) return; (typ < 0 ? lo : hi).push(near); off += bo; no++; });
  if (lo.length < 3 || hi.length < 3) return null;
  const q = (a, p) => { const b = a.slice().sort((x, y) => x - y); return b[Math.min(b.length - 1, Math.floor(p * (b.length - 1)))]; };
  return {bStart: Math.round(Math.min(95, Math.max(55, q(lo, 0.25)))), sStart: Math.round(Math.min(45, Math.max(5, q(hi, 0.75)))), tTurn: off / no < -2 ? 3 : 0};
}
// Trefferquote an Wendepunkten: Teil-Score an einem Tief in der Kaufzone (≥ 60) bzw. an einem Hoch in der Verkaufszone (≤ 40),
// höchstens 5 Kerzen daneben. Zeitabhängig: nur Wendepunkte, die zu dem Zeitpunkt schon bestätigt waren.
function pivStats(T, ind){
  if (!ind || !ind.s) return null;
  if (ind._piv && ind._piv.n === T.c.length) return ind._piv;
  const c = T.c, n = c.length, pre = T.pre || 0, pv = pivotsOf(c, 20), ncp = Math.ceil(n / HIT_CP) + 1, wt = {}, tab = {}, split = Math.floor(n * 0.7);
  const near = (a, j, up) => { let best = null; for (let q = j - 5; q <= j + 5; q++) { const v = a[q - pre]; if (v == null) continue; best = best == null ? v : up ? Math.max(best, v) : Math.min(best, v); } return best; };
  Object.keys(ind.s).forEach(k => { if (!D.go || !D.go[k]) return; const a = ind.s[k]; wt[k] = {}; tab[k] = {};
    [['b', -1, true], ['s', 1, false]].forEach(([side, typ, up]) => {
      const ev = pv.filter(q => q[1] === typ).map(q => { const v = near(a, q[0], up); return v == null ? null : [q[0], q[2], (up ? v >= 60 : v <= 40) ? 1 : 0]; }).filter(Boolean);
      const W = new Float32Array(ncp); let h = 0, m = 0, e = 0; const S = ev.slice().sort((x, y) => x[1] - y[1]);
      for (let p = 0; p < ncp; p++) { while (e < S.length && S[e][1] <= p * HIT_CP) { h += S[e][2]; m++; e++; }
        W[p] = m < 3 ? 0.3 : 0.01 + Math.pow(Math.max(0, smooth(h, m) - 0.4) * 10, 2) * Math.sqrt(m / (m + 6)); }
      wt[k][side] = W; const L = ev.filter(x => x[1] < split), P = ev.filter(x => x[0] >= split);
      tab[k][side] = {all: ev.length ? [Math.round(100 * ev.reduce((s2, x) => s2 + x[2], 0) / ev.length), ev.length] : null,
        test: P.length ? [Math.round(100 * P.reduce((s2, x) => s2 + x[2], 0) / P.length), P.length] : null, learn: L.length ? Math.round(100 * L.reduce((s2, x) => s2 + x[2], 0) / L.length) : null}; }); });
  ind._piv = {n, wt, tab, pv, pre}; return ind._piv;
}
let wmode = store('wmode') || 'std';
// v60: ein Score für Tage und Wochen – Varianten (Kurz/Lang, Gewichtungen) bleiben im Hintergrund, nur auf Wunsch sichtbar
let svar = store('svar') === '1'; document.body.classList.toggle('novar', !svar);
function oneScore(){ if (svar) return; if (mode !== 'long') { mode = 'long'; store('mode', 'long'); }
  try { const b = bestWMode(); if (b && b !== wmode && b !== 'man') { wmode = b; store('wmode', b); } } catch (e) {} }
// Schwache Indikatoren aussortieren: wer bis zu diesem Zeitpunkt (mind. WEED_N Fälle) seltener trifft als Zufall, zählt kaum noch mit;
// wer mindestens 5 Punkte besser ist, zählt 1,5-fach. Getrennt für Kauf- und Verkaufsseite.
var weed = store('weed') === '1';     // seit v49 standardmäßig aus (hat im Bericht v47 meist geschadet)
const WEED_N = 30, WEED_OFF = 0.03, WEED_TOL = 2;     // erst unter −2 Punkten aussortieren (Messrauschen)
function weedFac(ind, k, side, i){ const H = ind && ind._hit; const W = H && H.wt[k] && H.wt[k][side]; if (!W || !W.ed) return 1;
  return W.ed[Math.max(0, Math.min(W.ed.length - 1, Math.floor((i + H.pre) / HIT_CP)))]; }
// heutiger Stand je Indikator: {b: Faktor, s: Faktor, eb, es: Vorsprung in Punkten}
function weedNow(ind, k){ const H = ind && ind._hit; if (!H || !H.wt[k]) return null; const o = {};
  ['b', 's'].forEach(sd => { const W = H.wt[k][sd]; if (!W || !W.ed) { o[sd] = 1; o['e' + sd] = null; return; } const p = W.ed.length - 1; o[sd] = W.ed[p]; o['e' + sd] = isNaN(W.eg[p]) ? null : W.eg[p]; });
  return o; }
let manW = {}; try { manW = JSON.parse(store('manW') || '{}') || {}; } catch (e) {}
const stdW = (k, side) => { const M = D.modes[mode]; const W = side === 's' ? (M.ws || M.w) : (M.wb || M.w); return W[k] ?? 1; };
// Gewichtsfunktion (Indikator, Index im Teil-Score-Array, Seite) für die Neuberechnung im Browser
function weightFn(m, ind, side){
  const f = weightFn0(m, ind, side);
  if (!weed || !ind || !ind._hit || m === 'man') return f;
  return (k, i) => f(k, i) * weedFac(ind, k, side, i);
}
function weightFn0(m, ind, side){
  if (m === 'eq') return () => 1;
  if (m === 'lead') return k => { const d = D.lead && D.lead[k]; return stdW(k, side) * (d == null ? 1 : d > 0 ? 1.6 : d < 0 ? 0.4 : 1); };
  if (m === 'man') return k => manW[k] != null ? manW[k] : stdW(k, side);
  if (m === 'top') { const H = ind && ind._hit; if (!H) return k => stdW(k, side);
    // Top-Indikatoren: nur wer bisher (zu diesem Zeitpunkt) klar über 50 % trifft – mind. 55 % bei mind. 15 Fällen – zählt mit Standard-Gewicht
    return (k, i) => { const W = H.wt[k] && H.wt[k][side]; if (!W || !W.rt) return 0;
      const p = Math.min(W.rt.length - 1, Math.floor((i + H.pre) / HIT_CP)); return W.rn[p] < 15 || W.rt[p] >= 0.55 ? stdW(k, side) : 0; }; }
  if (m === 'piv') { const H = ind && ind._piv; if (!H) return k => stdW(k, side);
    return (k, i) => { const W = H.wt[k] && H.wt[k][side]; if (!W) return 0.02; return W[Math.min(W.length - 1, Math.floor((i + H.pre) / HIT_CP))]; }; }
  if (m === 'hit') { const H = ind && ind._hit; if (!H) return k => stdW(k, side);
    return (k, i) => { const W = H.wt[k] && H.wt[k][side]; if (!W) return 0.02;
      const p = Math.min(W[0].length - 1, Math.floor((i + H.pre) / HIT_CP)), tr = H.adx && H.adx[i] != null && H.adx[i] >= 25 ? 1 : 0;
      return W[tr][p]; }; }
  return k => stdW(k, side);
}
function zTopArr(){
  if (wmode === 'top' || ssrc !== 'T' || !cur || !cur.data) return null;
  const raw = cur.data.tf[ctf], ind = indCache[cur.meta.f + '_' + ctf]; if (!raw || !ind || !ind.s || !ind.x || !raw['z' + sfx()]) return null;
  const key = [raw.c.length, [...excl].join(','), sfx(), mode, weed, patW].join('|'); if (ind._zt && ind._zt.k === key) return ind._zt.z;
  const keep = wmode; let z = null;
  try { wmode = 'top'; hitStats(raw, ind); recompute(raw, ind); z = raw['z' + sfx()].slice(); } catch (e) { z = null; } finally { wmode = keep; recompute(raw, ind); }
  ind._zt = {k: key, z}; return z;
}
function restoreZ(T){ if (T._z0) { Object.assign(T, T._z0); delete T._z0; } }
// Chartmuster nach Berührungen gewichten: Treffen Muster mit dieser Zahl an Berührungen bisher (nur Fälle, deren Ergebnis
// beim Ausbruch schon feststand, ab 10 je Gruppe) mehr als 5 Punkte besser als alle Muster, zählt der Ausschlag 1,5-fach,
// mehr als 5 Punkte schlechter nur halb. Zeigen die Daten keinen Unterschied, bleibt alles gleich.
function patWeightApply(T, ind){
  if (!ind || !ind.s || !ind.pat || !T) return false; const K = 'Chartmuster', A = ind.s[K]; if (!A) return false;
  if (!ind._cm0) ind._cm0 = A.slice();
  if (!patW) { ind.s[K] = ind._cm0; return false; }
  const key = T.c.length + '|' + minTP; if (ind._cmK === key) return ind._cmOn;
  patTP(ind, T); const pre = T.pre || 0, c = T.c, ev = ind.pat.filter(e => e[2]).slice().sort((a, b) => a[0] - b[0]), done = [];
  const a = ind._cm0.slice(); let on = false;
  ev.forEach((e, q) => { const j = e[0] + pre, tb = {}, all = [0, 0];
    done.forEach(o => { if (o.j + 20 < j && o.j + 20 < c.length) { const ok = (c[o.j + 20][4] / c[o.j][4] - 1) * o.d > 0, S = (tb[o.b] = tb[o.b] || [0, 0]); S[0]++; all[0]++; if (ok) { S[1]++; all[1]++; } } });
    const b = tpBucket(e.tp), S = tb[b]; let f = 1;
    if (S && S[0] >= 10 && all[0] >= 20) { const dq = S[1] / S[0] - all[1] / all[0]; f = dq > 0.05 ? 1.5 : dq < -0.05 ? 0.5 : 1; }
    e.tw = f;
    if (f !== 1) { const end = Math.min(a.length - 1, e[0] + 60, q + 1 < ev.length ? ev[q + 1][0] - 1 : Infinity);
      for (let i = Math.max(0, e[0]); i <= end; i++) { const v = a[i]; if (v == null || !isFinite(v)) continue; a[i] = Math.max(0, Math.min(100, 50 + (v - 50) * f)); on = true; } }
    if (j >= 0 && j < c.length) done.push({j, d: e[2], b}); });
  ind.s[K] = a; ind._cmK = key; ind._cmOn = on; return on;
}
function recompute(T, ind){
  restoreZ(T);
  const pw = patWeightApply(T, ind);
  if ((!excl.size && wmode === 'std' && !weed && !pw) || !ind || !ind.s || !ind.x) return;
  const slimOK = k => wmode !== 'slim' || SLIM.has(k);
  if (wmode === 'hit' || wmode === 'top' || weed) hitStats(T, ind);
  if (wmode === 'piv') pivStats(T, ind);
  const pre = T.pre || 0, n = T.c.length, z0 = {};
  const names = Object.keys(ind.s).filter(k => D.go[k] && !excl.has(k) && slimOK(k));
  const L = Math.max(0, ...Object.values(ind.s).map(a => a.length));
  const nan = x => x == null || !isFinite(x);
  const means = Wf => { const g = {};
    if (wmode === 'hit') {   // Trefferquote: keine Gruppen-Anteile – ein gemeinsamer, nach Zuverlässigkeit gewichteter Mittelwert
      const cols = names.filter(k => D.go[k]), out = new Float64Array(L).fill(NaN);
      for (let i = 0; i < L; i++) { let num = 0, den = 0;
        cols.forEach(k => { const v = ind.s[k][i]; if (!nan(v)) { const w = Wf(k, i); num += v * w; den += w; } });
        if (den > 0) out[i] = num / den; }
      ['Lage', 'Wende', 'Markt', 'Zyklus'].forEach(G4 => g[G4] = out); return g; }
    ['Lage', 'Wende', 'Markt', 'Zyklus'].forEach(G4 => { const cols = names.filter(k => D.go[k] === G4), out = new Float64Array(L).fill(NaN);
      for (let i = 0; i < L; i++) { let num = 0, den = 0;
        cols.forEach(k => { const v = ind.s[k][i]; if (!nan(v)) { const w = Wf(k, i); num += v * w; den += w; } });
        if (den > 0) out[i] = num / den; }
      g[G4] = out; });
    return g; };
  const sideBase = (g, i, cfg) => { const lage = g.Lage[i], markt = isNaN(g.Markt[i]) ? lage : g.Markt[i], wende = g.Wende[i];
    if (isNaN(lage)) return NaN;
    const wz = cfg.wz || 0, zy = wz && !isNaN(g.Zyklus[i]) ? g.Zyklus[i] - 50 : 0;
    const d = ((lage - 50) + cfg.wm * (markt - 50) + wz * zy) / (1 + cfg.wm + wz) / 50, turn = isNaN(wende) ? 0 : (wende - 50) / 50;
    return d * Math.min(1, Math.max(0.05, cfg.gb + (1 - cfg.gb) * turn * Math.sign(d))); };
  ['short', 'long'].forEach(md => {
    const sx = md === 'long' ? 'l' : '', key = 'z' + sx; if (!T[key]) return;
    const cal = D.cal.modes[md], cfg = cal.cfg, S = cal.S, a0 = cfg.a0 ?? 0.6, ts = cfg.ts ?? 1;
    const keepMode = mode; mode = md;          // Gewichte des jeweiligen Modus (kurz/lang)
    const wfb = weightFn(wmode, ind, 'b'), wfs = weightFn(wmode, ind, 's'); mode = keepMode;
    const gb = means(wfb), gs = means(wfs);
    const hb = ind.x['hb' + sx], mb = ind.x['mb' + sx], tr = ind.x.tr || [];
    const sc = new Array(n).fill(null);
    for (let i = 30; i < L; i++) {
      let bb = sideBase(gb, i, cfg), bs = sideBase(gs, i, cfg);
      bb = isNaN(bb) ? NaN : Math.max(0, bb); bs = isNaN(bs) ? NaN : Math.min(0, bs);
      if (!isNaN(bs) && (tr[i] ?? 0) > 0) bs *= ts;
      if (isNaN(bb) && isNaN(bs)) continue;
      let base = (isNaN(bb) ? 0 : bb) + (isNaN(bs) ? 0 : bs);
      const ax = ind.x.adx ? ind.x.adx[i] : null, dd = ind.x.dd ? ind.x.dd[i] : 0, bw = ind.x.bwp ? ind.x.bwp[i] : null;
      if (ax != null && Math.sign(base) * dd < 0) base *= 1 - 0.5 * Math.min(1, Math.max(0, (ax - 30) / 20));
      if (bw != null && bw < 0.1) base *= 0.7;
      let f = 1;
      [[cfg.kh, hb], [cfg.km, mb]].forEach(([kk, b]) => { if (b && kk > 0) { const v = b[i]; const a = (nan(v) ? 0 : Math.tanh(3 * v)) * Math.sign(base);
        f *= Math.min(1.6, Math.max(0.25, 1 + 0.6 * kk * a)); } });
      const t = Math.tanh(base * f * S / 0.6 * 0.9);
      const Lz = t >= 0 ? gb.Zyklus[i] : gs.Zyklus[i], Lv = isNaN(Lz) ? 0 : (Lz - 50) / 50;
      const amp = a0 + (1 - a0) * Math.min(1, Math.max(0, Lv * Math.sign(t)));
      const j = i + pre; if (j < n) sc[j] = Math.round(Math.min(100, Math.max(0, 50 + 50 * t * amp)) * 10) / 10;
    }
    z0[key] = T[key]; T[key] = sc;
    const kk = 'k' + sx; z0[kk] = T[kk]; const K = {}, last = L - 1;
    ['Lage', 'Wende', 'Markt', 'Zyklus'].forEach(G4 => { const a = gb[G4][last], b = gs[G4][last];
      K[G4] = isNaN(a) && isNaN(b) ? null : Math.round(isNaN(a) ? b : isNaN(b) ? a : (a + b) / 2); });
    T[kk] = K;
  });
  T._z0 = z0;
}
// ---------------- Indikatoren im Chart: Linien in Kurs-Einheiten direkt im Kurs-Chart, alle anderen als Fenster
let ovs = new Set(); try { ovs = new Set(JSON.parse(store('ovs') || '[]') || []); } catch (e) {}
const isOv = k => { const T = cur && cur.data && cur.data.tf[ctf]; return !!(T && T.ovn && T.ovn.includes(k)); };
const isVis = k => isOv(k) ? ovs.has(k) : panes.includes(k);
const ovActive = T => !!(T && T.ovn && T.ovn.some(k => ovs.has(k)));
function setVis(k, on){
  if (isOv(k)) { on ? ovs.add(k) : ovs.delete(k); store('ovs', JSON.stringify([...ovs])); try { picSync(); } catch (e) {} }
  else { panes = panes.filter(x => x !== k); if (on) panes.push(k); store('panes', JSON.stringify(panes)); }
  show(true);
}
// Piktogramm-Knöpfe über dem Chart: Muster + Trendlinien gemeinsam, Kerzen ↔ Linie
const PAT_OV = ['Chartmuster', 'Unterstützung/Widerstand'];
var prOv = null, measOn = false;
var DRW = {on: false, lines: [], sel: null, p1: null, drag: null, ver: 0, moved: false};
let lineMode = store('line') === '1';
function hint(msg, ms){ let h = $('hint'); if (!h) { h = document.createElement('div'); h.id = 'hint'; document.body.appendChild(h); }
  h.textContent = msg; h.classList.add('on'); clearTimeout(hint.t); hint.t = setTimeout(() => h.classList.remove('on'), ms || 2600); }
const ICON_CANDLE = '<line x1="7" y1="3" x2="7" y2="21" stroke="#22c55e" stroke-width="1.5"/><rect x="4.5" y="7" width="5" height="9" fill="#22c55e"/><line x1="17" y1="3" x2="17" y2="21" stroke="#ef4444" stroke-width="1.5"/><rect x="14.5" y="6" width="5" height="10" fill="#ef4444"/>';
const ICON_LINE = '<polyline points="2,18 7,12 11,15 16,6 22,9" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/>';
let zOver = store('zov') === '1';
$('tgMeas').addEventListener('click', () => { measOn = !measOn; if (measOn && DRW.on) { DRW.on = false; drwBar(); drwRender(); } M = null; drawM(); picSync();
  hint(measOn ? 'Messen: im Chart von Punkt A nach Punkt B ziehen (Finger oder Maus). Nochmal tippen = Messen aus.' : 'Messen aus – 2 Finger im Chart = zoomen, 1 Finger = Fadenkreuz'); });
$('tgAuto').addEventListener('click', () => { prOv = null; picSync(); if (G) { try { G.pc.priceScale('right').applyOptions({autoScale: true}); } catch (e) {} applyView(); } });
$('tgZov').addEventListener('click', () => { zOver = !zOver; store('zov', zOver ? '1' : '0'); picSync();
  hint(zOver ? 'Score liegt über dem Kurs (Skala 0–100 links): rote Spitzen = verkaufen, grüne Täler = kaufen' : 'Score-Linie aus dem Kurs-Chart entfernt'); show(true); });
function picSync(){ $('tgMeas').classList.toggle('on', measOn); $('tgAuto').style.display = prOv ? '' : 'none';
  const on = PAT_OV.every(k => ovs.has(k)); $('tgPat').classList.toggle('on', on); $('tgLine').classList.toggle('on', lineMode); $('tgZov').classList.toggle('on', zOver);
  $('tgDraw').classList.toggle('on', !!DRW.on);
  $('icLine').innerHTML = lineMode ? ICON_LINE : ICON_CANDLE; }
$('tgPat').addEventListener('click', () => { const on = !PAT_OV.every(k => ovs.has(k)); PAT_OV.forEach(k => on ? ovs.add(k) : ovs.delete(k));
  store('ovs', JSON.stringify([...ovs])); picSync(); setTimeout(patBar, 300);
  hint(on ? 'Chartmuster (Kürzel am Ausbruch) und Unterstützungen/Widerstände samt Trendlinien eingeblendet' : 'Chartmuster und Trendlinien ausgeblendet'); show(true); });
$('tgLine').addEventListener('click', () => { lineMode = !lineMode; store('line', lineMode ? '1' : '0'); picSync();
  hint(lineMode ? 'Linien-Chart: Schlusskurs jeder Kerze (gilt für alle Coins)' : 'Kerzen-Chart (gilt für alle Coins)'); show(true); });
picSync();
const OV_COL = ['#e2e8f0', '#38bdf8', '#f472b6', '#facc15', '#4ade80', '#fb923c', '#c084fc', '#2dd4bf'];
function drawOverlays(chart, T, ind, prec){
  if (!ind || !ind.ov || !T.ovn) return '';
  const pre = T.pre || 0; let q = 0, leg = [];
  T.ovn.filter(k => ovs.has(k) && ind.ov[k]).forEach(k => {
    if (k === 'Chartmuster') { leg.push(`<span class="ovc"><span class="ovn"><i style="background:#4ade80"></i><i style="background:#f87171"></i>Chartmuster mit Kursziel (gestrichelt)</span><button class="pbt x" data-a="x" data-n="${esc(k)}" aria-label="ausblenden">✕</button></span>`); return; }
    // v55: Unterstützung/Widerstand als gerade Linien (waagerechte Marken bis zum Bruch, Trendlinien durch zwei Wendepunkte)
    if (k === 'Unterstützung/Widerstand' && ind.srl) { const SC = {W: '#f87171', U: '#4ade80', TW: '#fb923c', TU: '#38bdf8', LU: '#a855f7', LW: '#e879f9', LUp: 'rgba(168,85,247,.55)'};
      const hasProv = ind.srl.some(x => x[4] === 'LUp');
      ind.srl.forEach(([k0, y0, k1, y1, typ]) => { const j0 = k0 + pre, j1 = Math.min(T.c.length - 1, k1 + pre); if (j0 < 0 || j1 <= j0) return;
        const live = typ === 'LUp' ? false : typ[0] === 'L' || k1 + pre >= T.c.length - 1;
        const ls = chart.addLineSeries({color: SC[typ] || '#e2e8f0', lineWidth: typ === 'LUp' ? 2 : typ[0] === 'L' ? 3 : typ[0] === 'T' ? 1.5 : 1, lineStyle: live ? 0 : 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
          priceFormat: {type: 'price', precision: prec, minMove: Math.pow(10, -prec)}});
        ls.setData([{time: T.c[j0][0], value: toC(y0, T.c[j0][0])}, {time: T.c[j1][0], value: toC(y1, T.c[j1][0])}]); });
      leg.push(`<span class="ovc"><span class="ovn"><i style="background:#f87171"></i><i style="background:#4ade80"></i><i style="background:#fb923c"></i><i style="background:#38bdf8"></i><i style="background:#a855f7"></i>Widerstand · Unterstützung · Trendlinien · lange Linien über Jahre (dick, lila; gestrichelt = gebrochen)${hasProv ? ' · blass gestrichelt: vorläufiges Zyklustief (' + esc(cycCount()) + ')' : ''}</span><button class="pbt x" data-a="x" data-n="${esc(k)}" aria-label="ausblenden">✕</button></span>`); return; }
    const cols = [];
    Object.entries(ind.ov[k]).forEach(([lab, arr]) => { const col = OV_COL[q++ % OV_COL.length]; cols.push(col);
      const ls = chart.addLineSeries({color: col, lineWidth: 1.5, lineStyle: /Band|σ|×/.test(lab) ? 2 : 0, priceLineVisible: false, title: lab.length > 14 ? lab.slice(0, 13) + '…' : lab,
        lastValueVisible: true, crosshairMarkerVisible: false, priceFormat: {type: 'price', precision: prec, minMove: Math.pow(10, -prec)}});
      ls.setData(T.c.map((c, j) => { const v = arr[j - pre]; return v == null || j - pre < 0 ? {time: c[0]} : {time: c[0], value: toC(v, c[0])}; })); });
    leg.push(`<span class="ovc"><span class="ovn">${cols.map(c => `<i style="background:${c}"></i>`).join('')}${esc(k)}</span><button class="pbt x" data-a="x" data-n="${esc(k)}" aria-label="ausblenden">✕</button></span>`);
  });
  return leg.join('');
}
// Fensterknöpfe (✕, ▲, ▼) auch per pointerup auslösen – falls ein Chart-Layer den Klick „schluckt“
let pbtT = 0;
$('cwrap').addEventListener('pointerup', e => { const b = e.target.closest('.ph .pbt, .ph0 .pbt, #ph0 .pbt, .ovc .pbt'); if (!b || b.disabled) return;
  pbtT = Date.now(); e.preventDefault(); b.click(); });
$('cwrap').addEventListener('click', e => {
  if (e.isTrusted && Date.now() - pbtT < 600 && e.target.closest('.pbt')) return;   // echter Klick nach pointerup: schon erledigt
  if (e.target.id === 'bzx') { showBZ = false; store('bz', '0'); syncOpts(); zoneToggle('b'); return; }
  if (e.target.id === 'szx') { showSZ = false; store('sz', '0'); syncOpts(); zoneToggle('s'); return; }
  if (e.target.id === 'fcx') { showFC = false; store('fc', '0'); syncOpts(); view = null; show(true); return; }
  const b = e.target.closest('.pbt'); if (!b || b.disabled) return; e.stopPropagation();
  const n = b.dataset.n, a = b.dataset.a;
  if (a === 'x' && n && n.startsWith('__ma_')) { mas = mas.filter(x => x !== n.slice(5)); store('mas', JSON.stringify(mas)); try { syncOpts(); } catch (x) {} show(true); return; }
  if (a === 'x') { if (b.closest('#ph0')) return setVis(n, false);
    panes = panes.filter(x => x !== n); store('panes', JSON.stringify(panes)); show(true); return; }
  const shown = [...document.querySelectorAll('#cwrap .pbt[data-a="x"]')].map(x => x.dataset.n).filter(x => panes.includes(x));
  const k = shown.indexOf(n), other = shown[a === 'up' ? k - 1 : k + 1]; if (other == null) return;
  const i1 = panes.indexOf(n), i2 = panes.indexOf(other); [panes[i1], panes[i2]] = [panes[i2], panes[i1]];
  store('panes', JSON.stringify(panes)); show(true);
});
function srcLine(T){
  const src = cur.data.src || cur.meta.src || '';
  $('srcline').innerHTML = (cur.meta.idx ? `<b>Markt-Index:</b> Summe der Marktkapitalisierung der geladenen Coins ohne Stablecoins, verkettet wie ein echter Index (neue Coins erzeugen keinen Sprung). Ältere Werte mit heutiger Umlaufmenge gerechnet – eine Näherung an TradingViews ${esc(TV_IDX[cur.meta.s] || '')}, das alle Coins und Stablecoins enthält. ` : '') + `Kurs: ${esc(src)}${/Bitstamp|Blockchain|Bitfinex/.test(src) && ['1h', '4h'].includes(ctf) ? ' (ältere Daten nur ab Tageskerzen)' : ''} · <a href="${tvUrl()}" target="_blank" rel="noopener">Original-Chart ↗</a>`;
}
const TV_IDX = {TOTAL2: 'CRYPTOCAP:TOTAL2', TOTAL3: 'CRYPTOCAP:TOTAL3', OTHERS: 'CRYPTOCAP:OTHERS'};
const tvUrl = sym => { sym = sym || cur.meta.s; if (TV_IDX[sym]) return 'https://www.tradingview.com/chart/?symbol=' + encodeURIComponent(TV_IDX[sym]); const src = String(cur && cur.data ? cur.data.src : '').split(' ')[0].toUpperCase();
  const ex = sym === 'BTC' ? 'BITSTAMP:BTCUSD' : (['BINANCE', 'OKX', 'KUCOIN'].includes(src) ? src : 'BINANCE') + ':' + sym + 'USDT';
  return 'https://www.tradingview.com/chart/?symbol=' + encodeURIComponent(ex); };
const LINKS = {
  'Fear & Greed': 'https://alternative.me/crypto/fear-and-greed-index/',
  'Dollar-Index (DXY)': 'https://finance.yahoo.com/quote/DX-Y.NYB/',
  'Bitcoin/Gold': 'https://www.tradingview.com/chart/?symbol=' + encodeURIComponent('BITSTAMP:BTCUSD/TVC:GOLD'),
  'US-Geldmenge M2': 'https://fred.stlouisfed.org/series/M2SL', 'Fed-Bilanz': 'https://fred.stlouisfed.org/series/WALCL',
  'US-Zinsen 10J': 'https://fred.stlouisfed.org/series/DGS10', 'Stablecoin-Menge': 'https://defillama.com/stablecoins',
  'Hash Ribbons': 'https://www.blockchain.com/explorer/charts/hash-rate', 'Puell-Multiple': 'https://www.blockchain.com/explorer/charts/miners-revenue',
  'MVRV Z-Score': 'https://coinmetrics.io/community-network-data/', 'SOPR': 'https://coinmetrics.io/community-network-data/',
  'Börsen-Nettozufluss': 'https://coinmetrics.io/community-network-data/', 'Funding-Rate': 'https://www.coinglass.com/FundingRate',
  'BTC-Dominanz': 'https://www.tradingview.com/chart/?symbol=' + encodeURIComponent('CRYPTOCAP:BTC.D'),
  'Halving-Phase': 'https://www.blockchain.com/explorer/charts/market-price',
  'Top-Trader (Binance)': 'https://www.binance.com/en/futures/funding-history/perpetual/trading-data',
  'Top-Trader (Hyperliquid)': 'https://app.hyperliquid.xyz/leaderboard',
  'COT: Vermögensverwalter': 'https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm',
  'Liquidations-Zonen': 'https://www.coinglass.com/pro/futures/LiquidationHeatMap',
  'OI-Veränderung': 'https://www.binance.com/en/futures/funding-history/perpetual/trading-data',
  'Token-Angebot': 'https://www.coingecko.com/',
};
const linkOf = k => LINKS[k] || (k.startsWith('BTC ') || k === 'Zyklus 4 Jahre' ? tvUrl('BTC') : tvUrl());
const activePanes = () => focus ? [focus.kind === 'ind' ? focus.name : 'Score-Teil ' + focus.name] : panes;
async function loadInd(T){
  if ((!activePanes().length && !excl.size && !ovActive(T) && !hasMand() && SIM.strat !== 'pyra' && wmode === 'std') || !T.ind) return null;
  const key = cur.meta.f + '_' + ctf;
  if (!indCache[key]) {
    try { const r = await fetch('data/ind/' + key + '.json?v=' + encodeURIComponent(D.updated)); indCache[key] = r.ok ? await r.json() : {v: {}}; }
    catch (e) { indCache[key] = {v: {}}; }
  }
  try { patTP(indCache[key], T); } catch (e) {}
  return indCache[key];
}
async function show(keep){
  if (!cur || !cur.data) return;
  try { oneScore(); } catch (e) {}
  if (curTab !== 'chart') chartStale = true;      // Chart ist versteckt – beim Zurückwechseln neu zeichnen (richtige Breite)
  const tfs = cur.data.tf;
  if (!tfs[ctf]) ctf = tfs['4h'] ? '4h' : Object.keys(tfs)[0];
  document.querySelectorAll('#tfc .chip').forEach(b => { b.disabled = !tfs[b.dataset.t]; b.classList.toggle('on', b.dataset.t === ctf); });
  document.querySelectorAll('.mseg button').forEach(b => b.classList.toggle('on', b.dataset.m === mode));
  header();
  const T = tfs[ctf];
  ensureTR();
  setTimeout(() => { if (!focus) optimize(false); }, 1500);
  const ind = await loadInd(T);
  if (!cur || !cur.data || cur.data.tf[ctf] !== T) return;
  recompute(T, ind);
  const Z = zArr(T), hasZ = !!Z, ownZ = !!T['z' + sfx()];
  const s = mode === 'long' ? cur.meta.gl : cur.meta.g, col = color(s);
  $('dsc').innerHTML = `<small style="display:block;font-size:9px;font-weight:600;opacity:.8">Haupt</small>${sn(s)}`;
  $('dsc').style.color = col; $('dsc').style.background = col + '22';
  ['fbox', 'allbox', 'statbox'].forEach(id => $(id).style.display = ownZ && T.b && !focus ? '' : 'none');
  ['trbox', 'simbox', 'expbox', 'dnote', 'tfsbox'].forEach(id => $(id).style.display = focus ? 'none' : '');
  tfsTable(); srcLine(T);
  $('ibox').style.display = focus ? '' : 'none';
  if (focus) renderFocus(T);
  $('noz').style.display = hasZ ? 'none' : '';
  syncOpts();
  if (ownZ && T.b && !focus) details(T);
  explain();
  if (!keep) M = null;
  T._sym = cur.meta.s;
  const Tc = convT(T); if (Tc !== T) Tc._raw = T;
  MCTX = {ind, pre: T.pre || 0, lv: (j, v) => Tc === T || !T.c[j] ? v : v * Tc.c[j][4] / T.c[j][4]};
  destroy();
  waitLib(() => { draw(Tc, ind); simulate(); });
}

function details(T){
  const st = T['st' + sfx()] || {}, H = D.h, k = T['k' + sfx()] || {};
  const b = st.buy;
  $('stat').innerHTML = (b ? `<div class="cat">▲ Kauf-Signale (${b[0]}×)<b style="color:${b[2] >= 50 ? 'var(--buy)' : 'var(--sell)'}">${b[2]} % Treffer</b>
      Ø ${pct(b[1])} nach ${H} Kerzen</div><div class="cat">Abstand zum echten Tief<b>${b[3] == null ? '–' : String(b[3]).replace('.', ',') + ' Kerzen'}</b>im Schnitt (0 = genau am Tief)</div>`
    : '<div class="cat">▲ Kauf-Signale<b>–</b>keine in der Historie</div><div class="cat">Abstand zum Tief<b>–</b></div>');
  $('stat2').innerHTML = [1, 2, 3].map(i => { const v = st['s' + i], lab = ['⅓', '⅔', '3/3'][i - 1];
    return v ? `<div class="cat">▼ ${lab} (${v[0]}×)<b style="color:${v[2] >= 50 ? 'var(--buy)' : 'var(--sell)'}">${v[2]} %</b>Ø ${pct(v[1])}</div>`
      : `<div class="cat">▼ ${lab}<b>–</b>keine</div>`; }).join('');
  const f = T.f || {};
  const cyc = (T.b || []).filter(x => x[0].startsWith('Zyklus '));
  $('filt').innerHTML = (f.htf ? `<div class="cat">Übergeordnet (${TFL[f.htf[0]]})<b style="color:${color(f.htf[1])}">${sn(f.htf[1])}</b>${label(f.htf[1])}</div>` : '<div class="cat">Übergeordnet<b>–</b>nicht vorhanden</div>') +
    `<div class="cat">Gesamtmarkt (Top 20)<b style="color:${color(f.mkt)}">${sn(f.mkt)}</b>${label(f.mkt)}</div>` +
    cyc.map(x => `<div class="cat">${esc(x[0])}<b style="color:${color(x[2])}">${sn(x[2])}</b>${esc(x[4])}</div>`).join('');
  indTable(T);
}
// Ungefährer Anteil jedes Indikators am Score: Lage + Markt bilden die Richtung (≈ 70 %, aufgeteilt nach dem
// kalibrierten Markt-Anteil), die Wende die Bestätigung (≈ 20 %), der Bitcoin-Zyklus den Bonus (≈ 10 %).
function weightShares(list, m, side){
  list = list.filter(x => !excl.has(x[0])); m = m || wmode;
  if (m === 'hit') { const ind = curInd(), H = ind && ind._hit, out = {}; let tot = 0;
    list.filter(x => D.go[x[0]]).forEach(x => { const W = H && H.wt[x[0]]; let v = 0.01;
      if (W) { const sides = side ? [side] : ['b', 's']; v = sides.reduce((a, s2) => { const A = W[s2], p = A[0].length - 1; return a + (A[0][p] + A[1][p]) / 2; }, 0) / sides.length; }
      out[x[0]] = v; tot += v; });
    Object.keys(out).forEach(k => out[k] = tot ? out[k] / tot * 100 : 0); return out; }
  const wm = D.cal.modes[mode].cfg.wm, w = curW(list, m);

  const gf = {Lage: 0.7 / (1 + wm), Markt: 0.7 * wm / (1 + wm), Wende: 0.2, Zyklus: 0.1}, gs = {}, out = {};
  list.forEach(x => gs[x[1]] = (gs[x[1]] || 0) + (w[x[0]] ?? 1));
  let tot = 0;
  list.forEach(x => { const v = (gf[x[1]] || 0) * (w[x[0]] ?? 1) / (gs[x[1]] || 1); out[x[0]] = v; tot += v; });
  Object.keys(out).forEach(k => out[k] = tot ? out[k] / tot * 100 : 0);
  return out;
}
let isort = store('isort') || 'group', idir = store('idir') || 'desc';
// v62: Indikatorliste – Suche und zugeklappte Einträge (auf dem Handy nur Name + Teil-Score, Antippen klappt den Kasten auf)
var isq = '', iopen = new Set();
$('isq').addEventListener('input', e => { isq = e.target.value; if (cur && cur.data) indTable(cur.data.tf[ctf]); });
let wprof = {}; try { wprof = JSON.parse(store('wprof') || '{}') || {}; } catch (e) {}
$('exbar').addEventListener('change', e => {
  if (e.target.id === 'visAll') {
    if (!e.target.checked) { store('visSaved', JSON.stringify({panes, ovs: [...ovs]})); panes = []; ovs = new Set(); }
    else { try { const v = JSON.parse(store('visSaved') || 'null'); if (v) { panes = v.panes || []; ovs = new Set(v.ovs || []); } } catch (x) {} }
    store('panes', JSON.stringify(panes)); store('ovs', JSON.stringify([...ovs])); show(true); return;
  } if (e.target.id === 'exAll' && e.target.checked) { excl.clear(); saveExcl(); show(true); } else if (e.target.id === 'exAll') e.target.checked = true; });
const fmtDays = d => d >= 60 ? Math.round(d / 30) + ' Mon.' : d >= 14 ? Math.round(d / 7) + ' Wo.' : d + ' T';
const leadCls = k => { const d = D.lead && D.lead[k]; return d == null ? '' : d > 0 ? 'lv' : d < 0 ? 'lh' : 'lz'; };
const LTR = {lv: 'V', lz: 'P', lh: 'N'};
const ldot = k => { const c = leadCls(k); return `<i class="ldot ${c}">${LTR[c] || ''}</i>`; };
function leadTxt(k){ const d = D.lead && D.lead[k];
  if (d == null) return '<span class="mut">–</span>';
  return d > 0 ? `<b class="lv">vorlaufend</b><br>~${fmtDays(d)}` : d < 0 ? `<b class="lh">nachlaufend</b><br>~${fmtDays(-d)}` : '<b class="lz">parallel</b>'; }
const LEG = '<span class="leg"><i class="ldot lv">V</i>vorlaufend <i class="ldot lz">P</i>parallel <i class="ldot lh">N</i>nachlaufend</span>';
function srcOf(k){ const s = D.srcs && D.srcs[k]; if (s) return s;
  const src = cur && cur.data ? String(cur.data.src || cur.meta.src).split(' ')[0] : 'Börse';
  return k.startsWith('Zyklus') || k === 'Abstand zum Allzeithoch' || k === 'Log-Trendkanal' || k === 'Wochen-RSI' ? `Tageskurs (${src})` : `Kurs & Volumen (${src})`; }
$('isort').addEventListener('click', e => { const b = e.target.closest('.chip'); if (!b) return; isort = b.dataset.s; store('isort', isort); if (cur && cur.data) indTable(cur.data.tf[ctf]); });
// Trefferquote-Zellen: Prüfzeitraum-Quote der im Lernzeitraum gewählten Einstellung; darunter Einstellung und Marktphasen
function curInd(){ return (G && G.ind) || (cur && indCache[cur.meta.f + '_' + ctf]) || null; }
function hitTab(){ const ind = curInd(); return ind && ind._hit ? ind._hit.tab : null; }
function hitCell(x, side){
  const t = hitTab(), h = t && t[x[0]] && t[x[0]][side];
  if (!h) { const r = x[5]; return side === 'b' && r ? `<td class="v"><b class="${r[0] >= 55 ? 'up' : r[0] <= 45 ? 'dn' : ''}">${r[0]} %</b><br><small class="mut">${r[1]}× · beide Seiten</small></td>` : '<td class="v"><span class="mut">–</span></td>'; }
  const q = h.test || h.all; if (!q) return '<td class="v"><span class="mut">–</span></td>';
  const ph = (a, nm) => a && a[1] >= 5 ? `${nm} ${a[0]}` : '';
  const bz = h.base ? (h.test ? h.base[1] : h.base[0]) : null, ref = bz == null ? 50 : bz;
  return `<td class="v"><b class="${q[1] < 5 ? '' : q[0] >= ref + 5 ? 'up' : q[0] <= ref - 5 ? 'dn' : ''}">${q[0]} %</b>${bz != null ? ` <small class="mut" title="So oft hätte ein zufälliger Zeitpunkt getroffen">Zufall ${bz} %</small>` : ''}<br><small class="mut">${cfgTxt(h.g)}${side === 's' ? '↓' : '↑'}<br>${[ph(h.tr, 'Trend'), ph(h.rg, 'Seitw.')].filter(Boolean).join(' · ')}</small></td>`;
}
function hitVal(x, side){ const t = hitTab(), h = t && t[x[0]] && t[x[0]][side], q = h && (h.test || h.all); return q && q[1] >= 5 ? q[0] : -1; }
function hitN(x, side){ const t = hitTab(), h = t && t[x[0]] && t[x[0]][side]; return h && h.all ? h.all[1] : 0; }
function nCell(x, side){ const t = hitTab(), h = t && t[x[0]] && t[x[0]][side]; if (!h || !h.all) return '<td class="v"><span class="mut">–</span></td>';
  return `<td class="v"><b>${h.all[1]}×</b>${h.test ? `<br><small class="mut">${h.test[1]}× geprüft</small>` : ''}</td>`; }
function hitKey(x){ const t = hitTab(), h = t && t[x[0]];
  if (!h) return x[5] && x[5][1] >= 20 ? x[5][0] : 0;
  const v = ['b', 's'].map(s2 => h[s2] && h[s2].test && h[s2].test[1] >= 10 ? h[s2].test[0] : 0); return Math.max(...v); }
function wmodeBar(){
  $('wmodes').innerHTML = `<span class="lbl">Gewichtung:</span>${Object.entries(WMODES).map(([k, n]) => `<button class="chip sm${wmode === k ? ' on' : ''}" data-w="${k}">${n}</button>`).join('')}`;
  $('wmextra').innerHTML = `<div class="wmrow"><button class="chip sm" data-w="reset">⟲ Grundeinstellung</button><button class="chip sm" data-w="best">★ Beste laut Rangliste</button><button class="chip sm${svar ? ' on' : ''}" data-w="svar">Score-Varianten ${svar ? 'ausblenden' : 'zeigen'}</button>
    <label class="mut" style="margin-left:6px;white-space:nowrap"><input type="checkbox" id="weedCb"${weed ? ' checked' : ''}> Schwache Indikatoren aussortieren</label></div>
    <details class="wpd"><summary>Profile speichern / laden</summary><span class="wprof"><select id="wpSel"><option value="">Profil laden …</option>${Object.keys(wprof).map(n2 => `<option value="${esc(n2)}">${esc(n2)}</option>`).join('')}</select>
      <input id="wpName" placeholder="Name" maxlength="24"><button class="chip sm" data-w="psave">Profil speichern</button>${Object.keys(wprof).length ? '<button class="chip sm" data-w="pdel">Profil löschen</button>' : ''}</span></details>
    <div class="mut">${{std: 'Standard: Gewichte aus der wöchentlichen Kalibrierung.',
      hit: 'Trefferquote: ohne feste Gruppen-Anteile – jeder Indikator zählt nur nach seiner eigenen Zuverlässigkeit, Kauf und Verkauf getrennt (K/V unter dem Gewicht), im Trend bzw. seitwärts mit der jeweiligen Quote. Gewicht wächst quadratisch mit dem Abstand zu 50 % (55 % → wenig, 60 % → deutlich, 70 % → das Vierfache); unter 50 % zählt er praktisch nicht, wenige Fälle werden gedämpft. Zu jedem Zeitpunkt nur aus Fällen, deren Ergebnis da schon feststand (ehrlicher Backtest).',
      lead: 'Vorlauf: vorlaufende Indikatoren zählen 1,6-fach, nachlaufende 0,4-fach (Basis: Standard).', eq: 'Gleich: jeder Indikator zählt in seiner Gruppe gleich viel.',
      top: 'Top-Indikatoren: Es zählen nur Indikatoren, deren Trefferquote bis zum jeweiligen Zeitpunkt klar über 50 % lag (mind. 55 %) – mit ihrem Standard-Gewicht; die übrigen bekommen 0 %. Solange ein Indikator noch keine 15 Fälle hat, zählt er normal. Ohne Rückblick gerechnet, geprüft wird in der Rangliste.',
      piv: 'Wendepunkte: Gewicht nach der Treffsicherheit an großen Hochs und Tiefs (Kurswende ≥ 20 %): Lag der Teil-Score an einem Tief in der Kaufzone bzw. an einem Hoch in der Verkaufszone? Nur Wendepunkte, die zum jeweiligen Zeitpunkt schon bestätigt waren.',
      man: 'Manuell: Anteil in der Spalte „Gewicht“ eintippen, die übrigen passen sich an. „Grundeinstellung“ = wieder Standard.'}[wmode]}
      ${wmode !== 'std' ? ' Gilt für den Zeitrahmen-Score (Quelle „Zeitrahmen“); Liste und Gesamt-Score bleiben beim Standard.' : ''}
      Unter jedem Gewicht steht die Empfehlung aus der Gewichtung, die in der Rangliste am besten abschnitt.</div>`;
}
$('all').addEventListener('click', e => { const h = e.target.closest('th[data-sk]'); if (!h) return; const k = h.dataset.sk;
  if (isort === k) idir = idir === 'asc' ? 'desc' : 'asc'; else { isort = k; idir = k === 'name' ? 'asc' : 'desc'; }
  store('isort', isort); store('idir', idir); indTable(cur.data.tf[ctf]); });
const wmClick = e => { const b = e.target.closest('[data-w]'); if (!b) return;
  if (b.dataset.w === 'reset') { manW = {}; store('manW', '{}'); wmode = 'std'; store('wmode', 'std'); hint('Gewichtung auf Grundeinstellung (Standard) zurückgesetzt'); }
  else if (b.dataset.w === 'best') { const m = bestWMode(); if (!m) { hint('Noch keine Rangliste für diesen Coin/Zeitrahmen – sie wird gerade berechnet, dann nochmal tippen.'); renderRank(); return; }
    wmode = m; store('wmode', m); hint(`Beste Gewichtung laut Rangliste: ${WMODES[m]}`); }
  else if (b.dataset.w === 'svar') { svar = !svar; store('svar', svar ? '1' : '0'); document.body.classList.toggle('novar', !svar);
    hint(svar ? 'Alle Gewichtungs-Varianten sichtbar.' : 'Nur noch ein Score: Tage/Wochen mit der besten Gewichtung laut Rangliste.'); }
  else if (b.dataset.w === 'psave') { const nm = ($('wpName').value || '').trim(); if (!nm) { hint('Bitte einen Namen für das Profil eingeben.'); return; }
    const list = cur.data.tf[ctf].b.filter(x => !excl.has(x[0])); wprof[nm] = wmode === 'man' && Object.keys(manW).length ? Object.assign({}, manW) : curW(list);
    store('wprof', JSON.stringify(wprof)); hint(`Profil „${nm}“ gespeichert`); }
  else if (b.dataset.w === 'pdel') { const nm = $('wpSel').value || ($('wpName').value || '').trim(); if (!wprof[nm]) { hint('Erst ein Profil in der Liste wählen.'); return; }
    delete wprof[nm]; store('wprof', JSON.stringify(wprof)); hint(`Profil „${nm}“ gelöscht`); }
  else { wmode = b.dataset.w; store('wmode', wmode); if (wmode !== 'std' && ssrc !== 'T') hint('Hinweis: Die Gewichtung wirkt auf den Zeitrahmen-Score – Quelle „Zeitrahmen“ wählen, um sie in Signalen und Simulation zu sehen.'); }
  show(true); };
$('wmodes').addEventListener('click', wmClick); $('wmextra').addEventListener('click', wmClick);
$('wmextra').addEventListener('change', e => { if (e.target.id === 'weedCb') { weed = e.target.checked; store('weed', weed ? '1' : '0');
    hint(weed ? 'Schwache Indikatoren werden aussortiert (mehr als 2 Punkte unter Zufall → zählen nicht mit, deutlich besser → 1,5-fach).' : 'Alle Indikatoren zählen wieder normal.'); show(true); return; }
  if (e.target.id !== 'wpSel' || !e.target.value) return; const nm = e.target.value;
  manW = Object.assign({}, wprof[nm]); store('manW', JSON.stringify(manW)); wmode = 'man'; store('wmode', 'man'); hint(`Profil „${nm}“ geladen`); show(true); });
function bestWMode(){ let o = null; try { o = getJ(rank1KeyFor('std')) || getJ(rank1Key()); } catch (e) {}
  if (!o || !o.modes || !o.modes.length) return null; return o.modes.slice().sort((a, b) => b.oos - a.oos)[0].m; }
$('all').addEventListener('change', e => { const el = e.target; if (!el.classList.contains('manw')) return;
  const T = cur.data.tf[ctf], list = T.b.filter(x => !excl.has(x[0])), k = el.dataset.n, x = list.find(y => y[0] === k); if (!x) return;
  // Eintippen in einem anderen Modus: dessen Gewichte als Ausgangspunkt übernehmen und auf „Manuell“ wechseln
  if (wmode !== 'man') { manW = curW(list); wmode = 'man'; store('wmode', 'man'); hint('Auf „Manuell“ umgeschaltet – Ausgangspunkt sind die bisherigen Gewichte.'); }
  list.forEach(y => { if (manW[y[0]] == null) manW[y[0]] = (stdW(y[0], 'b') + stdW(y[0], 's')) / 2; });
  const wm = D.cal.modes[mode].cfg.wm, gf = {Lage: 0.7 / (1 + wm), Markt: 0.7 * wm / (1 + wm), Wende: 0.2, Zyklus: 0.1};
  const groups = [...new Set(list.map(y => y[1]))], tot = groups.reduce((a, g) => a + (gf[g] || 0), 0);
  if (!(gf[x[1]] > 0)) { hint(`Die Gruppe ${GNAMES[x[1]] || x[1]} zählt im aktuellen Modus nicht (laut Kalibrierung) – ihr Gewicht lässt sich hier nicht erhöhen.`, 4000); show(true); return; }
  const A = Math.min(0.95, Math.max(0, (+el.value || 0) / 100 * tot / (gf[x[1]] || 1)));
  const So = list.filter(y => y[1] === x[1] && y[0] !== k).reduce((a, y) => a + manW[y[0]], 0);
  if (So <= 0) { hint('Einziger Indikator seiner Gruppe – sein Anteil ergibt sich aus der Gruppe.'); return; }
  manW[k] = A * So / (1 - A); store('manW', JSON.stringify(manW));
  const maxP = (gf[x[1]] || 0) / tot * 100;
  if ((+el.value || 0) > maxP * 0.95) hint(`Höchstens etwa ${Math.round(maxP)} % möglich – so viel trägt die Gruppe ${GNAMES[x[1]]} insgesamt.`);
  show(true); });
// Kennzeichnung für „Schwache Indikatoren aussortieren“ (Stand heute)
function weedTag(ind, k){
  if (!weed || !ind || !ind._hit) return null; const q = weedNow(ind, k); if (!q) return null;
  const f = v => v == null ? '–' : (v > 0 ? '+' : '') + v.toFixed(0), tip = `Vorsprung vor Zufall: Kauf ${f(q.eb)} Pkt., Verkauf ${f(q.es)} Pkt.`;
  const ob = q.b <= WEED_OFF, os = q.s <= WEED_OFF;
  if (ob && os) return {out: true, txt: 'aussortiert', tip};
  if (ob || os) return {out: false, txt: ob ? 'Kauf aussortiert' : 'Verkauf aussortiert', tip, half: true};
  if (q.b > 1 || q.s > 1) return {out: false, txt: 'verstärkt', tip};
  return null;
}
function indTable(T){
  if (!T || !T.b) return;
  wmodeBar();
  // Trefferquoten brauchen die Teil-Scores: einmal nachladen und die Tabelle neu zeichnen
  if (T.ind && cur) { const key = cur.meta.f + '_' + ctf, I = indCache[key];
    if (!I) ensureInd(T).then(() => { if (cur && cur.data.tf[ctf] === T) { const J = indCache[key]; if (J) { hitStats(T, J); if (G) G.ind = G.ind || J; indTable(T); } } });
    else if (!I._hit) { hitStats(T, I); if (G && !G.ind) G.ind = I; } }
  document.querySelectorAll('#isort .chip').forEach(b => b.classList.toggle('on', b.dataset.s === isort));
  const G4 = ['Lage', 'Markt', 'Wende', 'Zyklus'], K = T['k' + sfx()] || {};
  const ws = weightShares(T.b), cnt = g => T.b.filter(x => x[1] === g).length;
  // Empfehlung: Gewichtung, die in der Rangliste am besten abschnitt (sonst Trefferquote)
  const recM = bestWMode() || 'hit', recW = weightShares(T.b, recM), wsB = wmode === 'hit' ? weightShares(T.b, 'hit', 'b') : null, wsS = wmode === 'hit' ? weightShares(T.b, 'hit', 's') : null;
  $('allsum').textContent = `Alle Indikatoren (${T.b.length})`;
  const th = (k, txt, tip) => `<th class="v sortable${isort === k ? ' on' : ''}" data-sk="${k}"${tip ? ` title="${tip}"` : ''}>${txt}<span class="sarr">${isort === k ? (idir === 'asc' ? '▲' : '▼') : '▲▼'}</span></th>`;
  const head = `<tr class="ih"><th title="zählt im Score">Aktiv</th><th title="im Chart anzeigen">Chart</th>${th('name', 'Indikator').replace('class="v ', 'class="')}${th('score', 'Score')}${th('weight', 'Gewicht')}${th('lead', 'Vorlauf')}${th('hb', 'Treffer Kauf', 'Quote im Prüfzeitraum (letzte 30 %)')}${th('nb', 'Anzahl Kauf', 'so oft gab der Indikator ein Kaufsignal (ganze Historie)')}${th('hs', 'Treffer Verk.', 'Quote im Prüfzeitraum (letzte 30 %)')}${th('ns', 'Anzahl Verk.', 'so oft gab der Indikator ein Verkaufssignal')}<th class="v">Wert</th><th>Quelle</th></tr>`;
  const Iw = cur && indCache[cur.meta.f + '_' + ctf];
  const row = x => { const off = excl.has(x[0]), wd = weedTag(Iw, x[0]);
    return `<tr class="irow${off ? ' off' : ''}${wd && wd.out ? ' weeded' : ''}" data-n="${esc(x[0])}"><td class="cb"><input type="checkbox" class="exc" data-n="${esc(x[0])}" ${off ? '' : 'checked'}></td>
     <td class="cb"><label class="sw" title="${isOv(x[0]) ? 'im Kurs-Chart' : 'als Fenster unter dem Chart'}"><input type="checkbox" class="vis" data-n="${esc(x[0])}" ${isVis(x[0]) ? 'checked' : ''}><span></span></label>${isOv(x[0]) ? '<small class="ovt">Kurs</small>' : ''}</td>
     <td>${ldot(x[0])}<span class="lnk">${esc(x[0])} ›</span>${isort !== 'group' ? ` <small class="gtag">${GNAMES[x[1]]}</small>` : ''}${wd ? ` <small class="wdtag${wd.txt === 'verstärkt' ? ' up' : ''}" title="${esc(wd.tip)}">${wd.txt}</small>` : ''}<br><span class="idesc" style="color:var(--mut);font-size:11px">${esc(x[4])}</span></td>
     <td class="v"><span class="mini"><i style="width:${100 - x[2]}%;background:${color(x[2])}"></i></span> <b style="color:${color(x[2])}">${sn(x[2])}</b></td>
     <td class="v">${(D.filters || []).includes(x[0]) ? '<span class="mut">Filter</span>' : off ? 'aus' : D.go && D.go[x[0]] ? `<div class="wcell"><input type="number" inputmode="decimal" class="manw${wmode === 'man' ? ' on' : ''}" data-n="${esc(x[0])}" min="0" max="60" step="0.5" value="${(ws[x[0]] || 0).toFixed(1)}"> %${wsB ? `<small class="mut">K ${(wsB[x[0]] || 0).toFixed(1).replace('.', ',')} · V ${(wsS[x[0]] || 0).toFixed(1).replace('.', ',')}</small>` : ''}<small class="rec3">empf. ${(recW[x[0]] || 0).toFixed(1).replace('.', ',')} %${recM !== wmode ? ' (' + WMODES[recM] + ')' : ''}</small></div>` : D.young && D.young[x[0]] != null ? `<span class="mut" title="zählt erst ab ${D.minHist} Tagen Historie">0 %<br>${D.young[x[0]]}/${D.minHist} T</span>` : (ws[x[0]] || 0).toFixed(1).replace('.', ',') + ' %'}</td>
     <td class="v ld">${leadTxt(x[0])}</td>${hitCell(x, 'b')}${nCell(x, 'b')}${hitCell(x, 's')}${nCell(x, 's')}<td class="v">${esc(x[3])}</td><td class="srcc">${esc(srcOf(x[0]))}</td></tr>`; };
  let html = head;
  // v62: Suche über Name, Gruppe, Kurzbeschreibung und Erklärung
  const Q = (isq || '').trim().toLowerCase(), hitQ = x => !Q || [x[0], GNAMES[x[1]] || '', x[4] || '', D.info[x[0]] || '', ...((DOC[x[0]] || []).map(String))].join(' ').toLowerCase().includes(Q);
  const T0 = T; T = Object.assign({}, T, {b: T.b.filter(hitQ)});
  if (Q && !T.b.length) html += `<tr><td colspan="12" class="full mut">Kein Indikator passt zu „${esc(isq)}“.</td></tr>`;
  if (isort === 'group') html += G4.filter(cnt).map(g => `<tr class="grow" data-g="${g}"><td colspan="12" class="gh"><span class="lnk">${GNAMES[g]} (${cnt(g)}) ›</span>
      <span class="gs">&nbsp; ${(T.b.filter(x => x[1] === g).reduce((a, x) => a + (ws[x[0]] || 0), 0)).toFixed(0)} % · Score <b style="color:${color(K[g])}">${sn(K[g])}</b></span></td></tr>` + T.b.filter(x => x[1] === g).map(row).join('')).join('');
  else { const key = x => isort === 'weight' ? (ws[x[0]] || 0) : isort === 'lead' ? (D.lead[x[0]] ?? 0) : isort === 'hit' ? hitKey(x)
      : isort === 'hb' ? hitVal(x, 'b') : isort === 'hs' ? hitVal(x, 's') : isort === 'nb' ? hitN(x, 'b') : isort === 'ns' ? hitN(x, 's') : isort === 'name' ? x[0].toLowerCase() : 100 - x[2];
    const sg = idir === 'asc' ? 1 : -1;
    html += [...T.b].sort((a, b) => { const p = key(a), q = key(b); return (p < q ? -1 : p > q ? 1 : 0) * sg; }).map(row).join(''); }
  $('all').innerHTML = html; cardify($('all')); T = T0;
  $('all').querySelectorAll('tr.irow').forEach(r => r.classList.toggle('open', iopen.has(r.dataset.n)));
  const anyVis = panes.length > 0 || [...ovs].length > 0;
  $('exbar').innerHTML = LEG + `<label class="chk bigsw"><span class="sw big"><input type="checkbox" id="visAll" ${anyVis ? 'checked' : ''}><span></span></span> Indikatoren im Chart ${anyVis ? '(alle ausblenden)' : store('visSaved') ? '(letzte Auswahl zurückholen)' : ''}</label>`
    + `<span class="mut" style="flex-basis:100%">Häkchen „Aktiv“ = zählt im Score · Schalter „Chart“ = im Chart zeigen (mit „Kurs“ markierte direkt im Kurs-Chart, alle anderen als Fenster darunter)</span><label class="chk"><input type="checkbox" id="exAll" ${excl.size ? '' : 'checked'}> Alle Indikatoren einschalten</label>
    <span class="mut">${excl.size ? `${excl.size} abgewählt – Score-Kurve, Signale und Simulation dieses Coins werden im Browser neu berechnet (Zeitrahmen-Score; Liste und Gesamt-Score bleiben unverändert).` : ''}</span>`;
  $('allnote').textContent = 'Treffer Kauf/Verkauf = wie oft der Kurs nach einem Signal des Indikators in die richtige Richtung lief (50 % = Zufall). Je Indikator und Seite werden im Lernzeitraum (erste 70 %) Prüfabstand (5–50 Kerzen), Schwelle (60/65/70 bzw. 40/35/30) und „Wende“ (Signal erst beim Umdrehen in der Zone) gewählt; die große Zahl ist die Quote damit im Prüfzeitraum (letzte 30 %), darunter die Einstellung und die Quoten im Trend bzw. seitwärts (ADX ≥ 25 = Trend). Gewicht = ungefährer Anteil am Score: Lage und Markt bilden die Richtung (zusammen etwa 70 %), die Wende den Zeitpunkt (etwa 20 %), die Langfrist-Gruppe die Stärke des Ausschlags (etwa 10 %); innerhalb jeder Gruppe nach den kalibrierten Gewichten verteilt. Score: 100 = spricht für Kaufen, 0 = für Verkaufen. Tippe auf eine Zeile für Chart und Erklärung.' + (weed ? ' „Schwache aussortieren“ ist an: Wer bis zum jeweiligen Zeitpunkt (ab 30 Fällen) mehr als 2 Punkte seltener trifft als Zufall, zählt kaum noch mit (grau); wer mindestens 5 Punkte besser ist, zählt 1,5-fach (grün). Gerechnet wird nur mit dem, was damals bekannt war.' : '');
}

// ---------------- Charts: Kurs, Score und gewählte Indikatoren untereinander
// Schalter im Zyklen-Fenster: drei Einzelwellen und ihr Durchschnitt
// Feste Zyklen: 4 Jahre, 1 Jahr, 60 Tage, 20 Tage – jede Welle normiert auf −1 (Tief) … +1 (Hoch)
const CYC_COL = {'Zyklus 4 Jahre': '#f59e0b', 'Zyklus 1 Jahr': '#38bdf8', 'Zyklus 60 Tage': '#f472b6', 'Zyklus 20 Tage': '#4ade80'};
const CYC_SH = {'Zyklus 4 Jahre': '4 J', 'Zyklus 1 Jahr': '1 J', 'Zyklus 60 Tage': '60 T', 'Zyklus 20 Tage': '20 T'};
let cyt = {avg: true}; try { cyt = Object.assign({avg: true}, JSON.parse(store('cyt2') || '{}')); } catch (e) {}
const cycOn = n => cyt[n] !== false;
// nur Wellen, die im Zeitrahmen sichtbar sind (mindestens 4 Kerzen je Welle)
const cycFits = () => ((cur && cur.data && cur.data.cyc) || []).filter(f => f.P * 86400 >= 4 * SEC[ctf]);
const wave = (t, f) => { const a = 2 * Math.PI * ((t - f.t0) / 86400) / f.P; return f.a * Math.sin(a) + f.b * Math.cos(a); };
function cycAvg(t){ let s = 0, w = 0; cycFits().forEach(f => { if (cycOn(f.n)) { s += f.amp * wave(t, f); w += f.amp; } }); return w ? s / w : null; }
function cycBar(){
  const fs = cycFits(); if (!fs.length) return '';
  return `<div class="cycbar">${fs.map(f => `<button class="cyb${cycOn(f.n) ? ' on' : ''}" data-z="${esc(f.n)}" style="--c:${CYC_COL[f.n]}">${CYC_SH[f.n]}</button>`).join('')}
    <button class="cyb${cyt.avg ? ' on' : ''}" data-z="avg" style="--c:#a78bfa">Ø</button></div>`;
}
document.addEventListener('click', e => { const b = e.target.closest('.cyb'); if (!b) return;
  const k = b.dataset.z; cyt[k] = k === 'avg' ? !cyt.avg : !cycOn(k); store('cyt2', JSON.stringify(cyt)); show(true); });
// Score-Kurve dreifarbig: grün oberhalb, rot unterhalb der einstellbaren Grenzen, dazwischen grau
function triScore(chart, data, o){
  const base = {priceScaleId: o.scale || 'right', priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
    autoscaleInfoProvider: () => ({priceRange: {minValue: 0, maxValue: 100}})};
  const none = 'rgba(0,0,0,0)';
  const grey = chart.addLineSeries(Object.assign({}, base, {color: o.grey || '#6b7280', lineWidth: o.w,
    lastValueVisible: !!o.last, crosshairMarkerVisible: !!o.last, priceFormat: {type: 'price', precision: 0, minMove: 1}}));
  // umgedreht: grün unten (Kaufzone), rot oben (Verkaufszone)
  const green = chart.addBaselineSeries(Object.assign({}, base, {baseValue: {type: 'price', price: 100 - (buyLv()[0] ?? 70)}, lineWidth: o.w,
    bottomLineColor: '#22c55e', bottomFillColor1: 'rgba(34,197,94,.03)', bottomFillColor2: `rgba(34,197,94,${o.a})`,
    topLineColor: none, topFillColor1: none, topFillColor2: none}));
  const red = chart.addBaselineSeries(Object.assign({}, base, {baseValue: {type: 'price', price: 100 - (sellLv()[0] ?? 30)}, lineWidth: o.w,
    bottomLineColor: none, bottomFillColor1: none, bottomFillColor2: none,
    topLineColor: '#ef4444', topFillColor1: `rgba(239,68,68,${o.a})`, topFillColor2: 'rgba(239,68,68,.03)'}));
  const dd = data.map(p => p.value == null ? p : {time: p.time, value: 100 - p.value});
  [grey, green, red].forEach(sr => sr.setData(dd));
  return grey;
}
const PHH = 30;   // Höhe der Kopfzeile über jedem Fenster
function heights(k, hasZ){
  if (desktop()) {
    const zh = hasZ ? 170 : 0, ph = 120;
    return {price: Math.max(340, window.innerHeight - 300 - zh - ph * k), score: zh, pane: ph};
  }
  if (landscape()) {
    const box = $('cwrap').getBoundingClientRect(), top = Math.max(0, box.top - $('dmain').getBoundingClientRect().top);
    const total = Math.max(220, window.innerHeight - top - AXH() - 4 - PHH * (k + (hasZ ? 1 : 0)));
    const zh = hasZ ? Math.max(56, Math.round(total * 0.2)) : 0, ph = k ? Math.max(46, Math.round(total * 0.13)) : 0;
    return {price: Math.max(110, total - zh - ph * k), score: zh, pane: ph};
  }
  return {price: 320, score: hasZ ? 150 : 0, pane: 105};
}
function draw(T, ind){
  const L = window.LightweightCharts, Z = zArr(T), hasZ = !!Z, pre = T.pre || 0;
  const wrap = $('cwrap');
  const list = [{kind: 'price'}];
  if (hasZ && zWin) list.push({kind: 'score'}); else if (hasZ && simOn) list.push({kind: 'vs', name: 'Vorsprung gegen Halten'});
  const low = list.length > 1;
  activePanes().forEach(name => { if (name === 'Zyklen' ? cycFits().length : ind && ind.v && ind.v[name]) list.push({kind: 'ind', name}); });
  const H = heights(list.length - 1 - (low ? 1 : 0), low);
  if (focus) { H.pane = Math.max(H.pane, desktop() ? 260 : landscape() ? H.pane : 210); if (!landscape()) H.price = Math.min(H.price, 260); }
  const ovList = (T.ovn || []).filter(k => ovs.has(k) && ind && ind.ov && ind.ov[k]);
  const indNames = list.filter(p => p.kind === 'ind').map(p => p.name);
  wrap.innerHTML = list.map((p, i) => {
    const h = (p.kind === 'price' ? H.price : p.kind === 'score' || p.kind === 'vs' ? H.score : H.pane) + (i === list.length - 1 ? AXH() : 0);
    // Kopfzeile: Name, Wert, Quelle – die Linien beginnen erst darunter; rechts ▲ ✕ ▼ zum Sortieren und Ausblenden
    const k = indNames.indexOf(p.name);
    const btns = p.kind === 'ind' && !focus ? `<span class="pbg"><button class="pbt" data-a="up" data-n="${esc(p.name)}" ${k <= 0 ? 'disabled' : ''} aria-label="nach oben">▲</button><button class="pbt x" data-a="x" data-n="${esc(p.name)}" aria-label="ausblenden">✕</button><button class="pbt" data-a="dn" data-n="${esc(p.name)}" ${k >= indNames.length - 1 ? 'disabled' : ''} aria-label="nach unten">▼</button></span>` : '';
    const note = p.kind === 'ind' && p.name === 'Zyklen' ? '<span class="pnote">glatt = heutige Sicht, im Rückblick geschönt</span>'
      : p.kind === 'ind' && p.name.startsWith('Zyklus ') ? '<span class="pnote">Stufen = damals (im Score) · glatt = heute</span>' : '';
    const head = p.kind === 'price' ? (ovList.length || mas.length || ((showBZ || showSZ || showFC) && Z) ? `<div class="ph" id="ph0"></div>` : '')
      : `<div class="ph"><div class="plab" id="plab${i}">${esc(p.name || '')}</div>${note}${p.name === 'Zyklen' ? cycBar() : ''}${p.kind === 'score' ? zlBar() + '<button class="cyb" data-zw="1">Score ausblenden</button>' : p.kind === 'vs' ? '<button class="cyb" data-zw="1">Score statt Vorsprung</button>' : ''}${btns}</div>`;
    const bot = i === list.length - 1 ? AXH() : 0;
    return head + `<div class="cw${p.kind === 'price' ? ' cwp' : ''}" style="height:${h}px">${p.kind === 'price' ? '<svg class="usv" id="usv"></svg>' : ''}<div class="ch" id="ch${i}" style="height:${h}px"></div>
      ${p.kind === 'price' ? '<div class="layer" id="ml"></div><div class="zbtn"><button data-z="v+" aria-label="Kerzen länger">↕＋</button><button data-z="v-" aria-label="Kerzen kürzer">↕－</button><button data-z="h+" aria-label="weniger Kerzen">↔＋</button><button data-z="h-" aria-label="mehr Kerzen">↔－</button></div>' : ''}
      <div class="touch${i ? ' pany' : ''}" data-i="${i}" style="bottom:${bot}px;right:78px"></div>
      <div class="pscroll" style="bottom:${bot}px"></div></div>`;
  }).join('') + `<div class="vln" id="vln" style="display:none;bottom:${AXH()}px"></div><div class="layer" id="pvl" style="bottom:${AXH()}px"></div><svg class="layer dsv" id="dsv" style="width:100%;height:calc(100% - ${AXH()}px)"></svg>
    <div class="axt" id="axt" style="height:${AXH()}px"><span>${desktop() ? 'Zeitachse: ziehen = schieben · Mausrad = zoomen' : 'Zeitachse: ziehen = schieben · 2 Finger = zoomen'}</span></div>`;
  const opt = last => ({
    autoSize: true, handleScroll: false, handleScale: false,
    layout: {background: {type: 'solid', color: CHC().bg}, textColor: CHC().txt, fontSize: 11, fontFamily: 'Inter, -apple-system, sans-serif'},
    grid: {vertLines: {color: CHC().grid}, horzLines: {color: CHC().grid}},
    rightPriceScale: {borderColor: CHC().border, minimumWidth: 78},
    timeScale: {visible: last, borderColor: CHC().border, timeVisible: !big(), secondsVisible: false, rightOffset: 0, minBarSpacing: 0.05,
      minimumHeight: AXH(), lockVisibleTimeRangeOnResize: true,
      tickMarkFormatter: (t, type) => { const d = new Date(t * 1000);
        if (type === 0) return String(d.getFullYear());
        if (type === 1) return d.toLocaleDateString('de-DE', {month: 'short'});
        if (type === 2) return d.getDate() + '.' + (d.getMonth() + 1) + '.';
        return d.toLocaleTimeString('de-DE', {hour: '2-digit', minute: '2-digit'}); }},
    crosshair: {mode: L.CrosshairMode.Normal, vertLine: {visible: false, labelVisible: true, color: '#60a5fa', labelBackgroundColor: '#2563eb'},
      horzLine: {color: '#60a5fa', labelBackgroundColor: '#2563eb'}},
    localization: {locale: 'de-DE', timeFormatter: t => fmtDate(t)},
  });
  const n = T.c.length, lastP = T.c[n - 1][4];
  // Zyklen nach vorne fortschreiben: alle Fenster bekommen leere Zukunfts-Zeitpunkte, damit sie gleich bleiben
  const cfs = cycFits().filter(f => cycOn(f.n));
  const futC = list.some(p => p.name === 'Zyklen' || (p.name || '').startsWith('Zyklus ')) && cfs.length ? Math.max(20, Math.min(200, Math.round(Math.max(...cfs.map(f => f.P)) * 86400 / SEC[ctf] * 0.5))) : 0;
  fcH = fcHget();
  const futN = Math.max(futC, showFC && hasZ ? fcH + 2 : 0, 60);   // immer etwas Platz für das Fadenkreuz in der Zukunft
  const timesX = T.c.map(k => k[0]); for (let q = 1; q <= futN; q++) timesX.push(T.c[n - 1][0] + q * SEC[ctf]);
  const fut = timesX.slice(n).map(t => ({time: t}));
  const prec = lastP >= 1000 ? 2 : lastP >= 1 ? 3 : lastP >= 0.01 ? 5 : 8;
  const charts = [];
  list.forEach((p, i) => {
    const chart = L.createChart($('ch' + i), opt(i === list.length - 1));
    if (p.kind === 'price') { chart.applyOptions({layout: {background: {type: 'solid', color: 'rgba(0,0,0,0)'}}});
      // Preis-Zoom: alle Reihen auf der rechten Skala nehmen den eingestellten Bereich, solange einer gesetzt ist
      ['addLineSeries', 'addAreaSeries', 'addBaselineSeries', 'addCandlestickSeries', 'addHistogramSeries', 'addBarSeries'].forEach(fn => { const f0 = chart[fn] && chart[fn].bind(chart); if (!f0) return;
        // Automatische Skala nur nach den Kerzen (Hauptreihe); Linien, Prognose usw. dürfen über den Rand hinausragen
        chart[fn] = o => { o = Object.assign({}, o || {}); const main = !!o._main; delete o._main; if (o.priceScaleId && o.priceScaleId !== 'right') return f0(o); const prev = o.autoscaleInfoProvider;
          return f0(Object.assign({}, o, {autoscaleInfoProvider: base => prOv ? {priceRange: {minValue: prOv[0], maxValue: prOv[1]}} : main ? (prev ? prev(base) : base()) : null})); }; }); }
    ['addLineSeries', 'addBaselineSeries', 'addAreaSeries'].forEach(fn => { const f0 = chart[fn] && chart[fn].bind(chart);
      if (f0) chart[fn] = o => f0(Object.assign({crosshairMarkerRadius: 2, crosshairMarkerBorderWidth: 0}, o)); });
    let series, vals = null, svals = null;
    if (p.kind === 'price') {
      if (lineMode) {   // Linien-Chart: Schlusskurs jeder Kerze
        series = chart.addLineSeries({_main: true, color: CHC().line, lineWidth: 2, priceLineVisible: true, lastValueVisible: true, priceFormat: {type: 'price', precision: prec, minMove: Math.pow(10, -prec)}});
        series.setData(T.c.map(k => ({time: k[0], value: k[4]})).concat(fut));
      } else {
        series = chart.addCandlestickSeries({_main: true, upColor: '#22c55e', downColor: '#ef4444', borderVisible: false,
          wickUpColor: '#22c55e', wickDownColor: '#ef4444', priceFormat: {type: 'price', precision: prec, minMove: Math.pow(10, -prec)}});
        series.setData(T.c.map(k => ({time: k[0], open: k[1], high: k[2], low: k[3], close: k[4]})).concat(fut));
      }
      // Score direkt über den Kurs legen (eigene Skala 0–100 links, umgedreht: Hochs im Kurs = rote Spitzen im Score)
      if (zOver && hasZ) { chart.applyOptions({leftPriceScale: {visible: true, borderColor: CHC().border, scaleMargins: {top: 0.05, bottom: 0.05}}});
        triScore(chart, T.c.map((k, j) => Z[j] == null ? {time: k[0]} : {time: k[0], value: Z[j]}), {scale: 'left', w: 1.5, a: 0.1}); }
      // Signale je Kerze zusammenfassen und kurz beschriften (K = Kauf, V = Verkauf, Zahl = Tranche)
      // Pfeile mit Beträgen: bei eingeschalteter Simulation die echten Beträge (Kauf: eingesetzt, Verkauf: Erlös),
      // sonst die eingestellte Tranchengröße. Bei Pyramide und Sparplan zeigen die Pfeile die Trades der Simulation.
      const mk = [], strat = SIM.strat || 'tranche';
      let simRows = null;
      if (false) { try { const t0s = Date.parse(SIM.start + 'T00:00:00Z') / 1000; let a = T.c.findIndex(k => k[0] >= t0s); if (a < 0) a = n - 1;
        simRows = simCore(T.c, Z, a, n - 1, SIM).rows; } catch (e) { simRows = null; } }
      const idxOf = new Map(T.c.map((k, j) => [k[0], j]));
      const byBar = new Map(); (simRows || []).forEach(r => { if (r[2] == null) return; const j = idxOf.get(r[0]); if (j == null) return;
        const buy = /^(Kauf|Sparplan|Nachkauf|Eindecken)/.test(r[1]), key = j + (buy ? 'B' : 'S'); const g = byBar.get(key) || {j, buy, amt: 0, stop: false};
        g.amt += r[3] || 0; if (r[1] === 'Stop') g.stop = true; byBar.set(key, g); });
      const mkAmt = v => Math.round(v).toLocaleString('de-DE') + (ccy === 'EUR' ? ' €' : ' $');
      const cfgTxt = buy => strat === 'dauer' ? `${String(SIM.dPct).replace('.', ',')} %` : buy ? (TR.bMode === 'pct' ? `${String(TR.bSize).replace('.', ',')} %` : mkAmt(TR.bSize))
        : (TR.sMode === 'pct' ? `${String(TR.sSize).replace('.', ',')} %` : mkAmt(TR.sSize));
      const groups = new Map();
      if (simOn) {}   // v68: Pfeile = Trades der Simulation (setzt simulate())
      else (hasZ ? sigTrail(signalsJS(Z), T.c) : []).forEach(([j, code]) => { if (j < 0 || j >= n) return;
        const buy = code[0] === 'B', key = j + (buy ? 'B' : 'S'); if (groups.has(key)) return;
        const g = byBar.get(key); groups.set(key, {j, buy, txt: (buy ? 'K ' : 'V ') + (g ? mkAmt(g.amt) : cfgTxt(buy))}); });
      const dens = groups.size / Math.max(1, n);
      groups.forEach(({j, buy, txt}) => mk.push({time: T.c[j][0], position: buy ? 'belowBar' : 'aboveBar', color: buy ? '#22c55e' : '#ef4444',
        shape: buy ? 'arrowUp' : 'arrowDown', size: 0.8, text: dens > 0.08 ? '' : txt}));
      // Chartmuster: Kürzel am Ausbruch (nur wenn „Chartmuster“ im Chart eingeblendet ist)
      mk.sort((a, b) => a.time - b.time);
      series.setMarkers(mk); mk0Tmp = mk.slice();
      let maLeg = '';
      MA.forEach(([k, l, col]) => { if (!mas.includes(k)) return; const v = maSeries(T.c, k); if (!v) return;
        maLeg += `<span class="ovc"><span class="ovn"><i style="background:${col}"></i>${esc(l)}</span><button class="pbt x" data-a="x" data-n="__ma_${k}" aria-label="ausblenden">✕</button></span>`;
        const ls = chart.addLineSeries({color: col, lineWidth: 1.5, priceLineVisible: false, lastValueVisible: true, title: l,
          crosshairMarkerVisible: false, priceFormat: {type: 'price', precision: prec, minMove: Math.pow(10, -prec)}});
        ls.setData(T.c.map((c, j) => v[j] == null ? {time: c[0]} : {time: c[0], value: v[j]})); });
      UNDER = {f: [], b: [], s: []};
      const lg = {ov: maLeg + drawOverlays(chart, T, ind, prec), b: drawZones(chart, T, Z, prec, 'b', timesX), s: drawZones(chart, T, Z, prec, 's', timesX), f: drawForecast(chart, T, Z, prec, timesX)};
      legTmp = lg; ph0Tmp = $('ph0') ? $('ph0').innerHTML : '';
      const leg = lg.ov + lg.b + lg.s + lg.f;
      if (leg && $('ph0')) $('ph0').innerHTML = `<span class="pnote0">Im Kurs-Chart:</span>${leg}`;
    } else if (p.kind === 'score') {
      vals = Z;
      series = triScore(chart, T.c.map((k, j) => Z[j] == null ? {time: k[0]} : {time: k[0], value: Z[j]}).concat(fut), {w: 2, a: 0.32, last: true});
      buyLv().forEach((lv, q) => series.createPriceLine({price: 100 - lv, color: '#22c55e', lineWidth: 1, lineStyle: 2, axisLabelVisible: q === 0, title: q === 0 ? 'Kauf' : ''}));
      sellLv().forEach((lv, q) => series.createPriceLine({price: 100 - lv, color: '#ef4444', lineWidth: 1, lineStyle: 2, axisLabelVisible: q === 0, title: q === 0 ? 'Verk.' : ''}));
      [['K', T.zg, '#38bdf8', 'Kurz'], ['L', T.zgl, '#f472b6', 'Lang'], ['T', T['z' + sfx()], '#facc15', TFL[ctf]]].forEach(([k, arr, col, lab]) => {
        if (k === ssrc || !zlines.has(k) || !arr) return;
        const ls = chart.addLineSeries({color: col, lineWidth: 1.5, priceLineVisible: false, lastValueVisible: true, title: lab,
          crosshairMarkerVisible: false, autoscaleInfoProvider: () => ({priceRange: {minValue: 0, maxValue: 100}})});
        ls.setData(T.c.map((c2, j) => arr[j] == null ? {time: c2[0]} : {time: c2[0], value: 100 - arr[j]})); });
      D.tfs.forEach(([t2, l2], q) => { if (!tfc.has(t2)) return; const v = tfCurve(t2, T); if (!v) return;
        const ls = chart.addLineSeries({color: TF_COL[q % 9], lineWidth: 1.5, priceLineVisible: false, lastValueVisible: true, title: l2,
          crosshairMarkerVisible: false, autoscaleInfoProvider: () => ({priceRange: {minValue: 0, maxValue: 100}})});
        ls.setData(T.c.map((k, j) => v[j] == null ? {time: k[0]} : {time: k[0], value: 100 - v[j]})); });
    } else if (p.kind === 'vs') {   // v68: Vorsprung der Simulation gegen Halten (Daten setzt simulate())
      series = chart.addBaselineSeries({baseValue: {type: 'price', price: 0}, lineWidth: 2, topLineColor: '#4ade80', topFillColor1: 'rgba(74,222,128,.18)', topFillColor2: 'rgba(74,222,128,.02)',
        bottomLineColor: '#f87171', bottomFillColor1: 'rgba(248,113,113,.02)', bottomFillColor2: 'rgba(248,113,113,.18)', priceLineVisible: false, lastValueVisible: true, crosshairMarkerVisible: false,
        priceFormat: {type: 'custom', formatter: v => (v >= 0 ? '+' : '') + Math.round(v) + ' %', minMove: 0.01}});
      series.setData(timesX.map(t => ({time: t}))); series.createPriceLine({price: 0, color: CHC().grey, lineWidth: 1, lineStyle: 2, axisLabelVisible: false});
      vals = new Array(timesX.length).fill(null);
    } else {
      const isCyc = p.name === 'Zyklen', src = isCyc ? [] : ind.v[p.name];
      vals = T.c.map((k, j) => { const q = j - pre; return q >= 0 && q < src.length ? src[q] : null; });
      const ssrc = !isCyc && ind.s && ind.s[p.name];
      const cf = !isCyc && p.name.startsWith('Zyklus ') && ((cur.data.cyc || []).find(f => f.n === p.name));
      if (cf) {   // glatte Welle mit der heutigen Phase (im Rückblick geschönt), nach vorne fortgeschrieben
        const ls = chart.addLineSeries({color: CYC_COL[p.name] || '#a78bfa', lineWidth: 2, lineStyle: 0, priceLineVisible: false, lastValueVisible: false,
          crosshairMarkerVisible: false, autoscaleInfoProvider: () => ({priceRange: {minValue: -1.05, maxValue: 1.05}})});
        ls.setData(timesX.map(t => ({time: t, value: wave(t, cf)})));
      }
      if (ssrc && !isCyc) {   // dazugehörige Score-Kurve (0–100) im Hintergrund, eigene unsichtbare Skala
        svals = T.c.map((k, j) => { const q = j - pre; return q >= 0 && q < ssrc.length ? ssrc[q] : null; });
        triScore(chart, T.c.map((k, j) => svals[j] == null ? {time: k[0]} : {time: k[0], value: svals[j]}), {scale: 'sub', w: 1, a: 0.25, grey: CHC().grey});
        chart.priceScale('sub').applyOptions({visible: false, scaleMargins: {top: 0.06, bottom: 0.06}});
      }
      if (isCyc) {   // Wellen mit der aktuellen Phase (für die Vergangenheit im Nachhinein gezeichnet) und nach vorne fortgeschrieben
        cycFits().forEach(f => { const ls = chart.addLineSeries({color: CYC_COL[f.n], lineWidth: 2, visible: cycOn(f.n),
            priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, autoscaleInfoProvider: () => ({priceRange: {minValue: -1.05, maxValue: 1.05}})});
          ls.setData(timesX.map(t => ({time: t, value: wave(t, f)}))); });
        vals = timesX.map(t => cycAvg(t));
        series = chart.addLineSeries({color: '#a78bfa', lineWidth: 2.5, priceLineVisible: false, lastValueVisible: !!cyt.avg, visible: !!cyt.avg,
          autoscaleInfoProvider: () => ({priceRange: {minValue: -1.05, maxValue: 1.05}}), priceFormat: {type: 'custom', formatter: v => num(v), minMove: 0.0001}});
        series.setData(timesX.map(t => { const v = cycAvg(t); return v == null ? {time: t} : {time: t, value: v}; }));
      } else {
        series = chart.addLineSeries({color: '#a78bfa', lineWidth: 1.5, priceLineVisible: false, lastValueVisible: true,
          priceFormat: {type: 'custom', formatter: v => num(v), minMove: 0.0001}});
        series.setData(T.c.map((k, j) => vals[j] == null ? {time: k[0]} : {time: k[0], value: vals[j]}).concat(fut));
      }
      (REF[p.name] || []).forEach(v => series.createPriceLine({price: v, color: CHC().grey, lineWidth: 1, lineStyle: 2, axisLabelVisible: false}));
    }
    charts.push({kind: p.kind, name: p.name, chart, series, vals, svals, i});
  });
  G = {T, n, nf: n + futN, tx: timesX, charts, pc: charts[0].chart, cs: charts[0].series, ind, leg: legTmp, ph0base: ph0Tmp, mk0: mk0Tmp};
  // v63: aktuelle Konfluenz-Zonen (mind. 3 Methoden) als Linien im Bitcoin-Chart ab Tageschart
  try { if (cur && cur.meta.s === 'BTC' && (SEC[ctf] || 0) >= 86400 && ind && ind.ov) { const P = confPrep(T, ind, ctf), L = confLevels(T, ind, n - 1, P), all = new Set(L.map(x => x.m)).size, px = T.c[n - 1][4];
      confClusters(L).filter(z => z.k >= 3 && z.mid > px * 0.4 && z.mid < px * 2.5).forEach(z => G.cs.createPriceLine({price: toC(z.mid), color: '#f59e0b', lineWidth: 2, lineStyle: 1, axisLabelVisible: true, title: `Konfluenz ${z.k}/${all}`})); } } catch (e) { console.log('conf', e); }
  DRW.lines = linesGet(cur.meta.s, ctf); if (!DRW.lines.some(x => x.id === DRW.sel)) DRW.sel = null; drwBar();
  if (pendFocus && cur && pendFocus.sym === cur.meta.s && pendFocus.tf === ctf) { const c0 = T.c, idx = t => { let a = 0, b = c0.length - 1; while (a < b) { const m = (a + b) >> 1; if (c0[m][0] < t) a = m + 1; else b = m; } return a; };
    const l0 = idx(pendFocus.t0), l1 = idx(pendFocus.t1), sp = Math.max(8, l1 - l0); view = {bars: Math.max(MINB, sp * 2.4 + 10), to: l1 + sp * 0.9 + 4}; pendFocus = null; }
  if (!view) view = {bars: Math.min(n, big() ? 150 : 120) + (showFC ? fcH : 0), to: n - 1 + (showFC && hasZ ? fcH + 2 : futN ? Math.min(futN, 40) : 4)};
  bindTouch(); clampView(); applyView();
  // alle Preisachsen gleich breit, damit die Linien exakt übereinander liegen
  requestAnimationFrame(() => {
    if (!G) return;
    try {
      const w = Math.max(78, ...G.charts.map(c => c.chart.priceScale('right').width()));
      G.charts.forEach(c => c.chart.applyOptions({rightPriceScale: {minimumWidth: w}}));
      document.querySelectorAll('#cwrap .touch').forEach(el => el.style.right = w + 'px');
      document.querySelectorAll('#cwrap .pscroll').forEach(el => el.style.width = w + 'px');
    } catch (e) {}
    redraw(); setTimeout(redraw, 150); setTimeout(redraw, 600);
  });
  G.pc.timeScale().subscribeVisibleLogicalRangeChange(() => requestAnimationFrame(redraw));
  labels(n - 1);
}
let mk0Tmp = [];
function simPaint(c, eq, P, p0c, R){ if (!G || !G.cs) return; const gi = new Map(G.T.c.map((k, j) => [k[0], j]));
  const vp = G.charts.find(x => x.kind === 'vs');
  if (vp) { const v = new Array(G.tx.length).fill(null); c.forEach((k, j) => { const g = gi.get(k[0]); if (g != null && eq[j] != null) v[g] = ((eq[j] / P.budget) / (k[4] / p0c) - 1) * 100; });
    vp.vals = v; vp.series.setData(G.tx.map((t, j) => v[j] == null ? {time: t} : {time: t, value: v[j]})); try { labels(G.n - 1); } catch (e) {} }
  if (!simOn) { G.simInfo = null; return; }
  // Pfeile = Trades der Simulation, je Kerze zusammengefasst: Betrag und Kurs am Pfeil, Depotstand danach in der Zeile über dem Chart (Kerze antippen)
  const ci = new Map(c.map((k, j) => [k[0], j])), by = new Map(), info = new Map(), mk = [];
  R.rows.forEach(r => { if (r[2] == null) return; const j = ci.get(r[0]); if (j == null) return; const buy = r[4] == null && !/^Short/.test(r[1]), key = j + (buy ? 'B' : 'S');
    const g = by.get(key) || {j, buy, amt: 0, px: r[2], why: new Set(), stop: false}; g.amt += r[3] || 0; g.why.add(String(r[1]).replace(/ \(Long ab\)/, '')); if (/Stop/.test(r[1])) g.stop = true; by.set(key, g); });
  const dens = by.size / Math.max(1, c.length), amt = (v, t) => Math.round(toC(v, t)).toLocaleString('de-DE') + (ccy === 'EUR' ? ' €' : ' $');
  by.forEach(g => { const t = c[g.j][0], gj = gi.get(t); if (gj == null) return; const tag = g.buy ? 'K ' : g.stop ? 'Stop ' : 'V ';
    mk.push({time: t, position: g.buy ? 'belowBar' : 'aboveBar', color: g.buy ? '#22c55e' : '#ef4444', shape: g.buy ? 'arrowUp' : 'arrowDown', size: 0.8,
      text: dens > 0.08 ? '' : tag + amt(g.amt, t) + (dens > 0.025 ? '' : ' @ ' + price(toC(g.px, t)))});
    const sn = R.snap && R.snap.get(g.j), pxj = c[g.j][4];
    const dep = sn ? (() => { const [pos, cash] = sn, tot = pos + cash, u = pos / pxj; return ` · danach ${u.toLocaleString('de-DE', {maximumFractionDigits: 4})} ${cur && cur.meta ? cur.meta.s : ''} (${amt(pos, t)}) + ${amt(cash, t)} Bargeld = ${tot > 0 ? Math.round(pos / tot * 100) : 0} % investiert`; })() : '';
    info.set(gj, (info.get(gj) ? info.get(gj) + '<br>' : '') + `<b class="${g.buy ? 'up' : 'dn'}">${g.buy ? 'Kauf' : g.stop ? 'Stop' : 'Verkauf'} ${amt(g.amt, t)} @ ${price(toC(g.px, t))}</b> · ${esc([...g.why].join(', '))}${dep}`); });
  G.simInfo = info; try { G.cs.setMarkers((G.mk0 || []).concat(mk).sort((a, b) => a.time - b.time)); } catch (e) {} }
function redraw(){ drawPiv(); drawM(); drwRender(); usvRender(); }
function labels(i){
  if (!G) return;
  G.charts.forEach(c => { if (c.kind === 'price') return; const el = $('plab' + c.i); if (!el) return;
    const v = c.vals ? (c.vals[Math.max(0, Math.min((G.nf || G.n) - 1, i))] ?? (i >= G.n ? null : c.vals[Math.max(0, Math.min(G.n - 1, i))])) : null;
    const sv = c.svals ? c.svals[Math.max(0, Math.min(G.n - 1, i))] : null;
    el.innerHTML = (c.kind === 'score' ? `${esc(SRCNAME())}${G.T._z0 && ssrc === 'T' ? ' · ' + [wmode !== 'std' ? 'Gewichtung ' + WMODES[wmode] : '', excl.size ? excl.size + ' aus' : ''].filter(Boolean).join(', ') : ''}` : esc(c.name)) + ` <b>${c.kind === 'score' ? sn(v) : c.kind === 'vs' ? (v == null ? '–' : pct(v)) : num(v)}</b>`
      + (c.svals ? ` · Score <b style="color:${color(sv)}">${sn(sv)}</b>` : '')
      + (c.kind === 'ind' ? ` <span class="psrc">· ${esc(c.name === 'Zyklen' ? 'Tageskurs' : srcOf(c.name))}</span>` : ''); });
}

// ---------------- Zoomen und Schieben im Kurs-Chart (ohne Messmodus)
// 2 Finger: waagerecht auseinander = mehr/weniger Kerzen, senkrecht = Preisskala strecken; Mitte verschieben = schieben.
// Maus: ziehen = schieben, Mausrad = Zeit-Zoom, Umschalt+Mausrad oder Mausrad über der Preisskala = Preis-Zoom.
const GP = new Map(); let PZ = null, PAN = null;
function curRange(){ const h = $('ch0').clientHeight - (G.charts.length === 1 ? AXH() : 0); const a = G.cs.coordinateToPrice(4), b = G.cs.coordinateToPrice(h - 4);
  return a != null && b != null && a > 0 && b > 0 ? [Math.min(a, b), Math.max(a, b), h] : null; }
function setPr(lo, hi){ if (!(lo > 0) || !(hi > lo)) return; prOv = [lo, hi]; try { G.pc.priceScale('right').applyOptions({autoScale: true}); G.pc.applyOptions({}); } catch (e) {}
  // v62: Autoskalierung neu anstoßen – sonst übernimmt der Chart den neuen Preisbereich erst beim nächsten Verschieben (Knöpfe ↕＋/↕－ wirkten nicht)
  try { const ts = G.pc.timeScale(), r = ts.getVisibleLogicalRange(); if (r) ts.setVisibleLogicalRange({from: r.from + 1e-6, to: r.to}); } catch (e) {}
  picSync(); requestAnimationFrame(redraw); }
function priceZoom(f, yPix){   // f > 1 = hineinzoomen (Kerzen werden länger)
  const R = curRange(); if (!R) return; const [lo, hi, h] = R, L0 = Math.log(lo), L1 = Math.log(hi), ym = L1 - (L1 - L0) * Math.max(0, Math.min(1, yPix / h));
  setPr(Math.exp(ym - (ym - L0) / f), Math.exp(ym + (L1 - ym) / f)); }
function timeZoom(f, xPix){ const W = plotWidth(), anchor = view.to - view.bars + xPix / W * view.bars;
  view.bars = Math.max(MINB, Math.min(maxBars(), view.bars / f)); view.to = anchor - xPix / W * view.bars + view.bars; clampView(); applyView(); }
function gestDown(e){
  GP.set(e.pointerId, {x: e.clientX, y: e.clientY, t: e.pointerType});
  const r0 = $('ch0').getBoundingClientRect();
  if (e.pointerType === 'mouse') { PAN = {x: e.clientX, y: e.clientY, to: view.to, bars: view.bars, R: curRange()}; return true; }
  if (GP.size === 2) { const [a, b] = [...GP.values()], R = curRange();
    PZ = {dx: Math.abs(a.x - b.x), dy: Math.abs(a.y - b.y), mx: (a.x + b.x) / 2 - r0.left, my: (a.y + b.y) / 2 - r0.top, to: view.to, bars: view.bars, R,
      vert: Math.abs(a.y - b.y) > Math.abs(a.x - b.x) * 1.2};
    M = null; drawM(); fingers.clear(); return true; }
  return GP.size > 2;
}
function gestMove(e){
  if (GP.has(e.pointerId)) GP.set(e.pointerId, {x: e.clientX, y: e.clientY, t: e.pointerType});
  const r0 = $('ch0').getBoundingClientRect(), W = plotWidth();
  if (PZ && GP.size >= 2) { const [a, b] = [...GP.values()], mx = (a.x + b.x) / 2 - r0.left, my = (a.y + b.y) / 2 - r0.top;
    // senkrechter Abstand → Kerzen länger/kürzer, waagerechter Abstand → mehr/weniger Kerzen, Mitte verschieben → schieben
    const dyN = Math.abs(a.y - b.y), dxN = Math.abs(a.x - b.x);
    const d0 = Math.hypot(PZ.dx, PZ.dy), dN = Math.hypot(dxN, dyN);
    if (PZ.R) { const fy = PZ.vert ? (d0 > 30 ? dN / d0 : 1) : PZ.dy > 40 && dyN > 20 ? dyN / PZ.dy : 1, [lo, hi, h] = PZ.R, L0 = Math.log(lo), L1 = Math.log(hi);
      const ym = L1 - (L1 - L0) * PZ.my / h, nl = ym - (ym - L0) / fy, nh = ym + (L1 - ym) / fy, sh = (my - PZ.my) / h * (nh - nl);
      if (fy !== 1 || Math.abs(my - PZ.my) > 4 || prOv) setPr(Math.exp(nl + sh), Math.exp(nh + sh)); }
    { let bars = PZ.bars; if (!PZ.vert && PZ.dx > 40 && dxN > 20) bars = PZ.bars * PZ.dx / dxN;
      const anchor = PZ.to - PZ.bars + PZ.mx / W * PZ.bars; bars = Math.max(MINB, Math.min(maxBars(), bars));
      view.bars = bars; view.to = anchor - mx / W * bars + bars; clampView(); applyView(); }
    return true; }
  if (PAN && e.pointerType === 'mouse' && e.buttons) { const dx = e.clientX - PAN.x, dy = e.clientY - PAN.y;
    view.to = PAN.to - dx / W * PAN.bars; clampView(); applyView();
    if (prOv && PAN.R) { const [lo, hi, h] = PAN.R, k = dy / h * (Math.log(hi) - Math.log(lo)); setPr(lo * Math.exp(k), hi * Math.exp(k)); }
    return true; }
  return false;
}
function gestUp(e){ GP.delete(e.pointerId); if (GP.size < 2) PZ = null; if (e.pointerType === 'mouse') PAN = null; }
// ---------------- Ansicht: Schieben und Zoomen auf der Zeitachse
const MINB = 10;
const maxBars = () => Math.max(MINB + 1, (G.nf || G.n) + 8);
function plotWidth(){
  let w = 78; try { w = G.pc.priceScale('right').width(); } catch (e) {}
  return Math.max(50, $('cwrap').clientWidth - w);
}
function clampView(){
  view.bars = Math.max(MINB, Math.min(maxBars(), view.bars));
  view.to = Math.min((G.nf || G.n) - 1 + 8, Math.max(Math.min(view.bars - 1, G.n + 7), view.to));
}
function applyView(){
  if (!G) return;
  const r = {from: view.to - view.bars, to: view.to};
  G.charts.forEach(c => c.chart.timeScale().setVisibleLogicalRange(r));
  try { if (!M) ohlcRow(null); } catch (e) {}
  try { const ar = $('axrng'); if (ar && G.n) ar.textContent = fmtDate(timeOf(Math.max(0, Math.min(G.n - 1, r.from)))) + ' – ' + fmtDate(timeOf(Math.max(0, Math.min(G.n - 1, r.to)))); } catch (e) {}
  requestAnimationFrame(redraw);
  if (view.to - view.bars < 15) loadOlder();
}
$('now').addEventListener('click', () => { if (!G) return; view.to = G.n - 1 + (showFC ? fcH + 2 : 4); clampView(); applyView(); });
function cap(el, e){ try { el.setPointerCapture(e.pointerId); } catch (x) {} }

// ---------------- Hoch/Tief-Linien mit Preis + goldene Bitcoin-Zyklus-Linien
function drawPiv(){
  const el = $('pvl'); if (!el) return; el.innerHTML = '';
  if (!G) return;
  const ts = G.pc.timeScale(), out = [], W = $('cwrap').clientWidth;
  if (showPiv) {
    if (!G.zz) G.zz = zigzag(G.T.c, thrGet() / 100);
    $('thrv').textContent = thrGet() + ' % · ' + G.zz.length;
    let lastX = {H: -1e9, T: -1e9};
    for (const [i, k, p] of G.zz) {
      const x = ts.logicalToCoordinate(i); if (x == null || x < -2 || x > W) continue;
      const col = k === 'H' ? 'rgba(239,68,68,.65)' : 'rgba(34,197,94,.65)';
      out.push(`<div class="vl" style="left:${x}px;border-color:${col}"></div>`);
      const y = G.cs.priceToCoordinate(p);
      if (y != null && x - lastX[k] > 58) {
        lastX[k] = x;
        out.push(`<div class="ptag ${k}" style="left:${x}px;top:${Math.max(showCyc && D.btcc ? 62 : 0, k === 'H' ? y - 18 : y + 4)}px">${price(p)}</div>`);
      }
    }
  }
  if (showCyc && D.btcc) {
    const vis = [];
    for (const [t0, k, p0, ok] of D.btcc) {
      // v63: im Chart unter einem Tag die Kerze mit dem echten Tief/Hoch dieses Tages suchen (Strich und Preis aus dem gezeigten Chart)
      let t = t0, p = p0; const i0_ = idxAt(t0); if (i0_ < 0) continue; let i = i0_;
      if ((SEC[ctf] || 86400) < 86400 && G && G.T) { const C = G.T.c; let best = null;
        for (let q = Math.max(0, i0_ - 1); q < C.length && C[q][0] < t0 + 86400; q++) { if (C[q][0] < t0) continue; const v = k === 'H' ? C[q][2] : C[q][3]; if (best == null || (k === 'H' ? v > best : v < best)) { best = v; i = q; } }
        if (best != null) { t = C[i][0]; p = best; } }
      const x = ts.logicalToCoordinate(i); if (x == null || x < -2 || x > W) continue;
      vis.push({x, t, k, p, ok});
    }
    // Schilder versetzt in Reihen, damit sie sich nie überlappen; wird es zu eng, nur Kurzform
    const ROWS = 3, rowEnd = new Array(ROWS).fill(-1e9);
    const crowded = vis.length > 1 && Math.min(...vis.slice(1).map((v, j) => v.x - vis[j].x)) < 70;
    for (const v of vis) {
      const d = new Date(v.t * 1000), mm = `${d.getMonth() + 1}/${String(d.getFullYear()).slice(crowded ? 2 : 0)}`;
      const txt = !v.ok ? `vorläufiges Zyklus-Tief ${fmtDate(v.t)}: ${price(toC(v.p, v.t))}<br>${esc(cycCount())}` : crowded ? `${v.k === 'H' ? '▲' : '▼'} ${mm}` : `₿-Zyklus-${v.k === 'H' ? 'Hoch' : 'Tief'} ${mm}<br>${price(toC(v.p, v.t))}`;
      const w = !v.ok ? Math.min(230, W - 90) : crowded ? 54 : 118, left = Math.max(2, Math.min(v.x + 4, W - w - 82));
      let row = rowEnd.findIndex(e => e < left - 4);
      out.push(`<div class="vl cyc ${v.k}${v.ok ? '' : ' prov'}" style="left:${v.x}px"></div>`);
      if (row < 0) continue;
      rowEnd[row] = left + w;
      out.push(`<div class="ctag ${v.k}${v.ok ? '' : ' prov'}" style="left:${left}px;top:${2 + row * (crowded ? 18 : 30)}px;width:${w}px" title="${price(v.p)}">${txt}</div>`);
    }
  }
  el.innerHTML = out.join('');
}

// ---------------- Berührungspunkte von Linien: Wie oft hat der Kurs die Linie berührt (Docht innerhalb 0,3 ATR,
// Schlusskurs auf der richtigen Seite) und wie genau (je näher, desto besser)? Mehr und genauere Berührungen = aussagekräftiger.
function atrArr(T){ if (T._atr && T._atr.length === T.c.length) return T._atr; const c = T.c, a = new Array(c.length).fill(null); let v = null;
  for (let j = 1; j < c.length; j++) { const tr = Math.max(c[j][2] - c[j][3], Math.abs(c[j][2] - c[j - 1][4]), Math.abs(c[j][3] - c[j - 1][4])); v = v == null ? tr : v + (tr - v) / 14; a[j] = v; }
  T._atr = a; return a; }
// Liste der Berührungen [Kerze, Genauigkeit 0…1] zwischen from und to (lineAt(k) = Preis der Linie bei Kerze k)
function touches(T, lineAt, from, to){
  const c = T.c, atr = atrArr(T), out = []; let last = -99;
  for (let k = Math.max(1, Math.ceil(from)); k <= Math.min(c.length - 1, Math.floor(to)); k++) {
    const y = lineAt(k), tol = 0.3 * (atr[k] || 0); if (!(y > 0) || !tol) continue;
    const above = c[k][4] >= y, d = above ? Math.abs(c[k][3] - y) : Math.abs(c[k][2] - y);
    if (d <= tol && k - last >= 3) { out.push([k, 1 - d / tol]); last = k; } }
  return out;
}

// Berührungen je Chartmuster (kleinster Wert über seine Begrenzungslinien), einmal je Datei berechnet
function patTP(ind, T){
  if (!ind || !ind.pat || !T) return; if (ind._tpN === T.c.length) return; const pre = T.pre || 0;
  ind.pat.forEach(e => { const ln = e[6] || []; if (!ln.length) { e.tp = 0; e.acc = 0; return; }
    let mn = Infinity, accS = 0, accN = 0;
    ln.forEach(([a, ya, b, yb]) => { const f = k => ya + (yb - ya) * (b === a ? 0 : (k - pre - a) / (b - a));
      const t = touches(T, f, a + pre, e[0] + pre - 1); mn = Math.min(mn, t.length); t.forEach(q => { accS += q[1]; accN++; }); });
    e.tp = mn === Infinity ? 0 : mn; e.acc = accN ? accS / accN : 0; });
  // Schwache Mustertypen brauchen mehr Berührungen: Trefferquote je Typ nur aus Mustern, deren Ergebnis (20 Kerzen nach dem Ausbruch)
  // beim Ausbruch dieses Musters schon feststand. Unter 45 % → 4 Berührungen, unter 55 % → 3, sonst 2 (ab 5 bekannten Fällen).
  const c = T.c, ev = ind.pat.filter(e => e[2]).slice().sort((a, b) => a[0] - b[0]), done = [];
  ev.forEach(e => { const j = e[0] + pre, tally = {};
    done.forEach(o => { if (o.j + 20 < j && o.j + 20 < c.length) { const S = (tally[o.code] = tally[o.code] || [0, 0]); S[0]++; if ((c[o.j + 20][4] / c[o.j][4] - 1) * o.d > 0) S[1]++; } });
    const S = tally[e[1]]; e.q = S && S[0] >= 5 ? S[1] / S[0] : null; e.need = e.q == null ? 2 : e.q < 0.45 ? 4 : e.q < 0.55 ? 3 : 2;
    if (j >= 0 && j < c.length) done.push({j, code: e[1], d: e[2]}); });
  ind._tpN = T.c.length;
}
const patOK = e => { const need = Math.max(minTP, patAuto ? (e.need || 2) : 2); return need <= 2 || (e.tp ?? 99) >= need; };
// Einzelne Musterarten aus- und einblenden (nur Anzeige – die Strategien rechnen weiter mit allen Mustern)
let patHide = new Set(); try { patHide = new Set(JSON.parse(store('patHide') || '[]')); } catch (e) {}
const patVis = e => patOK(e) && !patHide.has(e[1]);
function patBar(){
  const el = $('patbar'); if (!el) return;
  const on = ovs.has('Chartmuster') && G && G.ind && G.ind.pat && G.ind.pat.length;
  el.style.display = on ? '' : 'none'; if (!on) return;
  const names = D.patnames || {}, cnt = {}; G.ind.pat.forEach(e => { if (patOK(e)) cnt[e[1]] = (cnt[e[1]] || 0) + 1; });
  const codes = Object.keys(cnt).sort((a, b) => cnt[b] - cnt[a]);
  el.innerHTML = `<span class="lbl">Muster:</span><button class="chip sm" data-pth="__all">alle</button><button class="chip sm" data-pth="__none">keine</button>` +
    codes.map(k => `<button class="chip sm${patHide.has(k) ? '' : ' on'}" data-pth="${esc(k)}">${esc(names[k] || k)} <small>${cnt[k]}</small></button>`).join('');
}
document.addEventListener('click', e => { const b = e.target.closest('#patbar [data-pth]'); if (!b) return; const k = b.dataset.pth;
  if (k === '__all') patHide.clear(); else if (k === '__none') (G.ind.pat || []).forEach(x => patHide.add(x[1])); else patHide.has(k) ? patHide.delete(k) : patHide.add(k);
  store('patHide', JSON.stringify([...patHide])); patBar(); drwRender(); });
// ---------------- Eigene Linien zeichnen (je Coin und Zeitrahmen gespeichert, Preise intern in US-Dollar)
// Zeichenmodus: 2 Punkte antippen = neue Linie. Linie antippen = auswählen; Endpunkte ziehen = Länge/Winkel ändern,
// Mitte ziehen = verschieben. Leiste: Art (Unterstützung/Widerstand/Trend), Kopieren, Löschen.
const LTYPE = {S: ['Unterstützung', '#22c55e'], R: ['Widerstand', '#ef4444'], T: ['Trendlinie', '#38bdf8']};
const linesKey = () => cur ? `lines|${cur.meta.s}|${ctf}` : null;
function linesGet(sym, tf){ try { return JSON.parse(store(`lines|${sym}|${tf}`) || '[]') || []; } catch (e) { return []; } }
function linesSave(arr){ const k = linesKey(); if (!k) return; store(k, JSON.stringify(arr)); DRW.ver++; }
let LW = +(store('lw') || 15);    // Gewicht der eigenen Linien im Score (%)
// logische Kerze ↔ Zeit (auch in die Zukunft)
function liOf(t){ const c = G.T.c, n = c.length; if (t >= c[n - 1][0]) return n - 1 + (t - c[n - 1][0]) / SEC[ctf];
  let a = 0, b = n - 1; while (a < b) { const m = (a + b) >> 1; if (c[m][0] < t) a = m + 1; else b = m; } return a; }
function tOf(l){ const c = G.T.c, n = c.length; if (l >= n - 1) return c[n - 1][0] + Math.round((l - (n - 1)) * SEC[ctf]);
  return c[Math.max(0, Math.round(l))][0]; }
const rawT = () => cur && cur.data && cur.data.tf[ctf];
function fxR(l){ const R = rawT(), c = G.T.c; if (!R || R.c === c) return 1; const j = Math.max(0, Math.min(c.length - 1, Math.round(l)));
  return c[j][4] / R.c[j][4] || 1; }       // Anzeige-Preis / Dollar-Preis
// Bildschirm ↔ Linie
function lnXY(L){ const ts = G.pc.timeScale(), l1 = liOf(L.t1), l2 = liOf(L.t2);
  return [ts.logicalToCoordinate(l1), G.cs.priceToCoordinate(L.p1 * fxR(l1)), ts.logicalToCoordinate(l2), G.cs.priceToCoordinate(L.p2 * fxR(l2))]; }
function svgOff(){ const a = $('ch0').getBoundingClientRect(), b = $('dsv').getBoundingClientRect(); return [a.left - b.left, a.top - b.top]; }
function segDist(px, py, x1, y1, x2, y2){ const dx = x2 - x1, dy = y2 - y1, L2 = dx * dx + dy * dy;
  const u = L2 ? Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / L2)) : 0; return Math.hypot(px - x1 - u * dx, py - y1 - u * dy); }
function drwBar(){
  const b = $('drwbar'); if (!b) return;
  if (!DRW.on) { b.style.display = 'none'; return; }
  b.style.display = '';
  const L = DRW.lines.find(x => x.id === DRW.sel);
  let tinfo = '';
  if (L && G) { const R = rawT() || G.T, l1 = liOf(L.t1), l2 = liOf(L.t2), P1 = Math.log(L.p1), P2 = Math.log(L.p2);
    const t = touches(R, j => Math.exp(P1 + (P2 - P1) * (l2 === l1 ? 0 : (j - l1) / (l2 - l1))), l1, R.c.length - 1);
    tinfo = `<span class="mut">${t.length} Berührungen · Genauigkeit ${t.length ? Math.round(100 * t.reduce((a, q) => a + q[1], 0) / t.length) : 0} %${t.length < minLT ? ` · zählt erst ab ${minLT}` : ''}</span>`; }
  b.innerHTML = L ? `${tinfo}${Object.entries(LTYPE).map(([k, [n, c]]) => `<button class="chip sm dt${L.k === k ? ' on' : ''}" data-dk="${k}" style="--c:${c}">${n}</button>`).join('')}
      <button class="chip sm" data-da="copy">Kopieren</button><button class="chip sm" data-da="del">Löschen</button><button class="chip sm" data-da="done">Fertig</button>`
    : `<span class="mut">${DRW.p1 ? 'Zweiten Punkt antippen …' : 'Zwei Punkte antippen = neue Linie · Linie antippen = bearbeiten'}</span>
      <label class="mut lwl">Gewicht im Score <input type="number" id="lwIn" min="0" max="50" step="5" value="${LW}"> %</label>
      <label class="mut lwl">Linie zählt ab <input type="number" id="ltIn" min="1" max="10" step="1" value="${minLT}"> Berührungen</label><button class="chip sm" data-da="ltdef">⟲ Grundeinstellung</button><button class="chip sm" data-da="off">Zeichnen beenden</button>`;
}
function drwRender(){
  const sv = $('dsv'); if (!sv || !G) return; try { if (!drwRender.pb || drwRender.pb !== G) { drwRender.pb = G; patBar(); } } catch (e) {}
  const out = [], [ox, oy] = svgOff(), W = sv.clientWidth || 999;
  // Chartmuster als Formen mit Kursziel
  if (ovs.has('Chartmuster') && G.ind && G.ind.pat) {
    const ts = G.pc.timeScale(), pre = G.T.pre || 0, X = l => { const x = ts.logicalToCoordinate(l); return x == null ? null : x + ox; },
      Y = (l, p) => { const y = G.cs.priceToCoordinate(MCTX.lv(Math.min(G.n - 1, Math.round(l)), p)); return y == null ? null : y + oy; };
    const names = D.patnames || {};
    let lastLab = -1e9;
    // Überlappende Muster ausdünnen: zuerst die deutlichsten (viele Berührungen, groß), ein weiteres nur, wenn es sich höchstens zur Hälfte zeitlich überschneidet
    const cand = G.ind.pat.filter(e => e[5] && patVis(e)).map(e => { const k0 = Math.min(...e[5].map(p => p[0])), k1 = e[0]; return {e, k0, k1, q: (e.tp || 0) * 10 + (k1 - k0) / 10}; })
      .sort((a, b) => b.q - a.q), kept = [];
    cand.forEach(x => { if (kept.every(y => { const ov = Math.min(x.k1, y.k1) - Math.max(x.k0, y.k0); return ov <= 0.5 * Math.min(x.k1 - x.k0 || 1, y.k1 - y.k0 || 1); })) kept.push(x); });
    const keep = new Set(kept.map(x => x.e));
    G.ind.pat.slice().sort((a, b) => a[0] - b[0]).forEach(e => { const [i, code, d, lvl, tgt, pts, ln] = e; if (!pts || !keep.has(e)) return;
      const j = i + pre, k0 = Math.min(...pts.map(p => p[0])) + pre, xa = X(k0), xb = X(j); if (xa == null || xb == null || xb < -20 || xa > W + 20) return;
      const col = d > 0 ? '#4ade80' : d < 0 ? '#f87171' : '#facc15';
      (ln || []).forEach(([a, ya, b2, yb]) => { const x1 = X(a + pre), y1 = Y(a + pre, ya), x2 = X(b2 + pre), y2 = Y(b2 + pre, yb);
        if ([x1, y1, x2, y2].every(v => v != null)) out.push(`<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${col}" stroke-opacity=".8" stroke-width="1.2"/>`); });
      const pp = pts.map(([k, y]) => [X(k + pre), Y(k + pre, y)]).filter(p => p[0] != null && p[1] != null);
      if (pp.length > 1) out.push(`<polyline points="${pp.map(p => p.join(',')).join(' ')}" fill="none" stroke="${col}" stroke-opacity=".35" stroke-width="1" stroke-dasharray="3 3"/>`);
      const yb = Y(j, lvl); if (yb != null) out.push(`<circle cx="${xb}" cy="${yb}" r="3.5" fill="${col}"/>`);
      if (tgt != null) { const len = Math.max(10, j - k0), xt = X(j + len), yt = Y(j, tgt);
        if (xt != null && yt != null) { out.push(`<line x1="${xb}" y1="${yt}" x2="${xt}" y2="${yt}" stroke="${col}" stroke-width="1.2" stroke-dasharray="5 4"/>`);
          if (yb != null) out.push(`<line x1="${xb}" y1="${yb}" x2="${xb}" y2="${yt}" stroke="${col}" stroke-opacity=".5" stroke-width="1" stroke-dasharray="2 3"/>`);
          if (xt - xb > 50) out.push(`<text x="${xt - 2}" y="${yt - 3}" fill="${col}" font-size="10" text-anchor="end">Ziel ${price(MCTX.lv(Math.min(G.n - 1, j), tgt))}</text>`); } }
      const top = Math.min(...pp.map(p => p[1])), wpx = xb - xa, full = wpx > 90 && xa - lastLab > 40;
      if (pp.length) { const ly = Math.max(10, top - 5 - (xa - lastLab < 30 ? 12 : 0));      // Beschriftung versetzen, wenn sie die vorige berühren würde
        out.push(`<text x="${xa}" y="${ly}" fill="${col}" font-size="${full ? 11 : 10}" font-weight="600" paint-order="stroke" stroke="${CHC().bg}" stroke-width="3">${esc(full ? (names[code] || code) : code)}</text>`); lastLab = xa + (full ? 120 : 24); }
    });
  }
  // Zielzonen jetzt: Kasten aus Preisbereich × Zeitfenster (offene Chartmuster: beide Ausbruchs-Szenarien; laufende Elliott-Zählungen).
  // Sichtbar, wenn „Zielzonen“ gewählt ist oder Chartmuster/Elliott im Chart eingeblendet sind. Zukunftsteil kräftiger.
  if (G.ind && (zoneMode === 'ziel' || ovs.has('Chartmuster') || ovs.has('Elliott-Wellen'))) {
    const ts = G.pc.timeScale(), X = l => { const x = ts.logicalToCoordinate(l); return x == null ? null : x + ox; },
      Yp = p => { const y = G.cs.priceToCoordinate(MCTX.lv(G.n - 1, p)); return y == null ? null : y + oy; }, xNow = X(G.n - 1);
    // bisherige Quote je Szenario (dieser Coin, dieser Zeitrahmen): selten erreichte Ziele blass zeichnen
    let TS = G.ind._tgS; if (!TS || TS.n !== G.T.c.length) { const X0 = {}; try { tgtCollect(G.ind, G.T, ctf, X0); } catch (e) {} TS = G.ind._tgS = {n: G.T.c.length, S: X0[ctf] || {}}; }
    scenNow(G.ind, G.T).concat(zoneMode === 'ziel' ? cycBandZones(G.T) : []).filter(o => o.t !== 'X').filter(o => o.t === 'C' || zoneMode === 'ziel' || (o.t === 'M' && ovs.has('Chartmuster')) || (o.t === 'E' && ovs.has('Elliott-Wellen'))).forEach(o => {
      const col = o.d > 0 ? '#22c55e' : '#ef4444', y1 = Yp(o.a), y2 = Yp(o.b); if (y1 == null || y2 == null) return;
      const st = TS.S[o.key], qq = st && st.n >= 10 ? Math.round(100 * (st.wende + st.durch) / st.n) : null, fade = qq != null && qq < 35 ? 0.35 : 1;
      const lab = o.lab + (qq != null ? ` · bisher ${qq} % erreicht` : st && st.n ? ` · erst ${st.n} Fälle` : '');
      let xa = X(o.w0), xb = X(o.w1); if (xa == null || xb == null) return; xa = Math.max(0, xa); xb = Math.min(W, xb); if (xb <= xa + 2) return;
      const yt = Math.min(y1, y2), h = Math.max(3, Math.abs(y2 - y1)), xs = X(o.j);
      if (xs != null && xs < xa) out.push(`<line x1="${Math.max(0, xs)}" y1="${yt + h / 2}" x2="${xa}" y2="${yt + h / 2}" stroke="${col}" stroke-opacity=".35" stroke-dasharray="2 4"/>`);
      const xf = xNow == null ? xa : Math.max(xa, Math.min(xb, xNow));
      if (xf > xa) out.push(`<rect x="${xa}" y="${yt}" width="${xf - xa}" height="${h}" fill="${col}" fill-opacity="${(.10 * fade).toFixed(3)}" stroke="${col}" stroke-opacity="${(.45 * fade).toFixed(3)}" stroke-dasharray="4 3"/>`);
      if (xb > xf) out.push(`<rect x="${xf}" y="${yt}" width="${xb - xf}" height="${h}" fill="${col}" fill-opacity="${(.24 * fade).toFixed(3)}" stroke="${col}" stroke-width="1.4" stroke-opacity="${(.9 * fade).toFixed(3)}"${fade < 1 ? ' stroke-dasharray="4 3"' : ''}/>`);
      const ys = o.stop == null ? null : Yp(o.stop); if (ys != null) out.push(`<line x1="${xa}" y1="${ys}" x2="${xb}" y2="${ys}" stroke="#94a3b8" stroke-opacity=".55" stroke-dasharray="2 3"/>`);
      out.push(`<text x="${Math.min(W - 4, xb - 3)}" y="${o.d > 0 ? yt - 3 : yt + h + 11}" fill="${col}" fill-opacity="${fade < 1 ? .6 : 1}" font-size="10" text-anchor="end" paint-order="stroke" stroke="${CHC().bg}" stroke-width="3">${esc(lab)}</text>`); });
  }
  // eigene Linien
  DRW.lines.forEach(L => { const [x1, y1, x2, y2] = lnXY(L); if ([x1, y1, x2, y2].some(v => v == null)) return;
    const col = LTYPE[L.k][1], sel = L.id === DRW.sel, a = [x1 + ox, y1 + oy, x2 + ox, y2 + oy];
    // nach rechts verlängert (gestrichelt): so gilt die Linie auch für künftige Kerzen
    const dx = a[2] - a[0], ext = dx > 2 ? [a[2], a[3], W, a[3] + (a[3] - a[1]) / dx * (W - a[2])] : null;
    out.push(`<line x1="${a[0]}" y1="${a[1]}" x2="${a[2]}" y2="${a[3]}" stroke="${col}" stroke-width="${sel ? 2.6 : 2}"/>`);
    if (ext) out.push(`<line x1="${ext[0]}" y1="${ext[1]}" x2="${ext[2]}" y2="${ext[3]}" stroke="${col}" stroke-opacity=".5" stroke-width="1.4" stroke-dasharray="6 4"/>`);
    if (sel || DRW.on) [[a[0], a[1]], [a[2], a[3]]].forEach(([x, y]) => out.push(`<circle cx="${x}" cy="${y}" r="${sel ? 7 : 4}" fill="${CHC().dot}" stroke="${col}" stroke-width="2"/>`));
    if (sel) out.push(`<circle cx="${(a[0] + a[2]) / 2}" cy="${(a[1] + a[3]) / 2}" r="6" fill="${col}" fill-opacity=".35" stroke="${col}"/>`); });
  if (DRW.on && DRW.p1) { const ts = G.pc.timeScale(), x = ts.logicalToCoordinate(DRW.p1.l), y = G.cs.priceToCoordinate(DRW.p1.pd);
    if (x != null && y != null) out.push(`<circle cx="${x + ox}" cy="${y + oy}" r="5" fill="#facc15"/>`); }
  sv.innerHTML = out.join('');
}
// Zeiger-Ereignisse im Zeichenmodus (vom Kurs-Fenster weitergereicht)
function drwDown(e){
  const q = pointAt(e); if (!q) return; const r0 = $('ch0').getBoundingClientRect(), px = e.clientX - r0.left, py = e.clientY - r0.top;
  const ts = G.pc.timeScale(), l = ts.coordinateToLogical(px), pd = G.cs.coordinateToPrice(py);
  // Anfasser der ausgewählten Linie?
  const S = DRW.lines.find(x => x.id === DRW.sel);
  if (S) { const [x1, y1, x2, y2] = lnXY(S);
    if (x1 != null && Math.hypot(px - x1, py - y1) < 24) { DRW.drag = {id: S.id, end: 1}; return; }
    if (x2 != null && Math.hypot(px - x2, py - y2) < 24) { DRW.drag = {id: S.id, end: 2}; return; } }
  // Linie getroffen?
  const hit = DRW.lines.map(L => { const [x1, y1, x2, y2] = lnXY(L); return [L, x1 == null || y1 == null || x2 == null || y2 == null ? 1e9 : segDist(px, py, x1, y1, x2, y2)]; })
    .sort((a, b) => a[1] - b[1])[0];
  if (hit && hit[1] < 16) { DRW.sel = hit[0].id; DRW.p1 = null;
    DRW.drag = {id: hit[0].id, end: 0, l0: l, p0: pd, L0: Object.assign({}, hit[0])}; drwBar(); drwRender(); return; }
  if (DRW.sel) { DRW.sel = null; drwBar(); drwRender(); return; }
  if (!DRW.p1) { DRW.p1 = {l, pd}; drwBar(); drwRender(); return; }
  const a = DRW.p1, L = {id: Date.now().toString(36), t1: tOf(a.l), p1: a.pd / fxR(a.l), t2: tOf(l), p2: pd / fxR(l), k: 'T', at: Math.floor(Date.now() / 1000)};
  if (L.t2 < L.t1) [L.t1, L.p1, L.t2, L.p2] = [L.t2, L.p2, L.t1, L.p1];
  L.k = Math.abs(L.p2 / L.p1 - 1) < 0.02 ? (pd < G.T.c[G.n - 1][4] ? 'S' : 'R') : 'T';
  DRW.lines.push(L); DRW.p1 = null; DRW.sel = L.id; linesSave(DRW.lines); drwBar(); drwRender(); show(true);
}
function drwMove(e){
  if (!DRW.drag) return false; const r0 = $('ch0').getBoundingClientRect(), px = e.clientX - r0.left, py = e.clientY - r0.top;
  const ts = G.pc.timeScale(), l = ts.coordinateToLogical(px), pd = G.cs.coordinateToPrice(py); if (l == null || pd == null) return true;
  const L = DRW.lines.find(x => x.id === DRW.drag.id); if (!L) return true;
  if (DRW.drag.end === 1) { L.t1 = tOf(l); L.p1 = pd / fxR(l); }
  else if (DRW.drag.end === 2) { L.t2 = tOf(l); L.p2 = pd / fxR(l); }
  else { const o = DRW.drag.L0, dl = l - DRW.drag.l0, f = pd / DRW.drag.p0, l1 = liOf(o.t1) + dl, l2 = liOf(o.t2) + dl;
    L.t1 = tOf(l1); L.t2 = tOf(l2); L.p1 = o.p1 * f; L.p2 = o.p2 * f; }      // verschieben: Länge und Winkel (im Log-Maß) bleiben
  DRW.moved = true; drwRender(); return true;
}
function drwUp(){ if (!DRW.drag) return; const L = DRW.lines.find(x => x.id === DRW.drag.id); DRW.drag = null;
  if (L && L.t2 < L.t1) [L.t1, L.p1, L.t2, L.p2] = [L.t2, L.p2, L.t1, L.p1];
  if (DRW.moved) { linesSave(DRW.lines); DRW.moved = false; show(true); } }
document.addEventListener('click', e => {
  const b = e.target.closest('#drwbar button'); if (!b) return;
  const L = DRW.lines.find(x => x.id === DRW.sel);
  if (b.dataset.dk && L) { L.k = b.dataset.dk; linesSave(DRW.lines); }
  else if (b.dataset.da === 'del' && L) { DRW.lines = DRW.lines.filter(x => x !== L); DRW.sel = null; linesSave(DRW.lines); }
  else if (b.dataset.da === 'copy' && L) {   // gleich lange Linie im gleichen Winkel, etwas versetzt – dann mit dem Finger verschieben
    const l1 = liOf(L.t1), l2 = liOf(L.t2), sh = Math.max(3, (l2 - l1) * 0.5);
    const C = Object.assign({}, L, {id: Date.now().toString(36), t1: tOf(l1 + sh), t2: tOf(l2 + sh), at: Math.floor(Date.now() / 1000)});
    DRW.lines.push(C); DRW.sel = C.id; linesSave(DRW.lines); hint('Kopie erstellt – in der Mitte anfassen und an die gewünschte Stelle ziehen'); }
  else if (b.dataset.da === 'done') DRW.sel = null;
  else if (b.dataset.da === 'ltdef') { minLT = 2; store('minLT', 2); LW = 15; store('lw', 15); DRW.ver++; hint('Linien: Gewicht 15 %, zählt ab 2 Berührungen'); show(true); }
  else if (b.dataset.da === 'off') { DRW.on = false; DRW.sel = null; DRW.p1 = null; picSync(); }
  drwBar(); drwRender(); if (b.dataset.dk || b.dataset.da === 'del') show(true);
});
document.addEventListener('change', e => { if (e.target.id !== 'ltIn') return; minLT = Math.max(1, Math.min(10, +e.target.value || 2)); store('minLT', minLT); DRW.ver++; show(true); });
document.addEventListener('change', e => { if (e.target.id !== 'lwIn') return; LW = Math.max(0, Math.min(50, +e.target.value || 0)); store('lw', LW); DRW.ver++; show(true); });
$('tgDraw').addEventListener('click', () => { DRW.on = !DRW.on; DRW.sel = null; DRW.p1 = null; picSync(); drwBar(); drwRender();
  hint(DRW.on ? 'Zeichnen: zwei Punkte antippen = Linie. Linie antippen = Endpunkte ziehen, verschieben, kopieren, löschen.' : 'Zeichnen beendet'); });
// Teil-Score „Eigene Linien“ je Kerze: Ausbruch über Widerstand / Trendlinie von unten = Kauf, Bruch unter Unterstützung = Verkauf,
// dicht unter einem Widerstand = eher Verkauf, dicht über einer Unterstützung = eher Kauf. Jede Linie zählt erst ab dem Tag,
// an dem sie gezeichnet wurde (kein Rückblick im Backtest).
function linesScore(T, lines){
  const c = T.c, n = c.length, out = new Array(n).fill(null); if (!lines.length) return out;
  const tIdx = t => { let a = 0, b = n - 1; if (t >= c[n - 1][0]) return n - 1 + (t - c[n - 1][0]) / SEC[ctf]; while (a < b) { const m = (a + b) >> 1; if (c[m][0] < t) a = m + 1; else b = m; } return a; };
  const Ls = lines.map(L => { const o = {k: L.k, l1: tIdx(L.t1), l2: tIdx(L.t2), p1: Math.log(L.p1), p2: Math.log(L.p2), from: Math.max(tIdx(L.at), tIdx(L.t1))};
    o.tch = touches(T, j => Math.exp(o.p1 + (o.p2 - o.p1) * (o.l2 === o.l1 ? 0 : (j - o.l1) / (o.l2 - o.l1))), o.l1, n - 1); return o; });
  // Gewicht je Linie zum Zeitpunkt i: erst ab minLT Berührungen; mehr und genauere Berührungen zählen mehr (nur Berührungen vor i)
  const lw = (L, i) => { let t = 0, a = 0; for (const q of L.tch) { if (q[0] >= i) break; t++; a += q[1]; }
    if (t < minLT) return 0; return Math.min(2.5, 0.6 + 0.3 * t) * (0.5 + 0.5 * a / t); };
  for (let i = 1; i < n; i++) { let s = 0, any = false;
    for (const L of Ls) { if (i < L.from) continue; const wl = lw(L, i); if (!wl) continue; any = true;
      const at = j => Math.exp(L.p1 + (L.p2 - L.p1) * (L.l2 === L.l1 ? 0 : (j - L.l1) / (L.l2 - L.l1)));
      const y = at(i), y0 = at(i - 1), cl = c[i][4], c0 = c[i - 1][4], dist = cl / y - 1;
      if (c0 <= y0 && cl > y) s += wl * (L.k === 'S' ? 0.4 : 1);            // Ausbruch nach oben
      else if (c0 >= y0 && cl < y) s -= wl * (L.k === 'R' ? 0.4 : 1);       // Bruch nach unten
      else if (dist < 0 && dist > -0.015 && L.k !== 'S') s -= wl * 0.35;     // knapp unter Widerstand
      else if (dist > 0 && dist < 0.015 && L.k !== 'R') s += wl * 0.35;      // knapp über Unterstützung
    }
    if (!any) continue;
    // Ausbrüche klingen über 5 Kerzen ab
    const prev = out[i - 1] == null ? 0 : (out[i - 1] - 50) / 45;
    out[i] = 50 + 45 * Math.max(-1, Math.min(1, s + prev * 0.7 * (Math.abs(s) < 0.5 ? 1 : 0)));
  }
  return out;
}
function zBlend(T, z){
  if (!z || !T || !T._sym || !LW) return z;
  const lines = linesGet(T._sym, ctf); if (!lines.length) return z;
  const key = `${ssrc}|${mode}|${ctf}|${LW}|${minLT}|${DRW.ver}|${z.length}|${T.c.length}`;
  if (T._lz && T._lz.key === key && T._lz.src === z) return T._lz.z;
  const R = T._raw || T, ls = linesScore(R, lines), w = LW / 100;
  const out = z.map((v, i) => v == null || ls[i] == null ? v : (1 - w) * v + w * ls[i]);
  T._lz = {key, src: z, z: out, ls}; return out;
}

// ---------------- Messen: 1 Finger = Start fest, Ende folgt; 2 Finger = jeder Finger hält einen Punkt
let M = null;
const fingers = new Map(), fpos = new Map();
let edgeT = null;
// Beim Messen: Finger am linken/rechten Rand → Chart zoomt heraus, damit weiter gemessen werden kann;
// zwei Finger ganz nah beieinander → Chart zoomt hinein.
function edgeTick(){
  if (!G || !M || !M.moved || !fingers.size) { clearInterval(edgeT); edgeT = null; return; }
  const r = $('ch0').getBoundingClientRect(), W = plotWidth(), pts = [...fingers.keys()].map(id => fpos.get(id)).filter(Boolean);
  let act = false;
  pts.forEach(p => { const x = p.x - r.left;
    if (x < 26) { view.bars *= 1.05; act = true; }
    else if (x > W - 26) { const add = view.bars * 0.05; view.bars += add; view.to += add; act = true; } });
  if (pts.length === 2 && Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) < 48) { view.bars = Math.max(MINB, view.bars * 0.95); act = true; }
  if (!act) return;
  clampView(); applyView();
  fingers.forEach((role, id) => { const p = fpos.get(id); const q = p && pointAt({clientX: p.x + (M.off && role === M.drag ? M.off.x : 0), clientY: p.y + (M.off && role === M.drag ? M.off.y : 0)}); if (q) M[role] = q; });
  drawM();
}
function timeOf(l){
  if (l >= 0 && l < G.n) return G.T.c[Math.round(l)][0];
  const step = SEC[ctf];
  return l < 0 ? G.T.c[0][0] + l * step : G.T.c[G.n - 1][0] + (l - G.n + 1) * step;
}
function pointAt(e){
  const r = $('ch0').getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
  const l = G.pc.timeScale().coordinateToLogical(x), p = G.cs.coordinateToPrice(y);
  if (l == null || p == null) return null;
  return {l: Math.round(l), p};
}
function vline(idx){
  const el = $('vln'); if (!el) return;
  const x = idx == null || idx < 0 || idx >= (G.nf || G.n) ? null : G.pc.timeScale().timeToCoordinate(G.tx[idx]);
  if (x == null) { el.style.display = 'none'; return; }
  el.style.display = ''; el.style.left = ($('ch0').getBoundingClientRect().left - $('cwrap').getBoundingClientRect().left + x) + 'px';
}
function xplHide(){ try { if (G && G.xpl) G.xpl.applyOptions({lineVisible: false, axisLabelVisible: false}); } catch (e) {} }
function cross(idx, priceVal){
  vline(idx);
  G.charts.forEach(c => {
    if (idx < 0 || idx >= (G.nf || G.n)) { c.chart.clearCrosshairPosition(); if (c.kind === 'price') xplHide(); return; }
    const t = G.tx[idx], fut = idx >= G.n;      // auch in der Zukunft (rechts der letzten Kerze)
    if (c.kind === 'price') { c.chart.setCrosshairPosition(priceVal ?? (fut ? G.T.c[G.n - 1][4] : G.T.c[idx][4]), t, c.series);
      // Schlusskurs der Kerze unter dem Finger als Linie mit Preis an der Skala
      const pv = G.T.c[Math.min(idx, G.n - 1)][4];
      try { if (!G.xpl) G.xpl = c.series.createPriceLine({price: pv, color: '#facc15', lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: fut ? 'zuletzt' : ''});
        else G.xpl.applyOptions({price: pv, lineVisible: true, axisLabelVisible: true, title: fut ? 'zuletzt' : ''}); } catch (e) {} }
    else if (c.vals && c.vals[idx] != null) c.chart.setCrosshairPosition(c.vals[idx], t, c.series);
    else c.chart.clearCrosshairPosition();
  });
  labels(idx);
}
// Schild über dem Finger (gut eine Daumenbreite höher); passt es oben nicht hin, rutscht es zur Seite
function bubPos(P, W, half){
  const lift = 64;
  if (P.y - lift > 44) return {left: Math.min(Math.max(P.x, half), W - half), top: P.y - lift};
  const side = P.x > W / 2 ? P.x - half - 46 : P.x + half + 46;
  return {left: Math.min(Math.max(side, half), W - half), top: Math.max(48, P.y + 22)};
}
function ohlcRow(i){ const el = $('ohlc'); if (!el) return; if (!G || !G.T || !G.T.c.length) { el.innerHTML = ''; return; }
  const k = G.T.c[i == null ? G.T.c.length - 1 : Math.max(0, Math.min(G.T.c.length - 1, i))]; if (!k) { el.innerHTML = ''; return; }
  const ch = k[1] ? (k[4] / k[1] - 1) * 100 : null, cl = ch == null ? '' : ch >= 0 ? 'up' : 'dn';
  el.innerHTML = `<span class="mut">${i == null ? 'letzte Kerze' : esc(fmtDate(k[0]))}</span> E <b>${price(toC(k[1], k[0]))}</b> H <b>${price(toC(k[2], k[0]))}</b> T <b>${price(toC(k[3], k[0]))}</b> S <b class="${cl}">${price(toC(k[4], k[0]))}</b>${ch == null ? '' : ` <b class="${cl}">${pct(ch)}</b>`}`;
  const si = G.simInfo, ii = i == null ? null : Math.round(i), hit = si && ii != null ? [ii, ii - 1, ii + 1, ii - 2, ii + 2].find(q => si.has(q)) : null;
  if (hit != null) el.innerHTML += `<div class="ohtr"><span class="mut">${esc(fmtDate(G.T.c[hit][0]))}:</span> ${si.get(hit)}</div>`; }
function drawM(){
  const layer = $('ml'); if (!layer) return; layer.innerHTML = '';
  if (!G || !M) { if (G) { vline(null); xplHide(); } return; }
  const ts = G.pc.timeScale(), pos = q => ({x: ts.logicalToCoordinate(q.l), y: G.cs.priceToCoordinate(q.p)});
  const B = M.b, inData = B.l >= 0 && B.l < (G.nf || G.n);
  if (inData) cross(B.l, B.p); else { G.charts.forEach(c => c.chart.clearCrosshairPosition()); vline(null); xplHide(); }
  const pb = pos(B), W = $('cwrap').clientWidth; let html = '', res = '';
  if (M.moved) {
    const pa = pos(M.a), lo = M.a.l <= B.l ? M.a : B, hi = M.a.l <= B.l ? B : M.a;
    const up = hi.p >= lo.p, col = up ? '#22c55e' : '#ef4444';
    const dp = hi.p - lo.p, pc_ = dp / lo.p * 100, bars = hi.l - lo.l, d = dur(bars * SEC[ctf]);
    if (pa.x != null && pb.x != null && pa.y != null && pb.y != null)
      html += `<div class="rect" style="left:${Math.min(pa.x, pb.x)}px;top:${Math.min(pa.y, pb.y)}px;width:${Math.abs(pb.x - pa.x)}px;height:${Math.abs(pb.y - pa.y)}px;border-color:${col};background:${col}22"></div>
        <div class="dot" style="left:${pa.x}px;top:${pa.y}px;background:#60a5fa"></div><div class="dot" style="left:${pb.x}px;top:${pb.y}px;background:${col}"></div>`;
    res = `<b style="color:${col}">${pct(pc_)}</b> (${dp >= 0 ? '+' : '−'}${price(Math.abs(dp))}) · ${bars} Kerzen · ${d}`;
    const H0 = $('ch0').clientHeight;
    const tag = (q, P, c2, role) => { if (P.x == null || P.y == null) return '';
      const bp = bubPos(P, W, 70), act = M.drag === role ? ' grab' : '';
      return `<div class="bub sm${act}" data-role="${role}" style="left:${bp.left}px;top:${bp.top}px;border-color:${c2}"><b>${price(q.p)}</b><br>${fmtDate(timeOf(q.l))}<i>✥</i></div>`; };
    html += tag(M.a, pa, '#60a5fa', 'a') + tag(B, pb, col, 'b');
    if (pa.x != null && pb.x != null && pa.y != null && pb.y != null) {
      const cx = Math.min(Math.max((pa.x + pb.x) / 2, 70), W - 70), cy = Math.min(Math.max((pa.y + pb.y) / 2 + 14, 30), H0 - 10);
      html += `<div class="bub mid" style="left:${cx}px;top:${cy}px;border-color:${col}"><b style="color:${col}">${pct(pc_)}</b><br>${d}</div>`;
    }
  } else if (pb.x != null && pb.y != null) {
    // v62: kein Schild mehr mitten im Chart – Preis als Schild auf der Preisachse, Datum unten auf der Zeitachse,
    // Eröffnung/Hoch/Tief/Schluss der Kerze in einer Zeile über dem Chart
    const H0 = $('ch0').clientHeight, dl = fmtDate(timeOf(B.l)) + (SEC[ctf] < 86400 ? ' ' + new Date(timeOf(B.l) * 1000).toLocaleTimeString('de-DE', {hour: '2-digit', minute: '2-digit'}) : '');
    html += `<div class="axtag py" style="top:${Math.max(0, Math.min(H0 - 20, pb.y - 10))}px">${price(B.p)}</div>`;
    html += `<div class="axtag dx" style="left:${Math.max(2, Math.min(W - 120, pb.x - 55))}px;top:${H0 - 20}px">${esc(dl)}</div>`;
    res = `<span style="color:var(--acc)">${price(B.p)} · ${esc(dl)}</span>`;
  }
  layer.innerHTML = html; $('mres').innerHTML = res; ohlcRow(M && !M.moved && inData ? Math.round(B.l) : null);
}
document.addEventListener('click', e => { const b = e.target.closest && e.target.closest('.zbtn button'); if (!b || !G) return; e.preventDefault();
  const r0 = $('ch0').getBoundingClientRect(), z = b.dataset.z;
  if (z === 'v+') priceZoom(1.25, r0.height / 2); else if (z === 'v-') priceZoom(0.8, r0.height / 2);
  else if (z === 'h+') timeZoom(1.3, plotWidth() * 0.85); else timeZoom(1 / 1.3, plotWidth() * 0.85); });
function bindTouch(){
  document.querySelectorAll('#cwrap .touch').forEach(el => {
    const i = +el.dataset.i;
    if (i === 0) {
      el.addEventListener('pointerdown', e => {
        if (!G) return; e.preventDefault(); cap(el, e);
        if (DRW.on) { drwDown(e); return; }
        if (!measOn && gestDown(e)) return;
        fpos.set(e.pointerId, {x: e.clientX, y: e.clientY});
        if (!edgeT) edgeT = setInterval(edgeTick, 90);
        const q = pointAt(e); if (!q) return;
        // Offene Messung: Blase (oder Punkt) greifen = diesen Messpunkt nachjustieren, der andere bleibt stehen
        if (fingers.size === 0 && M && M.moved) {
          const hit = [...document.querySelectorAll('#ml .bub[data-role]')].find(b => { const r = b.getBoundingClientRect();
            return e.clientX >= r.left - 10 && e.clientX <= r.right + 10 && e.clientY >= r.top - 10 && e.clientY <= r.bottom + 10; });
          const ts = G.pc.timeScale(), r0 = $('ch0').getBoundingClientRect();
          const near = ['a', 'b'].find(k => { const x = ts.logicalToCoordinate(M[k].l), y = G.cs.priceToCoordinate(M[k].p);
            return x != null && y != null && Math.hypot(e.clientX - r0.left - x, e.clientY - r0.top - y) < 26; });
          const role = hit ? hit.dataset.role : near;
          if (role) {
            const x = ts.logicalToCoordinate(M[role].l), y = G.cs.priceToCoordinate(M[role].p);
            M.off = {x: r0.left + x - e.clientX, y: r0.top + y - e.clientY};   // Punkt springt nicht unter den Finger
            M.drag = role; fingers.set(e.pointerId, role); drawM(); return;
          }
        }
        if (fingers.size === 0 || !M || (measOn && fingers.size === 0)) { fingers.clear(); fingers.set(e.pointerId, 'b'); M = {a: q, b: q, moved: measOn, x0: e.clientX, y0: e.clientY}; }
        else if (fingers.size === 1) { fingers.set(e.pointerId, 'a'); M.a = q; M.moved = true; }
        drawM();
      });
      el.addEventListener('pointermove', e => {
        if (!G) return;
        if (DRW.on) { drwMove(e); return; }
        if (!measOn && gestMove(e)) return;
        if (fpos.has(e.pointerId)) fpos.set(e.pointerId, {x: e.clientX, y: e.clientY});
        const role = fingers.get(e.pointerId);
        const q = M && M.drag && role === M.drag && M.off ? pointAt({clientX: e.clientX + M.off.x, clientY: e.clientY + M.off.y}) : pointAt(e);
        if (!q) return;
        if (!role) { if (e.pointerType === 'mouse' && fingers.size === 0 && !(M && M.moved && !M.hover)) { M = {a: q, b: q, moved: false, hover: true}; drawM(); } return; }
        M[role] = q;
        if (!M.moved) M.a = q;            // ein Finger: nur Fadenkreuz, kein Messfeld
        drawM();
      });
      ['pointerup', 'pointercancel'].forEach(ev => el.addEventListener(ev, e => { if (DRW.on) { drwUp(); return; } gestUp(e); fingers.delete(e.pointerId); fpos.delete(e.pointerId);
        if (M && M.drag && fingers.size === 0) { M.drag = null; M.off = null; drawM(); } }));
      el.addEventListener('pointerleave', () => { if (M && M.hover) { M = null; drawM(); $('mres').innerHTML = ''; } });
      el.addEventListener('wheel', e => { if (!G) return; e.preventDefault(); const r0 = $('ch0').getBoundingClientRect(), f = e.deltaY > 0 ? 0.87 : 1.15;
        if (e.shiftKey || e.altKey) priceZoom(f, e.clientY - r0.top); else timeZoom(f, e.clientX - r0.left); }, {passive: false});
    } else {
      const mv = e => {
        if (!G) return; const c = G.charts[i]; if (!c) return;
        const r = $('ch' + i).getBoundingClientRect(), l = c.chart.timeScale().coordinateToLogical(e.clientX - r.left);
        if (l == null) return; const j = Math.max(0, Math.min(G.n - 1, Math.round(l)));
        M = null; drawM(); cross(j);
        const v = c.vals ? c.vals[j] : null;
        $('mres').innerHTML = `<span style="color:var(--acc)">${c.kind === 'score' ? 'Score ' + sn(v) : esc(c.name) + ' ' + num(v)}</span> · ${fmtDate(G.T.c[j][0])}`;
      };
      el.addEventListener('pointerdown', e => mv(e));
      el.addEventListener('pointermove', e => { if (e.buttons || e.pointerType !== 'mouse') mv(e); });
    }
  });
  const ps = document.querySelector('#cwrap .cwp .pscroll');
  if (ps) { let pd = null;
    ps.addEventListener('wheel', e => { if (!G) return; e.preventDefault(); const r0 = $('ch0').getBoundingClientRect(); priceZoom(e.deltaY > 0 ? 0.87 : 1.15, e.clientY - r0.top); }, {passive: false});
    // Preisskala rechts mit einem Finger (oder der Maus) hoch/runter ziehen = Kerzen länger/kürzer; Doppeltipp = automatisch
    let lastTap = 0;
    ps.addEventListener('pointerdown', e => { if (!G || e.pointerType !== 'mouse') return; e.preventDefault(); cap(ps, e);
      const now = Date.now(); if (now - lastTap < 320) { prOv = null; picSync(); try { G.pc.priceScale('right').applyOptions({autoScale: true}); } catch (x) {} applyView(); lastTap = 0; pd = null; return; }
      lastTap = now; pd = {y: e.clientY, R: curRange()}; });
    ps.addEventListener('pointermove', e => { if (!pd || !pd.R || (e.pointerType === 'mouse' && !e.buttons)) return; const [lo, hi, h] = pd.R, f = Math.exp((e.clientY - pd.y) / h * 2),
      L0 = Math.log(lo), L1 = Math.log(hi), ym = (L0 + L1) / 2; setPr(Math.exp(ym - (ym - L0) * f), Math.exp(ym + (L1 - ym) * f)); });
    ps.addEventListener('pointerup', () => pd = null);
    ps.addEventListener('dblclick', () => { prOv = null; picSync(); try { G.pc.priceScale('right').applyOptions({autoScale: true}); } catch (e) {} applyView(); }); }
  [$('axt'), $('axtop')].forEach(ax => { if (ax && !ax._b) { ax._b = 1; bindAx(ax); } }); axTop();
}
// v62: Schiebe-/Zoom-Leiste – unten an der Zeitachse und zusätzlich oben über dem Kurs-Chart (klebt beim Scrollen am oberen Rand)
// Leiste unter der festen Kopfzeile kleben lassen (Kopfzeile ist je nach Gerät unterschiedlich hoch)
function axTop(){ const a = $('axtop'), h = document.querySelector('#detail .dh'); if (!a || !h) return; const p = h.getBoundingClientRect();
  const st = getComputedStyle(h).position, side = p.width < window.innerWidth * 0.5; a.style.top = (!side && (st === 'sticky' || st === 'fixed') ? Math.round(p.height) : 0) + 'px'; }
window.addEventListener('resize', axTop); setTimeout(axTop, 500);
function bindAx(ax){
  const axP = new Map(); let axStart = null;
  const begin = () => {
    const pts = [...axP.values()], r = $('cwrap').getBoundingClientRect();
    if (!pts.length) { axStart = null; return; }
    const mx = pts.reduce((a, p) => a + p.x, 0) / pts.length - r.left;
    axStart = {to: view.to, bars: view.bars, mx, d: pts.length > 1 ? Math.abs(pts[0].x - pts[1].x) : 0, n: pts.length};
  };
  ax.addEventListener('pointerdown', e => { if (!G) return; e.preventDefault(); cap(ax, e); axP.set(e.pointerId, {x: e.clientX}); begin(); });
  ax.addEventListener('pointermove', e => {
    if (!G || !axStart || !axP.has(e.pointerId)) return;
    axP.set(e.pointerId, {x: e.clientX});
    const pts = [...axP.values()], r = $('cwrap').getBoundingClientRect(), W = plotWidth();
    const mx = pts.reduce((a, p) => a + p.x, 0) / pts.length - r.left;
    let bars = axStart.bars;
    if (axStart.n > 1 && pts.length > 1) { const d = Math.abs(pts[0].x - pts[1].x); if (axStart.d > 10 && d > 10) bars = axStart.bars * axStart.d / d; }
    const anchor = axStart.to - axStart.bars + axStart.mx / W * axStart.bars;
    bars = Math.max(MINB, Math.min(maxBars(), bars));
    view.bars = bars; view.to = anchor - mx / W * bars + bars; clampView(); applyView();
  });
  ['pointerup', 'pointercancel'].forEach(ev => ax.addEventListener(ev, e => { axP.delete(e.pointerId); begin(); }));
  ax.addEventListener('wheel', e => { if (!G) return; e.preventDefault(); view.bars *= e.deltaY > 0 ? 1.15 : 0.87; clampView(); applyView(); }, {passive: false});
}
let rsT = null;
window.addEventListener('resize', () => { clearTimeout(rsT); rsT = setTimeout(() => { if (cur && cur.data) { header(); show(true); } }, 200); });

document.querySelectorAll('.mseg button').forEach(b => b.classList.toggle('on', b.dataset.m === mode));
setLtf();
explain();
const h0 = parseHash();
if (h0.sym) openCoin(h0.sym, h0.kind ? {kind: h0.kind, name: h0.name} : null); else if (desktop() && D.coins.length) openCoin(D.coins[0].s);
})();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    try:
        run(html=HTML)
    except KeyboardInterrupt:
        sys.exit(1)
