from __future__ import annotations

import argparse
import csv
import json
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Iterable


_WORD_RE = re.compile(r"[\wáéíóúüñ]+", re.IGNORECASE)


def _tokenize(text: str) -> set[str]:
    return {t.lower() for t in _WORD_RE.findall(text or "") if t.strip()}


def _safe_read_json_list(path: Path) -> list[dict[str, Any]]:
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return []
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    return []


def _parse_price_eur(value: str | None) -> float | None:
    if not value:
        return None
    # Accept formats like "499€", "499 €", "499.99€", "1.299€"
    s = value.strip().replace("€", "").strip()
    s = s.replace(".", "").replace(",", ".")  # crude normalization
    try:
        return float(s)
    except ValueError:
        return None


@dataclass(frozen=True)
class Product:
    name: str
    price_raw: str | None = None
    image: str | None = None
    url: str | None = None

    @property
    def price_eur(self) -> float | None:
        return _parse_price_eur(self.price_raw)

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "price": self.price_raw,
            "price_eur": self.price_eur,
            "image": self.image,
            "url": self.url,
        }


class EcommerceAgent:
    """Offline ecommerce agent backed by the repo's local datasets."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = data_dir or (Path(__file__).resolve().parent / "data")
        self._products: list[Product] = []
        self._promos: list[Product] = []
        self._categories: list[dict[str, Any]] = []
        self.reload()

    def reload(self) -> None:
        productos = _safe_read_json_list(self.data_dir / "productos.json")
        promociones = _safe_read_json_list(self.data_dir / "promociones.json")

        # The repo currently has `productos.json` empty and `promociones.json`
        # populated; treat `promociones.json` as a product feed if needed.
        primary = productos if productos else promociones
        self._products = [self._dict_to_product(x) for x in primary]
        self._promos = [self._dict_to_product(x) for x in promociones]
        self._categories = self._load_categories()

    def _load_categories(self) -> list[dict[str, Any]]:
        path = self.data_dir / "categories.csv"
        if not path.exists():
            return []
        rows: list[dict[str, Any]] = []
        with path.open(newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                if not row:
                    continue
                rows.append(row)
        return rows

    @staticmethod
    def _dict_to_product(d: dict[str, Any]) -> Product:
        # Support both Spanish keys (nombre/imagen/precio) and Solr/amazon-like ones
        name = (
            d.get("nombre")
            or d.get("title")
            or d.get("name")
            or ""
        )
        image = d.get("imagen") or d.get("imgUrl") or d.get("image")
        price = d.get("precio") or d.get("price")
        url = d.get("productURL") or d.get("url")
        return Product(name=str(name).strip(), price_raw=(str(price).strip() if price is not None else None), image=image, url=url)

    def list_categories(self, limit: int = 25) -> list[dict[str, Any]]:
        return self._categories[: max(0, limit)]

    def list_promotions(self, limit: int = 10) -> list[Product]:
        return self._promos[: max(0, limit)]

    def search_products(self, query: str, limit: int = 10) -> list[Product]:
        q = (query or "").strip()
        if not q:
            return []
        q_tokens = _tokenize(q)

        scored: list[tuple[float, Product]] = []
        for p in self._products:
            if not p.name:
                continue
            name_l = p.name.lower()
            # fast path: substring match
            if q.lower() in name_l:
                scored.append((10.0, p))
                continue

            p_tokens = _tokenize(p.name)
            if not p_tokens and not q_tokens:
                continue

            jaccard = 0.0
            if q_tokens and p_tokens:
                jaccard = len(q_tokens & p_tokens) / max(1, len(q_tokens | p_tokens))

            seq = SequenceMatcher(a=q.lower(), b=name_l).ratio()
            score = (2.0 * jaccard) + (1.0 * seq)
            if score > 0.25:
                scored.append((score, p))

        scored.sort(key=lambda t: t[0], reverse=True)
        return [p for _, p in scored[: max(0, limit)]]

    def answer(self, message: str) -> dict[str, Any]:
        text = (message or "").strip()
        lower = text.lower()

        if any(k in lower for k in ("categoría", "categoria", "categorías", "categorias", "categorias")):
            cats = self.list_categories(limit=15)
            names = [c.get("category_name") for c in cats if c.get("category_name")]
            return {
                "type": "categories",
                "message": "Estas son algunas categorías disponibles.",
                "categories": cats,
                "category_names": names,
            }

        if any(k in lower for k in ("promo", "promoción", "promocion", "oferta", "ofertas", "descuento")):
            promos = self.list_promotions(limit=10)
            return {
                "type": "promotions",
                "message": "Estas son algunas promociones/ofertas destacadas.",
                "promotions": [p.to_api_dict() for p in promos],
            }

        results = self.search_products(text, limit=8)
        if results:
            return {
                "type": "search",
                "message": f"Encontré {len(results)} resultado(s) para: {text}",
                "results": [p.to_api_dict() for p in results],
            }

        # fallback: suggest categories if nothing matches
        cats = self.list_categories(limit=8)
        names = [c.get("category_name") for c in cats if c.get("category_name")]
        return {
            "type": "no_results",
            "message": f"No encontré productos para: {text}. Prueba con una categoría.",
            "suggested_categories": names,
        }


def _print_response(resp: dict[str, Any]) -> None:
    print(resp.get("message", "").strip())
    if resp.get("type") == "search":
        for i, r in enumerate(resp.get("results", []), start=1):
            name = r.get("name")
            price = r.get("price")
            print(f"{i}. {name} — {price or 'N/A'}")
    elif resp.get("type") == "promotions":
        for i, r in enumerate(resp.get("promotions", []), start=1):
            name = r.get("name")
            price = r.get("price")
            print(f"{i}. {name} — {price or 'N/A'}")
    elif resp.get("type") == "categories":
        for i, name in enumerate(resp.get("category_names", []), start=1):
            print(f"{i}. {name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline ecommerce agent (local datasets).")
    parser.add_argument("query", nargs="*", help="Message/query to send to the agent.")
    parser.add_argument("--interactive", action="store_true", help="Start a REPL.")
    args = parser.parse_args(argv)

    agent = EcommerceAgent()

    if args.interactive:
        print("Ecommerce agent (type 'exit' to quit).")
        while True:
            try:
                msg = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            if not msg:
                continue
            if msg.lower() in {"exit", "quit"}:
                return 0
            _print_response(agent.answer(msg))
        return 0

    query = " ".join(args.query).strip()
    if not query:
        parser.print_help()
        return 2

    _print_response(agent.answer(query))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

