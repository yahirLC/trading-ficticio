"""Bot 24/7 con dinero FICTICIO. GitHub Actions lo corre cada ~15 minutos.

Estrategia: seguimiento de tendencia con cuatro medias de cierres diarios
(7, 20, 50 y 200 dias). Cada media que el precio supera aporta 25% en BTC.
Zona neutral de 1% alrededor de cada media: ahi no se opera, para no quemar
el saldo en comisiones por ruido.

La huella de este archivo queda sellada en el libro; si la estrategia cambia,
aparece un registro "reglas" nuevo.
"""
import hashlib
import json
import os

import simulador as s

MEDIAS = (7, 20, 50, 200)
MARGEN = 0.01
PULSO = os.path.join(os.path.dirname(s.LIBRO), "pulso.json")


def version():
    with open(__file__, "rb") as f:
        return hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()


def medias(t):
    """Medias de velas diarias ya cerradas en el instante t."""
    hoy = t - t % 86400
    velas = sorted(v for v in s.pedir("/products/BTC-USD/candles?granularity=86400") if v[0] < hoy)
    cierres = [v[4] for v in velas]
    if len(cierres) < max(MEDIAS) or velas[-1][0] != hoy - 86400:
        raise SystemExit("Datos diarios incompletos; no se decide nada.")
    return {n: sum(cierres[-n:]) / n for n in MEDIAS}


def elegir(precio, ms, actual):
    """Objetivo nuevo, o el actual si sigue dentro de la zona neutral."""
    peso = 100 / len(ms)
    minimo = peso * sum(precio > m * (1 + MARGEN) for m in ms.values())
    maximo = peso * sum(precio > m * (1 - MARGEN) for m in ms.values())
    return min(max(actual, minimo), maximo)


def ciclo():
    libro = s.leer()
    s.revisar_cadena(libro)
    t = s.ahora()
    d = s.pendiente(libro)
    if d and t >= s.minuto_objetivo(d["epoch"]) + 300:
        s.ejecutar(libro)
        d = None
    if not d:
        reglas = [r for r in libro if r["tipo"] == "reglas"]
        if not reglas or reglas[-1]["bot"] != version():
            s.anotar(libro, "reglas", s.ahora(), bot=version(),
                     detalle="Bot 24/7: medias de 7, 20, 50 y 200 dias, 25% cada una, zona neutral de 1%. "
                             "Sin limite diario de operaciones.")
        actual = [r["objetivo"] for r in libro if r["tipo"] == "decision"][-1]
        ms = medias(t)
        precio = float(s.pedir("/products/BTC-USD/ticker")["price"])
        nuevo = elegir(precio, ms, actual)
        if nuevo != actual:
            detalle = ", ".join(f"{n}d {m:,.0f}" for n, m in ms.items())
            s.decidir(libro, nuevo, f"BTC en {precio:,.0f}; medias: {detalle}. "
                                    f"Paso de {actual:g}% a {nuevo:g}% en BTC.")
        else:
            print(f"Sin cambios: {actual:g}% en BTC, precio {precio:,.2f}")
    s.auditar(libro)
    # Pulso como maximo una vez por hora, para no llenar el historial de commits.
    try:
        with open(PULSO, encoding="utf-8") as f:
            ultimo = json.load(f)["epoch"]
    except (OSError, ValueError, KeyError):
        ultimo = 0
    if t - ultimo >= 3300:
        with open(PULSO, "w", encoding="utf-8", newline="\n") as f:
            json.dump({"epoch": t, "auditoria": "ok", "registros": len(libro)}, f)


if __name__ == "__main__":
    ciclo()
