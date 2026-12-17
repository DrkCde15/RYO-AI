"""Garante que imports nao exigem bibliotecas de desktop/Windows."""

from __future__ import annotations


def test_import_da_cli_e_das_ferramentas():
    import commands
    import tools

    assert callable(commands.processar_comando)
    assert len(tools.TOOLS) == 30
    assert "analyse_code" in tools.TOOLS


def test_import_do_entrypoint():
    import main

    assert callable(main.main)


def test_dependencias_opcionais_falham_com_mensagem_clara():
    from optional_deps import MissingDependency

    ausente = MissingDependency("winapps", "Disponivel apenas no Windows")
    try:
        ausente.list_installed()
    except RuntimeError as erro:
        assert "winapps" in str(erro)
    else:
        raise AssertionError("MissingDependency deveria levantar RuntimeError")
