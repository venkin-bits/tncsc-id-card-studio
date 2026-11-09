"""Small, dependency-free ONNX reader for the bundled inference graphs.

Only protobuf wire types used by ONNX are supported. Unknown operators are
rejected explicitly; this is not a general-purpose ONNX implementation.
"""
from __future__ import annotations

import struct
from collections import defaultdict
from collections import Counter
from pathlib import Path

import numpy as np


def varint(data, offset=0):
    value = shift = 0
    while offset < len(data):
        byte = data[offset]
        offset += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, offset
        shift += 7
        if shift > 70:
            raise ValueError("Invalid protobuf varint")
    raise ValueError("Truncated protobuf")


def message(data):
    fields = defaultdict(list)
    offset = 0
    while offset < len(data):
        tag, offset = varint(data, offset)
        field, wire = tag >> 3, tag & 7
        if wire == 0:
            value, offset = varint(data, offset)
        elif wire == 2:
            size, offset = varint(data, offset)
            value = data[offset:offset + size]
            offset += size
        elif wire in (1, 5):
            size = 8 if wire == 1 else 4
            value = data[offset:offset + size]
            offset += size
        else:
            raise ValueError(f"Unsupported protobuf wire type {wire}")
        if offset > len(data):
            raise ValueError("Truncated protobuf field")
        fields[field].append(value)
    return fields


def integers(values):
    result = []
    for item in values:
        if isinstance(item, int):
            result.append(item if item < 2**63 else item - 2**64)
        else:
            offset = 0
            while offset < len(item):
                value, offset = varint(item, offset)
                result.append(value if value < 2**63 else value - 2**64)
    return result


DTYPES = {1: np.float32, 2: np.uint8, 3: np.int8, 4: np.uint16,
          5: np.int16, 6: np.int32, 7: np.int64, 9: np.bool_,
          10: np.float16, 11: np.float64, 12: np.uint32, 13: np.uint64}


def tensor(data):
    fields = message(data)
    dtype = fields[2][0]
    shape = integers(fields[1])
    name = fields.get(8, [b""])[0].decode()
    if dtype not in DTYPES:
        raise ValueError(f"Unsupported tensor dtype {dtype}")
    if 9 in fields:
        array = np.frombuffer(fields[9][0], dtype=DTYPES[dtype]).copy()
    elif dtype in (1, 11):
        field = 4 if dtype == 1 else 10
        array = np.frombuffer(b"".join(fields[field]), dtype=DTYPES[dtype]).copy()
    else:
        values = integers(fields.get(7 if dtype == 7 else 5, []))
        if dtype == 10:
            array = np.asarray(values, dtype=np.uint16).view(np.float16)
        else:
            array = np.asarray(values, dtype=DTYPES[dtype])
    return name, array.reshape(shape)


def attribute(data):
    fields = message(data)
    name = fields[1][0].decode()
    kind = fields.get(20, [0])[0]
    if kind == 1 or 2 in fields:
        value = struct.unpack("<f", fields[2][0])[0]
    elif kind == 2 or 3 in fields:
        value = integers(fields[3])[0]
    elif kind == 3 or 4 in fields:
        value = fields[4][0].decode()
    elif kind == 4 or 5 in fields:
        value = tensor(fields[5][0])[1]
    elif kind == 7 or 8 in fields:
        value = integers(fields[8])
    elif kind == 6 or 7 in fields:
        value = np.frombuffer(b"".join(fields[7]), dtype=np.float32)
    else:
        raise ValueError(f"Unsupported attribute {name}: {kind}")
    return name, value


def load_graph(path):
    model = message(Path(path).read_bytes())
    graph = message(model[7][0])
    initializers = dict(tensor(data) for data in graph.get(5, []))
    nodes = []
    for data in graph[1]:
        node = message(data)
        nodes.append({
            "op": node[4][0].decode(),
            "name": node.get(3, [b""])[0].decode(),
            "inputs": [x.decode() for x in node.get(1, [])],
            "outputs": [x.decode() for x in node[2]],
            "attrs": dict(attribute(x) for x in node.get(5, [])),
        })
    metadata = {}
    for data in model.get(14, []):
        pair = message(data)
        metadata[pair[1][0].decode()] = pair[2][0].decode()
    inputs = [message(x)[1][0].decode() for x in graph.get(11, [])]
    outputs = [message(x)[1][0].decode() for x in graph.get(12, [])]
    return nodes, initializers, inputs, outputs, metadata


def _pads(shape, kernel, strides, attrs):
    if attrs.get("auto_pad") in ("SAME_UPPER", "SAME_LOWER"):
        total = [max(0, ((s + t - 1) // t - 1) * t + k - s)
                 for s, k, t in zip(shape[-2:], kernel, strides)]
        before = [p // 2 for p in total]
        if attrs["auto_pad"] == "SAME_LOWER":
            before = [(p + 1) // 2 for p in total]
        return [*before, *(p - b for p, b in zip(total, before))]
    return attrs.get("pads", [0, 0, 0, 0])


def convolution(x, weights, bias, attrs):
    kernel = weights.shape[-2:]
    strides = attrs.get("strides", [1, 1])
    dilations = attrs.get("dilations", [1, 1])
    if dilations != [1, 1]:
        raise ValueError("Dilated convolution is not used by the bundled models")
    pads = _pads(x.shape, kernel, strides, attrs)
    if any(pads):
        x = np.pad(x, ((0, 0), (0, 0), (pads[0], pads[2]), (pads[1], pads[3])))
    windows = np.lib.stride_tricks.sliding_window_view(x, kernel, axis=(-2, -1))
    windows = windows[:, :, ::strides[0], ::strides[1]]
    groups = attrs.get("group", 1)
    if groups == x.shape[1] == weights.shape[0] and weights.shape[1] == 1:
        result = np.einsum("nchwkl,ckl->nchw", windows, weights[:, 0], optimize=False)
    elif groups == 1:
        n, c, h, w, kh, kw = windows.shape
        patches = np.ascontiguousarray(windows.transpose(0, 2, 3, 1, 4, 5))
        result = (patches.reshape(-1, c * kh * kw) @ weights.reshape(weights.shape[0], -1).T)
        result = result.reshape(n, h, w, -1).transpose(0, 3, 1, 2)
    else:
        raise ValueError(f"Unsupported convolution group count: {groups}")
    if bias is not None:
        result = result + bias.reshape(1, -1, 1, 1)
    return result


def _pool(x, attrs, average=False):
    kernel, strides = attrs["kernel_shape"], attrs.get("strides", [1, 1])
    pads = _pads(x.shape, kernel, strides, attrs)
    if attrs.get("ceil_mode", 0):
        raise ValueError("ceil_mode pooling is not used by the bundled models")
    if any(pads):
        if average:
            raise ValueError("Padded average pooling is not used by the bundled models")
        x = np.pad(x, ((0, 0), (0, 0), (pads[0], pads[2]), (pads[1], pads[3])),
                   constant_values=-np.inf)
    windows = np.lib.stride_tricks.sliding_window_view(x, kernel, axis=(-2, -1))
    windows = windows[:, :, ::strides[0], ::strides[1]]
    return (windows.mean if average else windows.max)(axis=(-2, -1))


def _erf(x):
    # Maximum absolute error 1.5e-7 for the A&S 7.1.26 approximation.
    t = 1 / (1 + .3275911 * np.abs(x))
    p = (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t
          - .284496736) * t + .254829592) * t
    return np.sign(x) * (1 - p * np.exp(-x * x))


def evaluate(op, args, attrs):
    x = args[0] if args else None
    if op == "Identity":
        return x
    if op == "Conv":
        return convolution(x, args[1], args[2] if len(args) > 2 else None, attrs)
    if op == "ConvTranspose":
        w = args[1]
        strides = attrs.get("strides", [1, 1])
        if attrs.get("group", 1) != 1 or any(attrs.get("pads", [])):
            raise ValueError("Unsupported transposed convolution")
        sh, sw = strides
        kh, kw = w.shape[-2:]
        result = np.zeros((x.shape[0], w.shape[1], (x.shape[2] - 1) * sh + kh,
                           (x.shape[3] - 1) * sw + kw), dtype=np.float32)
        flat = x.transpose(0, 2, 3, 1)
        for row in range(kh):
            for col in range(kw):
                result[:, :, row::sh, col::sw] += (flat @ w[:, :, row, col]).transpose(0, 3, 1, 2)
        if len(args) > 2:
            result += args[2].reshape(1, -1, 1, 1)
        return result
    if op == "Add":
        return x + args[1]
    if op == "Sub":
        return x - args[1]
    if op == "Mul":
        return x * args[1]
    if op == "Div":
        return x / args[1]
    if op == "Pow":
        return np.power(x, args[1])
    if op == "Sqrt":
        return np.sqrt(x)
    if op == "Relu":
        return np.maximum(x, 0)
    if op == "HardSigmoid":
        return np.clip(x * attrs.get("alpha", .2) + attrs.get("beta", .5), 0, 1)
    if op == "Sigmoid":
        return 1 / (1 + np.exp(np.clip(-x, -80, 80)))
    if op == "Erf":
        return _erf(x)
    if op in ("MaxPool", "AveragePool"):
        return _pool(x, attrs, op == "AveragePool")
    if op == "GlobalAveragePool":
        return x.mean(axis=tuple(range(2, x.ndim)), keepdims=True)
    if op == "ReduceMean":
        axes = attrs.get("axes", args[1].tolist() if len(args) > 1 else None)
        return x.mean(axis=tuple(axes) if axes is not None else None,
                      keepdims=bool(attrs.get("keepdims", 1)))
    if op == "Concat":
        return np.concatenate(args, axis=attrs["axis"])
    if op == "Resize":
        if attrs.get("mode") != "nearest" or attrs.get("coordinate_transformation_mode") != "asymmetric":
            raise ValueError("Unsupported Resize mode")
        scales = args[2]
        result = x
        for axis, scale in enumerate(scales):
            if float(scale) != int(scale):
                raise ValueError("Unsupported fractional nearest Resize")
            if int(scale) != 1:
                result = np.repeat(result, int(scale), axis=axis)
        return result
    if op == "BatchNormalization":
        scale, bias, mean, variance = [a.reshape(1, -1, 1, 1) for a in args[1:5]]
        return (x - mean) / np.sqrt(variance + attrs.get("epsilon", 1e-5)) * scale + bias
    if op == "Shape":
        return np.array(x.shape, dtype=np.int64)
    if op == "Slice":
        starts, ends = args[1:3]
        axes = args[3] if len(args) > 3 else range(len(starts))
        steps = args[4] if len(args) > 4 else [1] * len(starts)
        slices = [slice(None)] * x.ndim
        for start, end, axis, step in zip(starts, ends, axes, steps):
            slices[int(axis)] = slice(int(start), int(end), int(step))
        return x[tuple(slices)]
    if op == "Squeeze":
        axes = attrs.get("axes", args[1].tolist() if len(args) > 1 else None)
        return np.squeeze(x, axis=tuple(axes) if axes is not None else None)
    if op == "Unsqueeze":
        axes = attrs.get("axes", args[1].tolist() if len(args) > 1 else [])
        return np.expand_dims(x, tuple(axes))
    if op == "Reshape":
        shape = [int(size) if size else x.shape[i] for i, size in enumerate(args[1])]
        return x.reshape(shape)
    if op == "Transpose":
        return x.transpose(attrs.get("perm"))
    if op == "MatMul":
        return x @ args[1]
    if op == "Softmax":
        axis = attrs.get("axis", -1)
        exp = np.exp(x - np.max(x, axis=axis, keepdims=True))
        return exp / exp.sum(axis=axis, keepdims=True)
    raise ValueError(f"Unsupported ONNX operator: {op}")


class NumpySession:
    """Execute these fixed FP16 graphs using FP32 NumPy CPU arithmetic."""

    def __init__(self, path):
        self.nodes, self.weights, self.inputs, self.outputs, self.metadata = load_graph(path)
        self.weights = {k: v.astype(np.float32) if v.dtype.kind == "f" else v
                        for k, v in self.weights.items()}
        self.uses = Counter(k for n in self.nodes for k in n["inputs"] if k)

    def run(self, array):
        values = {**self.weights, self.inputs[0]: np.asarray(array, dtype=np.float32)}
        uses = self.uses.copy()
        for node in self.nodes:
            try:
                args = [values[k] if k else None for k in node["inputs"]]
                result = evaluate(node["op"], args, node["attrs"])
                if len(node["outputs"]) != 1:
                    raise ValueError("Multi-output node is unsupported")
                values[node["outputs"][0]] = result
            except Exception as exc:
                raise RuntimeError(f"ONNX {node['op']} ({node['name']}): {exc}") from exc
            for key in node["inputs"]:
                uses[key] -= 1
                if uses[key] == 0 and key not in self.outputs:
                    values.pop(key, None)
        return [values[k] for k in self.outputs]
