# Bookmark Memory

Bookmark Memory preserves and recalls saved X posts using the meaning present in both their text and attached static images.

## Language

**Bookmark**:
A saved X post together with its author, text, links, and attached media.
_Avoid_: Tweet record, saved URL

**Text-Only Bookmark**:
A bookmark whose usable meaning is carried by text and that has no static-image evidence.
_Avoid_: Plain bookmark

**Image-Only Bookmark**:
A bookmark whose post text contains no meaningful evidence beyond a media URL, while its static images carry the usable meaning.
_Avoid_: Empty bookmark, media-only tweet

**Multimodal Bookmark**:
A bookmark with meaningful evidence in both its post text and its static images.
_Avoid_: Mixed bookmark, image tweet

**Text Evidence**:
Meaning expressed by a bookmark's post text or visible text recovered from its static images.
_Avoid_: Caption data, text payload

**Visual Evidence**:
Meaning expressed by a static image's appearance, including its subjects, composition, layout, components, colors, and relationships.
_Avoid_: Image metadata, OCR

**Visual Inspiration**:
Reusable visual qualities in a bookmark, such as interface layout, component arrangement, composition, style, and color treatment.
_Avoid_: Image similarity, aesthetics

**Bookmark Match**:
A unique bookmark recalled from text evidence, visual evidence, or both. Multiple matching evidence sources never create duplicate results.
_Avoid_: Search hit, document match

**Match Evidence**:
The text or static images that explain why a bookmark was recalled. A bookmark match can cite multiple evidence sources without becoming multiple results.
_Avoid_: Score details, matched documents

**Visual Recall**:
Bookmark recall that checks both text and visual evidence while giving visual evidence greater influence because the request concerns layout, components, style, or inspiration.
_Avoid_: Image search, visual-only search

**Visual Coverage**:
The portion of a bookmark collection whose static images are locally available and represented as visual evidence. Incomplete visual coverage does not invalidate available text evidence.
_Avoid_: Enrichment status, image count

**Static Image**:
A photo or still image attached to a bookmark. Video and animated-GIF frames are outside this term.
_Avoid_: Media, visual
