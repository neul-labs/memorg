"""Compare single and batched inserts without an embedding service."""

import argparse
import asyncio
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np

from memorg.vector_store.usearch_vector_store import USearchVectorStore


DIMENSIONS = 1536
QUERIES = 100


async def benchmark(
    mode: str, items: list[tuple[str, list[float], dict | None]], queries: list[list[float]]
) -> None:
    with TemporaryDirectory() as directory:
        path = str(Path(directory) / "vectors.db")
        store = USearchVectorStore(db_path=path, vector_dim=DIMENSIONS)
        start = perf_counter()
        if mode == "single":
            for item in items:
                await store.add_vector(*item)
        else:
            await store.add_vectors(items)
        elapsed = perf_counter() - start

        # Reopen outside the timed sections so a missing index cannot look fast.
        store = USearchVectorStore(db_path=path, vector_dim=DIMENSIONS)
        if len(store.index) != len(items):
            raise RuntimeError("Persisted vector count does not match the input")
        timings = []
        for query in queries:
            start = perf_counter()
            hits = await store.search_nearest(query, limit=10)
            timings.append(perf_counter() - start)
            if not hits:
                raise RuntimeError("Expected a non-empty search result")

        print(
            f"{mode}: {len(items)} vectors, {len(items) / elapsed:.1f} inserts/s, "
            f"median search {median(timings) * 1000:.3f} ms ({len(queries)} queries)"
        )


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=1000, help="vectors to insert per store")
    parser.add_argument("--mode", choices=("single", "batch", "both"), default="both")
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count must be positive")

    rng = np.random.default_rng(42)
    vectors = rng.random((args.count, DIMENSIONS), dtype=np.float32)
    items = [(str(i), vector.tolist(), None) for i, vector in enumerate(vectors)]
    queries = rng.random((QUERIES, DIMENSIONS), dtype=np.float32).tolist()
    modes = ("single", "batch") if args.mode == "both" else (args.mode,)
    for mode in modes:
        await benchmark(mode, items, queries)


if __name__ == "__main__":
    asyncio.run(main())
