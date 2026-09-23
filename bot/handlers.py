import re

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from bot.cart import (
    ItemPendente,
    adicionar_item,
    limpar,
    obter_estado,
    pedir_quantidade,
    pular_pendente,
    registrar_turno,
    remover_por_busca,
    remover_por_indice,
    resolver_escolha,
    resolver_quantidade,
    total_carrinho,
)
from bot.catalog import buscar_produtos, info_granel
from bot.llm import extrair_itens_pedido
from bot.orders import salvar_pedido

_AJUDA = (
    "Olá! Eu sou o assistente de pedidos do supermercado.\n"
    "Me diga o que você quer comprar, por exemplo:\n"
    "\"quero 2 leite mucilon e um shampoo elseve\"\n\n"
    "Comandos:\n"
    "/carrinho - ver o carrinho atual\n"
    "/finalizar - fechar o pedido\n"
    "/cancelar - esvaziar o carrinho"
)

_REMOVER_POR_INDICE = re.compile(
    r"^(?:remov[ae]r?|tir[ae]r?|exclu[ai]r?|apag[ae]r?)\s+(?:o\s+)?(?:item\s+)?(?:n[uú]mero\s+)?(\d+)\.?$",
    re.IGNORECASE,
)


def _texto_carrinho(estado) -> str:
    if not estado.carrinho:
        return "Seu carrinho está vazio."
    linhas = ["Seu carrinho:"]
    for i, item in enumerate(estado.carrinho, start=1):
        linhas.append(f"{i}. {item.quantidade:g}x {item.descricao} = R$ {item.preco_total:.2f}")
    linhas.append(f"Total: R$ {total_carrinho(estado):.2f}")
    return "\n".join(linhas)


def _finalizar_carrinho(chat_id: int, nome_cliente: str, estado) -> str:
    if not estado.carrinho:
        return "Seu carrinho está vazio, não há o que finalizar."
    total = total_carrinho(estado)
    pedido_id = salvar_pedido(chat_id, nome_cliente, estado)
    limpar(estado)
    return f"Pedido registrado! Código: {pedido_id[:8]}\nTotal: R$ {total:.2f}\nObrigado pela preferência!"


def _cancelar_carrinho(estado) -> str:
    limpar(estado)
    return "Carrinho esvaziado."


def _parse_quantidade_granel(texto: str, info: dict) -> float | None:
    """Interpreta a resposta do cliente à pergunta de peso/volume/metragem,
    aceitando vírgula decimal e sufixos como 'g', 'ml', 'kg' etc."""
    texto_norm = texto.strip().lower().replace(",", ".")
    match = re.search(r"(\d+(?:\.\d+)?)\s*([a-z]*)", texto_norm)
    if not match:
        return None
    numero = float(match.group(1))
    if numero <= 0:
        return None
    sufixo = match.group(2)
    multiplicador = info["conversoes"].get(sufixo, 1)
    return round(numero * multiplicador, 3)


def _contexto_llm_pendente(pendente: ItemPendente) -> dict:
    """Monta o contexto que descreve o pendente atual para o LLM interpretar
    respostas em linguagem natural (ver bot.llm._contexto_pendente)."""
    if pendente.candidatos is not None:
        return {
            "tipo": "escolha",
            "busca": pendente.busca,
            "candidatos": [{"descricao": p.descricao, "preco": p.preco_venda} for p in pendente.candidatos],
        }
    info = info_granel(pendente.produto)
    return {
        "tipo": "quantidade",
        "produto": {"descricao": pendente.produto.descricao, "preco": pendente.produto.preco_venda},
        "unidade_pergunta": info["pergunta"],
        "unidade_abrev": info["abrev"],
    }


def _contexto_llm_carrinho(estado) -> list[dict] | None:
    if not estado.carrinho:
        return None
    return [
        {"descricao": item.descricao, "quantidade": item.quantidade, "preco": item.preco_total}
        for item in estado.carrinho
    ]


def _match_pendente(pendente: ItemPendente, busca: str):
    """Confere se `busca` (extraída pelo LLM) se refere ao produto/opção do
    pendente atual — usado quando o LLM resolve a escolha em linguagem natural."""
    candidatos = pendente.candidatos if pendente.candidatos is not None else [pendente.produto]
    busca_norm = busca.strip().lower()
    for produto in candidatos:
        desc_norm = produto.descricao.strip().lower()
        if busca_norm == desc_norm or busca_norm in desc_norm or desc_norm in busca_norm:
            return produto
    return None


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(_AJUDA)


async def cmd_carrinho(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    estado = obter_estado(update.effective_chat.id)
    await update.message.reply_text(_texto_carrinho(estado))


async def cmd_finalizar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    estado = obter_estado(chat_id)
    nome_cliente = update.effective_user.full_name if update.effective_user else str(chat_id)
    await update.message.reply_text(_finalizar_carrinho(chat_id, nome_cliente, estado))


async def cmd_cancelar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    estado = obter_estado(update.effective_chat.id)
    await update.message.reply_text(_cancelar_carrinho(estado))


async def _perguntar_pendente(update: Update, estado) -> None:
    pendente: ItemPendente = estado.fila_pendente[0]

    if pendente.produto is not None:
        info = info_granel(pendente.produto)
        await update.message.reply_text(
            f"Quantos {info['pergunta']} de {pendente.produto.descricao} você quer "
            f"(R$ {pendente.produto.preco_venda:.2f}/{info['abrev']})?"
        )
        return

    linhas = [f'Encontrei mais de uma opção para "{pendente.busca}":']
    for i, produto in enumerate(pendente.candidatos, start=1):
        linhas.append(f"{i} - {produto.descricao} (R$ {produto.preco_venda:.2f})")
    linhas.append("0 - nenhuma dessas, quero descrever de outro jeito")
    linhas.append("Responda com o número.")
    await update.message.reply_text("\n".join(linhas))


async def _resolver_pendente_rapido(update: Update, estado, texto: str) -> bool:
    """Tenta resolver o pendente no topo da fila com uma resposta curta e
    inequívoca (só o número da opção, ou só a quantidade). Retorna False se a
    mensagem não bate nesse padrão, para o chamador cair no fluxo via LLM."""
    pendente: ItemPendente = estado.fila_pendente[0]
    texto_limpo = texto.strip()

    if pendente.produto is not None:
        if not re.fullmatch(r"\d+([.,]\d+)?\s*[a-zA-Z]*", texto_limpo):
            return False
        info = info_granel(pendente.produto)
        quantidade = _parse_quantidade_granel(texto_limpo, info)
        if quantidade is None:
            return False
        produto = resolver_quantidade(estado, quantidade)
        resposta = (
            f"Adicionado: {quantidade:g}{info['abrev']} de {produto.descricao} "
            f"(R$ {produto.preco_venda:.2f}/{info['abrev']})"
        )
    else:
        if not re.fullmatch(r"\d+", texto_limpo):
            return False
        escolha = int(texto_limpo)
        if escolha == 0:
            pular_pendente(estado)
            resposta = "Ok, ignorei esse item. Descreva o que você procura de outro jeito."
        else:
            produto = resolver_escolha(estado, escolha)
            if produto is None:
                await update.message.reply_text("Número inválido, tente de novo.")
                return True
            info = info_granel(produto)
            if info:
                pedir_quantidade(estado, produto, quantidade_sugerida=pendente.quantidade)
                resposta = f"Certo, {produto.descricao}."
            else:
                adicionar_item(estado, produto, pendente.quantidade)
                resposta = f"Adicionado: {pendente.quantidade:g}x {produto.descricao} (R$ {produto.preco_venda:.2f})"

    await update.message.reply_text(resposta)
    if estado.fila_pendente:
        await _perguntar_pendente(update, estado)
    else:
        await update.message.reply_text("Mais alguma coisa? Ou digite /finalizar para fechar o pedido.")
    registrar_turno(estado, texto, resposta)
    return True


def _formatar_consulta(busca: str, candidatos: list) -> str:
    if not candidatos:
        return f'Não encontramos "{busca}" no catálogo no momento.'
    linhas = [f'Temos essas opções para "{busca}":']
    for produto in candidatos:
        info = info_granel(produto)
        unidade_txt = f"/{info['abrev']}" if info else ""
        linhas.append(f"- {produto.descricao} — R$ {produto.preco_venda:.2f}{unidade_txt}")
    linhas.append("Quer que eu adicione algum ao carrinho? É só me dizer.")
    return "\n".join(linhas)


async def on_texto(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    texto = update.message.text.strip()
    estado = obter_estado(chat_id)

    pendente_ativo = estado.fila_pendente[0] if estado.fila_pendente else None

    if pendente_ativo is None:
        match_indice = _REMOVER_POR_INDICE.match(texto)
        if match_indice:
            item = remover_por_indice(estado, int(match_indice.group(1)))
            resposta = (
                f"Removido: {item.descricao}." if item else "Não encontrei esse item no carrinho."
            )
            await update.message.reply_text(resposta)
            registrar_turno(estado, texto, resposta)
            return
    else:
        resolvido = await _resolver_pendente_rapido(update, estado, texto)
        if resolvido:
            return

    contexto_pendente = _contexto_llm_pendente(pendente_ativo) if pendente_ativo is not None else None
    resultado = extrair_itens_pedido(
        texto,
        historico=estado.historico,
        pendente=contexto_pendente,
        carrinho=_contexto_llm_carrinho(estado),
    )
    itens = resultado["itens"]
    acao = resultado["acao"]

    if not itens and acao == "nenhuma":
        resposta = resultado["mensagem_resposta"] or (
            "Não entendi nenhum produto nessa mensagem. Me diga o que você quer "
            "comprar, ex: \"quero 2 leite mucilon e um shampoo elseve\"."
        )
        await update.message.reply_text(resposta)
        if estado.fila_pendente:
            await _perguntar_pendente(update, estado)
        registrar_turno(estado, texto, resposta)
        return

    catalogo = context.bot_data["catalogo"]
    respostas = []
    for item in itens:
        if estado.fila_pendente:
            produto_pendente = _match_pendente(estado.fila_pendente[0], item["busca"])
            if produto_pendente is not None:
                pendente = estado.fila_pendente.pop(0)
                info = info_granel(produto_pendente)
                if pendente.candidatos is not None and info:
                    pedir_quantidade(estado, produto_pendente, quantidade_sugerida=item["quantidade"])
                    resposta = f"Certo, {produto_pendente.descricao}."
                elif info:
                    adicionar_item(estado, produto_pendente, item["quantidade"])
                    resposta = (
                        f"Adicionado: {item['quantidade']:g}{info['abrev']} de {produto_pendente.descricao} "
                        f"(R$ {produto_pendente.preco_venda:.2f}/{info['abrev']})"
                    )
                else:
                    adicionar_item(estado, produto_pendente, item["quantidade"])
                    resposta = (
                        f"Adicionado: {item['quantidade']:g}x {produto_pendente.descricao} "
                        f"(R$ {produto_pendente.preco_venda:.2f})"
                    )
                await update.message.reply_text(resposta)
                respostas.append(resposta)
                continue

        if item["tipo"] == "remover":
            item_removido = remover_por_busca(estado, item["busca"])
            resposta = (
                f"Removido: {item_removido.descricao}."
                if item_removido
                else f'Não encontrei "{item["busca"]}" no seu carrinho.'
            )
            await update.message.reply_text(resposta)
            respostas.append(resposta)
            continue

        candidatos = buscar_produtos(catalogo, item["busca"], limite=5)

        if item["tipo"] == "consultar":
            resposta = _formatar_consulta(item["busca"], candidatos)
            await update.message.reply_text(resposta)
            respostas.append(resposta)
            continue

        if not candidatos:
            resposta = f'Não encontrei "{item["busca"]}" no catálogo. Pode descrever de outro jeito?'
            await update.message.reply_text(resposta)
        elif len(candidatos) == 1:
            produto = candidatos[0]
            info = info_granel(produto)
            if info:
                pedir_quantidade(estado, produto, quantidade_sugerida=item["quantidade"])
                resposta = f'Certo, {produto.descricao} (R$ {produto.preco_venda:.2f}/{info["abrev"]}).'
            else:
                adicionar_item(estado, produto, item["quantidade"])
                resposta = f"Adicionado: {item['quantidade']:g}x {produto.descricao} (R$ {produto.preco_venda:.2f})"
            await update.message.reply_text(resposta)
        else:
            estado.fila_pendente.append(
                ItemPendente(busca=item["busca"], quantidade=item["quantidade"], candidatos=candidatos)
            )
            resposta = f'Aguardando cliente escolher entre {len(candidatos)} opções de "{item["busca"]}".'
        respostas.append(resposta)

    if estado.fila_pendente:
        await _perguntar_pendente(update, estado)
    elif acao == "finalizar_pedido":
        nome_cliente = update.effective_user.full_name if update.effective_user else str(chat_id)
        resposta_acao = _finalizar_carrinho(chat_id, nome_cliente, estado)
        await update.message.reply_text(resposta_acao)
        respostas.append(resposta_acao)
    elif acao == "ver_carrinho":
        resposta_acao = _texto_carrinho(estado)
        await update.message.reply_text(resposta_acao)
        respostas.append(resposta_acao)
    elif acao == "cancelar_pedido":
        resposta_acao = _cancelar_carrinho(estado)
        await update.message.reply_text(resposta_acao)
        respostas.append(resposta_acao)

    registrar_turno(estado, texto, " | ".join(respostas))


def registrar_handlers(app: Application) -> None:
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("carrinho", cmd_carrinho))
    app.add_handler(CommandHandler("finalizar", cmd_finalizar))
    app.add_handler(CommandHandler("cancelar", cmd_cancelar))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_texto))
