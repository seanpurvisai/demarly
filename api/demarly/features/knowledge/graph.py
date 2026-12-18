"""Tenant-local wiki topology and lightweight lexical similarity."""

from collections import Counter, defaultdict
from itertools import combinations
from math import log1p
from uuid import UUID

from demarly import db


def _related(rows: list[dict], explicit: set[frozenset]) -> list[dict]:
    # Bounded postings prevent boilerplate terms from producing a quadratic join.
    postings = defaultdict(list)
    for row in rows:
        for term in row["terms"]:
            postings[term].append(row["id"])
    scores = Counter()
    shared = Counter()
    max_posting = min(24, max(2, (len(rows) + 1) // 2))
    for term in sorted(postings):
        ids = postings[term]
        if not 2 <= len(ids) <= max_posting:
            continue
        rarity = log1p(len(rows) / len(ids))
        for pair in combinations(sorted(ids), 2):
            shared[pair] += 1
            scores[pair] += rarity
    degrees = Counter()
    edges = []
    for (a, b), score in sorted(scores.items(), key=lambda item: (-item[1], item[0])):
        if shared[a, b] < 3 or max(degrees[a], degrees[b]) >= 3 or frozenset((a, b)) in explicit:
            continue
        edges.append({"source": a, "target": b, "kind": "related", "weight": round(score, 3)})
        degrees[a] += 1
        degrees[b] += 1
    return edges


async def read_graph(tenant_id: UUID) -> dict:
    # One statement, so metadata, term samples and links describe the same revision.
    rows = await db.fetch(
        """
        SELECT p.id, p.kind, p.title, p.slug, p.parent_id, p.updated_at, p.wiki_targets,
            lower(regexp_replace(btrim(p.title), '[[:space:]]+', ' ', 'g')) AS title_key,
            (SELECT count(*) FROM kb_records r WHERE (r.tenant_id, r.page_id) = (p.tenant_id, p.id)) AS record_count,
            ARRAY(
                SELECT word FROM (
                    SELECT r.tsv FROM kb_records r WHERE (r.tenant_id, r.page_id) = (p.tenant_id, p.id)
                    ORDER BY r.ordinal LIMIT 12
                ) sample CROSS JOIN LATERAL unnest(tsvector_to_array(sample.tsv)) word
                WHERE length(word) BETWEEN 3 AND 32 AND word ~ '^[[:alpha:]]+$'
                GROUP BY word ORDER BY count(*) DESC, word LIMIT 96
            ) AS terms
        FROM kb_pages p WHERE p.tenant_id = $1
        ORDER BY p.parent_id NULLS FIRST, p.position, lower(p.title), p.id
        """,
        tenant_id,
    )
    if all(row["kind"] == "index" for row in rows):
        return {"nodes": [], "edges": []}

    # Backlinks resolve duplicate titles in tree order, with canonical slugs taking precedence.
    targets = {}
    for row in rows:
        targets.setdefault(row["title_key"], row["id"])
    targets.update((row["slug"], row["id"]) for row in rows)
    targets.update((str(row["id"]), row["id"]) for row in rows)
    edges = []
    for row in rows:
        if row["parent_id"]:
            edges.append({"source": row["parent_id"], "target": row["id"], "kind": "contains", "weight": 1})
        linked = {targets[key] for key in row["wiki_targets"] if key in targets}
        for target in sorted(linked - {row["id"]}):
            edges.append({"source": row["id"], "target": target, "kind": "link", "weight": 1})
    explicit = {frozenset((edge["source"], edge["target"])) for edge in edges}
    edges.extend(_related([row for row in rows if row["kind"] != "index"], explicit))
    degree = Counter(node for edge in edges for node in (edge["source"], edge["target"]))
    fields = ("id", "kind", "title", "slug", "record_count", "updated_at", "parent_id")
    nodes = [{**{key: row[key] for key in fields}, "degree": degree[row["id"]]} for row in rows]
    return {"nodes": nodes, "edges": edges}
