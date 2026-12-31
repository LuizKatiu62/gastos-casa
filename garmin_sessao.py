"""Login no Garmin para os robos do GitHub, sem senha e sem codigo (MFA).

O Garmin passou a pedir codigo de verificacao em 31/12/2026 e o robo nao tem
como digitar. Agora ele entra com um token, gerado uma vez no Mac por
gerar-token-garmin.py e guardado no secret GARMIN_TOKENS.

O Garmin pode trocar o token a cada renovacao, e o robo nao consegue alterar
um secret. Por isso o token renovado fica no Firebase, CRIPTOGRAFADO com uma
chave derivada do proprio secret. Trocar o secret descarta o que estava la.

Sem GARMIN_TOKENS, entra com GARMIN_PASSWORD, como antes.
"""
import base64, hashlib, json, os, time
import urllib.request as urlreq

FIREBASE_DB  = "https://gastos-casa-7f431-default-rtdb.firebaseio.com"
FIREBASE_KEY = "AIzaSyB0hO4m0XPRqmrYegHtkV4KawJA2py1glU"
NO_SESSAO    = "treinos_coach_v2/luiz/garmin_sessao"


class ErroSessao(Exception):
    pass


def _http(url, metodo="GET", dados=None):
    corpo = None if dados is None else json.dumps(dados).encode()
    req = urlreq.Request(url, data=corpo, method=metodo,
                         headers={"Content-Type": "application/json"})
    with urlreq.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode() or "null")


class Cofre:
    """Token renovado, criptografado, no Firebase."""

    def __init__(self, segredo, log):
        from cryptography.fernet import Fernet
        chave = hashlib.sha256(b"garmin-sessao:" + segredo.encode()).digest()
        self._f = Fernet(base64.urlsafe_b64encode(chave))
        self._log = log

    def _url(self):
        email = os.environ.get("FIREBASE_EMAIL", "").strip()
        senha = os.environ.get("FIREBASE_PASSWORD", "")
        if not email or not senha:
            raise ErroSessao("faltam FIREBASE_EMAIL / FIREBASE_PASSWORD")
        r = _http("https://identitytoolkit.googleapis.com/v1/accounts:"
                  f"signInWithPassword?key={FIREBASE_KEY}", "POST",
                  {"email": email, "password": senha, "returnSecureToken": True})
        return f"{FIREBASE_DB}/{NO_SESSAO}.json?auth={r['idToken']}"

    def ler(self):
        """Token guardado, ou None se nao ha ou se e de um secret antigo."""
        from cryptography.fernet import InvalidToken
        for i in range(3):
            try:
                no = _http(self._url())
                break
            except Exception as e:
                if i == 2:
                    # Seguir com o secret poderia usar um token ja trocado.
                    raise ErroSessao("nao consegui ler a sessao no Firebase "
                                     f"({type(e).__name__})") from None
                time.sleep(2)
        if not isinstance(no, dict) or not no.get("dados"):
            return None
        try:
            return self._f.decrypt(no["dados"].encode()).decode()
        except InvalidToken:
            return None

    def gravar(self, texto):
        dados = self._f.encrypt(texto.encode()).decode()
        for i in range(3):
            try:
                _http(self._url(), "PUT", {"dados": dados, "em": int(time.time())})
                self._log("Garmin: token renovado e guardado")
                return
            except Exception as e:
                erro = type(e).__name__
                time.sleep(2)
        self._log(f"::error::Garmin: token renovado, mas nao foi guardado ({erro}). "
                  "Se o proximo login falhar, gere um novo no Mac.")


def _entrar(Garmin, email, token, cofre):
    api = Garmin(email, "")
    renovar = api.client._refresh_di_token

    def renovar_e_guardar():
        renovar()
        cofre.gravar(api.client.dumps())

    # guarda na hora: a renovacao tambem pode acontecer no meio do sync
    api.client._refresh_di_token = renovar_e_guardar
    # a biblioteca 0.3.2 so trata como token um texto com mais de 512 letras
    api.login(token.ljust(600))
    return api


def abrir(email, log):
    """Devolve um Garmin ja logado, ou levanta ErroSessao com o motivo."""
    from garminconnect import Garmin
    segredo = os.environ.get("GARMIN_TOKENS", "").strip()

    if not segredo:
        senha = os.environ.get("GARMIN_PASSWORD", "")
        if not senha:
            raise ErroSessao("faltam os secrets GARMIN_TOKENS e GARMIN_PASSWORD")
        try:
            api = Garmin(email, senha)
            api.login()
        except Exception as e:
            dica = (" · O Garmin pediu codigo: rode gerar-token-garmin.py no Mac "
                    "e crie o secret GARMIN_TOKENS") if "MFA" in str(e) else ""
            raise ErroSessao(f"{e}{dica}") from None
        log("Login OK (GARMIN_PASSWORD)")
        return api

    try:
        if not json.loads(segredo).get("di_refresh_token"):
            raise ValueError
    except (ValueError, AttributeError):
        raise ErroSessao("o secret GARMIN_TOKENS esta incompleto; copie de novo") from None

    cofre = Cofre(segredo, log)
    token = cofre.ler() or segredo
    try:
        api = _entrar(Garmin, email, token, cofre)
    except Exception as e:
        # outro robo pode ter renovado o token neste meio-tempo
        time.sleep(5)
        novo = cofre.ler()
        if not novo or novo == token:
            # Nao tenta a senha: so geraria mais codigos e mais 429.
            raise ErroSessao(f"o Garmin nao aceitou o token ({type(e).__name__}: {e}). "
                             "Se repetir, rode gerar-token-garmin.py no Mac e "
                             "atualize o secret GARMIN_TOKENS") from None
        try:
            api = _entrar(Garmin, email, novo, cofre)
        except Exception as e2:
            raise ErroSessao(f"o Garmin nao aceitou o token ({type(e2).__name__})") from None
    log("Login OK (token)")
    return api
