"""Local CPU embedding model for Review Council retrieval. No model API calls.

    python -m app.review.embedding download   # fetch the model once (Docker build, first setup)
"""

import argparse
from importlib.metadata import version
import hashlib
from pathlib import Path


class LocalEmbedder:
    """Pinned English CPU model; download happens only on explicit creation."""

    dimension = 384
    model_name = "BAAI/bge-small-en-v1.5"

    def __init__(self, cache_dir: Path, *, offline: bool = False):
        from fastembed import TextEmbedding

        self.encoder = TextEmbedding(model_name=self.model_name, cache_dir=str(cache_dir),
                                     threads=2, providers=["CPUExecutionProvider"],
                                     local_files_only=offline)
        # Pin the actual downloaded artifacts as well as the package/model name.
        # Upstream model files can change under the same repository name.
        model_dir = Path(self.encoder.model._model_dir)
        digest = hashlib.sha256()
        for name in ("model_optimized.onnx", "tokenizer.json", "tokenizer_config.json",
                     "special_tokens_map.json", "config.json"):
            digest.update(name.encode("utf-8"))
            with (model_dir / name).open("rb") as handle:
                for block in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(block)
        self.artifact_hash = digest.hexdigest()
        self.model_id = f"fastembed-{version('fastembed')}:{self.model_name}:v1:{self.artifact_hash}"

    def _validate_text(self, text: str) -> None:
        if not text.strip():
            raise ValueError("Embedding text must not be blank")
        # FastEmbed 0.9.1's BGE backend exposes its tokenizer. Overflow means the
        # text would be silently truncated, so reject it before inference.
        if self.encoder.model.tokenizer.encode(text).overflowing:
            raise ValueError("Text exceeds the embedding context; use smaller chunks or query")

    def passages(self, texts: list[str]) -> list[list[float]]:
        for text in texts:
            self._validate_text(text)
        return [vector.tolist() for vector in self.encoder.passage_embed(texts, batch_size=16)]

    def query(self, text: str) -> list[float]:
        self._validate_text(text)
        return next(iter(self.encoder.query_embed(text))).tolist()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["download"])
    parser.add_argument("--cache", type=Path, default=Path(".data/models"))
    args = parser.parse_args(argv)
    embedder = LocalEmbedder(args.cache)
    print(f"Embedding model ready: {embedder.model_id}")


if __name__ == "__main__":
    main()
