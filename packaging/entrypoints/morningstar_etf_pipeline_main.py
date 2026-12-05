from multiprocessing import freeze_support

import morningstar_etf_pipeline


if __name__ == "__main__":
    freeze_support()
    morningstar_etf_pipeline.main()
