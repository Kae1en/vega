from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ModelPrice


def compute_cost(db: Session, model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """USD cost for one request. Unpriced and free models cost 0.0."""
    price = db.scalar(select(ModelPrice).where(ModelPrice.model == model))
    if price is None or price.free:
        return 0.0
    return (prompt_tokens * price.input_per_mtok + completion_tokens * price.output_per_mtok) / 1_000_000
