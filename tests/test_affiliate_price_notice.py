import asyncio

import pytest

from backend.services.affiliate_price_notice import (
    NOTICE_ID, affiliate_price_notice_status, queue_affiliate_price_notice,
)


@pytest.mark.asyncio
async def test_each_active_affiliate_is_told_once(test_db):
    await test_db.affiliates.insert_many([
        {"email": "a@example.com", "name": "Ada <b>", "code": "ADA1", "active": True, "commission_percent": 60.0, "dashboard_token": "t1"},
        {"email": "b@example.com", "name": "Bola", "code": "BOLA", "commission_percent": 50.0, "dashboard_token": "t2"},
        {"email": "off@example.com", "name": "Off", "code": "OFF1", "active": False, "commission_percent": 60.0, "dashboard_token": "t3"},
    ])
    assert await affiliate_price_notice_status(test_db) == "not_queued"

    # Two server workers starting together must not send twice
    counts = await asyncio.gather(queue_affiliate_price_notice(test_db), queue_affiliate_price_notice(test_db))
    assert sorted(counts) == [0, 2]
    assert await queue_affiliate_price_notice(test_db) == 0

    mails = {m["email"]: m async for m in test_db.email_queue.find({"campaign_id": NOTICE_ID})}
    assert set(mails) == {"a@example.com", "b@example.com"}
    assert "\u20a66,000" in mails["a@example.com"]["subject"]
    assert "\u20a65,000 per sale" in mails["b@example.com"]["subject"]
    body = mails["a@example.com"]["html_body"]
    assert "/r/ADA1" in body and "\u20a610,000" in body and "<b>" not in body
    assert await affiliate_price_notice_status(test_db) == "sending"
    await test_db.email_queue.update_many({}, {"$set": {"status": "sent"}})
    assert await affiliate_price_notice_status(test_db) == "sent"


@pytest.mark.asyncio
async def test_waiting_copies_get_the_new_book_prices_and_sent_ones_are_left(test_db):
    from backend.services.affiliate_price_notice import (
        NEW_BOOK_LINE, NOTICE_ID, OLD_BOOK_LINE, correct_waiting_price_notices)
    body = f"<p>{OLD_BOOK_LINE}</p>"
    await test_db.email_queue.insert_many([
        {"_id": s, "campaign_id": NOTICE_ID, "status": s, "html_body": body} for s in ("retry", "pending", "sent")
    ] + [{"_id": "other", "campaign_id": "x", "status": "pending", "html_body": body}])
    assert await correct_waiting_price_notices(test_db) == 2
    assert await correct_waiting_price_notices(test_db) == 0
    rows = {r["_id"]: r["html_body"] async for r in test_db.email_queue.find({})}
    assert rows["retry"] == rows["pending"] == f"<p>{NEW_BOOK_LINE}</p>"
    assert rows["sent"] == rows["other"] == body
