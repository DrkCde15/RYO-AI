"""
RYO MCP Server - Model Context Protocol implementation.

Exposes RYO capabilities as MCP tools.
Run with: python3 -m mcp.server mcps.server
"""

import functools
import inspect
import os
from typing import Optional

# MCP SDK v1: FastMCP. MCP SDK v2: MCPServer (mesmo uso para @tool()/run()).
try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    from mcp.server.mcpserver import MCPServer as FastMCP

mcp = FastMCP("RYO")


def _mcp_token() -> str | None:
    return os.getenv("RYO_MCP_TOKEN") or os.getenv("API_TOKEN") or None


def resolve_mcp_user(requested: str | None = None) -> str:
    """Resolve o usuario real da chamada MCP.

    O parametro `username` enviado pelo cliente nunca é confiavel: ele é
    ignorado quando ha token configurado. Sem token, o modo anonimo so é
    permitido explicitamente via MCP_ALLOW_ANONYMOUS (desenvolvimento local).
    """
    token = _mcp_token()
    if token:
        from memory import get_usuario_ativo, verificar_token

        username = verificar_token(token)
        if not username:
            raise PermissionError("Token MCP inválido ou expirado")
        return get_usuario_ativo(token) or username

    if os.getenv("MCP_ALLOW_ANONYMOUS", "").strip().lower() in {
        "1", "true", "yes", "sim", "on",
    }:
        return requested or "MCP"

    raise PermissionError(
        "Servidor MCP exige RYO_MCP_TOKEN (JWT do usuario). "
        "Para desenvolvimento local, defina MCP_ALLOW_ANONYMOUS=true."
    )


def _require(username: str, resource: str, action: str) -> None:
    from modules.permissions.rbac import user_has_permission

    if not user_has_permission(username, resource, action):
        raise PermissionError(
            f"Permissão negada: {action} em {resource} para '{username}'"
        )


def authenticated_tool():
    """Decorator que injeta o usuario autenticado em toda ferramenta MCP."""

    def decorator(func):
        assinatura = inspect.signature(func)

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            if "username" not in assinatura.parameters:
                # Ferramentas sem usuario ainda exigem autenticacao na chamada.
                resolve_mcp_user()
                return func(*args, **kwargs)

            ligado = assinatura.bind_partial(*args, **kwargs)
            ligado.arguments["username"] = resolve_mcp_user(
                ligado.arguments.get("username")
            )
            return func(*ligado.args, **ligado.kwargs)

        return mcp.tool()(wrapper)

    return decorator


# ═══════════════════════════════════════════════════════════════
#  AGENDA
# ═══════════════════════════════════════════════════════════════

@authenticated_tool()
def list_agenda(username: str = "MCP") -> str:
    """Lista todas as tarefas da agenda do usuario."""
    from commands.agenda import listar_agenda
    return listar_agenda(username)


@authenticated_tool()
def agenda_hoje(username: str = "MCP") -> str:
    """Mostra as tarefas da agenda agendadas para hoje."""
    from commands.agenda import agenda_hoje
    return agenda_hoje(username)


@authenticated_tool()
def adicionar_tarefa(tarefa: str, data: str, hora: Optional[str] = None, username: str = "MCP") -> str:
    """Adiciona uma nova tarefa na agenda.

    Args:
        tarefa: Descricao da tarefa.
        data: Data no formato DD/MM/AAAA.
        hora: Horario opcional no formato HH:MM.
        username: Nome do usuario.
    """
    from commands.agenda import adicionar_tarefa
    return adicionar_tarefa(tarefa, data, hora, username)


@authenticated_tool()
def marcar_tarefa_concluida(termo: str, username: str = "MCP") -> str:
    """Marca uma tarefa como concluida pelo numero ou nome.

    Args:
        termo: Numero da tarefa na lista (1-based) ou parte do nome.
        username: Nome do usuario.
    """
    from commands.agenda import marcar_como_concluida
    if marcar_como_concluida(termo, username):
        return f"Tarefa '{termo}' marcada como concluida."
    return f"Tarefa '{termo}' nao encontrada."


@authenticated_tool()
def remover_tarefa(termo: str, username: str = "MCP") -> str:
    """Remove uma tarefa da agenda pelo numero ou nome.

    Args:
        termo: Numero da tarefa (1-based) ou parte do nome.
        username: Nome do usuario.
    """
    from commands.agenda import remover_tarefa
    if remover_tarefa(termo, username):
        return f"Tarefa '{termo}' removida."
    return f"Falha ao remover tarefa '{termo}'."


@authenticated_tool()
def limpar_agenda(username: str = "MCP") -> str:
    """Remove todas as tarefas da agenda do usuario."""
    from commands.agenda import limpar_agenda_completa
    return limpar_agenda_completa(username)


# ═══════════════════════════════════════════════════════════════
#  SISTEMA
# ═══════════════════════════════════════════════════════════════

@authenticated_tool()
def check_time() -> str:
    """Retorna a hora atual."""
    from datetime import datetime
    return f"Agora sao {datetime.now().strftime('%H:%M')}"


@authenticated_tool()
def check_date() -> str:
    """Retorna a data atual."""
    from datetime import datetime
    return f"Hoje e dia {datetime.now().strftime('%d/%m/%Y')}"


@authenticated_tool()
def limpar_lixo_sistema() -> str:
    """Limpa arquivos temporarios do sistema (TEMP do usuario e do Windows)."""
    from commands.system_utils import limpar_lixo
    return limpar_lixo(None, "MCP")


@authenticated_tool()
def iniciar_gravacao_tela() -> str:
    """Inicia a gravacao da tela do computador."""
    from commands.system_utils import iniciar_gravacao_sistema
    return iniciar_gravacao_sistema()


@authenticated_tool()
def parar_gravacao_tela() -> str:
    """Para a gravacao da tela e salva o arquivo GIF."""
    from commands.system_utils import parar_gravacao_sistema
    return parar_gravacao_sistema()


# ═══════════════════════════════════════════════════════════════
#  ARQUIVOS
# ═══════════════════════════════════════════════════════════════

@authenticated_tool()
def listar_arquivos(extension: Optional[str] = None, folder: str = "Documentos") -> str:
    """Lista arquivos em uma pasta do usuario.

    Args:
        extension: Filtro opcional de extensao (ex: py, txt, pdf).
        folder: Nome da pasta (Documentos, Downloads, Desktop, Imagens).
    """
    from commands.files import listar_arquivos as _listar

    class Match:
        lastindex = 2 if extension else 1
        def group(self, index=0):
            if index == 1: return extension or ""
            if index == 2: return folder
            return ""
    return _listar(Match(), "MCP")


@authenticated_tool()
def ler_arquivo(filename: str, username: Optional[str] = None) -> str:
    """Le o conteudo de um arquivo da pasta Documentos.

    Args:
        filename: Nome do arquivo (ex: notas.txt, relatorio.pdf).
    """
    _require(username, "files", "read")
    from commands.files import buscar_arquivo_por_nome, ler_pdf, ler_docx, ler_txt, ler_csv, ler_json, ler_excel, ler_pptx, ler_codigo
    from pathlib import Path

    arquivo = buscar_arquivo_por_nome(filename)
    if not arquivo:
        return f"Arquivo '{filename}' nao encontrado na pasta Documentos."

    suf = arquivo.suffix.lower()
    leitores = {
        ".txt": ler_txt, ".md": ler_txt,
        ".pdf": ler_pdf,
        ".docx": ler_docx,
        ".csv": ler_csv,
        ".json": ler_json,
        ".xlsx": ler_excel, ".xls": ler_excel,
        ".pptx": ler_pptx,
    }
    leitor = leitores.get(suf)
    if leitor:
        return leitor(arquivo)
    if suf in {".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".c", ".cpp", ".go", ".rs", ".rb", ".php", ".html", ".css", ".sql", ".yaml", ".yml", ".toml", ".xml", ".sh", ".ps1"}:
        return ler_codigo(arquivo) or "Arquivo vazio ou ilegivel."
    return f"Formato '{suf}' nao suportado para leitura direta."


@authenticated_tool()
def abrir_pasta(nome_pasta: str) -> str:
    """Abre uma pasta do usuario no Explorer.

    Args:
        nome_pasta: Nome da pasta (Documentos, Downloads, Desktop, etc).
    """
    from commands.files import abrir_pasta as _abrir
    return _abrir(nome_pasta, "MCP")


# ═══════════════════════════════════════════════════════════════
#  WEB / MIDIA
# ═══════════════════════════════════════════════════════════════

@authenticated_tool()
def abrir_site(site: str) -> str:
    """Abre um site no navegador padrao.

    Args:
        site: Nome ou URL do site (ex: google, youtube, https://...).
    """
    from commands.media import abrir_site as _abrir
    return _abrir(site, "MCP")


@authenticated_tool()
def tocar_musica(query: str) -> str:
    """Toca uma musica ou video no YouTube.

    Args:
        query: Nome da musica, video ou artista.
    """
    from commands.media import tocar_musica_pywhatkit
    return tocar_musica_pywhatkit(query, "MCP")


@authenticated_tool()
def pesquisar_google(query: str) -> str:
    """Pesquisa um termo no Google via navegador padrao.

    Args:
        query: Termo a ser pesquisado.
    """
    from commands.software import pesquisar_no_navegador
    return pesquisar_no_navegador(query, username="MCP")


@authenticated_tool()
def baixar_video_youtube(url: str) -> str:
    """Baixa um video do YouTube.

    Args:
        url: URL do video do YouTube.
    """
    from commands.media import baixar_video_youtube
    return baixar_video_youtube(url, "MCP")


@authenticated_tool()
def baixar_audio_youtube(url: str) -> str:
    """Baixa apenas o audio de um video do YouTube em MP3.

    Args:
        url: URL do video do YouTube.
    """
    from commands.media import baixar_audio_youtube
    return baixar_audio_youtube(url, "MCP")


@authenticated_tool()
def analisar_site(url: str, username: str = "MCP") -> str:
    """Extrai e resume o conteudo de um site usando IA.

    Args:
        url: URL completa do site a ser analisado.
        username: Nome do usuario.
    """
    from commands.ai_analysis import analisar_site
    return analisar_site(url, username)


# ═══════════════════════════════════════════════════════════════
#  SOFTWARE
# ═══════════════════════════════════════════════════════════════

@authenticated_tool()
def listar_aplicativos() -> str:
    """Lista os aplicativos instalados no Windows."""
    from commands.software import listar_aplicativos_winapps
    return listar_aplicativos_winapps(None, "MCP")


@authenticated_tool()
def abrir_aplicativo(nome: str) -> str:
    """Abre um aplicativo instalado no Windows.

    Args:
        nome: Nome do aplicativo (ex: Brave, Chrome, Code, Spotify).
    """
    from commands.software import abrir_aplicativo_winapps
    return abrir_aplicativo_winapps(nome, "MCP")


@authenticated_tool()
def pesquisar_web(query: str, browser: Optional[str] = None, anonymous: bool = False) -> str:
    """Pesquisa no Google usando um navegador especifico.

    Args:
        query: Termo a ser pesquisado.
        browser: Navegador (brave, chrome, edge, firefox, opera).
        anonymous: Se True, abre em guia anonima/incognito.
    """
    from commands.software import pesquisar_no_navegador
    return pesquisar_no_navegador(query, browser, anonymous, "MCP")


# ═══════════════════════════════════════════════════════════════
#  COMUNICACAO
# ═══════════════════════════════════════════════════════════════

@authenticated_tool()
def enviar_email(destinatario: str, assunto: str, corpo: str, username: str = "MCP") -> str:
    """Envia um e-mail via SMTP Gmail.

    Args:
        destinatario: Endereco de e-mail do destinatario.
        assunto: Assunto do e-mail.
        corpo: Corpo da mensagem.
        username: Nome do usuario para credenciais salvas.
    """
    _require(username, "tools", "use")
    from commands.communication import enviar_email

    class Match:
        def group(self, i=0): return ""
    return enviar_email(Match(), username)


@authenticated_tool()
def enviar_whatsapp(numero: str, mensagem: str, username: Optional[str] = None) -> str:
    """Envia uma mensagem via WhatsApp Web usando Playwright.

    Args:
        numero: Numero com codigo do pais (ex: +5511999999999).
        mensagem: Texto da mensagem a ser enviada.
    """
    _require(username, "tools", "use")
    from commands.communication import enviar_whatsapp
    # A funcao legada extrai `numero` e `mensagem` do texto via IA;
    # enviamos ambos para que a extracao tenha os dados necessarios.
    return enviar_whatsapp(f"{numero} {mensagem}", username=username)


# ═══════════════════════════════════════════════════════════════
#  GITHUB
# ═══════════════════════════════════════════════════════════════

@authenticated_tool()
def github_list_repos(username: str = "MCP") -> str:
    """Lista os repositorios do GitHub do usuario autenticado.

    Args:
        username: Nome do usuario RYO para buscar token salvo.
    """
    from commands.software import pesquisar_no_navegador

    _require(username, "integrations", "github")
    token, _ = _get_integration_token(username, "github")
    if not token:
        return "GitHub nao configurado. Configure o token via API."
    from integrations.github.client import GitHubClient
    client = GitHubClient(token=token)
    repos = client.list_repos()
    lines = [f"{r['full_name']} ({r['language'] or '?'}) - {r['url']}" for r in repos[:15]]
    return "Repositorios GitHub:\n" + "\n".join(lines) if lines else "Nenhum repositorio encontrado."


@authenticated_tool()
def github_list_commits(repo: str, branch: str = "main", username: str = "MCP") -> str:
    """Lista commits recentes de um repositorio GitHub.

    Args:
        repo: Nome completo do repositorio (ex: owner/repo).
        branch: Branch (padrao: main).
        username: Nome do usuario RYO.
    """
    _require(username, "integrations", "github")
    token, _ = _get_integration_token(username, "github")
    if not token:
        return "GitHub nao configurado."
    from integrations.github.client import GitHubClient
    client = GitHubClient(token=token)
    commits = client.list_commits(repo, branch=branch)
    lines = [f"{c['sha']} - {c['message'][:60]} ({c['author']})" for c in commits[:10]]
    return f"Commits de {repo} ({branch}):\n" + "\n".join(lines) if lines else "Nenhum commit encontrado."


@authenticated_tool()
def github_list_pulls(repo: str, state: str = "open", username: str = "MCP") -> str:
    """Lista Pull Requests de um repositorio GitHub.

    Args:
        repo: Nome completo do repositorio (ex: owner/repo).
        state: Estado (open, closed, all).
        username: Nome do usuario RYO.
    """
    _require(username, "integrations", "github")
    token, _ = _get_integration_token(username, "github")
    if not token:
        return "GitHub nao configurado."
    from integrations.github.client import GitHubClient
    client = GitHubClient(token=token)
    prs = client.list_pull_requests(repo, state=state)
    lines = [f"#{pr['number']} - {pr['title']} ({pr['author']})" for pr in prs[:10]]
    return f"Pull Requests de {repo} ({state}):\n" + "\n".join(lines) if lines else "Nenhum PR encontrado."


@authenticated_tool()
def github_get_diff(repo: str, pr_number: int, username: str = "MCP") -> str:
    """Mostra resumo das alteracoes de um Pull Request no GitHub.

    Args:
        repo: Nome completo do repositorio (ex: owner/repo).
        pr_number: Numero do Pull Request.
        username: Nome do usuario RYO.
    """
    _require(username, "integrations", "github")
    token, _ = _get_integration_token(username, "github")
    if not token:
        return "GitHub nao configurado."
    from integrations.github.client import GitHubClient
    client = GitHubClient(token=token)
    return client.get_diff_summary(repo, pr_number)


# ═══════════════════════════════════════════════════════════════
#  GITLAB
# ═══════════════════════════════════════════════════════════════

@authenticated_tool()
def gitlab_list_projects(username: str = "MCP") -> str:
    """Lista os projetos do GitLab do usuario autenticado.

    Args:
        username: Nome do usuario RYO.
    """
    _require(username, "integrations", "gitlab")
    token, url = _get_integration_token(username, "gitlab")
    if not token:
        return "GitLab nao configurado."
    from integrations.gitlab.client import GitLabClient
    client = GitLabClient(token=token, url=url or "https://gitlab.com")
    projects = client.list_projects()
    lines = [f"{p['path_with_namespace']} - {p['url']}" for p in projects[:15]]
    return "Projetos GitLab:\n" + "\n".join(lines) if lines else "Nenhum projeto encontrado."


@authenticated_tool()
def gitlab_list_commits(project_id: int, branch: str = "main", username: str = "MCP") -> str:
    """Lista commits recentes de um projeto GitLab.

    Args:
        project_id: ID numerico do projeto GitLab.
        branch: Branch (padrao: main).
        username: Nome do usuario RYO.
    """
    _require(username, "integrations", "gitlab")
    token, url = _get_integration_token(username, "gitlab")
    if not token:
        return "GitLab nao configurado."
    from integrations.gitlab.client import GitLabClient
    client = GitLabClient(token=token, url=url or "https://gitlab.com")
    commits = client.list_commits(project_id, branch=branch)
    lines = [f"{c['sha']} - {c['message'][:60]} ({c['author']})" for c in commits[:10]]
    return f"Commits do projeto {project_id} ({branch}):\n" + "\n".join(lines) if lines else "Nenhum commit encontrado."


@authenticated_tool()
def gitlab_list_merges(project_id: int, state: str = "opened", username: str = "MCP") -> str:
    """Lista Merge Requests de um projeto GitLab.

    Args:
        project_id: ID numerico do projeto GitLab.
        state: Estado (opened, closed, merged, all).
        username: Nome do usuario RYO.
    """
    _require(username, "integrations", "gitlab")
    token, url = _get_integration_token(username, "gitlab")
    if not token:
        return "GitLab nao configurado."
    from integrations.gitlab.client import GitLabClient
    client = GitLabClient(token=token, url=url or "https://gitlab.com")
    mrs = client.list_merge_requests(project_id, state=state)
    lines = [f"!{mr['iid']} - {mr['title']} ({mr['author']})" for mr in mrs[:10]]
    return f"Merge Requests do projeto {project_id} ({state}):\n" + "\n".join(lines) if lines else "Nenhum MR encontrado."


# ═══════════════════════════════════════════════════════════════
#  CODIGO SEGURO (SANDBOX)
# ═══════════════════════════════════════════════════════════════

@authenticated_tool()
def executar_codigo(linguagem: str, codigo: str, username: Optional[str] = None) -> str:
    """Executa codigo em ambiente isolado (Docker se disponivel, senao local).

    Linguagens suportadas: python, javascript, typescript, go, rust, ruby, php.

    Args:
        linguagem: Linguagem de programacao (python, javascript, etc).
        codigo: Codigo fonte completo a ser executado.
    """
    _require(username, "agent", "execute")
    from modules.sandbox import executar_codigo as _executar
    result = _executar(linguagem, codigo)
    modo = result.get("mode", "local")
    return (
        f"Execucao ({modo}):\n"
        f"Status: {'OK' if result['success'] else 'FALHA'}\n"
        f"Duracao: {result['duration']}s\n"
        f"--- Saida ---\n{result['output'][:5000]}"
    )


# ═══════════════════════════════════════════════════════════════
#  RAG - BUSCA SEMANTICA
# ═══════════════════════════════════════════════════════════════

@authenticated_tool()
def rag_search(query: str, n_results: int = 5, username: Optional[str] = None) -> str:
    """Busca documentos indexados usando busca semantica (RAG).

    Args:
        query: Termo de busca.
        n_results: Numero de resultados (padrao: 5).
        username: Nome do usuario para filtrar por departamento.
    """
    _require(username, "rag", "search")
    from modules.rag.search import SemanticSearch
    searcher = SemanticSearch()
    results = searcher.search(query, n_results=n_results, username=username)
    if not results:
        return "Nenhum resultado encontrado para a busca."
    parts = []
    for r in results:
        source = r["metadata"].get("filename", "desconhecido")
        score = r.get("score", 0)
        parts.append(f"[Fonte: {source} | Score: {score:.2f}]\n{r['content'][:500]}")
    return "\n\n---\n\n".join(parts)


@authenticated_tool()
def listar_templates(username: str = "MCP") -> str:
    """Lista templates de documentos disponiveis para o perfil do usuario.

    Args:
        username: Nome do usuario.
    """
    _require(username, "documents", "generate")
    from modules.documents.template_engine import listar_templates as _listar
    templates = _listar(username)
    if not templates:
        return "Nenhum template disponivel para seu perfil."
    lines = [f"  {t['id']}: {t['name']} - {t['description']}" for t in templates]
    return "Templates disponiveis:\n" + "\n".join(lines)


@authenticated_tool()
def gerar_documento(template_id: str, valores: dict, formato: str = "docx", username: str = "MCP", filename: Optional[str] = None) -> str:
    """Gera um documento a partir de um template.

    Args:
        template_id: ID do template (ex: marketing_release, rh_oferta).
        valores: Dicionario com valores para os placeholders do template.
        formato: Formato (docx, pdf, pptx). Padrao: docx.
        username: Nome do usuario.
        filename: Nome opcional do arquivo de saida.
    """
    _require(username, "documents", "generate")
    from modules.documents.template_engine import gerar_documento_de_template
    try:
        path = gerar_documento_de_template(
            template_id=template_id,
            valores=valores,
            username=username,
            formato=formato,
            filename=filename,
        )
        return f"Documento gerado: {path}"
    except ValueError as e:
        return f"Erro: {e}"
    except Exception as e:
        return f"Erro ao gerar documento: {e}"


# ═══════════════════════════════════════════════════════════════
#  ANALISE DE CODIGO
# ═══════════════════════════════════════════════════════════════

@authenticated_tool()
def analisar_codigo(file: str, run_tools: bool = True, username: str = "MCP") -> str:
    """Analise detalhada de codigo-fonte com IA e linters.

    Args:
        file: Nome do arquivo de codigo na pasta Documentos.
        run_tools: Se deve executar linters (ruff, mypy, pytest, eslint).
        username: Nome do usuario.
    """
    _require(username, "tools", "use")
    from commands.files import CODE_EXTENSIONS, LINGUAGENS_POR_EXTENSAO, ler_codigo, buscar_arquivo_por_nome, _analisar_com_powershell

    arquivo = buscar_arquivo_por_nome(file)
    if not arquivo:
        return f"Arquivo '{file}' nao encontrado na pasta Documentos."

    sufixo = arquivo.suffix.lower()
    if sufixo not in CODE_EXTENSIONS:
        return f"'{sufixo}' nao e um formato de codigo reconhecido."

    conteudo = ler_codigo(arquivo)
    if not conteudo or not conteudo.strip():
        return "Arquivo vazio ou ilegivel."

    linguagem = LINGUAGENS_POR_EXTENSAO.get(sufixo, "codigo")
    linhas = conteudo.count("\n") + 1

    from ai_service import gerar_resposta_ia

    prompt = (
        f"Analise este codigo {linguagem} em detalhes:\n"
        f"Caminho: {arquivo}\n"
        f"Linhas: {linhas}\n\n"
        f"```{linguagem.lower()}\n{conteudo[:10000]}\n```\n\n"
        "Forneca:\n"
        "1. Proposito do codigo\n"
        "2. Problemas ou bugs encontrados\n"
        "3. Sugestoes de melhoria\n"
        "4. Boas praticas\n"
        "5. Complexidade ciclomatica aparente"
    )
    if len(conteudo) > 10000:
        prompt += (f"\n\n[O arquivo tem {linhas} linhas. Mostrei as primeiras ~10000 chars.]")

    analysis = gerar_resposta_ia(prompt, None, username)

    try:
        from modules.code_analysis import salvar_analise
        salvar_analise(
            username=username,
            filename=arquivo.name,
            file_path=str(arquivo),
            language=linguagem,
            lines=linhas,
            analysis=analysis,
        )
    except Exception:
        pass

    return analysis


@authenticated_tool()
def historico_analises(analysis_id: Optional[str] = None, username: str = "MCP") -> str:
    """Mostra o historico de analises de codigo realizadas.

    Args:
        analysis_id: ID opcional para ver detalhes de uma analise especifica.
        username: Nome do usuario.
    """
    from modules.code_analysis import listar_analises, obter_analise

    if analysis_id:
        item = obter_analise(analysis_id)
        if not item:
            return f"Analise '{analysis_id}' nao encontrada."
        return f"Analise de {item['filename']} ({item['language']}, {item['lines']} linhas):\n\n{item['analysis'][:3000]}"

    analises = listar_analises(username=username, limit=10)
    if not analises:
        return "Nenhuma analise de codigo encontrada no historico."
    lines = [
        f"  {a['id'][:8]} | {a['filename']:20s} | {a['language']:12s} | {a['lines']:3d} linhas | {a['created_at']}"
        for a in analises
    ]
    return "Historico de analises:\n" + "\n".join(lines)


# ═══════════════════════════════════════════════════════════════
#  INTEGRACAO (CHAT COM IA)
# ═══════════════════════════════════════════════════════════════

@authenticated_tool()
def chat(mensagem: str, username: str = "MCP") -> str:
    """Envia uma mensagem para a IA do RYO e retorna a resposta.

    Args:
        mensagem: Texto da mensagem para o assistente.
        username: Nome do usuario.
    """
    _require(username, "chat", "send")
    from memory import criar_sessao
    from ai_service import gerar_resposta_ia

    token = _mcp_token() or ""
    session_id = criar_sessao(username, token)
    # gerar_resposta_ia ja persiste usuario e assistente quando session_id
    # e informado — nao duplicar a mensagem do usuario aqui.
    return gerar_resposta_ia(mensagem, session_id, username)


# ═══════════════════════════════════════════════════════════════
#  UTILITARIOS INTERNOS
# ═══════════════════════════════════════════════════════════════

def _get_integration_token(username: str, service: str):
    """Recupera token de integracao (GitHub/GitLab) do banco."""
    from database.sqlite.connection import get_connection, release_connection
    from memory import revelar_senha_smtp

    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT token_secret, url FROM integrations WHERE username=? AND service=? AND is_active=1",
            (username, service),
        ).fetchone()
        if not row:
            return None, None
        token = revelar_senha_smtp(row["token_secret"])
        return token, row["url"]
    finally:
        release_connection(conn)


# ═══════════════════════════════════════════════════════════════
#  ENTRYPOINT
# ═══════════════════════════════════════════════════════════════

def main():
    transport = os.getenv("MCP_TRANSPORT", "stdio").strip().lower()
    if transport in {"sse", "streamable-http"}:
        # No SDK v2 as variaveis MCP_* / .env nao sao lidas automaticamente.
        porta = int(os.getenv("MCP_PORT") or os.getenv("PORT") or "8321")
        try:
            mcp.run(transport=transport, port=porta)
        except TypeError:
            # SDK v1 antigo: porta pode vir apenas das variaveis do servidor.
            mcp.run(transport=transport)
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
