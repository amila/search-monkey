"""How well searching did in a check, apart from the answers: was the page that holds the answer found, and how high?

Searches are recorded with each check, so the same ones can be done again on another index or with other settings.
That takes no answers from a model, which makes it cheap to compare many.
"""

from collections.abc import Iterable

from .. import meaning, store, tools
from ..config import Finding


def rank(steps: Iterable[dict], sources: list[dict]) -> int | None:
    """The place in a list of results, from 1, at which the answer could be reached. None if it never was.

    Every document of the answer is needed, so the one that was hardest to find counts.
    """
    worst = 0
    for source in sources:
        wanted = {(source["path"], page) for page in source["pages"]}
        places = [
            place for step in steps if step["name"] == "search"
            for place, found in enumerate(step.get("found") or (), start=1) if tuple(found) in wanted
        ]
        if not places:
            return None
        worst = max(worst, min(places))
    return worst or None


def score(results: Iterable[dict]) -> dict | None:
    """Over the questions whose pages are known. None if there are none."""
    ranks = [rank(r["steps"], r["sources"]) for r in results if r.get("sources") and r.get("steps") is not None]
    if not ranks:
        return None
    found = [place for place in ranks if place]
    return {
        "questions": len(ranks), "found": len(found), "first": found.count(1),
        # The mean of 1/rank: 1 if every page came first, 0 if none was found.
        "score": round(sum(1 / place for place in found) / len(ranks), 3),
    }


def again(conn: store.Store, results: Iterable[dict], by_meaning: meaning.Search | None = None,
          finding: Finding = Finding()) -> list[dict]:
    """The same results, with every recorded search done again in this index, by words or with by_meaning.

    What the model would have searched for next, had it seen other pages, is not known."""
    ids = {doc["path"]: doc["doc_id"] for doc in store.list_documents(conn)}
    paths = {doc_id: path for path, doc_id in ids.items()}
    repeated = []
    for result in results:
        steps = []
        for step in result.get("steps") or ():
            if step["name"] == "search":
                args = dict(step["args"])
                if step.get("path"):  # the number of a document changes when it is read again
                    args["doc_id"] = ids.get(step["path"], 0)
                found = tools.run_tool(conn, "search", args, by_meaning=by_meaning, finding=finding).found
                step = step | {"found": [[paths[doc_id], page] for doc_id, page in found]}
            steps.append(step)
        repeated.append(result | {"steps": steps})
    return repeated
