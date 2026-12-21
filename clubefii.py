"""Clube FII: primeiro passo do fluxo. Do código IF (CETIP) do CRI para o ISIN.

A página pública https://www.clubefii.com.br/cri/<IF> mostra o ISIN de graça (o resto é para assinantes) e
redireciona para /cri/<IF>/isin-<ISIN>. O ISIN também vem na descrição da página:
  "CRI 26G3806750, emissão 177, série 1, ISIN: BRVERTCRIEC4 - Informações do Certificado de Recebíveis ..."
"""
from __future__ import annotations

import html as _html
import re
import time

import requests

BASE = "https://www.clubefii.com.br/cri/"
RX_ISIN = re.compile(r"\bBR[A-Z0-9]{9}\d\b")
RX_IF = re.compile(r"^[0-9]{2}[A-Z][0-9]{7}$")


class ClubeErro(RuntimeError):
    pass


def codigo_if(v) -> str:
    """Normaliza o código IF (CETIP): 10 caracteres, ex. 26G3806750."""
    return re.sub(r"[^0-9A-Z]", "", str(v or "").upper())


def if_valido(v) -> bool:
    return bool(RX_IF.match(codigo_if(v)))


def ler_pagina(html: str, url_final: str = "") -> dict:
    """ISIN, emissão e série a partir da página do CRI no Clube FII."""
    isin = ""
    m = re.search(r"isin-(BR[A-Z0-9]{10})", url_final or "", re.I)
    if m:
        isin = m.group(1).upper()
    if not isin:
        m = re.search(r"ISIN:\s*(BR[A-Z0-9]{10})", html or "")
        if m:
            isin = m.group(1)
    if not isin:   # bloco "ISIN" das características
        m = re.search(r">\s*ISIN\s*<.*?(BR[A-Z0-9]{10})", html or "", re.S)
        if m:
            isin = m.group(1)
    titulo = re.search(r"<title>\s*(.*?)\s*</title>", html or "", re.S | re.I)
    titulo = re.sub(r"\s+", " ", _html.unescape(titulo.group(1))).strip() if titulo else ""
    desc = re.search(r'<meta[^>]+name="description"[^>]+content="([^"]*)"', html or "", re.I)
    desc = _html.unescape(desc.group(1)) if desc else ""
    emissao = re.search(r"Emiss[aã]o\s+(\d+)", titulo, re.I) or re.search(r"emiss[aã]o\s+(\d+)", desc, re.I)
    serie = re.search(r"S[eé]rie\s+([\w-]+)", titulo, re.I) or re.search(r"s[eé]rie\s+([\w-]+)", desc, re.I)
    return {"isin": isin if RX_ISIN.fullmatch(isin or "") else "", "titulo": titulo,
            "emissao": emissao.group(1) if emissao else "", "serie": serie.group(1) if serie else ""}


class Clube:
    def __init__(self, sessao: requests.Session | None = None, tentativas: int = 2, espera: float = 2.0,
                 timeout=(10, 25)):
        self.s = sessao or requests.Session()
        self.s.headers.update({
            "User-Agent": ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/131.0 Safari/537.36"),
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "pt-BR,pt;q=0.9",
        })
        self.tentativas, self.espera, self.timeout = tentativas, espera, timeout
        self.chamadas = 0

    def isin(self, cod: str) -> dict:
        """{"if", "isin", "emissao", "serie", "titulo", "url"}. Levanta ClubeErro se não achar."""
        cod = codigo_if(cod)
        if not if_valido(cod):
            raise ClubeErro(f"{cod or '(vazio)'}: código IF inválido (esperado ex.: 26G3806750)")
        ultimo = ""
        for n in range(self.tentativas):
            try:
                self.chamadas += 1
                r = self.s.get(BASE + cod, timeout=self.timeout, allow_redirects=True)
                if r.status_code == 200:
                    d = ler_pagina(r.text, r.url)
                    if d["isin"]:
                        return {"if": cod, **d, "url": r.url}
                    ultimo = "página sem ISIN (código inexistente no Clube FII?)"
                    break
                ultimo = f"HTTP {r.status_code}"
                if r.status_code == 404:
                    break
            except requests.RequestException as e:
                ultimo = f"{type(e).__name__}: {e}"
            if n + 1 < self.tentativas:
                time.sleep(self.espera * (n + 1))
        raise ClubeErro(f"{cod}: {ultimo}")
