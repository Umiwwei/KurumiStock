"""向量编码：入库（app/rag/ingest.py）与后续检索共用的编码器。

模型与维度由 RagSettings 提供（ADR 0015：Qwen3-Embedding-0.6B，1024 维，CPU，float32）。

**必须显式 float32 加载**：Qwen3 的 config 写的是 bfloat16，不指定 dtype 时 transformers 会按 config 加载，
在 CPU 上比 float32 慢 3–4 倍（ADR 0015 实测查询 p50/p95 902/1455 ms vs 159/203 ms，建索引 6.3 s/块 vs
217 ms/块）。这里按 float32 加载并断言参数确实是 float32，仍不是就报错，而不是悄悄按 bf16 跑。

torch / sentence-transformers 是可选依赖（agent/pyproject.toml 的 rag extra，torch 约 1 GB）：只在构造函数里
惰性 import，所以没装 rag extra 时 `import app.rag.encoder` 仍然可用（单测用假编码器就能跑），
真的加载模型时才抛带安装提示的 RuntimeError。
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from typing import Any, Protocol

# 与 agent/db/rag/V1__chunk.sql 的 vector(1024) 对齐（ADR 0015）；CLI 实际以 RagSettings.rag_embedding_dim 为准
DEFAULT_EMBEDDING_DIM = 1024
# 一批编码多少块：Qwen3-0.6B 在 CPU 上 batch 16 的内存、耗时都合适（ADR 0015 的选型脚本同口径）
DEFAULT_BATCH_SIZE = 16

_MISSING_DEPS_HINT = (
    "缺少向量编码依赖（torch / sentence-transformers）：请用 `uv sync --extra rag` 安装 rag extra"
    "（只有真实入库/检索需要，fake encoder 的单测不需要）。"
)


class EmbeddingEncoder(Protocol):
    """编码器接口：真实模型与测试里的假编码器都实现它（入库不关心底层是哪个模型）。

    约定：encode 返回 len(texts) 个 dim 维向量；真实模型的向量已归一化（余弦相似度直接用点积）。
    """

    model_name: str
    dim: int

    def encode(self, texts: Sequence[str], *, batch_size: int | None = None) -> list[list[float]]:
        """编码一批文本，返回 len(texts) 个 dim 维向量。"""
        ...


def _import_encoder_dependencies() -> tuple[Any, Any]:
    """惰性 import torch 与 sentence-transformers；没装 rag extra 时给带安装提示的 RuntimeError。"""
    try:
        import torch
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise RuntimeError(_MISSING_DEPS_HINT) from exc
    return torch, SentenceTransformer


class SentenceTransformerEncoder:
    """CPU 上的 sentence-transformers 编码器，显式 float32（ADR 0015）。"""

    def __init__(
        self,
        model_name: str,
        *,
        dim: int = DEFAULT_EMBEDDING_DIM,
        batch_size: int = DEFAULT_BATCH_SIZE,
        device: str = "cpu",
    ) -> None:
        """model_name 可以是 HF 模型名，也可以是本地模型目录（离线缓存时用后者）。"""
        if dim < 1:
            raise ValueError("dim 必须大于 0")
        if batch_size < 1:
            raise ValueError("batch_size 必须大于 0")
        self.model_name = model_name
        self.dim = dim
        self.batch_size = batch_size
        self.device = device
        started = time.perf_counter()
        torch, sentence_transformer = _import_encoder_dependencies()
        # torch / transformers 的首次 import 在冷启动时可能很慢，单独计时，不和模型加载混在一起
        self.import_s = time.perf_counter() - started
        started = time.perf_counter()
        self._model = self._load(torch, sentence_transformer)
        self.load_s = time.perf_counter() - started

    @staticmethod
    def _non_float32_parameter_dtypes(model: Any, torch: Any) -> set[Any]:
        """模型参数里不是 float32 的 dtype 集合（全量检查：Qwen3-0.6B 只有 300+ 个参数张量，遍历成本可忽略）。"""
        return {parameter.dtype for parameter in model.parameters() if parameter.dtype != torch.float32}

    def _load(self, torch: Any, sentence_transformer: Any) -> Any:
        model = sentence_transformer(
            self.model_name, device=self.device, model_kwargs={"dtype": torch.float32}
        )
        # 旧版 transformers 不认 model_kwargs 里的 dtype（只认 torch_dtype）：回退重载一次，和 ADR 0015 的
        # evals/retrieval/compare.py 同口径；避免「以为指定了 float32、实际按 config 的 bfloat16 跑」
        if self._non_float32_parameter_dtypes(model, torch):
            model = sentence_transformer(
                self.model_name, device=self.device, model_kwargs={"torch_dtype": torch.float32}
            )
        mismatched = self._non_float32_parameter_dtypes(model, torch)
        if mismatched:
            raise RuntimeError(
                f"{self.model_name} 未按 float32 加载（非 float32 参数 dtype："
                f"{sorted(str(dtype) for dtype in mismatched)}）：CPU 上 bf16 会慢 3–4 倍（ADR 0015）"
            )
        actual_dim = self._embedding_dim(model)
        if actual_dim is not None and actual_dim != self.dim:
            raise RuntimeError(
                f"{self.model_name} 的向量维度是 {actual_dim}，配置的 RAG_EMBEDDING_DIM 是 {self.dim}："
                "改维度要同步改 rag.chunk.embedding 的列宽"
            )
        return model

    @staticmethod
    def _embedding_dim(model: Any) -> int | None:
        """sentence-transformers 6.x 把方法改名成 get_embedding_dimension，旧版是 get_sentence_embedding_dimension。"""
        get_dim = getattr(model, "get_embedding_dimension", None) or getattr(
            model, "get_sentence_embedding_dimension", None
        )
        return get_dim() if get_dim is not None else None

    def encode(self, texts: Sequence[str], *, batch_size: int | None = None) -> list[list[float]]:
        """批量编码并归一化；输出维度/dtype 与配置对不上就报错，避免静默写出错误向量。"""
        import numpy as np  # numpy 由 rag extra 带入，模块顶层不 import

        items = list(texts)
        if not items:
            return []
        size = self.batch_size if batch_size is None else batch_size
        if size < 1:
            raise ValueError("batch_size 必须大于 0")
        vectors = np.asarray(
            self._model.encode(
                items,
                batch_size=size,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
        )
        # sentence-transformers 6.x 的 encode 即使模型权重是 float32 也会返回 float64；pgvector 列是
        # vector(1024)（float32），这里显式收敛到 float32。dtype 检查必须放在 astype 之前才真正生效：
        # 非浮点输出（例如整型）说明模型/后处理不对，直接报错；astype 之后 dtype 必然是 float32，不再重复断言。
        if vectors.shape != (len(items), self.dim):
            raise RuntimeError(f"编码输出形状 {vectors.shape} 与预期 ({len(items)}, {self.dim}) 不一致")
        if not np.issubdtype(vectors.dtype, np.floating):
            raise RuntimeError(f"编码输出 dtype 是 {vectors.dtype}，预期浮点（float32/float64）")
        if vectors.dtype != np.float32:
            vectors = vectors.astype(np.float32, copy=False)
        return vectors.tolist()
