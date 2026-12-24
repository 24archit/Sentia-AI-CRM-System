"""How often does search find the right passage?  python -m evals.retrieval

58 questions in English, Hindi, Hinglish and other languages, 15 of which the documents
do not answer. Runs the production embedder, ranking and reranker on an in-memory index.
"""

import asyncio
import json
import time
from collections import defaultdict
from pathlib import Path

from app.config import get_settings
from app.services import vectors
from app.services.ingest.chunker import chunk
from app.services.ingest.parsers import parse_markdown

ROOT = Path(__file__).resolve().parents[2]


async def main():
    s = get_settings()
    s.qdrant_url, s.qdrant_path, s.qdrant_collection = "", ":memory:", "eval"
    cases = json.loads((Path(__file__).parent / "retrieval.json").read_text("utf-8"))["cases"]
    passages = {}
    for file in sorted((ROOT / "server/data/knowledge_base").glob("*/*.md")):
        for piece in chunk(parse_markdown(file.read_text("utf-8")), file.stem[3:].replace("_", " ")):
            passages[f"{len(passages):032x}"] = piece.embed_text
    await vectors.upsert("eval", [(k, t, {"kind": "chunk"}) for k, t in passages.items()])
    await vectors.search("eval", "warm up", 1)
    await vectors.rerank("warm up", ["text"])

    ranks, answered, refused, times = defaultdict(list), [], [], []
    for language, question, expected in cases:
        start = time.perf_counter()
        found = await vectors.search("eval", question, s.rerank_candidates)
        texts = [passages[f[0]] for f in found]
        scores = await vectors.rerank(question, texts)
        threshold = s.rerank_threshold if scores else s.weak_match_threshold
        scores = scores or [f[2] for f in found]
        if s.reranker:
            texts = [t for _, t in sorted(zip(scores, texts, strict=True), key=lambda x: -x[0])]
        times.append(time.perf_counter() - start)
        covered = max(scores) >= threshold
        if not expected:
            refused.append(not covered)
            continue
        answered.append(covered)
        rank = next((n for n, t in enumerate(texts[:5]) if expected.lower() in t.lower()), None)
        ranks[language].append(rank)
        ranks["all"].append(rank)
    print(f"embedder={s.embedder} reranker={s.reranker} passages={len(passages)}")
    for language, r in ranks.items():
        print(f"  {language:9} right passage first {sum(x == 0 for x in r)}/{len(r)}, "
              f"in top five {sum(x is not None for x in r)}/{len(r)}")  # fmt: skip
    print(f"  answerable treated as covered {sum(answered)}/{len(answered)}, "
          f"unanswerable spotted {sum(refused)}/{len(refused)}")  # fmt: skip
    print(f"  median {sorted(times)[len(times) // 2] * 1000:.0f} ms per search")
    await vectors.close()


asyncio.run(main())
