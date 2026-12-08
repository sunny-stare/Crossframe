"""Pure failure clustering via taxonomy tag counts and TF-IDF + KMeans on rationales."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from sklearn.cluster import KMeans  # type: ignore[import-untyped]  # no stubs
from sklearn.feature_extraction.text import TfidfVectorizer  # type: ignore[import-untyped]

if TYPE_CHECKING:
    from collections.abc import Sequence

    from numpy.typing import NDArray


@dataclass(frozen=True)
class TagCluster:
    """Primary failure cluster grouped by taxonomy error tag."""

    tag_key: str
    count: int


@dataclass(frozen=True)
class RationaleCluster:
    """Secondary failure cluster computed from TF-IDF + KMeans over review rationales."""

    cluster_id: int
    top_terms: tuple[str, ...]
    count: int
    sample_rationales: tuple[str, ...]


def cluster_error_tags(tag_keys: Sequence[str]) -> tuple[TagCluster, ...]:
    """Count taxonomy error tags sorted by frequency descending, then key ascending."""
    counts = Counter(key for key in tag_keys if key)
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return tuple(TagCluster(tag_key=key, count=cnt) for key, cnt in ordered)


def _fit_tfidf(texts: Sequence[str]) -> tuple[TfidfVectorizer, NDArray[np.float64]]:
    try:
        vec = TfidfVectorizer(stop_words="english", max_features=200)
        matrix = vec.fit_transform(texts).toarray()
        if matrix.shape[1] > 0:
            return vec, np.asarray(matrix, dtype=np.float64)
    except ValueError:
        pass
    vec = TfidfVectorizer(max_features=200)
    matrix = vec.fit_transform(texts).toarray()
    return vec, np.asarray(matrix, dtype=np.float64)


def _top_terms_from_weights(
    weights: NDArray[np.float64],
    feature_names: Sequence[str],
    top_terms_n: int,
) -> tuple[str, ...]:
    top_idx = np.argsort(weights)[::-1][:top_terms_n]
    return tuple(str(feature_names[i]) for i in top_idx if weights[i] > 0)


def _kmeans_clusters(
    cleaned: Sequence[str],
    matrix: NDArray[np.float64],
    feature_names: Sequence[str],
    *,
    k: int,
    top_terms_n: int,
    samples_per_cluster: int,
) -> tuple[RationaleCluster, ...]:
    model = KMeans(n_clusters=k, n_init=10, random_state=42)
    labels = [int(label) for label in model.fit_predict(matrix)]
    centers = np.asarray(model.cluster_centers_, dtype=np.float64)

    clusters: list[RationaleCluster] = []
    for cluster_idx in range(k):
        members = [text for text, lbl in zip(cleaned, labels, strict=True) if lbl == cluster_idx]
        if not members:
            continue
        clusters.append(
            RationaleCluster(
                cluster_id=cluster_idx,
                top_terms=_top_terms_from_weights(centers[cluster_idx], feature_names, top_terms_n),
                count=len(members),
                sample_rationales=tuple(dict.fromkeys(members))[:samples_per_cluster],
            )
        )
    clusters.sort(key=lambda item: (-item.count, item.cluster_id))
    return tuple(clusters)


def cluster_rationales_tfidf(
    rationales: Sequence[str],
    *,
    max_clusters: int = 3,
    top_terms_n: int = 5,
    samples_per_cluster: int = 3,
) -> tuple[RationaleCluster, ...]:
    """Cluster non-empty review rationales using TF-IDF + KMeans with fixed seed."""
    cleaned = [text.strip() for text in rationales if text and text.strip()]
    if len(cleaned) < 2:  # noqa: PLR2004
        return ()

    try:
        vectorizer, matrix = _fit_tfidf(cleaned)
    except ValueError:
        return ()

    feature_names = [str(name) for name in vectorizer.get_feature_names_out()]
    k = min(max_clusters, len(set(cleaned)))
    if k < 2:  # noqa: PLR2004
        return (
            RationaleCluster(
                cluster_id=0,
                top_terms=_top_terms_from_weights(matrix.mean(axis=0), feature_names, top_terms_n),
                count=len(cleaned),
                sample_rationales=tuple(dict.fromkeys(cleaned))[:samples_per_cluster],
            ),
        )
    return _kmeans_clusters(
        cleaned,
        matrix,
        feature_names,
        k=k,
        top_terms_n=top_terms_n,
        samples_per_cluster=samples_per_cluster,
    )
