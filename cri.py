"""Leitura dos documentos de CRI do Fundos.NET: informe mensal estruturado (XML) e avisos/fatos em PDF."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import leitores as L

COLS_INFORME = [
    "doc_id", "versao", "competencia", "codigo_if", "isin", "emissora", "cnpj_emissora", "agente_fiduciario",
    "custodiante", "emissao", "nome_emissao", "qtd_series", "data_emissao", "tipo_lastro", "lastro", "revolvencia",
    "classe", "serie", "tipo_oferta", "vencimento", "situacao", "valor_integralizado", "taxa", "periodicidade",
    "qtd_certificados", "saldo", "pu", "rendimentos", "amortizacoes", "rentabilidade", "rating", "subord_minima",
    "subord_atual", "sobrecolateral", "concentracao",
    # emissão inteira (todas as séries)
    "emissao_saldo", "emissao_rendimentos", "emissao_amortizacoes", "cred_vencer_em_dia", "cred_vencer_com_atraso",
    "cred_vencidos", "pdd", "caixa", "parcelas_em_atraso", "venc_1_30", "venc_31_60", "venc_61_90", "venc_91_180",
    "venc_181_360", "venc_360_mais", "inadimplencia", "inadimplencia_90", "cobertura",
    "vlr_informado", "base_valor", "subordinacao", "consistencia",
]


def _loc(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _filho(no, *caminho):
    """Primeiro descendente por caminho de nomes locais (ignora namespace)."""
    atual = no
    for nome in caminho:
        if atual is None:
            return None
        atual = next((c for c in atual if _loc(c.tag) == nome), None)
    return atual


def _lista(no) -> list:
    return list(no) if no is not None else []


def _txt(no, *caminho) -> str:
    n = _filho(no, *caminho)
    return (n.text or "").strip() if n is not None and n.text else ""


def _num(v) -> float | None:
    v = (v or "").strip()
    if not v:
        return None
    if "," in v and "." in v:
        v = v.replace(".", "").replace(",", ".")
    elif "," in v:
        v = v.replace(",", ".")
    try:
        return float(v)
    except ValueError:
        return None


def _soma(no, nomes) -> float:
    return sum(_num(_txt(no, n)) or 0.0 for n in nomes)


def informe_cri_xml(xml: str, doc_id, versao=1) -> list[dict]:
    """Uma linha por série do informe mensal de CRI (o informe é da emissão inteira).
    A linha junta as características da série (DadosGerais/Series) com os números do mês (DetalhesSeries) e os
    números da carteira de créditos da emissão (Ativo, InfoCreditos)."""
    raiz = ET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
    dg = _filho(raiz, "DadosGerais")
    ds = _filho(raiz, "DetalhesSeries")
    ativo = _filho(raiz, "Ativo")
    info = _filho(raiz, "InfoCreditos")
    emis = _filho(dg, "Emissao")
    cred = _filho(ativo, "CreditosTotais")
    venc = _filho(info, "VencidosNaoPagos")
    a_vencer_dia = _num(_txt(cred, "CreditosAVencerSemParcelasAtrasadas")) or 0.0
    a_vencer_atr = _num(_txt(cred, "CreditosAVencerComParcelasAtrasadas")) or 0.0
    vencidos = _num(_txt(cred, "CreditosVencidosNaoPagos")) or 0.0
    total_cred = a_vencer_dia + a_vencer_atr + vencidos
    v = {k: _num(_txt(venc, k)) or 0.0 for k in ("Entre1e30Dias", "Entre31e60Dias", "Entre61e90Dias",
                                                     "Entre91e120Dias", "Entre121e150Dias", "Entre151e180Dias",
                                                     "Entre181e360Dias", "Acima361Dias")} if venc is not None else {}
    venc_total = max(sum(v.values()) if v else 0.0, vencidos)
    total_cred = a_vencer_dia + a_vencer_atr + venc_total        # a vencer + vencidos (as faixas são os vencidos)
    venc_90 = sum(v.get(k, 0.0) for k in ("Entre91e120Dias", "Entre121e150Dias", "Entre151e180Dias",
                                           "Entre181e360Dias", "Acima361Dias"))
    caixa = _soma(_filho(ativo, "CaixaEquivalentes"), ("TitulosPublicosFederais", "CotasFILiquidezDiaria",
                                                         "OperacoesCompromissadas", "Outros")) if ativo is not None else 0.0
    saldo_emissao = _num(_txt(ds, "totalVlrCertificados"))
    comum = {
        "doc_id": str(doc_id), "versao": versao,
        "competencia": _txt(dg, "Competencia")[:10],
        "emissora": _txt(dg, "CompanhiaEmissora"), "cnpj_emissora": L.cnpj_fmt(_txt(dg, "CNPJCompanhia")),
        "agente_fiduciario": _txt(dg, "AgenteFiduciario"), "custodiante": _txt(dg, "CustodianteRegistradora"),
        "emissao": _txt(emis, "NumeroEmissao"), "nome_emissao": _txt(emis, "NomeEmissao"),
        "qtd_series": _txt(emis, "QuantidadeSeries"), "data_emissao": _txt(emis, "DataEmissao")[:10],
        "tipo_lastro": _txt(dg, "TipoLastro"), "lastro": _txt(dg, "DetalhamentoLastro"),
        "revolvencia": _txt(dg, "Revolvencia"), "sobrecolateral": _num(_txt(dg, "Sobrecolateralizacao")),
        "concentracao": _txt(info, "Concentracao"),
        "emissao_saldo": saldo_emissao,
        "emissao_rendimentos": _num(_txt(ds, "totalRendimentosDistribuidos")),
        "emissao_amortizacoes": _num(_txt(ds, "totalAmortizacoesRealizadas")),
        "cred_vencer_em_dia": a_vencer_dia, "cred_vencer_com_atraso": a_vencer_atr, "cred_vencidos": vencidos,
        "pdd": _num(_txt(ativo, "ProvisaoRecuperacaoCreditos")), "caixa": caixa,
        "parcelas_em_atraso": _num(_txt(info, "VlrTotalParcelasAtraso")),
        "venc_1_30": v.get("Entre1e30Dias"), "venc_31_60": v.get("Entre31e60Dias"),
        "venc_61_90": v.get("Entre61e90Dias"),
        "venc_91_180": (v.get("Entre91e120Dias", 0) + v.get("Entre121e150Dias", 0) + v.get("Entre151e180Dias", 0))
        if v else None,
        "venc_181_360": v.get("Entre181e360Dias"), "venc_360_mais": v.get("Acima361Dias"),
        # % da carteira de créditos vencida e não paga (e só a parte vencida há mais de 90 dias)
        "inadimplencia": (venc_total / total_cred) if total_cred else None,
        "inadimplencia_90": (venc_90 / total_cred) if total_cred else None,
    }
    detalhes = {}
    for s in _lista(_filho(ds, "Series")):
        detalhes[(_txt(s, "Classe"), _txt(s, "NumeroSerie"))] = s
    linhas = []
    for s in _lista(_filho(dg, "Series")):
        chave = (_txt(s, "Classe"), _txt(s, "NumeroSerie"))
        d = detalhes.get(chave)
        if d is None:   # alguns informes numeram diferente: tenta só pelo número
            d = next((x for (c, n), x in detalhes.items() if n == chave[1]), None)
        qtd = _num(_txt(d, "QtdCertificadosPorClasse")) if d is not None else None
        vlr = _num(_txt(d, "VlrCertificadosPorClasse")) if d is not None else None
        linhas.append({**comum,
                       "codigo_if": _txt(s, "CodigoNegociacaoMercadoSec").upper(),
                       "isin": _txt(s, "CodigoISIN").upper(),
                       "classe": chave[0], "serie": chave[1], "tipo_oferta": _txt(s, "TipoOferta"),
                       "vencimento": _txt(s, "DataVencimento")[:10], "situacao": _txt(s, "Situacao"),
                       "valor_integralizado": _num(_txt(s, "VlrTotalIntegralizado")),
                       "taxa": _txt(s, "TaxaJuros"), "periodicidade": _txt(s, "PeriodicidadePagtoRemunAmort"),
                       "qtd_certificados": qtd, "vlr_informado": vlr,
                       "rendimentos": _num(_txt(d, "RendimentosDistribuidosPeriodo")) if d is not None else None,
                       "amortizacoes": _num(_txt(d, "AmortizacoesRealizadasPeriodo")) if d is not None else None,
                       "rentabilidade": _num(_txt(d, "RentabilidadePeriodo")) if d is not None else None,
                       "rating": _txt(d, "ClassificacaoRiscoAtual") if d is not None else "",
                       "subord_minima": _num(_txt(d, "IndiceSubordinacaoMinimo")) if d is not None else None,
                       "subord_atual": _num(_txt(d, "IndiceSubordinacaoDataBase")) if d is not None else None})
    _saldos(linhas, _num(_txt(_filho(raiz, "Passivo"), "VlrAtualizadoEmissao")), total_cred + caixa)
    return linhas


ORDEM_CLASSE = {"sênior": 0, "senior": 0, "mezanino": 1, "subordinada": 2, "júnior": 2, "junior": 2}


def _perto(a, b, fator=2.0) -> bool:
    return bool(a) and bool(b) and 1 / fator <= a / b <= fator


def _saldos(linhas: list[dict], vlr_emissao: float | None, ativos: float):
    """Saldo e PU de cada série, subordinação calculada e cobertura.

    O campo VlrCertificadosPorClasse não é preenchido do mesmo jeito por todas as securitizadoras: umas põem o
    valor TOTAL da série (VERT, Forte), outras o valor UNITÁRIO (OPEA, RB). Decide pela emissão: o que somado bate
    com o valor atualizado da emissão (passivo). Sem essa referência, compara com o valor integralizado da série.

    Subordinação calculada = saldo das classes abaixo da série ÷ saldo de todas as séries (o campo "índice de
    subordinação" do informe também varia: há quem informe a participação da série no total)."""
    soma_total = sum(l["vlr_informado"] or 0 for l in linhas)
    soma_pu = sum((l["vlr_informado"] or 0) * (l["qtd_certificados"] or 0) for l in linhas)
    modo = "total" if _perto(soma_total, vlr_emissao) else ("PU" if _perto(soma_pu, vlr_emissao) else "")
    for l in linhas:
        v, q = l["vlr_informado"], l["qtd_certificados"]
        m = modo
        if not m and v:
            ref = l["valor_integralizado"]
            if ref and q:
                import math
                m = "PU" if abs(math.log((v * q) / ref)) < abs(math.log(v / ref)) else "total"
            else:
                m = "PU" if q and v < 50_000 else "total"
        if not v or not q:
            saldo, pu = (0.0 if (v == 0 or q == 0) else None), None
        elif m == "PU":
            saldo, pu = v * q, v
        else:
            saldo, pu = v, v / q
        l.update(saldo=saldo, pu=pu, base_valor=m)
    total = sum(l["saldo"] or 0 for l in linhas)
    conhecidos = all(l["saldo"] is not None for l in linhas)
    consist = ""
    if total and ativos and not (0.1 <= ativos / total <= 10):
        consist = (f"valores do informe não fecham: certificados {total:,.0f} × créditos e caixa {ativos:,.0f}"
                   .replace(",", "."))
    for l in linhas:
        r = ORDEM_CLASSE.get((l["classe"] or "").strip().lower(), 0)
        abaixo = sum(x["saldo"] or 0 for x in linhas if ORDEM_CLASSE.get((x["classe"] or "").strip().lower(), 0) > r)
        l["subordinacao"] = (abaixo / total) if (total and conhecidos and not consist) else None
        l["cobertura"] = (ativos / total) if (total and not consist) else None
        l["consistencia"] = consist
        l["emissao_saldo"] = total or l.get("emissao_saldo")


# versão da leitura do informe: mudou a regra de saldo/PU/subordinação -> relê os informes já guardados
INFORME_VERSAO = "2"


# ------------------------------------------------------------------ aditamentos ao termo de securitização (PDF)
ADITAMENTO_VERSAO = "0"
TEMAS_ADITAMENTO = [
    ("remuneração", r"remunera[çc][ãa]o|juros remunerat|taxa de juros|spread|sobretaxa|IPCA\s*\+|CDI\s*\+|taxa DI"),
    ("vencimento e prazo", r"data de vencimento|prazo de vencimento|prorroga"),
    ("amortização e cronograma", r"amortiza[çc][ãa]o|cronograma|tabela de pagamento|anexo .{0,20}fluxo|car[êe]ncia"),
    ("garantias", r"garantia|aliena[çc][ãa]o fiduci|cess[ãa]o fiduci|fian[çc]a|aval|hipoteca|penhor"),
    ("fundo de reserva / despesas", r"fundo de reserva|fundo de despesas|fundo de obras|fundo de liquidez"),
    ("índices e covenants", r"raz[ãa]o (m[íi]nima )?de garantia|[íi]ndice de cobertura|covenant|[íi]ndice financeiro|LTV"),
    ("vencimento antecipado", r"vencimento antecipado|resgate antecipado|amortiza[çc][ãa]o extraordin"),
    ("lastro e créditos", r"cr[ée]ditos imobili[áa]rios|lastro|CCI|c[ée]dula de cr[ée]dito|devedor"),
    ("prestadores", r"agente fiduci[áa]rio|custodiante|escriturador|servicer|substitui[çc][ãa]o d[oa]"),
    ("valor e quantidade", r"valor total da emiss[ãa]o|quantidade de cri|valor nominal unit|integraliza"),
    ("séries", r"s[ée]rie"),
]


def resumir_aditamento(texto: str) -> dict:
    """Primeira versão: temas tocados e frases que dizem o que muda."""
    t = " ".join((texto or "").split())
    if len(t) < 200:
        return {"assuntos": "PDF sem texto", "resumo": "", "alteracoes": ""}
    corpo = t[:40000]
    assuntos = [n for n, rx in TEMAS_ADITAMENTO if re.search(rx, corpo, re.I)]
    frases = re.split(r"(?<=[.;])\s+(?=[A-Z(])", corpo)
    mud = [f for f in frases if re.search(r"passa(m)? a vigorar|fica(m)? alterad|alterar|inclus[ãa]o|exclus[ãa]o|"
                                          r"substitui|aprovad|prorroga", f, re.I) and 40 < len(f) < 600]
    return {"assuntos": "; ".join(assuntos[:6]), "resumo": " • ".join(mud[:4])[:1500], "alteracoes": ""}


# ------------------------------------------------------------------ avisos, fatos e comunicados (PDF)
AVISO_VERSAO = "1"
ASSUNTOS = [  # na ordem de prioridade: o primeiro que casar é o assunto
    ("vencimento antecipado", r"vencimento antecipado|declarac\w* de vencimento|resgate antecipado obrigat"),
    ("inadimplência", r"inadimpl|evento de default|nao pagamento|nao realizou o pagamento|atraso no pagamento"
                      r"|recuperac\w* judicial|recuperac\w* extrajudicial|falencia"),
    ("assembleia", r"assembleia|convocac|consulta formal|deliberac"),
    ("pagamento extraordinário", r"amortizac\w* extraordinari|resgate antecipad|pre-?pagamento|amortizac\w* antecipad"),
    ("waiver / anuência", r"waiver|renuncia|anuencia|perdao"),
    ("rating", r"\brating\b|classificac\w* de risco|agencia classificadora"),
    ("substituição de prestador", r"substituic\w* d[oa] (agente|custodiante|servicer|administrador|securitizadora)"),
    ("pagamento", r"pagamento de (juros|remunerac|amortizac)|evento de pagamento|pu de|preco unitario"),
    ("aditamento", r"aditamento"),
]


def classificar(texto: str) -> tuple[str, str]:
    """(assunto, trecho) de um aviso/fato/comunicado de CRI."""
    if not texto or len(re.sub(r"\W", "", texto)) < 20:
        return "PDF sem texto", ""
    base = L.sem_acento(texto).lower()
    for assunto, rx in ASSUNTOS:
        m = re.search(rx, base)
        if m:
            ini = max(0, m.start() - 160)
            trecho = re.sub(r"\s+", " ", texto[ini:m.end() + 260]).strip()
            return assunto, ("…" if ini else "") + trecho + "…"
    return "outros", re.sub(r"\s+", " ", texto[:300]).strip() + "…"


ALERTA = {"vencimento antecipado", "inadimplência", "waiver / anuência"}
