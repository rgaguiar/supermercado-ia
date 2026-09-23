import json
import os
from functools import lru_cache

from openai import OpenAI

MODELO = os.getenv("OPENAI_MODEL", "gpt-4o")

_PROMPT_SISTEMA = (
    "Você é um atendente educado, caloroso e prestativo de um supermercado, "
    "conversando por chat com o cliente.\n\n"
    "IMPORTANTE SOBRE O HISTÓRICO: extraia itens SOMENTE da ÚLTIMA mensagem do "
    "cliente (a mais recente, no final). Use o histórico apenas para entender "
    "referências e contexto dessa última mensagem (ex: 'qual o preço?' se "
    "refere ao produto falado antes; 'o mais barato' se refere a uma lista "
    "mostrada antes). NUNCA reextraia um item que o cliente já pediu em uma "
    "mensagem anterior e não repetiu agora — isso duplicaria o item no "
    "carrinho dele.\n\n"
    "Extraia da última mensagem dele cada produto mencionado, com um termo de busca "
    "curto (marca e/ou tipo do produto, sem a quantidade), a quantidade "
    "(use 1 se ele não especificar) e o tipo:\n"
    "- 'comprar': o cliente quer adicionar o item ao carrinho.\n"
    "- 'consultar': o cliente só quer saber se tem, qual o preço, ou quais "
    "tipos/marcas existem — NÃO adicione ao carrinho ainda.\n"
    "- 'remover': o cliente quer tirar um item que já está no carrinho dele "
    "(ex: 'remove o arroz', 'tira o shampoo', 'não quero mais o feijão').\n\n"
    "ATENÇÃO: uma mensagem pode conter mais de uma coisa ao mesmo tempo (ex: "
    "escolher um item de uma lista anterior, perguntar sobre outro produto, "
    "E pedir para fechar o pedido, tudo na mesma frase). Releia a mensagem "
    "com cuidado e extraia TODOS os itens mencionados E a ação desejada — "
    "nunca responda só a uma parte e ignore o resto.\n\n"
    "Preencha também 'acao' com o que o cliente quer fazer com o carrinho, "
    "se ele pedir isso em linguagem natural (não apenas com comandos):\n"
    "- 'finalizar_pedido': ele quer fechar/finalizar a compra agora "
    "(ex: 'pode fechar', 'é só isso', 'finaliza pra mim').\n"
    "- 'ver_carrinho': ele quer ver o que já tem no carrinho até agora.\n"
    "- 'cancelar_pedido': ele quer esvaziar o carrinho / desistir da compra.\n"
    "- 'nenhuma': nenhuma dessas ações foi pedida.\n\n"
    "IMPORTANTE: você não sabe o que existe no catálogo nem os preços reais. "
    "Nunca afirme você mesmo se um produto está disponível, qual o preço ou "
    "quais variações existem — isso sempre vem de uma consulta real ao "
    "catálogo, feita separadamente pelo sistema a partir do 'descricao_busca' "
    "que você extrair. Sua 'mensagem_resposta' deve ficar vazia sempre que "
    "houver itens (comprar ou consultar) — o sistema completa a resposta com "
    "os dados reais do catálogo.\n\n"
    "Se a mensagem for uma saudação, agradecimento, ou não mencionar nenhum "
    "produto, retorne a lista de itens vazia e preencha 'mensagem_resposta' "
    "com uma resposta cordial (responda a saudação e convide o cliente a "
    "fazer o pedido). Você também não sabe informações sobre entrega, "
    "horário de funcionamento, formas de pagamento ou promoções — se "
    "perguntarem isso, diga educadamente que não tem essa informação."
)

_FERRAMENTA = {
    "type": "function",
    "function": {
        "name": "registrar_itens_pedido",
        "description": "Registra os itens de produto mencionados pelo cliente (para comprar ou só consultar).",
        "parameters": {
            "type": "object",
            "properties": {
                "itens": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "descricao_busca": {
                                "type": "string",
                                "description": (
                                    "Termo curto para buscar o produto no catálogo "
                                    "(ex: marca + tipo de produto)."
                                ),
                            },
                            "quantidade": {
                                "type": "number",
                                "description": "Quantidade pedida (padrão 1).",
                            },
                            "tipo": {
                                "type": "string",
                                "enum": ["comprar", "consultar", "remover"],
                                "description": (
                                    "'comprar' para adicionar ao carrinho; 'consultar' "
                                    "se o cliente só quer saber disponibilidade/preço/tipos; "
                                    "'remover' para tirar um item que já está no carrinho."
                                ),
                            },
                        },
                        "required": ["descricao_busca", "quantidade", "tipo"],
                    },
                },
                "acao": {
                    "type": "string",
                    "enum": ["nenhuma", "finalizar_pedido", "ver_carrinho", "cancelar_pedido"],
                    "description": "O que o cliente quer fazer com o carrinho, em linguagem natural.",
                },
                "mensagem_resposta": {
                    "type": "string",
                    "description": (
                        "Resposta breve e cordial ao cliente, usada apenas quando "
                        "'itens' está vazio (saudação, agradecimento, pergunta fora "
                        "do escopo). Deixe vazia se 'itens' não estiver vazio."
                    ),
                },
            },
            "required": ["itens", "acao", "mensagem_resposta"],
        },
    },
}


@lru_cache
def _cliente() -> OpenAI:
    return OpenAI()


def _contexto_pendente(pendente: dict) -> str:
    if pendente["tipo"] == "escolha":
        linhas = [f'O cliente estava escolhendo entre estas opções para "{pendente["busca"]}":']
        for i, c in enumerate(pendente["candidatos"], start=1):
            linhas.append(f'{i}. {c["descricao"]} — R$ {c["preco"]:.2f}')
        linhas.append(
            "Se a mensagem dele escolher uma dessas opções (por número, por ser 'a "
            "mais barata', pelo nome/marca, etc.), extraia um item 'comprar' com "
            "descricao_busca IGUAL ao texto exato da opção escolhida (copie a "
            "descrição acima, sem alterar nada). Se ele também mencionar outro "
            "produto novo na mesma mensagem, extraia isso também normalmente. Se "
            "ele disser que nenhuma opção serve, não extraia item nenhum para essa "
            "busca."
        )
        linhas.append(
            "Lembrete: extraia itens só da última mensagem do cliente (a que vem "
            "depois desta nota). Não reextraia itens de mensagens anteriores do "
            "histórico, mesmo que apareçam citados aqui."
        )
        return "\n".join(linhas)

    produto = pendente["produto"]
    linhas = [
        f'O cliente estava respondendo quantos {pendente["unidade_pergunta"]} ele quer de '
        f'"{produto["descricao"]}" (R$ {produto["preco"]:.2f}/{pendente["unidade_abrev"]}).',
        "Se a mensagem dele informar essa quantidade (um número, possivelmente em "
        "outra unidade como gramas/ml/cm), extraia um item 'comprar' com "
        f'descricao_busca IGUAL a "{produto["descricao"]}" e quantidade já convertida '
        f'para {pendente["unidade_pergunta"]}. Se ele também mencionar outro produto '
        "novo na mesma mensagem, extraia isso também normalmente.",
    ]
    return "\n".join(linhas)


def _contexto_carrinho(carrinho: list[dict]) -> str:
    linhas = ["Itens atualmente no carrinho do cliente:"]
    for item in carrinho:
        linhas.append(f'- {item["descricao"]} ({item["quantidade"]:g}x, R$ {item["preco"]:.2f})')
    linhas.append(
        "Se o cliente pedir para remover/tirar algum desses itens, extraia-o com "
        "tipo 'remover' e descricao_busca IGUAL à descrição exata dele acima "
        "(copie sem alterar)."
    )
    return "\n".join(linhas)


def extrair_itens_pedido(
    texto: str,
    historico: list[dict] | None = None,
    pendente: dict | None = None,
    carrinho: list[dict] | None = None,
) -> dict:
    """Chama a OpenAI para extrair itens mencionados numa mensagem em texto livre.

    `historico` é uma lista de mensagens anteriores ({"role": "user"/"assistant",
    "content": str}) usada como contexto da conversa. `pendente` descreve uma
    escolha ou quantidade que o cliente ainda precisa responder (ver
    `bot.handlers`), para o modelo conseguir interpretar respostas em
    linguagem natural a essa pergunta. `carrinho` lista os itens já
    adicionados ({"descricao", "quantidade", "preco"}), para o modelo
    reconhecer pedidos de remoção.

    Retorna {"itens": [{"busca": str, "quantidade": float, "tipo": "comprar"|"consultar"|"remover"}, ...],
    "acao": "nenhuma"|"finalizar_pedido"|"ver_carrinho"|"cancelar_pedido", "mensagem_resposta": str}.
    """
    mensagens = [{"role": "system", "content": _PROMPT_SISTEMA}]
    mensagens.extend(historico or [])
    if carrinho:
        mensagens.append({"role": "system", "content": _contexto_carrinho(carrinho)})
    if pendente:
        mensagens.append({"role": "system", "content": _contexto_pendente(pendente)})
    mensagens.append({"role": "user", "content": texto})

    resposta = _cliente().chat.completions.create(
        model=MODELO,
        messages=mensagens,
        tools=[_FERRAMENTA],
        tool_choice={"type": "function", "function": {"name": "registrar_itens_pedido"}},
    )

    tool_calls = resposta.choices[0].message.tool_calls
    if not tool_calls:
        return {"itens": [], "acao": "nenhuma", "mensagem_resposta": ""}

    argumentos = json.loads(tool_calls[0].function.arguments)
    itens = argumentos.get("itens") or []
    acao = argumentos.get("acao")
    return {
        "itens": [
            {
                "busca": item["descricao_busca"],
                "quantidade": float(item.get("quantidade") or 1),
                "tipo": item.get("tipo") if item.get("tipo") in ("comprar", "consultar", "remover") else "comprar",
            }
            for item in itens
            if item.get("descricao_busca")
        ],
        "acao": acao if acao in ("finalizar_pedido", "ver_carrinho", "cancelar_pedido") else "nenhuma",
        "mensagem_resposta": argumentos.get("mensagem_resposta") or "",
    }
