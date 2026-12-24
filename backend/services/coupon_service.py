"""
Review incentive coupon generation and tracking service.
Issues single-use 20% discount codes to reviewers upon verified submission.
"""
import secrets
from datetime import datetime, timezone
from typing import Optional

from ..config import get_settings
from ..services.email_service import send_email, render_template

settings = get_settings()


RETURNING_CUSTOMER_CODE = "SCALEVIP"
RETURNING_CUSTOMER_PERCENT = 20


async def resolve_coupon_percent(db, code: str, email: str) -> int:
    """
    Return the discount percent for a code, or raise ValueError with a message
    that can be shown to the customer.

    SCALEVIP is for people who have already bought something. REV20-* codes are
    single-use. The email that carries one says it can be passed to a friend, so
    whoever uses it first gets the discount.
    """
    code = (code or "").strip().upper()
    email = (email or "").strip().lower()

    if code == RETURNING_CUSTOMER_CODE:
        if not await db.payments.find_one({"email": email, "status": "success"}):
            raise ValueError(
                "SCALEVIP is for returning customers. Use the email address you bought with before."
            )
        return RETURNING_CUSTOMER_PERCENT

    coupon = await db.coupons.find_one({"code": code})
    if not coupon:
        raise ValueError("That discount code is not valid. Please check it and try again.")
    if coupon.get("used"):
        raise ValueError("That discount code has already been used.")
    return int(coupon.get("discount_percent") or 0)


async def mark_coupon_used(db, code: Optional[str], reference: str) -> None:
    """Spend a single-use code once its order is paid. SCALEVIP stays reusable."""
    if code and code != RETURNING_CUSTOMER_CODE:
        await db.coupons.update_one(
            {"code": code},
            {"$set": {"used": True, "used_at": datetime.now(timezone.utc), "used_reference": reference}},
        )


async def issue_review_coupon(db, email: str, name: str) -> Optional[str]:
    """
    Creates a single-use 20% discount coupon and sends the thank-you email.
    """
    if not email:
        return None

    email = email.strip().lower()
    coupon_code = f"REV20-{secrets.token_hex(3).upper()}"
    now = datetime.now(timezone.utc)

    # Save to coupons collection
    await db.coupons.update_one(
        {"code": coupon_code},
        {
            "$set": {
                "code": coupon_code,
                "discount_percent": 20,
                "used": False,
                "issued_to": email,
                "created_at": now,
                "reason": "customer_review_incentive",
            }
        },
        upsert=True,
    )

    # Deliver thank you email
    try:
        html = render_template(
            "review_thank_you_coupon.html",
            name=name.split()[0] if name else "Friend",
            coupon_code=coupon_code,
            discount_percent=20,
            app_url=settings.APP_URL,
        )
        await send_email(
            email,
            f"🎁 Your 20% Discount Gift is Here, {name.split()[0] if name else 'Friend'}!",
            html,
        )
    except Exception as e:
        print(f"⚠️ Failed to send review coupon email to {email}: {e}")

    return coupon_code
