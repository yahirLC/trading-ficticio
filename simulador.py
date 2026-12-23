"""Simulador de trading con dinero FICTICIO y precios reales de BTC-USD (Coinbase).

  python simulador.py iniciar                 abre la cuenta ficticia
  python simulador.py mercado                 muestra solo velas diarias ya cerradas y el precio actual
  python simulador.py decidir 50 "motivo"     sella la decision: tener 50% en BTC
  python simulador.py ejecutar                ejecuta la decision pendiente
  python simulador.py estado                  saldo y comparacion con comprar y mantener
  python simulador.py auditar                 verifica sellos, precios y saldos

Reglas contra trampas:
  1. La decision se sella con la hora del servidor de Coinbase, no la de esta PC.
  2. Se ejecuta a la apertura de la primera vela de 1 minuto que empiece al menos
     5 minutos despues del sello. Ejecutar mas tarde no cambia el precio.
  3. Una sola decision pendiente a la vez. No se puede cancelar ni cambiar.
     (Hasta el primer registro "reglas" el limite era ademas una por dia UTC.)
  4. Cada registro contiene la huella del anterior: editar uno rompe la cadena.
"""
import hashlib
import json
import math
import os
import sys
import urllib.request
from datetime import datetime, timezone

API = "https://api.exchange.coinbase.com"
LIBRO = os.environ.get("SIM_LIBRO") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "docs", "libro.jsonl")
CAPITAL = 10_000.0
COMISION = 0.006       # 0.6% por operacion
DESLIZAMIENTO = 0.0005  # 0.05% en contra
ESPERA = 300           # segundos entre el sello y la ejecucion


def pedir(ruta):
    req = urllib.request.Request(API + ruta, headers={"User-Agent": "simulador-papel"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def ahora():
    return int(float(pedir("/time")["epoch"]))


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def huella(reg):
    limpio = {k: v for k, v in reg.items() if k != "huella"}
    return hashlib.sha256(json.dumps(limpio, sort_keys=True).encode()).hexdigest()


def leer():
    if not os.path.exists(LIBRO):
        return []
    with open(LIBRO, encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def revisar_cadena(libro):
    previa = "0" * 64
    for i, r in enumerate(libro):
        if r["n"] != i or r["previa"] != previa or r["huella"] != huella(r):
            sys.exit(f"TRAMPA DETECTADA: el registro {i} fue alterado")
        previa = r["huella"]


def anotar(libro, tipo, t, **datos):
    reg = {"n": len(libro), "tipo": tipo, "epoch": t, "hora": iso(t),
           "previa": libro[-1]["huella"] if libro else "0" * 64, **datos}
    reg["huella"] = huella(reg)
    with open(LIBRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(reg) + "\n")
    libro.append(reg)
    return reg


def primera_vela(desde):
    """Apertura de la primera vela de 1 minuto con inicio >= desde (None si no hay)."""
    velas = pedir(f"/products/BTC-USD/candles?granularity=60&start={iso(desde)}&end={iso(desde + 3600)}")
    validas = sorted(v for v in velas if v[0] >= desde)
    return (int(validas[0][0]), float(validas[0][3])) if validas else None


def minuto_objetivo(t_sello):
    return math.ceil((t_sello + ESPERA) / 60) * 60


def rebalancear(usd, btc, objetivo, precio):
    """Lleva la cartera a objetivo% en BTC. Devuelve usd, btc, comision."""
    diferencia = (usd + btc * precio) * objetivo / 100 - btc * precio
    if diferencia > 0:
        gasto = min(diferencia, usd)  # incluye la comision
        comision = gasto * COMISION / (1 + COMISION)
        return usd - gasto, btc + (gasto - comision) / (precio * (1 + DESLIZAMIENTO)), comision
    vendido = btc if objetivo == 0 else min(-diferencia / precio, btc)
    bruto = vendido * precio * (1 - DESLIZAMIENTO)
    comision = bruto * COMISION
    return usd + bruto - comision, btc - vendido, comision


def saldos(libro):
    """Recalcula la cartera desde cero a partir de decisiones y precios."""
    usd, btc, ref_btc = CAPITAL, 0.0, None
    objetivo = None
    for r in libro:
        if r["tipo"] == "decision":
            objetivo = r["objetivo"]
        elif r["tipo"] == "ejecucion":
            if ref_btc is None:
                ref_btc = rebalancear(CAPITAL, 0.0, 100, r["precio"])[1]
            usd, btc, _ = rebalancear(usd, btc, objetivo, r["precio"])
    return usd, btc, ref_btc


def pendiente(libro):
    return libro[-1] if libro and libro[-1]["tipo"] == "decision" else None


def iniciar(libro):
    if libro:
        sys.exit("La cuenta ya existe; no se puede reiniciar.")
    r = anotar(libro, "inicio", ahora(), capital=CAPITAL, comision=COMISION,
               deslizamiento=DESLIZAMIENTO, espera=ESPERA)
    print(f"Cuenta ficticia abierta con ${CAPITAL:,.2f}. Huella: {r['huella']}")


def mercado(_):
    t = ahora()
    hoy = t - t % 86400
    velas = sorted(v for v in pedir("/products/BTC-USD/candles?granularity=86400") if v[0] < hoy)
    cierres = [v[4] for v in velas]
    print("Fecha UTC        minimo     maximo     cierre")
    for v in velas[-20:]:
        print(f"{iso(v[0])[:10]}  {v[1]:>10,.2f} {v[2]:>10,.2f} {v[4]:>10,.2f}")
    for n in (7, 20, 50, 200):
        if len(cierres) >= n:
            print(f"Media {n:>3} dias: {sum(cierres[-n:]) / n:,.2f}")
    print(f"Precio actual ({iso(t)}): {float(pedir('/products/BTC-USD/ticker')['price']):,.2f}")


def decidir(libro, objetivo, motivo):
    if not libro:
        sys.exit("Primero abre la cuenta: iniciar")
    if pendiente(libro):
        sys.exit("Ya hay una decision sellada pendiente; no se puede cambiar.")
    if not 0 <= objetivo <= 100:
        sys.exit("El objetivo debe estar entre 0 y 100.")
    t = ahora()
    r = anotar(libro, "decision", t, objetivo=objetivo, motivo=motivo)
    print(f"Sellada {r['hora']}: {objetivo:g}% en BTC\nSe ejecuta con la vela de "
          f"{iso(minuto_objetivo(t))} o la primera siguiente\nHuella: {r['huella']}")


def ejecutar(libro):
    d = pendiente(libro)
    if not d:
        sys.exit("No hay ninguna decision pendiente.")
    t, desde = ahora(), minuto_objetivo(d["epoch"])
    if t < desde + 300:
        sys.exit(f"Aun no: faltan {desde + 300 - t} segundos.")
    vela = primera_vela(desde)
    if not vela:
        sys.exit("Coinbase aun no publica la vela; intenta de nuevo.")
    usd, btc, _ = saldos(libro)
    usd2, btc2, comision = rebalancear(usd, btc, d["objetivo"], vela[1])
    r = anotar(libro, "ejecucion", t, vela=vela[0], precio=vela[1], usd=round(usd2, 6),
               btc=round(btc2, 10), comision=round(comision, 6))
    print(f"Ejecutada a {vela[1]:,.2f} (vela {iso(vela[0])}). BTC {btc:.8f} -> {btc2:.8f}, "
          f"comision ${comision:,.2f}\nHuella: {r['huella']}")


def estado(libro):
    if not libro:
        sys.exit("No hay cuenta.")
    usd, btc, ref = saldos(libro)
    p = float(pedir("/products/BTC-USD/ticker")["price"])
    total = usd + btc * p
    print(f"BTC ahora: {p:,.2f}\nEfectivo: ${usd:,.2f} | BTC: {btc:.8f} (${btc * p:,.2f})")
    print(f"Total: ${total:,.2f} ({(total / CAPITAL - 1) * 100:+.2f}%)")
    if ref:
        print(f"Comprar y mantener: ${ref * p:,.2f} ({(ref * p / CAPITAL - 1) * 100:+.2f}%)")
    if pendiente(libro):
        print("Hay una decision sellada pendiente de ejecutar.")
    print(f"Ultima huella: {libro[-1]['huella']}")


def auditar(libro):
    if not libro or libro[0]["tipo"] != "inicio":
        sys.exit("Libro vacio o sin inicio.")
    dias, n, limite_diario = set(), 0, True
    for i, r in enumerate(libro):
        if i and r["epoch"] < libro[i - 1]["epoch"]:
            sys.exit(f"TRAMPA DETECTADA: hora fuera de orden en el registro {i}")
        if r["tipo"] == "reglas":
            limite_diario = False
            if libro[i - 1]["tipo"] == "decision":
                sys.exit(f"TRAMPA DETECTADA: cambio de reglas con orden pendiente en el registro {i}")
        elif r["tipo"] == "decision":
            dia = r["epoch"] // 86400
            if (limite_diario and dia in dias) or libro[i - 1]["tipo"] == "decision":
                sys.exit(f"TRAMPA DETECTADA: decision de mas en el registro {i}")
            dias.add(dia)
        elif r["tipo"] == "ejecucion":
            d = libro[i - 1]
            if d["tipo"] != "decision":
                sys.exit(f"TRAMPA DETECTADA: ejecucion sin decision en el registro {i}")
            vela = primera_vela(minuto_objetivo(d["epoch"]))
            if vela != (r["vela"], r["precio"]):
                sys.exit(f"TRAMPA DETECTADA: precio del registro {i} es {r['precio']}, Coinbase dice {vela}")
            usd, btc, _ = saldos(libro[:i + 1])
            if abs(usd - r["usd"]) > 1e-4 or abs(btc - r["btc"]) > 1e-8:
                sys.exit(f"TRAMPA DETECTADA: saldo incorrecto en el registro {i}")
            n += 1
    print(f"Todo en orden: {len(libro)} registros, {n} precios comprobados con Coinbase.")


def main():
    args = sys.argv[1:]
    simples = {"iniciar": iniciar, "mercado": mercado, "ejecutar": ejecutar,
               "estado": estado, "auditar": auditar}
    libro = leer()
    revisar_cadena(libro)
    if len(args) == 1 and args[0] in simples:
        simples[args[0]](libro)
    elif len(args) == 3 and args[0] == "decidir":
        decidir(libro, float(args[1]), args[2])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
