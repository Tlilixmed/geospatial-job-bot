"""Learn from what the user does: applications are positive labels, hidden jobs negative ones.

Deliberately small and transparent: no model file, no black box. Each feature of a job (title words, skills,
domains, employer, country) gets a weight from how often it appeared in applied versus hidden jobs, and a job's
score is nudged by the sum, clamped to [-8, +6]. /learning shows the weights, /why shows a job's adjustment,
/learning off disables it and /learning reset forgets everything learned so far.

A hide may say why (/hide code location|level|field), so that a good job in the wrong country does not teach the bot to
dislike its skills: the reason decides which kinds of feature the hide counts against (HIDE_REASONS). /relevant marks a
"good one" without an application: a positive label, weaker than applying.
"""
from __future__ import annotations

from collections import Counter

from ..utils.dates import parse_datetime
from ..utils.text import normalize_company, normalize_title
from .sponsors import retier

MIN_LABELS = 4          # nothing is learned from fewer actions than this
MIN_SUPPORT = 2         # a feature must have been seen in at least this many labelled jobs
PRIOR = 2               # pseudo-observations at the user's own base rate: two sightings move a weight, they do not decide it
SCALE = 6.0
MAX_UP, MAX_DOWN = 6, -8
POSITIVE_WEIGHT = {"applied": 1, "interview": 2, "offer": 2, "rejected": 1, "ghosted": 1, "withdrawn": 0}
RELEVANT_WEIGHT = 0.5   # /relevant, a "good one" the user did not apply to: half of what an application says
KINDS = ("word", "company", "country", "skill", "domain")  # the prefixes features() gives its features
# What a hide counts against, by the reason given with it. Without a reason (or with one this version does not know) a
# hide says "not relevant" about everything, as every hide did before reasons existed.
HIDE_REASONS = {"location": ("country",),  # wrong place, or no way to work there: says nothing about the job itself
                "level": (),               # right field, too senior or too junior: the experience rules handle the level
                "field": KINDS}            # wrong specialisation: what a plain hide says
TITLE_STOP = set("a an and at de des du en et for h f in la le les m of or pour the to un une w d with sr jr ii iii iv 1 2 3".split())


def features(rec: dict) -> set[str]:
    out = set()
    for token in normalize_title(rec.get("title")).split():
        if len(token) > 2 and token not in TITLE_STOP and not token.isdigit():
            out.add(f"word:{token}")
    company = normalize_company(rec.get("company"))
    if company:
        out.add(f"company:{company}")
    if rec.get("country"):
        out.add(f"country:{rec['country']}")
    for skill in rec.get("matched_skills") or rec.get("skills") or []:
        out.add("skill:" + str(skill).split(" (")[0])
    for domain in rec.get("matched_domains") or rec.get("domains") or []:
        out.add(f"domain:{domain}")
    return out


def snapshot(rec: dict) -> dict:
    """What is kept about a labelled job, so learning survives the job being pruned from the state."""
    return {"title": rec.get("title"), "company": rec.get("company"), "country": rec.get("country"),
            "skills": [str(s).split(" (")[0] for s in rec.get("matched_skills") or []][:12],
            "domains": list(rec.get("matched_domains") or [])[:12]}


def hide_reason(info: dict | None) -> str | None:
    """The reason stored with a hide (hidden_info[id]["reason"]), when it is one this version knows."""
    reason = (info or {}).get("reason")
    return reason if reason in HIDE_REASONS else None


def hide_kinds(info: dict | None) -> tuple:
    """The kinds of feature a hide counts against: all of them unless its reason says otherwise."""
    return HIDE_REASONS.get(hide_reason(info), KINDS)


def reason_counts(prefs: dict) -> Counter:
    """How many hidden jobs carry each reason (None: hidden without one), for /learning."""
    hidden_info = prefs.get("hidden_info") or {}
    return Counter(hide_reason(hidden_info.get(cid)) for cid in prefs.get("hidden") or [])


def build_model(prefs: dict, jobs: dict) -> dict:
    """{feature: weight} learned from the user's applications, "good ones" and hidden jobs (empty when off or too few)."""
    if prefs.get("learning") is False:
        return {}
    since = parse_datetime(prefs.get("learning_since"))
    positive, negative, seen = Counter(), Counter(), Counter()
    pos_labels = total_pos = 0
    # Hides are counted per kind of feature: a job hidden for its location is a label about the country and about nothing
    # else, so it must not change the base rate that title words and skills are judged against either.
    neg_labels = Counter()
    applied, hidden, hidden_info = prefs.get("applied") or {}, prefs.get("hidden") or [], prefs.get("hidden_info") or {}
    for cid, info in applied.items():
        when = parse_datetime(info.get("at"))
        if since and when and when < since:
            continue
        weight = POSITIVE_WEIGHT.get(info.get("status") or "applied", 1)
        if not weight:
            continue
        pos_labels += 1
        total_pos += weight
        for feature in features({**info, **(jobs.get(cid) or {})} if jobs.get(cid) else info):
            positive[feature] += weight
            seen[feature] += 1
    for cid, info in (prefs.get("relevant") or {}).items():
        # an application already counts, and for more; a job hidden as not relevant is no "good one" while it stays hidden
        if not isinstance(info, dict) or cid in applied or (cid in hidden and hide_kinds(hidden_info.get(cid)) == KINDS):
            continue
        when = parse_datetime(info.get("at"))
        if since and when and when < since:
            continue
        pos_labels += 1
        total_pos += RELEVANT_WEIGHT
        for feature in features({**info, **(jobs.get(cid) or {})} if jobs.get(cid) else info):
            positive[feature] += RELEVANT_WEIGHT
            seen[feature] += 1
    for cid in hidden:
        info = hidden_info.get(cid) or {}
        when = parse_datetime(info.get("at"))
        if since and when and when < since:
            continue
        source = jobs.get(cid) or info
        if not source:
            continue
        kinds = hide_kinds(info)
        for kind in kinds:
            neg_labels[kind] += 1
        for feature in features(source):
            if feature.split(":", 1)[0] in kinds:
                negative[feature] += 1
                seen[feature] += 1
    model = {}
    for kind in KINDS:
        labels, total_neg = pos_labels + neg_labels[kind], neg_labels[kind]
        if labels < MIN_LABELS:
            continue
        # A feature is judged against the user's own base rate, not against 50/50: someone who hides ten jobs for every
        # application would otherwise teach the bot that "gis" is bad, because most hidden jobs say "gis" too.
        base = total_pos / (total_pos + total_neg)
        for feature in set(positive) | set(negative):
            if feature.split(":", 1)[0] != kind:
                continue
            pos, neg = positive[feature], negative[feature]
            if seen[feature] < MIN_SUPPORT:
                continue
            if 0 < base < 1:
                rate = (pos + PRIOR * base) / (pos + neg + PRIOR)
                lift = (rate - base) / ((1 - base) if rate > base else base)
            elif seen[feature] * 2 > labels:
                continue  # only one kind of label so far: what most labelled jobs share says nothing
            else:
                lift = (pos - neg) / (pos + neg + PRIOR)
            weight = round(SCALE * lift, 1)
            if abs(weight) >= 1:
                model[feature] = weight
    return model


def adjustment(rec: dict, model: dict) -> tuple[int, list[str]]:
    hits = sorted(((model[f], f) for f in features(rec) if f in model), key=lambda pair: -abs(pair[0]))
    total = sum(weight for weight, _ in hits)
    adj = int(round(max(MAX_DOWN, min(MAX_UP, total))))
    because = [f"{'+' if w > 0 else '−'}{abs(w):g} {f.split(':', 1)[1]}" for w, f in hits[:4]]
    return adj, because


def forget(rec: dict, settings) -> bool:
    """Take a learned adjustment back out (learning was switched off or reset and the job was not rescored since)."""
    breakdown = rec.get("score_breakdown") or {}
    if "learned" not in breakdown:
        return bool(rec.pop("learned", None))
    rec["score"] = max(0, min(100, int(rec.get("score") or 0) - int(breakdown.pop("learned") or 0)))
    rec.pop("learned", None)
    retier(rec, settings)
    return True


def apply_learning(rec: dict, model: dict, settings) -> int:
    """Nudge a stored job's score once per scoring (same idempotency rule as the sponsor bonus)."""
    breakdown = rec.setdefault("score_breakdown", {})
    if "learned" in breakdown:  # carried over from an earlier run: the job was not rescored since
        return 0
    if not model or set(rec.get("rejection_reasons") or []) - {"LOW_SCORE"}:
        rec.pop("learned", None)
        return 0
    adj, because = adjustment(rec, model)
    if not adj:
        rec.pop("learned", None)
        return 0
    breakdown["learned"] = adj
    rec["learned"] = {"adj": adj, "because": because}
    rec["score"] = max(0, min(100, int(rec.get("score") or 0) + adj))
    retier(rec, settings)
    return adj


def describe_model(model: dict, limit: int = 8) -> tuple[list[str], list[str]]:
    ordered = sorted(model.items(), key=lambda kv: -kv[1])
    liked = [f"+{w:g} {f.split(':', 1)[1]} ({f.split(':', 1)[0]})" for f, w in ordered if w > 0][:limit]
    disliked = [f"−{abs(w):g} {f.split(':', 1)[1]} ({f.split(':', 1)[0]})" for f, w in reversed(ordered) if w < 0][:limit]
    return liked, disliked
