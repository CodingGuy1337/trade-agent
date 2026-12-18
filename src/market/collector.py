
import logging
import time

from src.storage.database import (
    initialize_database,
    save_observation
)

from src.market.alpaca_client import get_btc_quote
from src.market.candle_builder import update_candles

POLL_INTERVAL = 10

CANDLE_TIMEFRAMES = [1, 5, 15, 60]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)


def run_collector():
    initialize_database()

    logging.info("Market data collector started.")

    while True:
        cycle_start = time.monotonic()

        try:
            # 1. Collect market quote.
            quote = get_btc_quote()

            # 2. Store raw observation.
            save_observation(quote)

            logging.info(
                "%s | Bid: %.2f | Ask: %.2f | Midpoint: %.2f",
                quote["symbol"],
                quote["bid"],
                quote["ask"],
                quote["midpoint"]
            )

            # 3. Incrementally update candles.
            processed = update_candles(
                quote,
                CANDLE_TIMEFRAMES
            )

            for timeframe in processed:
                logging.info(
                    "%s | %d-minute candle updated",
                    quote["symbol"],
                    timeframe
                )

        except Exception:
            logging.exception("Market collection cycle failed.")

        # 4. Maintain polling interval.
        elapsed = time.monotonic() - cycle_start

        sleep_time = max(
            0,
            POLL_INTERVAL - elapsed
        )

        time.sleep(sleep_time)


if __name__ == "__main__":
    try:
        run_collector()

    except KeyboardInterrupt:
        logging.info("Market data collector stopped.")
