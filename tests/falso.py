"""Clube FII e Fundos.NET (modo certificados) simulados, nos formatos reais dos sites."""
from __future__ import annotations

import io
import json
from datetime import datetime, timedelta
from urllib.parse import urlparse

HOJE = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)

# emissões: id no Fundos.NET, nome (termina com o ISIN da 1ª série), séries (IF, ISIN, classe, nº)
EMISSOES = [
    {"id": 27375, "sec": "VERTCIASEC", "emissao": "177", "lastro": "CCB",
     "texto": "VERTCIASEC CRI Emissão:177 Série(s):1 (+1) Diversificado 07/2026 BRVERTCRIEC4",
     "series": [("26G3806750", "BRVERTCRIEC4", "Sênior", "1"), ("26G3806752", "BRVERTCRIED2", "Subordinada", "2")]},
    {"id": 30001, "sec": "OPEA", "emissao": "229", "lastro": "Contrato de locação",
     "texto": "OPEA CRI Emissão:229 Série:2 LOGISTICA ATLAS 03/2024 BRRBRACRIN72",
     "series": [("24C1976344", "BRRBRACRIN72", "Única", "2")]},
    {"id": 12585, "sec": "ISEC", "emissao": "177", "lastro": "Contrato de locação",   # mesma emissão, outra sec.
     "texto": "ISEC CRI Emissão:177 Série(s):1 (+1) ESTR Torre Corp 06/2024 BRIMWLCRIK08",
     "series": [("24F0000001", "BRIMWLCRIK08", "Única", "1"), ("24F0000002", "BRIMWLCRIK16", "Única", "2")]},
    # emissão 1 com centenas de séries: a 505 está no certificado "Série(s):503 (+3)", que traz o ISIN da 503
    {"id": 5811, "sec": "FORTE CAP", "emissao": "1", "lastro": "Loteamento",
     "texto": "FORTE CAP CRI Emissão:1 Série(s):503 (+3) Búzios Beach 02/2021 BRFSECCRIDM2",
     "series": [("21B0656300", "BRFSECCRIDM2", "Sênior", "503"), ("21B0656307", "BRFSECCRIDO8", "Sênior", "505")]},
    {"id": 5836, "sec": "FORTE CAP", "emissao": "1", "lastro": "Loteamento",     # vizinho: não pode ser escolhido
     "texto": "FORTE CAP CRI Emissão:1 Série(s):507 (+7) Quatto Atlantis 02/2021 BRFSECCRIDQ3",
     "series": [("21B0700001", "BRFSECCRIDQ3", "Sênior", "507")]},
]
SEM_FUNDOSNET = ("25A0000009", "BRXXXXCRI004")      # está no Clube FII mas não no Fundos.NET


def mes_atras(m: int) -> datetime:
    a, mes = HOJE.year, HOJE.month - m
    while mes <= 0:
        a, mes = a - 1, mes + 12
    return HOJE.replace(year=a, month=mes, day=1)


def pdf(linhas: list[str]) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    y = 800
    for ln in linhas:
        c.drawString(40, y, ln)
        y -= 16
    c.save()
    return buf.getvalue()


# Como cada securitizadora preenche VlrCertificadosPorClasse (visto nos informes reais):
#   VERT e Forte: valor TOTAL da série; OPEA e RB: valor UNITÁRIO (PU).
POR_PU = {"OPEA", "RBCAPITALRES"}


def informe_xml(e: dict, comp: datetime, k: int, inadimplente: bool = False, passivo: float | None = None) -> str:
    venc = 2_500_000.0 if inadimplente else 15_000.0
    series_dg, series_ds = "", ""
    soma = 0.0
    for n, (cod, isin, classe, num) in enumerate(e["series"]):
        saldo = 100_000_000.0 * (1 - 0.01 * k) / (n + 1)
        qtd = 100000 // (n + 1)
        soma += saldo
        vlr = saldo / qtd if e["sec"] in POR_PU else saldo
        series_dg += (f"<Serie><Classe>{classe}</Classe><NumeroSerie>{num}</NumeroSerie><TipoOferta>Profissionais"
                      f"</TipoOferta><CodigoNegociacaoMercadoSec>{cod}</CodigoNegociacaoMercadoSec><CodigoISIN>{isin}"
                      f"</CodigoISIN><DataVencimento>2031-05-20</DataVencimento><Situacao>"
                      f"{'Inadimplente' if inadimplente else 'Adimplente'}</Situacao><VlrTotalIntegralizado>"
                      f"{100_000_000.0 / (n + 1):.2f}</VlrTotalIntegralizado><TaxaJuros>CDI + 1,50%</TaxaJuros>"
                      "<PeriodicidadePagtoRemunAmort>Mensal</PeriodicidadePagtoRemunAmort></Serie>")
        series_ds += (f"<Serie><Classe>{classe}</Classe><NumeroSerie>{num}</NumeroSerie><QtdCertificadosPorClasse>"
                      f"{qtd}</QtdCertificadosPorClasse><VlrCertificadosPorClasse>{vlr:.2f}"
                      f"</VlrCertificadosPorClasse><RendimentosDistribuidosPeriodo>{saldo * 0.011:.2f}"
                      f"</RendimentosDistribuidosPeriodo><AmortizacoesRealizadasPeriodo>{saldo * 0.01:.2f}"
                      f"</AmortizacoesRealizadasPeriodo><RentabilidadePeriodo>0.0118</RentabilidadePeriodo>"
                      f"<ClassificacaoRiscoAtual xsi:nil=\"true\"/><IndiceSubordinacaoMinimo>0.16"
                      f"</IndiceSubordinacaoMinimo><IndiceSubordinacaoDataBase>{0.12 if inadimplente else 0.18}"
                      "</IndiceSubordinacaoDataBase></Serie>")
    return (f'<?xml version="1.0" ?><InformeMensalCRI xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f"<DadosGerais><Competencia>{comp:%Y-%m-%d}</Competencia><CompanhiaEmissora>{e['sec']} Sec"
            f"</CompanhiaEmissora><CNPJCompanhia>25005683000109</CNPJCompanhia><AgenteFiduciario>Oliveira Trust"
            f"</AgenteFiduciario><Emissao><NumeroEmissao>{e['emissao']}</NumeroEmissao><NomeEmissao>"
            f"{e['emissao']}ª emissão</NomeEmissao><CodigoIdentificacao>{e['series'][0][1]}</CodigoIdentificacao>"
            f"<QuantidadeSeries>{len(e['series'])}</QuantidadeSeries><DataEmissao>2024-03-01</DataEmissao>"
            f"</Emissao><TipoLastro>Título de Dívida</TipoLastro><DetalhamentoLastro>{e['lastro']}"
            f"</DetalhamentoLastro><Series>{series_dg}</Series><Sobrecolateralizacao>0,00</Sobrecolateralizacao>"
            f"</DadosGerais><DetalhesSeries><Series>{series_ds}</Series><totalVlrCertificados>150000000.00"
            f"</totalVlrCertificados><totalRendimentosDistribuidos>1650000.00</totalRendimentosDistribuidos>"
            f"<totalAmortizacoesRealizadas>1500000.00</totalAmortizacoesRealizadas></DetalhesSeries>"
            f"<Ativo><CreditosTotais><CreditosAVencerSemParcelasAtrasadas>140000000.00"
            f"</CreditosAVencerSemParcelasAtrasadas><CreditosAVencerComParcelasAtrasadas>5000000.00"
            f"</CreditosAVencerComParcelasAtrasadas><CreditosVencidosNaoPagos>{venc:.2f}</CreditosVencidosNaoPagos>"
            f"</CreditosTotais><ProvisaoRecuperacaoCreditos>600000.00</ProvisaoRecuperacaoCreditos>"
            f"<CaixaEquivalentes><TitulosPublicosFederais>0.00</TitulosPublicosFederais><Outros>12000000.00"
            f"</Outros></CaixaEquivalentes></Ativo><InfoCreditos><VlrTotalParcelasAtraso>5000000.00"
            f"</VlrTotalParcelasAtraso><Concentracao>Concentrado</Concentracao><VencidosNaoPagos>"
            f"<Entre1e30Dias>{venc * 0.5:.2f}</Entre1e30Dias><Entre31e60Dias>{venc * 0.2:.2f}</Entre31e60Dias>"
            f"<Entre61e90Dias>0.00</Entre61e90Dias><Entre91e120Dias>{venc * 0.3:.2f}</Entre91e120Dias>"
            f"<Entre121e150Dias>0.00</Entre121e150Dias><Entre151e180Dias>0.00</Entre151e180Dias>"
            f"<Entre181e360Dias>0.00</Entre181e360Dias><Acima361Dias>0.00</Acima361Dias></VencidosNaoPagos>"
            f"</InfoCreditos><Passivo><VlrAtualizadoEmissao>{passivo if passivo is not None else soma:.2f}"
            f"</VlrAtualizadoEmissao></Passivo></InformeMensalCRI>")


ADITAMENTO_ANTIGO = [
    "PRIMEIRO ADITAMENTO AO TERMO DE SECURITIZACAO DE CREDITOS IMOBILIARIOS",
    "CONSIDERANDO QUE os Titulares dos CRI aprovaram, em Assembleia Especial realizada em 05 de janeiro de 2025,",
    "a prorrogacao da Data de Vencimento e a alteracao da Remuneracao;",
    "RESOLVEM as Partes celebrar o presente Aditamento, nos seguintes termos:",
    "CLAUSULA PRIMEIRA - DAS ALTERACOES",
    "1.1. A Clausula 6.1 do Termo de Securitizacao passa a vigorar com a seguinte redacao:",
    "6.1. Os CRI farao jus a juros remuneratorios correspondentes a 100% da Taxa DI, acrescida de spread de 4,50% ao ano.",
    "1.2. A Data de Vencimento dos CRI passa a ser 15 de julho de 2031.",
    "1.3. O Anexo II (Cronograma de Pagamentos) e substituido pelo Anexo II deste Aditamento.",
    "CLAUSULA SEGUNDA - DAS RATIFICACOES",
    "2.1. Ficam ratificadas todas as demais clausulas do Termo de Securitizacao que nao foram alteradas.",
]
ADITAMENTO_RECENTE = [
    "SEGUNDO ADITAMENTO AO TERMO DE SECURITIZACAO",
    "CONSIDERANDO QUE a Devedora solicitou a substituicao do imovel dado em garantia;",
    "CLAUSULA PRIMEIRA - DO OBJETO",
    "1.1. Fica alterada a Clausula 8.2 do Termo para excluir o Imovel Matricula 1.234 e incluir o Imovel Matricula 5.678",
    "na Alienacao Fiduciaria de Imovel, mantida a Razao Minima de Garantia de 130%.",
    "1.2. O Fundo de Reserva passa a ser de R$ 2.000.000,00.",
    "CLAUSULA SEGUNDA - DAS RATIFICACOES",
    "2.1. Permanecem inalteradas as demais disposicoes do Termo.",
]


class Universo:
    def __init__(self):
        self.docs: list[dict] = []
        self.conteudo: dict[int, tuple[str, bytes]] = {}
        self._id = 2_000_000
        for e in EMISSOES:
            for k in range(1, 9):                       # 8 informes mensais (2 ficam fora dos 6 meses)
                comp = mes_atras(k)
                ent = comp + timedelta(days=44)
                if ent > HOJE:
                    ent = HOJE - timedelta(hours=k)
                self.add(e, "Informes Periódicos", "Informe Mensal de CRI", "", comp.strftime("%m/%Y"), ent,
                         ("xml", informe_xml(e, comp, k, inadimplente=(e["id"] == 30001 and k == 1)).encode()))
            self.add(e, "Termo de Securitização", "", "", "01/03/2024", HOJE - timedelta(days=400),
                     ("pdf", pdf(["Termo de securitizacao"])))
            self.add(e, "Aviso aos Investidores", "", "", HOJE.strftime("%d/%m/%Y"), HOJE - timedelta(days=20),
                     ("pdf", pdf(["Aviso aos investidores", "Informamos o pagamento de juros e amortizacao",
                                  "programada da serie, conforme o termo de securitizacao."])))
            self.add(e, "Assembleia especial de investidores", "AGE", "Edital de Convocação",
                     (HOJE + timedelta(days=10)).strftime("%d/%m/%Y 10:00"), HOJE - timedelta(days=5),
                     ("pdf", pdf(["EDITAL DE CONVOCACAO", "ORDEM DO DIA:",
                                  "(i) aprovar a renuncia (waiver) ao vencimento antecipado da CCB;",
                                  "(ii) autorizar o agente fiduciario a praticar os atos necessarios."])))
        e = EMISSOES[0]                                  # aditamentos: um antigo (fora dos 6 meses) e um recente
        self.add(e, "Aditamento de Termo de Securitização", "", "", "10/01/2025", HOJE - timedelta(days=700),
                 ("pdf", pdf(ADITAMENTO_ANTIGO)))
        self.add(e, "Aditamento de Termo de Securitização", "", "", HOJE.strftime("%d/%m/%Y"), HOJE - timedelta(days=30),
                 ("pdf", pdf(ADITAMENTO_RECENTE)))
        e = EMISSOES[1]
        self.add(e, "Fato Relevante", "", "", HOJE.strftime("%d/%m/%Y"), HOJE - timedelta(days=2),
                 ("pdf", pdf(["FATO RELEVANTE", "A securitizadora informa o nao pagamento da parcela devida",
                              "pela devedora, configurando evento de inadimplemento."])), alta=True)

    def add(self, e, categoria, tipo, especie, ref, entrega: datetime, conteudo, alta=False):
        self._id += 1
        d = {"id": self._id, "descricaoFundo": e["texto"], "categoriaDocumento": categoria,
             "tipoDocumento": tipo, "especieDocumento": especie, "dataReferencia": ref,
             "dataEntrega": entrega.strftime("%d/%m/%Y %H:%M"), "descricaoStatus": "Ativo", "versao": 1,
             "altaPrioridade": alta, "_id_cert": e["id"], "_ent": entrega}
        self.docs.append(d)
        self.conteudo[self._id] = conteudo
        self.docs.sort(key=lambda x: x["_ent"], reverse=True)
        return d


class Resposta:
    def __init__(self, status=200, corpo=b"", url=""):
        self.status_code = status
        self.content = corpo if isinstance(corpo, bytes) else corpo.encode("utf-8")
        self.encoding = "utf-8"
        self.url = url

    @property
    def text(self):
        return self.content.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.text)


def _ent(t: str) -> str:
    """Como o Clube FII serve o título: acentos como entidades (Emiss&#xE3;o)."""
    return "".join(c if ord(c) < 128 else f"&#x{ord(c):X};" for c in t)


def pagina_clube(cod: str, isin: str, emissao: str, serie: str) -> str:
    return (f"<html><head><title>{_ent(f'{cod} - Informações do CRI - Emissão {emissao}, Série {serie} | Clube FII')}"
            f"</title>"
            f'<meta name="description" content="CRI {cod}, emissão {emissao}, série {serie}, ISIN: {isin} - '
            f'Informações do Certificado de Recebíveis"></head><body><li>ISIN</li><li>{isin}</li></body></html>')


class SessaoFalsa:
    """Substitui requests.Session para os dois sites. `falhas`: {'clube': True} derruba o Clube FII."""

    def __init__(self, universo: Universo | None = None, falhas: dict | None = None):
        self.u = universo or Universo()
        self.falhas = falhas or {}
        self.headers = {}
        self.chamadas: list[str] = []

    def get(self, url, params=None, timeout=None, allow_redirects=True):
        import requests
        params = {k: str(v) for k, v in (params or {}).items()}
        p = urlparse(url)
        if "clubefii" in p.netloc:
            self.chamadas.append("clube")
            if self.falhas.get("clube"):
                raise requests.ConnectionError("Clube FII fora do ar (simulado)")
            cod = p.path.rstrip("/").rsplit("/", 1)[-1]
            for e in EMISSOES:
                for c, isin, _, num in e["series"]:
                    if c == cod:
                        return Resposta(200, pagina_clube(c, isin, e["emissao"], num), f"{url}/isin-{isin}")
            if cod == SEM_FUNDOSNET[0]:
                return Resposta(200, pagina_clube(cod, SEM_FUNDOSNET[1], "9", "1"), f"{url}/isin-{SEM_FUNDOSNET[1]}")
            if cod == "20I0941573":            # página existe, mas sem ISIN (como no site)
                return Resposta(200, "<html><head><title>20I0941573 - CRI | Clube FII</title></head><body>"
                                     "<li>ISIN</li><li>-</li></body></html>", url)
            if cod == "CRA025000MJ":           # código de CRA também abre no Clube FII
                return Resposta(200, pagina_clube(cod, "BRECOACRAI74", "25", "1"), f"{url}/isin-BRECOACRAI74")
            return Resposta(404, "<html><title>Clube FII</title><body>Página não encontrada</body></html>", url)
        caminho = p.path.rsplit("/", 1)[-1]
        self.chamadas.append(caminho)
        if caminho == "abrirGerenciadorDocumentosCVM":
            return Resposta(200, "<html>ok</html>")
        if caminho == "listarFundos":
            termo = params.get("term", "")
            res = [{"id": e["id"], "text": e["texto"], "disabled": False} for e in EMISSOES
                   if params.get("paraCerts") == "true" and termo and termo in e["texto"] + " "]
            pag, por = int(params.get("page", 1)), 2          # páginas pequenas para exercitar a paginação
            return Resposta(200, json.dumps({"results": res[(pag - 1) * por:pag * por], "more": len(res) > pag * por}))
        if caminho == "pesquisarGerenciadorDocumentosDados":
            docs = self.u.docs if params.get("paginaCertificados") == "true" else []
            if params.get("idFundo"):
                docs = [d for d in docs if str(d["_id_cert"]) == params["idFundo"]]
            cats = {"19": "Aditamento de Termo de Securitização"}
            if params.get("idCategoriaDocumento"):
                docs = [d for d in docs if d["categoriaDocumento"] == cats.get(str(params["idCategoriaDocumento"]))]
            ini, n = int(params.get("s", 0)), int(params.get("l", 200))
            lote = [{k: v for k, v in d.items() if not k.startswith("_")} for d in docs[ini:ini + n]]
            return Resposta(200, json.dumps({"data": lote, "recordsTotal": len(docs)}))
        if caminho in ("downloadDocumento", "exibirDocumento"):
            tipo, corpo = self.u.conteudo.get(int(params.get("id", 0)), ("", b""))
            if not corpo:
                return Resposta(404, "não encontrado")
            return Resposta(200, corpo)
        return Resposta(404, "?")
