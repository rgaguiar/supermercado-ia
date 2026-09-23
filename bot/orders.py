import csv
import uuid
from datetime import datetime
from pathlib import Path

from bot.cart import EstadoConversa

CAMINHO_PADRAO = Path(__file__).resolve().parent.parent / "data" / "pedidos.csv"

CABECALHO = [
    "pedido_id",
    "cliente_chat_id",
    "cliente_nome",
    "criado_em",
    "produto_id",
    "descricao",
    "quantidade",
    "preco_unitario",
    "preco_total",
]


def salvar_pedido(
    chat_id: int,
    nome_cliente: str,
    estado: EstadoConversa,
    caminho: Path = CAMINHO_PADRAO,
) -> str:
    """Grava o carrinho fechado em data/pedidos.csv (um item por linha) e retorna o pedido_id."""
    if not estado.carrinho:
        raise ValueError("carrinho vazio")

    pedido_id = str(uuid.uuid4())
    criado_em = datetime.now().isoformat(timespec="seconds")

    caminho.parent.mkdir(parents=True, exist_ok=True)
    arquivo_existe = caminho.exists()
    with open(caminho, "a", encoding="utf-8", newline="") as f:
        escritor = csv.writer(f)
        if not arquivo_existe:
            escritor.writerow(CABECALHO)
        for item in estado.carrinho:
            escritor.writerow(
                [
                    pedido_id,
                    chat_id,
                    nome_cliente,
                    criado_em,
                    item.produto_id,
                    item.descricao,
                    item.quantidade,
                    item.preco_unit,
                    item.preco_total,
                ]
            )
    return pedido_id
