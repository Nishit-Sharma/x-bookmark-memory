# Multimodal bookmark recall

## Goal

Make static images first-class evidence in bookmark recall, related-bookmark discovery, and the 3D memory map while retaining the existing text search quality and foreground-only lifecycle.

## Product contract

- Every static image is eligible for local download, OCR, and visual embedding.
- Videos and animated-GIF frames are excluded.
- Text-only, image-only, and multimodal bookmarks are all recallable.
- Each bookmark is returned once even when multiple text or image documents match.
- Results identify whether text, visual, or both kinds of evidence matched and identify the matching image when applicable.
- A failed or incomplete image pipeline never suppresses valid text results.
- No server, daemon, cron job, or persistent worker is introduced.

## Representations

Keep the existing `BAAI/bge-small-en-v1.5` text vectors and LanceDB document index unchanged. Add a separate disposable visual index using FastEmbed's paired `Qdrant/clip-ViT-B-32-text` and `Qdrant/clip-ViT-B-32-vision` encoders. The paired encoders produce compatible 512-dimensional vectors; text and image vectors are never averaged with the existing 384-dimensional BGE vectors.

Preserve one visual vector per static image. A text query is embedded in both text spaces. Search uses the best-matching image per parent bookmark, then fuses parent ranks. A multimodal bookmark remains one result.

The initial implementation does not generate image descriptions. Tesseract OCR and source alt text become Text Evidence. Direct image embeddings provide Visual Evidence. If the acceptance benchmark fails, evaluate SigLIP 2 and retain the smallest model that passes.

## Retrieval

Ordinary recall queries both spaces with equal reciprocal-rank contribution. Visual Recall queries both spaces with the visual contribution weighted twice as strongly. Visual Recall applies to requests about layout, components, style, design, or visual inspiration; the skill selects it explicitly rather than relying on a hidden classifier.

`recall`, `search`, and `related` return parent-deduplicated results with matched modality and media identifiers. Existing metadata filters continue to apply at the bookmark boundary.

## Memory map

The sphere remains one point per bookmark. It combines 40 percent normalized text similarity with 60 percent shared CLIP text-image similarity. Multi-image bookmarks use a normalized image centroid for projection while preserving per-image vectors for selection and related evidence.

## Lifecycle

The initial backfill downloads and processes all currently archived static images in a resumable foreground run. Later foreground sync/recall/map commands process newly discovered static images before retrieval. Processing failures are reported as incomplete Visual Coverage and the command exits without leaving a process behind.

Media remains content-addressed by SHA-256. Vector rows record parent bookmark, media identity, source hash, encoder model, dimension, and processor version. LanceDB remains rebuildable; SQLite and downloaded media remain canonical.

## Agent skill

The installed `x-bookmarks` skill must state that recall checks both spaces and returns parent-deduplicated matches. It selects Visual Recall for design/layout/inspiration requests and inspects the matched local image before relying on a visual result.

## Acceptance

- Existing text-only retrieval tests remain green.
- Image-only and multimodal fixtures prove parent deduplication and evidence attribution.
- Multi-image search uses the best matching image; the map emits one point using the image centroid.
- Missing visual dependencies, failed downloads, and incomplete coverage fail open to text recall.
- A roughly 20-anchor real-bookmark review gives at least 80 percent of anchors a coherent visual result in the top five, with no duplicate bookmarks.
- Full pytest, Ruff, formatting, mypy, acceptance, installed-runtime, and clean-shutdown checks pass.

## Exclusions

- Video or GIF frame embeddings
- Generative image descriptions in the initial implementation
- Paid API requirements
- Background processing
- Replacing the existing text index
