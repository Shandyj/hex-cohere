#!/usr/bin/env python3
"""Build Hex's full Metal pack in the upstream tools/export.py environment.

Pass the upstream q8/q8 and fp16/fp16 export directories and a fresh output
directory. Preserve the original q8 encoder and vocabulary projection. Only
the decoder's six repeated projections are repacked from their fp16 source.
Hex verifies the complete result against bundle.rs at installation.
"""

import argparse
import json
import math
from pathlib import Path
import shutil
import sys
import tempfile

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent / "cohere-metal" / "tools"))
from export import quantize_q4


def copy_prefix(source, dest, size):
    while size:
        block = source.read(min(size, 1024 * 1024))
        if not block:
            raise ValueError("Incomplete q8 weights")
        dest.write(block)
        size -= len(block)


def pack(q8: Path, fp16: Path, output: Path) -> None:
    if output.exists():
        raise FileExistsError(output)
    index = json.loads((q8 / "index.json").read_text())
    original = json.loads((fp16 / "index.json").read_text())
    config = index["config"]
    if (config["model"] != "CohereLabs/cohere-transcribe-2.0"
            or config["encoder_quant"] != "q8" or config["decoder_quant"] != "q8"
            or original["config"] != dict(config, encoder_quant="fp16", decoder_quant="fp16")):
        raise ValueError("Expected matching full q8 and fp16 exports")

    # Keep the encoder bit-exact. Requantizing via fp16 can round weights
    # differently from quantizing the original checkpoint directly.
    start = index["tensors"]["dec.0.self.qkv.w"]["offset"]
    tensors = {k: v for k, v in index["tensors"].items() if v["offset"] < start}
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        folder = Path(tmp) / "packed"
        folder.mkdir()
        with (folder / "weights.bin").open("wb") as dst:
            with (q8 / "weights.bin").open("rb") as src:
                copy_prefix(src, dst, start)

            def write(name, dtype, data, shape=None):
                dst.write(bytes(-dst.tell() % 256))
                tensors[name] = {"offset": dst.tell(), "shape": shape or list(data.shape), "dtype": dtype}
                data.tofile(dst)

            # Stream one matrix at a time in the original tensor order.
            with (fp16 / "weights.bin").open("rb") as src:
                for name, entry in original["tensors"].items():
                    if name in tensors:
                        continue
                    if not name.startswith("dec."):
                        raise ValueError(f"Unexpected tensor {name}")
                    src.seek(entry["offset"])
                    shape = entry["shape"]
                    dtype = entry["dtype"]
                    data = np.fromfile(src, {"f16": "<f2", "f32": "<f4"}[dtype],
                                       count=math.prod(shape)).reshape(shape)
                    if dtype == "f16":
                        weights, scales = quantize_q4(data)
                        write(name, "q4", weights, shape)
                        write(name + ".s", "f16", scales)
                    else:
                        write(name, dtype, data)
            dst.write(bytes(-dst.tell() % 16384))

        config["decoder_quant"] = "mixed"
        index["tensors"] = tensors
        (folder / "index.json").write_text(json.dumps(index, indent=1))
        shutil.copyfile(q8 / "vocab.json", folder / "vocab.json")
        folder.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("q8", type=Path)
    parser.add_argument("fp16", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    pack(args.q8, args.fp16, args.output)
