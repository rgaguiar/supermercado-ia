from dataclasses import dataclass, field

from bot.catalog import Produto


@dataclass
class ItemCarrinho:
    produto_id: int
    descricao: str
    quantidade: float
    preco_unit: float

    @property
    def preco_total(self) -> float:
        return round(self.quantidade * self.preco_unit, 2)


@dataclass
class ItemPendente:
    """Um item aguardando resolução: `candidatos` != None quando o cliente
    precisa escolher entre produtos ambíguos; `produto` != None quando o
    produto já foi resolvido e falta só perguntar peso/volume/metragem."""

    busca: str
    quantidade: float
    candidatos: list[Produto] | None = None
    produto: Produto | None = None


MAX_HISTORICO = 12  # ~6 turnos (cliente + bot)


@dataclass
class EstadoConversa:
    carrinho: list[ItemCarrinho] = field(default_factory=list)
    fila_pendente: list[ItemPendente] = field(default_factory=list)
    historico: list[dict] = field(default_factory=list)


_ESTADOS: dict[int, EstadoConversa] = {}


def obter_estado(chat_id: int) -> EstadoConversa:
    return _ESTADOS.setdefault(chat_id, EstadoConversa())


def adicionar_item(estado: EstadoConversa, produto: Produto, quantidade: float) -> None:
    estado.carrinho.append(
        ItemCarrinho(
            produto_id=produto.id,
            descricao=produto.descricao,
            quantidade=quantidade,
            preco_unit=produto.preco_venda,
        )
    )


def resolver_escolha(estado: EstadoConversa, escolha: int) -> Produto | None:
    """Resolve o pendente de escolha (candidatos ambíguos) no topo da fila (1-based).

    Retorna o produto escolhido (ainda não adicionado ao carrinho), ou None se
    a escolha for inválida.
    """
    if not estado.fila_pendente:
        return None
    pendente = estado.fila_pendente[0]
    if pendente.candidatos is None or not (1 <= escolha <= len(pendente.candidatos)):
        return None
    produto = pendente.candidatos[escolha - 1]
    estado.fila_pendente.pop(0)
    return produto


def pedir_quantidade(estado: EstadoConversa, produto: Produto, quantidade_sugerida: float = 1) -> None:
    """Coloca no topo da fila um pendente aguardando peso/volume/metragem do produto."""
    estado.fila_pendente.insert(0, ItemPendente(busca=produto.descricao, quantidade=quantidade_sugerida, produto=produto))


def resolver_quantidade(estado: EstadoConversa, quantidade: float) -> Produto | None:
    """Resolve o pendente de quantidade (peso/volume/metragem) no topo da fila,
    adicionando o produto ao carrinho com a quantidade informada.
    """
    if not estado.fila_pendente:
        return None
    pendente = estado.fila_pendente[0]
    if pendente.produto is None or quantidade <= 0:
        return None
    produto = pendente.produto
    adicionar_item(estado, produto, quantidade)
    estado.fila_pendente.pop(0)
    return produto


def pular_pendente(estado: EstadoConversa) -> None:
    """Descarta o item no topo da fila (cliente disse que nenhuma opção serve)."""
    if estado.fila_pendente:
        estado.fila_pendente.pop(0)


def registrar_turno(estado: EstadoConversa, texto_cliente: str, resposta_bot: str) -> None:
    """Guarda o turno no histórico da conversa, para dar contexto às próximas mensagens."""
    estado.historico.append({"role": "user", "content": texto_cliente})
    if resposta_bot:
        estado.historico.append({"role": "assistant", "content": resposta_bot})
    del estado.historico[:-MAX_HISTORICO]


def remover_por_indice(estado: EstadoConversa, indice: int) -> ItemCarrinho | None:
    """Remove o item do carrinho pela posição (1-based). Retorna o item removido, ou None."""
    if not (1 <= indice <= len(estado.carrinho)):
        return None
    return estado.carrinho.pop(indice - 1)


def remover_por_busca(estado: EstadoConversa, busca: str) -> ItemCarrinho | None:
    """Remove do carrinho o primeiro item cuja descrição bate com `busca`. Retorna o item removido, ou None."""
    busca_norm = busca.strip().lower()
    if not busca_norm:
        return None
    for i, item in enumerate(estado.carrinho):
        desc_norm = item.descricao.strip().lower()
        if busca_norm in desc_norm or desc_norm in busca_norm:
            return estado.carrinho.pop(i)
    return None


def total_carrinho(estado: EstadoConversa) -> float:
    return round(sum(item.preco_total for item in estado.carrinho), 2)


def limpar(estado: EstadoConversa) -> None:
    estado.carrinho.clear()
    estado.fila_pendente.clear()
