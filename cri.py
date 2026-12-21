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
    venc_total = sum(v.values()) if v else vencidos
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
        # créditos + caixa sobre o saldo dos certificados (acima de 1 = lastro cobre a dívida)
        "cobertura": ((total_cred + caixa) / saldo_emissao) if saldo_emissao else None,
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
        saldo = _num(_txt(d, "VlrCertificadosPorClasse")) if d is not None else None
        linhas.append({**comum,
                       "codigo_if": _txt(s, "CodigoNegociacaoMercadoSec").upper(),
                       "isin": _txt(s, "CodigoISIN").upper(),
                       "classe": chave[0], "serie": chave[1], "tipo_oferta": _txt(s, "TipoOferta"),
                       "vencimento": _txt(s, "DataVencimento")[:10], "situacao": _txt(s, "Situacao"),
                       "valor_integralizado": _num(_txt(s, "VlrTotalIntegralizado")),
                       "taxa": _txt(s, "TaxaJuros"), "periodicidade": _txt(s, "PeriodicidadePagtoRemunAmort"),
                       "qtd_certificados": qtd, "saldo": saldo, "pu": (saldo / qtd) if saldo and qtd else None,
                       "rendimentos": _num(_txt(d, "RendimentosDistribuidosPeriodo")) if d is not None else None,
                       "amortizacoes": _num(_txt(d, "AmortizacoesRealizadasPeriodo")) if d is not None else None,
                       "rentabilidade": _num(_txt(d, "RentabilidadePeriodo")) if d is not None else None,
                       "rating": _txt(d, "ClassificacaoRiscoAtual") if d is not None else "",
                       "subord_minima": _num(_txt(d, "IndiceSubordinacaoMinimo")) if d is not None else None,
                       "subord_atual": _num(_txt(d, "IndiceSubordinacaoDataBase")) if d is not None else None})
    return linhas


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
