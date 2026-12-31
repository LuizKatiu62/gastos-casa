#!/usr/bin/env python3
"""Rode no Mac, uma vez, para gerar o secret GARMIN_TOKENS.

Pede a senha e o codigo do Garmin e copia o token para a area de
transferencia. Nao mostra o token na tela nem grava em arquivo: ele vale
como uma senha.
"""
import subprocess, sys
from getpass import getpass

try:
    from garminconnect import Garmin
except ImportError:
    sys.exit("Falta a biblioteca: pip install garminconnect==0.3.2")

EMAIL = "lcdsilva@hotmail.com"

print(f"Conta Garmin: {EMAIL}")
senha = getpass("Senha do Garmin (nao aparece ao digitar): ")
api = Garmin(EMAIL, senha,
             prompt_mfa=lambda: input("Codigo que o Garmin enviou: ").strip())
try:
    api.login()
except Exception as e:
    sys.exit(f"Login falhou: {e}")

if not api.client.di_refresh_token:
    sys.exit("O Garmin entrou, mas nao entregou o token de renovacao. "
             "Espere uma hora e tente de novo.")
subprocess.run(["pbcopy"], input=api.client.dumps().encode(), check=True)
print("\nPronto! O token foi copiado. Cole no secret GARMIN_TOKENS do GitHub.")
