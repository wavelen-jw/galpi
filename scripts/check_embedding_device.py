"""Run before switching an existing CPU index to CUDA or a private API. Synthetic inputs only."""

import argparse
import json
import os

import numpy as np

from galpi.backend import materials
from galpi.core import nemotron

PASSAGES = [
    "해봄시 이동도서관의 첫 운행은 4월 21일이다.",
    "빗물받이 점검은 6월부터 건설과에서 담당한다.",
    "산림휴양시설의 운영비 예산은 250만 원이다.",
    "2027년 시민 강좌 접수는 누리집을 통해 진행한다.",
]
QUERIES = [
    "책을 싣고 마을을 방문하는 날",
    "배수구 관리 부서",
    "숲 체험장 경비",
    "교육 신청 방법",
]


def sample(device):
    os.environ["CHATNEXT_EMBED_DEVICE"] = device
    nemotron.load.cache_clear()
    with nemotron.selected():
        if materials.contract() != nemotron.CONTRACT:
            raise ValueError("Nemotron required")
        return tuple(
            np.stack(materials.embed(texts, role))
            for texts, role in (
                (QUERIES, "query"),
                (PASSAGES, "passage"),
                (["자료.txt " + text for text in PASSAGES], "passage"),
            )
        )


def compare(cpu, gpu):
    lowest = min(
        float(np.min(np.sum(a * b, axis=1))) for a, b in zip(cpu, gpu, strict=True)
    )

    def ranks(sample):
        q, body, named = sample
        return np.stack([np.argmax(q @ p.T, axis=1) for p in (body, named)])

    stable = bool(np.array_equal(ranks(cpu), ranks(gpu)))
    return dict(
        contract=nemotron.CONTRACT.key,
        min_cosine=lowest,
        top1_equal=stable,
        compatible=bool(np.isfinite(lowest) and lowest >= 0.995 and stable),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=["cuda", "api"], default="cuda")
    args = parser.parse_args()
    if args.target == "cuda":
        import torch

        if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
            print(json.dumps(dict(status="NOT_RUN", reason="CUDA_BF16_unavailable")))
            return 2
    result = compare(sample("cpu"), sample(args.target))
    print(json.dumps(result))
    return 0 if result["compatible"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
