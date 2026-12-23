"""Torneo FICTICIO: cada tecnica contra cada activo, con precios reales.

  python torneo.py            corre si ya paso una hora desde el ultimo resumen
  python torneo.py --ya       corre siempre

Cada tecnica es una cuenta de $10,000 repartida en partes iguales entre los activos
(aqui cada parte vale 100 puntos). En cada parte esta 100% dentro o 100% fuera.
  - Decide en cada revision con el precio del momento. Solo cambia si la senal se
    sostiene con el precio 1% arriba y 1% abajo, como la zona neutral de la cuenta madre.
  - La orden se sella en docs/torneo.jsonl y se ejecuta a la apertura del primer minuto
    con operaciones que empiece >= 5 min despues (en bolsa, con el mercado abierto).
  - Las ordenes sin "regla" son de la primera version: bolsa a la siguiente apertura.
Los dividendos y el tipo de cambio no se cuentan; los splits si.
"""
import hashlib
import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import simulador as s
from tecnicas import TECNICAS, Vela, senales

DOCS = os.path.dirname(os.path.abspath(__file__)) + "/docs"
s.LIBRO = os.environ.get("TORNEO_LIBRO") or DOCS + "/torneo.jsonl"
RESUMEN = os.path.join(os.path.dirname(s.LIBRO), "torneo.json")
HISTORIA = os.path.join(os.path.dirname(s.LIBRO), "historia.jsonl")
DESLIZ = 0.0005
MARGEN = 0.01
# Comision por operacion: Coinbase aprox.; GBM aprox. 0.25% + IVA
COMISION = {"Cripto": 0.006, "Bolsa": 0.0029}

ACTIVOS = {}
for grupo, lista in {
    "Cripto": "BTC:Bitcoin ETH:Ethereum SOL:Solana XRP:XRP BNB:BNB DOGE:Dogecoin ADA:Cardano "
              "AVAX:Avalanche LINK:Chainlink LTC:Litecoin BCH:Bitcoin_Cash DOT:Polkadot XLM:Stellar "
              "UNI:Uniswap AAVE:Aave NEAR:NEAR SUI:Sui HBAR:Hedera SHIB:Shiba_Inu",
    "Acciones México": "WALMEX.MX:Walmart_México AMXB.MX:América_Móvil GFNORTEO.MX:Banorte "
                       "CEMEXCPO.MX:Cemex FEMSAUBD.MX:FEMSA GMEXICOB.MX:Grupo_México BIMBOA.MX:Bimbo "
                       "ASURB.MX:ASUR GAPB.MX:GAP",
    "Acciones EE. UU.": "AAPL:Apple MSFT:Microsoft NVDA:Nvidia GOOGL:Alphabet AMZN:Amazon META:Meta "
                        "TSLA:Tesla AMD:AMD MU:Micron NFLX:Netflix JPM:JPMorgan KO:Coca-Cola "
                        "BRK-B:Berkshire_Hathaway",
    "ETFs": "NAFTRACISHRS.MX:NAFTRAC_(IPC_México) CSPX.L:CSPX_(S&P_500) SPY:SPY_(S&P_500) "
            "QQQ:QQQ_(Nasdaq_100) DIA:DIA_(Dow_Jones) IWM:IWM_(empresas_pequeñas) "
            "EEM:EEM_(emergentes) EWW:EWW_(México) GLD:GLD_(oro) SLV:SLV_(plata) "
            "USO:USO_(petróleo) TLT:TLT_(bonos_EE._UU.)",
}.items():
    for par in lista.split():
        cod, nombre = par.split(":")
        ACTIVOS[cod] = (nombre.replace("_", " "), grupo)


def cripto(a):
    return ACTIVOS[a][1] == "Cripto"


def costo(a):
    return COMISION["Cripto" if cripto(a) else "Bolsa"]


def con_reintento(f, *args):
    for i in range(3):
        try:
            return f(*args)
        except Exception:
            if i == 2:
                raise
            time.sleep(1.5 * (i + 1))


def bajar(a, t):
    """(velas diarias cerradas, precio actual, splits, dias recientes sin dato, vela en curso) de un activo."""
    if cripto(a):
        hoy, crudas = t - t % 86400, {}
        for k in range(2):
            fin = hoy - k * 300 * 86400
            for v in s.pedir(f"/products/{a}-USD/candles?granularity=86400"
                             f"&start={s.iso(fin - 299 * 86400)}&end={s.iso(fin)}"):
                crudas[v[0]] = v
        velas = [Vela(int(v[0]), v[3], v[2], v[1], v[4], v[5])
                 for k, v in sorted(crudas.items()) if k < hoy]
        if not velas or velas[-1].t != hoy - 86400:
            raise ValueError("falta la vela de ayer")
        actual = crudas.get(hoy)
        return velas, float(actual[4] if actual else velas[-1].cierra), [], [], (
            Vela(hoy, actual[3], actual[2], actual[1], actual[4], actual[5]) if actual else None)
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{a}?range=2y&interval=1d&events=split"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        x = json.load(r)["chart"]["result"][0]
    m, q = x["meta"], x["indicators"]["quote"][0]
    velas = [Vela(ts, *f) for ts, *f in zip(x["timestamp"], q["open"], q["high"], q["low"], q["close"], q["volume"])
             if None not in f]
    sesion = m["currentTradingPeriod"]["regular"]
    viva = None
    if t < sesion["end"] + 1200:  # la sesion de hoy aun no cierra
        viva = next((v for v in velas if v.t >= sesion["start"]), None)
        velas = [v for v in velas if v.t < sesion["start"]]
    huecos = [ts for ts, *f in zip(x["timestamp"], q["open"], q["high"], q["low"], q["close"], q["volume"])
              if None in f and t - ts < 4 * 86400]
    splits = [(int(e["date"]), e["numerator"] / e["denominator"])
              for e in x.get("events", {}).get("splits", {}).values()]
    return velas, float(m["regularMarketPrice"]), sorted(splits), huecos, viva


@lru_cache(None)
def minutos(a):
    """[(hora, apertura)] por minuto de los ultimos dias de bolsa."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{a}?range=7d&interval=1m"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        x = json.load(r)["chart"]["result"][0]
    q = x["indicators"]["quote"][0]
    return [(ts, o) for ts, o, v in zip(x.get("timestamp", []), q.get("open", []), q.get("volume", [])) if o and v]


def decidir_ahora(a, velas, viva, precio):
    """{tecnica: 1, 0 o None}; None = zona neutral, se queda como esta."""
    votos = []
    for f in (1 - MARGEN, 1, 1 + MARGEN):
        p, u = precio * f, viva or velas[-1]
        previas = velas if viva else velas[:-1]
        serie = previas + [Vela(u.t, u.abre, max(u.alto, p), min(u.bajo, p), p, u.vol)]
        votos.append({k: int(x[-1]) for k, x in senales(serie, a).items()})
    return {k: votos[1][k] if votos[0][k] == votos[1][k] == votos[2][k] else None for k in TECNICAS}


def apertura(a, orden, velas, huecos, t):
    """(hora, precio) con que se ejecuta una orden sellada, o None si aun no se sabe."""
    sello = orden["epoch"]
    if not cripto(a) and orden.get("regla") == 2:
        m, desde = minutos(a), s.minuto_objetivo(sello)
        if not m or m[0][0] > desde:
            return None
        # Yahoo publica con hasta 20 min de retraso: se espera a que el minuto sea definitivo.
        return next((x for x in m if x[0] >= desde and x[0] < t - 1800), None)
    if not cripto(a):
        r = next(((v.t, v.abre) for v in velas if v.t >= sello + s.ESPERA), None)
        # Si falta una sesion anterior, se espera unos dias a que la fuente la publique.
        return None if r and any(sello + s.ESPERA <= h < r[0] for h in huecos) else r
    desde = s.minuto_objetivo(sello)
    r = s.pedir(f"/products/{a}-USD/candles?granularity=60&start={s.iso(desde)}&end={s.iso(desde + 3600)}")
    r = sorted(v for v in r if v[0] >= desde)
    return (int(r[0][0]), float(r[0][3])) if r else None


def aplicar(cuenta, dentro, precio, c):
    """cuenta = [efectivo, unidades]"""
    ef, un = cuenta
    if dentro and not un:
        return [0.0, ef / (1 + c) / (precio * (1 + DESLIZ))]
    if not dentro and un:
        return [un * precio * (1 - DESLIZ) * (1 - c), 0.0]
    return cuenta


def cartera(libro):
    """Rehace todas las cuentas desde el libro: {activo: estado}."""
    r = {}
    for x in libro:
        if x["tipo"] == "reglas":
            continue
        e = r.setdefault(x["activo"], {"cuentas": {k: [100.0, 0.0] for k in TECNICAS}, "orden": None,
                                       "ops": dict.fromkeys(TECNICAS, 0), "splits": set(), "inicio": x["epoch"]})
        if x["tipo"] == "orden":
            if e["orden"]:
                sys.exit(f"TRAMPA DETECTADA: dos ordenes seguidas de {x['activo']}")
            e["orden"] = x
        elif x["tipo"] == "split":
            e["splits"].add(x["dia"])
            for c in e["cuentas"].values():
                c[1] *= x["factor"]
        elif x["tipo"] == "precio":
            if not e["orden"] or x["orden"] != e["orden"]["n"]:
                sys.exit(f"TRAMPA DETECTADA: precio sin orden en el registro {x['n']}")
            for k, d in e["orden"]["cambios"].items():
                e["cuentas"][k] = aplicar(e["cuentas"][k], d, x["precio"], costo(x["activo"]))
                e["ops"][k] += 1
            e["orden"] = None
    return r


def historico(a, velas, sen):
    """Prueba con el ultimo ano: senal al cierre i, ejecucion a la apertura i+1."""
    n = min(365 if cripto(a) else 252, len(velas) - 1)
    r = {}
    for k in TECNICAS:
        cta = [100.0, 0.0]
        for i in range(len(velas) - n, len(velas)):
            cta = aplicar(cta, sen[k][i - 1], velas[i].abre, costo(a))
        r[k] = round(cta[0] + cta[1] * velas[-1].cierra - 100, 2)
    return r


def comprobar(libro, datos, t):
    """Vuelve a consultar los precios de ejecucion de los ultimos 7 dias."""
    ordenes, malos, n = {x["n"]: x for x in libro if x["tipo"] == "orden"}, [], 0
    recientes = [x for x in libro if x["tipo"] == "precio" and t - x["dia"] < 7 * 86400 and x["activo"] in datos]

    def ver(x):
        velas, _, splits, huecos, _ = datos[x["activo"]]
        if any(d > x["dia"] for d, _ in splits):
            return None  # el historial ya viene reajustado por un split
        try:
            real = con_reintento(apertura, x["activo"], ordenes[x["orden"]], velas, huecos, t)
        except Exception:
            return None
        if real is None:
            return None  # la fuente ya no lo ofrece o no respondio
        return real[0] == x["dia"] and abs(real[1] / x["precio"] - 1) < 0.003
    with ThreadPoolExecutor(4) as p:
        for x, bien in zip(recientes, p.map(ver, recientes)):
            n += bien is not None
            if bien is False:
                malos.append(f"registro {x['n']} ({x['activo']})")
    return n, malos


def version():
    h = hashlib.sha256()
    for f in ("tecnicas.py", "torneo.py"):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), f), "rb") as g:
            h.update(g.read().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def ciclo(forzar):
    t = s.ahora()
    previo = {}
    try:
        with open(RESUMEN, encoding="utf-8") as f:
            previo = json.load(f)
    except (OSError, ValueError):
        pass
    if not forzar and t - previo.get("epoch", 0) < 3000:
        return print("Torneo: aun no toca.")
    libro = s.leer()
    s.revisar_cadena(libro)
    fallas, datos = {}, {}

    def traer(a):
        try:
            return a, con_reintento(bajar, a, t)
        except Exception as e:
            return a, f"{type(e).__name__}: {e}"[:120]
    with ThreadPoolExecutor(4) as p:
        for a, r in p.map(traer, ACTIVOS):
            if isinstance(r, str) or len(r[0]) < 210:
                fallas[a] = r if isinstance(r, str) else "historial corto"
            else:
                datos[a] = r

    v = version()
    if [x["bot"] for x in libro if x["tipo"] == "reglas"][-1:] != [v]:
        s.anotar(libro, "reglas", s.ahora(), bot=v, detalle="Cada tecnica es una cuenta de $10,000 repartida "
                 "entre los activos. Decide en cada revision con el precio del momento y margen de 1%.")

    est, sen, ahora = cartera(libro), {}, {}
    for a, (velas, _, splits, huecos, _) in datos.items():
        e = est.get(a)
        for dia, factor in splits:
            if e and dia > e["inicio"] and dia not in e["splits"] and velas[-1].t >= dia:
                s.anotar(libro, "split", s.ahora(), activo=a, dia=dia, factor=factor)
        if e and e["orden"] and t >= s.minuto_objetivo(e["orden"]["epoch"]) + 300:
            try:
                ap = con_reintento(apertura, a, e["orden"], velas, huecos, t)
            except Exception as err:
                ap = None
                fallas[a] = f"precio: {err}"[:120]
            if ap:
                s.anotar(libro, "precio", s.ahora(), activo=a, orden=e["orden"]["n"], dia=ap[0], precio=ap[1])

    est = cartera(libro)
    for a, (velas, precio, _, _, viva) in datos.items():
        sen[a] = senales(velas, a)
        e = est.get(a)
        ahora[a] = decidir_ahora(a, velas, viva, precio)
        if e and e["orden"]:
            continue
        tiene = {k: bool(c[1]) for k, c in e["cuentas"].items()} if e else dict.fromkeys(TECNICAS, False)
        cambios = {k: x for k, x in ahora[a].items() if x is not None and bool(x) != tiene[k]}
        if cambios:
            s.anotar(libro, "orden", s.ahora(), regla=2, activo=a, visto=precio, cambios=cambios)

    est = cartera(libro)
    n, malos = comprobar(libro, datos, t)
    res = {"epoch": t, "registros": len(libro), "huella": libro[-1]["huella"], "inicio": libro[0]["epoch"],
           "comprobados": n, "diferencias": malos, "fallas": fallas,
           "tecnicas": {k: x[:3] for k, x in TECNICAS.items()}, "activos": {}}
    for a, (velas, precio, *_) in datos.items():
        e = est.get(a) or {"orden": None, "cuentas": {k: [100.0, 0.0] for k in TECNICAS}, "ops": {}}
        res["activos"][a] = {
            "nombre": ACTIVOS[a][0], "grupo": ACTIVOS[a][1], "precio": precio,
            "moneda": "MXN" if a.endswith(".MX") else "USD", "pendiente": bool(e["orden"]),
            "vivo": {k: round(c[0] + c[1] * precio - 100, 4) for k, c in e["cuentas"].items()},
            "dentro": [k for k, c in e["cuentas"].items() if c[1]],
            "senal": [k for k in TECNICAS if ahora[a][k]],
            "ops": sum(e["ops"].values()), "ano": historico(a, velas, sen[a])}
    for a in ACTIVOS:  # sin datos ahora: se conserva el ultimo valor conocido
        if a not in res["activos"] and a in previo.get("activos", {}):
            res["activos"][a] = previo["activos"][a]
    if len(res["activos"]) == len(ACTIVOS):
        total = {k: round(sum(100 + x["vivo"][k] for x in res["activos"].values()) / len(ACTIVOS) * 100, 2)
                 for k in TECNICAS}
        with open(HISTORIA, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"t": t, "total": total}, separators=(",", ":")) + "\n")
    with open(RESUMEN, "w", encoding="utf-8", newline="\n") as f:
        json.dump(res, f, ensure_ascii=False, separators=(",", ":"))
    print(f"Torneo: {len(datos)} activos x {len(TECNICAS)} tecnicas, {len(libro)} registros, "
          f"{n} precios comprobados, diferencias: {malos or 'ninguna'}, fallas: {fallas or 'ninguna'}")
    if malos:
        print("ATENCION: hay precios que no coinciden con la fuente")


if __name__ == "__main__":
    ciclo("--ya" in sys.argv)
