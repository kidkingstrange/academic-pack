"""
Payment routes — Paystack payment flow.
"""
import base64
import hashlib
import hmac
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional, List

EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")
from fastapi import APIRouter, HTTPException, Request, Depends, BackgroundTasks
from ..schemas.schemas import (
    PaymentInitRequest, PaymentInitResponse,
    PaymentVerifyRequest, PaymentVerifyResponse,
)
from ..services.paystack import (
    initialize_transaction, verify_transaction
)
from ..services.payment_completion import complete_payment, is_valid_paid_amount
from ..services.email_service import send_email
from ..utils.security import create_access_token
from ..utils.canonical_products import (
    get_canonical_product,
    get_canonical_price,
    get_bundle_price,
    is_academic_comeback_promo_active,
    get_package_price,
    build_order_items,
    resolve_payment_items,
    get_deliverable_book,
    STANDALONE_PAGE_SLUGS,
)
from ..services.coupon_service import resolve_coupon_percent
from ..database import get_db
from ..config import get_settings
from ..utils.rate_limit import limiter, get_real_client_ip

router = APIRouter(prefix="/api/payments", tags=["payments"])
settings = get_settings()


async def compute_price_and_referral(
    db, 
    email: str, 
    client_expiry: float = None, 
    referral_code: str = None, 
    currency: str = "NGN",
    tier: str = None,
):
    is_usd = (currency or "").strip().upper() == "USD"
    now = datetime.now(timezone.utc)

    referred_by = None
    if referral_code:
        candidate = referral_code.strip().upper()
        if candidate:
            affiliate = await db.affiliates.find_one({"code": candidate, "active": {"$ne": False}})
            if affiliate:
                referred_by = candidate

    # ── If an explicit special tier was chosen (specifically from recovery flow):
    tier_clean = (tier or "").strip().lower()
    if tier_clean in ("starter", "vip"):
        if tier_clean == "starter":
            amount = float(settings.TIER_STARTER_PRICE_USD if is_usd else settings.TIER_STARTER_PRICE_NAIRA)
        else:
            amount = float(settings.TIER_VIP_PRICE_USD if is_usd else settings.TIER_VIP_PRICE_NAIRA)
        return amount, referred_by

    # ── The Academic Comeback Package (Flagship Bundle) ────────────────
    # ₦10,000 in naira. USD is $15 until 1 January 2027, then $40.
    # Regular price ₦10,000 (USD $40.0) automatically applies thereafter.
    amount = get_package_price(currency=currency, now_dt=now)
    return amount, referred_by


@router.post("/initialize", response_model=PaymentInitResponse)
@limiter.limit("10/minute")
async def init_payment(body: PaymentInitRequest, request: Request, db=Depends(get_db)):
    """
    Step 1: Determine price, initialize Paystack transaction,
    return authorization/redirect URL.
    """
    product_slug = (getattr(body, "product_slug", None) or "").strip().lower()
    product_title = (getattr(body, "product_title", None) or "").strip()
    product_doc = None
    if product_slug in ("academic-comeback-package", "academic-comeback", "acp"):
        product_slug = ""  # the package is the default order below
    listed_book = get_deliverable_book(product_slug)
    if listed_book:
        # The homepage lists some books under a short id such as "book1"
        product_slug = listed_book["slug"]
        product_title = product_title or listed_book["title"]

    # ── 3-book bundle: only books we can deliver, each different ──────
    bundle_books = []
    if body.product_slugs:
        if (body.currency or "NGN").strip().upper() == "USD":
            raise HTTPException(status_code=400, detail="The 3-book bundle is only sold in naira.")
        bundle_books = [get_deliverable_book(s) for s in body.product_slugs]
        if any(b is None for b in bundle_books):
            raise HTTPException(status_code=409, detail="One of those books is not on sale yet. Please choose another.")
        try:
            bundle_price = get_bundle_price(bundle_books)
        except ValueError as bundle_err:
            raise HTTPException(status_code=400, detail=str(bundle_err))
        product_slug = ""
        product_title = "3-Book Bundle: " + " + ".join(b["title"] for b in bundle_books)

    if product_slug:
        canonical_prod = get_canonical_product(slug=product_slug, title=product_title)
        product_doc = await db.products.find_one({
            "$or": [
                {"slug": product_slug},
                {"title": {"$regex": f"^{re.escape(product_slug)}$", "$options": "i"}},
            ]
        })
        if not canonical_prod and not product_doc:
            raise HTTPException(status_code=409, detail="This book is not on sale yet. Please choose another.")
        prefix_map = {
            "quitting-the-handjob": "QTH",
            "how-to-close-high-paying-clients-in-the-dms": "DMS",
            "how-to-do-your-ideas": "IDEA",
            "what-to-do-after-a-breakup": "BRK",
            "what-to-do-when-your-boss-is-angry-with-you": "BOSS",
        }
        ref_prefix = prefix_map.get(product_slug)
        if ref_prefix:
            reference = f"ACP-{ref_prefix}-{uuid.uuid4().hex[:12].upper()}"
        else:
            clean_code = "".join(c for c in product_slug if c.isalnum())[:4].upper() or "PROD"
            reference = f"ACP-{clean_code}-{uuid.uuid4().hex[:12].upper()}"
        if product_doc and not product_title:
            product_title = product_doc.get("title")
        elif not product_title and canonical_prod:
            product_title = canonical_prod.get("title")
    elif bundle_books:
        reference = f"ACP-SET3-{uuid.uuid4().hex[:12].upper()}"
    else:
        reference = f"ACP-{uuid.uuid4().hex[:12].upper()}"
        product_title = "The Academic Comeback Package"
    now = datetime.now(timezone.utc)

    currency = (body.currency or ("USD" if (body.country or "").upper() == "US" else "NGN")).strip().upper()
    is_usd = currency == "USD"
    tier_requested = (body.tier or "").strip().lower() if body.tier else None
    tier = tier_requested if tier_requested in ("starter", "complete", "vip") else "complete"

    if product_slug:
        if not canonical_prod:
            canonical_prod = get_canonical_product(slug=product_slug, title=product_title)
        if product_doc:
            if is_usd:
                raw_price = product_doc.get("price_usd")
                if raw_price is None:
                    raw_price = float(product_doc.get("price_naira") or product_doc.get("price") or settings.PRODUCT_PRICE_NAIRA) / settings.USD_TO_NGN_RATE
            else:
                raw_price = product_doc.get("price_naira") or product_doc.get("price") or settings.PRODUCT_PRICE_NAIRA
            amount = float(raw_price)
            # If canonical product (e.g. Quitting The Handjob), protect against legacy ₦2,000 DB records
            if canonical_prod:
                canon_naira = float(canonical_prod.get("price_naira", 5000))
                canon_usd = float(canonical_prod.get("price_usd", 15.0))
                if is_usd and amount < canon_usd:
                    amount = canon_usd
                elif not is_usd and amount < canon_naira:
                    amount = canon_naira
        elif canonical_prod:
            amount = float(canonical_prod["price_usd"] if is_usd else canonical_prod["price_naira"])
        else:
            amount = float(settings.PRODUCT_PRICE_USD if is_usd else max(5000, settings.PRODUCT_PRICE_NAIRA))

        referred_by = None
        if body.referral_code:
            candidate = body.referral_code.strip().upper()
            if candidate:
                affiliate = await db.affiliates.find_one({"code": candidate, "active": {"$ne": False}})
                if affiliate:
                    referred_by = candidate
    else:
        amount, referred_by = await compute_price_and_referral(
            db, body.email, body.client_expiry, body.referral_code, currency=currency, tier=tier_requested
        )
        if bundle_books:
            amount = bundle_price
    base_price_before_discount = float(amount)
    friend_discount_applied = False
    valid_friend_emails = []

    # ── Recovery & Follow-up Email Protection Policy ───────────────────
    # Scenario A: Sales originating from recovery emails / recovery redirect links
    # (body.is_recovery=True) belong 100% to the merchant (zero affiliate split).
    # Scenario B: Customers returning directly to the website on their own
    # (body.is_recovery=False) preserve the affiliate attribution and commission split.
    is_recovery = bool(getattr(body, "is_recovery", False))
    email_clean = body.email.strip().lower()

    if is_recovery:
        # Scenario A: Recovery email redirect / recovery campaign
        referred_by = None
    else:
        # Scenario B: Direct website return
        # If customer returned directly without re-typing referral_code in payload,
        # but previously had an affiliate on this checkout lead, preserve it for the affiliate.
        if not referred_by:
            abandoned_record = await db.abandoned_transactions.find_one(
                {"email": email_clean, "status": {"$ne": "recovered"}},
                sort=[("created_at", -1)]
            )
            if abandoned_record and abandoned_record.get("referred_by"):
                orig_code = abandoned_record.get("referred_by")
                aff = await db.affiliates.find_one({"code": orig_code, "active": {"$ne": False}})
                if aff:
                    referred_by = orig_code

    # ── Viral Referral Discount Validation: Exactly 3 Friends' Emails ─────────
    if body.friend_emails is not None:
        raw_emails = [e.strip().lower() for e in body.friend_emails if isinstance(e, str) and e.strip()]
        if len(raw_emails) > 0:
            if len(raw_emails) != settings.REFERRAL_DISCOUNT_FRIENDS_COUNT:
                raise HTTPException(
                    status_code=400,
                    detail=f"Please provide exactly {settings.REFERRAL_DISCOUNT_FRIENDS_COUNT} friends' email addresses to unlock the ₦1,000 discount."
                )

            for fe in raw_emails:
                if not EMAIL_REGEX.match(fe):
                    raise HTTPException(
                        status_code=400,
                        detail=f"'{fe}' is not a valid email address. Please check and re-enter."
                    )

            if len(set(raw_emails)) != len(raw_emails):
                raise HTTPException(
                    status_code=400,
                    detail="All 3 friend email addresses must be unique and distinct."
                )

            buyer_email_clean = body.email.strip().lower()
            if buyer_email_clean in raw_emails:
                raise HTTPException(
                    status_code=400,
                    detail="You cannot enter your own email address as one of your 3 friends."
                )

            for fe in raw_emails:
                existing_purchase = await db.payments.find_one({"email": fe, "status": "success"})
                if existing_purchase:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Your friend '{fe}' has already purchased this package. Please enter another friend's email to claim your discount."
                    )

            # Validated: apply ₦1,000 discount
            friend_discount_applied = True
            valid_friend_emails = raw_emails
            discount_naira = float(settings.REFERRAL_DISCOUNT_NAIRA)
            # CRITICAL FLOOR: For ₦5,000 products, discount lowers price to exactly ₦4,000.
            # Never allow price to drop below ₦4,000 under any circumstances.
            amount = max(4000.0, base_price_before_discount - discount_naira)

    # ── Discount code (SCALEVIP or a review code) ─────────────────────
    coupon_code = (body.coupon_code or "").strip().upper() or None
    if coupon_code:
        if friend_discount_applied:
            raise HTTPException(status_code=400, detail="Please use either a discount code or the friends discount, not both.")
        try:
            coupon_percent = await resolve_coupon_percent(db, coupon_code, email_clean)
        except ValueError as coupon_err:
            raise HTTPException(status_code=400, detail=str(coupon_err))
        amount = round(base_price_before_discount * (100 - coupon_percent) / 100.0, 2)

    # ── Instant affiliate split & Commission Override ──────────────────
    subaccount_code = None
    affiliate_commission_override = None
    transaction_charge = None

    if referred_by:
        referring_affiliate = await db.affiliates.find_one({"code": referred_by, "active": {"$ne": False}})
        if referring_affiliate:
            subaccount_code = referring_affiliate.get("subaccount_code")
            rate = float(
                referring_affiliate.get("commission_percent", settings.DEFAULT_AFFILIATE_COMMISSION_PERCENT) 
                or settings.DEFAULT_AFFILIATE_COMMISSION_PERCENT
            )
            # CRITICAL RULE: Commission is ALWAYS computed on base_price_before_discount (₦5,000), never discounted price
            affiliate_commission_override = round(base_price_before_discount * rate / 100.0, 2)

    # Splits settle to an NGN bank account — not meaningful for a USD charge.
    split_applied = bool(subaccount_code) and currency != "USD"
    if split_applied:
        if (friend_discount_applied or coupon_code) and affiliate_commission_override is not None:
            # Paystack routes transaction_charge (kobo) to MAIN account, remainder to subaccount.
            # We want affiliate subaccount to receive their full affiliate_commission_override (₦3,000).
            # Seller keeps: amount - affiliate_commission_override (e.g. 4,000 - 3,000 = 1,000).
            charge_naira = max(0.0, amount - affiliate_commission_override)
            transaction_charge = int(round(charge_naira * 100))  # in kobo (100,000 kobo = ₦1,000)
        else:
            transaction_charge = None

    # ── Upsert lead ───────────────────────────────────────────────────
    await db.leads.update_one(
        {"email": body.email.lower()},
        {
            "$set": {
                "name": body.name,
                "email": body.email.lower(),
                "source": "landing_page",
                "ip_address": get_real_client_ip(request),
                "converted": False,
                "price_offered": amount,
                "currency": currency,
                "tier": tier,
                "friend_discount_applied": friend_discount_applied,
            },
            "$setOnInsert": {"created_at": now},
        },
        upsert=True,
    )

    payment_method = (body.payment_method or ("card" if currency == "USD" else "bank_transfer")).strip().lower()
    channels = None
    if currency == "USD" or payment_method == "card":
        channels = ["card"]
    elif payment_method in ("bank_transfer", "pay_with_bank", "bank"):
        # Prioritize Bank Transfer / Instant Transfer first for fastest approval
        channels = ["bank_transfer", "bank", "card", "ussd", "qr"]

    callback_url = f"{settings.APP_URL}/api/payments/callback"
    order_items = build_order_items(
        product_slug=product_slug,
        product_title=product_title,
        tier=tier,
        unit_price=amount,
        quantity=1,
        items=[
            {
                "product_id": b["slug"],
                "sku": b["sku"],
                "name": b["title"],
                "unit_price": round(amount * b["price_naira"] / sum(x["price_naira"] for x in bundle_books), 2),
            }
            for b in bundle_books
        ] or None,
    )
    if bundle_books:
        # Order lines carry the split price; the order itself is one bundle.
        order_items[-1]["unit_price"] = order_items[-1]["total_price"] = round(
            amount - sum(i["total_price"] for i in order_items[:-1]), 2
        )
    primary_product_name = order_items[0]["name"] if order_items else (product_title or "The Academic Comeback Package")
    primary_product_sku = order_items[0]["product_sku"] if order_items else "ACP-BUNDLE"

    try:
        meta = {
            "name": body.name,
            "payment_method": payment_method,
            "currency": currency,
            "friend_discount_applied": friend_discount_applied,
            "friend_emails": valid_friend_emails,
            "commission_base_price": base_price_before_discount,
            "amount_paid": amount,
            "product_name": primary_product_name,
            "product_sku": primary_product_sku,
            "items": order_items,
        }
        if product_slug:
            meta["product_slug"] = product_slug
        if product_title:
            meta["product_title"] = product_title

        tx_data = await initialize_transaction(
            email=body.email.lower(),
            amount_naira=amount,
            reference=reference,
            callback_url=callback_url,
            metadata=meta,
            channels=channels,
            currency=currency if currency == "USD" else None,
            subaccount=subaccount_code if split_applied else None,
            transaction_charge=transaction_charge,
        )
    except Exception as e:
        err_msg = str(e)
        if currency == "USD" and ("Currency not supported" in err_msg or "currency" in err_msg.lower()):
            print(f"⚠️ Paystack USD not enabled on merchant account: {err_msg}. Falling back to NGN equivalent.")
            ngn_equivalent = amount * settings.USD_TO_NGN_RATE
            usd_meta = {
                "name": body.name,
                "payment_method": payment_method,
                "original_currency": "USD",
                "usd_amount": amount,
                "friend_discount_applied": friend_discount_applied,
                "friend_emails": valid_friend_emails,
                "commission_base_price": base_price_before_discount,
            }
            if product_slug:
                usd_meta["product_slug"] = product_slug
            if product_title:
                usd_meta["product_title"] = product_title

            try:
                tx_data = await initialize_transaction(
                    email=body.email.lower(),
                    amount_naira=ngn_equivalent,
                    reference=reference,
                    callback_url=callback_url,
                    metadata=usd_meta,
                    channels=channels,
                    currency=None,
                    subaccount=subaccount_code if split_applied else None,
                    transaction_charge=transaction_charge,
                )
            except Exception as fallback_err:
                print(f"❌ Paystack initiation fallback error: {fallback_err}")
                raise HTTPException(status_code=502, detail="Payment gateway error. Please try again.")
        else:
            print(f"❌ Paystack initiation error: {e}")
            raise HTTPException(status_code=502, detail="Payment gateway error. Please try again.")

    redirect_url = tx_data.get("authorization_url")
    access_code = tx_data.get("access_code")

    await db.pending_payments.update_one(
        {"reference": reference},
        {"$set": {
            "reference":                  reference,
            "charge_id":                  access_code,
            "va_id":                      None,
            "payment_method":             payment_method,
            "email":                      body.email.lower(),
            "name":                       body.name,
            "product_slug":               product_slug or None,
            "product_slugs":              [b["slug"] for b in bundle_books] or None,
            "coupon_code":                coupon_code,
            "product_title":              product_title or None,
            "book_title":                 product_title or None,
            "product_name":               primary_product_name,
            "product_sku":                primary_product_sku,
            "items":                      order_items,
            "base_price":                 amount,
            "commission_base_price":      base_price_before_discount,
            "amount":                     amount,
            "amount_paid":                amount,
            "currency":                   currency,
            "created_at":                 now,
            "referred_by":                referred_by,
            "is_recovery":                is_recovery,
            "split_applied":              split_applied,
            "tier":                       tier,
            "friend_discount_applied":    friend_discount_applied,
            "friend_emails":              valid_friend_emails,
            "affiliate_commission_override": affiliate_commission_override,
        }},
        upsert=True,
    )

    # ── Record in db.abandoned_transactions ───────────────────────────
    from ..services.abandoned_recovery_service import record_checkout_initialization
    await record_checkout_initialization(
        db,
        email=body.email.lower(),
        name=body.name,
        amount=amount,
        currency=currency,
        reference=reference,
        payment_method=payment_method,
        referred_by=referred_by,
        source="checkout_init",
        tier=tier,
    )

    return PaymentInitResponse(
        reference=reference,
        charge_id=access_code,
        action="redirect",
        redirect_url=redirect_url,
        amount=amount,
    )



@router.post("/verify", response_model=PaymentVerifyResponse)
@limiter.limit("30/minute")
async def verify_payment(body: PaymentVerifyRequest, request: Request, db=Depends(get_db)):
    """
    Step 2: Frontend polls this after customer claims to have paid.
    Verifies transaction with Paystack, then runs complete_payment().
    """
    existing_payment = await db.payments.find_one({"reference": body.reference, "status": "success"})
    if existing_payment:
        cust_email = (body.email or existing_payment.get("email") or "").strip().lower()
        user = await db.users.find_one({"email": cust_email})
        if user:
            token = create_access_token({"sub": str(user["_id"]), "email": user["email"], "role": "customer"})
            access_token = user.get("library_access_token")
            ml = f"/library?token={access_token}" if access_token else None
            return PaymentVerifyResponse(success=True, token=token, magic_link=ml, library_token=access_token, amount=existing_payment.get("amount", 0))
        completion = await complete_payment(
            db,
            reference=body.reference,
            email=cust_email,
            name=body.name or existing_payment.get("name") or "Student",
            amount=existing_payment.get("amount", 0),
            charge_id=existing_payment.get("charge_id"),
            gateway_response=existing_payment.get("gateway_response", {}),
            completed_via="polling",
            ip_address=get_real_client_ip(request),
            payment_method=body.payment_method,
        )
        ml = f"/library?token={completion['magic_token']}" if completion.get("magic_token") else None
        return PaymentVerifyResponse(success=True, token=completion["token"], magic_link=ml, library_token=completion.get("magic_token"), amount=existing_payment.get("amount", 0))

    try:
        result = await verify_transaction(body.reference)
    except Exception as e:
        print(f"❌ Paystack verify error: {e}")
        return PaymentVerifyResponse(success=False, message="Could not verify payment. Please try again.")

    if not result.get("status"):
        return PaymentVerifyResponse(success=False, message="Payment not yet confirmed. Please wait and try again.")

    data = result.get("data", {})
    if data.get("status") != "success":
        return PaymentVerifyResponse(
            success=False,
            message="Payment not yet confirmed. Please complete payment and try again."
        )

    amount_paid = data.get("amount", 0) / 100.0
    fee_paid = float((data.get("fees") or 0) / 100.0)
    now = datetime.now(timezone.utc)

    # ── Resolve email and name from body, pending_payments, or Paystack customer data ──
    pending = await db.pending_payments.find_one({"reference": body.reference})
    email = (body.email or "").strip().lower() if body.email else None
    name = (body.name or "").strip() if body.name else None

    if pending:
        if not email:
            email = (pending.get("email") or "").strip().lower()
        if not name or name == "Student":
            name = pending.get("name") or name

    cust = data.get("customer", {})
    if not email:
        email = (cust.get("email") or "").strip().lower()
    if not name or name == "Student":
        name = f"{cust.get('first_name', '')} {cust.get('last_name', '')}".strip() or name or "Student"

    # ── Verify amount matches expected pending amount (prevent tampering) ──
    expected_amount = float(pending.get("amount", 0) or 0) if pending else 0
    if expected_amount > 0 and not is_valid_paid_amount(amount_paid, expected_amount, fee_paid):
        return PaymentVerifyResponse(
            success=False,
            message="Payment amount does not match expected order total. Please contact support."
        )

    completion = await complete_payment(
        db,
        reference=body.reference,
        email=email,
        name=name,
        amount=amount_paid,
        charge_id=str(data.get("id")),
        gateway_response=data,
        completed_via="polling",
        ip_address=get_real_client_ip(request),
        payment_method=body.payment_method,
    )

    # Mark resolved if previously flagged
    await db.flagged_payments.update_one(
        {"reference": body.reference},
        {"$set": {
            "resolved": True,
            "resolved_at": now,
            "resolved_by": "polling_verification",
        }}
    )

    ml = f"/library?token={completion['magic_token']}" if completion.get("magic_token") else None
    return PaymentVerifyResponse(success=True, token=completion["token"], magic_link=ml, library_token=completion.get("magic_token"), amount=amount_paid)


@router.get("/callback")
async def payment_callback(
    request: Request,
    trxref: str = "",
    reference: str = "",
    db=Depends(get_db),
):
    """
    Paystack redirects here after payment completion.
    Looks up the pending order and redirects to welcome page with token.
    """
    from fastapi.responses import RedirectResponse

    ref = trxref or reference
    pending = await db.pending_payments.find_one({"reference": ref}) if ref else None
    if pending and pending.get("product_slug") in STANDALONE_PAGE_SLUGS:
        error_base = f"/{pending['product_slug']}"
    elif pending and (pending.get("product_slug") or pending.get("product_slugs")):
        error_base = "/"
    else:
        error_base = "/academic-comeback-package"

    if not ref:
        return RedirectResponse(f"{error_base}?error=missing_reference")

    try:
        result = await verify_transaction(ref)
        data = result.get("data", {})
    except Exception:
        return RedirectResponse(f"{error_base}?error=verify_failed&reference={ref}")

    if not result.get("status") or data.get("status") != "success":
        return RedirectResponse(f"{error_base}?error=payment_not_confirmed&reference={ref}")

    email = (pending.get("email") if pending else None) or data.get("customer", {}).get("email")
    if not email:
        return RedirectResponse(f"{error_base}?error=order_not_found&reference={ref}")

    name = (pending.get("name") if pending else None) or f"{data.get('customer', {}).get('first_name', '')} {data.get('customer', {}).get('last_name', '')}".strip() or "Student"
    amount_paid = data.get("amount", 0) / 100.0
    fee_paid = float((data.get("fees") or 0) / 100.0)

    # ── Verify amount paid matches expected pending amount (prevent tampering) ──
    expected_amount = float(pending.get("amount", 0) or 0) if pending else 0
    if expected_amount > 0 and not is_valid_paid_amount(amount_paid, expected_amount, fee_paid):
        print(f"⚠️ Payment callback: Amount mismatch for {ref}. Expected {expected_amount}, received {amount_paid}")
        return RedirectResponse(f"{error_base}?error=amount_mismatch&reference={ref}")

    completion = await complete_payment(
        db,
        reference=ref,
        email=email,
        name=name,
        amount=amount_paid,
        charge_id=str(data.get("id")),
        gateway_response=data,
        completed_via="callback",
        ip_address=get_real_client_ip(request),
        payment_method=pending.get("payment_method", "bank_transfer") if pending else "bank_transfer",
    )

    await db.flagged_payments.update_one(
        {"reference": ref},
        {"$set": {"resolved": True, "resolved_at": datetime.now(timezone.utc), "resolved_by": "callback"}}
    )

    user = await db.users.find_one({"_id": completion["user_id"]})
    access_token = user.get("library_access_token") if user else completion.get("magic_token")
    return RedirectResponse(f"/library?token={access_token}&welcome=1")


# ── Webhook processing helper ───────────────────────────────────────────────
async def process_webhook_payment(payload: dict, db):
    t_start = datetime.now(timezone.utc)
    data = payload.get("data", {})
    ref = data.get("reference")
    print(f"⏱ [webhook] start ref={ref} at={t_start.isoformat()}")
    if not ref:
        print("⚠️ Webhook payload missing reference")
        return

    # ── 1. Sales Subscription / Offer Invoices (SUB-*) ────────────────────────
    if str(ref).startswith("SUB-"):
        pending_sub = await db.pending_subscription_payments.find_one({"reference": ref})
        if not pending_sub:
            print(f"⚠️ Webhook: Unknown SUB reference {ref}")
            return
        if pending_sub.get("status") == "success":
            print(f"ℹ️ Webhook: SUB reference {ref} already marked success")
            return

        lead = await db.sales_leads.find_one({"generated_link_token": pending_sub["lead_token"]})
        if not lead:
            print(f"⚠️ Webhook: Lead not found for {ref}")
            return
        offer = await db.offers.find_one({"_id": lead["offer_id"]})
        if not offer:
            print(f"⚠️ Webhook: Offer not found for {ref}")
            return

        actual_paid = float((data.get("amount") or 0) / 100.0)
        fee_paid = float((data.get("fees") or 0) / 100.0)
        expected_amount = float(offer.get("price", 0) or 0)
        if expected_amount > 0 and not is_valid_paid_amount(actual_paid, expected_amount, fee_paid):
            print(f"⚠️ Webhook: Amount mismatch for SUB {ref}! Expected {expected_amount}, received {actual_paid}.")
            await db.flagged_payments.insert_one({
                "reference": ref,
                "reason": "amount_mismatch",
                "expected_amount": expected_amount,
                "amount_paid": actual_paid,
                "payload": data,
                "flagged_at": datetime.now(timezone.utc),
                "resolved": False,
            })
            return

        auth_info = data.get("authorization", {})
        card_token = auth_info.get("authorization_code", "")
        card_last4 = auth_info.get("last4", "")
        card_brand = auth_info.get("card_type", "")
        now = datetime.now(timezone.utc)

        await db.pending_subscription_payments.update_one(
            {"reference": ref},
            {"$set": {"status": "success", "gateway_response": payload}}
        )
        await db.sales_leads.update_one(
            {"_id": lead["_id"]},
            {"$set": {"status": "paid"}}
        )
        if offer.get("billing_type") == "recurring_monthly":
            await db.subscriptions.insert_one({
                "customer_name": lead["prospect_name"],
                "customer_email": lead["prospect_email"],
                "customer_phone": lead["prospect_phone"],
                "offer_id": lead["offer_id"],
                "sales_rep_id": lead["sales_rep_id"],
                "card_token": card_token,
                "card_last4": card_last4,
                "card_brand": card_brand,
                "status": "active",
                "next_charge_date": now + timedelta(days=30),
                "created_at": now
            })
        else:
            await db.sales_payments.insert_one({
                "customer_name": lead["prospect_name"],
                "customer_email": lead["prospect_email"],
                "offer_id": lead["offer_id"],
                "sales_rep_id": lead["sales_rep_id"],
                "amount": actual_paid,
                "reference": ref,
                "created_at": now
            })
        print(f"✅ Webhook: Sales transaction {ref} processed successfully")
        return

    # ── 2. Pre-orders & Multi-Book Catalog (ACP-PRE-*) ─────────────────────────
    pending = await db.pending_payments.find_one({"reference": ref})
    if str(ref).startswith("ACP-PRE-") or (pending and pending.get("is_preorder")):
        if not pending:
            print(f"⚠️ Webhook: No pending payment for preorder {ref}")
            return

        actual_paid = float((data.get("amount") or 0) / 100.0)
        fee_paid = float((data.get("fees") or 0) / 100.0)
        expected_amount = float(pending.get("amount", 0) or 0)
        if expected_amount > 0 and not is_valid_paid_amount(actual_paid, expected_amount, fee_paid):
            print(f"⚠️ Webhook: Amount mismatch for preorder {ref}! Expected {expected_amount}, received {actual_paid}.")
            await db.flagged_payments.insert_one({
                "reference": ref,
                "reason": "amount_mismatch",
                "expected_amount": expected_amount,
                "amount_paid": actual_paid,
                "payload": data,
                "flagged_at": datetime.now(timezone.utc),
                "resolved": False,
            })
            return

        now = datetime.now(timezone.utc)
        pre_order_doc = {
            "reference": ref,
            "charge_id": str(data.get("id")),
            "email": pending.get("email", ""),
            "name": pending.get("name", "Customer"),
            "book_id": pending.get("book_id", "book"),
            "book_title": pending.get("book_title", "Pre-order Book"),
            "base_price": expected_amount,
            "amount_charged": actual_paid,
            "amount": expected_amount,
            "currency": "NGN",
            "paid_at": now,
            "created_at": now,
            "delivered": False,
            "delivered_at": None,
            "refund_requested": False,
            "refund_reason": None,
            "refund_requested_at": None,
            "gateway_response": data,
        }
        await db.pre_orders.update_one({"reference": ref}, {"$set": pre_order_doc}, upsert=True)
        await db.payments.update_one(
            {"reference": ref},
            {"$set": {
                "reference": ref,
                "charge_id": str(data.get("id")),
                "email": pending.get("email", ""),
                "name": pending.get("name", "Customer"),
                "base_price": expected_amount,
                "amount_charged": actual_paid,
                "amount": expected_amount,
                "currency": "NGN",
                "gateway": "paystack",
                "status": "success",
                "type": "preorder",
                "book_title": pending.get("book_title", "Pre-order Book"),
                "created_at": now,
            }},
            upsert=True,
        )
        print(f"✅ Webhook: Preorder {ref} fulfilled into db.pre_orders")
        return

    # ── 3. Main Funnel Academic Comeback Package (ACP-*) ──────────────────────
    if not pending:
        if not str(ref).startswith("ACP-"):
            print(f"⚠️ Webhook: Unknown non-ACP reference {ref}")
            return
        await db.flagged_payments.insert_one({
            "reference": ref,
            "reason": "no_matching_pending_payment",
            "payload": data,
            "flagged_at": datetime.now(timezone.utc),
            "resolved": False,
        })
        try:
            flagged_email = data.get("customer", {}).get("email") or "unknown"
            flagged_amount = (data.get("amount") or 0) / 100.0
            await send_email(
                settings.ADMIN_EMAIL,
                f"⚠️ Webhook flagged for manual review — {ref}",
                f"<p>A verified Paystack webhook arrived for reference <b>{ref}</b> "
                f"with no matching pending_payments record.</p>"
                f"<p>Payload claims: email={flagged_email}, amount={flagged_amount}</p>"
                f"<p>No access was granted automatically. Check the flagged_payments "
                f"collection and grant access manually if this is a legitimate payment.</p>",
            )
        except Exception as alert_err:
            print(f"❌ Failed to send manual-review alert for {ref}: {alert_err}")
        print(f"⚠️ Webhook: {ref} has no matching pending_payments record — flagged for manual review, no access granted")
        return
    else:
        email = pending.get("email")
        name = pending.get("name")
        amount_paid = (data.get("amount") or 0) / 100.0 or pending.get("amount", 2000)
        charge_id = str(data.get("id")) or pending.get("charge_id")
        payment_method = pending.get("payment_method")

        # ── Verify amount paid matches expected pending amount (prevent tampering) ──
        expected_amount = float(pending.get("amount", 0) or 0)
        actual_paid = float((data.get("amount") or 0) / 100.0)
        fee_paid = float((data.get("fees") or 0) / 100.0)
        if expected_amount > 0 and actual_paid > 0 and not is_valid_paid_amount(actual_paid, expected_amount, fee_paid):
            print(f"⚠️ Webhook: Amount mismatch for {ref}! Expected {expected_amount}, received {actual_paid}. Flagging for manual review.")
            await db.flagged_payments.insert_one({
                "reference": ref,
                "reason": "amount_mismatch",
                "expected_amount": expected_amount,
                "amount_paid": actual_paid,
                "payload": data,
                "flagged_at": datetime.now(timezone.utc),
                "resolved": False,
            })
            return

    if not email:
        print(f"⚠️ Webhook: Missing customer email for {ref}")
        return

    await complete_payment(
        db,
        reference=ref,
        email=email,
        name=name,
        amount=amount_paid,
        charge_id=charge_id,
        gateway_response=data,
        completed_via="webhook",
        payment_method=payment_method,
    )
    t_end = datetime.now(timezone.utc)
    print(f"✅ Webhook: Payment {ref} processed (completion verified/backfilled). "
          f"⏱ [webhook] end ref={ref} at={t_end.isoformat()} elapsed={(t_end - t_start).total_seconds():.3f}s")


# ── Webhook endpoint ──────────────────────────────────────────────────────────
@router.post("/webhook")
async def paystack_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db=Depends(get_db)
):
    """
    Asynchronous webhook endpoint for Paystack payment completion events.
    Verifies x-paystack-signature (HMAC-SHA512 of request body using secret key).
    """
    raw_body = await request.body()
    signature = request.headers.get("x-paystack-signature")

    body_text = ""
    try:
        body_text = raw_body.decode("utf-8")
    except Exception as e:
        body_text = f"Error decoding body: {e}"

    log_entry = {
        "received_at": datetime.now(timezone.utc),
        "headers": {k: v for k, v in request.headers.items() if k.lower() != "authorization"},
        "body": body_text,
        "signature_received": signature,
        "ip": get_real_client_ip(request)
    }

    try:
        await db.webhook_logs.insert_one(log_entry)
    except Exception as db_err:
        print(f"❌ Failed to write webhook log to DB: {db_err}")

    secret_key = (settings.PAYSTACK_SECRET_KEY or "").strip()
    if not secret_key:
        print("❌ Webhook rejected: PAYSTACK_SECRET_KEY is not configured on the server")
        raise HTTPException(status_code=500, detail="Webhook verification not configured")

    if not signature:
        print("⚠️ Webhook rejected: x-paystack-signature header missing")
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    computed_signature = hmac.new(
        secret_key.encode("utf-8"),
        raw_body,
        hashlib.sha512,
    ).hexdigest()

    if not hmac.compare_digest(signature.strip(), computed_signature):
        print("⚠️ Webhook rejected: Paystack signature verification failed")
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    event = payload.get("event")
    data = payload.get("data", {})
    status = data.get("status")

    print(f"📥 Received Paystack webhook: event={event}, status={status}")

    if event == "charge.success" and status == "success":
        background_tasks.add_task(process_webhook_payment, payload, db)

    return {"status": "received"}


@router.get("/recovery-redirect")
async def recovery_redirect(
    ref: str = "",
    tier: str = None,
    db=Depends(get_db),
):
    """
    One-click recovery link handler embedded in recovery emails.
    Checks if customer already completed payment; if not, initializes a fresh
    Paystack transaction reference and redirects straight to the Paystack checkout URL.
    """
    from fastapi.responses import RedirectResponse, HTMLResponse
    from ..services.abandoned_recovery_service import is_buyer, mark_transaction_recovered

    if not ref:
        return RedirectResponse("/")

    tx = await db.abandoned_transactions.find_one({"reference": ref})
    if not tx:
        return RedirectResponse("/us")

    email = tx.get("email")
    if await is_buyer(db, email):
        await mark_transaction_recovered(db, email=email)
        user = await db.users.find_one({"email": email})
        token = user.get("library_access_token") if user else None
        if token:
            return RedirectResponse(f"/library?token={token}")
        return RedirectResponse("/")

    name = tx.get("name") or "Student"
    currency = tx.get("currency", "NGN").upper()
    
    # Resolve selected tier (param overrides stored tx tier, defaulting to complete)
    tier_selected = (tier or tx.get("tier") or "complete").strip().lower()
    if tier_selected not in ("starter", "complete", "vip"):
        tier_selected = "complete"

    is_usd = currency == "USD"
    if tier_selected == "starter":
        amount = float(settings.TIER_STARTER_PRICE_USD if is_usd else settings.TIER_STARTER_PRICE_NAIRA)
    elif tier_selected == "vip":
        amount = float(settings.TIER_VIP_PRICE_USD if is_usd else settings.TIER_VIP_PRICE_NAIRA)
    else:
        amount = get_package_price(currency=currency)

    # Send people back to the order they left, not to a different product.
    original = await db.pending_payments.find_one({"reference": ref}) or {}
    order_fields = {}
    if original.get("product_slug") or original.get("product_slugs"):
        amount = float(original.get("amount") or amount)
        order_fields = {
            k: original.get(k)
            for k in ("product_slug", "product_slugs", "product_title", "book_title",
                      "product_name", "product_sku", "items", "coupon_code")
        }

    tier = tier_selected
    payment_method = tx.get("payment_method") or "pay_with_bank"
    # Recovery Policy: Follow-up email recovery sales belong 100% to the merchant.
    # No affiliate attribution or subaccount split is applied.
    referred_by = None

    # Generate a fresh Paystack transaction reference for this recovery attempt
    new_reference = f"ACP-REC-{uuid.uuid4().hex[:10].upper()}"
    callback_url = f"{settings.APP_URL}/api/payments/callback"

    channels = ["bank_transfer"] if payment_method == "bank_transfer" else (["card"] if payment_method == "card" else None)

    try:
        tx_data = await initialize_transaction(
            email=email,
            amount_naira=amount,
            reference=new_reference,
            callback_url=callback_url,
            metadata={"name": name, "payment_method": payment_method, "currency": currency, "tier": tier, "is_recovery": True, "recovery_from_ref": ref, "recovery_source": "email_redirect"},
            channels=channels,
            currency=currency if currency == "USD" else None,
        )
        auth_url = tx_data.get("authorization_url")
        access_code = tx_data.get("access_code")

        # Save pending record for fresh reference
        now = datetime.now(timezone.utc)
        await db.pending_payments.update_one(
            {"reference": new_reference},
            {"$set": {
                "reference": new_reference,
                "charge_id": access_code,
                "email": email,
                "name": name,
                "base_price": amount,
                "amount": amount,
                "currency": currency,
                "created_at": now,
                "referred_by": None,
                "is_recovery": True,
                "recovery_source": "email_redirect",
                "split_applied": False,
                "original_reference": ref,
                "tier": tier,
                **order_fields,
            }},
            upsert=True,
        )

        if auth_url:
            return RedirectResponse(auth_url, status_code=302)
    except Exception as e:
        print(f"❌ Error generating fresh recovery Paystack URL: {e}")

    # Fallback if Paystack init fails: redirect to sales page with email prefilled
    return RedirectResponse(f"/us?email={email}", status_code=302)


@router.get("/abandoned/unsubscribe")
async def recovery_unsubscribe(
    token: str = "",
    db=Depends(get_db),
):
    """
    Unsubscribe endpoint for abandoned transaction recovery emails.
    """
    from fastapi.responses import HTMLResponse
    from ..services.abandoned_recovery_service import unsubscribe_email

    if token:
        tx = await db.abandoned_transactions.find_one({"unsubscribe_token": token})
        if tx and tx.get("email"):
            await unsubscribe_email(db, tx["email"])

    return HTMLResponse(
        content="""
        <!DOCTYPE html>
        <html>
        <head>
          <title>Unsubscribed</title>
          <meta name="viewport" content="width=device-width, initial-scale=1.0">
          <style>
            body { font-family: system-ui, sans-serif; background: #0d0f14; color: #fff; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; }
            .card { background: #161922; border: 1px solid #2a2e3d; padding: 40px; border-radius: 16px; text-align: center; max-width: 400px; }
            h2 { color: #d4a63a; margin-top: 0; }
            p { color: #aaa; font-size: 15px; line-height: 1.5; }
            a { color: #d4a63a; text-decoration: none; font-weight: 600; display: inline-block; margin-top: 16px; }
          </style>
        </head>
        <body>
          <div class="card">
            <h2>You've been unsubscribed</h2>
            <p>You will no longer receive payment reminder emails for your order.</p>
            <a href="/">Return to Homepage</a>
          </div>
        </body>
        </html>
        """,
        status_code=200,
    )


@router.get("/product-info")
async def get_product_info(slug: Optional[str] = None, title: Optional[str] = None, db=Depends(get_db)):
    """Return public product information, dynamic price in NGN and USD."""
    clean_slug = (slug or "").strip().lower()
    if clean_slug in ("academic-comeback-package", "academic-comeback", "acp"):
        now_dt = datetime.now(timezone.utc)
        promo_active = is_academic_comeback_promo_active(now_dt)
        p_naira = get_package_price("NGN", now_dt)
        p_usd = get_package_price("USD", now_dt)
        return {
            "id": "academic-comeback-package",
            "title": "The Academic Comeback Package",
            "slug": "academic-comeback-package",
            "description": "The complete 7-part academic recovery and high-performance study system.",
            "price_naira": p_naira,
            "price_usd": p_usd,
            "promo_active": promo_active,
            "promo_end_date": getattr(settings, "ACADEMIC_COMEBACK_PROMO_END_DATE", "2027-01-01T00:00:00+01:00"),
        }

    canonical = get_canonical_product(slug=slug, title=title)
    query_parts = []
    if slug:
        clean_slug = slug.strip().lower()
        query_parts.extend([
            {"slug": clean_slug},
            {"title": {"$regex": f"^{re.escape(clean_slug)}$", "$options": "i"}},
        ])
    if title:
        clean_title = title.strip()
        query_parts.append({"title": {"$regex": f"^{re.escape(clean_title)}$", "$options": "i"}})

    if not query_parts and not canonical:
        raise HTTPException(status_code=400, detail="slug or title required")

    product = await db.products.find_one({"$or": query_parts, "is_active": True}) if (query_parts and db is not None) else None
    if not product and not canonical:
        raise HTTPException(status_code=404, detail="Product not found")

    if product:
        title_val = product.get("title") or (canonical.get("title") if canonical else "")
        slug_val = product.get("slug") or (canonical.get("slug") if canonical else None)
        desc_val = product.get("description") or (canonical.get("description") if canonical else "")

        raw_naira = product.get("price_naira") if product.get("price_naira") is not None else product.get("price")
        price_naira = float(raw_naira) if raw_naira is not None else float(settings.PRODUCT_PRICE_NAIRA)

        raw_usd = product.get("price_usd")
        price_usd = float(raw_usd) if raw_usd is not None else (price_naira / settings.USD_TO_NGN_RATE)

        # If it's a canonical product, ensure legacy ₦2,000 doesn't override ₦5,000
        if canonical:
            price_naira = max(price_naira, float(canonical.get("price_naira", 5000)))
            price_usd = max(price_usd, float(canonical.get("price_usd", 15.0)))
    else:
        title_val = canonical["title"]
        slug_val = canonical.get("slug")
        desc_val = canonical.get("description", "")
        price_naira = float(canonical.get("price_naira", 5000))
        price_usd = float(canonical.get("price_usd", 15.0))

    return {
        "id": str(product["_id"]) if product and "_id" in product else (str(canonical.get("order")) if canonical else "prod"),
        "title": title_val,
        "slug": slug_val,
        "description": desc_val,
        "price_naira": price_naira,
        "price_usd": price_usd,
    }


