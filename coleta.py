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
             "situacao", "resolvido_em"]
COLS_DOCS = ["id", "id_fnet", "nome_fnet", "categoria", "tipo", "especie", "data_referencia", "data_entrega",
             "status", "versao", "alta_prioridade"]
COLS_AVISOS = ["doc_id", "id_fnet", "data_entrega", "categoria", "assunto", "trecho", "versao_leitura"]
COLS_EDITAIS = ["doc_id", "id_fnet", "ordem_do_dia"]
COLS_PROC = ["doc_id", "etapa", "quando", "tentativas", "ok", "erro"]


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
    status: dict = field(default_factory=dict)

    ARQUIVOS = {"cris": COLS_CRIS, "documentos": COLS_DOCS, "informes": R.COLS_INFORME, "avisos": COLS_AVISOS,
                "editais": COLS_EDITAIS, "processados": COLS_PROC}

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


def achar_no_fundosnet(cliente: fnet.Cliente, isin: str, codigo_if: str, emissao: str = "", serie: str = "") -> dict | None:
    """Certificado do Fundos.NET de um CRI (ou CRA).
    1. Pelo ISIN (o nome do certificado traz o ISIN da 1ª série).
    2. Pelo próprio código IF: alguns certificados trazem o código IF no fim do nome, no lugar do ISIN.
    3. Para as outras séries: securitizadora (nomes usados no Fundos.NET para o mesmo prefixo de ISIN) + emissão,
       e a série dentro da faixa do certificado ("Série(s):503 (+3)" = 503 a 506); confirmado no informe mensal."""
    if isin:
        for r in cliente.buscar_certificado(isin):
            if isin in (r.get("text") or ""):
                return _achado(r, "achado pelo ISIN")
    if codigo_if:
        for r in cliente.buscar_certificado(codigo_if):
            if (r.get("text") or "").rstrip().endswith(codigo_if):
                return _achado(r, "achado pelo código IF")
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
        if any(s["isin"] == isin or s["codigo_if"] == codigo_if for s in series):
            return _achado(r, "achado pela emissão e série (confirmado no informe)")
    cobrem = [r for c, p_, r in candidatos if c == 0 and p_ == 0]
    if len(cobrem) == 1:
        return _achado(cobrem[0], "achado pela emissão e série (sem informe para confirmar)")
    return None


REPETIR_FALHA_H = 20      # código que não foi achado só é procurado de novo depois disso (ou com --completo)


def _recente(quando: str, horas: float) -> bool:
    try:
        return agora() - datetime.strptime(quando, "%Y-%m-%d %H:%M") < timedelta(hours=horas)
    except (TypeError, ValueError):
        return False


def resolver(cart: pd.DataFrame, base: Base, cliente: fnet.Cliente | None, clube: C.Clube | None,
             falhas: list, completo: bool = False) -> int:
    """Preenche data/cris.csv: IF -> ISIN (Clube FII, ou o ISIN da planilha) -> id no Fundos.NET.
    Um código que não foi achado não é procurado de novo por REPETIR_FALHA_H horas (a não ser que o ISIN da
    planilha mude ou a rodada seja completa): com dezenas de CRIs, não fica batendo nos sites à toa."""
    novos = 0
    cris = base.cris.set_index("codigo_if") if not base.cris.empty else pd.DataFrame(columns=COLS_CRIS[1:])
    linhas = {k: dict(v) for k, v in cris.to_dict("index").items()}
    for _, r in cart.iterrows():
        cod = r["codigo_if"]
        atual = linhas.get(cod, {})
        if atual.get("isin") and not atual.get("emissao") and atual.get("titulo_clube"):
            d = C.ler_pagina(f"<title>{atual['titulo_clube']}</title>")       # título guardado com entidades HTML
            if d["emissao"]:
                atual.update(titulo_clube=d["titulo"], emissao=d["emissao"], serie_clube=d["serie"])
                linhas[cod] = atual
        isin_plan = r.get("isin") or ""
        if isin_plan and atual.get("isin") and isin_plan != atual.get("isin"):
            atual = {}                                       # ISIN mudou na planilha: refaz o caminho
        if atual.get("id_fnet"):                             # já tem certificado (achado pelo ISIN ou pelo código)
            continue
        isin_novo = bool(isin_plan) and isin_plan != atual.get("isin") and \
            not (atual.get("situacao") or "").startswith("ISIN da planilha")
        if (atual.get("situacao") or "").startswith(("Clube FII:", "não encontrado", "ISIN da planilha")) \
                and not completo and not isin_novo and _recente(atual.get("resolvido_em"), REPETIR_FALHA_H):
            continue
        reg = {c: atual.get(c, "") for c in COLS_CRIS[1:]}
        if not reg["isin"]:
            if isin_plan:
                if C.isin_valido(isin_plan):
                    reg.update(isin=isin_plan, titulo_clube="ISIN informado na planilha")
                else:
                    reg["situacao"] = "ISIN da planilha inválido (dígito verificador)"
                    falhas.append({"etapa": "planilha", "alvo": cod, "erro": f"ISIN {isin_plan} inválido"})
            elif clube is not None:
                try:
                    d = clube.isin(cod)
                    reg.update(isin=d["isin"], emissao=d["emissao"], serie_clube=d["serie"], titulo_clube=d["titulo"])
                except C.ClubeErro as e:
                    falhas.append({"etapa": "clube_fii", "alvo": cod, "erro": str(e)})
                    reg["situacao"] = "Clube FII: " + str(e).split(": ", 1)[-1]
        if not reg["id_fnet"] and cliente is not None and (reg["isin"] or not isin_plan):
            sem_isin = not reg["isin"]
            try:
                achado = achar_no_fundosnet(cliente, reg["isin"], cod, reg.get("emissao", ""), reg.get("serie_clube", ""))
            except fnet.FnetErro as e:
                achado = None
                falhas.append({"etapa": "fundosnet_busca", "alvo": cod, "erro": str(e)})
            if achado:
                reg.update(achado)
                if sem_isin:                                 # achado pelo código: o ISIN vem do informe mensal
                    reg["situacao"] = achado["situacao"] + " (sem ISIN no Clube FII)"
                novos += 1
            elif not sem_isin:
                reg["situacao"] = "não encontrado no Fundos.NET"
                falhas.append({"etapa": "fundosnet_busca", "alvo": cod,
                               "erro": f"ISIN {reg['isin']} não encontrado entre os certificados do Fundos.NET"})
        reg["resolvido_em"] = agora().strftime("%Y-%m-%d %H:%M")
        linhas[cod] = reg
    base.cris = pd.DataFrame([{"codigo_if": k, **v} for k, v in linhas.items()], columns=COLS_CRIS)
    return novos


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
    meus = cart_cris[cart_cris["id_fnet"] != ""]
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


def podar(base: Base, dias: int = JANELA, cart: pd.DataFrame | None = None) -> int:
    """Guarda só os últimos `dias`: documentos mais velhos saem com o que foi lido deles.
    Com a carteira: CRIs que saíram dela saem também (e os documentos de certificados que nenhum CRI usa)."""
    if cart is not None and not base.cris.empty:
        base.cris = base.cris[base.cris["codigo_if"].isin(cart["codigo_if"])].reset_index(drop=True)
    d = base.documentos
    if d.empty:
        return 0
    corte = (agora() - timedelta(days=dias)).strftime("%Y-%m-%d")
    velhos = d["data_entrega"] < corte
    if cart is not None:
        usados = set(base.cris.loc[base.cris["id_fnet"].astype(str) != "", "id_fnet"].astype(str))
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
    ids = sorted(set(meus.loc[meus["id_fnet"] != "", "id_fnet"]))
    etapas = [("documentos_novos", lambda: atualizar_documentos(base, cliente, ids, falhas, completo)),
              ("informes_lidos", lambda: atualizar_informes(base, cliente, meus, falhas, 30 if leve else 400))]
    if pdfs:
        etapas += [("avisos_lidos", lambda: atualizar_avisos(base, cliente, falhas, 8 if leve else MAX_AVISOS)),
                   ("editais_lidos", lambda: atualizar_editais(base, cliente, falhas, 4 if leve else MAX_EDITAIS))]
    if not leve:
        etapas.append(("historico_podado", lambda: podar(base, cart=cart)))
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
