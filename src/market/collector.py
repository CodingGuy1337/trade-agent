
import logging
import time
from src.storage.database import initialize_database, save_observation
from src.market.alpaca_client import get_btc_quote

POLL_INTERVAL = 60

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
            quote = get_btc_quote()
            
            save_observation(quote)

            logging.info(
                "%s | Bid: %.2f | Ask: %.2f | Midpoint: %.2f",
                quote["symbol"],
                quote["bid"],
                quote["ask"],
                quote["midpoint"]
            )

        except Exception:
            logging.exception("Failed to retrieve market quote.")

        # Account for request duration so cycles stay approximately
        # 60 seconds apart rather than adding 60 seconds after each request.
        elapsed = time.monotonic() - cycle_start
        sleep_time = max(0, POLL_INTERVAL - elapsed)

        time.sleep(sleep_time)


if __name__ == "__main__":
    try:
        run_collector()
    except KeyboardInterrupt:
        logging.info("Market data collector stopped.")
