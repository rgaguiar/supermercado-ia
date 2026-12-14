# supermercado-ia

Bot de pedidos por chat para supermercado, no Telegram. O cliente monta o pedido conversando em linguagem natural, e um LLM interpreta as mensagens e as conecta ao catálogo de produtos, ao carrinho e ao registro de pedidos.

## Como funciona

O código fica em `bot/`, dividido por responsabilidade:

| Módulo | Função |
|---|---|
| `handlers.py` | Comandos e mensagens do Telegram |
| `llm.py` | Interpretação das mensagens com a API da OpenAI |
| `catalog.py` | Catálogo de produtos (dados em `data/`) |
| `cart.py` | Carrinho de compras |
| `orders.py` | Fechamento e registro dos pedidos |

O nome do produto digitado pelo cliente é comparado com o catálogo por similaridade (`rapidfuzz`), o que tolera erros de digitação e variações de nome.

## Stack

`Python 3.12` · `python-telegram-bot` · `OpenAI API` · `rapidfuzz` · `uv`

## Como rodar

1. Crie um bot no Telegram com o [@BotFather](https://t.me/BotFather) e copie o token.
2. Copie `.env.example` para `.env` e preencha `TELEGRAM_TOKEN` e a chave da OpenAI.
3. Instale as dependências e inicie o bot:

```bash
uv sync
uv run main.py
```

## Estrutura

```
main.py        # ponto de entrada (inicia o bot via polling)
bot/           # handlers, LLM, catálogo, carrinho e pedidos
data/          # catálogo de produtos (CSV)
```
