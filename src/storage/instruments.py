from datetime import datetime, timezone

from sqlalchemy import select

from src.storage.database import SessionLocal
from src.storage.models import Instrument


def ensure_instrument(
    symbol: str,
    *,
    asset_class: str = "crypto",
) -> dict:
    """Return a registered instrument, creating it once when absent."""
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be a non-empty string")
    if asset_class not in {"crypto", "equity"}:
        raise ValueError("asset_class must be 'crypto' or 'equity'")

    normalized_symbol = symbol.strip().upper()
    now = datetime.now(timezone.utc).isoformat()

    with SessionLocal.begin() as session:
        instrument = session.execute(
            select(Instrument).where(Instrument.symbol == normalized_symbol)
        ).scalar_one_or_none()
        if instrument is None:
            instrument = Instrument(
                symbol=normalized_symbol,
                asset_class=asset_class,
                active=True,
                created_at=now,
                updated_at=now,
            )
            session.add(instrument)
            session.flush()
        elif instrument.asset_class != asset_class:
            raise ValueError(
                f"Instrument {normalized_symbol} is registered as "
                f"{instrument.asset_class}, not {asset_class}"
            )

        return {
            "id": instrument.id,
            "symbol": instrument.symbol,
            "asset_class": instrument.asset_class,
            "active": instrument.active,
        }


def get_instrument(symbol: str) -> dict | None:
    """Retrieve an instrument by its normalized symbol."""
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be a non-empty string")

    with SessionLocal() as session:
        instrument = session.execute(
            select(Instrument).where(
                Instrument.symbol == symbol.strip().upper()
            )
        ).scalar_one_or_none()
        if instrument is None:
            return None
        return {
            "id": instrument.id,
            "symbol": instrument.symbol,
            "asset_class": instrument.asset_class,
            "active": instrument.active,
        }