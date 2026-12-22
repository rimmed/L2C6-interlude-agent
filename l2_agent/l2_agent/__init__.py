"""
The agent-player (``python -m l2_agent``).

numpy's OpenBLAS starts a thread per core at import and the agent's matrices are tiny (the combat model runs in
onnxruntime with its own single thread): one BLAS thread is enough. Set before numpy is imported; an explicit
``OPENBLAS_NUM_THREADS`` wins.
"""

import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
