import csv
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from rapidfuzz import fuzz, process

CAMINHO_PADRAO = Path(__file__).resolve().parent.parent / "data" / "relatorio_produtos.csv"

SCORE_MINIMO = 60

# Abreviações usadas no catálogo (ex: "SH ELSEVE" = shampoo Elseve), levantadas
# a partir de amostras reais do CSV. Cobre os casos mais comuns; termos fora
# desta lista ainda funcionam via o fallback fuzzy abaixo.
GRUPOS_SINONIMOS = [
    {"SHAMPOO", "XAMPU", "SH"},
    {"CONDICIONADOR", "COND"},
    {"DESODORANTE", "DESOD"},
    {"SABONETE", "SAB"},
    {"DETERGENTE", "DET"},
    {"AMACIANTE", "AMAC"},
    {"REFRIGERANTE", "REFRI", "REFRIG"},
    {"IOGURTE", "IOG"},
    {"BISCOITO", "BISC"},
    {"CREME", "CR"},
    {"ENXAGUANTE", "ENX"},
]
_MAPA_SINONIMOS = {palavra: grupo for grupo in GRUPOS_SINONIMOS for palavra in grupo}

# O campo "unidade" do CSV nem sempre significa que o produto é vendido a
# granel: muitos itens embalados (ex: balas, shampoos) têm unidade KG/LT só
# por como o estoque é contado internamente. Um produto só é tratado como
# granel (pede peso/volume/metragem) se, além de unidade KG/LT/MT, ele for de
# uma categoria tipicamente vendida assim E não tiver um tamanho de pacote
# embutido na descrição (ex: "37,5G", "500ML").
CATEGORIAS_GRANEL = {
    "HORTFRUT",
    "FRIOS",
    "FRIGORIFICO",
    "PADARIA",
    "PEIXARIA",
    "NATURAL/LIGHT/DIET",
    "PET SHOP",
}

_TAMANHO_EMBUTIDO = re.compile(r"\d+([.,]\d+)?\s*(KG|G|ML|L|MT|CM)\b")

UNIDADES_GRANEL = {
    "KG": {
        "pergunta": "quilos (kg)",
        "abrev": "kg",
        "conversoes": {"kg": 1, "quilo": 1, "quilos": 1, "g": 0.001, "grama": 0.001, "gramas": 0.001},
    },
    "LT": {
        "pergunta": "litros (L)",
        "abrev": "L",
        "conversoes": {"l": 1, "litro": 1, "litros": 1, "ml": 0.001},
    },
    "MT": {
        "pergunta": "metros (m)",
        "abrev": "m",
        "conversoes": {"m": 1, "metro": 1, "metros": 1, "cm": 0.01},
    },
}


@dataclass(frozen=True)
class Produto:
    id: int
    categoria: str
    descricao: str
    descricao_reduzida: str
    unidade: str
    quantidade_estoque: float
    preco_venda: float


def _normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", texto).strip().upper()


def carregar_catalogo(caminho: Path = CAMINHO_PADRAO) -> list[Produto]:
    produtos = []
    with open(caminho, encoding="utf-8", newline="") as f:
        leitor = csv.DictReader(f, delimiter="|")
        for linha in leitor:
            produtos.append(
                Produto(
                    id=int(linha["id"]),
                    categoria=linha["mercadologico"].strip(),
                    descricao=linha["descricao"].strip(),
                    descricao_reduzida=linha["descricao_reduzida"].strip(),
                    unidade=linha["unidade"].strip(),
                    quantidade_estoque=float(linha["quantidade_estoque"]),
                    preco_venda=float(linha["preco_venda"]),
                )
            )
    return produtos


def info_granel(produto: Produto) -> dict | None:
    """Retorna a info de unidade (pergunta/abrev/conversões) se o produto é
    vendido a granel (peso/volume/metragem); None se é vendido por pacote fechado."""
    if produto.categoria not in CATEGORIAS_GRANEL:
        return None
    info = UNIDADES_GRANEL.get(produto.unidade)
    if info is None:
        return None
    if _TAMANHO_EMBUTIDO.search(produto.descricao.upper()):
        return None
    return info


def _variantes(token: str) -> set[str]:
    return _MAPA_SINONIMOS.get(token, {token})


def _todos_tokens_batem(desc_norm: str, tokens: list[str]) -> bool:
    desc_tokens = set(desc_norm.split())
    for token in tokens:
        variantes = _variantes(token)
        bate_token = bool(variantes & desc_tokens) or any(
            v in desc_norm for v in variantes if len(v) >= 4
        )
        if not bate_token:
            return False
    return True


def buscar_produtos(catalogo: list[Produto], query: str, limite: int = 5) -> list[Produto]:
    """Busca produtos exigindo que cada palavra do pedido (ou sinônimo/abreviação
    conhecida) apareça na descrição; cai para fuzzy matching se nada bater."""
    query_norm = _normalizar(query)
    if not query_norm:
        return []
    tokens = query_norm.split()

    exatos = [p for p in catalogo if _todos_tokens_batem(_normalizar(p.descricao), tokens)]
    if exatos:
        exatos.sort(key=lambda p: len(p.descricao))
        return exatos[:limite]

    por_id = {p.id: p for p in catalogo}
    descricoes_normalizadas = {p.id: _normalizar(p.descricao) for p in catalogo}
    resultados = process.extract(
        query_norm,
        descricoes_normalizadas,
        scorer=fuzz.token_set_ratio,
        limit=limite,
        score_cutoff=SCORE_MINIMO,
    )
    return [por_id[chave] for _, _score, chave in resultados]
