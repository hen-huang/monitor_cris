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
RX_ISIN_URL = re.compile(r"/isin-([A-Z0-9]{12})", re.I)
RX_IF = re.compile(r"^[0-9]{2}[A-Z][0-9]{7}$")          # formato usual do código IF de CRI (ex.: 26G3806750)
PAUSA = 1.5                                               # segundos entre páginas, para não sobrecarregar o site


class ClubeErro(RuntimeError):
    pass


def codigo_if(v) -> str:
    """Normaliza o código IF (CETIP): 10 caracteres, ex. 26G3806750."""
    return re.sub(r"[^0-9A-Z]", "", str(v or "").upper())


def if_valido(v) -> bool:
    """Código que vale a pena procurar: letras e números, de 8 a 14 caracteres. Além do formato usual
    (26G3806750) o Clube FII também tem códigos de CRA (ex.: CRA025000MJ)."""
    return bool(re.fullmatch(r"[0-9A-Z]{8,14}", codigo_if(v)))


def if_padrao(v) -> bool:
    """O código segue o formato usual de CRI (2 dígitos, 1 letra, 7 dígitos)?"""
    return bool(RX_IF.match(codigo_if(v)))


def isin_valido(isin: str) -> bool:
    """ISIN com 12 caracteres e dígito verificador certo (ISO 6166, algoritmo de Luhn)."""
    isin = str(isin or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", isin):
        return False
    s = "".join(str(int(c, 36)) for c in isin)
    total = 0
    for i, d in enumerate(reversed(s)):
        d = int(d)
        if i % 2 == 1:
            d *= 2
            d = d // 10 + d % 10
        total += d
    return total % 10 == 0


def ler_pagina(html: str, url_final: str = "") -> dict:
    """ISIN, emissão e série a partir da página do CRI no Clube FII."""
    candidatos = []
    m = RX_ISIN_URL.search(url_final or "")
    if m:
        candidatos.append(m.group(1).upper())
    m = re.search(r"ISIN:\s*(BR[A-Z0-9]{10})", html or "")
    if m:
        candidatos.append(m.group(1))
    m = re.search(r">\s*ISIN\s*<.*?(BR[A-Z0-9]{10})", html or "", re.S)     # bloco "ISIN" das características
    if m:
        candidatos.append(m.group(1))
    isin = next((c for c in candidatos if isin_valido(c)), "")
    invalido = "" if isin else next(iter(candidatos), "")
    titulo = re.search(r"<title>\s*(.*?)\s*</title>", html or "", re.S | re.I)
    titulo = re.sub(r"\s+", " ", _html.unescape(titulo.group(1))).strip() if titulo else ""
    desc = re.search(r'<meta[^>]+name="description"[^>]+content="([^"]*)"', html or "", re.I)
    desc = _html.unescape(desc.group(1)) if desc else ""
    emissao = re.search(r"Emiss[aã]o\s+(\d+)", titulo, re.I) or re.search(r"emiss[aã]o\s+(\d+)", desc, re.I)
    serie = re.search(r"S[eé]rie\s+([\w-]+)", titulo, re.I) or re.search(r"s[eé]rie\s+([\w-]+)", desc, re.I)
    return {"isin": isin, "isin_invalido": invalido, "titulo": titulo,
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
        self.pausa = PAUSA if espera else 0.0
        self.chamadas = 0
        self._ultima = 0.0

    def _get(self, url):
        falta = self.pausa - (time.monotonic() - self._ultima)
        if falta > 0:
            time.sleep(falta)
        try:
            return self.s.get(url, timeout=self.timeout, allow_redirects=True)
        finally:
            self._ultima = time.monotonic()

    def isin(self, cod: str) -> dict:
        """{"if", "isin", "emissao", "serie", "titulo", "url"}. Levanta ClubeErro se não achar."""
        cod = codigo_if(cod)
        if not if_valido(cod):
            raise ClubeErro(f"{cod or '(vazio)'}: código inválido (esperado ex.: 26G3806750)")
        ultimo = ""
        for n in range(self.tentativas):
            try:
                self.chamadas += 1
                r = self._get(BASE + cod)
                if r.status_code == 200:
                    d = ler_pagina(r.text, r.url)
                    if d["isin"]:
                        return {"if": cod, **d, "url": r.url}
                    ultimo = (f"dígito verificador inválido no ISIN {d['isin_invalido']}" if d["isin_invalido"]
                              else "ISIN não informado")
                    break
                ultimo = f"HTTP {r.status_code}"
                if r.status_code == 404:
                    ultimo = "página não encontrada (HTTP 404)" + ("" if if_padrao(cod) else
                                                                  " · código fora do formato usual de 10 caracteres")
                    break
            except requests.RequestException as e:
                ultimo = f"{type(e).__name__}: {e}"
            if n + 1 < self.tentativas:
                time.sleep(self.espera * (n + 1))
        raise ClubeErro(f"{cod}: {ultimo}")
