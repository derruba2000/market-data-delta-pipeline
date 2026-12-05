from multiprocessing import freeze_support

import market_pipeline


if __name__ == "__main__":
    freeze_support()
    raise SystemExit(market_pipeline.run())
