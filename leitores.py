"""Leitura dos documentos do Fundos.NET.

* proventos_xml / proventos_html   aviso estruturado "Rendimentos e Amortizações" (XML; HTML de tela como reserva)
* informe_xml / informe_html       "Informe Mensal Estruturado" (PL, cota patrimonial, cotistas, DY do mês, balanço)
* texto_pdf, ordem_do_dia, temas   editais de assembleia e relatórios gerenciais (PDF)
"""
from __future__ import annotations

import html as _html
import io
import re
import unicodedata
import xml.etree.ElementTree as ET
from datetime import date, datetime

MESES = {"janeiro": 1, "fevereiro": 2, "marco": 3, "março": 3, "abril": 4, "maio": 5, "junho": 6, "julho": 7,
         "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12}


# ----------------------------------------------------------------- utilidades
def sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c))


def num(v) -> float | None:
    """'1.234,56' | '1234.56' | '0,8207%' -> float. Vazio -> None."""
    if v is None:
        return None
    s = str(v).strip().replace("R$", "").replace("%", "").replace("\xa0", "").strip()
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def data(v) -> date | None:
    """'2026-12-16' | '16/12/2026' | '16/12/2026 15:00' -> date."""
    if v is None:
        return None
    s = str(v).strip()[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def cnpj_fmt(v) -> str:
    d = "".join(c for c in str(v or "") if c.isdigit())
    if len(d) != 14:
        return str(v or "").strip()
    return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"


def _limpar_ns(raiz: ET.Element) -> ET.Element:
    for el in raiz.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return raiz


def _xml(texto: str) -> ET.Element:
    texto = texto.lstrip("\ufeff").strip()
    return _limpar_ns(ET.fromstring(texto.encode("utf-8") if not texto.startswith("<?xml") else texto.encode("utf-8")))


def _txt(el: ET.Element | None, tag: str):
    if el is None:
        return None
    alvo = el.find(f".//{tag}") if el.tag != tag else el
    if alvo is None:
        return None
    t = (alvo.text or "").strip()
    if not t and "total" in alvo.attrib:
        t = alvo.attrib["total"].strip()
    return t or None


# ------------------------------------------------------------------ proventos
COLS_PROVENTOS = ["doc_id", "cnpj", "codigo", "isin", "tipo", "subtipo", "data_base", "data_pagamento", "valor",
                  "periodo", "isento_ir", "data_informacao", "ato", "origem"]


def proventos_xml(texto: str, doc_id) -> list[dict]:
    raiz = _xml(texto)
    geral = raiz.find(".//DadosGerais")
    cnpj = cnpj_fmt(_txt(geral, "CNPJFundo"))
    info = data(_txt(geral, "DataInformacao"))
    linhas = []
    for prov in raiz.iter("Provento"):
        codigo = (_txt(prov, "CodNegociacao") or "").upper()
        isin = (_txt(prov, "CodISIN") or "").upper()
        for tag, tipo in (("Rendimento", "Rendimento"), ("Amortizacao", "Amortização")):
            for bloco in prov.findall(tag):
                valor = num(_txt(bloco, "ValorProvento"))
                if valor is None:
                    continue
                linhas.append({
                    "doc_id": int(doc_id), "cnpj": cnpj, "codigo": codigo, "isin": isin, "tipo": tipo,
                    "subtipo": (bloco.attrib.get("tipo") or "").strip(),
                    "data_base": data(_txt(bloco, "DataBase")), "data_pagamento": data(_txt(bloco, "DataPagamento")),
                    "valor": valor, "periodo": (_txt(bloco, "PeriodoReferencia") or "").strip().capitalize(),
                    "isento_ir": (_txt(bloco, "RendimentoIsentoIR") or "").strip(),
                    "data_informacao": info, "ato": (_txt(bloco, "AtoSocietarioAprovacao") or "").strip(),
                    "origem": "xml",
                })
    return linhas


def _celulas(tr) -> list[str]:
    return [re.sub(r"\s+", " ", c.text_content()).strip() for c in tr if isinstance(c.tag, str) and c.tag in ("td", "th")]


def proventos_html(texto: str, doc_id) -> list[dict]:
    """Reserva: lê a tela do aviso. Cada bloco de cota é uma tabela com colunas rótulo | rendimento | amortização."""
    import lxml.html
    arv = lxml.html.fromstring(texto)
    corrido = re.sub(r"\s+", " ", " ".join(arv.itertext()))
    m = re.search(r"CNPJ do Fundo:\s*([\d./-]+)", corrido)
    cnpj = cnpj_fmt(m.group(1)) if m else ""
    m = re.search(r"Data da Informa\w+o:\s*(\d{2}/\d{2}/\d{4})", corrido)
    info = data(m.group(1)) if m else None
    linhas = []
    for tabela in arv.iter("table"):
        trs = [tr for tr in tabela.iter("tr")]
        if not trs:
            continue
        topo = _celulas(trs[0])
        rotulos = " ".join(topo)
        if "ISIN" not in rotulos or "negocia" not in rotulos:
            continue
        isin = codigo = ""
        for i, c in enumerate(topo):
            if "ISIN" in c and i + 1 < len(topo):
                isin = topo[i + 1].upper()
            if "negocia" in c and i + 1 < len(topo):
                codigo = topo[i + 1].upper()
        subtipo = ""
        m = re.search(r"Amortiza\w+o\s*\((\w+)\)", rotulos)
        if m:
            subtipo = m.group(1)
        campos: dict[str, list[str]] = {}
        for tr in trs[1:]:
            c = _celulas(tr)
            if not c:
                continue
            chave = sem_acento(c[0]).lower()
            campos[chave] = c[1:] + ["", ""]
        def pega(prefixo, col):
            for k, v in campos.items():
                if k.startswith(prefixo):
                    return v[col]
            return ""
        for col, tipo in ((0, "Rendimento"), (1, "Amortização")):
            valor = num(pega("valor do provento", col))
            if valor is None:
                continue
            linhas.append({
                "doc_id": int(doc_id), "cnpj": cnpj, "codigo": codigo, "isin": isin, "tipo": tipo,
                "subtipo": subtipo if col == 1 else "",
                "data_base": data(pega("data-base", col) or pega("data-base", 0)),
                "data_pagamento": data(pega("data do pagamento", col) or pega("data do pagamento", 0)),
                "valor": valor, "periodo": (pega("periodo de referencia", col) or pega("periodo de referencia", 0)).capitalize(),
                "isento_ir": pega("rendimento isento", 0), "data_informacao": info,
                "ato": pega("ato societario", col), "origem": "html",
            })
    return linhas


# ------------------------------------------------------------ informe mensal
CAMPOS_INFORME = {
    # coluna: tag do XML
    "isin": "CodigoISIN", "nome": "NomeFundo", "segmento": "SegmentoAtuacao", "classificacao": "Classificacao",
    "subclassificacao": "Subclassificacao", "gestao": "TipoGestao", "publico": "PublicoAlvo",
    "administrador": "NomeAdministrador", "cotas_emitidas_cadastro": "QtdCotasEmitidas",
    "ativo": "Ativo", "pl": "PatrimonioLiquido", "cotas": "NumCotasEmitidas", "vpa": "ValorPatrCotas",
    "tx_adm_mes": "DespesasTxAdministracao", "rent_efetiva": "RentEfetivaMensal",
    "rent_patrimonial": "RentPatrimonialMes", "dy_mes": "DividendYieldMes", "amortizacao_mes": "AmortizAcoesCotas",
    "cotistas": "Cotistas", "cotistas_pf": "PessoaFisica",
    "liquidez": "TotalNecessidadesLiq", "disponibilidades": "Disponibilidades", "renda_fixa": "FundosRendaFixa",
    "titulos_publicos": "TitulosPublicos", "total_investido": "TotalInvestido",
    "imoveis": "DireitosBensImoveis", "cotas_fii": "FII", "cri_cra": "CriCra", "lci_lca": "LciLca",
    "cotas_sociedades": "CotasSociedadesAtivFII", "receber_alugueis": "Alugueis", "receber_venda": "VendaImoveis",
    "rendimentos_distribuir": "RendimentosDistribuir", "obrig_aquisicao": "ObrigacoesAquisicaoImov",
    "obrig_securitizacao": "ObrigacoesSecRecebiveis", "passivo": "TotalPassivo",
}
TEXTO_INFORME = {"isin", "nome", "segmento", "classificacao", "subclassificacao", "gestao", "publico", "administrador"}
COLS_INFORME = ["doc_id", "cnpj", "competencia", "versao", "origem"] + list(CAMPOS_INFORME)


def informe_xml(texto: str, doc_id) -> dict:
    raiz = _xml(texto)
    linha = {"doc_id": int(doc_id), "cnpj": cnpj_fmt(_txt(raiz, "CNPJFundo")),
             "competencia": data(_txt(raiz, "Competencia")), "origem": "xml"}
    for col, tag in CAMPOS_INFORME.items():
        v = _txt(raiz, tag)
        linha[col] = (v or "").strip() if col in TEXTO_INFORME else num(v)
    return linha


_INFORME_HTML = {  # reserva: rótulos da tela do informe mensal
    "pl": r"Patrim[oô]nio L[ií]quido\s*[–-]\s*R\$\s*([\d.,]+)",
    "ativo": r"1\s*Ativo\s*[–-]\s*R\$\s*([\d.,]+)",
    "cotas": r"N[uú]mero de Cotas Emitidas\s*([\d.,]+)",
    "vpa": r"Valor Patrimonial das Cotas\s*[–-]\s*R\$\s*([\d.,]+)",
    "rent_efetiva": r"Rentabilidade Efetiva Mensal \(%\)\s*(-?[\d.,]+)%",
    "rent_patrimonial": r"Rentabilidade Patrimonial do M[eê]s de Refer[eê]ncia\S* \(%\)\s*(-?[\d.,]+)%",
    "dy_mes": r"Dividend Yield do M[eê]s de Refer[eê]ncia\S* \(%\)\s*(-?[\d.,]+)%",
    "cotistas": r"N[uú]mero de cotistas\s*([\d.]+)",
    "passivo": r"Total do Passivo\s*([\d.,]+)",
}


def informe_html(texto: str, doc_id) -> dict:
    import lxml.html
    corrido = re.sub(r"\s+", " ", " ".join(lxml.html.fromstring(texto).itertext()))
    linha = {c: None for c in CAMPOS_INFORME}
    linha.update({"doc_id": int(doc_id), "origem": "html"})
    m = re.search(r"CNPJ do Fundo(?:/Classe)?:\s*([\d./-]+)", corrido)
    linha["cnpj"] = cnpj_fmt(m.group(1)) if m else ""
    m = re.search(r"Compet[eê]ncia:\s*(\d{1,2})/(\d{4})", corrido)
    linha["competencia"] = date(int(m.group(2)), int(m.group(1)), 1) if m else None
    m = re.search(r"C[oó]digo ISIN:\s*([A-Z0-9]{12})", corrido)
    linha["isin"] = m.group(1) if m else ""
    m = re.search(r"Segmento de Atua\w+o:\s*(.*?)Prazo", corrido)
    linha["segmento"] = m.group(1).strip() if m else ""
    for col, padrao in _INFORME_HTML.items():
        m = re.search(padrao, corrido)
        bruto = m.group(1) if m else None
        if bruto and col == "cotistas":
            bruto = bruto.replace(".", "")      # contagem com ponto de milhar (209.182)
        v = num(bruto)
        if v is not None and col in ("rent_efetiva", "rent_patrimonial", "dy_mes"):
            v = v / 100.0  # a tela mostra %, o XML traz fração
        linha[col] = v
    for col in TEXTO_INFORME:
        linha[col] = linha.get(col) or ""
    return linha


# ------------------------------------------------------------------- PDFs
_CURTAS_OK = {"a", "e", "o", "à", "é", "á", "ó", "de", "da", "do", "em", "no", "na", "os", "as", "ao", "um", "se",
              "ou", "já", "há", "às", "me", "te", "lá", "só", "nó", "fé", "pé", "dá", "vê", "r", "p", "m", "x", "s", "ii",
              "iv", "vi", "bi", "mi", "tri", "pp", "ma", "sa", "cp", "km", "kg", "mm", "aa", "am", "pm", "ok", "et", "al",
              "ti", "ri", "rj", "sp", "mg", "pr", "sc", "rs", "ba", "pe", "ce", "go", "df", "es", "mt", "ms", "pa", "am"}


def letras_soltas(texto: str) -> float:
    """Fração de 'palavras' de 1-2 letras que não são palavras comuns do português. Texto normal fica abaixo de 0,08;
    PDFs com letras espaçadas ("O s in di c ado r es") passam de 0,25."""
    toks = re.findall(r"[^\W\d_]+", (texto or "").lower())
    if len(toks) < 30:
        return 0.0
    return sum(1 for t in toks if len(t) <= 2 and t not in _CURTAS_OK) / len(toks)


def _texto_pymupdf(conteudo: bytes, max_paginas: int, max_chars: int) -> str:
    import pymupdf
    doc = pymupdf.open(stream=conteudo, filetype="pdf")
    partes, total = [], 0
    for i, pag in enumerate(doc):
        if i >= max_paginas or total >= max_chars:
            break
        t = pag.get_text("text") or ""
        partes.append(t)
        total += len(t)
    return "\n".join(partes)[:max_chars]


def _texto_pypdf(conteudo: bytes, max_paginas: int, max_chars: int) -> str:
    from pypdf import PdfReader
    leitor = PdfReader(io.BytesIO(conteudo))
    partes, total = [], 0
    for i, pag in enumerate(leitor.pages):
        if i >= max_paginas or total >= max_chars:
            break
        try:
            t = pag.extract_text() or ""
        except Exception:
            t = ""
        t = re.sub(r"[ \t]+", " ", t)
        partes.append(t)
        total += len(t)
    return "\n".join(partes)[:max_chars]


def texto_pdf(conteudo: bytes, max_paginas: int = 40, max_chars: int = 60000) -> str:
    """Texto do PDF: PyMuPDF primeiro (respeita melhor os espaços), pypdf como reserva; fica o que ler melhor."""
    candidatos = []
    for extrator in (_texto_pymupdf, _texto_pypdf):
        try:
            t = extrator(conteudo, max_paginas, max_chars)
        except Exception:
            continue
        if t.strip():
            if letras_soltas(t) < 0.12:
                return t
            candidatos.append(t)
    return min(candidatos, key=letras_soltas) if candidatos else ""


def ordem_do_dia(texto: str, limite: int = 900) -> str:
    """Trecho da ordem do dia de um edital/proposta (o que será deliberado)."""
    if not texto:
        return ""
    plano = re.sub(r"\s+", " ", texto)
    base = sem_acento(plano).lower()
    for marca in ("ordem do dia", "deliberar sobre", "materias a serem deliberadas", "materia a ser deliberada",
                  "deliberacao sobre", "a fim de deliberar", "para deliberar"):
        i = base.find(marca)
        if i >= 0:
            trecho = plano[i:i + limite]
            fim = trecho.rfind(". ")
            return (trecho[:fim + 1] if fim > limite * 0.5 else trecho).strip()
    return plano[:min(limite, 400)].strip()


TEMAS = {
    "vacância": r"vac[aâ]ncia",
    "inadimplência": r"inadimpl",
    "guidance": r"guidance|expectativa de distribui|distribui\w+ entre r\$",
    "aquisição": r"aquisi[cç][aã]o|adquiri",
    "venda": r"\bvenda\b|aliena[cç][aã]o|desinvest",
    "emissão": r"emiss[aã]o de (?:novas )?cotas|oferta p[uú]blica|nova emiss",
    "alavancagem": r"alavancagem|endividamento|obriga[cç][oõ]es (?:por|com) aquisi",
    "resultado/caixa": r"resultado (?:por cota|caixa)|lucro caixa|reserva",
}


def temas(texto: str) -> dict:
    base = sem_acento(texto or "").lower()
    return {k: len(re.findall(sem_acento(p), base)) for k, p in TEMAS.items()}


def trechos(texto: str, termo: str, janela: int = 160, maximo: int = 4) -> list[str]:
    """Trechos ao redor de um termo (busca sem acento e sem caixa)."""
    if not texto or not termo:
        return []
    plano = re.sub(r"\s+", " ", texto)
    base = sem_acento(plano).lower()
    alvo = sem_acento(termo).lower().strip()
    saida, ini = [], 0
    while len(saida) < maximo:
        i = base.find(alvo, ini)
        if i < 0:
            break
        a, b = max(0, i - janela), min(len(plano), i + len(alvo) + janela)
        saida.append(("…" if a else "") + plano[a:b].strip() + ("…" if b < len(plano) else ""))
        ini = i + len(alvo)
    return saida


def mes_referencia(periodo: str, data_base: date | None) -> date | None:
    """'Novembro' + data-base -> 1º dia do mês de referência (para agrupar)."""
    if not periodo:
        return None
    p = sem_acento(periodo).lower().strip()
    m = re.match(r"(\d{1,2})/(\d{4})", p)
    if m:
        return date(int(m.group(2)), int(m.group(1)), 1)
    for nome, n in MESES.items():
        if p.startswith(sem_acento(nome)):
            ano = data_base.year if data_base else date.today().year
            if data_base and n > data_base.month:
                ano -= 1
            return date(ano, n, 1)
    return None


def limpar_html(s: str) -> str:
    return _html.unescape(re.sub(r"<[^>]+>", " ", s or "")).strip()


# ---------------------------------------------------------- informe trimestral
COLS_TRIMESTRAL = ["doc_id", "cnpj", "trimestre", "n_imoveis", "area_total", "receita_aluguel", "receita_aluguel_contabil",
                   "resultado_trimestre", "resultado_trimestre_contabil", "rendimentos_declarados", "payout",
                   "taxa_adm", "venc_12m", "venc_12_24m", "venc_24m_mais", "indeterminado", "idx_igpm", "idx_ipca",
                   "idx_outros", "origem"]
COLS_IMOVEIS = ["doc_id", "cnpj", "trimestre", "classe", "nome", "endereco", "area", "unidades", "vacancia",
                "inadimplencia", "pct_receitas"]
COLS_NEGOCIOS = ["doc_id", "cnpj", "trimestre", "operacao", "nome", "endereco", "data", "area", "pct_pl",
                 "pct_investido", "observacao"]
_CLASSES_IMOVEIS = {"LstImovRendaAcabados": "renda (acabado)", "LstImovRendaConstrucao": "renda (em construção)",
                    "LstImovVendaAcabados": "venda (acabado)", "LstImovVendaConstrucao": "venda (em construção)"}
_PRAZOS_12 = ("AteTresMeses", "TresAteSeisMeses", "SeisAteNoveMeses", "NoveAteDozeMeses")
_PRAZOS_24 = ("DozeAteQuinzeMeses", "QuinzeAteDezoitoMeses", "DezoitoAteVinteUmMeses", "VinteUmAteVinteQuatroMeses")


def _attr(el, nome="percentReceitasFII"):
    return num(el.attrib.get(nome)) if el is not None else None


def _contabil_fin(raiz, caminho):
    el = raiz.find(caminho)
    if el is None:
        return None, None
    return num(el.attrib.get("financeiro")), num(el.attrib.get("contabil"))


def trimestral_xml(texto: str, doc_id) -> tuple[dict, list[dict], list[dict]]:
    """Informe Trimestral Estruturado -> (linha do fundo, imóveis, aquisições/alienações)."""
    raiz = _xml(texto)
    cnpj = cnpj_fmt(_txt(raiz, "CNPJFundo"))
    tri = data(_txt(raiz, "DataEncerTrimestre"))
    if tri is None:  # Competencia vem como "3/2026" (trimestre/ano)
        m = re.match(r"\s*(\d)\s*/\s*(\d{4})", _txt(raiz, "Competencia") or "")
        if m:
            tri = date(int(m.group(2)), int(m.group(1)) * 3, 1)
    imoveis = []
    dra = raiz.find(".//InfoTipoAtivo/DireitosReaisImoveis")
    if dra is not None:
        for lst, classe in _CLASSES_IMOVEIS.items():
            for im in dra.iter(lst):
                for el in im.findall("Imovel"):
                    imoveis.append({
                        "doc_id": int(doc_id), "cnpj": cnpj, "trimestre": tri, "classe": classe,
                        "nome": (_txt(el, "Nome") or "").strip(), "endereco": (_txt(el, "Endereco") or "").strip(),
                        "area": num(_txt(el, "Area")), "unidades": num(_txt(el, "NumUnidades")),
                        "vacancia": num(_txt(el, "PercentVacancia")), "inadimplencia": num(_txt(el, "PercentInadimplencia")),
                        "pct_receitas": num(_txt(el, "PercentReceitasFII")),
                    })
    negocios = []
    aa = raiz.find(".//AquisicoesAlienacoes")
    if aa is not None:
        for op_tag, op in (("Aquisicoes", "aquisição"), ("Alienacoes", "venda")):
            for bloco in aa.iter(op_tag):
                for el in list(bloco):
                    nome = (_txt(el, "Nome") or "").strip()
                    if not nome:
                        continue
                    negocios.append({
                        "doc_id": int(doc_id), "cnpj": cnpj, "trimestre": tri, "operacao": op, "nome": nome,
                        "endereco": (_txt(el, "Endereco") or "").strip(),
                        "data": data(_txt(el, "DataAlienacao") or _txt(el, "DataAquisicao")),
                        "area": num(_txt(el, "Area")), "pct_pl": num(_txt(el, "PercentPL")),
                        "pct_investido": num(_txt(el, "PercentTotalInvestido")),
                        "observacao": (_txt(el, "OutrasCaractRelevantes") or "").strip(),
                    })
    prazo = raiz.find(".//ImoveisRendaAcabados/DistrContratosPrazo")
    idx = raiz.find(".//ImoveisRendaAcabados/DistrContratosIndexador")

    def soma(nomes):
        if prazo is None:
            return None
        vals = [_attr(prazo.find(n)) for n in nomes]
        vals = [v for v in vals if v is not None]
        return sum(vals) if vals else None
    venc24_mais = None
    if prazo is not None:
        resto = [_attr(el) for el in prazo if el.tag not in _PRAZOS_12 + _PRAZOS_24 + ("PrazoIndeterminado",)]
        resto = [v for v in resto if v is not None]
        venc24_mais = sum(resto) if resto else None
    outros = None
    if idx is not None:
        vals = [_attr(idx.find(t)) for t in ("INPC", "INCC")] + [_attr(i) for i in idx.iter("Indicador")]
        vals = [v for v in vals if v is not None]
        outros = sum(vals) if vals else None
    rec_f, rec_c = _contabil_fin(raiz, ".//PropriedadesInvest/ReceitasAlugueis")
    res_f, res_c = _contabil_fin(raiz, ".//ResultadoTrimestralLiquido")
    taxa_f, _ = _contabil_fin(raiz, ".//OutrasReceitasDespesas/TaxaAdministracao")
    area = sum(i["area"] or 0 for i in imoveis) or None
    fundo = {
        "doc_id": int(doc_id), "cnpj": cnpj, "trimestre": tri, "n_imoveis": len(imoveis), "area_total": area,
        "receita_aluguel": rec_f, "receita_aluguel_contabil": rec_c, "resultado_trimestre": res_f,
        "resultado_trimestre_contabil": res_c, "rendimentos_declarados": num(_txt(raiz, "RendimentosDeclarados")),
        "payout": num(_txt(raiz, "ResultadoLiquidoDeclarado")), "taxa_adm": taxa_f,
        "venc_12m": soma(_PRAZOS_12), "venc_12_24m": soma(_PRAZOS_24), "venc_24m_mais": venc24_mais,
        "indeterminado": _attr(prazo.find("PrazoIndeterminado")) if prazo is not None else None,
        "idx_igpm": _attr(idx.find("IGPM")) if idx is not None else None,
        "idx_ipca": _attr(idx.find("IPCA")) if idx is not None else None, "idx_outros": outros, "origem": "xml",
    }
    return fundo, imoveis, negocios


# ------------------------------------------------- subscrição de cotas (oferta)
COLS_OFERTAS = ["doc_id", "cnpj", "codigo", "emissao", "ato", "data_aprovacao", "tipo_oferta", "data_corte",
                "preco_emissao", "custo_distribuicao", "preco_subscricao", "fator_proporcao", "qtd_max", "montante",
                "dp_inicio", "dp_fim_b3", "dp_fim_escriturador", "dp_liquidacao", "neg_direito_inicio",
                "neg_direito_fim_b3", "sobras_inicio", "sobras_fim_b3", "sobras_liquidacao", "origem"]


def subscricao_xml(texto: str, doc_id) -> dict:
    """Formulário de Subscrição de Cotas (Estruturado): direito de preferência, preço e prazos."""
    raiz = _xml(texto)
    g = raiz.find(".//DadosGerais")

    def d(caminho):
        el = raiz.find(caminho)
        return data(el.text) if el is not None and el.text else None
    return {
        "doc_id": int(doc_id), "cnpj": cnpj_fmt(_txt(g, "CNPJFundo")),
        "codigo": (_txt(raiz, "CodigoNegociacao") or "").upper(), "emissao": (_txt(g, "NumeroEmissao") or "").strip(),
        "ato": (_txt(g, "AtoAprovacao") or "").strip(), "data_aprovacao": data(_txt(g, "DataAprovacao")),
        "tipo_oferta": (_txt(g, "TipoOferta") or "").strip(), "data_corte": data(_txt(g, "DataCorte")),
        "preco_emissao": num(_txt(g, "PrecoEmissao")), "custo_distribuicao": num(_txt(g, "CustoDistribuicao")),
        "preco_subscricao": num(_txt(g, "PrecoSubscricao")), "fator_proporcao": num(_txt(g, "PercentualSubscricao")),
        "qtd_max": num(_txt(g, "QtdMaxCotasSeremEmitidas")), "montante": num(_txt(g, "MontanteTotal")),
        "dp_inicio": d(".//ExercicioDireitoPreferenciaB3/DtInicioPrazo"),
        "dp_fim_b3": d(".//ExercicioDireitoPreferenciaB3/DtFimPrazo"),
        "dp_fim_escriturador": d(".//ExercicioDireitoPreferenciaEscriturador/DtFimPrazo"),
        "dp_liquidacao": d(".//DireitoPreferencia/DtLiquidacao"),
        "neg_direito_inicio": d(".//ExercicioNegociacaoDireitoB3/DtInicioPrazo"),
        "neg_direito_fim_b3": d(".//ExercicioNegociacaoDireitoB3/DtFimPrazo"),
        "sobras_inicio": d(".//ExercicioSobrasSubscricaoB3/DtInicioPrazo"),
        "sobras_fim_b3": d(".//ExercicioSobrasSubscricaoB3/DtFimPrazo"),
        "sobras_liquidacao": d(".//SobrasSubscricao/DtLiquidacao"), "origem": "xml",
    }


# ------------------------------------------------- avisos e comunicados (PDF)
COLS_AVISOS = ["doc_id", "assunto", "mes_ref", "trecho", "quando", "versao"]
AVISO_VERSAO = "2"            # muda quando o classificador muda: os avisos já lidos são reclassificados
_ASSUNTOS = [  # (assunto, padrão sem acento e minúsculo); o primeiro que casar vence
    ("sem distribuição", r"nao havera (?:a )?(?:distribuicao|pagamento)|nao (?:sera|serao) (?:distribuid|pag)|"
                         r"nao havera (?:a )?divulgacao (?:referente a|de|da) (?:distribuicao|rendimento)|"
                         r"sem distribuicao de rendimentos|nao ocorrera (?:a )?distribuicao|"
                         r"suspen\w+ (?:da |de |temporaria da )?distribuic|nao realizara (?:a )?distribuicao"),
    ("direito de preferência", r"direito de preferencia|subscricao de (?:novas )?cotas|nova emissao de cotas"),
    ("amortização", r"amortizacao"),
    ("desdobramento/grupamento", r"desdobramento|grupamento"),
    ("rendimento", r"distribuicao de rendimentos|rendimentos? (?:no valor|de r\$)|r\$ ?\d+[,.]\d+ por cota"),
    ("assembleia/consulta", r"assembleia|consulta formal"),
    ("taxas/regulamento", r"taxa de administracao|taxa de gestao|regulamento"),
    ("aquisição/venda", r"aquisicao|alienacao|venda do imovel|compra do imovel"),
]


def _mes_no_texto(base_txt: str) -> date | None:
    m = re.search(r"(?:referente|relativ[oa]s?|correspondente)s? (?:ao|a|ao mes de|ao periodo de)?\s*(?:mes de |competencia (?:de )?)?"
                  r"(janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)"
                  r"(?: de|/)\s*(\d{4})", base_txt)
    if not m:
        m = re.search(r"mes de (janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)"
                      r"(?: de|/)\s*(\d{4})", base_txt)
    if m:
        return date(int(m.group(2)), MESES[m.group(1)], 1)
    return None


def classificar_aviso(texto: str, entrega: date | None = None) -> dict:
    """Assunto de um aviso aos cotistas ou comunicado em PDF e, quando houver, o mês a que se refere."""
    plano = re.sub(r"\s+", " ", texto or "")
    if len(re.sub(r"[\W_]+", "", plano)) < 20:        # PDF digitalizado (imagem): não há texto para ler
        return {"assunto": "PDF sem texto", "mes_ref": None, "trecho": ""}
    base_txt = sem_acento(plano).lower()
    assunto = "outros"
    pos = 0
    for nome, padrao in _ASSUNTOS:
        m = re.search(padrao, base_txt)
        if m:
            assunto, pos = nome, m.start()
            break
    mes = _mes_no_texto(base_txt)
    if mes is None and assunto == "sem distribuição" and entrega is not None:
        # sem mês escrito: o aviso do fim do mês se refere ao próprio mês; o do começo, ao anterior
        ref = entrega.replace(day=1)
        mes = ref if entrega.day >= 20 else (ref - __import__("datetime").timedelta(days=1)).replace(day=1)
    ini = max(0, pos - 120)
    trecho = plano[ini:ini + 420].strip()
    return {"assunto": assunto, "mes_ref": mes, "trecho": ("…" if ini else "") + trecho}



# ------------------------------------------------- resumo de relatório gerencial
RESUMO_VERSAO = "4"
TOPICOS = [  # (rótulo, padrão sem acento e minúsculo)
    ("Rendimento", r"distribui|rendiment|dividend|provent|guidance|por cota|\bdy\b|reserva de lucro|resultado acumulado"),
    ("Resultado", r"resultado|receita|lucro|\bnoi\b|\bffo\b|despesa"),
    ("Vacância e locação", r"vacan|ocupac|locac|locad|locatari|inquilin|contrato|renova|revisional|reajuste|\babl\b|"
                           r"desocup|absorc|nova loca"),
    ("Inadimplência", r"inadimpl|atras[oa] no pagamento"),
    ("Vendas e operação", r"vendas? (?:das |nas |de |mesmas )|\bsss\b|\bssr\b|mesmas lojas|fluxo de (?:pessoas|veiculos|"
                          r"visitantes)|estacionamento|faturamento d"),
    ("Aquisições, vendas e obras", r"aquisic|adquiri|alienac|vendemos|concluimos a venda|venda de \d|"
                                   r"venda d[eoa]s? (?:imove|ativo|participac|fracao|"
                                   r"shopping|galpa|edifici|lajes?)|desinvest|compra d|obras?\b|retrofit|expansao|"
                                   r"desenvolviment|entrega d"),
    ("Crédito", r"\bcris?\b|carteira de credito|spread|ipca ?\+|cdi ?\+|\bltv\b|devedor|securitiz|garantia|"
                r"taxa media|duration|alocad|alocac|ativos.alvo|instrumentos de caixa|carteira de cri"),
    ("Cotas e emissões", r"cota patrimonial|valor patrimonial|p ?/ ?vp|liquidez|emissao|cotistas|valor de mercado"),
]
# no empate, o tema mais específico vence o genérico (uma venda com lucro distribuído é "Aquisições, vendas")
_DESEMPATE = ["Aquisições, vendas e obras", "Inadimplência", "Vacância e locação", "Vendas e operação", "Crédito",
              "Cotas e emissões", "Rendimento", "Resultado"]
_PESO = {"Aquisições, vendas e obras": 2.0, "Inadimplência": 2.0, "Vendas e operação": 1.5, "Crédito": 1.2}
_DESCARTE = (r"rentabilidade (?:obtida|passada|divulgada)|nao (?:representa|constitui|e) garantia|leia (?:o|a) "
             r"(?:prospecto|regulamento|lamina)|este (?:material|relatorio) (?:foi|tem|nao)|nao constitui|fundo garantidor|"
             r"ouvidoria|material (?:de divulgacao|publicitario)|informacoes contidas|tributacao|taxa de (?:administracao|"
             r"performance|gestao|escrituracao)|publico.alvo|cep \d|www\.|@|isento de imposto|ganho de capital|"
             r"supervisionad|anbima|cvm n|instrucao|resolucao cvm|declaracoes prospectivas|nao se responsabiliza|"
             r"https?://|youtu|descricao gerada|placa com fundo|pessoas fisicas ligadas|trinta por cento|isencao|isent[oa]s? |"
             r"lei n?[o.º]* ?(?:8\.668|11\.033|14\.754)|imposto de renda|nos termos d|definicao legal|"
             r"disponive(?:l|is) em nosso site|central de resultados|planilha de fundamentos|"
             r"(?:sao|serao) divulgad[oa]s (?:mensal|trimestral|semestral)|pode diferir do resultado|tem como objetivo|"
             r"politica de investimento|podera (?:investir|adquirir|aplicar)|conforme (?:o )?regulamento|"
             r"acesse|clique|inscreva|siga-nos|redes sociais|relacao com investidores|\bri\b|"
             r"para (?:mais informacoes|apuracao|maiores informacoes)|favor verificar|considera-se|"
             r"(?:sao|e) atualizad[oa]s? diariamente|regime contabil de competencia|nesta secao|deste relatorio|"
             r"e calculad[oa] como|indica o valor|contempla (?:as|os) |(?:as|a|os|o) (?:tabelas?|graficos?|quadros?) "
             r"(?:abaixo|a seguir|ao lado)|abaixo apresenta|regulamentacao vigente|devera observar|no minimo 95|"
             r"politica de distribuicao|ordem de pagamento|refere-se a|definid[oa] como|entende-se|significa|"
             r"metodologia|premissas?|meramente|ilustrativ")
_ACAO = (r"\b(?:distribuiu|distribuira|distribuimos|encerrou|encerramos|registrou|registramos|apresentou|cresceu|cresceram|recuou|"
         r"recuaram|aumentou|aumentaram|reduziu|reduzimos|caiu|subiu|concluiu|concluimos|assinou|assinamos|alocou|"
         r"alocamos|investimos|adquirimos|vendemos|recebeu|recebemos|pagou|amortizou|liquidou|renovou|renovamos|"
         r"anunciou|anunciamos|aprovou|iniciou|iniciamos|entregou|desocupou|ocupou|atingiu|manteve|mantivemos|"
         r"elevou|ampliou|captou|emitiu|quitou|reajustou|negociou|firmou|celebrou)\b")
_SIGLAS = {"NOI", "ABL", "SSS", "SSR", "IPCA", "CDI", "CRI", "CRIS", "FII", "FIIS", "IGPM", "LTV", "SELIC", "IFIX", "YOY",
           "YTD", "ESG", "TIR", "PDD", "CEPAC", "LCI", "LCA", "FIDC", "CPR", "CDB", "INCC", "IGP", "DI"}
_MACRO = (r"\bselic\b|copom|ibc-?br|\bpib\b|banco central|federal reserve|\bfed\b|treasur|curva de juros|juros futuros|"
          r"inflacao|ipca (?:de|do|acumulad|em \d)|cenario (?:macro|externo|internacional)|politica monetaria|"
          r"fiscal|ifix|ibovespa|mercado de trabalho|desemprego")


def _titulo(ln: str, atual: list[str], prox: str) -> bool:
    """Linha de título: curta, sem pontuação final, depois de um parágrafo fechado e antes de linha em maiúscula."""
    if len(ln) > 55 or re.search(r"[.!?;:,]$", ln) or not prox[:1].isupper():
        return False
    return not atual or bool(re.search(r"[.!?:;]$", atual[-1]))


def _frases(texto: str) -> list[tuple[int, str]]:
    """Junta as linhas do PDF em parágrafos (tirando títulos) e quebra em frases (posição, frase)."""
    linhas = [ln.strip() for ln in (texto or "").splitlines()]
    blocos, atual = [], []
    for i, ln in enumerate(linhas):
        if not ln:
            if atual:
                blocos.append(" ".join(atual))
                atual = []
            continue
        prox = next((x for x in linhas[i + 1:] if x), "")
        if _titulo(ln, atual, prox):
            if atual:
                blocos.append(" ".join(atual))
                atual = []
            continue
        atual.append(ln)
    if atual:
        blocos.append(" ".join(atual))
    saida, pos = [], 0
    for b in blocos:
        b = re.sub(r"\s+", " ", b).replace(" ,", ",").replace(" .", ".")
        b = re.sub(r"(\w)- (\w)", r"\1\2", b)                         # hifenização de fim de linha
        for f in re.split(r"(?<=[.!?;])\s+(?=[A-ZÁÉÍÓÚÂÊÔÃÕÇ“\"(•–-])", b):
            f = f.strip(" •–-·▪")
            if f:
                saida.append((pos, f))
            pos += len(f) + 1
    return saida


_INICIO = re.compile(r"\b(?:Ao (?:fim|final|término|termino) d[eoa]s?|No m[eê]s|Neste m[eê]s|Durante o m[eê]s|No trimestre|"
                     r"Em (?:janeiro|fevereiro|março|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|"
                     r"dezembro)|O Fundo|O FII|A carteira|A gestão|A gestora|Concluímos|Encerramos|Seguimos|Mantivemos)\b")


def _sem_cabecalho(frase: str) -> str:
    """Tira o texto de cabeçalho/tabela que o PDF gruda antes da frase ("Gestor não há Taxa de performance ... Ao fim de
    novembro, o Fundo ..."): corta até o início típico de frase quando o que vem antes não parece prosa."""
    m = _INICIO.search(frase, 15)
    if not m:
        return frase
    antes = frase[:m.start()].split()
    minusc = sum(1 for p in antes if p[:1].islower() and len(p) >= 3)
    if not antes or minusc / len(antes) < 0.5 or not re.search(r"[.!?;:]$", " ".join(antes)):
        return frase[m.start():]
    return frase


def _boa(frase: str) -> bool:
    palavras = frase.split()
    if not (9 <= len(palavras) <= 90) or len(frase) > 600:
        return False
    if sum(1 for p in palavras if re.search(r"\d", p)) / len(palavras) > 0.28:   # cartões de números do infográfico
        return False
    caixa_alta = [p.strip(".,;:()") for p in palavras if len(p.strip(".,;:()")) >= 4 and p.strip(".,;:()").isupper()
                  and p.strip(".,;:()").isalpha() and sem_acento(p.strip(".,;:()")).upper() not in _SIGLAS]
    if len(caixa_alta) >= 2:
        return False
    if sum(1 for p in palavras if p[:1].islower() and len(p) >= 3) / len(palavras) < 0.35:
        return False
    alfa = sum(1 for p in palavras if re.fullmatch(r"[^\W\d_][^\W_]*[.,;:)]?", p))
    if alfa / len(palavras) < 0.6:                                     # tabela, números soltos
        return False
    if sum(1 for c in frase if c.isupper()) > 0.5 * sum(1 for c in frase if c.isalpha()):
        return False
    return letras_soltas(" ".join([frase] * 4)) < 0.15


def resumir(texto: str, max_itens: int = 7) -> list[tuple[str, str]]:
    """Resumo extrativo: as frases mais informativas do relatório por tema (sem IA generativa)."""
    frases = _frases(texto)
    if not frases:
        return []
    total = max(1, frases[-1][0])
    candidatas = []
    for pos, f in frases:
        f = _sem_cabecalho(f)
        if not _boa(f):
            continue
        base = sem_acento(f).lower()
        if re.search(_DESCARTE, base):
            continue
        contagem = {rot: len(re.findall(padrao, base)) * _PESO.get(rot, 1.0) for rot, padrao in TOPICOS}
        if not any(contagem.values()):
            continue
        topico = max(TOPICOS, key=lambda t: (contagem[t[0]], -_DESEMPATE.index(t[0])))[0]
        pontos = sum(2 + min(n, 3) for n in contagem.values() if n)
        if re.search(r"\d+[,.]?\d*\s?%|r\$\s?\d", base):
            pontos += 2
        if re.search(r"\b(?:no mes|em (?:janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|"
                     r"dezembro)|neste (?:mes|trimestre)|no trimestre|no periodo)\b", base):
            pontos += 1
        tem_numero = bool(re.search(r"\d", f))
        tem_acao = bool(re.search(_ACAO, base))
        if not (tem_numero or tem_acao):                               # definição ou texto fixo: fica de fora
            continue
        if tem_acao:
            pontos += 2                                                # o que aconteceu no mês, não descrição fixa
        if re.search(_MACRO, base):
            pontos -= 4
        pontos += 3 * (1 - pos / total)                                # comentário do gestor costuma vir antes
        if len(f) > 380:
            pontos -= 1
        candidatas.append((pontos, pos, topico, f))
    escolhidas, vistos = [], []
    ordem = {rot: i for i, (rot, _) in enumerate(TOPICOS)}

    def parecida(f):
        a = set(sem_acento(f).lower().split())
        return any(len(a & b) / max(1, len(a | b)) > 0.55 for b in vistos)
    for rot, _ in TOPICOS:                                             # a melhor de cada tema
        melhores = sorted((c for c in candidatas if c[2] == rot and c[0] >= 4), reverse=True)
        for c in melhores[:1]:
            if not parecida(c[3]):
                escolhidas.append(c)
                vistos.append(set(sem_acento(c[3]).lower().split()))
    for c in sorted(candidatas, reverse=True):                         # completa com as mais fortes
        if len(escolhidas) >= max_itens:
            break
        if c[0] >= 6 and c not in escolhidas and not parecida(c[3]):
            escolhidas.append(c)
            vistos.append(set(sem_acento(c[3]).lower().split()))
    escolhidas = sorted(escolhidas[:max_itens], key=lambda c: (ordem[c[2]], c[1]))
    return [(c[2], (c[3][:420].rsplit(" ", 1)[0] + "…") if len(c[3]) > 420 else c[3]) for c in escolhidas]


_NUM = r"(\d{1,3}(?:\.\d{3})*(?:,\d+)?|\d+(?:[.,]\d+)?)"
NUMEROS = [  # (rótulo, padrão sobre o texto sem acento e minúsculo, formato)
    ("Rendimento por cota", r"(?:rendimento|distribui\w*|dividendo|provento)[^.%]{0,90}?r\$ ?" + _NUM + r" ?(?:/|por) ?cota", "R$ {}"),
    ("Dividend yield", r"(?:dividend yield|\bdy\b)[^.%]{0,70}?" + _NUM + r" ?%", "{}%"),
    ("Guidance", r"guidance[^.]{0,140}?r\$ ?" + _NUM + r"(?:[^.]{0,25}?r\$ ?" + _NUM + r")?", "R$ {}"),
    ("Vacância física", r"vacancia fisica[^.%]{0,70}?" + _NUM + r" ?%", "{}%"),
    ("Vacância financeira", r"vacancia financeira[^.%]{0,70}?" + _NUM + r" ?%", "{}%"),
    ("Vacância", r"vacancia(?! fisica| financeira)[^.%]{0,70}?" + _NUM + r" ?%", "{}%"),
    ("Ocupação", r"(?:taxa de )?ocupacao[^.%]{0,70}?" + _NUM + r" ?%", "{}%"),
    ("Inadimplência", r"inadimplencia[^.%]{0,70}?" + _NUM + r" ?%", "{}%"),
    ("Resultado por cota", r"resultado[^.%]{0,70}?r\$ ?" + _NUM + r" ?(?:/|por) ?cota", "R$ {}"),
    ("Reserva acumulada", r"(?:reserva|resultado acumulado|resultado nao distribuido)[^.%]{0,80}?r\$ ?" + _NUM +
     r" ?(?:/|por) ?cota", "R$ {}"),
    ("LTV médio", r"\bltv\b[^.%]{0,60}?" + _NUM + r" ?%", "{}%"),
]


def numeros(texto: str) -> dict:
    """Números citados no relatório (o primeiro de cada tipo, que costuma ser o do mês)."""
    plano = re.sub(r"\s+", " ", texto or "")
    base = sem_acento(plano).lower()
    achados = {}
    for rot, padrao, fmt in NUMEROS:
        m = re.search(padrao, base)
        if not m:
            continue
        if rot == "Vacância" and ("Vacância física" in achados or "Vacância financeira" in achados):
            continue
        vals = [g for g in m.groups() if g]
        if rot == "Guidance" and len(vals) == 2:
            achados[rot] = f"R$ {vals[0]} a R$ {vals[1]}"
        else:
            achados[rot] = fmt.format(vals[0])
    return achados
