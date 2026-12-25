"""MedCostIQ API — dual-market (US/IN) actuarial medical cost intelligence."""

import os

# numpy and scipy each reserve memory per OpenBLAS thread as they load, one thread per core by default.
# This must be set before either is imported; a value already in the environment wins.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "4")

__version__ = "1.0.0"
