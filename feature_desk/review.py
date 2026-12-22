"""Owner-only review policy and the separate, limited requester view."""

from home import Problem
from knowledge import refs

DESIGNS = {"advisory", "dashboard_tile"}

STATUS = {
    "Submitted": "Your request is waiting for the owner.",
    "Queued": "Your request is in the review queue.",
    "Designing": "A proposal is being prepared.",
    "Reviewing": "A second review is checking the proposal.",
    "Revising": "The proposal is being revised after review.",
    "Review failed": "The proposal needs changes before it can move forward.",
    "Conflict": "The owner needs to resolve a possible conflict first.",
    "Manual": "The owner needs to review this request.",
    "Paused": "Processing paused. The owner can check the details.",
    "Design": "A design is ready for the owner to review. Nothing has been installed.",
    "Design approved": "The owner accepted the design. Implementation is a separate step. Nothing has been installed.",
    "Approval": "The proposal is waiting for the owner's decision.",
    "Approved": "The proposal is approved. Installation is pending.",
    "Recheck": "The proposal needs another check before approval.",
    "Installed": "Please test the change and confirm it works.",
    "Done": "You confirmed the change works.",
    "Clarify": "The owner needs more information.",
    "Closed": "The owner closed this request.",
    "Rolled back": "The change was reversed.",
    "Disabled": "This automation was disabled.",
    "Inspect": "The owner needs to check the installation.",
}


def requester_status(ticket):
    return STATUS.get(ticket["state"], "The owner is checking this request.")


def design_only(plan):
    return plan.get("kind") in DESIGNS


def accepted(t):
    review = t.get("review") or {}
    return (
        review.get("accepted") is True
        and not t.get("conflicts")
        and not any(f["severity"] == "blocking" for f in review.get("findings", []))
    )


def findings(t):
    items = [{"severity": "blocking", "message": s} for s in t.get("conflicts", [])]
    check = t.get("review") or {}
    items.extend(check.get("findings", []))
    if (
        check
        and not check.get("accepted")
        and not any(f["severity"] == "blocking" for f in items)
    ):
        items.append({"severity": "blocking", "message": check["reason"]})
    return items


def permissions(scan, plan):
    """Report known references only. Never change app options or authorize a target."""
    if not plan:
        return []
    home = scan.home
    ids = refs(plan.get("summary", "")) | {
        plan.get("sensor", ""),
        plan.get("light", ""),
    }
    result = []
    for entity in sorted(ids & (scan.objects.keys() | scan.configs.keys())):
        if entity in home.excluded:
            note = "Excluded by household policy. Keep blocked."
        elif entity.startswith(("binary_sensor.", "light.")):
            if entity in scan.inventory:
                continue
            if entity in home.entities:
                note = "Allowed but unavailable or unsupported. Check its state and capabilities."
            elif home.from_states([scan.objects[entity]], discover=True):
                note = "Verify this device before adding it to entities for a future change."
            else:
                note = "Unavailable or unsupported. Verify availability and capabilities first."
        elif (
            entity.startswith(("automation.", "script."))
            and entity not in home.editable
        ):
            note = (
                "Read-only. Add to editable only if this specific rule needs changes."
            )
        else:
            continue
        result.append({"entity": entity, "message": note})
    return result


def same_scope(original, revision):
    """A correction cannot expand a proposal into another operation or new targets."""
    for key in ("kind", "sensor", "light", "dashboard", "view"):
        if original.get(key, "") != revision.get(key, ""):
            raise Problem(
                "Revision changed the operation or target. Owner review required."
            )
    paths = {c["path"] for c in original.get("changes", [])}
    if any(c["path"] not in paths for c in revision.get("changes", [])):
        raise Problem("Revision added a new edit target. Owner review required.")


def reviewer_context(context, ticket, proposal):
    plan = ticket["plan"]
    return dict(
        context,
        scope="design only" if design_only(plan) else "implementation proposal",
        audience={
            "summary": "owner only",
            "reason": "owner only",
            "requester_summary": "draft for owner to approve before sharing",
        },
        kind=plan["kind"],
        owner_assessment=plan["summary"],
        requester_summary=plan.get("requester_summary", ""),
        proposal=proposal,
        conflicts=ticket["conflicts"],
        permission_checks=ticket["permissions"],
    )
