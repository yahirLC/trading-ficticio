"""Tecnicas clasicas de trading, con sus parametros de libro (sin ajustar a los datos).

Cada tecnica recibe velas diarias CERRADAS y devuelve, por vela, True (dentro del
activo) o False (en efectivo). El valor en la posicion i solo usa velas 0..i.
Solo posiciones largas: sin ventas en corto ni apalancamiento.
"""
import hashlib
import math
from collections import namedtuple

Vela = namedtuple("Vela", "t abre alto bajo cierra vol")
NAN = float("nan")


def sma(x, n):
    return [sum(x[i - n + 1:i + 1]) / n if i >= n - 1 else NAN for i in range(len(x))]


def ema(x, n, k=None):
    k = k or 2 / (n + 1)
    r = []
    for v in x:
        r.append(v if not r or math.isnan(r[-1]) else r[-1] + k * (v - r[-1]))
    return r


def wilder(x, n):
    return ema(x, n, 1 / n)


def desv(x, n):
    m = sma(x, n)
    return [math.sqrt(sum((v - m[i]) ** 2 for v in x[i - n + 1:i + 1]) / n) if i >= n - 1 else NAN
            for i in range(len(x))]


def maximo(x, n):
    return [max(x[i - n + 1:i + 1]) if i >= n - 1 else NAN for i in range(len(x))]


def minimo(x, n):
    return [min(x[i - n + 1:i + 1]) if i >= n - 1 else NAN for i in range(len(x))]


def rango_real(v):
    return [v[0].alto - v[0].bajo] + [
        max(b.alto - b.bajo, abs(b.alto - a.cierra), abs(b.bajo - a.cierra)) for a, b in zip(v, v[1:])]


def estados(entra, sale):
    """Entra cuando se cumple `entra`, y se queda hasta que se cumple `sale`."""
    r, dentro = [], False
    for e, s in zip(entra, sale):
        dentro = not s if dentro else bool(e)
        r.append(dentro)
    return r


def cierres(v):
    return [x.cierra for x in v]


def rsi(c, n):
    sube = wilder([0.0] + [max(b - a, 0) for a, b in zip(c, c[1:])], n)
    baja = wilder([0.0] + [max(a - b, 0) for a, b in zip(c, c[1:])], n)
    return [100 * s / (s + b) if s + b else 50.0 for s, b in zip(sube, baja)]


def mantener(v, a):
    return [True] * len(v)


def azar(v, a):
    # Una moneda por semana y activo. Reproducible, pero sin relacion con el precio.
    return [hashlib.sha256(f"{a}-{x.t // 604800}".encode()).digest()[0] % 2 == 0 for x in v]


def cruce_dorado(v, a):
    c = cierres(v)
    return [r > l for r, l in zip(sma(c, 50), sma(c, 200))]


def cruce_ema(v, a):
    c = cierres(v)
    return [r > l for r, l in zip(ema(c, 9), ema(c, 21))]


def media_200(v, a):
    c = cierres(v)
    return [p > m for p, m in zip(c, sma(c, 200))]


def macd(v, a):
    c = cierres(v)
    m = [r - l for r, l in zip(ema(c, 12), ema(c, 26))]
    return [x > s for x, s in zip(m, ema(m, 9))]


def momentum(v, a):
    c = cierres(v)
    return [i >= 126 and c[i] > c[i - 126] for i in range(len(c))]


def donchian(v, a):
    c = cierres(v)
    alto, bajo = maximo([x.alto for x in v], 20), minimo([x.bajo for x in v], 10)
    return estados([i > 0 and c[i] > alto[i - 1] for i in range(len(c))],
                   [i > 0 and c[i] < bajo[i - 1] for i in range(len(c))])


def supertrend(v, a):
    atr, r, arriba, sup, inf = wilder(rango_real(v), 10), [], True, None, None
    for i, x in enumerate(v):
        medio = (x.alto + x.bajo) / 2
        s, f = medio + 3 * atr[i], medio - 3 * atr[i]
        if sup is not None:
            previo = v[i - 1].cierra
            s = s if s < sup or previo > sup else sup
            f = f if f > inf or previo < inf else inf
            arriba = x.cierra >= f if arriba else x.cierra > s
        sup, inf = s, f
        r.append(arriba)
    return r


def ichimoku(v, a):
    alto, bajo = [x.alto for x in v], [x.bajo for x in v]

    def medio(n):
        return [(p + q) / 2 for p, q in zip(maximo(alto, n), minimo(bajo, n))]
    ten, kij, lar = medio(9), medio(26), medio(52)
    r = []
    for i, x in enumerate(v):
        if i < 78:
            r.append(False)
            continue
        nube = max((ten[i - 26] + kij[i - 26]) / 2, lar[i - 26])
        r.append(x.cierra > nube and ten[i] > kij[i])
    return r


def adx(v, a):
    mas, menos = [0.0], [0.0]
    for p, q in zip(v, v[1:]):
        s, b = q.alto - p.alto, p.bajo - q.bajo
        mas.append(s if s > b and s > 0 else 0.0)
        menos.append(b if b > s and b > 0 else 0.0)
    mas, menos = wilder(mas, 14), wilder(menos, 14)
    fuerza = wilder([100 * abs(p - m) / (p + m) if p + m else 0.0 for p, m in zip(mas, menos)], 14)
    return [p > m and f > 25 for p, m, f in zip(mas, menos, fuerza)]


def sar(v, a):
    r, sube, ps, ext, k = [True], True, v[0].bajo, v[0].alto, 0.02
    for i in range(1, len(v)):
        x = v[i]
        ps += k * (ext - ps)
        previas = v[max(0, i - 2):i]
        ps = min([ps] + [p.bajo for p in previas]) if sube else max([ps] + [p.alto for p in previas])
        if (sube and x.bajo < ps) or (not sube and x.alto > ps):
            sube, ps, k = not sube, ext, 0.02
            ext = x.alto if sube else x.bajo
        elif (sube and x.alto > ext) or (not sube and x.bajo < ext):
            ext, k = (x.alto if sube else x.bajo), min(k + 0.02, 0.2)
        r.append(sube)
    return r


def keltner(v, a):
    c = cierres(v)
    m, atr = ema(c, 20), wilder(rango_real(v), 10)
    return estados([p > q + 2 * t for p, q, t in zip(c, m, atr)], [p < q for p, q in zip(c, m)])


def heikin_ashi(v, a):
    r, ab, ci = [], None, None
    for x in v:
        nuevo = (x.abre + x.alto + x.bajo + x.cierra) / 4
        ab = (x.abre + x.cierra) / 2 if ab is None else (ab + ci) / 2
        ci = nuevo
        r.append(ci > ab)
    return estados([i > 0 and r[i] and r[i - 1] for i in range(len(r))],
                   [i > 0 and not r[i] and not r[i - 1] for i in range(len(r))])


def obv(v, a):
    s = [0.0]
    for p, q in zip(v, v[1:]):
        s.append(s[-1] + (q.vol if q.cierra > p.cierra else -q.vol if q.cierra < p.cierra else 0))
    return [x > m for x, m in zip(s, sma(s, 20))]


def rsi_14(v, a):
    r = rsi(cierres(v), 14)
    return estados([i >= 14 and x < 30 for i, x in enumerate(r)], [x > 55 for x in r])


def rsi_2(v, a):
    c = cierres(v)
    return estados([p > m and x < 10 for p, m, x in zip(c, sma(c, 200), rsi(c, 2))],
                   [p > m for p, m in zip(c, sma(c, 5))])


def bollinger(v, a):
    c = cierres(v)
    m, d = sma(c, 20), desv(c, 20)
    return estados([p < q - 2 * s for p, q, s in zip(c, m, d)], [p > q for p, q in zip(c, m)])


def estocastico(v, a):
    alto, bajo = maximo([x.alto for x in v], 14), minimo([x.bajo for x in v], 14)
    k = [100 * (x.cierra - b) / (h - b) if i >= 13 and h > b else 50.0
         for i, (x, h, b) in enumerate(zip(v, alto, bajo))]
    d = ema(k, 3)
    return estados([p < 20 and p > q for p, q in zip(k, d)], [p > 80 for p in k])


def cci(v, a):
    tp = [(x.alto + x.bajo + x.cierra) / 3 for x in v]
    m, r = sma(tp, 20), []
    for i in range(len(tp)):
        dm = sum(abs(q - m[i]) for q in tp[i - 19:i + 1]) / 20 if i >= 19 else 0
        r.append((tp[i] - m[i]) / (0.015 * dm) if dm else 0.0)
    return estados([x < -100 for x in r], [x > 0 for x in r])


# id: (nombre, familia, explicacion, funcion)
TECNICAS = {
    "mantener": ("Comprar y mantener", "Referencia", "Compra el primer día y no vende nunca.", mantener),
    "azar": ("Al azar", "Referencia", "Una moneda decide cada semana si está dentro o fuera.", azar),
    "cruce_dorado": ("Cruce dorado 50/200", "Tendencia", "Dentro si la media de 50 días supera a la de 200.", cruce_dorado),
    "cruce_ema": ("Cruce EMA 9/21", "Tendencia", "Dentro si la media exponencial corta supera a la larga.", cruce_ema),
    "media_200": ("Media de 200 días", "Tendencia", "Dentro si el precio está sobre su media de 200 días.", media_200),
    "macd": ("MACD 12/26/9", "Tendencia", "Dentro si el MACD está sobre su línea de señal.", macd),
    "momentum": ("Momentum 6 meses", "Tendencia", "Dentro si vale más que hace 126 velas.", momentum),
    "supertrend": ("SuperTrend 10/3", "Tendencia", "Sigue la tendencia con un margen según la volatilidad (ATR).", supertrend),
    "ichimoku": ("Ichimoku", "Tendencia", "Dentro si está sobre la nube y Tenkan supera a Kijun.", ichimoku),
    "adx": ("ADX / DMI 14", "Tendencia", "Dentro si la presión alcista domina y la tendencia es fuerte (ADX > 25).", adx),
    "sar": ("SAR parabólico", "Tendencia", "Dentro mientras el precio esté sobre los puntos del SAR.", sar),
    "heikin_ashi": ("Heikin-Ashi", "Tendencia", "Entra o sale tras dos velas suavizadas del mismo color.", heikin_ashi),
    "donchian": ("Tortugas (Donchian 20/10)", "Ruptura", "Compra al romper el máximo de 20 días; vende al perder el mínimo de 10.", donchian),
    "keltner": ("Canal de Keltner", "Ruptura", "Compra al romper la banda superior; vende al perder la media.", keltner),
    "obv": ("Volumen OBV", "Volumen", "Dentro si el volumen acumulado supera su media de 20 días.", obv),
    "rsi_14": ("RSI 14", "Reversión", "Compra en sobreventa (< 30); vende al recuperarse (> 55).", rsi_14),
    "rsi_2": ("RSI 2 de Connors", "Reversión", "Compra caídas cortas dentro de una tendencia alcista.", rsi_2),
    "bollinger": ("Bandas de Bollinger", "Reversión", "Compra bajo la banda inferior; vende en la media.", bollinger),
    "estocastico": ("Estocástico 14/3", "Reversión", "Compra cuando gira al alza en sobreventa; vende en sobrecompra.", estocastico),
    "cci": ("CCI 20", "Reversión", "Compra bajo -100; vende al volver sobre 0.", cci),
}
_VOTAN = [k for k, t in TECNICAS.items() if t[1] != "Referencia"]


def senales(velas, activo):
    """{tecnica: [bool por vela]} para todas, incluida la votacion."""
    r = {k: t[3](velas, activo) for k, t in TECNICAS.items() if t[3]}
    r["votacion"] = [sum(r[k][i] for k in _VOTAN) * 2 > len(_VOTAN) for i in range(len(velas))]
    return r


TECNICAS["votacion"] = ("Votación", "Combinada", "Dentro si más de la mitad de las técnicas lo está.", None)
