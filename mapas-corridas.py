#!/usr/bin/env python3
"""Baixa o DESENHO dos percursos das corridas de 2026 para o video do ano.

Nao grava endereco nem coordenada: cada percurso vira metros a partir do
proprio centro, sem os primeiros e os ultimos 250 m. So le o Garmin.
"""
import json, math, os, sys, time

ANO, CORTE_M, MAX_PONTOS = 2026, 250, 700
EMAIL = "lcdsilva@hotmail.com"
CORRIDAS = {"running", "street_running", "trail_running", "track_running", "treadmill_running",
            "indoor_running", "virtual_run", "ultra_run", "obstacle_run"}
SEM_MAPA = {"treadmill_running", "indoor_running"}


def forma(pontos, corte=CORTE_M):
    """[{lat, lon}] -> [[x, y], ...] em metros, centrado e sem as pontas."""
    P = [(p["lat"], p["lon"]) for p in pontos or [] if p.get("lat") is not None and p.get("lon") is not None]
    if len(P) < 10:
        return None
    la0 = sum(p[0] for p in P) / len(P)
    lo0 = sum(p[1] for p in P) / len(P)
    k = 111320.0
    X = [((lo - lo0) * k * math.cos(math.radians(la0)), (la - la0) * k) for la, lo in P]
    d = [0.0]
    for a, b in zip(X, X[1:]):
        d.append(d[-1] + math.dist(a, b))
    if d[-1] < 4 * corte:
        return None
    X = [p for p, s in zip(X, d) if corte <= s <= d[-1] - corte]
    if len(X) < 10:
        return None
    cx = (min(p[0] for p in X) + max(p[0] for p in X)) / 2
    cy = (min(p[1] for p in X) + max(p[1] for p in X)) / 2
    passo = max(1, math.ceil(len(X) / MAX_PONTOS))
    return [[round(x - cx), round(y - cy)] for x, y in X[::passo]]


def velocidade(det, n=120):
    desc = {m.get("key"): m.get("metricsIndex") for m in det.get("metricDescriptors") or []}
    i = desc.get("directSpeed")
    if i is None:
        return None
    v = [m["metrics"][i] for m in det.get("activityDetailMetrics") or [] if len(m.get("metrics") or []) > i]
    v = [x if isinstance(x, (int, float)) else 0 for x in v]
    if len(v) < 10:
        return None
    t = max(1, len(v) / n)
    b = [v[int(k * t):max(int(k * t) + 1, int((k + 1) * t))] for k in range(min(n, len(v)))]
    return [round(sum(x) / len(x), 2) for x in b if x]


def cifrar(texto, chave="mapas-chave-publica.pem", destino="mapas-2026.enc"):
    """So quem tem a chave privada (fora do repositorio) consegue abrir."""
    import base64
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    pub = serialization.load_pem_public_key(open(chave, "rb").read())
    k = Fernet.generate_key()
    oaep = padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)
    with open(destino, "w") as f:
        json.dump({"k": base64.b64encode(pub.encrypt(k, oaep)).decode(), "d": Fernet(k).encrypt(texto).decode()}, f)


def main():
    from garmin_sessao import ErroSessao, abrir
    try:
        api = abrir(EMAIL, print)
    except ErroSessao as e:
        sys.exit(f"Login: {e}")
    A = api.get_activities_by_date(f"{ANO}-01-01", f"{ANO}-12-31")
    saida, com, sem, falhas = [], 0, 0, 0
    for a in A:
        tipo = (a.get("activityType") or {}).get("typeKey", "")
        if tipo not in CORRIDAS:
            continue
        r = {"id": str(a.get("activityId", "")), "tipo": tipo, "data": (a.get("startTimeLocal") or "")[:10],
             "dur": round(a.get("duration") or 0), "km": round((a.get("distance") or 0) / 1000, 2),
             "mov": round(a.get("movingDuration") or a.get("duration") or 0), "sobe": round(a.get("elevationGain") or 0)}
        det = None
        for espera in (3, 10, 0):
            try:
                det = api.get_activity_details(a["activityId"], 2000, 4000)
                break
            except Exception:
                time.sleep(espera)
        if det is None:
            falhas += 1
        else:
            if tipo not in SEM_MAPA:
                r["mapa"] = forma((det.get("geoPolylineDTO") or {}).get("polyline"))
            r["vel"] = velocidade(det)
        com += bool(r.get("mapa"))
        sem += not r.get("mapa")
        saida.append(r)
        time.sleep(0.6)
    cifrar(json.dumps(saida, separators=(",", ":")).encode())
    print(f"{len(saida)} corridas: {com} com mapa, {sem} sem mapa, {falhas} falharam")


if __name__ == "__main__":
    main()
