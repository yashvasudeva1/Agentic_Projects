"""Ask Gemini Decision 2 how urgent each allowed activity is. Sends crop, stage and facts only."""
import json
import os
import urllib.request

URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
MODEL = "gemini-decision-2"
LEVELS = ["Not needed", "Needed this week", "Needed today", "Needed immediately"]
LABELS = ["not needed", "this week", "today", "immediately"]
# what counts as a reason, so that routine work is not suggested from nothing
NOTES = {
    "spray": "A spray needs a reason in the facts: an open scouting issue or a long humid spell.",
    "drainage check": "Drainage matters after heavy or unusual rain, not because the air is humid.",
    "harvest": "Ripening and harvesting fruit is picked every few days.",
}


def api_key(env_path, wanted="GEMINI_API_KEY"):
    if os.environ.get(wanted):
        return os.environ[wanted]
    if not env_path.exists():
        return None
    for line in env_path.read_text(encoding="utf-8-sig").splitlines():
        name, found, value = line.strip().removeprefix("export ").partition("=")
        if found and name.strip() == wanted:
            return value.strip().strip("\"'") or None
    return None


def post(body, key):
    request = urllib.request.Request(
        URL, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "x-goog-api-key": key}
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def rank(block, assessment, key, send=post):
    """[(activity, score 0-3, confidence)], most urgent first."""
    if not assessment.allowed:
        return []
    where = "protected (polyhouse or tunnel)" if block.protected else "open field"
    body = {
        "model": MODEL,
        "input": "\n".join([f"Crop: {block.crop}",
                            f"Growth stage: {block.stage}", f"Grown: {where}", "Facts:"]
                           + [f"- {fact}" for fact in assessment.facts]),
        "questions": {
            activity.replace(" ", "_"): {
                "type": "score",
                "instructions": f"For this block today, how urgent is: {activity}? Judge only from the facts given. "
                                + NOTES.get(activity, ""),
                "criteria": LEVELS,
            }
            for activity in assessment.allowed
        },
    }
    answers = send(body, key)["answers"]
    ranked = [(a, float(answers[a.replace(" ", "_")]["score"]), float(answers[a.replace(" ", "_")]["confidence"]))
              for a in assessment.allowed]
    return sorted(ranked, key=lambda r: r[1], reverse=True)


def shown(ranked):
    """Everything due today or sooner, topped up to three with lesser items."""
    worth = [r for r in ranked if r[1] >= 0.5]
    return worth[:max(3, sum(r[1] >= 1.5 for r in worth))]
