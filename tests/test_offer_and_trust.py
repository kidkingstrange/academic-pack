"""
The offer must be true: every book on sale opens at once, the price changes on one
real date, and the discount codes shown to buyers work.
"""
import re
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from backend.config import get_settings
from backend.services.payment_completion import complete_payment
from backend.utils.canonical_products import CANONICAL_PRODUCTS, get_deliverable_book, get_package_price

ROOT = Path(__file__).resolve().parents[1]
HOME_JS = (ROOT / "frontend/js/home.js").read_text(encoding="utf-8")
READY = re.findall(r"'([^']+)'", HOME_JS.split("READY_BOOKS = new Set([")[1].split("]);")[0])


@pytest.fixture
def paystack(monkeypatch):
    mock = AsyncMock(return_value={"authorization_url": "https://checkout.paystack.com/x", "access_code": "X"})
    monkeypatch.setattr("backend.routes.payments.initialize_transaction", mock)
    monkeypatch.setattr("backend.utils.rate_limit.limiter.enabled", False)
    return mock


async def seed_products(db):
    for p in CANONICAL_PRODUCTS:
        await db.products.insert_one({
            "title": p["title"], "slug": p["slug"], "description": p["description"],
            "file_path": p["file_path"], "order": p["order"], "is_active": True,
        })


async def order(client, email="buyer@example.com", **fields):
    return await client.post("/api/payments/initialize", json={"name": "Test Buyer", "email": email, **fields})


async def pay(db, res, email="buyer@example.com"):
    data = res.json()
    return await complete_payment(
        db, reference=data["reference"], email=email, name="Test Buyer", amount=data["amount"],
        charge_id="1", gateway_response={"status": "success"}, completed_via="webhook",
    )


async def unlocked(client, db, email="buyer@example.com"):
    user = await db.users.find_one({"email": email})
    token = user["library_access_token"]
    lib = (await client.get(f"/api/library?token={token}")).json()
    return token, [p for p in lib["products"] if not p["locked"]]


def test_shop_lists_exactly_the_books_we_have():
    assert {get_deliverable_book(b)["slug"] for b in READY} == {p["slug"] for p in CANONICAL_PRODUCTS}
    assert len(READY) == 12


@pytest.mark.asyncio
@pytest.mark.parametrize("book_id", READY)
async def test_every_book_on_sale_opens_right_after_payment(client, test_db, paystack, book_id):
    await seed_products(test_db)
    res = await order(client, product_slug=book_id)
    assert res.status_code == 200, res.text
    assert res.json()["amount"] == (5000.0 if book_id.startswith("book") else 10000.0)
    await pay(test_db, res)
    token, books = await unlocked(client, test_db)
    assert [b["title"] for b in books] == [get_deliverable_book(book_id)["title"]]
    signed = await client.get(f"/api/library/sign/{books[0]['id']}?token={token}")
    pdf = await client.get(signed.json()["signed_url"])
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"


DEAR = ["how-to-close-high-paying-clients-in-the-dms", "how-to-do-your-ideas", "what-to-do-after-a-breakup"]


@pytest.mark.asyncio
@pytest.mark.parametrize("books,price", [
    (["book1", "book2", "book3"], 12000.0),
    (["book1", "book2", DEAR[0]], 16000.0),
    (["book1", *DEAR[:2]], 20000.0),
    (DEAR, 24000.0),
])
async def test_three_books_cost_20_percent_less_at_both_checkouts(client, test_db, paystack, monkeypatch, books, price):
    monkeypatch.setattr("backend.routes.preorders.initialize_transaction", paystack)
    main = await order(client, product_slugs=books)
    second = await client.post("/api/payments/preorder/initialize", json={
        "name": "Test Buyer", "email": "a@example.com", "book_id": "bundle_3_" + "_".join(books), "book_title": "Three"})
    assert main.json()["amount"] == second.json()["amount"] == price
    assert [c.kwargs["amount_naira"] for c in paystack.await_args_list] == [price, price]


@pytest.mark.asyncio
@pytest.mark.parametrize("books", [["book1"], ["book1", "book1", "book2"], ["book1", "book2", "book3", "book4"]])
async def test_bundle_discount_needs_three_different_books(client, test_db, paystack, monkeypatch, books):
    monkeypatch.setattr("backend.routes.preorders.initialize_transaction", paystack)
    assert (await order(client, product_slugs=books)).status_code == 400
    second = await client.post("/api/payments/preorder/initialize", json={
        "name": "Test Buyer", "email": "a@example.com", "book_id": "bundle_3_" + "_".join(books), "book_title": "Three"})
    assert second.status_code == 400
    paystack.assert_not_called()


@pytest.mark.asyncio
async def test_waiting_bundle_emails_get_the_new_subject(test_db):
    from backend.routes.lead_magnet import BUNDLE_EMAIL_SUBJECT, correct_waiting_bundle_subjects
    old = {"kind": "lead_sequence", "template": "lead_sequence_04.html", "subject": "old"}
    await test_db.email_queue.insert_many([{"_id": s, "status": s, **old} for s in ("pending", "retry", "sent")] + [
        {"_id": "other", "status": "pending", **old, "template": "lead_sequence_03.html"}])
    await correct_waiting_bundle_subjects(test_db)
    rows = {r["_id"]: r["subject"] async for r in test_db.email_queue.find({})}
    assert rows == {"pending": BUNDLE_EMAIL_SUBJECT, "retry": BUNDLE_EMAIL_SUBJECT, "sent": "old", "other": "old"}


def test_nothing_still_promises_three_books_for_12000():
    index = (ROOT / "frontend/index.html").read_text(encoding="utf-8")
    discount = get_settings().BUNDLE_3_DISCOUNT_PERCENT
    assert f"BUNDLE_DISCOUNT_PERCENT = {discount};" in HOME_JS and f"Any three books, {discount}% off" in index
    assert "12000" not in HOME_JS and "12,000" not in HOME_JS + index


@pytest.mark.asyncio
async def test_bundle_opens_the_three_chosen_books(client, test_db, paystack):
    await seed_products(test_db)
    res = await order(client, product_slugs=["book1", "how-to-do-your-ideas", "what-to-do-after-a-breakup"])
    assert res.status_code == 200, res.text
    assert res.json()["amount"] == 20000.0
    pending = await test_db.pending_payments.find_one({"reference": res.json()["reference"]})
    assert [i["total_price"] for i in pending["items"]] == [4000.0, 8000.0, 8000.0]
    await pay(test_db, res)
    _, books = await unlocked(client, test_db)
    assert len(books) == 3


@pytest.mark.asyncio
async def test_unfinished_books_cannot_be_bought(client, test_db, paystack):
    assert (await order(client, product_slug="naira-ads")).status_code == 409
    assert (await order(client, product_slugs=["book1", "book2", "naira-ads"])).status_code == 409
    assert (await order(client, product_slugs=["book1", "book1", "book2"])).status_code == 400
    old = await client.post("/api/payments/preorder/initialize", json={
        "name": "Test Buyer", "email": "a@example.com", "book_id": "naira-ads", "book_title": "Naira Ads"})
    assert old.status_code == 409
    paystack.assert_not_called()


@pytest.mark.asyncio
async def test_scalevip_is_for_returning_buyers(client, test_db, paystack):
    res = await order(client, product_slug="book1", coupon_code="scalevip")
    assert res.status_code == 400 and "returning" in res.json()["detail"]
    await test_db.payments.insert_one({"reference": "OLD", "email": "buyer@example.com", "status": "success"})
    res = await order(client, product_slug="book1", coupon_code="scalevip")
    assert res.json()["amount"] == 4000.0
    assert (await pay(test_db, res))["already_completed"] is False
    res = await order(client, product_slugs=["book1", "book2", "book3"], coupon_code="SCALEVIP")
    assert res.json()["amount"] == 9600.0


@pytest.mark.asyncio
async def test_review_code_works_once(client, test_db, paystack):
    await test_db.coupons.insert_one({"code": "REV20-ABC123", "discount_percent": 20, "issued_to": "r@example.com", "used": False})
    res = await order(client, coupon_code="rev20-abc123")
    assert res.json()["amount"] == 8000.0
    # Not spent until the order is paid
    assert (await test_db.coupons.find_one({"code": "REV20-ABC123"}))["used"] is False
    await pay(test_db, res)
    assert (await test_db.coupons.find_one({"code": "REV20-ABC123"}))["used"] is True
    assert (await order(client, email="b@example.com", coupon_code="REV20-ABC123")).status_code == 400
    assert (await order(client, email="b@example.com", coupon_code="NOPE")).status_code == 400


@pytest.mark.asyncio
async def test_code_does_not_stack_and_affiliate_keeps_full_commission(client, test_db, paystack):
    await test_db.payments.insert_one({"reference": "OLD", "email": "buyer@example.com", "status": "success"})
    await test_db.affiliates.insert_one({"code": "ADA", "name": "Ada", "email": "ada@example.com",
                                         "subaccount_code": "ACCT_x", "commission_percent": 60, "active": True})
    res = await order(client, coupon_code="SCALEVIP", friend_emails=["x@e.com", "y@e.com", "z@e.com"])
    assert res.status_code == 400
    res = await order(client, coupon_code="SCALEVIP", referral_code="ADA")
    assert res.json()["amount"] == 8000.0
    # David keeps 2,000 naira; Ada gets 6,000
    assert paystack.call_args.kwargs["transaction_charge"] == 200000


@pytest.mark.asyncio
async def test_reminder_link_returns_to_the_same_book(client, test_db, paystack):
    await seed_products(test_db)
    ref = (await order(client, product_slug="how-to-do-your-ideas")).json()["reference"]
    r = await client.get(f"/api/payments/recovery-redirect?ref={ref}&tier=complete", follow_redirects=False)
    assert r.status_code == 302
    pending = await test_db.pending_payments.find_one({"original_reference": ref})
    assert (pending["product_slug"], pending["amount"]) == ("how-to-do-your-ideas", 10000.0)


def test_naira_price_is_10000_now_and_only_dollars_change_by_date():
    end = datetime.fromisoformat(get_settings().ACADEMIC_COMEBACK_PROMO_END_DATE)
    before = datetime(2026, 12, 24, tzinfo=timezone.utc)
    assert [get_package_price("NGN", d) for d in (before, end)] == [10000, 10000]
    assert [get_package_price("USD", d) for d in (before, end)] == [15, 40]


def test_no_page_still_offers_the_package_at_the_old_price():
    old = re.compile(r"data-pack-(?:price|before)>[^<]*(?:₦5,000|from 1 January)|₦5,000 until|UNTIL 1 JAN|Earn ₦3,000|₦5,000 package")
    files = [p for d in ("frontend", "backend/templates") for p in (ROOT / d).rglob("*") if p.suffix in (".html", ".js", ".txt")]
    files.append(ROOT / "backend/services/blog_service.py")
    assert [str(p) for p in files if old.search(p.read_text(encoding="utf-8"))] == []
    page = (ROOT / "frontend/academic-comeback-package.html").read_text(encoding="utf-8")
    assert "₦5,000" not in page and "₦10,000" in page


def test_no_unproven_claims_or_old_price_on_public_pages():
    bad = re.compile(r"4,200\+|4\.9/5|Over 3,000 students|> Verified Student<|SAVE 75%|75% [Oo]ff|₦20,000 Retail|24-hour window")
    pages = [p for p in (ROOT / "frontend").rglob("*.html")] + list((ROOT / "frontend/js").glob("*.js"))
    assert [str(p) for p in pages if bad.search(p.read_text(encoding="utf-8"))] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("book_id", READY)
async def test_both_checkouts_charge_the_same_book_price(client, test_db, paystack, monkeypatch, book_id):
    monkeypatch.setattr("backend.routes.preorders.initialize_transaction", paystack)
    main = await order(client, product_slug=book_id)
    second = await client.post("/api/payments/preorder/initialize", json={
        "name": "Test Buyer", "email": "a@example.com", "book_id": book_id, "book_title": "Book", "amount": 100})
    assert main.json()["amount"] == second.json()["amount"] == get_deliverable_book(book_id)["price_naira"]


def test_homepage_prices_match_checkout():
    js = (ROOT / "frontend/js/home.js").read_text(encoding="utf-8")
    assert "test(id) ? 5000 : 10000" in js and "₦3,000" not in js
    for book_id in READY:
        shown = 5000 if re.fullmatch(r"book\d+", book_id) else 10000
        assert get_deliverable_book(book_id)["price_naira"] == shown
