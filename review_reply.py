"""Ответы продавца на отзывы FunPay (без рамок и рекламы)."""
from __future__ import annotations

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
POSITIVE_FILE = BASE_DIR / "review_reply.txt"
NEGATIVE_FILE = BASE_DIR / "review_reply_negative.txt"


def _stars_text(stars: int) -> str:
  return {
    5: "5 звёзд",
    4: "4 звезды",
    3: "3 звезды",
    2: "2 звезды",
    1: "1 звезду",
  }.get(stars, "отзыв")


def build_review_reply(stars, buyer: str = "", order_id: str = "",
                        product: str = "", review_text: str = "") -> str:
  """Собирает ответ: позитив для 4–5★, забота/помощь для 1–3★."""
  try:
    n = int(stars or 0)
  except Exception:
    n = 0
  path = POSITIVE_FILE if n >= 4 else NEGATIVE_FILE
  if not path.exists():
    path = POSITIVE_FILE
  text = path.read_text(encoding="utf-8").strip()
  buyer_text = (str(buyer or "").strip() or "покупатель")
  ctx = {
    "buyer": buyer_text,
    "order_id": str(order_id or ""),
    "stars": str(n),
    "stars_text": _stars_text(n),
    "product": str(product or ""),
    "review_text": str(review_text or ""),
  }
  for key, value in ctx.items():
    text = text.replace("{" + key + "}", value)
  return text
