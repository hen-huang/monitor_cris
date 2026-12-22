import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import ui  # noqa: E402


def test_script_das_tabelas_sem_tag_no_texto():
    """O st.html descarta o <script> se o texto dele tiver algo como "<t" (sanitização do navegador)."""
    corpo = ui._JS_TABELAS.replace("<script>", "").replace("</script>", "")
    assert not re.findall(r"<[/\w]", corpo)


def test_filtros_refeitos_quando_a_tabela_muda():
    assert "tb.dataset.ok === assin" in ui._JS_TABELAS
