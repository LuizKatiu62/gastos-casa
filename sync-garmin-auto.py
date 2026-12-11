#!/usr/bin/env python3
"""
Garmin → Firebase — sync automático (sem senha, usa sessão salva)
Rode sync-garmin.py manualmente se a sessão expirar.
"""

import json, sys, os, time
from datetime import datetime, timedelta

GARMIN_EMAIL    = "lcdsilva@hotmail.com"
FIREBASE_DB     = "https://gastos-casa-7f431-default-rtdb.firebaseio.com"
FIREBASE_PATH   = "treinos/luiz"
FIREBASE_KEY    = "AIzaSyB0hO4m0XPRqmrYegHtkV4KawJA2py1glU"
CIRURGIA_DATA   = "2025-06-11"   # marco do projeto: dia da cirurgia
# A janela cobre todo o historico desde HISTORICO_DESDE (pedido do Luiz em
# 10/11/2026, para o grafico "ano a ano" da aba Evolucao comparar anos
# inteiros). Os totais "desde a cirurgia" continuam filtrando por
# CIRURGIA_DATA, entao nao mudam. Antes: desde a cirurgia - 30 dias.
HISTORICO_DESDE = "2024-01-01"
DIAS_ATIVIDADES = max(365, (datetime.today() -
                            datetime.strptime(HISTORICO_DESDE, "%Y-%m-%d")).days + 1,
                           (datetime.today() -
                            datetime.strptime(CIRURGIA_DATA, "%Y-%m-%d")).days + 30)
DIAS_SAUDE      = 180
# Linha do tempo do stress (leitura a cada 3 min, igual ao grafico do
# Garmin Connect). Pesa ~1,5 KB por dia, por isso so os ultimos 28 dias.
DIAS_STRESS_DIA = 28
# ── TRAVA DE SEGURANCA ────────────────────────────────────────────────
# False = o app NUNCA cria nem apaga treino no calendario do Garmin.
# O calendario e do coach humano; aqui so lemos. Ver subir_semana_garmin.
ENVIAR_SEMANA_PARA_GARMIN = False
SESSION_DIR     = os.path.expanduser("~/.garth")
LOG_FILE        = os.path.expanduser("~/gastos-casa/sync.log")

try:
    from garminconnect import Garmin
except ImportError:
    print("Instale: pip3 install garminconnect")
    sys.exit(1)

import urllib.request as urlreq


def log(msg):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    try:
        with open(LOG_FILE, "a") as f:
            f.write(line + "\n")
    except Exception:
        pass


def fmt_dur(secs):
    if not secs: return ""
    h, rem = divmod(int(secs), 3600)
    m, s   = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def calc_pace(dist_m, dur_secs):
    if not dist_m or not dur_secs or dist_m < 100: return ""
    pace_secs = dur_secs / (dist_m / 1000)
    return f"{int(pace_secs//60)}:{int(pace_secs%60):02d}"


TIPO_MAP = {
    "running": "facil", "trail_running": "trilha", "ultra_run": "trilha",
    "treadmill_running": "esteira", "walking": "caminhada",
    "hiking": "caminhada", "indoor_running": "esteira",
    "virtual_run": "virtual", "track_running": "intervalado",
    "obstacle_run": "intervalado",
    "cycling": "bike", "road_biking": "bike", "gravel_cycling": "bike",
    "indoor_cycling": "bike_indoor", "track_cycling": "bike",
    "mountain_biking": "bike_trilha", "cyclocross": "bike_trilha",
    "virtual_ride": "bike_virtual", "e_bike_road": "bike", "e_bike_fitness": "bike",
    "swimming": "natacao", "lap_swimming": "natacao", "open_water_swimming": "natacao_ar",
    "strength_training": "musculacao", "weight_training": "musculacao",
    "fitness_equipment": "musculacao", "cardio_training": "musculacao",
    "hiit": "musculacao", "indoor_cardio": "musculacao",
    "barre": "musculacao", "pilates": "musculacao",
    "multi_sport": "multi_sport", "multisport": "multi_sport",
    "duathlon": "duathlon", "triathlon": "triathlon",
}
ESPORTE_MAP = {
    "running": "corrida", "trail_running": "corrida", "ultra_run": "corrida",
    "treadmill_running": "corrida",
    # walking e hiking NAO entram: veja IGNORAR, mais abaixo.
    "indoor_running": "corrida", "virtual_run": "corrida", "track_running": "corrida",
    "obstacle_run": "corrida",
    "cycling": "bike", "road_biking": "bike", "gravel_cycling": "bike",
    "indoor_cycling": "bike", "track_cycling": "bike",
    "mountain_biking": "bike", "cyclocross": "bike",
    "virtual_ride": "bike", "e_bike_road": "bike", "e_bike_fitness": "bike",
    "swimming": "natacao", "lap_swimming": "natacao", "open_water_swimming": "natacao",
    "strength_training": "academia", "weight_training": "academia",
    "fitness_equipment": "academia", "cardio_training": "academia",
    "hiit": "academia", "indoor_cardio": "academia",
    "barre": "academia", "pilates": "academia",
    "multi_sport": "duathlon", "multisport": "duathlon",
    "duathlon": "duathlon", "triathlon": "triathlon",
}
# O app so acompanha corrida, bike e natacao (mais forca, que aparece a
# parte). Caminhada a pe, trilha a pe e esportes de inverno nao entram —
# antes viravam "corrida" ou "outro" e cada lado contava de um jeito, que
# era a causa da diferenca de km entre o site e o app.
IGNORAR = {
    "yoga", "elliptical", "rowing", "incident_detected",
    "walking", "hiking", "casual_walking", "speed_walking",
    "mountaineering", "backcountry_skiing", "resort_skiing",
    "resort_skiing_snowboarding", "snowboarding", "cross_country_skiing",
    "skate_skiing", "snowshoeing", "ice_skating",
}

# Vale para os dois lados: so estes esportes sao gravados no Firebase.
ESPORTES_ACEITOS = {"corrida", "bike", "natacao", "academia",
                    "duathlon", "triathlon"}


def garmin_to_treino(act):
    tipo_g = (act.get("activityType") or {}).get("typeKey", "running").lower()
    if tipo_g in IGNORAR:
        return None
    # Tipo desconhecido do Garmin cairia em "outro" e entraria como corrida
    # no app. Melhor deixar de fora do que contar errado.
    if ESPORTE_MAP.get(tipo_g, "outro") not in ESPORTES_ACEITOS:
        return None
    dist_m   = act.get("distance", 0) or 0
    dur_secs = act.get("duration", 0) or 0
    start    = (act.get("startTimeLocal") or act.get("startTimeGMT") or "")[:10]
    return {
        "id":           "gm-" + str(act.get("activityId", "")),
        "esporte":      ESPORTE_MAP.get(tipo_g, "outro"),
        "tipo":         TIPO_MAP.get(tipo_g, "facil"),
        "data":         start,
        "distancia":    round(dist_m / 1000, 2),
        "duracao":      fmt_dur(dur_secs),
        "pace":         calc_pace(dist_m, dur_secs),
        "fcMed":        int(act.get("averageHR", 0) or 0),
        "fcMax":        int(act.get("maxHR", 0) or 0),
        "elevGain":     round(act.get("elevationGain", 0) or 0),
        "calorias":     int(act.get("calories", 0) or 0),
        "cadencia":     int(act.get("averageRunningCadenceInStepsPerMinute", 0) or 0),
        "oscilacao":    round(float(act.get("avgVerticalOscillation", 0) or act.get("averageVerticalOscillation", 0) or 0), 1),
        "contatoSolo":  int(act.get("avgGroundContactTime", 0) or act.get("averageGroundContactTime", 0) or 0),
        "razaoVertical": round(float(act.get("avgVerticalRatio", 0) or act.get("averageVerticalRatio", 0) or 0), 1),
        "passada":      round(float(act.get("avgStrideLength", 0) or act.get("averageStrideLength", 0) or 0), 2),
        "balanco":      round(float(act.get("avgGroundContactBalance", 0) or act.get("averageGroundContactBalance", 0) or 0), 1),
        "efAerobico":   round(float(act.get("trainingEffect", 0) or 0), 1),
        "efAnaerobico": round(float(act.get("anaerobicTrainingEffect", 0) or 0), 1),
        "vo2max":       round(float(act.get("vO2MaxValue", 0) or 0), 1),
        # Step Speed Loss (HRM 600): quanto de velocidade voce perde a
        # cada aterrissagem. O Garmin devolve em m/s; guardo em cm/s,
        # que e como o relogio mostra. Menor e melhor.
        "ssl":          round(float(act.get("avgStepSpeedLoss", 0) or 0) * 100, 1),
        "sslPct":       round(float(act.get("avgStepSpeedLossPercent", 0) or 0), 2),
        # Stamina (Forerunner 255/265/955/965 em diante). "Potencial" e
        # quanto de energia sobra para o resto da corrida; "disponivel" e
        # o tanque do momento. Zero quando o relogio nao mede.
        "staminaIni":   int(act.get("beginPotentialStamina", 0) or 0),
        "staminaFim":   int(act.get("endPotentialStamina", 0) or 0),
        "staminaMin":   int(act.get("minAvailableStamina", 0) or 0),
        "bbDif":        int(act.get("differenceBodyBattery", 0) or 0),
        "notas":        act.get("activityName", ""),
        "garminId":     str(act.get("activityId", "")),
    }


def semana_iso(data_str):
    try:
        d = datetime.strptime(data_str, "%Y-%m-%d")
        return d.strftime("%Y-W%V")
    except Exception:
        return "0000-W00"


def firebase_token():
    """Entra como VOCE, nao como anonimo.

    accounts:signUp criava um usuario anonimo NOVO a cada execucao.
    Enquanto a regra fosse "auth != null" isso passava — e passava
    tambem para qualquer estranho que achasse a chave no codigo-fonte.
    Com a regra auth.uid === 'seu-uid' a conta anonima e barrada e a
    sincronia pararia. Por isso agora entra com e-mail e senha, vindos
    dos secrets FIREBASE_EMAIL e FIREBASE_PASSWORD do GitHub."""
    email = os.environ.get("FIREBASE_EMAIL", "").strip()
    senha = os.environ.get("FIREBASE_PASSWORD", "")
    if not email or not senha:
        # Os secrets ainda nao foram criados (Etapa 2 da seguranca). Ate la,
        # entra como anonimo, que e como o sync sempre funcionou. Sem este
        # retorno o sync abortaria e nenhum dado seria atualizado.
        log("AVISO: sem os secrets FIREBASE_EMAIL / FIREBASE_PASSWORD. "
            "Entrando como anonimo, como antes.")
        url  = f"https://identitytoolkit.googleapis.com/v1/accounts:signUp?key={FIREBASE_KEY}"
        body = json.dumps({"returnSecureToken": True}).encode()
        req  = urlreq.Request(url, data=body,
                              headers={"Content-Type": "application/json"})
        with urlreq.urlopen(req, timeout=10) as r:
            return json.loads(r.read()).get("idToken", "")
    url  = f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={FIREBASE_KEY}"
    body = json.dumps({"email": email, "password": senha,
                       "returnSecureToken": True}).encode()
    req  = urlreq.Request(url, data=body, headers={"Content-Type": "application/json"})
    log(f"Firebase: tentando entrar como '{email}' (senha com {len(senha)} caracteres)")
    try:
        with urlreq.urlopen(req, timeout=15) as r:
            j = json.loads(r.read())
        log(f"Firebase: autenticado como {email} (uid {j.get('localId','?')})")
        return j.get("idToken", "")
    except urlreq.HTTPError as e:
        # o corpo da resposta traz o motivo exato; sem ler isto so sobra
        # "400 Bad Request", que nao ajuda ninguem
        try:
            detalhe = json.loads(e.read()).get("error", {}).get("message", "")
        except Exception:
            detalhe = ""
        explica = {
            "EMAIL_NOT_FOUND":  "esse e-mail nao existe no Authentication do projeto",
            "INVALID_PASSWORD": "a senha nao confere",
            "INVALID_LOGIN_CREDENTIALS": "e-mail ou senha nao conferem",
            "MISSING_PASSWORD": "o secret FIREBASE_PASSWORD chegou vazio",
            "INVALID_EMAIL":    "o secret FIREBASE_EMAIL nao parece um e-mail",
            "USER_DISABLED":    "essa conta esta desativada no console",
            "TOO_MANY_ATTEMPTS_TRY_LATER": "muitas tentativas seguidas; espere alguns minutos",
        }.get(detalhe.split(":")[0].strip(), "")
        log(f"ERRO no login do Firebase: HTTP {e.code} · {detalhe or 'sem detalhe'}"
            + (f" — {explica}" if explica else ""))
        sys.exit(1)
    except Exception as e:
        log(f"ERRO no login do Firebase: {e}")
        sys.exit(1)


CIRURGIA = CIRURGIA_DATA


# Gravacoes que misturam esportes numa atividade so. O Garmin salva tudo com
# um tipo unico, entao a quilometragem cai no balde errado. Aqui a atividade
# original vira a parte do esporte dominante e o restante sai como registro
# separado. Sem isso o duatlo de 26/04/2026 joga 16 km de corrida na bike.
AJUSTES_MULTISPORT = {
    "22667741915": {  # 26/04/2026 — "8k bike + 16k running + 8k bike"
        "esporte_extra": "corrida",
        "tipo_extra":    "facil",
        "km_original":   16.23,
        "km_extra":      16.23,
        "nota":          "Duatlo 26/04/2026 - parte de corrida (divisao 50/50)",
    },
}


def dur_seg(txt):
    """'2:51:07' ou '48:12' -> segundos. 0 se nao der para ler."""
    try:
        p = [int(x) for x in str(txt).split(":")]
    except Exception:
        return 0
    if len(p) == 3: return p[0] * 3600 + p[1] * 60 + p[2]
    if len(p) == 2: return p[0] * 60 + p[1]
    return 0


def aplicar_ajustes(treinos):
    """Divide as atividades multiesporte listadas em AJUSTES_MULTISPORT.

    A duracao tambem e repartida, proporcional a distancia de cada trecho.
    Se ficasse inteira nos dois registros o total de horas de treino
    dobraria nesse dia."""
    extras = []
    for t in treinos:
        aj = AJUSTES_MULTISPORT.get(t.get("garminId"))
        if not aj:
            continue
        total_seg = dur_seg(t.get("duracao"))
        km_tot    = aj["km_original"] + aj["km_extra"]
        seg_orig  = int(total_seg * aj["km_original"] / km_tot) if km_tot else 0
        seg_extra = total_seg - seg_orig

        novo = dict(t)
        novo["id"]        = t["id"] + "-x"
        novo["garminId"]  = t["garminId"] + "-x"
        novo["esporte"]   = aj["esporte_extra"]
        novo["tipo"]      = aj["tipo_extra"]
        novo["distancia"] = aj["km_extra"]
        novo["duracao"]   = fmt_dur(seg_extra)
        novo["pace"]      = calc_pace(aj["km_extra"] * 1000, seg_extra)
        novo["notas"]     = aj["nota"]
        extras.append(novo)

        t["distancia"] = aj["km_original"]
        t["duracao"]   = fmt_dur(seg_orig)
        t["pace"]      = calc_pace(aj["km_original"] * 1000, seg_orig)

        log(f"Ajuste multiesporte em {t['garminId']}: "
            f"{aj['km_original']} km {t['esporte']} + {aj['km_extra']} km {aj['esporte_extra']}")
    return treinos + extras


def pace_seg(txt):
    """'5:33' -> 333. Devolve None se nao der para ler."""
    try:
        p = str(txt).split(":")
        return int(p[0]) * 60 + int(p[1]) if len(p) == 2 else None
    except Exception:
        return None


def resumo_publico(treinos):
    """So os totais de corrida, bike e natacao desde a cirurgia.

    Nada de sono, estresse, HRV ou coordenada — esses ficam no no
    protegido, que exige login. Aqui vai o que qualquer um veria no
    Strava: quanto de cada esporte."""
    desde = [t for t in treinos if t["data"] >= CIRURGIA]
    if not desde:
        return None

    def soma(esporte, fora=()):
        a = [t for t in desde if t["esporte"] == esporte and t["tipo"] not in fora]
        return {"km": round(sum(t["distancia"] for t in a), 1), "n": len(a)}

    hoje = datetime.today()
    return {
        "desde":      CIRURGIA,
        "atualizado": hoje.strftime("%Y-%m-%dT%H:%M:%S"),
        "corrida":    soma("corrida", ("caminhada",)),
        "bike":       soma("bike"),
        "natacao":    soma("natacao"),
    }


def firebase_put(path, data, token):
    url  = f"{FIREBASE_DB}/{path}.json?auth={token}"
    body = json.dumps(data, ensure_ascii=False).encode()
    req  = urlreq.Request(url, data=body, method="PUT",
                          headers={"Content-Type": "application/json"})
    with urlreq.urlopen(req, timeout=20) as r:
        return r.status == 200


def firebase_get(path, token):
    """Le um no do Firebase. Devolve None se nao existir ou se der erro."""
    url = f"{FIREBASE_DB}/{path}.json?auth={token}"
    try:
        with urlreq.urlopen(url, timeout=20) as r:
            if r.status != 200:
                return None
            return json.loads(r.read().decode() or "null")
    except Exception as e:
        log(f"Firebase leitura falhou em {path}: {e}")
        return None


def publicar_semana(token, pacote=None):
    """Copia o pacote que o app montou (ST.garminSemana) para um arquivo do
    repositorio, de onde o assistente le para criar os workouts no Garmin.

    Este script NAO decide nada de treino: ritmos, distancias e reparticao
    das sessoes vem prontos do fix.js. Aqui e so copia. Se um dia essa
    regra for quebrada, passam a existir duas versoes da mesma conta e
    elas vao discordar.
    """
    if pacote is None:
        pacote = firebase_get("treinos_coach_v2/luiz/garminSemana", token)
    if not pacote or not isinstance(pacote, dict):
        log("Semana do Garmin: o app ainda nao gravou o pacote (abra o app uma vez)")
        return False

    sessoes = pacote.get("sessoes") or []

    # Um pacote vazio ou sem carimbo NAO pode apagar a semana boa que ja
    # esta publicada. Se o app tropecar, o certo e o arquivo antigo ficar
    # onde esta — ele vem com data e quem le sabe julgar se envelheceu.
    if not sessoes or not pacote.get("gerado"):
        log("Semana do Garmin: pacote vazio ou sem carimbo, mantendo o anterior")
        return False

    destino = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "treinos-v2", "semana.json")
    os.makedirs(os.path.dirname(destino), exist_ok=True)

    antigo = None
    if os.path.exists(destino):
        try:
            with open(destino, encoding="utf-8") as f:
                antigo = json.load(f)
        except Exception:
            antigo = None

    # nao reescreve por reescrever: o commit so acontece se mudou de verdade
    if antigo and antigo.get("gerado") == pacote.get("gerado"):
        log(f"Semana do Garmin: sem novidade ({len(sessoes)} sessoes)")
        return False

    with open(destino, "w", encoding="utf-8") as f:
        json.dump(pacote, f, ensure_ascii=False, indent=1)
    log(f"Semana do Garmin publicada: {len(sessoes)} sessoes, "
        f"gerada em {pacote.get('gerado', '?')[:16]}")
    return True


# ══════════════════════════════════════════════════════════════════════
#  SEMANA NO GARMIN
#
#  Este bloco NAO decide nada de treino. Ritmos, distancias e a divisao
#  entre aquecimento e parte principal ja vem prontos do fix.js, dentro
#  do no garminSemana. Aqui e traducao para o vocabulario do Garmin e
#  mais nada. Se um dia alguem puser regra de treino aqui, passam a
#  existir duas versoes da mesma conta, e elas vao discordar.
# ══════════════════════════════════════════════════════════════════════


def _resposta(r):
    """O garth as vezes devolve um Response do requests, as vezes ja o
    JSON pronto. Aceito os dois."""
    if r is None:
        return {}
    if hasattr(r, "json"):
        try:
            return r.json()
        except Exception:
            return {}
    return r if isinstance(r, (dict, list)) else {}


_FORMA = {}   # lembra qual jeito funcionou, para nao tentar de novo


def _chamar(g, metodo, path, payload=None):
    """Chama o Garmin sem depender de UMA assinatura.

    A TERCEIRA TENTATIVA MINHA NESTE PONTO, e desta vez sem adivinhar.
    O erro que voltou duas vezes —

        Client._run_request() got multiple values for argument 'method'

    — acontece porque o connectapi da sua versao do garth e assim:

        def connectapi(self, path, **kwargs):
            return self.request("GET", "connectapi", path, api=True, **kwargs)

    O "GET" esta FIXO. Qualquer method= que eu mande entra pelo
    **kwargs e colide. Nao ha jeito de mandar POST por ali, em versao
    nenhuma. Foi burrice minha insistir nesse caminho duas vezes.

    Entao nao uso mais o connectapi para escrever. Uso os verbos
    diretos (post, delete), que existem no garth antigo e no novo, e
    deixo uma segunda e uma terceira forma como reserva.

    So troco de forma quando o erro e de ASSINATURA (TypeError). Se o
    Garmin recusar de verdade — 400, 401, 500 —, o erro sobe na hora,
    porque tentar outra assinatura nao consertaria nada e so
    esconderia o motivo.
    """
    kw = {"json": payload} if payload is not None else {}
    verbo = metodo.lower()

    formas = []
    fn = getattr(g, verbo, None)
    if callable(fn):
        formas.append((f"g.{verbo}('connectapi', path, api=True)",
                       lambda: fn("connectapi", path, api=True, **kw)))
    if hasattr(g, "request"):
        formas.append((f"g.request('{metodo}', 'connectapi', path, api=True)",
                       lambda: g.request(metodo, "connectapi", path, api=True, **kw)))
    if hasattr(g, "connectapi"):
        formas.append((f"g.connectapi(path, method='{metodo}')",
                       lambda: g.connectapi(path, method=metodo, **kw)))

    # se ja descobrimos a forma boa, vai direto nela
    if _FORMA.get(verbo):
        formas = [f for f in formas if f[0] == _FORMA[verbo]] + \
                 [f for f in formas if f[0] != _FORMA[verbo]]

    recusas = []
    for nome, chamada in formas:
        try:
            r = chamada()
        except TypeError as e:
            recusas.append(f"{nome} -> {e}")
            continue
        if not _FORMA.get(verbo):
            _FORMA[verbo] = nome
            log(f"Garmin: {metodo} funciona por {nome}")
        return _resposta(r)

    raise RuntimeError("nenhuma assinatura serviu para " + metodo + ": " +
                       " | ".join(recusas))


def _garth(api):
    """Devolve o cliente garth de dentro do garminconnect.

    POR QUE NAO USO api.connectapi(). O embrulho do garminconnect na
    versao instalada chama o transporte assim:

        self._run_request(method, path, ...)

    passando o method POR POSICAO. Quando eu tambem mandava
    method="POST" por palavra-chave, o Python reclamava:

        Client._run_request() got multiple values for argument 'method'

    e as quatro sessoes falhavam. O garth, que fica uma camada abaixo,
    tem a assinatura connectapi(path, method="GET", **kwargs) e aceita
    a palavra-chave sem ambiguidade. Entao falo com ele direto.

    O nome do atributo mudou entre versoes (client, garth), por isso
    procuro os dois em vez de fixar um.
    """
    for nome in ("garth", "client"):
        g = getattr(api, nome, None)
        if g is not None and hasattr(g, "connectapi"):
            return g, nome
    return None, None


PASSO_ID = {"warmup": (1, "warmup"), "cooldown": (2, "cooldown"),
            "interval": (3, "interval"), "recovery": (4, "recovery")}
FIM_ID   = {"time": (2, "time"), "distance": (3, "distance")}


def _passo_dto(p, ordem):
    """Traduz um passo do pacote para o formato que o Garmin espera."""
    if p.get("tipo") == "repetir":
        dentro = []
        for i, q in enumerate(p.get("passos") or [], start=1):
            dentro.append(_passo_dto(q, i))
        return {
            "type": "RepeatGroupDTO",
            "stepOrder": ordem,
            "stepType": {"stepTypeId": 6, "stepTypeKey": "repeat"},
            "numberOfIterations": p["vezes"],
            # sem o conditionTypeId 7 o Garmin corrompe a contagem em silencio
            "endCondition": {"conditionTypeId": 7, "conditionTypeKey": "iterations"},
            "endConditionValue": p["vezes"],
            "workoutSteps": dentro,
        }

    tid, tkey = PASSO_ID[p["tipo"]]
    cid, ckey = FIM_ID[p["fim"]]
    dto = {
        "type": "ExecutableStepDTO",
        "stepOrder": ordem,
        "stepType": {"stepTypeId": tid, "stepTypeKey": tkey},
        "description": p.get("texto", ""),
        "endCondition": {"conditionTypeId": cid, "conditionTypeKey": ckey},
        "endConditionValue": p["valor"],
    }
    if p.get("rapido"):
        # ja vem em metros por segundo, prontos. Nao converter.
        dto["targetType"] = {"workoutTargetTypeId": 6, "workoutTargetTypeKey": "pace.zone"}
        dto["targetValueOne"] = p["rapido"]
        dto["targetValueTwo"] = p["lento"]
    return dto


def _workout_dto(sessao):
    corrida = {"sportTypeId": 1, "sportTypeKey": "running"}
    passos  = [_passo_dto(p, i) for i, p in enumerate(sessao["passos"], start=1)]
    return {
        "sportType": corrida,
        "workoutName": sessao["nome"][:80],
        "description": sessao.get("nota", ""),
        "workoutSegments": [{
            "segmentOrder": 1,
            "sportType": corrida,
            "workoutSteps": passos,
        }],
    }


def _agendados_em(g, data):
    """O que ja esta no calendario naquele dia.

    O CALENDARIO E A VERDADE, nao o meu caderninho. O registro em
    garminEnviado so conhece o que ESTE script criou — nao sabe de nada
    que tenha entrado por fora. Se eu confiar so nele, o que entrou por
    fora vira duplicata para sempre.

    Melhor esforco: se o endpoint mudar, devolvo lista vazia e o
    mecanismo principal (o par workoutId + scheduleId guardado) segura
    sozinho.
    """
    try:
        ano, mes = int(data[:4]), int(data[5:7])
        # o calendario do Garmin conta os meses a partir de zero
        r = _chamar(g, "GET", f"/calendar-service/year/{ano}/month/{mes - 1}")
        itens = (r or {}).get("calendarItems") or []
        out = []
        for it in itens:
            if it.get("itemType") != "workout":
                continue
            if str(it.get("date") or it.get("calendarDate") or "")[:10] != data:
                continue
            out.append({"sched": it.get("id"), "workout": it.get("workoutId"),
                        "nome": it.get("title") or it.get("workoutName")})
        return out
    except Exception as e:
        log(f"Garmin: nao consegui ler o calendario de {data}: {e}")
        return None          # None = nao sei, diferente de [] = vazio


def _remover(g, sched, wid):
    """Tira do calendario e so depois apaga o modelo.

    ERA AQUI O DEFEITO DA DUPLICIDADE. Eu apagava so o WORKOUT e
    achava que a agenda ia junto. Nao vai: a entrada do calendario tem
    id proprio e continua la, apontando para um modelo que nem existe
    mais. Como o codigo seguia em frente e criava o novo, cada
    recomposicao do bloco somava mais uma linha no seu dia.
    """
    ok = True
    if sched:
        try:
            _chamar(g, "DELETE", f"/workout-service/schedule/{sched}")
        except Exception as e:
            log(f"Garmin: falhei ao desagendar {sched}: {e}")
            ok = False
    if wid:
        try:
            _chamar(g, "DELETE", f"/workout-service/workout/{wid}")
        except Exception as e:
            log(f"Garmin: falhei ao apagar o modelo {wid}: {e}")
    return ok


def subir_semana_garmin(api, token, pacote):
    """DESLIGADA em 24/08/2026. Nao escreve mais no Garmin.

    Motivo: quem monta as corridas agora e o coach humano, direto no
    Garmin Connect. Esta funcao criava os treinos do coach automatico e,
    para nao acumular dois no mesmo dia, APAGAVA o que ja estivesse
    agendado — sem saber distinguir o que era dela e o que era do
    treinador. Em 24/08 o pacote do app colidia com os treinos de 25/08
    e 27/08 montados pelo coach humano, que seriam removidos na rodada
    seguinte.

    Regra do Luiz, textual: "jamais apagar o que o meu coach humano
    colocou no garmin, jamais".

    O calendario do Garmin passa a ser fonte da verdade, so de leitura.
    Quem le e buscar_agendados(), mais abaixo.

    Para reativar algum dia, ponha ENVIAR_SEMANA_PARA_GARMIN = True —
    mas antes resolva como distinguir treino do app de treino do
    treinador, senao o apagamento volta junto.
    """
    if not ENVIAR_SEMANA_PARA_GARMIN:
        log("Garmin: envio app→Garmin esta DESLIGADO "
            "(o calendario e do coach humano). Nada foi criado nem apagado.")
        return

    sessoes = pacote.get("sessoes") or []
    carimbo = pacote.get("gerado")
    if not sessoes or not carimbo:
        return

    g, via = _garth(api)
    if g is None:
        log("Garmin: nao achei o cliente garth dentro do garminconnect — nada sobe")
        return
    log(f"Garmin: falando com o Connect via api.{via}")

    hoje  = datetime.now().date()
    envio = firebase_get("treinos_coach_v2/luiz/garminEnviado", token) or {}
    if not isinstance(envio, dict):
        envio = {}

    novos, trocados, erros = 0, 0, 0

    for s in sessoes:
        data = s.get("data")
        if not data:
            continue
        try:
            d = datetime.strptime(data, "%Y-%m-%d").date()
        except ValueError:
            continue
        if d < hoje or (d - hoje).days > 7:
            continue

        ja = envio.get(data) or {}
        if ja.get("gerado") == carimbo and ja.get("id"):
            continue                      # ja subiu, nada mudou

        # ── limpar o dia ANTES de criar ──
        # Primeiro o que eu mesmo criei, depois o que o calendario
        # mostrar. Se a limpeza falhar, NAO crio: um treino velho no
        # dia e um problema pequeno; dois treinos no dia e o que voce
        # viu, e nao da para saber qual seguir.
        limpo = True
        if ja.get("id") or ja.get("sched"):
            if not _remover(g, ja.get("sched"), ja.get("id")):
                limpo = False

        naquele_dia = _agendados_em(g, data)
        if naquele_dia is None:
            # nao consegui ler o calendario: sigo so com o meu registro
            pass
        else:
            for it in naquele_dia:
                if it.get("sched") and it.get("sched") != ja.get("sched"):
                    log(f"Garmin: {data} tinha outro treino agendado, removendo")
                    if not _remover(g, it.get("sched"), it.get("workout")):
                        limpo = False

        if not limpo:
            erros += 1
            log(f"Garmin: {data} NAO subiu — nao consegui limpar o dia antes. "
                f"Melhor deixar o antigo do que criar duplicata.")
            continue

        try:
            criado = _chamar(g, "POST", "/workout-service/workout", _workout_dto(s))
            wid = (criado or {}).get("workoutId")
            if not wid:
                raise RuntimeError("resposta sem workoutId")

            ag = _chamar(g, "POST", f"/workout-service/schedule/{wid}", {"date": data})
            sched = (ag or {}).get("workoutScheduleId") or (ag or {}).get("id")

            # guardo TAMBEM o id da agenda: sem ele nao da para desagendar,
            # e foi essa falta que produziu as duplicatas
            envio[data] = {"id": wid, "sched": sched,
                           "gerado": carimbo, "nome": s.get("nome")}
            if ja.get("id"):
                trocados += 1
            else:
                novos += 1
            log(f"Garmin: {s.get('nome')} agendado para {data}")
        except Exception as e:
            erros += 1
            log(f"Garmin: FALHOU {data} — {e}")

    # esquece o que ja passou, para o registro nao crescer para sempre
    envio = {k: v for k, v in envio.items()
             if k >= (hoje - timedelta(days=30)).strftime("%Y-%m-%d")}

    if novos or trocados:
        firebase_put("treinos_coach_v2/luiz/garminEnviado", envio, token)
        log(f"Garmin: {novos} novos, {trocados} substituidos, {erros} com erro")
    elif erros:
        log(f"Garmin: nenhum subiu, {erros} com erro")


def linha_stress(sd, d):
    """Stress do dia em 480 casas de 3 minutos, no horario local.

    Devolve {"v": "12,15,a,,x,..."}: numero = nivel 0-100, "a" = em
    atividade (Garmin manda -2), "x" = nao medido (-1), vazio = sem
    leitura. Virgulas finais sao cortadas para ocupar menos.
    """
    if not sd or not sd.get("stressValuesArray"):
        return None
    try:
        fmt = lambda t: datetime.strptime(t[:19], "%Y-%m-%dT%H:%M:%S")
        desvio = fmt(sd["startTimestampLocal"]) - fmt(sd["startTimestampGMT"])
    except Exception:
        return None
    casas = [""] * 480
    for par in sd["stressValuesArray"]:
        if not par or len(par) < 2 or par[0] is None or par[1] is None:
            continue
        local = datetime.utcfromtimestamp(par[0] / 1000) + desvio
        if local.strftime("%Y-%m-%d") != d:
            continue
        k = (local.hour * 60 + local.minute) // 3
        v = int(par[1])
        casas[k] = "a" if v == -2 else "x" if v < 0 else str(min(100, v))
    txt = ",".join(casas).rstrip(",")
    return {"v": txt} if txt.strip(",x") else None


def safe_get(api, fn, *args, delay=0.4):
    try:
        result = fn(*args)
        time.sleep(delay)
        return result
    except Exception:
        time.sleep(delay)
        return None


# ── Longao quilometro a quilometro ────────────────────────────────────
# O resumo da atividade so traz medias. Para ver a energia ao longo do
# longao (pace x FC x stamina) e preciso da serie da atividade. Ela vem
# do get_activity_details; os nomes das metricas mudam de relogio para
# relogio, por isso procuro pelo nome e nao por posicao fixa.
LONGAO_KM   = 14      # a partir daqui a corrida conta como longao
LONGAO_DIAS = 120     # janela de longoes que recebem o detalhe


def _idx(desc, *nomes, contem=None):
    for n in nomes:
        if n in desc:
            return desc[n]
    if contem:
        for k, i in desc.items():
            kl = k.lower()
            if all(c in kl for c in contem):
                return i
    return None


def parciais_por_km(det):
    """Serie do Garmin -> lista por km: pace (s/km, so tempo em
    movimento), FC media, stamina disponivel e potencial no fim do km,
    subida e cadencia. Devolve [] se a serie nao tiver distancia."""
    if not det:
        return []
    desc = {d.get("key"): d.get("metricsIndex")
            for d in (det.get("metricDescriptors") or []) if d.get("key")}
    linhas = [m.get("metrics") or [] for m in (det.get("activityDetailMetrics") or [])]
    iD  = _idx(desc, "sumDistance")
    iT  = _idx(desc, "sumMovingDuration", "sumDuration", "sumElapsedDuration")
    iHR = _idx(desc, "directHeartRate")
    iEl = _idx(desc, "directElevation")
    iCd = _idx(desc, "directDoubleCadence")
    iCs = _idx(desc, "directRunCadence")
    iSA = _idx(desc, "directAvailableStamina", contem=("stamina", "avail"))
    iSP = _idx(desc, "directPotentialStamina", contem=("stamina", "potential"))
    if iD is None or iT is None or not linhas:
        return []

    def v(row, i):
        if i is None or i >= len(row):
            return None
        x = row[i]
        return x if isinstance(x, (int, float)) else None

    kms = {}
    ult_el = None
    for row in linhas:
        d, t = v(row, iD), v(row, iT)
        if d is None or t is None:
            continue
        k = int(d // 1000)
        b = kms.setdefault(k, {"d0": d, "t0": t, "d1": d, "t1": t, "hr": [],
                               "cad": [], "sa": None, "sp": None, "sobe": 0.0})
        b["d1"], b["t1"] = d, t
        hr = v(row, iHR)
        if hr and hr > 40:
            b["hr"].append(hr)
        cad = v(row, iCd)
        if not cad:
            cs = v(row, iCs)
            cad = cs * 2 if cs and cs < 130 else cs
        if cad and cad > 100:
            b["cad"].append(cad)
        sa, sp = v(row, iSA), v(row, iSP)
        if sa is not None:
            b["sa"] = sa
        if sp is not None:
            b["sp"] = sp
        el = v(row, iEl)
        if el is not None:
            # 1 m de folga: o ruido do barometro somado amostra a amostra
            # inventaria dezenas de metros de subida num percurso plano
            if ult_el is None or el < ult_el - 1:
                ult_el = el
            elif el > ult_el + 1:
                b["sobe"] += el - ult_el
                ult_el = el

    # o inicio de cada km e o fim do anterior, senao some o trecho entre
    # a ultima amostra de um km e a primeira do seguinte
    ordem = sorted(kms)
    for a, b in zip(ordem, ordem[1:]):
        kms[b]["d0"], kms[b]["t0"] = kms[a]["d1"], kms[a]["t1"]

    out = []
    for k in ordem:
        b = kms[k]
        dist, dur = b["d1"] - b["d0"], b["t1"] - b["t0"]
        if dist < 300 or dur <= 0:
            continue
        lin = {"km": round(b["d1"] / 1000, 2),
               "p":  int(round(dur / (dist / 1000)))}
        if b["hr"]:
            lin["fc"] = int(round(sum(b["hr"]) / len(b["hr"])))
        if b["cad"]:
            lin["cad"] = int(round(sum(b["cad"]) / len(b["cad"])))
        if b["sa"] is not None:
            lin["sa"] = int(round(b["sa"]))
        if b["sp"] is not None:
            lin["sp"] = int(round(b["sp"]))
        if b["sobe"] >= 1:
            lin["sobe"] = int(round(b["sobe"]))
        out.append(lin)
    return out


def parciais_das_voltas(sp):
    """Plano B: as voltas do relogio (auto-lap de 1 km, na maioria).
    Sem stamina, mas com pace e FC por trecho."""
    out, acum = [], 0.0
    for l in (sp or {}).get("lapDTOs") or []:
        dist = l.get("distance") or 0
        dur  = l.get("movingDuration") or l.get("duration") or 0
        if dist < 300 or dur <= 0:
            acum += dist
            continue
        acum += dist
        lin = {"km": round(acum / 1000, 2), "p": int(round(dur / (dist / 1000)))}
        if l.get("averageHR"):
            lin["fc"] = int(l["averageHR"])
        cad = l.get("averageRunCadence")
        if cad:
            lin["cad"] = int(round(cad))
        if l.get("elevationGain"):
            lin["sobe"] = int(round(l["elevationGain"]))
        out.append(lin)
    return out


def anexar_parciais(api, treinos, hoje):
    limite = (hoje - timedelta(days=LONGAO_DIAS)).strftime("%Y-%m-%d")
    longoes = [t for t in treinos if t["esporte"] == "corrida"
               and t["distancia"] >= LONGAO_KM and t["data"] >= limite and t.get("garminId")]
    if not longoes:
        return
    log(f"Detalhe km a km de {len(longoes)} longoes...")
    serie = voltas = com_stamina = 0
    for t in longoes:
        det = safe_get(api, api.get_activity_details, t["garminId"], 2000, 4000, delay=0.5)
        P = parciais_por_km(det)
        if P:
            serie += 1
        else:
            P = parciais_das_voltas(safe_get(api, api.get_activity_splits, t["garminId"], delay=0.4))
            if P:
                voltas += 1
        if P:
            t["parciais"] = P
            if any("sp" in x or "sa" in x for x in P):
                com_stamina += 1
    log(f"Longoes: {serie} pela serie, {voltas} pelas voltas, {com_stamina} com stamina")


# ── ACADEMIA PELO RELOGIO (10/12/2026) ────────────────────────────
# Desde outubro o Luiz faz a academia com o treino que o robo
# hevy-garmin manda ao relogio, e nao registra mais no Hevy. O app so
# contava como "feita" (e so somava peso) o que vinha do Hevy: a
# academia sumia e o peso dos ultimos 7 dias ficava em 0. Aqui cada
# treino de forca do Garmin ganha as series que o relogio gravou:
#   exercicios  — [{nome, series "3x8", kg (a maior carga)}]
#   kgLevantado — carga x repeticoes de todas as series, em kg
def _nome_exercicio(ex):
    bruto = (ex or {}).get("name") or (ex or {}).get("category") or ""
    if not bruto or bruto.upper() == "UNKNOWN":
        return "Exercício"
    return bruto.replace("_", " ").title()


def _kg_da_serie(st):
    w = st.get("weight")
    if w is None:
        return 0.0
    try:
        w = float(w)
    except (TypeError, ValueError):
        return 0.0
    # a API devolve a carga em gramas (20 kg = 20000)
    return w / 1000.0 if w > 500 else w


def anexar_series_forca(api, treinos, limite=80):
    g, _ = _garth(api)
    if g is None:
        log("Academia: sem acesso ao Garmin para ler as series")
        return
    alvo = [t for t in treinos if t.get("esporte") == "academia" and t.get("garminId")]
    alvo.sort(key=lambda t: t.get("data", ""), reverse=True)
    ok = mostrado = 0
    for t in alvo[:limite]:
        try:
            j = _chamar(g, "GET", f"/activity-service/activity/{t['garminId']}/exerciseSets")
        except Exception as e:
            log(f"Academia: series de {t['data']} falharam: {e}")
            continue
        sets = (j or {}).get("exerciseSets") or []
        ativos = [x for x in sets if str(x.get("setType", "")).upper() == "ACTIVE"]
        if ativos and not mostrado:
            a = ativos[0]
            log(f"Academia: exemplo de serie ({t['data']}): reps={a.get('repetitionCount')} "
                f"weight={a.get('weight')} exercicio={(a.get('exercises') or [{}])[0]}")
            mostrado = 1
        grupos, volume = [], 0.0
        for x in ativos:
            e0 = (x.get("exercises") or [{}])[0] or {}
            nome = _nome_exercicio(e0)
            reps = int(x.get("repetitionCount") or 0)
            kg = _kg_da_serie(x)
            volume += reps * kg
            if grupos and grupos[-1]["nome"] == nome:
                grupos[-1]["reps"].append(reps)
                grupos[-1]["kg"] = max(grupos[-1]["kg"], kg)
            else:
                grupos.append({"nome": nome, "reps": [reps], "kg": kg,
                               "cat": e0.get("category") or "", "ex": e0.get("name") or ""})
        ex = []
        for gr in grupos:
            reps = [r for r in gr["reps"] if r]
            if reps and len(set(reps)) == 1:
                series = f"{len(gr['reps'])}×{reps[0]}"
            elif reps:
                series = f"{len(gr['reps'])}×{min(reps)}-{max(reps)}"
            else:
                series = f"{len(gr['reps'])} séries"
            ex.append({"nome": gr["nome"], "series": series, "kg": round(gr["kg"], 1),
                       "cat": gr["cat"], "ex": gr["ex"]})
        t["exercicios"] = ex
        t["kgLevantado"] = round(volume)
        t["seriesFeitas"] = len(ativos)
        ok += 1
    log(f"Academia: series lidas em {ok} de {len(alvo[:limite])} treinos de forca do relogio")


def env_int(name, default, min_v=1, max_v=365):
    raw = (os.environ.get(name, "") or "").strip()
    if not raw:
        return default
    try:
        v = int(raw)
    except Exception:
        return default
    return max(min_v, min(max_v, v))


# ── Treinos agendados pelo coach humano no Garmin Connect ─────────────
# O calendário do Garmin não vem pelos endpoints REST comuns; é preciso
# consultar o GraphQL. Falha aqui nunca derruba o sync: o app simplesmente
# fica sem a agenda até a próxima rodada.
SPORT_MAP_AGENDA = {
    "running": "corrida", "cycling": "bike", "swimming": "natacao",
    "strength_training": "academia", "cardio_training": "academia",
    "other": "outro",
}


def _pace_de_ms(v):
    """O Garmin manda velocidade em m/s; o app mostra min/km."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    if v <= 0.1:
        return None
    seg = 1000.0 / v
    if seg > 1800:            # mais lento que 30 min/km: e caminhada/erro
        return None
    return "%d:%02d" % (int(seg // 60), int(round(seg % 60)))


def _faixa_pace(p):
    # low = velocidade menor = pace mais lento. Mostro do lento para o rapido.
    lento  = _pace_de_ms(p.get("target_value_low") or p.get("targetValueOne"))
    rapido = _pace_de_ms(p.get("target_value_high") or p.get("targetValueTwo"))
    if lento and rapido and lento != rapido:
        return f"{lento}–{rapido}/km"
    return f"{lento or rapido}/km" if (lento or rapido) else ""


TIPO_PASSO = {
    "warmup": "Aquecimento", "cooldown": "Desaquecimento",
    "interval": "Forte", "rest": "Recuperação",
    "recovery": "Recuperação", "other": "Bloco",
}


def _passo_simples(p):
    tipo = (p.get("type") or p.get("stepType") or "other").lower()
    seg  = p.get("end_condition_value")
    cond = (p.get("end_condition") or "").lower()
    item = {"t": p.get("description") or TIPO_PASSO.get(tipo, "Bloco")}
    if cond == "time" and seg:
        item["seg"] = int(float(seg))
    elif cond == "distance" and seg:
        item["m"] = int(float(seg))
    elif "lap" in cond:
        item["livre"] = True
    pace = _faixa_pace(p)
    if pace:
        item["pace"] = pace
    return item


def _achatar(passos):
    """Devolve a lista de blocos, preservando as repeticoes."""
    out = []
    for p in (passos or []):
        tipo = (p.get("type") or "").lower()
        if tipo == "repeat" or p.get("steps"):
            vezes = int(p.get("repeat_count") or p.get("end_condition_value") or 1)
            dentro = _achatar(p.get("steps") or [])
            if dentro:
                out.append({"rep": vezes, "itens": dentro})
        else:
            out.append(_passo_simples(p))
    return out


def _passos_do_workout(g, wid, cache):
    """Os blocos reais do treino, para o app nao inventar os proprios."""
    if not wid or g is None:
        return None
    wid = str(wid)
    if wid in cache:
        return cache[wid]
    try:
        w = _chamar(g, "GET", f"/workout-service/workout/{wid}")
    except Exception as e:
        log(f"AVISO: passos do treino {wid} nao vieram: {e}")
        cache[wid] = None
        return None
    segs = (w or {}).get("workoutSegments") or []
    passos = []
    for s in segs:
        passos.extend(_achatar(s.get("workoutSteps") or []))
    cache[wid] = passos or None
    return cache[wid]


def buscar_agendados(api, dias_frente=35, dias_tras=7):
    hoje = datetime.today()
    ini  = (hoje - timedelta(days=dias_tras)).strftime("%Y-%m-%d")
    fim  = (hoje + timedelta(days=dias_frente)).strftime("%Y-%m-%d")

    try:
        query = {
            "query": f'query{{workoutScheduleSummariesScalar(startDate:"{ini}", endDate:"{fim}")}}'
        }
        result = api.query_garmin_graphql(query)
    except Exception as e:
        log(f"AVISO: não foi possível buscar treinos agendados: {e}")
        return []

    if not result or "data" not in result:
        log("AVISO: resposta vazia do GraphQL de treinos agendados")
        return []

    bruto = result.get("data", {}).get("workoutScheduleSummariesScalar", []) or []
    agenda = []
    g, _via = _garth(api)
    cache_passos = {}

    for s in bruto:
        data = s.get("scheduleDate")
        if not data:
            continue
        esporte_raw = (s.get("workoutType") or "").lower()
        item = {
            "data":     data,
            "nome":     s.get("workoutName") or "Treino",
            "esporte":  SPORT_MAP_AGENDA.get(esporte_raw, esporte_raw or "outro"),
            "feito":    s.get("associatedActivityId") is not None,
            "workoutId": s.get("workoutId") or s.get("workoutUuid") or "",
        }
        if s.get("estimatedDurationInSecs"):
            item["duracaoSeg"] = int(s["estimatedDurationInSecs"])
        if s.get("estimatedDistanceInMeters"):
            item["distanciaM"] = round(float(s["estimatedDistanceInMeters"]))
        if s.get("isRestDay"):
            item["descanso"] = True
        if s.get("race"):
            item["prova"] = True
        if s.get("tpPlanName"):
            item["plano"] = s["tpPlanName"]
        passos = _passos_do_workout(g, item["workoutId"], cache_passos)
        if passos:
            item["passos"] = passos
        agenda.append(item)

    agenda.sort(key=lambda x: x["data"])
    log(f"{len(agenda)} treinos agendados encontrados ({ini} → {fim})")
    return agenda


def _connect_get(api, path):
    """GET simples na API do Garmin Connect, pelo garth."""
    g, _ = _garth(api)
    if g is None:
        return None
    try:
        return _resposta(g.connectapi(path))
    except Exception as e:
        log(f"Tenis: GET {path} falhou: {e}")
        return None


def _perfil_pk(api):
    """Numero do perfil, que a lista de equipamentos exige. Ele aparece
    em lugares diferentes conforme a versao; procuro em todos."""
    g, _ = _garth(api)
    prof = getattr(g, "profile", None) if g is not None else None
    if isinstance(prof, dict) and prof.get("profileId"):
        return prof["profileId"]
    fn = getattr(api, "get_device_last_used", None)
    if callable(fn):
        d = safe_get(api, fn)
        if isinstance(d, dict) and d.get("userProfileNumber"):
            return d["userProfileNumber"]
    sp = _connect_get(api, "/userprofile-service/socialProfile")
    if isinstance(sp, dict):
        return sp.get("profileId") or sp.get("userProfilePK")
    return None


def buscar_tenis(api):
    """Tenis cadastrados em Equipamentos no Garmin Connect, com o km que o
    Garmin contou para cada um. O km anterior (do Strava) fica no app,
    que soma os dois."""
    pk = _perfil_pk(api)
    if not pk:
        log("Tenis: nao achei o numero do perfil — pulando")
        return []
    fn = getattr(api, "get_gear", None)
    gear = safe_get(api, fn, pk) if callable(fn) else None
    if not isinstance(gear, list):
        gear = _connect_get(api, f"/gear-service/gear/filterGear?userProfilePk={pk}")
    if not isinstance(gear, list):
        log("Tenis: lista de equipamentos nao veio")
        return []

    tenis = []
    for it in gear:
        tipo = str(it.get("gearTypeName") or "").lower()
        if tipo and "shoe" not in tipo:
            continue   # bike, relogio etc. nao entram
        uuid = it.get("uuid")
        if not uuid:
            continue
        fs = getattr(api, "get_gear_stats", None)
        st = safe_get(api, fs, uuid) if callable(fs) else None
        if not isinstance(st, dict):
            st = _connect_get(api, f"/userstats-service/gears/{uuid}") or {}
        nome = (it.get("displayName") or it.get("customMakeModel") or
                " ".join(x for x in (it.get("gearMakeName"), it.get("gearModelName")) if x) or "Tenis")
        tenis.append({
            "uuid":      uuid,
            "nome":      nome,
            "km":        round((st.get("totalDistance") or 0) / 1000, 1),
            "corridas":  int(st.get("totalActivities") or 0),
            "maxKm":     round((it.get("maximumMeters") or 0) / 1000) or None,
            "status":    str(it.get("gearStatusName") or "active").lower(),
            "desde":     str(it.get("dateBegin") or "")[:10],
        })
    for t in tenis:
        log(f"Tenis: {t['nome']} · {t['km']} km no Garmin · {t['status']}")
    return tenis


def main():
    log("━━━ Iniciando sync automático ━━━")

    dias_saude = env_int("DIAS_SAUDE", DIAS_SAUDE, 1, 365)
    log(f"Janela de saúde usada no sync: {dias_saude} dia(s)")

    senha_env = os.environ.get("GARMIN_PASSWORD", "")

    # Tenta sessão salva primeiro; se falhar usa senha do ambiente (GitHub Actions)
    api = None
    if os.path.exists(SESSION_DIR):
        try:
            api = Garmin(GARMIN_EMAIL, "")
            api.login(SESSION_DIR)
            log("Login OK (sessão reutilizada)")
        except Exception:
            api = None

    if api is None:
        if not senha_env:
            log("ERRO: sem sessão e sem GARMIN_PASSWORD. Configure o secret no GitHub.")
            sys.exit(1)
        try:
            api = Garmin(GARMIN_EMAIL, senha_env)
            api.login()
            log("Login OK (GARMIN_PASSWORD)")
        except Exception as e:
            log(f"ERRO no login: {e}")
            sys.exit(1)

    hoje = datetime.today()
    ini  = hoje - timedelta(days=DIAS_ATIVIDADES)

    try:
        raw = api.get_activities_by_date(ini.strftime("%Y-%m-%d"), hoje.strftime("%Y-%m-%d"))
        log(f"{len(raw)} atividades encontradas")
    except Exception as e:
        log(f"ERRO ao buscar atividades: {e}")
        sys.exit(1)

    treinos   = [t for a in raw if (t := garmin_to_treino(a))]
    treinos   = aplicar_ajustes(treinos)

    # O resumo da atividade nem sempre traz o Step Speed Loss; os splits
    # tipados sempre trazem. Busco so nas corridas dos ultimos 90 dias
    # que estao sem o dado — o resto nao vale a chamada extra.
    limite_ssl = (hoje - timedelta(days=90)).strftime("%Y-%m-%d")
    faltando = [t for t in treinos
                if t["esporte"] == "corrida" and not t["ssl"] and t["data"] >= limite_ssl]
    if faltando:
        log(f"Buscando Step Speed Loss em {len(faltando)} corridas...")
        achou = 0
        for t in faltando:
            sp = safe_get(api, api.get_activity_typed_splits, t["garminId"], delay=0.4)
            if not sp:
                continue
            trechos = [x for x in (sp.get("splits") or [])
                       if x.get("stepSpeedLoss") and x.get("distance", 0) > 200]
            if not trechos:
                continue
            # media ponderada pela distancia de cada trecho
            dist = sum(x["distance"] for x in trechos)
            t["ssl"]    = round(sum(x["stepSpeedLoss"] * x["distance"] for x in trechos) / dist * 100, 1)
            t["sslPct"] = round(sum(x["stepSpeedLossPercent"] * x["distance"] for x in trechos) / dist, 2)
            achou += 1
        log(f"Step Speed Loss encontrado em {achou} de {len(faltando)}")
    try:
        anexar_parciais(api, treinos, hoje)
    except Exception as e:
        # o detalhe e extra: se falhar, o resto do sync segue igual
        log(f"AVISO: detalhe dos longoes falhou: {e}")
    try:
        anexar_series_forca(api, treinos)
    except Exception as e:
        log(f"AVISO: series da academia falharam: {e}")

    ignorados = len(raw) - len(treinos)
    log(f"{len(treinos)} treinos para sincronizar | {ignorados} ignorados")

    agendados = buscar_agendados(api)

    try:
        tenis = buscar_tenis(api)
    except Exception as e:
        # extra: se falhar, o resto do sync segue igual
        log(f"AVISO: tenis falhou: {e}")
        tenis = []

    # Diagnóstico: tipos encontrados
    tipos_raw = {}
    for a in raw:
        tg = (a.get("activityType") or {}).get("typeKey", "?").lower()
        tipos_raw[tg] = tipos_raw.get(tg, 0) + 1
    log("Tipos Garmin: " + ", ".join(f"{k}({v})" for k, v in sorted(tipos_raw.items())))

    if not treinos:
        log("Nenhum treino — abortando.")
        return

    trintaDias = (hoje - timedelta(days=30)).strftime("%Y-%m-%d")
    seteDias   = (hoje - timedelta(days=7)).strftime("%Y-%m-%d")
    treinos_30 = [t for t in treinos if t["data"] >= trintaDias]
    treinos_7  = [t for t in treinos if t["data"] >= seteDias]
    total_km   = round(sum(t["distancia"] for t in treinos), 1)
    km_30      = round(sum(t["distancia"] for t in treinos_30), 1)
    km_7       = round(sum(t["distancia"] for t in treinos_7), 1)

    semanal = {}
    for t in treinos:
        s = semana_iso(t["data"])
        if s not in semanal:
            semanal[s] = {"km": 0, "treinos": 0}
        semanal[s]["km"]      = round(semanal[s]["km"] + t["distancia"], 2)
        semanal[s]["treinos"] += 1

    log(f"Buscando dados de saúde ({dias_saude} dias)...")
    bodyBattery = {}
    stress      = {}
    stressDia   = {}
    sono        = {}
    hrv         = {}

    for i in range(dias_saude):
        d = (hoje - timedelta(days=i)).strftime("%Y-%m-%d")

        # Body Battery + Stress — uma chamada só
        st = safe_get(api, api.get_stats, d, delay=0.5)
        if st:
            high = st.get("bodyBatteryHighestValue") or st.get("maxBodyBattery") or 0
            low  = st.get("bodyBatteryLowestValue")  or st.get("minBodyBattery") or 0
            if high:
                bodyBattery[d] = {"max": int(high), "min": int(low)}
            avg_s = st.get("averageStressLevel") or -1
            max_s = st.get("maxStressLevel") or 0
            if avg_s is not None and avg_s >= 0:
                stress[d] = {"avg": int(avg_s), "max": int(max_s)}
                # tempo em cada nivel, em minutos — os quatro numeros do
                # topo da tela de Stress do Garmin Connect
                for campo, chave in (("rest", "restStressDuration"),
                                     ("low", "lowStressDuration"),
                                     ("med", "mediumStressDuration"),
                                     ("high", "highStressDuration"),
                                     ("act", "activityStressDuration")):
                    seg = st.get(chave)
                    if isinstance(seg, (int, float)) and seg >= 0:
                        stress[d][campo] = int(round(seg / 60))

        # Stress ao longo do dia (so os ultimos DIAS_STRESS_DIA dias)
        if i < DIAS_STRESS_DIA:
            sd = safe_get(api, api.get_stress_data, d, delay=0.5)
            linha = linha_stress(sd, d)
            if linha:
                stressDia[d] = linha

        # Sono
        sl = safe_get(api, api.get_sleep_data, d, delay=0.5)
        if sl and sl.get("dailySleepDTO"):
            dto     = sl["dailySleepDTO"]
            scores  = (dto.get("sleepScores") or {})
            overall = (scores.get("overall") or {})
            sono[d] = {
                "duracao":  round((dto.get("sleepTimeSeconds",  0) or 0) / 3600, 1),
                "profundo": round((dto.get("deepSleepSeconds",  0) or 0) / 3600, 1),
                "leve":     round((dto.get("lightSleepSeconds", 0) or 0) / 3600, 1),
                "rem":      round((dto.get("remSleepSeconds",   0) or 0) / 3600, 1),
                "score":    overall.get("value", 0) if isinstance(overall, dict) else 0,
                # tempo acordado durante a noite — o Garmin Connect mostra
                # como quarta fase e faltava aqui
                "acordado": round((dto.get("awakeSleepSeconds", 0) or 0) / 3600, 2),
                # soneca do dia. O que pesa na recuperacao e o sono das 24
                # horas, nao so o da noite; sem este campo um cochilo de
                # duas horas simplesmente sumia do app.
                "soneca": round((dto.get("napTimeSeconds", 0) or 0) / 3600, 2),
            }

        # HRV
        hv = safe_get(api, api.get_hrv_data, d, delay=0.5)
        if hv and hv.get("hrvSummary"):
            hs = hv["hrvSummary"]
            hrv[d] = {
                "semanal": hs.get("weeklyAvg", 0),
                "ontem":   hs.get("lastNight", 0),
                "status":  hs.get("status", ""),
            }

    log("Enviando para Firebase...")
    try:
        token = firebase_token()
        payload = {
            "atividades":  treinos,
            "meta": {
                "ultimaSync":    hoje.strftime("%Y-%m-%dT%H:%M:%S"),
                "totalTreinos":  len(treinos),
                "totalKm":       total_km,
                "km30dias":      km_30,
                "km7dias":       km_7,
                "treinos30dias": len(treinos_30),
                "treinos7dias":  len(treinos_7),
            },
            "semanal":     semanal,
            "bodyBattery": bodyBattery,
            "sono":        sono,
            "stress":      stress,
            "stressDia":   stressDia,
            "hrv":         hrv,
            "agendados":   agendados,
            "tenis":       tenis,
        }
        ok = firebase_put(FIREBASE_PATH, payload, token)
        if ok:
            log(f"Firebase atualizado! {len(treinos)} treinos · {total_km} km · {km_7} km esta semana")
        else:
            log("ERRO ao salvar no Firebase")

        # resumo publico do runwithgratitude.ca — so numeros agregados
        pub = resumo_publico(treinos)
        if pub:
            if firebase_put("blog/evolucao", pub, token):
                log(f"Evolucao publica: corrida {pub['corrida']['km']} km · "
                    f"bike {pub['bike']['km']} km · natacao {pub['natacao']['km']} km")
            else:
                log("ERRO ao salvar a evolucao publica")

        # historico do plano: o Garmin so devolve 7 dias para tras, entao cada
        # rodada guarda os agendados em treinos_coach_v2/luiz/agendaHist
        # (PATCH: acrescenta e atualiza, nunca apaga). E o que alimenta o
        # "Planejado x realizado" dos relatorios do app.
        try:
            hist = {}
            for a in agendados or []:
                if not a.get("data"):
                    continue
                chave = (a["data"] + "_" + str(a.get("workoutId") or a.get("nome") or "")).strip()
                for ch in ".#$[]/ ":
                    chave = chave.replace(ch, "-")
                hist[chave[:120]] = {k: a[k] for k in ("data", "nome", "esporte", "feito", "workoutId",
                                                      "distanciaM", "duracaoSeg", "descanso", "prova")
                                     if k in a}
            if hist:
                url = f"{FIREBASE_DB}/treinos_coach_v2/luiz/agendaHist.json?auth={token}"
                req = urlreq.Request(url, data=json.dumps(hist, ensure_ascii=False).encode(), method="PATCH",
                                     headers={"Content-Type": "application/json"})
                urlreq.urlopen(req, timeout=20)
                log(f"Historico do plano: {len(hist)} treinos agendados guardados")
        except Exception as e:
            log(f"Historico do plano falhou: {e}")

        # prova da contagem do runwithgratitude.ca — o app de treinos grava
        # treinos_coach_v2/luiz/provaPublica quando o objetivo muda; aqui so
        # repasso para blog/prova, caso a gravacao direta do app tenha falhado
        try:
            pp = firebase_get("treinos_coach_v2/luiz/provaPublica", token)
            if isinstance(pp, dict):
                atual = firebase_get("blog/prova", token)
                novo = None if pp.get("nenhuma") else pp
                if (atual or None) != novo:
                    if novo is None:
                        req = urlreq.Request(f"{FIREBASE_DB}/blog/prova.json?auth={token}", method="DELETE")
                        urlreq.urlopen(req, timeout=20)
                        log("Prova publica: nenhuma (contagem do site em branco)")
                    elif firebase_put("blog/prova", novo, token):
                        log(f"Prova publica: {novo.get('nome')} em {novo.get('data')}")
        except Exception as e:
            log(f"Prova publica falhou: {e}")

        # A semana que o app montou: publica o arquivo e sobe no Garmin.
        # Le o pacote uma vez so e passa para os dois.
        try:
            pacote = firebase_get("treinos_coach_v2/luiz/garminSemana", token)
            publicar_semana(token, pacote)
            if pacote:
                subir_semana_garmin(api, token, pacote)
        except Exception as e:
            log(f"ERRO na semana do Garmin: {e}")
    except Exception as e:
        log(f"ERRO Firebase: {e}")

    log("━━━ Sync concluído ━━━")


if __name__ == "__main__":
    main()
