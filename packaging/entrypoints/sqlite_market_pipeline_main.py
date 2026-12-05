from multiprocessing import freeze_support

import sqlite_market_pipeline


if __name__ == "__main__":
    freeze_support()
    raise SystemExit(sqlite_market_pipeline.run())
