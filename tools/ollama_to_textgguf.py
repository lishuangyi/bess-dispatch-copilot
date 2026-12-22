"""Write a text-only GGUF from Ollama's combined qwen3.5:4b GGUF.

Tensor bytes are copied unchanged; vision tensors and vision metadata are dropped;
rope.dimension_sections is padded to the 4 entries upstream llama.cpp expects.
Usage: PYTHONPATH=/path/to/llama.cpp/gguf-py python tools/ollama_to_textgguf.py SRC DST
"""

import sys

import gguf
from gguf import GGUFValueType as VT

src, dst = sys.argv[1], sys.argv[2]
r = gguf.GGUFReader(src)
arch = "qwen35"
w = gguf.GGUFWriter(dst, arch)

SKIP_PREFIX = (f"{arch}.vision", "general.architecture", "GGUF.")
SKIP_KEYS = {f"{arch}.image_token_id", f"{arch}.vision_start_token_id", f"{arch}.vision_end_token_id"}
PAD4 = {f"{arch}.rope.dimension_sections", f"{arch}.mrope_sections", f"{arch}.rope.mrope_section"}

for key, f in r.fields.items():
    if key.startswith(SKIP_PREFIX) or key in SKIP_KEYS:
        continue
    vtype = f.types[0]
    val = f.contents()
    if key in PAD4:
        val = list(val) + [0] * (4 - len(val))
        w.add_key_value(key, val, VT.ARRAY, sub_type=VT.INT32)
        continue
    if key == f"{arch}.attention.head_count_kv" and vtype == VT.ARRAY:
        w.add_key_value(key, max(val), VT.UINT32)  # upstream: one value; recurrent layers come from the interval
        continue
    if vtype == VT.ARRAY:
        w.add_key_value(key, val, VT.ARRAY, sub_type=f.types[1] if len(f.types) > 1 else None)
    else:
        w.add_key_value(key, val, vtype)

kept = 0
for t in r.tensors:
    if t.name.startswith(("v.", "mm.", "mtp.")):  # vision tower and Ollama's MTP head: not used
        continue
    name = t.name + ".bias" if t.name.endswith(".ssm_dt") else t.name  # upstream name
    w.add_tensor(name, t.data, raw_shape=list(t.data.shape), raw_dtype=t.tensor_type)
    kept += 1

w.write_header_to_file()
w.write_kv_data_to_file()
w.write_tensors_to_file()
w.close()
print("kept tensors:", kept)
