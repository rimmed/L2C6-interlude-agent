"""
Parity of the game reference on recorded sessions: the training features and the model's logits are the same bit for
bit whether the skills' and monsters' records come from the XML datapack or from ``gameref.npz``.

Each source runs in a process of its own (the data modules load once per process)::

    python -m l2_NN.tools.gameref_parity [--data ../l2jc6_playeractions_cleaned.parquet] [--samples 3000]

It builds :class:`Lineage2EventDataset` over the recorded player actions (the demonstrations the model learnt from),
keeps every per-event feature array and the ONNX model's three logit heads for ``--samples`` windows spread over
the data, and compares the two runs with ``np.array_equal`` (no tolerance). Exit code 0 when everything matches.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA = PROJECT_ROOT.parent / "l2jc6_playeractions_cleaned.parquet"
DEFAULT_MODEL = PROJECT_ROOT / "checkpoints" / "agent" / "combat_policy.onnx"


def _run(data: Path, model: Path, samples: int, out: Path) -> None:
    """In this process (its ``L2_DATA_SOURCE``): the features of ``data`` and the model's logits, into ``out``."""
    import onnxruntime as ort  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    from l2_client.tools.data import gameref  # noqa: PLC0415
    from l2_NN.dataloader import dataloder as dl  # noqa: PLC0415

    meta = json.loads(model.with_suffix(".json").read_text())
    ds = dl.Lineage2EventDataset(pd.read_parquet(data), seq_len=meta["seq_len"], max_mobs=meta["max_mobs"],
                                 max_skills=meta["max_skills"])
    arrays = {f"feature_{k}": v for k, v in vars(ds.features).items() if isinstance(v, np.ndarray)}
    columns = {key: dl.feature_columns(meta["features"][name], current)
               for key, name, current in (("player_state", "player", dl.PLAYER_FEATURE_NAMES),
                                          ("mobs_matrix", "mob", dl.MOB_FEATURE_NAMES),
                                          ("skills_matrix", "skill", dl.SKILL_FEATURE_NAMES))}
    so = ort.SessionOptions()
    so.intra_op_num_threads = 1
    session = ort.InferenceSession(str(model), so, providers=["CPUExecutionProvider"])
    names = [i.name for i in session.get_inputs()]
    picks = np.linspace(0, len(ds) - 1, num=min(samples, len(ds))).astype(int)
    logits: list[list[np.ndarray]] = []
    for index in picks:
        w = ds.window(int(index))
        feed = {}
        for name in names:
            x = w[name].numpy()
            if name in columns:
                x = x[..., columns[name]]
            feed[name] = x[None].astype(np.bool_ if name == "seq_mask" else np.float32)
        logits.append(session.run(None, feed))
    for head in range(len(logits[0])):
        arrays[f"logits_{head}"] = np.stack([out_[head][0] for out_ in logits])
    arrays["windows"] = picks
    np.savez(out, **arrays)
    print(f"[{gameref.source()}] {len(ds)} windows, {len(arrays)} arrays, reference {gameref.current_hash()[:12]}",
          flush=True)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m l2_NN.tools.gameref_parity", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data", type=Path, default=DEFAULT_DATA)
    p.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    p.add_argument("--samples", type=int, default=3000)
    p.add_argument("--worker", default="", help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    if args.worker:
        _run(args.data, args.model, args.samples, Path(args.worker))
        return 0

    with tempfile.TemporaryDirectory() as tmp:
        outs = {}
        for source in ("xml", "gameref"):
            outs[source] = Path(tmp) / f"{source}.npz"
            env = {**os.environ, "L2_DATA_SOURCE": source}
            subprocess.run([sys.executable, "-m", "l2_NN.tools.gameref_parity", "--data", str(args.data),
                            "--model", str(args.model), "--samples", str(args.samples),
                            "--worker", str(outs[source])], env=env, cwd=PROJECT_ROOT, check=True)
        a, b = np.load(outs["xml"]), np.load(outs["gameref"])
        bad = [k for k in a.files if k not in b.files or not np.array_equal(a[k], b[k], equal_nan=True)]
        bad += [k for k in b.files if k not in a.files]
        for k in sorted(a.files):
            print(f"  {k:28s} {str(a[k].shape):22s} {a[k].dtype}  {'DIFFERS' if k in bad else 'same'}")
        print("PARITY OK: features and logits are the same bit for bit" if not bad else f"PARITY FAILED: {bad}")
        return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
