import aditamento as A
import falso


def _r(linhas):
    return A.resumir("\n".join(linhas))


def test_aditamento_por_assembleia():
    r = _r(falso.ADITAMENTO_ANTIGO)
    assert r["ordinal"] == "1º aditamento"
    assert r["aprovacao"] == "aprovado em assembleia de 05/01/2025"
    assert "Data de Vencimento" in r["motivo"]
    assert "15 de julho de 2031" in r["alteracoes"]
    assert "Substitui o Anexo II" in r["alteracoes"]
    assert r["assuntos"].startswith("remuneração; vencimento e prazo")
    assert r["relevante"] == "1"


def test_aditamento_de_garantia():
    r = _r(falso.ADITAMENTO_RECENTE)
    assert r["ordinal"] == "2º aditamento"
    assert "substituicao do imovel" in r["motivo"]
    assert "R$ 2.000.000,00" in r["alteracoes"]
    assert "garantias" in r["assuntos"]


def test_aditamento_formal_sem_assembleia():
    r = A.resumir(
        "QUARTO ADITAMENTO AO TERMO DE SECURITIZAÇÃO\nDocument signed at 01/01/2025 by Fulano. To validate visit x y z https://a.b\n"
        "CONSIDERANDO QUE: (i) em 10 de janeiro de 2024, as Partes celebraram o Termo de Securitização; (ii) as Partes "
        "desejam aditar o Termo de Securitização para corrigir erro formal na indicação dos dados da Conta Fundo de Reserva; "
        "(iii) o presente Aditamento independe de prévia deliberação da assembleia, nos termos do artigo 25 da Resolução CVM 60; "
        "Resolvem as Partes celebrar o presente Aditamento. 1. OBJETO 1.1. Por meio do presente Aditamento, as Partes resolvem "
        "alterar o termo definido “Conta Centralizadora Operacional 1”, que passará a vigorar com a seguinte redação: "
        "“Conta Centralizadora Operacional 1”: a conta corrente nº 1234-5. 2. RATIFICAÇÃO 2.1. Ficam ratificadas as demais "
        "cláusulas. " + "texto " * 60)
    assert r["aprovacao"] == "sem assembleia"
    assert r["motivo"].startswith("Corrigir erro formal")
    assert r["alteracoes"] == "Altera o termo definido “Conta Centralizadora Operacional 1”"
    assert r["relevante"] == "0"


def test_texto_vazio():
    assert A.resumir("")["resumo"] == "PDF sem texto legível"
