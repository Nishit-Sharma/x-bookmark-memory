# ruff: noqa: E501 - the embedded self-contained HTML keeps CSS and JavaScript compact.

from __future__ import annotations

import html
import importlib
import json
import math
import os
import re
import sqlite3
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from xbookmark.db import ArchiveDB
from xbookmark.index.embeddings import (
    EmbeddingModelUnavailable,
    OptionalFeatureUnavailable,
    Siglip2VisualProvider,
)
from xbookmark.index.visual import LanceVisualIndex


@dataclass(frozen=True)
class MemoryMapResult:
    path: Path
    bookmarks: int
    dimensions: int
    clusters: int


_COLORS = (
    "#77ddff",
    "#46a6ff",
    "#8f7cff",
    "#d875ff",
    "#ff6f91",
    "#ff8b5e",
    "#ffc45f",
    "#58e0d0",
    "#5bbf94",
    "#a6b7cb",
)

_STOPWORDS = {
    "about",
    "after",
    "again",
    "also",
    "been",
    "before",
    "being",
    "bookmark",
    "bookmarks",
    "built",
    "could",
    "from",
    "have",
    "here",
    "https",
    "into",
    "just",
    "like",
    "made",
    "more",
    "much",
    "need",
    "only",
    "really",
    "than",
    "that",
    "their",
    "them",
    "then",
    "there",
    "these",
    "they",
    "this",
    "through",
    "with",
    "what",
    "when",
    "where",
    "which",
    "will",
    "would",
    "your",
}


def _optional_module(name: str, feature: str) -> Any:
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        raise OptionalFeatureUnavailable(feature, extra="search") from exc


def _tweet_vectors(index_dir: Path) -> tuple[list[str], Any, int]:
    lancedb = _optional_module("lancedb", "bookmark memory map")
    np = _optional_module("numpy", "bookmark memory map")
    try:
        table = lancedb.connect(str(index_dir)).open_table("documents")
    except Exception as exc:
        raise RuntimeError("semantic index is not built; run xbookmark reindex") from exc
    rows = table.to_arrow().to_pylist()
    path = index_dir.parent / "archive.sqlite3"
    if not path.exists():
        raise RuntimeError("memory map requires canonical archive for evidence validation")
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        current = dict(
            connection.execute(
                "SELECT document_id,content_hash FROM documents WHERE active=1 AND kind='tweet'"
            )
        )
    finally:
        connection.close()
    rows = [
        row
        for row in rows
        if current.get(str(row.get("document_id", "")).split("#chunk:", 1)[0])
        == row.get("content_hash")
    ]
    tweets = [
        row
        for row in rows
        if str(row.get("kind") or "tweet") == "tweet"
        and str(row.get("document_id") or "").split("#chunk:", 1)[0]
        == f"tweet:{row.get('parent_tweet_id')}"
    ]
    groups: dict[str, list[Any]] = {}
    models = {str(row.get("model_id")) for row in tweets}
    if len(models) > 1:
        raise RuntimeError("memory map text index has mixed models; explicit full rebuild required")
    for row in tweets:
        groups.setdefault(str(row["parent_tweet_id"]), []).append(row["vector"])
    if len(groups) < 3:
        raise RuntimeError("bookmark memory map needs at least three indexed bookmarks")
    ids = list(groups)
    vectors = np.asarray([np.mean(groups[key], axis=0) for key in ids], dtype=np.float32)
    if vectors.ndim != 2 or vectors.shape[1] < 3:
        raise RuntimeError("semantic index vectors must have at least three dimensions")
    return ids, vectors, int(vectors.shape[1])


def _normalize_rows(np: Any, values: Any) -> Any:
    lengths = np.linalg.norm(values, axis=1, keepdims=True)
    return values / np.maximum(lengths, 1e-12)


def _fused_vectors(
    np: Any,
    index_dir: Path,
    tweet_ids: list[str],
    texts: list[str],
    text_vectors: Any,
) -> tuple[Any, dict[str, str], int]:
    provider = Siglip2VisualProvider()
    rows = LanceVisualIndex(index_dir, provider).image_vectors()
    connection = sqlite3.connect(
        (index_dir.parent / "archive.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
    )
    try:
        current_media = {
            str(row[0]): (str(row[1]), str(row[2]))
            for row in connection.execute(
                "SELECT media_id,tweet_id,file_sha256 FROM media WHERE active=1 AND "
                "file_sha256 IS NOT NULL"
            )
        }
    finally:
        connection.close()
    by_tweet: dict[str, list[dict[str, Any]]] = {}
    wanted = set(tweet_ids)
    for row in rows:
        tweet_id = str(row.get("parent_tweet_id") or "")
        if (
            tweet_id in wanted
            and current_media.get(str(row.get("media_id")))
            == (tweet_id, str(row.get("source_hash")))
            and str(row.get("text_model_id")) == provider.text_model_id
            and str(row.get("image_model_id")) == provider.image_model_id
            and int(row.get("dimension", 0)) == provider.dimension
        ):
            by_tweet.setdefault(tweet_id, []).append(row)

    shared: list[Any] = []
    best_images: dict[str, str] = {}
    for tweet_id, text in zip(tweet_ids, texts, strict=True):
        images = sorted(by_tweet.get(tweet_id, []), key=lambda row: str(row["media_id"]))
        if images:
            image_vectors = np.asarray([row["vector"] for row in images], dtype=np.float32)
            centroid = _normalize_rows(np, image_vectors.mean(axis=0, keepdims=True))[0]
            image_vectors = _normalize_rows(np, image_vectors)
            best = int(np.argmax(image_vectors @ centroid))
            best_images[tweet_id] = str(images[best]["media_id"])
            shared.append(centroid)
        else:
            shared.append(np.asarray(provider.query_embed(text), dtype=np.float32))

    shared_vectors = _normalize_rows(np, np.stack(shared))
    fused = np.concatenate(
        (
            math.sqrt(0.4) * _normalize_rows(np, text_vectors),
            math.sqrt(0.6) * shared_vectors,
        ),
        axis=1,
    )
    return fused, best_images, int(fused.shape[1])


def _map_vectors(
    np: Any,
    index_dir: Path,
    tweet_ids: list[str],
    texts: list[str],
    text_vectors: Any,
) -> tuple[Any, dict[str, str], int]:
    try:
        return _fused_vectors(np, index_dir, tweet_ids, texts, text_vectors)
    except (
        EmbeddingModelUnavailable,
        OptionalFeatureUnavailable,
        OSError,
        RuntimeError,
        ValueError,
    ):
        return text_vectors, {}, int(text_vectors.shape[1])


def _project(np: Any, vectors: Any) -> Any:
    centered = vectors - vectors.mean(axis=0, keepdims=True)
    covariance = centered.T @ centered / max(len(centered) - 1, 1)
    eigenvalues, eigenvectors = np.linalg.eigh(covariance)
    order = np.argsort(eigenvalues)[-3:][::-1]
    basis = eigenvectors[:, order]
    scale = np.sqrt(np.maximum(eigenvalues[order], 1e-12))
    coordinates = (centered @ basis) / scale
    radii = np.linalg.norm(coordinates, axis=1)
    outer = float(np.quantile(radii, 0.985)) or 1.0
    coordinates = coordinates / outer * 2.15
    radii = np.linalg.norm(coordinates, axis=1)
    outside = radii > 2.2
    coordinates[outside] *= (2.2 / radii[outside])[:, None]
    return coordinates


def _clusters(np: Any, vectors: Any, count: int) -> Any:
    normalized = _normalize_rows(np, vectors)
    centers = [normalized[0]]
    for _ in range(1, count):
        similarity = normalized @ np.stack(centers).T
        distance = 1.0 - similarity.max(axis=1)
        centers.append(normalized[int(np.argmax(distance))])
    center_matrix = np.stack(centers)
    assignments = np.zeros(len(normalized), dtype=np.int32)
    for _ in range(16):
        updated = np.argmax(normalized @ center_matrix.T, axis=1).astype(np.int32)
        if np.array_equal(updated, assignments):
            break
        assignments = updated
        for cluster in range(count):
            members = normalized[assignments == cluster]
            if len(members):
                center_matrix[cluster] = _normalize_rows(np, members.mean(axis=0, keepdims=True))[0]
    return assignments


def _neighbors(np: Any, vectors: Any, count: int = 8) -> list[list[int]]:
    normalized = _normalize_rows(np, vectors)
    neighbor_count = min(count, len(normalized) - 1)
    output: list[list[int]] = []
    for start in range(0, len(normalized), 128):
        scores = normalized[start : start + 128] @ normalized.T
        for offset, row in enumerate(scores):
            index = start + offset
            row[index] = -math.inf
            candidates = np.argpartition(row, -neighbor_count)[-neighbor_count:]
            ordered = candidates[np.argsort(row[candidates])[::-1]]
            output.append([int(item) for item in ordered])
    return output


def _metadata(db: ArchiveDB) -> dict[str, dict[str, Any]]:
    rows = db.connection.execute(
        """
        SELECT b.tweet_id, b.canonical_url, b.text, b.created_at,
               b.first_bookmarked_at, b.source_revision,
               a.username, a.display_name,
               EXISTS(SELECT 1 FROM media m WHERE m.tweet_id = b.tweet_id) AS has_media,
               EXISTS(SELECT 1 FROM links l WHERE l.tweet_id = b.tweet_id) AS has_link
        FROM bookmarks b
        JOIN authors a ON a.author_id = b.author_id
        WHERE b.is_deleted_upstream = 0
        """
    ).fetchall()
    return {str(row["tweet_id"]): dict(row) for row in rows}


def _cluster_labels(
    metadata: list[dict[str, Any]], assignments: list[int], cluster_count: int
) -> list[str]:
    labels: list[str] = []
    for cluster in range(cluster_count):
        words: Counter[str] = Counter()
        for item, assigned in zip(metadata, assignments, strict=True):
            if assigned != cluster:
                continue
            clean = re.sub(r"https?://\S+|&\w+;", " ", html.unescape(str(item["text"]))).lower()
            words.update(
                token
                for token in re.findall(r"[a-z][a-z0-9-]{2,}", clean)
                if token not in _STOPWORDS and not token.startswith("t.co")
            )
        top = [word for word, _ in words.most_common(2)]
        labels.append(" + ".join(top).title() if top else f"Cluster {cluster + 1}")
    return labels


def _script_json(value: Any) -> str:
    return (
        json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        .replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def build_memory_map(db: ArchiveDB, output: Path) -> MemoryMapResult:
    np = _optional_module("numpy", "bookmark memory map")
    index_dir = db.path.parent / "lancedb"
    tweet_ids, vectors, dimensions = _tweet_vectors(index_dir)
    details_by_id = _metadata(db)
    keep = [index for index, tweet_id in enumerate(tweet_ids) if tweet_id in details_by_id]
    if len(keep) < 3:
        raise RuntimeError(
            "semantic index does not match the bookmark archive; run xbookmark reindex"
        )
    tweet_ids = [tweet_ids[index] for index in keep]
    vectors = vectors[keep]
    details = [details_by_id[tweet_id] for tweet_id in tweet_ids]
    vectors, best_images, dimensions = _map_vectors(
        np,
        index_dir,
        tweet_ids,
        [str(detail["text"]) for detail in details],
        vectors,
    )
    coordinates = _project(np, vectors)
    cluster_count = min(10, max(3, round(math.sqrt(len(tweet_ids) / 18))))
    assignment_array = _clusters(np, vectors, cluster_count)
    assignments = [int(value) for value in assignment_array]
    nearest = _neighbors(np, vectors)
    labels = _cluster_labels(details, assignments, cluster_count)

    revision_order = sorted(
        range(len(details)),
        key=lambda index: int(details[index]["source_revision"] or 0),
        reverse=True,
    )
    recency = [0.0] * len(details)
    for rank, index in enumerate(revision_order):
        recency[index] = 1.0 - rank / max(len(details) - 1, 1)

    bookmarks: list[dict[str, Any]] = []
    for index, (tweet_id, detail) in enumerate(zip(tweet_ids, details, strict=True)):
        bookmarks.append(
            {
                "id": tweet_id,
                "url": str(detail["canonical_url"]),
                "text": str(detail["text"]),
                "author": str(detail["username"]),
                "display": str(detail["display_name"]),
                "date": detail["first_bookmarked_at"] or detail["created_at"] or "",
                "media": bool(detail["has_media"]),
                "visual_media_id": best_images.get(tweet_id),
                "link": bool(detail["has_link"]),
                "position": [round(float(value), 5) for value in coordinates[index]],
                "cluster": assignments[index],
                "recency": round(recency[index], 5),
                "neighbors": nearest[index],
            }
        )
    payload = {
        "bookmarks": bookmarks,
        "clusters": [
            {
                "id": index,
                "label": labels[index],
                "color": _COLORS[index % len(_COLORS)],
                "count": assignments.count(index),
            }
            for index in range(cluster_count)
        ],
        "dimensions": dimensions,
        "generated": str(details[revision_order[0]]["first_bookmarked_at"] or "local archive"),
    }
    document = _HTML.replace("__XBOOKMARK_DATA__", _script_json(payload))
    output = output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(prefix=f".{output.name}.", dir=output.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as temporary:
            temporary.write(document)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_name, output)
    finally:
        Path(temporary_name).unlink(missing_ok=True)
    return MemoryMapResult(output, len(bookmarks), dimensions, cluster_count)


_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="dark">
<meta http-equiv="Content-Security-Policy" content="default-src 'self' data: blob: https://cdn.jsdelivr.net; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src https://cdn.jsdelivr.net">
<title>Bookmark Memory — Semantic Instrument</title>
<style>
:root{--ink:#d8ecff;--muted:#8194a8;--line:rgba(160,201,230,.18);--panel:rgba(10,14,18,.78);--cyan:#72d7ff;--warm:#fff8e8;color-scheme:dark;font-family:Inter,ui-sans-serif,system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:#050708;color:#dbe9f4}
*{box-sizing:border-box}html,body{width:100%;height:100%;margin:0;overflow:hidden;background:#050708}body{position:relative}
button,input,select{font:inherit;color:inherit}button{cursor:pointer}.mono{font-family:"SFMono-Regular",Consolas,"Liberation Mono",monospace;letter-spacing:.08em;text-transform:uppercase}
#stage{position:fixed;inset:0;touch-action:none;outline:none;background:radial-gradient(circle at 50% 48%,#10191f 0,#080b0e 38%,#030405 76%)}
#scene{width:100%;height:100%;display:block;filter:drop-shadow(-1px 0 rgba(0,180,255,.2)) drop-shadow(1px 0 rgba(255,104,72,.13))}
#grain,#vignette,#scanlines{position:fixed;inset:0;pointer-events:none;z-index:4}
#grain{opacity:.055;mix-blend-mode:screen;background-image:url("data:image/svg+xml,%3Csvg viewBox='0 0 180 180' xmlns='http://www.w3.org/2000/svg'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.86' numOctaves='3' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)' opacity='.55'/%3E%3C/svg%3E")}
#vignette{box-shadow:inset 0 0 17vw 7vw rgba(0,0,0,.86);border:1px solid rgba(202,228,242,.14);margin:10px;border-radius:18px}
#scanlines{opacity:.15;background:repeating-linear-gradient(0deg,transparent 0,transparent 3px,rgba(130,191,222,.06) 4px)}
.chrome{position:fixed;z-index:8}.glass{background:linear-gradient(145deg,rgba(20,27,33,.86),rgba(5,8,11,.68));border:1px solid rgba(180,220,242,.2);box-shadow:0 18px 50px rgba(0,0,0,.42),inset 0 1px rgba(255,255,255,.04);backdrop-filter:blur(18px);-webkit-backdrop-filter:blur(18px)}
#brand{top:24px;left:34px;display:grid;gap:5px}.eyebrow{font-size:11px;color:#aacfe2;letter-spacing:.32em}.subline{font-size:9px;color:#607b8e;letter-spacing:.16em}
#telemetry{left:36px;top:50%;transform:translateY(-50%);font-size:9px;line-height:2;color:#6e91a7;white-space:pre}.axis{display:inline-block;width:26px;color:#b9dff1}
#top-controls{top:20px;left:50%;transform:translateX(-50%);height:40px;padding:4px;display:flex;gap:3px;border-radius:22px}.icon-button{width:38px;height:32px;border:0;border-radius:16px;background:transparent;display:grid;place-items:center;color:#bdd2df}.icon-button:hover,.icon-button:focus-visible{background:rgba(135,207,238,.12);outline:1px solid rgba(149,216,244,.35)}.record-dot{width:9px;height:9px;background:#ef5d59;border-radius:50%;box-shadow:0 0 13px #ef5d59}
.corner-button{width:40px;height:40px;border-radius:50%;border:1px solid rgba(177,217,238,.2);background:rgba(7,10,13,.6);display:grid;place-items:center;color:#b7d3e2}.corner-button:hover,.corner-button:focus-visible{background:rgba(91,168,204,.16);outline:1px solid #80caeb}
#help-button{top:24px;right:28px}#settings-button{top:76px;right:28px}
#search-shell{left:50%;bottom:max(24px,env(safe-area-inset-bottom));transform:translateX(-50%);width:min(630px,calc(100vw - 40px));min-height:48px;border-radius:9px;display:grid;grid-template-columns:38px 1fr auto 38px;align-items:center;padding:4px 6px}.search-mark{font-size:20px;color:#87cce9;text-align:center}#search{width:100%;height:38px;border:0;outline:0;background:transparent;font-family:"SFMono-Regular",Consolas,monospace;font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:#e8f6ff}#search::placeholder{color:#718897}#count{font-size:9px;color:#8099a8;white-space:nowrap}.filter-button{border:0;background:transparent;color:#a7c1d0;font-size:17px}
#search-results{position:absolute;left:0;right:0;bottom:56px;padding:8px;border-radius:10px;display:grid;gap:3px;max-height:300px;overflow:auto}.result{border:0;background:transparent;text-align:left;padding:10px;border-radius:7px;color:#d7e7f0}.result:hover,.result:focus-visible{background:rgba(104,181,216,.12);outline:1px solid rgba(127,203,237,.2)}.result b{display:block;font-size:11px}.result span{display:block;color:#7791a1;font-size:10px;margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.hidden{display:none!important}
#inspector{right:7vw;top:19%;width:300px;border-radius:12px;padding:17px;transition:opacity .18s,transform .18s}.inspector-head{display:flex;justify-content:space-between;gap:12px}.label{font-size:9px;color:#8fb2c5;margin-bottom:12px}.author{font-size:12px}.handle{color:#7390a1;font-size:10px}.excerpt{font:12px/1.55 "SFMono-Regular",Consolas,monospace;margin:14px 0;color:#e2edf2;max-height:116px;overflow:hidden}.meta{font-size:9px;color:#7e96a3}.badges{display:flex;gap:5px;margin:12px 0}.badge{padding:3px 7px;border-radius:4px;background:rgba(157,191,208,.12);font-size:9px;color:#a9c5d3}.actions{display:grid;grid-template-columns:1fr 1fr;gap:7px}.action{height:35px;border:1px solid rgba(174,213,232,.2);border-radius:5px;background:rgba(125,169,190,.08);font:10px "SFMono-Regular",Consolas,monospace;letter-spacing:.08em}.action.primary{background:#e9eef0;color:#101416}.action:hover,.action:focus-visible{outline:2px solid #84d6f7;outline-offset:1px}
#settings{right:18px;top:126px;width:285px;max-height:calc(100vh - 160px);overflow:auto;padding:18px;border-radius:12px;transition:transform .2s,opacity .2s}.panel-title{display:flex;align-items:center;justify-content:space-between;font-size:10px;margin-bottom:14px}.setting{display:grid;gap:7px;padding:12px 0;border-top:1px solid rgba(143,185,205,.12);font-size:10px;color:#8fa7b4}.setting label{display:flex;align-items:center;justify-content:space-between}.setting select{background:#0b1115;border:1px solid rgba(162,204,224,.2);padding:8px;border-radius:6px}.setting input[type=range]{width:100%;accent-color:#78d7ff}.switch{width:42px;height:24px;border-radius:13px;border:1px solid rgba(147,198,222,.25);background:#10171b;padding:2px}.switch span{display:block;width:18px;height:18px;border-radius:50%;background:#80939e;transition:transform .15s}.switch.on span{transform:translateX(16px);background:#8de3ff;box-shadow:0 0 10px #5ccfff}
#help{left:50%;top:50%;transform:translate(-50%,-50%);width:min(520px,calc(100vw - 36px));padding:22px;border-radius:14px}.help-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:12px}.help-grid div{padding:10px;border:1px solid rgba(140,191,214,.12);border-radius:7px;font-size:11px;color:#a8bdc8}.help-grid b{display:block;color:#e1edf2;margin-bottom:4px}
#tooltip{pointer-events:none;position:fixed;z-index:12;max-width:270px;padding:9px 11px;border-radius:7px;font-size:10px;color:#dcebf2;transform:translate(12px,12px)}
#status{left:28px;bottom:24px;font-size:8px;color:#587284;letter-spacing:.13em}#render-ready{color:#76d9b0}
#fallback{position:fixed;inset:0;z-index:20;display:grid;place-items:center;padding:24px;background:#050708}.fallback-card{max-width:620px;padding:28px;border-radius:14px}.fallback-card h1{font-weight:500}.fallback-card p{color:#94aab7;line-height:1.6}.fallback-card input{width:100%;padding:12px;background:#090d10;border:1px solid #334957;border-radius:7px}.fallback-list{margin-top:16px;max-height:260px;overflow:auto}.fallback-item{padding:9px 0;border-top:1px solid #1a252c;font-size:12px}
html[data-render-ready=true] #fallback{display:none}#a11y-status{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
@media(max-width:760px){#brand{top:20px;left:22px}.eyebrow{font-size:9px}.subline,#telemetry,#status{display:none}#top-controls{top:16px}#help-button{top:18px;right:18px}#settings-button{top:66px;right:18px}#inspector{left:16px;right:16px;top:auto;bottom:92px;width:auto;max-height:35vh;padding:14px}.excerpt{max-height:72px;margin:9px 0}.actions{grid-template-columns:1fr 1fr}#settings{inset:auto 12px 86px 12px;width:auto;max-height:55vh}#search-shell{bottom:max(20px,env(safe-area-inset-bottom));width:calc(100vw - 24px)}#count{display:none}.help-grid{grid-template-columns:1fr}#vignette{margin:5px;border-radius:13px}}
@media(max-height:520px) and (orientation:landscape){#brand{top:13px}.subline{display:none}#top-controls{top:10px}#help-button{top:12px}#settings-button{top:58px}#inspector{left:auto;right:4vw;top:17%;bottom:auto;width:270px;max-height:62vh}#search-shell{bottom:13px;width:min(540px,55vw)}#status{display:none}}
@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto!important;transition-duration:0s!important}}
</style>
</head>
<body>
<main id="stage" tabindex="0" aria-label="Interactive 3D semantic map of X bookmarks. Drag to orbit, wheel or pinch to zoom, and press slash to search.">
  <canvas id="scene"></canvas>
</main>
<div id="grain"></div><div id="scanlines"></div><div id="vignette"></div>
<header id="brand" class="chrome mono"><div class="eyebrow">Bookmark Memory</div><div class="subline"><span id="brand-count"></span> bookmarks · semantic instrument</div></header>
<pre id="telemetry" class="chrome mono"><span class="axis">DIM</span><span id="dimension-readout"></span>
<span class="axis">X</span><span id="x-readout">+0.00</span>
<span class="axis">Y</span><span id="y-readout">+0.00</span>
<span class="axis">Z</span><span id="z-readout">+0.00</span>

<span class="axis">AZ</span><span id="az-readout">0.0°</span>
<span class="axis">EL</span><span id="el-readout">0.0°</span></pre>
<div id="top-controls" class="chrome glass"><button id="snapshot" class="icon-button" aria-label="Save PNG snapshot">▣</button><button id="orbit-toggle" class="icon-button" aria-label="Toggle ambient orbit"><span class="record-dot"></span></button></div>
<button id="help-button" class="chrome corner-button" aria-label="Show controls">?</button>
<button id="settings-button" class="chrome corner-button" aria-label="Open visualization settings">⌁</button>
<section id="inspector" class="chrome glass hidden" aria-label="Selected bookmark">
  <div class="inspector-head"><div><div class="label mono">Selected bookmark</div><div class="author" id="selected-display"></div><div class="handle" id="selected-author"></div></div><button id="close-inspector" class="icon-button" aria-label="Close bookmark details">×</button></div>
  <div class="excerpt" id="selected-text"></div><div class="meta mono" id="selected-date"></div><div class="badges" id="selected-badges"></div>
  <div class="actions"><button id="open-x" class="action primary">Open X</button><button id="related" class="action">Related (8)</button></div>
</section>
<section id="settings" class="chrome glass hidden" aria-label="Visualization settings">
  <div class="panel-title mono">Instrument controls <button id="close-settings" class="icon-button" aria-label="Close settings">×</button></div>
  <div class="setting"><label>Semantic layer</label><select id="cluster-filter"><option value="all">All clusters</option></select></div>
  <div class="setting"><label>Ambient orbit <button id="ambient-switch" class="switch" role="switch" aria-checked="true"><span></span></button></label></div>
  <div class="setting"><label>Reduced motion <button id="motion-switch" class="switch" role="switch" aria-checked="false"><span></span></button></label></div>
  <div class="setting"><label>Neighbor links <button id="links-switch" class="switch on" role="switch" aria-checked="true"><span></span></button></label></div>
  <div class="setting"><label for="point-scale">Point intensity</label><input id="point-scale" type="range" min="0.65" max="1.65" value="1" step="0.05"></div>
  <div class="setting"><button id="reset-view" class="action">Reset camera</button></div>
</section>
<section id="help" class="chrome glass hidden" aria-label="Map controls"><div class="panel-title mono">Navigation <button id="close-help" class="icon-button" aria-label="Close controls">×</button></div><div class="help-grid"><div><b>Orbit</b>Drag or use arrow keys.</div><div><b>Zoom</b>Wheel, pinch, or + / −.</div><div><b>Select</b>Click, tap, or search.</div><div><b>Focus</b>Enter locks the current target.</div><div><b>Reset</b>Press R at any time.</div><div><b>Search</b>Press / to jump to search.</div></div></section>
<div id="search-shell" class="chrome glass"><div class="search-mark">⌕</div><input id="search" aria-label="Search bookmarks" placeholder="Search bookmark memory…" autocomplete="off"><span id="count" class="mono"></span><button id="filter-button" class="filter-button" aria-label="Open settings">☷</button><div id="search-results" class="glass hidden" role="listbox"></div></div>
<div id="tooltip" class="glass hidden"></div><div id="status" class="chrome mono"><span id="render-ready">● Local</span> · <span id="status-dimensions"></span>D → 3D projection · <span id="sync-state">synced</span></div>
<div id="a11y-status" aria-live="polite"></div>
<section id="fallback"><div class="fallback-card glass"><h1>Bookmark Memory</h1><p>The 3D renderer could not start. Your private bookmark data is still available as searchable text below. The visualization uses a pinned Three.js module and never sends bookmark content to a server.</p><input id="fallback-search" aria-label="Search bookmark fallback" placeholder="Search bookmarks"><div id="fallback-list" class="fallback-list"></div></div></section>
<script id="bookmark-data" type="application/json">__XBOOKMARK_DATA__</script>
<script type="module">
import * as THREE from "https://cdn.jsdelivr.net/npm/three@0.180.0/build/three.module.js";

const data=JSON.parse(document.getElementById("bookmark-data").textContent);
const bookmarks=data.bookmarks,clusters=data.clusters;
const byId=new Map(bookmarks.map((item,index)=>[item.id,index]));
const palette=clusters.map(cluster=>new THREE.Color(cluster.color));
const stage=document.getElementById("stage"),canvas=document.getElementById("scene");
const fallbackList=document.getElementById("fallback-list"),fallbackSearch=document.getElementById("fallback-search");
document.getElementById("brand-count").textContent=bookmarks.length.toLocaleString();
document.getElementById("dimension-readout").textContent=data.dimensions;
document.getElementById("status-dimensions").textContent=data.dimensions;
document.getElementById("count").textContent=`${bookmarks.length.toLocaleString()} / ${data.dimensions}D`;

function fillFallback(query=""){
  const normalized=query.trim().toLowerCase();
  const matches=bookmarks.filter(item=>!normalized||`${item.author} ${item.display} ${item.text}`.toLowerCase().includes(normalized)).slice(0,50);
  fallbackList.replaceChildren(...matches.map(item=>{const row=document.createElement("div");row.className="fallback-item";row.textContent=`@${item.author} — ${item.text}`;return row;}));
}
fallbackSearch.addEventListener("input",()=>fillFallback(fallbackSearch.value));fillFallback();

let renderer;
try{renderer=new THREE.WebGLRenderer({canvas,antialias:true,alpha:true,preserveDrawingBuffer:true,powerPreference:"high-performance"});}
catch(error){document.getElementById("sync-state").textContent="WebGL unavailable";throw error;}
renderer.setClearColor(0x000000,0);renderer.outputColorSpace=THREE.SRGBColorSpace;renderer.toneMapping=THREE.ACESFilmicToneMapping;renderer.toneMappingExposure=1.15;
const scene=new THREE.Scene();scene.fog=new THREE.FogExp2(0x050708,.042);
const camera=new THREE.PerspectiveCamera(22,1,.1,100);camera.position.set(0,0,8.4);
const root=new THREE.Group();scene.add(root);

const positions=new Float32Array(bookmarks.length*3),colors=new Float32Array(bookmarks.length*3),recency=new Float32Array(bookmarks.length),visibility=new Float32Array(bookmarks.length);
bookmarks.forEach((item,index)=>{positions.set(item.position,index*3);colors.set(palette[item.cluster].toArray(),index*3);recency[index]=item.recency;visibility[index]=1;});
const geometry=new THREE.BufferGeometry();geometry.setAttribute("position",new THREE.BufferAttribute(positions,3));geometry.setAttribute("color",new THREE.BufferAttribute(colors,3));geometry.setAttribute("aRecency",new THREE.BufferAttribute(recency,1));geometry.setAttribute("aVisible",new THREE.BufferAttribute(visibility,1));
const material=new THREE.ShaderMaterial({transparent:true,depthWrite:false,vertexColors:true,blending:THREE.AdditiveBlending,uniforms:{uScale:{value:1},uPixelRatio:{value:1}},vertexShader:`attribute float aRecency;attribute float aVisible;varying vec3 vColor;varying float vAlpha;uniform float uScale;uniform float uPixelRatio;void main(){vColor=color;vAlpha=aVisible*(.28+.72*aRecency);vec4 mv=modelViewMatrix*vec4(position,1.0);gl_PointSize=(2.3+3.2*aRecency)*uScale*uPixelRatio*(7.0/-mv.z);gl_Position=projectionMatrix*mv;}`,fragmentShader:`varying vec3 vColor;varying float vAlpha;void main(){float d=length(gl_PointCoord-vec2(.5));if(d>.5)discard;float core=smoothstep(.24,0.0,d);float glow=smoothstep(.5,.08,d)*.38;gl_FragColor=vec4(vColor,(core+glow)*vAlpha);}`});
const points=new THREE.Points(geometry,material);root.add(points);

function circle(radius,segments=160,color=0x8ac9e8,opacity=.11){const values=[];for(let i=0;i<=segments;i++){const angle=i/segments*Math.PI*2;values.push(Math.cos(angle)*radius,Math.sin(angle)*radius,0);}const lineGeometry=new THREE.BufferGeometry();lineGeometry.setAttribute("position",new THREE.Float32BufferAttribute(values,3));return new THREE.Line(lineGeometry,new THREE.LineBasicMaterial({color,transparent:true,opacity,blending:THREE.AdditiveBlending}));}
for(const [radius,rotation] of [[2.25,[0,0,0]],[2.32,[Math.PI/2,0,0]],[2.42,[0,Math.PI/2,0]],[1.72,[.35,.65,.1]],[1.22,[1.1,.15,.5]]]){const ring=circle(radius);ring.rotation.set(...rotation);root.add(ring);}
const shell=new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.SphereGeometry(2.3,28,18)),new THREE.LineBasicMaterial({color:0x78b8d6,transparent:true,opacity:.035,blending:THREE.AdditiveBlending}));root.add(shell);
const box=new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(6.9,6.9,6.9)),new THREE.LineBasicMaterial({color:0x5d8295,transparent:true,opacity:.055}));scene.add(box);
const grid=new THREE.GridHelper(12,24,0x30556a,0x152832);grid.position.y=-2.75;grid.material.transparent=true;grid.material.opacity=.18;scene.add(grid);

clusters.forEach(cluster=>{const members=bookmarks.filter(item=>item.cluster===cluster.id);const center=new THREE.Vector3();members.forEach(item=>center.add(new THREE.Vector3(...item.position)));center.divideScalar(Math.max(members.length,1));let spread=0;members.forEach(item=>spread+=center.distanceTo(new THREE.Vector3(...item.position)));spread=Math.max(.18,spread/Math.max(members.length,1)*.72);const normal=center.clone().normalize();if(!normal.lengthSq())normal.set(0,0,1);for(const factor of [.72,.9,1.08]){const contour=circle(spread*factor,84,cluster.color,.14);contour.position.copy(center);contour.quaternion.setFromUnitVectors(new THREE.Vector3(0,0,1),normal);root.add(contour);}});

const target=new THREE.Group();const targetCore=new THREE.Mesh(new THREE.SphereGeometry(.038,16,12),new THREE.MeshBasicMaterial({color:0xffffff}));const targetRing1=circle(.11,48,0xffffff,.9),targetRing2=circle(.18,48,0x8edfff,.48);target.add(targetCore,targetRing1,targetRing2);target.visible=false;root.add(target);
const neighborGeometry=new THREE.BufferGeometry();neighborGeometry.setAttribute("position",new THREE.BufferAttribute(new Float32Array(8*2*3),3));const neighborLines=new THREE.LineSegments(neighborGeometry,new THREE.LineBasicMaterial({color:0xeaf8ff,transparent:true,opacity:.48,blending:THREE.AdditiveBlending}));neighborLines.visible=false;root.add(neighborLines);

const raycaster=new THREE.Raycaster();raycaster.params.Points.threshold=.075;const pointer=new THREE.Vector2();let selected=-1,hovered=-1,dragging=false,moved=false,startX=0,startY=0,lastX=0,lastY=0,targetX=-.28,targetY=.46,zoom=8.4,ambient=true,links=true,reduced=matchMedia("(prefers-reduced-motion: reduce)").matches,lastTime=performance.now();
const inspector=document.getElementById("inspector"),tooltip=document.getElementById("tooltip"),a11y=document.getElementById("a11y-status");

function selectedPosition(index){return new THREE.Vector3(...bookmarks[index].position);}
function updateNeighborLines(){if(selected<0||!links){neighborLines.visible=false;return;}const values=neighborGeometry.attributes.position.array,origin=bookmarks[selected].position;bookmarks[selected].neighbors.forEach((neighbor,offset)=>{values.set(origin,offset*6);values.set(bookmarks[neighbor].position,offset*6+3);});neighborGeometry.attributes.position.needsUpdate=true;neighborLines.visible=true;}
function badges(item){const nodes=[];for(const [show,label] of [[item.link,"LINK"],[item.media,"MEDIA"]])if(show){const node=document.createElement("span");node.className="badge mono";node.textContent=label;nodes.push(node);}return nodes;}
function safeXUrl(raw){try{const url=new URL(raw);return url.protocol==="https:"&&["x.com","twitter.com"].includes(url.hostname)?url.href:null;}catch{return null;}}
function setSelected(index,{focus=true}={}){if(index<0||index>=bookmarks.length)return;selected=index;const item=bookmarks[index];target.position.fromArray(item.position);target.visible=true;updateNeighborLines();document.getElementById("selected-display").textContent=item.display;document.getElementById("selected-author").textContent=`@${item.author}`;document.getElementById("selected-text").textContent=item.text;document.getElementById("selected-date").textContent=(item.date||"Saved locally").replace("T"," ").slice(0,16);document.getElementById("selected-badges").replaceChildren(...badges(item));inspector.classList.remove("hidden");a11y.textContent=`Selected bookmark by ${item.display}: ${item.text}`;const state=new URLSearchParams(location.hash.slice(1));state.set("id",item.id);history.replaceState(null,"",`#${state}`);if(focus){const direction=selectedPosition(index).normalize();const spherical=new THREE.Spherical().setFromVector3(direction);targetY=-spherical.theta;targetX=Math.max(-1.25,Math.min(1.25,spherical.phi-Math.PI/2));}}
function clearSelected(){selected=-1;target.visible=false;neighborLines.visible=false;inspector.classList.add("hidden");const state=new URLSearchParams(location.hash.slice(1));state.delete("id");history.replaceState(null,"",state.size?`#${state}`:location.pathname);}
document.getElementById("open-x").addEventListener("click",()=>{if(selected<0)return;const url=safeXUrl(bookmarks[selected].url);if(url)window.open(url,"_blank","noopener,noreferrer");});
document.getElementById("related").addEventListener("click",()=>{if(selected>=0)setSelected(bookmarks[selected].neighbors[0]);});document.getElementById("close-inspector").addEventListener("click",clearSelected);

function pick(event,commit=false){const rect=canvas.getBoundingClientRect();pointer.x=(event.clientX-rect.left)/rect.width*2-1;pointer.y=-(event.clientY-rect.top)/rect.height*2+1;raycaster.setFromCamera(pointer,camera);const hit=raycaster.intersectObject(points,false)[0];hovered=hit?hit.index:-1;if(commit&&hovered>=0)setSelected(hovered);if(hovered>=0&&!commit){const item=bookmarks[hovered];tooltip.textContent=`@${item.author} — ${item.text}`;tooltip.style.left=`${event.clientX}px`;tooltip.style.top=`${event.clientY}px`;tooltip.classList.remove("hidden");}else if(!commit)tooltip.classList.add("hidden");}
stage.addEventListener("pointerdown",event=>{dragging=true;moved=false;startX=lastX=event.clientX;startY=lastY=event.clientY;stage.setPointerCapture(event.pointerId);});
stage.addEventListener("pointermove",event=>{if(dragging){const dx=event.clientX-lastX,dy=event.clientY-lastY;if(Math.hypot(event.clientX-startX,event.clientY-startY)>5)moved=true;targetY+=dx*.006;targetX=Math.max(-1.35,Math.min(1.35,targetX+dy*.006));lastX=event.clientX;lastY=event.clientY;tooltip.classList.add("hidden");}else pick(event);});
stage.addEventListener("pointerup",event=>{if(!moved)pick(event,true);dragging=false;});stage.addEventListener("pointercancel",()=>dragging=false);
stage.addEventListener("wheel",event=>{event.preventDefault();zoom=Math.max(4.8,Math.min(13,zoom+event.deltaY*.005));},{passive:false});
let pinch=0;stage.addEventListener("touchmove",event=>{if(event.touches.length===2){event.preventDefault();const distance=Math.hypot(event.touches[0].clientX-event.touches[1].clientX,event.touches[0].clientY-event.touches[1].clientY);if(pinch)zoom=Math.max(4.8,Math.min(13,zoom+(pinch-distance)*.012));pinch=distance;}},{passive:false});stage.addEventListener("touchend",()=>pinch=0);

const search=document.getElementById("search"),searchResults=document.getElementById("search-results");
function searchMatches(raw){const terms=raw.toLowerCase().trim().split(/\s+/).filter(Boolean);if(!terms.length)return[];return bookmarks.map((item,index)=>({item,index,haystack:`${item.author} ${item.display} ${item.text}`.toLowerCase()})).filter(row=>terms.every(term=>row.haystack.includes(term))).sort((a,b)=>b.item.recency-a.item.recency).slice(0,8);}
function renderSearch(){const matches=searchMatches(search.value);if(!search.value.trim()||!matches.length){searchResults.classList.add("hidden");searchResults.replaceChildren();return;}searchResults.replaceChildren(...matches.map(({item,index})=>{const button=document.createElement("button");button.className="result";button.type="button";const author=document.createElement("b");author.textContent=`@${item.author}`;const text=document.createElement("span");text.textContent=item.text;button.append(author,text);button.addEventListener("click",()=>{setSelected(index);searchResults.classList.add("hidden");search.blur();});return button;}));searchResults.classList.remove("hidden");}
search.addEventListener("input",renderSearch);search.addEventListener("keydown",event=>{if(event.key==="Enter"){const first=searchMatches(search.value)[0];if(first){setSelected(first.index);searchResults.classList.add("hidden");search.blur();}}if(event.key==="Escape"){searchResults.classList.add("hidden");search.blur();}});

const settings=document.getElementById("settings"),help=document.getElementById("help");
function togglePanel(panel,force){const open=force??panel.classList.contains("hidden");panel.classList.toggle("hidden",!open);}
for(const id of ["settings-button","filter-button"])document.getElementById(id).addEventListener("click",()=>togglePanel(settings));document.getElementById("close-settings").addEventListener("click",()=>togglePanel(settings,false));document.getElementById("help-button").addEventListener("click",()=>togglePanel(help));document.getElementById("close-help").addEventListener("click",()=>togglePanel(help,false));
const clusterFilter=document.getElementById("cluster-filter");clusters.forEach(cluster=>{const option=document.createElement("option");option.value=cluster.id;option.textContent=`${cluster.label} (${cluster.count})`;clusterFilter.append(option);});
clusterFilter.addEventListener("change",()=>{const value=clusterFilter.value;bookmarks.forEach((item,index)=>visibility[index]=value==="all"||String(item.cluster)===value?1:.035);geometry.attributes.aVisible.needsUpdate=true;});
function setSwitch(button,on){button.classList.toggle("on",on);button.setAttribute("aria-checked",String(on));}
const ambientSwitch=document.getElementById("ambient-switch"),motionSwitch=document.getElementById("motion-switch"),linksSwitch=document.getElementById("links-switch");
setSwitch(ambientSwitch,ambient);setSwitch(motionSwitch,reduced);ambientSwitch.addEventListener("click",()=>{ambient=!ambient;setSwitch(ambientSwitch,ambient);});motionSwitch.addEventListener("click",()=>{reduced=!reduced;setSwitch(motionSwitch,reduced);localStorage.setItem("xbookmark-reduced-motion",String(reduced));});linksSwitch.addEventListener("click",()=>{links=!links;setSwitch(linksSwitch,links);updateNeighborLines();});document.getElementById("point-scale").addEventListener("input",event=>material.uniforms.uScale.value=Number(event.target.value));
if(localStorage.getItem("xbookmark-reduced-motion")!==null){reduced=localStorage.getItem("xbookmark-reduced-motion")==="true";setSwitch(motionSwitch,reduced);}
function resetView(){targetX=-.28;targetY=.46;zoom=8.4;}document.getElementById("reset-view").addEventListener("click",resetView);document.getElementById("orbit-toggle").addEventListener("click",()=>{ambient=!ambient;setSwitch(ambientSwitch,ambient);});
document.addEventListener("keydown",event=>{if(event.target===search)return;if(event.key==="/"){event.preventDefault();search.focus();}else if(event.key==="ArrowLeft")targetY-=.12;else if(event.key==="ArrowRight")targetY+=.12;else if(event.key==="ArrowUp")targetX-=.12;else if(event.key==="ArrowDown")targetX+=.12;else if(event.key==="+")zoom=Math.max(4.8,zoom-.5);else if(event.key==="-")zoom=Math.min(13,zoom+.5);else if(event.key.toLowerCase()==="r")resetView();else if(event.key==="Escape"){togglePanel(settings,false);togglePanel(help,false);clearSelected();}});
document.getElementById("snapshot").addEventListener("click",()=>{renderer.render(scene,camera);const link=document.createElement("a");link.download=`bookmark-memory-${new Date().toISOString().slice(0,10)}.png`;link.href=canvas.toDataURL("image/png");link.click();});

function resize(){const width=innerWidth,height=innerHeight,dpr=Math.min(devicePixelRatio||1,width<760?1.35:1.75);renderer.setPixelRatio(dpr);renderer.setSize(width,height,false);camera.aspect=width/height;camera.updateProjectionMatrix();material.uniforms.uPixelRatio.value=dpr;}addEventListener("resize",resize);resize();
function animate(now){requestAnimationFrame(animate);const dt=Math.min((now-lastTime)/1000,.05);lastTime=now;if(!reduced&&ambient&&!dragging)targetY+=dt*.022;root.rotation.x+=(targetX-root.rotation.x)*.075;root.rotation.y+=(targetY-root.rotation.y)*.075;camera.position.z+=(zoom-camera.position.z)*.09;if(selected>=0){const pulse=reduced?1:1+Math.sin(now*.004)*.09;targetRing1.scale.setScalar(pulse);targetRing2.scale.setScalar(2-pulse*.72);}document.getElementById("az-readout").textContent=`${(root.rotation.y*180/Math.PI).toFixed(1)}°`;document.getElementById("el-readout").textContent=`${(root.rotation.x*180/Math.PI).toFixed(1)}°`;if(selected>=0){const item=bookmarks[selected].position;document.getElementById("x-readout").textContent=Number(item[0]).toFixed(2);document.getElementById("y-readout").textContent=Number(item[1]).toFixed(2);document.getElementById("z-readout").textContent=Number(item[2]).toFixed(2);}renderer.render(scene,camera);}
document.addEventListener("visibilitychange",()=>{lastTime=performance.now();});canvas.addEventListener("webglcontextlost",event=>{event.preventDefault();document.documentElement.dataset.renderReady="false";document.getElementById("sync-state").textContent="renderer paused";});
const state=new URLSearchParams(location.hash.slice(1));if(state.get("id")&&byId.has(state.get("id")))setSelected(byId.get(state.get("id")),{focus:false});
renderer.render(scene,camera);document.documentElement.dataset.renderReady="true";animate(performance.now());
</script>
</body>
</html>"""
