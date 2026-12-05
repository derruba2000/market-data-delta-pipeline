from multiprocessing import freeze_support

import security_reference_pipeline


if __name__ == "__main__":
    freeze_support()
    raise SystemExit(security_reference_pipeline.run())
