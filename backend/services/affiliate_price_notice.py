"""One-time email telling every active affiliate that the package is now ₦10,000."""
from datetime import datetime, timezone

from pymongo.errors import DuplicateKeyError

from ..config import get_settings
from .email_service import render_template

NOTICE_ID = "affiliate_price_10000_2026_12"
OLD_BOOK_LINE = "Single books are still ₦5,000 each."
NEW_BOOK_LINE = (
    "Five other books, sold on their own pages, are now ₦10,000 each. "
    "The seven study books are still ₦5,000 each when bought one by one."
)


async def queue_affiliate_price_notice(db) -> int:
    """
    Queue one email per active affiliate. Safe to call on every start and from
    several workers: only the caller that creates the NOTICE_ID record sends.
    """
    if db is None:
        return 0
    settings = get_settings()
    now = datetime.now(timezone.utc)
    try:
        await db.one_time_notices.insert_one({"_id": NOTICE_ID, "status": "queueing", "created_at": now})
    except DuplicateKeyError:
        return 0

    docs = []
    async for aff in db.affiliates.find({"active": {"$ne": False}}):
        email = (aff.get("email") or "").strip().lower()
        if not email or not aff.get("code"):
            continue
        percent = float(aff.get("commission_percent") or settings.DEFAULT_AFFILIATE_COMMISSION_PERCENT)
        commission = f"{settings.PACKAGE_PRICE_NAIRA * percent / 100:,.0f}"
        docs.append({
            "kind": "marketing",
            "campaign_id": NOTICE_ID,
            "email": email,
            "name": aff.get("name") or "there",
            "subject": f"The package is now ₦{settings.PACKAGE_PRICE_NAIRA:,}. You earn ₦{commission} per sale",
            "html_body": render_template("affiliate_price_notice.html", {
                "name": aff.get("name") or "there",
                "percent": f"{percent:g}",
                "commission": commission,
                "referral_link": f"{settings.APP_URL}/r/{aff['code']}",
            }),
            "scheduled_at": now,
            "status": "pending",
            "retry_count": 0,
            "created_at": now,
            "sent_at": None,
            "error": None,
        })
    if docs:
        await db.email_queue.insert_many(docs)
    await db.one_time_notices.update_one(
        {"_id": NOTICE_ID}, {"$set": {"status": "queued", "recipients": len(docs)}}
    )
    return len(docs)


async def correct_waiting_price_notices(db) -> int:
    """Fix the single-book price in copies queued before five books went to ₦10,000."""
    if db is None:
        return 0
    fixed = 0
    waiting = {"campaign_id": NOTICE_ID, "status": {"$ne": "sent"}}
    async for row in db.email_queue.find(waiting, {"html_body": 1}):
        body = row.get("html_body") or ""
        if OLD_BOOK_LINE in body:
            await db.email_queue.update_one(
                {"_id": row["_id"]}, {"$set": {"html_body": body.replace(OLD_BOOK_LINE, NEW_BOOK_LINE)}}
            )
            fixed += 1
    return fixed


async def affiliate_price_notice_status(db) -> str:
    """Return a one-word state with no personal details or counts."""
    if db is None or not await db.one_time_notices.find_one({"_id": NOTICE_ID, "status": "queued"}):
        return "not_queued"
    rows = [r["status"] async for r in db.email_queue.find({"campaign_id": NOTICE_ID}, {"status": 1})]
    if not rows:
        return "no_recipients"
    if any(s in ("pending", "retry", "sending") for s in rows):
        return "sending"
    return "sent" if all(s == "sent" for s in rows) else "some_failed"
