#!/usr/bin/env python3
"""
Series do Hevy na atividade de forca do Garmin (10/12/2026).

Pedido do Luiz: "series estranhas no Garmin me incomodam, e la que faz
sentido para mim". O jeito combinado:
  · no relogio ele inicia Forca LIVRE e so para e salva no fim
    (o relogio grava tempo, FC e calorias);
  · no Hevy ele segue os exercicios (com as imagens) e grava reps e carga;
  · este robo acha a atividade de forca do Garmin do MESMO treino e
    troca as series dela pelas do Hevy — nome certo do exercicio, reps
    e carga. Tempo, FC e calorias ficam como o relogio gravou.

Seguranca:
  · so mexe em atividade do tipo strength_training, dos ultimos DIAS dias;
  · so quando ha treino no Hevy no mesmo dia, comecado ate JANELA_H horas
    antes ou depois da atividade do relogio;
  · nunca apaga atividade; so substitui a lista de series;
  · MODO=ensaio (padrao): mostra o que faria e nao grava nada;
  · o que ja foi gravado fica em treinos-v2/garmin-series.json e so e
    refeito se o treino do Hevy mudar.

Os nomes Hevy -> Garmin vem do MAPA do sync-hevy-garmin.py (o mesmo que
monta o treino que vai ao relogio).
"""
import hashlib
import importlib.util
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

AQUI = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("hg", os.path.join(AQUI, "sync-hevy-garmin.py"))
hg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hg)
log, chamar, login_garmin, MAPA, FUSO = hg.log, hg.chamar, hg.login_garmin, hg.MAPA, hg.FUSO

MODO = "gravar" if os.environ.get("MODO", "ensaio").strip().lower() == "gravar" else "ensaio"
DIAS = int(os.environ.get("DIAS", "7"))
JANELA_H = 4
REGISTRO = os.path.join(AQUI, "treinos-v2", "garmin-series.json")
HEVY_BASE = "https://api.hevyapp.com/v1"
RESUMO = []


def resumo(txt=""):
    RESUMO.append(txt)


def gravar_resumo():
    alvo = os.environ.get("GITHUB_STEP_SUMMARY")
    if alvo:
        with open(alvo, "a", encoding="utf-8") as f:
            f.write("\n".join(RESUMO) + "\n")


# ── Hevy ──────────────────────────────────────────────────────────────
def hevy_treinos(chave, paginas=2):
    import urllib.request as ur
    import urllib.error
    out = []
    for p in range(1, paginas + 1):
        req = ur.Request(f"{HEVY_BASE}/workouts?page={p}&pageSize=10", headers={"api-key": chave})
        try:
            with ur.urlopen(req, timeout=30) as r:
                j = json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 404 and p > 1:
                break
            raise SystemExit(f"Hevy recusou a leitura dos treinos ({e.code}).")
        lote = j.get("workouts") or []
        out.extend(lote)
        if len(lote) < 10:
            break
    return out


def instante(bruto):
    try:
        d = datetime.fromisoformat(str(bruto).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def serie_feita(s):
    return bool((s.get("reps") or 0) > 0 or (s.get("duration_seconds") or 0) > 0
                or (s.get("distance_meters") or 0) > 0)


def assinatura(w):
    base = [(e.get("title"), [(s.get("reps"), s.get("weight_kg"), s.get("duration_seconds"))
                              for s in (e.get("sets") or [])]) for e in (w.get("exercises") or [])]
    return hashlib.sha1(json.dumps(base, ensure_ascii=False).encode()).hexdigest()[:16]


# ── Garmin ────────────────────────────────────────────────────────────
def atividades_de_forca(g, de, ate):
    lista = chamar(g, "GET", f"/activitylist-service/activities/search/activities?startDate={de}&endDate={ate}&limit=50") or []
    out = []
    for a in lista:
        tipo = ((a.get("activityType") or {}).get("typeKey") or "").lower()
        if tipo != "strength_training":
            continue
        ini = a.get("startTimeGMT")
        try:
            a["_inicio"] = datetime.strptime(ini, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        except Exception:
            continue
        out.append(a)
    return out


def fmt_gmt(d):
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.0")


def montar_series(w, inicio, duracao):
    """Series do Hevy no formato do Garmin. O Hevy nao guarda a hora de
    cada serie: distribuo as series igualmente ao longo da atividade do
    relogio (serie ativa + descanso), na ordem em que foram feitas."""
    feitas, sem_mapa = [], set()
    for e in (w.get("exercises") or []):
        nome = e.get("title") or ""
        par = MAPA.get(nome)
        if not par:
            sem_mapa.add(nome)
        for s in (e.get("sets") or []):
            if serie_feita(s):
                feitas.append((nome, par, s))
    if not feitas:
        return [], sem_mapa, []
    fatia = max(30.0, float(duracao or 0) / len(feitas))
    ativo_padrao = max(20.0, min(75.0, fatia * 0.4))
    t = inicio
    series, tabela = [], []
    for nome, par, s in feitas:
        dur_ativa = float(s.get("duration_seconds") or 0) or ativo_padrao
        dur_ativa = min(dur_ativa, fatia - 5)
        kg = float(s.get("weight_kg") or 0)
        reps = int(s.get("reps") or 0)
        series.append({
            "setType": "ACTIVE",
            "startTime": fmt_gmt(t),
            "duration": round(dur_ativa, 1),
            "repetitionCount": reps or None,
            "weight": round(kg * 1000) if kg > 0 else None,      # o Garmin guarda em gramas
            "exercises": [{"category": par[0], "name": par[1], "probability": 100.0}] if par
                         else [{"category": "UNKNOWN", "name": None, "probability": 100.0}],
        })
        t = t + timedelta(seconds=dur_ativa)
        descanso = max(5.0, fatia - dur_ativa)
        series.append({"setType": "REST", "startTime": fmt_gmt(t), "duration": round(descanso, 1),
                       "repetitionCount": None, "weight": None, "exercises": []})
        t = t + timedelta(seconds=descanso)
        tabela.append((nome, reps, kg, s.get("duration_seconds")))
    return series, sem_mapa, tabela


def main():
    chave = os.environ.get("HEVY_API_KEY", "")
    if not chave:
        raise SystemExit("Falta o secret HEVY_API_KEY.")
    agora = datetime.now(FUSO)
    corte = (agora - timedelta(days=DIAS)).date().isoformat()
    log(f"━━━ Series do Hevy no Garmin · modo {MODO} · ultimos {DIAS} dias ━━━")
    resumo(f"## Séries do Hevy no Garmin — modo **{MODO}**")
    resumo("")

    try:
        with open(REGISTRO, encoding="utf-8") as f:
            reg = json.load(f)
    except Exception:
        reg = {}
    reg.setdefault("_leiame", "Atividades de forca do Garmin cujas series vieram do Hevy (sync-hevy-series-garmin.py).")
    reg.setdefault("atividades", {})

    treinos = []
    for w in hevy_treinos(chave):
        ini = instante(w.get("start_time"))
        if not ini:
            continue
        if ini.astimezone(FUSO).date().isoformat() < corte:
            continue
        treinos.append((ini, w))
    log(f"Hevy: {len(treinos)} treino(s) desde {corte}")
    if not treinos:
        resumo("Nenhum treino no Hevy no período. Nada a fazer.")
        gravar_resumo()
        return

    g = login_garmin()
    ativ = atividades_de_forca(g, corte, (agora + timedelta(days=1)).date().isoformat())
    log(f"Garmin: {len(ativ)} atividade(s) de forca no periodo")

    usados, mudou_reg, erros = set(), False, 0
    for ini, w in sorted(treinos, key=lambda x: x[0]):
        dia = ini.astimezone(FUSO).date().isoformat()
        perto = [a for a in ativ if a["activityId"] not in usados
                 and abs((a["_inicio"] - ini).total_seconds()) <= JANELA_H * 3600]
        if not perto:
            msg = f"{dia} · {w.get('title')}: nenhuma atividade de força do relógio perto desse horário — nada feito"
            log(msg); resumo("- " + msg)
            continue
        a = min(perto, key=lambda x: abs((x["_inicio"] - ini).total_seconds()))
        usados.add(a["activityId"])
        aid = str(a["activityId"])
        ass = assinatura(w)
        ja = reg["atividades"].get(aid) or {}
        if ja.get("assinatura") == ass and ja.get("gravadoEm"):
            log(f"{dia}: atividade {aid} ja tem as series deste treino do Hevy")
            continue
        series, sem_mapa, tabela = montar_series(w, a["_inicio"], a.get("duration"))
        if not series:
            log(f"{dia}: treino do Hevy sem series feitas — nada feito")
            continue
        try:
            antes = chamar(g, "GET", f"/activity-service/activity/{aid}/exerciseSets") or {}
        except Exception as e:
            antes = {}
            log(f"::warning::{dia}: nao li as series atuais de {aid}: {e}")
        n_antes = len([x for x in (antes.get("exerciseSets") or []) if str(x.get("setType")).upper() == "ACTIVE"])

        resumo(f"### {dia} · {w.get('title')} → atividade {aid} ({a.get('activityName')})")
        resumo(f"Relógio: {n_antes} série(s) ativas hoje · Hevy: {len(tabela)} série(s)")
        resumo("")
        resumo("| Exercício (Hevy) | No Garmin | Reps | Carga |")
        resumo("|---|---|---|---|")
        for nome, reps, kg, dur in tabela:
            par = MAPA.get(nome)
            resumo(f"| {nome} | {(par[0] + ' · ' + par[1]) if par else '⚠️ sem nome no Garmin'} | "
                   f"{reps or (str(int(dur)) + ' s' if dur else '—')} | {(f'{kg:g} kg') if kg else '—'} |")
        resumo("")
        if sem_mapa:
            resumo("⚠️ Sem nome no Garmin (vão como exercício desconhecido): " + ", ".join(sorted(sem_mapa)))
            resumo("")

        if MODO != "gravar":
            log(f"ENSAIO {dia}: trocaria {n_antes} serie(s) por {len(tabela)} do Hevy na atividade {aid}")
            log("ENSAIO amostra: " + json.dumps(series[:2], ensure_ascii=False))
            continue

        corpo = {"activityId": int(aid), "exerciseSets": series}
        try:
            chamar(g, "PUT", f"/activity-service/activity/{aid}/exerciseSets", corpo)
            time.sleep(1.5)
            depois = chamar(g, "GET", f"/activity-service/activity/{aid}/exerciseSets") or {}
            ativos = [x for x in (depois.get("exerciseSets") or []) if str(x.get("setType")).upper() == "ACTIVE"]
            confere = len(ativos) == len(tabela)
            amostra = ativos[0] if ativos else {}
            log(f"{dia}: gravado em {aid} · conferencia: {len(ativos)} de {len(tabela)} series · "
                f"amostra reps={amostra.get('repetitionCount')} weight={amostra.get('weight')}")
            if not confere:
                erros += 1
                resumo(f"❌ O Garmin aceitou, mas a conferência achou {len(ativos)} de {len(tabela)} séries.")
                continue
            reg["atividades"][aid] = {"dia": dia, "hevy": w.get("id"), "assinatura": ass,
                                      "series": len(tabela), "gravadoEm": datetime.now(timezone.utc).isoformat()}
            mudou_reg = True
            resumo("✅ Séries gravadas no Garmin e conferidas.")
        except Exception as e:
            erros += 1
            log(f"::error::{dia}: o Garmin recusou as series de {aid}: {e}")
            resumo(f"❌ O Garmin recusou: {e}")

    if mudou_reg:
        with open(REGISTRO, "w", encoding="utf-8") as f:
            json.dump(reg, f, ensure_ascii=False, indent=2)
    gravar_resumo()
    if erros:
        sys.exit(1)


if __name__ == "__main__":
    main()
