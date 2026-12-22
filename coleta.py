"""Coleta do monitor de CRIs. Fluxo de cada CRI da carteira:

    código IF (CETIP)  →  Clube FII (ISIN)  →  Fundos.NET, modo certificados (id do CRI)  →  documentos

1. Clube FII: clubefii.com.br/cri/<IF> dá o ISIN e o número da emissão (fica guardado em data/cris.csv).
2. Fundos.NET: listarFundos?paraCerts=true procura o certificado. O nome traz só o ISIN da 1ª série da emissão
   ("VERTCIASEC CRI Emissão:177 Série(s):1 (+3) ... BRVERTCRIEC4"); para as outras séries a busca é pela emissão e
   a confirmação é o informe mensal, que lista todas as séries com IF e ISIN.
3. Documentos do certificado (avisos aos investidores, fatos relevantes, assembleias, termo, informes...).
4. Informe mensal de CRI (XML): saldo, PU, juros e amortização do mês, subordinação, créditos vencidos, rating.
5. Avisos, fatos e comunicados em PDF: assunto (vencimento antecipado, inadimplência, assembleia...).
6. Editais de assembleia: ordem do dia.
Histórico guardado: 6 meses (JANELA dias). Tudo grava em data/ (CSV + status.json).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

import clubefii as C
import cri as R
import fnet
import leitores as L

RAIZ = Path(__file__).resolve().parent
DATA = Path(os.environ.get("MONITOR_DATA_DIR", RAIZ / "data"))
FUSO = ZoneInfo("America/Sao_Paulo")
JANELA = 185                 # dias de histórico (6 meses)
SOBREPOSICAO = 10            # dias revistos a cada rodada (documentos reapresentados)
MAX_AVISOS = 40              # PDFs de avisos/fatos lidos por rodada
MAX_EDITAIS = 20
INFORMES_POR_CRI = 6         # informes mensais lidos por CRI (os 6 meses)
CAT_ASSEMBLEIA = ("Assembleia", "Assembleia especial de investidores")
CAT_AVISOS = ("Aviso aos Investidores", "Fato Relevante", "Comunicado ao Mercado", "Aviso aos Cotistas")

log = logging.getLogger("coleta_cri")

COLS_CRIS = ["codigo_if", "isin", "emissao", "serie_clube", "titulo_clube", "id_fnet", "nome_fnet", "isin_fnet",
             "situacao", "resolvido_em",
             # consulta dobrada: ISIN da planilha e do Clube FII; certificado pelo ISIN e pelo CETIP; informe mensal
             "isin_planilha", "isin_clube", "status_clube", "id_por_isin", "via_isin", "id_por_if", "isin_informe",
             "conferencia", "conferencia_status"]
COLS_DOCS = ["id", "id_fnet", "nome_fnet", "categoria", "tipo", "especie", "data_referencia", "data_entrega",
             "status", "versao", "alta_prioridade"]
COLS_AVISOS = ["doc_id", "id_fnet", "data_entrega", "categoria", "assunto", "trecho", "versao_leitura"]
COLS_EDITAIS = ["doc_id", "id_fnet", "ordem_do_dia"]
COLS_PROC = ["doc_id", "etapa", "quando", "tentativas", "ok", "erro"]
COLS_ADT = ["doc_id", "id_fnet", "data_entrega", "data_referencia", "versao", "lido", "paginas", "chars", "ordinal",
            "aprovacao", "motivo", "alteracoes", "assuntos", "relevante", "resumo", "resumo_versao"]
CAT_ADITAMENTO = 19                 # Fundos.NET: "Aditamento de Termo de Securitização"
NOME_ADITAMENTO = "Aditamento de Termo de Securitização"
MAX_ADITAMENTOS = 40                # PDFs de aditamento lidos por rodada (o histórico inteiro entra aos poucos)


def agora() -> datetime:
    return datetime.now(FUSO).replace(tzinfo=None)


@dataclass
class Base:
    pasta: Path
    cris: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=COLS_CRIS))
    documentos: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=COLS_DOCS))
    informes: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=R.COLS_INFORME))
    avisos: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=COLS_AVISOS))
    editais: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=COLS_EDITAIS))
    processados: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=COLS_PROC))
    aditamentos: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=COLS_ADT))
    status: dict = field(default_factory=dict)

    ARQUIVOS = {"cris": COLS_CRIS, "documentos": COLS_DOCS, "informes": R.COLS_INFORME, "avisos": COLS_AVISOS,
                "editais": COLS_EDITAIS, "processados": COLS_PROC, "aditamentos": COLS_ADT}

    @property
    def pasta_aditamentos(self) -> Path:
        return self.pasta / "aditamentos"

    @classmethod
    def carregar(cls, pasta: Path | str = DATA) -> "Base":
        b = cls(pasta=Path(pasta))
        for nome, cols in cls.ARQUIVOS.items():
            arq = b.pasta / f"{nome}.csv"
            if arq.exists():
                df = pd.read_csv(arq, dtype=str, keep_default_na=False)
                for c in cols:
                    if c not in df.columns:
                        df[c] = ""
                setattr(b, nome, df[cols])
        st = b.pasta / "status.json"
        if st.exists():
            try:
                b.status = json.loads(st.read_text(encoding="utf-8"))
            except ValueError:
                b.status = {}
        return b

    def salvar(self):
        self.pasta.mkdir(parents=True, exist_ok=True)
        for nome, cols in self.ARQUIVOS.items():
            df = getattr(self, nome).copy()
            for c in cols:
                if c not in df.columns:
                    df[c] = ""
            tmp = self.pasta / f".{nome}.csv.tmp"
            df[cols].to_csv(tmp, index=False)
            tmp.replace(self.pasta / f"{nome}.csv")
        tmp = self.pasta / ".status.json.tmp"
        tmp.write_text(json.dumps(self.status, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        tmp.replace(self.pasta / "status.json")

    # ------------------------------------------------------------------ controle de leitura
    def pendente(self, doc_id, etapa: str, max_tentativas: int = 3) -> bool:
        p = self.processados
        m = p[(p["doc_id"] == str(doc_id)) & (p["etapa"] == etapa)]
        if m.empty:
            return True
        r = m.iloc[-1]
        return r["ok"] != "1" and int(r["tentativas"] or 0) < max_tentativas

    def marcar(self, doc_id, etapa: str, ok: bool, erro: str = ""):
        p = self.processados
        m = (p["doc_id"] == str(doc_id)) & (p["etapa"] == etapa)
        tent = int(p.loc[m, "tentativas"].iloc[-1] or 0) + 1 if m.any() else 1
        self.processados = pd.concat([p[~m], pd.DataFrame([{
            "doc_id": str(doc_id), "etapa": etapa, "quando": agora().strftime("%Y-%m-%d %H:%M"),
            "tentativas": str(tent), "ok": "1" if ok else "0", "erro": erro[:200]}])], ignore_index=True)


# ------------------------------------------------------------------ carteira
CARTEIRA_XLSX = RAIZ / "config" / "cris.xlsx"


def carteira_padrao() -> Path:
    return CARTEIRA_XLSX if CARTEIRA_XLSX.exists() else RAIZ / "config" / "cris.csv"


def _coluna(c: str) -> str:
    c = L.sem_acento(str(c)).strip().lower()
    if c.startswith(("codigo", "cod", "if", "cetip", "ticker")):
        return "codigo_if"
    if c.startswith("isin"):
        return "isin"
    if c.startswith(("apelido", "nome", "devedor")):
        return "apelido"
    if c.startswith("obs"):
        return "observacao"
    return c


def ler_carteira(arq: Path | str | None = None) -> pd.DataFrame:
    """Planilha (aba 'CRIs' ou a primeira) ou CSV com ';'. Só o código IF é obrigatório."""
    arq = Path(arq) if arq else carteira_padrao()
    if arq.suffix.lower() in (".xlsx", ".xlsm"):
        try:
            xls = pd.ExcelFile(arq)
            aba = "CRIs" if "CRIs" in xls.sheet_names else xls.sheet_names[0]
            df = pd.read_excel(xls, sheet_name=aba, dtype=str).fillna("")
        except Exception as e:
            reserva = arq.with_suffix(".csv")
            aviso = f"planilha {arq.name} não pôde ser lida ({type(e).__name__}); usando {reserva.name}"
            log.warning(aviso)
            df = ler_carteira(reserva)
            df.attrs["aviso"] = aviso
            return df
    else:
        df = pd.read_csv(arq, sep=";", dtype=str, keep_default_na=False)
    df.columns = [_coluna(c) for c in df.columns]
    df = df.loc[:, ~df.columns.duplicated()]
    for c in ("codigo_if", "isin", "apelido", "observacao"):
        if c not in df.columns:
            df[c] = ""
    df = df.astype(str).apply(lambda s: s.str.strip())
    df["codigo_if"] = df["codigo_if"].map(C.codigo_if)
    df["isin"] = df["isin"].str.upper()
    df = df[df["codigo_if"] != ""].drop_duplicates("codigo_if")
    return df[["codigo_if", "isin", "apelido", "observacao"]].reset_index(drop=True)


# ------------------------------------------------------------------ passo 1 e 2: IF -> ISIN -> Fundos.NET
def _isin_do_texto(texto: str) -> str:
    m = re.search(r"(BR[A-Z0-9]{10})\s*$", texto or "")
    return m.group(1) if m else ""


def _series_do_informe(cliente: fnet.Cliente, id_cert: int) -> list[dict]:
    """Séries (IF, ISIN) do informe mensal mais recente de um certificado."""
    docs = cliente.listar_certificado(id_cert, max_paginas=2)
    inf = next((d for d in docs if "Informe Mensal" in (d.get("tipoDocumento") or "")), None)
    if not inf:
        return []
    return R.informe_cri_xml(cliente.xml(inf["id"]), inf["id"])


_RX_SERIES = re.compile(r"S[ée]rie\(s\):\s*(\d+)\s*\(\+(\d+)\)|S[ée]rie:\s*(\d+)")
_RX_EMISSAO = re.compile(r"Emiss[ãa]o:\s*(\d+)\b")


def _cobre_serie(texto: str, serie: str) -> bool | None:
    """O certificado do Fundos.NET inclui a série? "Série(s):503 (+3)" = séries 503 a 506. None = não dá para saber."""
    if not str(serie).isdigit():
        return None
    m = _RX_SERIES.search(texto or "")
    if not m:
        return None
    n = int(serie)
    if m.group(3):
        return int(m.group(3)) == n
    a, k = int(m.group(1)), int(m.group(2))
    return a <= n <= a + k


def _achado(r: dict, situacao: str) -> dict:
    return {"id_fnet": str(r["id"]), "nome_fnet": r["text"], "isin_fnet": _isin_do_texto(r["text"]),
            "situacao": situacao}


_RX_CR = re.compile(r" CR[IA] ")          # CRI e CRA (o fluxo vale para os dois)


def _por_isin(cliente: fnet.Cliente, isin: str) -> dict | None:
    """Certificado cujo nome termina no ISIN (o Fundos.NET mostra o ISIN da 1ª série)."""
    for r in cliente.buscar_certificado(isin):
        if isin in (r.get("text") or ""):
            return r
    return None


def _por_if(cliente: fnet.Cliente, codigo_if: str) -> dict | None:
    """Certificado pelo código CETIP: alguns trazem o código IF no fim do nome, no lugar do ISIN."""
    for r in cliente.buscar_certificado(codigo_if):
        if (r.get("text") or "").rstrip().endswith(codigo_if):
            return r
    return None


def _por_emissao(cliente: fnet.Cliente, isin: str, codigo_if: str, emissao: str, serie: str = ""):
    """Séries que não são a 1ª: securitizadora (nomes usados no Fundos.NET para o mesmo prefixo de ISIN) +
    emissão, e a série dentro da faixa do certificado ("Série(s):503 (+3)" = 503 a 506).
    Devolve (certificado, confirmado_no_informe) ou None."""
    if not emissao or not isin:
        return None
    prefixo = isin[:6]
    nomes: list[str] = []
    for r in cliente.buscar_certificado(prefixo, max_paginas=10):
        t = r.get("text") or ""
        m = _RX_CR.search(t)
        if m and _isin_do_texto(t)[:6] == prefixo:
            nome = t[:m.end()].strip()                       # ex.: "OPEA CRI", "ECO SEC AGRO CRA"
            if nome not in nomes:
                nomes.append(nome)
    termos = [f"{n} Emissão:{emissao} " for n in nomes[:5]] + [f"Emissão:{emissao} "]
    vistos, candidatos = set(), []
    for k, termo in enumerate(termos):
        generico = k == len(termos) - 1
        if generico and candidatos:
            break                                            # a busca genérica é só a reserva
        for r in cliente.buscar_certificado(termo, max_paginas=8 if generico else 15):
            t = r.get("text") or ""
            m = _RX_EMISSAO.search(t)
            if r["id"] in vistos or not _RX_CR.search(t) or not m or m.group(1) != str(emissao):
                continue
            if generico and _isin_do_texto(t)[:6] != prefixo:
                continue
            vistos.add(r["id"])
            cobre = _cobre_serie(t, serie)
            if cobre is False:
                continue
            candidatos.append((0 if cobre else 1, 0 if _isin_do_texto(t)[:6] == prefixo else 1, r))
    candidatos.sort(key=lambda c: (c[0], c[1]))
    for _, _, r in candidatos[:6]:
        try:
            series = _series_do_informe(cliente, int(r["id"]))
        except Exception:  # noqa: BLE001
            series = []
        if any(x["isin"] == isin or x["codigo_if"] == codigo_if for x in series):
            return r, True
    cobrem = [r for c, p_, r in candidatos if c == 0 and p_ == 0]
    if len(cobrem) == 1:
        return cobrem[0], False
    return None


def achar_no_fundosnet(cliente: fnet.Cliente, isin: str, codigo_if: str, emissao: str = "", serie: str = "") -> dict | None:
    """Certificado do Fundos.NET de um CRI (ou CRA): pelo ISIN, pelo código CETIP ou pela emissão e série."""
    if isin:
        r = _por_isin(cliente, isin)
        if r:
            return _achado(r, "achado pelo ISIN")
    if codigo_if:
        r = _por_if(cliente, codigo_if)
        if r:
            return _achado(r, "achado pelo código IF")
    x = _por_emissao(cliente, isin, codigo_if, emissao, serie)
    if x:
        return _achado(x[0], "achado pela emissão e série (" + ("confirmado no informe)" if x[1]
                                                                else "sem informe para confirmar)"))
    return None


REPETIR_FALHA_H = 20      # código que não foi achado só é procurado de novo depois disso (ou com --completo)


def _recente(quando: str, horas: float) -> bool:
    try:
        return agora() - datetime.strptime(quando, "%Y-%m-%d %H:%M") < timedelta(hours=horas)
    except (TypeError, ValueError):
        return False


def certificados(cris: pd.DataFrame) -> pd.DataFrame:
    """Pares (CRI, certificado) acompanhados: o certificado usado e, se o CETIP levar a outro cadastro do mesmo
    CRI no Fundos.NET, esse também (há CRIs cadastrados duas vezes, com os documentos divididos)."""
    if cris.empty:
        return pd.DataFrame(columns=["codigo_if", "isin", "id"])
    a = cris[["codigo_if", "isin", "id_fnet"]].rename(columns={"id_fnet": "id"})
    b = cris[["codigo_if", "isin", "id_por_if"]].rename(columns={"id_por_if": "id"}) if "id_por_if" in cris \
        else a.iloc[0:0]
    t = pd.concat([a, b], ignore_index=True)
    t["id"] = t["id"].fillna("").astype(str)
    return t[~t["id"].isin(["", "-"])].drop_duplicates(["codigo_if", "id"]).reset_index(drop=True)


def _vazio(v) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v)


def resolver(cart: pd.DataFrame, base: Base, cliente: fnet.Cliente | None, clube: C.Clube | None,
             falhas: list, completo: bool = False) -> int:
    """Preenche data/cris.csv com a consulta dobrada de cada CRI:
    - ISIN de duas fontes: a planilha e o Clube FII (as duas são consultadas; o ISIN da planilha tem prioridade);
    - certificado no Fundos.NET pelos dois caminhos: pelo ISIN (ou emissão e série) e pelo código CETIP.
    A confirmação final (CETIP + ISIN no informe mensal da série) é feita em conferir(), depois dos informes.
    O que não foi achado só é procurado de novo depois de REPETIR_FALHA_H horas (ou numa rodada completa)."""
    novos = 0
    cris = base.cris.set_index("codigo_if") if not base.cris.empty else pd.DataFrame(columns=COLS_CRIS[1:])
    linhas = {k: {c: _vazio(v) for c, v in d.items()} for k, d in cris.to_dict("index").items()}
    hora = agora().strftime("%Y-%m-%d %H:%M")
    for _, r in cart.iterrows():
        cod = r["codigo_if"]
        reg = {c: "" for c in COLS_CRIS[1:]}
        reg.update(linhas.get(cod, {}))
        tentou = False
        # --- dados de rodadas antigas (antes da consulta dobrada)
        if reg["titulo_clube"] and not reg["emissao"]:
            d = C.ler_pagina(f"<title>{reg['titulo_clube']}</title>")      # título guardado com entidades HTML
            if d["emissao"]:
                reg.update(titulo_clube=d["titulo"], emissao=d["emissao"], serie_clube=d["serie"])
        if reg["isin"] and not reg["isin_clube"] and not reg["status_clube"] and reg["titulo_clube"] \
                and reg["titulo_clube"] != "ISIN informado na planilha":
            reg.update(isin_clube=reg["isin"], status_clube="ok")
        if not reg["status_clube"] and reg["situacao"].startswith("Clube FII: "):
            reg["status_clube"] = reg["situacao"][len("Clube FII: "):]
        if reg["id_fnet"] and not reg["id_por_isin"] and reg["situacao"].startswith("achado pel") \
                and "código IF" not in reg["situacao"]:
            reg.update(id_por_isin=reg["id_fnet"], via_isin=reg["situacao"].replace("achado ", ""))
        if reg["id_fnet"] and not reg["id_por_if"] and "código IF" in reg["situacao"]:
            reg["id_por_if"] = reg["id_fnet"]
        recente = not completo and _recente(reg["resolvido_em"], REPETIR_FALHA_H)

        # --- 1. ISIN da planilha
        isin_plan = (r.get("isin") or "").strip().upper()
        plan_ok = C.isin_valido(isin_plan)
        if isin_plan != reg["isin_planilha"]:
            reg["isin_planilha"] = isin_plan
            if plan_ok and isin_plan not in (reg["isin"], reg["isin_clube"]):
                reg.update(id_por_isin="", via_isin="")              # ISIN novo: refaz a busca pelo ISIN
        if isin_plan and not plan_ok:
            falhas.append({"etapa": "planilha", "alvo": cod, "erro": f"ISIN {isin_plan} inválido (dígito verificador)"})

        # --- 2. ISIN do Clube FII (consultado mesmo com ISIN na planilha, para conferir)
        falhou_antes = reg["status_clube"] not in ("", "ok")
        if clube is not None and not reg["isin_clube"] and not (falhou_antes and recente):
            tentou = True
            try:
                d = clube.isin(cod)
                reg.update(isin_clube=d["isin"], emissao=d["emissao"], serie_clube=d["serie"], titulo_clube=d["titulo"],
                           status_clube="ok")
                if d["isin"] != reg["isin"] and reg["id_por_isin"] == "-":
                    reg.update(id_por_isin="", via_isin="")           # ISIN novo: a busca que falhou é refeita
            except C.ClubeErro as e:
                reg["status_clube"] = str(e).split(": ", 1)[-1]
                falhas.append({"etapa": "clube_fii", "alvo": cod, "erro": str(e)})

        candidatos = list(dict.fromkeys(x for x in (isin_plan if plan_ok else "", reg["isin_clube"]) if x))
        if candidatos and reg["isin"] not in candidatos:
            reg["isin"] = candidatos[0]
        nomes: dict[str, str] = {}

        # --- 3. Fundos.NET pelos dois caminhos
        if cliente is not None:
            if candidatos and (not reg["id_por_isin"] or (reg["id_por_isin"] == "-" and not recente)):
                tentou = True
                try:
                    achado = None
                    for isin in candidatos:
                        x = _por_isin(cliente, isin)
                        if x:
                            achado, reg["isin"], reg["via_isin"] = x, isin, "pelo ISIN"
                            break
                    if not achado and reg["emissao"]:
                        for isin in candidatos:
                            x = _por_emissao(cliente, isin, cod, reg["emissao"], reg["serie_clube"])
                            if x:
                                achado, reg["isin"] = x[0], isin
                                reg["via_isin"] = "pela emissão e série" + (" (confirmado no informe)" if x[1]
                                                                            else " (sem informe para confirmar)")
                                break
                    reg["id_por_isin"] = str(achado["id"]) if achado else "-"
                    if achado:
                        nomes[str(achado["id"])] = achado["text"]
                    else:
                        reg["via_isin"] = ""
                except fnet.FnetErro as e:
                    falhas.append({"etapa": "fundosnet_busca", "alvo": cod, "erro": str(e)})
            if not reg["id_por_if"] or (reg["id_por_if"] == "-" and not recente):
                tentou = True
                try:
                    x = _por_if(cliente, cod)
                    reg["id_por_if"] = str(x["id"]) if x else "-"
                    if x:
                        nomes[str(x["id"])] = x["text"]
                except fnet.FnetErro as e:
                    falhas.append({"etapa": "fundosnet_busca", "alvo": cod, "erro": str(e)})

        # --- 4. certificado escolhido (o do ISIN; senão o do CETIP)
        a = reg["id_por_isin"] if reg["id_por_isin"] not in ("", "-") else ""
        b = reg["id_por_if"] if reg["id_por_if"] not in ("", "-") else ""
        escolhido = a or b
        if escolhido and escolhido != reg["id_fnet"]:
            novos += 1
        if escolhido:
            if escolhido in nomes:
                reg["nome_fnet"] = nomes[escolhido]
                reg["isin_fnet"] = _isin_do_texto(nomes[escolhido])
            reg["id_fnet"] = escolhido
            if a and b:
                reg["situacao"] = (f"achado {reg['via_isin']} e pelo CETIP" if a == b else
                                   f"ISIN e CETIP levam a certificados diferentes ({a} × {b})")
            elif a:
                reg["situacao"] = f"achado {reg['via_isin']}"
            else:
                reg["situacao"] = "achado pelo CETIP" + ("" if candidatos else " (sem ISIN no Clube FII)")
        else:
            reg.update(id_fnet="", nome_fnet="", isin_fnet="")
            if not candidatos:
                reg["situacao"] = ("ISIN da planilha inválido (dígito verificador)" if isin_plan and not plan_ok
                                   else "Clube FII: " + (reg["status_clube"] or "não consultado"))
            else:
                reg["situacao"] = "não encontrado no Fundos.NET"
                if tentou:
                    falhas.append({"etapa": "fundosnet_busca", "alvo": cod,
                                   "erro": f"ISIN {', '.join(candidatos)} e CETIP {cod} não encontrados no Fundos.NET"})
        if tentou or not reg["resolvido_em"]:
            reg["resolvido_em"] = hora
        linhas[cod] = reg
    base.cris = pd.DataFrame([{"codigo_if": k, **v} for k, v in linhas.items()], columns=COLS_CRIS)
    return novos


def conferir(base: Base) -> int:
    """Conferência final de cada CRI: ISIN da planilha × Clube FII, certificado pelo ISIN × pelo CETIP, e o informe
    mensal da série (que traz o código CETIP e o ISIN juntos). Devolve quantos pedem atenção."""
    if base.cris.empty:
        return 0
    inf = base.informes
    if not inf.empty:
        ult = inf.sort_values("competencia")
        por_if = dict(zip(ult["codigo_if"], ult["isin"]))           # o último informe vence
        por_isin = dict(zip(ult["isin"], ult["codigo_if"]))
    else:
        por_if, por_isin = {}, {}
    cr = base.cris.copy()
    n_alerta = 0
    for i, r in cr.iterrows():
        r = {k: _vazio(v) for k, v in r.items()}
        cod, partes, alerta, dois = r["codigo_if"], [], False, False
        p = r["isin_planilha"] if C.isin_valido(r["isin_planilha"]) else ""
        c = r["isin_clube"]
        if p and c:
            if p == c:
                partes.append("ISIN da planilha = Clube FII")
            else:
                partes.append(f"ISIN da planilha {p} ≠ Clube FII {c}")
                alerta = True
        elif p:
            partes.append("ISIN só da planilha" + (f" (Clube FII: {r['status_clube']})" if r["status_clube"] not in ("", "ok") else ""))
        elif c:
            partes.append("ISIN só do Clube FII")
        else:
            partes.append("sem ISIN" + (f" (Clube FII: {r['status_clube']})" if r["status_clube"] not in ("", "ok") else ""))
        a = r["id_por_isin"] if r["id_por_isin"] not in ("", "-") else ""
        b = r["id_por_if"] if r["id_por_if"] not in ("", "-") else ""
        if a and b:
            if a == b:
                partes.append("ISIN e CETIP levam ao mesmo certificado")
            else:
                partes.append(f"CRI cadastrado em 2 certificados no Fundos.NET ({a} pelo ISIN, {b} pelo CETIP): "
                              "documentos dos dois acompanhados")
                dois = True
        elif a:
            partes.append(f"certificado {r['via_isin'] or 'pelo ISIN'}")
        elif b:
            partes.append("certificado pelo CETIP")
        else:
            partes.append("sem certificado no Fundos.NET")
        isin_inf = por_if.get(cod, "")
        cand = [x for x in (p, c) if x]
        if isin_inf:
            if not cand:
                partes.append(f"informe mensal dá o ISIN {isin_inf}")
            elif isin_inf in cand and p and c and p != c:
                partes.append(f"informe mensal confirma o ISIN {'da planilha' if isin_inf == p else 'do Clube FII'} "
                              f"({isin_inf})")
            elif isin_inf in cand:
                partes.append("informe mensal confirma CETIP + ISIN")
            else:
                partes.append(f"informe mensal: o CETIP {cod} é do ISIN {isin_inf}")
                alerta = True
        elif r["id_fnet"]:
            dono = next((por_isin[x] for x in cand if x in por_isin), "")
            if dono and dono != cod:
                partes.append(f"informe mensal: o ISIN é do CETIP {dono}")
                alerta = True
            else:
                partes.append("série ainda sem informe mensal lido")
        if dois and not (isin_inf and (not cand or isin_inf in cand)):
            alerta = True                                    # dois cadastros sem o informe confirmar o par
        status = "atenção" if alerta else ("ok" if isin_inf and (not cand or isin_inf in cand) else "incompleta")
        n_alerta += alerta
        cr.at[i, "isin_informe"] = isin_inf
        cr.at[i, "conferencia"] = " · ".join(partes)
        cr.at[i, "conferencia_status"] = status
    base.cris = cr
    return n_alerta


# ------------------------------------------------------------------ passo 3: documentos
def _doc(d: dict, id_fnet: str) -> dict:
    return {"id": str(d.get("id")), "id_fnet": str(id_fnet), "nome_fnet": d.get("descricaoFundo") or "",
            "categoria": (d.get("categoriaDocumento") or "").strip(), "tipo": (d.get("tipoDocumento") or "").strip(),
            "especie": (d.get("especieDocumento") or "").strip(), "data_referencia": d.get("dataReferencia") or "",
            "data_entrega": (fnet.entrega(d) or agora()).strftime("%Y-%m-%d %H:%M"),
            "status": (d.get("descricaoStatus") or "").strip(), "versao": str(d.get("versao") or ""),
            "alta_prioridade": "1" if d.get("altaPrioridade") else ""}


def atualizar_documentos(base: Base, cliente: fnet.Cliente, ids: list[str], falhas: list, completo=False) -> int:
    d = base.documentos
    corte = agora() - timedelta(days=JANELA)
    novos, vistos = [], set(d["id"])
    for id_fnet in ids:
        datas = d.loc[d["id_fnet"].astype(str) == str(id_fnet), "data_entrega"].dropna().astype(str) if not d.empty \
            else pd.Series(dtype=str)
        ult = max((x for x in datas if x.strip()), default="")
        desde = corte if (completo or not ult) else max(corte, datetime.strptime(ult, "%Y-%m-%d %H:%M")
                                                        - timedelta(days=SOBREPOSICAO))
        try:
            lista = cliente.listar_certificado(int(id_fnet), desde_entrega=desde)
        except fnet.FnetErro as e:
            falhas.append({"etapa": "documentos", "alvo": id_fnet, "erro": str(e)})
            continue
        for x in lista:
            e = fnet.entrega(x)
            if e is None or e < desde or str(x.get("id")) in vistos:
                continue
            vistos.add(str(x.get("id")))
            novos.append(_doc(x, id_fnet))
        log.info("documentos %s: %d na janela desde %s", id_fnet, len(lista), desde.strftime("%d/%m/%Y"))
    if novos:
        base.documentos = pd.concat([d, pd.DataFrame(novos, columns=COLS_DOCS)], ignore_index=True)
    return len(novos)


# ------------------------------------------------------------------ passo 4: informe mensal
ETAPA_INF = f"informe_v{R.INFORME_VERSAO}"

def atualizar_informes(base: Base, cliente: fnet.Cliente, cart_cris: pd.DataFrame, falhas: list,
                       limite: int = 400) -> int:
    d = base.documentos
    if d.empty:
        return 0
    inf = d[d["tipo"].str.contains("Informe Mensal", na=False)].sort_values("data_entrega", ascending=False)
    inf = inf.groupby("id_fnet").head(INFORMES_POR_CRI)
    meus = certificados(cart_cris).rename(columns={"id": "id_fnet"})
    por_id = meus.groupby("id_fnet").apply(lambda g: (set(g["isin"]), set(g["codigo_if"])), include_groups=False) \
        if not meus.empty else pd.Series(dtype=object)
    lidos = 0
    for _, doc in inf.iterrows():
        if lidos >= limite or not base.pendente(doc["id"], ETAPA_INF):
            continue
        try:
            linhas = R.informe_cri_xml(cliente.xml(doc["id"]), doc["id"], doc["versao"])
        except Exception as e:  # noqa: BLE001
            base.marcar(doc["id"], ETAPA_INF, False, str(e))
            falhas.append({"etapa": "informes", "alvo": doc["id"], "erro": str(e)[:200]})
            continue
        isins, ifs = por_id.get(doc["id_fnet"], (set(), set()))
        linhas = [x for x in linhas if x["isin"] in isins or x["codigo_if"] in ifs]
        antigo = base.informes
        antigo = antigo[antigo["doc_id"].astype(str) != str(doc["id"])]      # leitura anterior do mesmo informe sai
        base.informes = pd.concat([antigo, pd.DataFrame(linhas, columns=R.COLS_INFORME)], ignore_index=True) \
            if linhas else antigo
        base.marcar(doc["id"], ETAPA_INF, True)
        lidos += 1
    return lidos


# ------------------------------------------------------------------ passo 5 e 6: PDFs
def atualizar_avisos(base: Base, cliente: fnet.Cliente, falhas: list, limite: int = MAX_AVISOS) -> int:
    d = base.documentos
    if d.empty:
        return 0
    alvo = d[d["categoria"].isin(CAT_AVISOS)].sort_values("data_entrega", ascending=False)
    lidos = 0
    for _, doc in alvo.iterrows():
        if lidos >= limite or not base.pendente(doc["id"], "aviso"):
            continue
        try:
            texto = L.texto_pdf(cliente.pdf(doc["id"]))
        except fnet.FnetErro as e:
            base.marcar(doc["id"], "aviso", False, str(e))
            continue
        assunto, trecho = R.classificar(texto)
        base.avisos = pd.concat([base.avisos[base.avisos["doc_id"] != doc["id"]], pd.DataFrame([{
            "doc_id": doc["id"], "id_fnet": doc["id_fnet"], "data_entrega": doc["data_entrega"],
            "categoria": doc["categoria"], "assunto": assunto, "trecho": trecho,
            "versao_leitura": R.AVISO_VERSAO}])], ignore_index=True)
        base.marcar(doc["id"], "aviso", True)
        lidos += 1
    return lidos


def atualizar_editais(base: Base, cliente: fnet.Cliente, falhas: list, limite: int = MAX_EDITAIS) -> int:
    d = base.documentos
    if d.empty:
        return 0
    alvo = d[d["categoria"].isin(CAT_ASSEMBLEIA) & d["especie"].str.contains("Edital|Proposta|Consulta", na=False)]
    lidos = 0
    for _, doc in alvo.sort_values("data_entrega", ascending=False).iterrows():
        if lidos >= limite or not base.pendente(doc["id"], "edital"):
            continue
        try:
            texto = L.texto_pdf(cliente.pdf(doc["id"]))
        except fnet.FnetErro as e:
            base.marcar(doc["id"], "edital", False, str(e))
            continue
        base.editais = pd.concat([base.editais[base.editais["doc_id"] != doc["id"]], pd.DataFrame([{
            "doc_id": doc["id"], "id_fnet": doc["id_fnet"], "ordem_do_dia": L.ordem_do_dia(texto)}])],
            ignore_index=True)
        base.marcar(doc["id"], "edital", True)
        lidos += 1
    return lidos


def atualizar_aditamentos(base: Base, cliente: fnet.Cliente, ids: list[str], falhas: list,
                          limite: int = MAX_ADITAMENTOS) -> int:
    """Aditamentos ao termo de securitização, do histórico inteiro (não só dos 6 meses).
    1. Uma vez por certificado, lista todos os aditamentos; os novos chegam depois pela coleta de documentos.
    2. Cada PDF é lido uma vez; o texto fica em data/aditamentos/<id>.txt e o resumo em aditamentos.csv.
    3. Quando a regra do resumo muda (ADITAMENTO_VERSAO), os resumos são refeitos a partir do texto guardado."""
    adt = base.aditamentos.copy()
    conhecidos = set(adt["doc_id"])
    novos = []
    for idf in ids:
        if not base.pendente(f"cert:{idf}", "adt_historico"):
            continue
        try:
            for d in cliente.listar_certificado(int(idf), categoria=CAT_ADITAMENTO, max_paginas=5):
                x = _doc(d, idf)
                if x["id"] not in conhecidos:
                    novos.append(x)
                    conhecidos.add(x["id"])
            base.marcar(f"cert:{idf}", "adt_historico", True)
        except fnet.FnetErro as e:
            base.marcar(f"cert:{idf}", "adt_historico", False, str(e))
            falhas.append({"etapa": "aditamentos", "alvo": idf, "erro": str(e)})
    d = base.documentos
    if not d.empty:
        for _, x in d[d["categoria"] == NOME_ADITAMENTO].iterrows():
            if x["id"] not in conhecidos:
                novos.append(x.to_dict())
                conhecidos.add(x["id"])
    if novos:
        adt = pd.concat([adt, pd.DataFrame([{
            "doc_id": x["id"], "id_fnet": x["id_fnet"], "data_entrega": x["data_entrega"],
            "data_referencia": x["data_referencia"], "versao": x.get("versao", ""), "lido": "0"} for x in novos])],
            ignore_index=True)
    pasta = base.pasta_aditamentos
    lidos = 0
    for i in adt.sort_values("data_entrega", ascending=False).index:
        r = adt.loc[i]
        arq = pasta / f"{r['doc_id']}.txt"
        if r["lido"] == "1" and r["resumo_versao"] == R.ADITAMENTO_VERSAO:
            continue
        if r["lido"] == "1" and arq.exists():                      # só refaz o resumo
            texto = arq.read_text(encoding="utf-8")
        else:
            if lidos >= limite or not base.pendente(r["doc_id"], "aditamento"):
                continue
            try:
                conteudo = cliente.pdf(r["doc_id"])
                texto, paginas = L.texto_pdf(conteudo, max_paginas=90, max_chars=120000), _paginas(conteudo)
            except fnet.FnetErro as e:
                base.marcar(r["doc_id"], "aditamento", False, str(e))
                continue
            pasta.mkdir(parents=True, exist_ok=True)
            arq.write_text(texto, encoding="utf-8")
            adt.loc[i, ["lido", "paginas", "chars"]] = ["1", str(paginas), str(len(texto))]
            base.marcar(r["doc_id"], "aditamento", True)
            lidos += 1
        res = R.resumir_aditamento(texto)
        for k in ("ordinal", "aprovacao", "motivo", "alteracoes", "assuntos", "relevante", "resumo"):
            adt.loc[i, k] = res.get(k, "")
        adt.loc[i, "resumo_versao"] = R.ADITAMENTO_VERSAO
    base.aditamentos = adt.reset_index(drop=True)
    return lidos


def _paginas(conteudo: bytes) -> int:
    try:
        import fitz
        with fitz.open(stream=conteudo, filetype="pdf") as doc:
            return doc.page_count
    except Exception:  # noqa: BLE001
        return 0


def podar(base: Base, dias: int = JANELA, cart: pd.DataFrame | None = None) -> int:
    """Guarda só os últimos `dias`: documentos mais velhos saem com o que foi lido deles.
    Com a carteira: CRIs que saíram dela saem também (e os documentos de certificados que nenhum CRI usa)."""
    if cart is not None and not base.cris.empty:
        base.cris = base.cris[base.cris["codigo_if"].isin(cart["codigo_if"])].reset_index(drop=True)
        usados_adt = set(certificados(base.cris)["id"])
        fora = base.aditamentos[~base.aditamentos["id_fnet"].astype(str).isin(usados_adt)]
        for doc_id in fora["doc_id"]:
            (base.pasta_aditamentos / f"{doc_id}.txt").unlink(missing_ok=True)
        base.aditamentos = base.aditamentos.drop(fora.index).reset_index(drop=True)
    d = base.documentos
    if d.empty:
        return 0
    corte = (agora() - timedelta(days=dias)).strftime("%Y-%m-%d")
    velhos = d["data_entrega"] < corte
    if cart is not None:
        usados = set(certificados(base.cris)["id"])
        velhos = velhos | ~d["id_fnet"].astype(str).isin(usados)
    if not velhos.any():
        return 0
    base.documentos = d[~velhos].reset_index(drop=True)
    ficam = set(base.documentos["id"])
    base.informes = base.informes[base.informes["doc_id"].isin(ficam)].reset_index(drop=True)
    for nome in ("avisos", "editais", "processados"):
        t = getattr(base, nome)
        setattr(base, nome, t[t["doc_id"].isin(ficam)].reset_index(drop=True))
    return int(velhos.sum())


# ------------------------------------------------------------------ rodada
def rodar(base: Base, cliente: fnet.Cliente, cart: pd.DataFrame, clube: C.Clube | None = None,
          completo: bool = False, pdfs: bool = True, leve: bool = False) -> dict:
    """Uma rodada completa. leve=True (busca ao vivo do painel): sem Clube FII novo e com limites menores."""
    inicio = agora()
    falhas: list = []
    resumo: dict = {"inicio": inicio.strftime("%Y-%m-%d %H:%M"), "modo": "leve" if leve else
                    ("completo" if completo else "incremental")}
    etapas = [("cris_resolvidos", lambda: resolver(cart, base, cliente, None if leve else clube, falhas, completo))]
    for nome, f in etapas:
        resumo[nome] = f()
    meus = base.cris[base.cris["codigo_if"].isin(cart["codigo_if"])]
    ids = sorted(set(certificados(meus)["id"]))
    etapas = [("documentos_novos", lambda: atualizar_documentos(base, cliente, ids, falhas, completo)),
              ("informes_lidos", lambda: atualizar_informes(base, cliente, meus, falhas, 30 if leve else 400))]
    if pdfs:
        etapas += [("avisos_lidos", lambda: atualizar_avisos(base, cliente, falhas, 8 if leve else MAX_AVISOS)),
                   ("editais_lidos", lambda: atualizar_editais(base, cliente, falhas, 4 if leve else MAX_EDITAIS))]
        if not leve:
            etapas.append(("aditamentos_lidos", lambda: atualizar_aditamentos(base, cliente, ids, falhas)))
    if not leve:
        etapas.append(("historico_podado", lambda: podar(base, cart=cart)))
    etapas.append(("conferencias_com_atencao", lambda: conferir(base)))
    for nome, f in etapas:
        log.info("etapa %s…", nome)
        try:
            resumo[nome] = f()
        except Exception as e:  # noqa: BLE001  uma etapa com problema não derruba as outras
            falhas.append({"etapa": nome, "alvo": "", "erro": f"{type(e).__name__}: {e}"[:300]})
            resumo[nome] = 0
        log.info("etapa %s: %s", nome, resumo[nome])
    fim = agora()
    sem = meus.loc[meus["id_fnet"] == "", "codigo_if"].tolist() + \
        sorted(set(cart["codigo_if"]) - set(base.cris["codigo_if"]))
    resumo.update({
        "fim": fim.strftime("%Y-%m-%d %H:%M"), "segundos": int((fim - inicio).total_seconds()),
        "cris": len(cart), "cris_encontrados": len(ids), "cris_sem_fundosnet": sem,
        "chamadas_fundosnet": cliente.chamadas, "chamadas_clube": clube.chamadas if clube else 0,
        "falhas": falhas, "n_falhas": len(falhas),
        "totais": {n: len(getattr(base, n)) for n in Base.ARQUIVOS},
    })
    if ids or not len(cart):
        resumo["ultima_coleta_ok"] = resumo["fim"]
    else:
        resumo["ultima_coleta_ok"] = (base.status or {}).get("ultima_coleta_ok", "")
    base.status = resumo
    return resumo


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Coleta do monitor de CRIs (Clube FII + Fundos.NET)")
    ap.add_argument("--dados", default=str(DATA))
    ap.add_argument("--carteira", default=str(carteira_padrao()))
    ap.add_argument("--completo", action="store_true", help="rever toda a janela de 6 meses")
    ap.add_argument("--sem-pdfs", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    base = Base.carregar(a.dados)
    cart = ler_carteira(a.carteira)
    aviso = cart.attrs.get("aviso")
    log.info("carteira: %d CRIs", len(cart))
    resumo = rodar(base, fnet.Cliente(), cart, C.Clube(), completo=a.completo, pdfs=not a.sem_pdfs)
    if aviso:
        resumo["falhas"].insert(0, {"etapa": "carteira", "alvo": Path(a.carteira).name, "erro": aviso})
        resumo["n_falhas"] = len(resumo["falhas"])
    base.status = resumo
    base.salvar()
    log.info("fim: %s", json.dumps({k: v for k, v in resumo.items() if k != "falhas"}, ensure_ascii=False,
                                   default=str))
    for f in resumo["falhas"][:30]:
        log.warning("falha %s %s: %s", f["etapa"], f["alvo"], f["erro"])
    return 0 if (resumo["cris_encontrados"] or not len(cart)) else 1


if __name__ == "__main__":
    sys.exit(main())
