// Checkout Logic — Flutterwave V4 Dual Payment Methods
// Bank Transfer (virtual account) + Pay with Bank (Mono redirect)
const API_BASE = '/api';

// FastAPI/Pydantic 422 responses put `detail` as an array of {msg, ...}
// objects, not a string — stringifying it directly renders the literal
// text "[object Object]" to the user, including at the checkout step.
// Defined here (not just relying on index.html's copy) so this file works
// correctly even if loaded on its own.
if (typeof formatApiError !== 'function') {
  var formatApiError = function(detail, fallback) {
    fallback = fallback || 'Something went wrong. Please try again.';
    if (!detail) return fallback;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) {
      const msgs = detail.map(d => (d && typeof d === 'object' && d.msg) ? d.msg : String(d));
      return msgs.filter(Boolean).join(' ') || fallback;
    }
    return fallback;
  };
}

// ── Standalone Book Price Enforcer ──────────────────────────────────────────
// Guarantees that standalone book sales pages permanently display and charge ₦5,000,
// and immediately sanitizes any button or badge if an external or cached script mutated it.
function enforceStandaloneBookPricing() {
  if (!window.PRODUCT_SLUG) return;
  const canonicalPrice = (typeof window.PRODUCT_PRICE === 'number' && window.PRODUCT_PRICE > 0)
    ? window.PRODUCT_PRICE
    : 5000;
  const priceFormatted = '₦' + canonicalPrice.toLocaleString();

  // 1. Sanitize any button or container on the page that mentions ₦20,000 or old bundle pricing
  document.querySelectorAll('button, a, span, p, div').forEach(function(el) {
    if (el.closest('#checkout-modal')) return;
    if (el.tagName === 'BUTTON' || el.classList.contains('hero-pill-btn') || el.classList.contains('btn--mega')) {
      if (el.textContent.includes('₦20,000')) {
        el.innerHTML = el.innerHTML.replace(/₦20,000/g, priceFormatted);
      }
    }
    if (el.classList.contains('hero-electric-badge__amount') && el.textContent.includes('₦20,000')) {
      el.textContent = priceFormatted;
    }
  });

  // 2. Enforce priceFormatted on all .price-current elements outside the modal
  document.querySelectorAll('.price-current').forEach(function(el) {
    if (!el.closest('#checkout-modal')) {
      el.textContent = priceFormatted;
    }
  });
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', enforceStandaloneBookPricing);
} else {
  enforceStandaloneBookPricing();
}
window.addEventListener('load', enforceStandaloneBookPricing);

const modal = document.getElementById('checkout-modal');
const form  = document.getElementById('lead-form');
let userEmail         = '';
let userName          = '';
let currentChargeId   = null;
let currentReference  = null;
let currentVaId       = null;
let currentPayMethod  = 'bank_transfer';
let pollingTimer      = null;
let pollStartedAt     = null;

// ── Pending payment persistence ───────────────────────────────────────────────
// Survives tab close / navigation, so a customer who transfers the money and
// then closes the tab (or comes back later) can still resume verification
// instead of losing the reference and never getting their welcome email.
const PENDING_KEY = 'ac_pending_payment';

function savePendingPayment(bankDetails) {
  try {
    localStorage.setItem(PENDING_KEY, JSON.stringify({
      email: userEmail,
      name: userName,
      charge_id: currentChargeId,
      reference: currentReference,
      va_id: currentVaId,
      payment_method: currentPayMethod,
      bank_details: bankDetails,
      saved_at: Date.now(),
    }));
  } catch (err) { /* localStorage unavailable — non-fatal */ }
}

function clearPendingPayment() {
  try { localStorage.removeItem(PENDING_KEY); } catch (err) { /* ignore */ }
}

function loadPendingPayment() {
  try {
    const raw = localStorage.getItem(PENDING_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch (err) {
    return null;
  }
}

// ── Meta Pixel Purchase — fired ONLY from here, ONLY on a genuine
// success:true response from /api/payments/verify, never from a page
// load. Both real completion paths (the active poll loop below, and the
// silent resume-on-load check for a customer who closed the tab) call
// this, so a purchase is reported exactly once regardless of which path
// actually receives the confirmation.
//
// Two layers of duplicate protection: a per-reference localStorage flag
// (this browser will never fire the same reference twice) and Meta's own
// eventID-based dedup (same reference fired from a different device/
// session within Meta's window is still deduplicated on their side).
function trackTelemetry(eventName, extra = {}) {
  try {
    const params = new URLSearchParams(window.location.search);
    const refCode = (typeof getCookie === 'function' ? getCookie('ac_ref') : null) ||
                    localStorage.getItem('ac_referral_code') ||
                    localStorage.getItem('ac_ref') ||
                    params.get('ref') || null;
    const utmSource = params.get('utm_source') || null;
    fetch('/api/tracking/event', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        event_name: eventName,
        referral_code: refCode,
        utm_source: utmSource,
        url: window.location.href,
        ...extra
      })
    }).catch(() => {});
  } catch (e) {}
}

function fireVerifiedPurchase(reference, amount) {
  if (!reference) return;
  const guardKey = 'ac_purchase_fired_' + reference;
  try {
    if (localStorage.getItem(guardKey)) return;
    localStorage.setItem(guardKey, '1');
  } catch (err) { /* localStorage unavailable — fire anyway, best effort */ }

  if (typeof fbq === 'function') {
    fbq('track', 'Purchase', { value: Number(amount) || 0, currency: 'NGN' }, { eventID: reference });
  }
  trackTelemetry('payment_completed', { reference, amount });
}

function openCheckout() {
  modal.classList.add('open');
  document.body.style.overflow = 'hidden';
  trackTelemetry('checkout_view');
  if (typeof fbq === 'function') {
    fbq('track', 'InitiateCheckout', {
      content_name: window.PRODUCT_TITLE || 'Academic Comeback Package',
      value: getActiveBasePrice(),
      currency: 'NGN'
    });
  }
}

// Track top-of-funnel landing_view
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', function() { trackTelemetry('landing_view'); });
} else {
  trackTelemetry('landing_view');
}

function closeCheckout() {
  modal.classList.remove('open');
  document.body.style.overflow = '';
  if (pollingTimer) { clearTimeout(pollingTimer); pollingTimer = null; }
}

function showStep(step) {
  document.querySelectorAll('.modal__step').forEach(el => el.classList.remove('active'));
  document.getElementById('step' + step).classList.add('active');
}

function resetCheckout() {
  showStep(1);
  hideBankDetails();
  document.getElementById('payment-spinner').style.display = 'block';
  document.getElementById('payment-error').style.display = 'none';
  document.getElementById('payment-success').style.display = 'none';
}

function hideBankDetails() {
  const bd = document.getElementById('bank-details');
  if (bd) bd.style.display = 'none';
}

function showPaymentError(msg) {
  document.getElementById('payment-spinner').style.display = 'none';
  hideBankDetails();
  document.getElementById('payment-error').style.display = 'block';
  document.getElementById('payment-error-msg').textContent = msg || 'Something went wrong. Please try again.';
}

// ── Payment method selector toggle ────────────────────────────────────────────
function selectPaymentMethod(selectedVal) {
  currentPayMethod = selectedVal;
  document.querySelectorAll('.payment-method-option').forEach(opt => {
    const radio = opt.querySelector('input[type="radio"]');
    if (radio) {
      if (radio.value === selectedVal) {
        radio.checked = true;
        opt.classList.add('selected');
      } else {
        radio.checked = false;
        opt.classList.remove('selected');
      }
    }
  });
}

document.querySelectorAll('.payment-method-option').forEach(opt => {
  opt.addEventListener('click', (e) => {
    const radio = opt.querySelector('input[type="radio"]');
    if (radio) {
      selectPaymentMethod(radio.value);
    }
  });
});

document.querySelectorAll('.payment-method-option input[type="radio"]').forEach(radio => {
  radio.addEventListener('change', () => {
    selectPaymentMethod(radio.value);
  });
});

// ── Viral Referral Discount Controller ("Refer 3 Friends, Save ₦1,000") ──────
function getActiveBasePrice() {
  if (typeof window.PRODUCT_PRICE === 'number' && window.PRODUCT_PRICE > 0) {
    return window.PRODUCT_PRICE;
  }
  if (typeof window.PRODUCT_PRICE === 'string' && Number(window.PRODUCT_PRICE) > 0) {
    return Number(window.PRODUCT_PRICE);
  }
  return 10000;
}

// ── Discount code (SCALEVIP or a review code) ───────────────────────────────
// Added here so every checkout page gets it. The server checks the code.
function initDiscountCode() {
  const submit = document.getElementById('submit-lead') || document.getElementById('submit-btn');
  if (!submit || document.getElementById('coupon-code')) return;
  const box = document.createElement('div');
  box.className = 'form-group';
  box.innerHTML = `
    <label for="coupon-code">Discount code (optional)</label>
    <input type="text" id="coupon-code" maxlength="40" autocomplete="off" autocapitalize="characters" placeholder="e.g. SCALEVIP">
    <p id="coupon-msg" role="alert" style="display:none; margin:6px 0 0; font-size:0.85rem; color:#b91c1c;"></p>`;
  submit.before(box);
}
initDiscountCode();

function showCouponError(text) {
  const el = document.getElementById('coupon-msg');
  if (!el) return false;
  el.textContent = text || '';
  el.style.display = text ? 'block' : 'none';
  return true;
}

function initViralDiscount() {
  const viralBox = document.getElementById('viral-discount-box');
  const viralToggle = document.getElementById('viral-toggle');
  const viralWrap = document.getElementById('viral-inputs-wrap');
  const f1 = document.getElementById('friend-email-1');
  const f2 = document.getElementById('friend-email-2');
  const f3 = document.getElementById('friend-email-3');
  const msgEl = document.getElementById('viral-validation-msg');
  const submitBtn = document.getElementById('submit-lead') || document.getElementById('submit-btn');
  const priceLabel = document.getElementById('viral-discount-price-label');
  const origLabel = document.getElementById('viral-original-price-label');

  if (!viralBox || !viralToggle || !viralWrap) return;

  const basePrice = getActiveBasePrice();
  const discountPrice = Math.max(500, basePrice - 1000);

  if (priceLabel) priceLabel.textContent = `₦${discountPrice.toLocaleString()}`;
  if (origLabel) origLabel.textContent = `₦${basePrice.toLocaleString()}`;

  function validate() {
    if (!viralToggle.checked) return { active: false, valid: false, emails: [] };
    const emailInput = document.getElementById('email');
    const buyerEmail = (emailInput ? emailInput.value : '').trim().toLowerCase();
    const emails = [
      (f1 ? f1.value : '').trim().toLowerCase(),
      (f2 ? f2.value : '').trim().toLowerCase(),
      (f3 ? f3.value : '').trim().toLowerCase()
    ];
    const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

    // Check if empty
    if (!emails[0] && !emails[1] && !emails[2]) {
      return { active: true, valid: false, emails: [], msg: "Enter 3 friends' emails to unlock your ₦1,000 discount.", state: 'info' };
    }

    for (let i = 0; i < 3; i++) {
      if (!emails[i]) {
        return { active: true, valid: false, emails: [], msg: `Please enter all 3 friend emails (friend #${i + 1} is missing).`, state: 'error' };
      }
      if (!emailRegex.test(emails[i])) {
        return { active: true, valid: false, emails: [], msg: `'${emails[i]}' is not a valid email address.`, state: 'error' };
      }
    }

    if (new Set(emails).size !== 3) {
      return { active: true, valid: false, emails: [], msg: 'All 3 friend emails must be unique and different from each other.', state: 'error' };
    }

    if (buyerEmail && emails.includes(buyerEmail)) {
      return { active: true, valid: false, emails: [], msg: 'You cannot enter your own email address as one of your 3 friends.', state: 'error' };
    }

    return { active: true, valid: true, emails: emails, msg: `₦1,000 viral discount unlocked! You pay only ₦${discountPrice.toLocaleString()}.`, state: 'success' };
  }

  function updateUI() {
    const res = validate();
    if (!viralToggle.checked) {
      viralWrap.style.display = 'none';
      viralBox.classList.remove('active');
      if (msgEl) {
        msgEl.className = 'viral-validation-msg';
        msgEl.style.display = 'none';
      }
      if (submitBtn && !submitBtn.disabled) {
        submitBtn.innerHTML = `Proceed to Payment — <span class="price-current">₦${basePrice.toLocaleString()}</span> <i class="bi bi-arrow-right"></i>`;
      }
      return;
    }

    viralWrap.style.display = 'block';
    viralBox.classList.add('active');

    if (msgEl) {
      msgEl.className = `viral-validation-msg ${res.state}`;
      msgEl.innerHTML = (res.state === 'success' ? '<i class="bi bi-check-circle-fill"></i> ' : '<i class="bi bi-info-circle-fill"></i> ') + res.msg;
      msgEl.style.display = 'block';
    }

    [f1, f2, f3].forEach(input => {
      if (!input) return;
      const val = input.value.trim().toLowerCase();
      if (!val) {
        input.classList.remove('valid', 'invalid');
      } else if (/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(val)) {
        input.classList.add('valid');
        input.classList.remove('invalid');
      } else {
        input.classList.add('invalid');
        input.classList.remove('valid');
      }
    });

    if (submitBtn && !submitBtn.disabled) {
      if (res.valid) {
        submitBtn.innerHTML = `Proceed to Payment — <span class="price-current">₦${discountPrice.toLocaleString()}</span> <span class="viral-applied-pill">₦1,000 OFF</span> <i class="bi bi-arrow-right"></i>`;
      } else {
        submitBtn.innerHTML = `Proceed to Payment — <span class="price-current">₦${basePrice.toLocaleString()}</span> <i class="bi bi-arrow-right"></i>`;
      }
    }
  }

  viralToggle.addEventListener('change', updateUI);
  [f1, f2, f3].forEach(input => {
    if (input) input.addEventListener('input', updateUI);
  });
  const buyerEmailInput = document.getElementById('email');
  if (buyerEmailInput) {
    buyerEmailInput.addEventListener('input', () => {
      if (viralToggle.checked) updateUI();
    });
  }

  updateUI();
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initViralDiscount);
} else {
  initViralDiscount();
}

// ── Step 1: Submit lead form → initialize payment ─────────────────────────────
form.addEventListener('submit', async (e) => {
  e.preventDefault();
  const nameInput  = document.getElementById('name');
  const emailInput = document.getElementById('email');
  const btn        = document.getElementById('submit-lead') || document.getElementById('submit-btn');

  userName  = nameInput.value.trim();
  userEmail = emailInput.value.trim();

  // Viral discount verification
  const viralToggle = document.getElementById('viral-toggle');
  let friendEmailsPayload = null;
  const couponCode = (document.getElementById('coupon-code')?.value || '').trim().toUpperCase();
  showCouponError('');
  if (viralToggle && viralToggle.checked) {
    const f1 = (document.getElementById('friend-email-1')?.value || '').trim().toLowerCase();
    const f2 = (document.getElementById('friend-email-2')?.value || '').trim().toLowerCase();
    const f3 = (document.getElementById('friend-email-3')?.value || '').trim().toLowerCase();
    const emails = [f1, f2, f3];
    const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
    const msgEl = document.getElementById('viral-validation-msg');

    for (let i = 0; i < 3; i++) {
      if (!emails[i] || !emailRegex.test(emails[i])) {
        if (msgEl) {
          msgEl.className = 'viral-validation-msg error';
          msgEl.innerHTML = `<i class="bi bi-exclamation-triangle-fill"></i> Please enter 3 valid friend email addresses to claim your ₦1,000 discount, or uncheck the discount box.`;
          msgEl.style.display = 'block';
        }
        if (btn) {
          btn.disabled = false;
          btn.innerHTML = `Proceed to Payment — <span class="price-current">₦${getActiveBasePrice().toLocaleString()}</span> <i class="bi bi-arrow-right"></i>`;
        }
        return;
      }
    }
    if (new Set(emails).size !== 3) {
      if (msgEl) {
        msgEl.className = 'viral-validation-msg error';
        msgEl.innerHTML = `<i class="bi bi-exclamation-triangle-fill"></i> All 3 friend emails must be different from each other.`;
        msgEl.style.display = 'block';
      }
      if (btn) {
        btn.disabled = false;
        btn.innerHTML = `Proceed to Payment — <span class="price-current">₦${getActiveBasePrice().toLocaleString()}</span> <i class="bi bi-arrow-right"></i>`;
      }
      return;
    }
    if (emails.includes(userEmail.toLowerCase())) {
      if (msgEl) {
        msgEl.className = 'viral-validation-msg error';
        msgEl.innerHTML = `<i class="bi bi-exclamation-triangle-fill"></i> You cannot enter your own email as one of your 3 friends.`;
        msgEl.style.display = 'block';
      }
      if (btn) {
        btn.disabled = false;
        btn.innerHTML = `Proceed to Payment — <span class="price-current">₦${getActiveBasePrice().toLocaleString()}</span> <i class="bi bi-arrow-right"></i>`;
      }
      return;
    }
    friendEmailsPayload = emails;
  }

  // Track Lead event in Meta Pixel & Telemetry
  const basePriceForTracking = getActiveBasePrice();
  if (typeof fbq === 'function') {
    fbq('track', 'Lead', {
      content_name: window.PRODUCT_TITLE || 'Academic Comeback Package',
      value: friendEmailsPayload ? Math.max(500, basePriceForTracking - 1000) : basePriceForTracking,
      currency: 'NGN'
    });
  }
  trackTelemetry('lead_submitted', { name: userName, email: userEmail, friend_discount: !!friendEmailsPayload });

  // Read selected payment method (fallback to bank_transfer)
  const pmRadio = document.querySelector('input[name="payment_method"]:checked');
  currentPayMethod = pmRadio ? pmRadio.value : 'bank_transfer';

  if (btn) {
    btn.disabled   = true;
    btn.innerHTML  = '<span class="spinner-border spinner-border-sm"></span> Processing...';
  }

  try {
    const urlParams = new URLSearchParams(window.location.search);
    const isRecovery = urlParams.get('recovery') === '1' ||
                       urlParams.get('is_recovery') === '1' ||
                       urlParams.get('source') === 'recovery' ||
                       urlParams.get('utm_source') === 'abandoned_email';

    if (isRecovery) {
      try {
        localStorage.removeItem('ac_referral_code');
        localStorage.removeItem('ac_ref');
        document.cookie = 'ac_ref=; Path=/; Expires=Thu, 01 Jan 1970 00:00:01 GMT;';
      } catch (e) {}
    }

    const referralCode = isRecovery ? null : localStorage.getItem('ac_referral_code');
    const clientExpiry = referralCode 
      ? (localStorage.getItem('ac_aff_expiry') || localStorage.getItem('ac_expiry'))
      : localStorage.getItem('ac_expiry');
    const res = await fetch(`${API_BASE}/payments/initialize`, {
      method:  'POST',
      headers: { 'Content-Type': 'application/json' },
      body:    JSON.stringify({
        name:           userName,
        email:          userEmail,
        client_expiry:  clientExpiry ? Number(clientExpiry) : null,
        payment_method: currentPayMethod,
        referral_code:  referralCode || null,
        friend_emails:  friendEmailsPayload,
        coupon_code:    couponCode || null,
        is_recovery:    isRecovery,
        product_slug:   window.PRODUCT_SLUG || null,
        product_title:  window.PRODUCT_TITLE || null,
      }),
    });

    const data = await res.json();
    if (!res.ok) throw new Error(formatApiError(data.detail, 'Initialization failed'));

    currentChargeId  = data.charge_id || null;
    currentReference = data.reference;
    currentVaId      = data.va_id || null;

    showStep(2);

    if (data.action === 'redirect') {
      // 3DS / bank authorization page — redirect
      const spinner = document.getElementById('payment-spinner');
      if (spinner) {
        spinner.style.display = 'block';
        const txt = spinner.querySelector('p');
        if (txt) txt.textContent = 'Redirecting to secure payment gateway...';
      }
      window.location.href = data.redirect_url;
      return;
    }

    document.getElementById('payment-spinner').style.display = 'none';

    if (data.action === 'virtual_account') {
      // Bank Transfer — show virtual account with fee-inclusive amount
      const bankDetails = {
        account_number: data.account_number,
        bank_name:      data.bank_name,
        amount:         data.amount_with_fee || data.amount,
        base_amount:    data.amount,
        expiry:         data.expiry,
        note:           data.note,
      };
      showBankDetails(bankDetails);
      savePendingPayment(bankDetails);
      return;
    }

    // Legacy bank_transfer from charge flow
    showBankDetails(data);
    savePendingPayment(data);

  } catch (err) {
    if (btn) {
      btn.disabled  = false;
      const basePrice = getActiveBasePrice();
      const discountPrice = Math.max(500, basePrice - 1000);
      const isDiscountActive = friendEmailsPayload && friendEmailsPayload.length === 3;
      btn.innerHTML = isDiscountActive 
        ? `Proceed to Payment — <span class="price-current">₦${discountPrice.toLocaleString()}</span> <span class="viral-applied-pill">₦1,000 OFF</span> <i class="bi bi-arrow-right"></i>`
        : `Proceed to Payment — <span class="price-current">₦${basePrice.toLocaleString()}</span> <i class="bi bi-arrow-right"></i>`;
    }

    const errMsg = err.message || 'Initialization failed. Please try again.';
    const msgEl = document.getElementById('viral-validation-msg');
    if (couponCode && /code|SCALEVIP/i.test(errMsg)) {
      showCouponError(errMsg);
    } else if (msgEl && (errMsg.toLowerCase().includes('friend') || errMsg.toLowerCase().includes('email'))) {
      msgEl.className = 'viral-validation-msg error';
      msgEl.innerHTML = `<i class="bi bi-exclamation-triangle-fill"></i> ${errMsg}`;
      msgEl.style.display = 'block';
    } else {
      alert(errMsg);
    }
  }
});

// ── Show virtual account details ──────────────────────────────────────────────
function showBankDetails(data) {
  let bd = document.getElementById('bank-details');

  // Create bank-details panel if it doesn't exist yet
  if (!bd) {
    bd = document.createElement('div');
    bd.id        = 'bank-details';
    bd.className = 'bank-details-panel';
    const step2 = document.getElementById('step2');
    step2.appendChild(bd);
  }

  const transferAmount = Number(data.amount);
  const fmt = '₦' + transferAmount.toLocaleString();

  // Calculate fee display if base amount is different
  let feeNote = '';
  if (data.base_amount && data.base_amount !== transferAmount) {
    const fee = transferAmount - data.base_amount;
    feeNote = `<p class="bank-details-fee">Includes ₦${fee.toLocaleString()} processing fee</p>`;
  }

  // Expiry display
  let expiryNote = '';
  if (data.expiry) {
    const expiryDate = new Date(data.expiry);
    const now = new Date();
    const minsLeft = Math.max(0, Math.round((expiryDate - now) / 60000));
    expiryNote = `<p class="bank-details-expiry">⏱ Account expires in ${minsLeft} minute${minsLeft !== 1 ? 's' : ''}</p>`;
  }

  bd.innerHTML = `
    <div class="bank-details-card">
      <p class="bank-details-title">Transfer exactly <strong>${fmt}</strong> to:</p>
      ${feeNote}
      <div class="bank-detail-row">
        <span class="bank-detail-label">Bank</span>
        <strong class="bank-detail-value">${data.bank_name || '—'}</strong>
      </div>
      <div class="bank-detail-row">
        <span class="bank-detail-label">Account Number</span>
        <div style="display: flex; align-items: center; gap: 8px; position: relative;">
          <strong class="bank-detail-value acct-number">${data.account_number || '—'}</strong>
          <button class="copy-btn" onclick="event.stopPropagation(); copyAccountNumber('${data.account_number}', this)" title="Copy Account Number" style="background: none; border: none; padding: 4px; cursor: pointer; display: flex; align-items: center; color: var(--gold-l); font-size: 1.1rem; transition: color 0.2s; outline: none;">
            <i class="bi bi-copy"></i>
          </button>
        </div>
      </div>
      <div class="bank-detail-row">
        <span class="bank-detail-label">Amount</span>
        <strong class="bank-detail-value gold">${fmt}</strong>
      </div>
      ${expiryNote}
      <p class="bank-details-note">${data.note || 'Account is valid for 60 minutes. Transfer the exact amount.'}</p>
      <div id="poll-checking" style="display:none" class="poll-checking">
        <div class="poll-checking__status-row">
          <div class="mini-spinner"></div>
          <span id="poll-status-text">Checking for your payment...</span>
        </div>
        <p class="poll-checking__warning">Please don't close this tab or refresh — we're confirming your payment and preparing your library.</p>
        <p class="poll-checking__tip">Once confirmed, check your inbox — and your spam/junk folder too, just in case — for an email from The Scale Conference (thescaleconference.com).</p>
      </div>
      <button class="btn btn-primary btn-check-payment" id="btn-check-payment" onclick="startPolling()">
        I have made the transfer ✓
      </button>
    </div>`;
  bd.style.display = 'block';
}

// ── Polling — tiered intervals for up to ~60 minutes (matches VA expiry) ─────
// This is a convenience for instant feedback only. The webhook is the real
// source of truth for granting access/sending the welcome email — see
// process_webhook_payment() on the backend — so even if a customer closes the
// tab mid-poll, their access isn't lost; the webhook completes it server-side.
const POLL_MAX_ELAPSED_MS = 60 * 60 * 1000; // 60 minutes, matches VA expiry

function pollDelayFor(elapsedMs) {
  if (elapsedMs < 3 * 60 * 1000)  return 5000;  // first 3 min:  every 5s
  if (elapsedMs < 20 * 60 * 1000) return 30000; // next 17 min:  every 30s
  return 60000;                                 // remainder:    every 60s
}

// ── Rotating status messages — purely cosmetic, reduces perceived wait ──────
const POLL_STATUS_MESSAGES = [
  "Confirming your transfer...",
  "Unlocking your library...",
  "Waking up your study system...",
  "Gathering your 7 books...",
  "Brewing academic excellence...",
  "Assembling your comeback kit...",
  "Sharpening pencils...",
  "Dusting off the textbooks...",
  "Prepping your first-class materials...",
  "Loading brain fuel...",
  "Stacking the study stairs...",
  "Syncing with the grind...",
  "Packing your mentorship pass...",
  "Queueing up your 26-week journey...",
  "Charging your motivation...",
  "Fetching 'Get Good at Hard Things'...",
  "Building your study fortress...",
  "Warming up the welcome committee...",
  "Tuning your focus frequency...",
  "Locking in your discipline...",
  "Preparing your academic glow-up...",
  "Almost there — greatness takes a second...",
];
let statusRotationTimer = null;

function startStatusRotation() {
  const el = document.getElementById('poll-status-text');
  if (!el) return;
  let i = 0;
  el.textContent = POLL_STATUS_MESSAGES[0];
  stopStatusRotation();
  statusRotationTimer = setInterval(() => {
    i = (i + 1) % POLL_STATUS_MESSAGES.length;
    el.textContent = POLL_STATUS_MESSAGES[i];
  }, 2500);
}

function stopStatusRotation() {
  if (statusRotationTimer) { clearInterval(statusRotationTimer); statusRotationTimer = null; }
}

function startPolling() {
  document.getElementById('btn-check-payment').style.display = 'none';
  document.getElementById('poll-checking').style.display     = 'flex';
  startStatusRotation();
  pollStartedAt = Date.now();
  pollPayment();
}

async function pollPayment() {
  const elapsed = Date.now() - pollStartedAt;
  if (elapsed > POLL_MAX_ELAPSED_MS) {
    stopStatusRotation();
    document.getElementById('poll-checking').style.display     = 'none';
    document.getElementById('btn-check-payment').style.display = 'block';
    document.getElementById('btn-check-payment').textContent   = 'Check again ↺';
    return;
  }

  try {
    const res = await fetch(`${API_BASE}/payments/verify`, {
      method:  'POST',
      headers: { 'Content-Type': 'application/json' },
      body:    JSON.stringify({
        charge_id:      currentChargeId,
        va_id:          currentVaId,
        reference:      currentReference,
        email:          userEmail,
        name:           userName,
        payment_method: currentPayMethod,
      }),
    });
    const data = await res.json();

    if (data.success) {
      stopStatusRotation();
      clearPendingPayment();
      document.getElementById('payment-spinner').style.display = 'none';
      hideBankDetails();
      document.getElementById('payment-success').style.display = 'block';
      fireVerifiedPurchase(currentReference, data.amount);
      // A confirmed payment must never be reinterpreted as "not confirmed
      // yet" just because storage is blocked (known in Facebook/Instagram
      // in-app browsers) — isolate these writes so a failure here can't
      // fall into the outer catch below and re-schedule another poll.
      try {
        sessionStorage.setItem('ac_token', data.token);
        localStorage.setItem('ac_purchased', 'true');
      } catch (storageErr) {
        console.warn('Storage unavailable after successful payment, continuing via URL token', storageErr);
      }
      // Straight to the library — no intermediate page. Built directly
      // from the durable library_access_token, not any link the API
      // hands back pre-built.
      const targetUrl = data.library_token
        ? `/library?token=${encodeURIComponent(data.library_token)}&welcome=1`
        : '/library';
      setTimeout(() => { window.location.href = targetUrl; }, 1500);
      return;
    }

    // Not confirmed yet — retry with backoff
    pollingTimer = setTimeout(pollPayment, pollDelayFor(elapsed));
  } catch (err) {
    pollingTimer = setTimeout(pollPayment, pollDelayFor(elapsed));
  }
}

// ── Resume a pending payment on page load ────────────────────────────────────
// Covers the customer who transferred the money, then closed the tab or
// navigated away before tapping "I have made the transfer". Restores their
// reference/email and offers to re-check status without re-filling the form.
function showResumePaymentBanner(pending) {
  if (document.getElementById('resume-payment-banner')) return;

  const banner = document.createElement('div');
  banner.id = 'resume-payment-banner';
  banner.style.cssText = [
    'position:fixed', 'top:0', 'left:0', 'right:0', 'z-index:2000',
    'background:var(--ink)', 'color:#fff', 'padding:12px 16px',
    'display:flex', 'align-items:center', 'justify-content:center',
    'gap:12px', 'flex-wrap:wrap', 'text-align:center',
    'box-shadow:0 4px 12px rgba(0,0,0,0.3)', 'font-size:0.9rem',
  ].join(';');
  banner.innerHTML = `
    <span>You have a payment in progress for <strong>${pending.name || 'your order'}</strong>.</span>
    <button class="btn btn-primary" id="resume-payment-btn" style="padding:6px 14px;">Check my payment status</button>
    <button id="dismiss-resume-btn" style="background:none;border:none;color:var(--gold-l);cursor:pointer;text-decoration:underline;">Dismiss</button>
  `;
  document.body.prepend(banner);

  document.getElementById('resume-payment-btn').addEventListener('click', () => {
    userEmail        = pending.email;
    userName         = pending.name;
    currentChargeId  = pending.charge_id;
    currentReference = pending.reference;
    currentVaId      = pending.va_id;
    currentPayMethod = pending.payment_method;

    banner.remove();
    resetCheckout();
    openCheckout();
    showStep(2);
    document.getElementById('payment-spinner').style.display = 'none';
    if (pending.bank_details) showBankDetails(pending.bank_details);
    startPolling();
  });

  document.getElementById('dismiss-resume-btn').addEventListener('click', () => {
    banner.remove();
  });
}

(function resumePendingPaymentOnLoad() {
  const params = new URLSearchParams(window.location.search);
  const urlRef = params.get('reference') || params.get('trxref');
  const urlError = params.get('error');
  const pending = loadPendingPayment() || (urlRef ? { reference: urlRef } : null);

  const refToCheck = urlRef || (pending && pending.reference);
  if (!refToCheck) return;

  // If redirected with reference or error, verify immediately
  fetch(`${API_BASE}/payments/verify`, {
    method:  'POST',
    headers: { 'Content-Type': 'application/json' },
    body:    JSON.stringify({
      charge_id:      pending ? pending.charge_id : null,
      va_id:          pending ? pending.va_id : null,
      reference:      refToCheck,
      email:          pending ? pending.email : undefined,
      name:           pending ? pending.name : undefined,
      payment_method: pending ? pending.payment_method : 'bank_transfer',
    }),
  })
    .then(res => res.json())
    .then(data => {
      if (data.success) {
        clearPendingPayment();
        fireVerifiedPurchase(refToCheck, data.amount);
        try {
          if (data.token) sessionStorage.setItem('ac_token', data.token);
          localStorage.setItem('ac_purchased', 'true');
        } catch (storageErr) {
          console.warn('Storage unavailable after successful payment', storageErr);
        }
        const targetUrl = data.library_token
          ? `/library?token=${encodeURIComponent(data.library_token)}&welcome=1`
          : '/library';
        window.location.href = targetUrl;
        return;
      }
      if (urlError || urlRef) {
        showPaymentRecoveryBanner(refToCheck, data.message || 'Payment not yet confirmed');
      } else if (pending) {
        showResumePaymentBanner(pending);
      }
    })
    .catch(() => {
      if (pending) showResumePaymentBanner(pending);
    });
})();

function showPaymentRecoveryBanner(ref, message) {
  if (document.getElementById('payment-recovery-banner')) return;
  const banner = document.createElement('div');
  banner.id = 'payment-recovery-banner';
  banner.style.cssText = [
    'position:fixed', 'top:0', 'left:0', 'right:0', 'z-index:2100',
    'background:#1e293b', 'color:#fff', 'padding:14px 20px',
    'display:flex', 'align-items:center', 'justify-content:center',
    'gap:14px', 'flex-wrap:wrap', 'text-align:center',
    'border-bottom:2px solid var(--accent-gold, #f59e0b)',
    'box-shadow:0 6px 20px rgba(0,0,0,0.4)', 'font-size:0.95rem',
  ].join(';');
  banner.innerHTML = `
    <span>Already debited for reference <strong>${ref}</strong>?</span>
    <button class="btn btn-primary" id="retry-verify-btn" style="padding:7px 18px;font-weight:600;background:var(--accent-gold, #f59e0b);color:#0f172a;border:none;border-radius:6px;cursor:pointer;">
      Unlock My Library Instant Access ✓
    </button>
    <button id="dismiss-recovery-btn" style="background:none;border:none;color:#94a3b8;cursor:pointer;font-size:1.1rem;margin-left:8px;">✕</button>
  `;
  document.body.prepend(banner);

  document.getElementById('retry-verify-btn').addEventListener('click', async () => {
    const btn = document.getElementById('retry-verify-btn');
    btn.disabled = true;
    btn.textContent = 'Verifying with Paystack...';
    try {
      const res = await fetch(`${API_BASE}/payments/verify`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ reference: ref }),
      });
      const data = await res.json();
      if (data.success && data.library_token) {
        window.location.href = `/library?token=${encodeURIComponent(data.library_token)}&welcome=1`;
      } else {
        btn.disabled = false;
        btn.textContent = 'Retry Verification';
        alert(data.message || 'We could not confirm payment yet. If debited, please contact support or retry in 1 minute.');
      }
    } catch (e) {
      btn.disabled = false;
      btn.textContent = 'Retry Verification';
      alert('Network error verifying payment. Please retry in a moment.');
    }
  });

  document.getElementById('dismiss-recovery-btn').addEventListener('click', () => {
    banner.remove();
  });
}

// ── Copy Account Number Helper ──────────────────────────────────────────────
function copyAccountNumber(text, buttonEl) {
  const cleanText = text.replace(/\D/g, '');
  const icon = buttonEl.querySelector('i');
  
  function showSuccess() {
    if (icon) {
      icon.className = 'bi bi-check-lg';
      icon.style.color = '#22c55e';
    }
    let tooltip = buttonEl.querySelector('.copy-tooltip');
    if (!tooltip) {
      tooltip = document.createElement('span');
      tooltip.className = 'copy-tooltip';
      tooltip.textContent = 'Copied!';
      tooltip.style.position = 'absolute';
      tooltip.style.right = '32px';
      tooltip.style.background = 'var(--ink)';
      tooltip.style.color = '#fff';
      tooltip.style.padding = '4px 8px';
      tooltip.style.borderRadius = '4px';
      tooltip.style.fontSize = '0.75rem';
      tooltip.style.border = '1px solid rgba(255,255,255,0.1)';
      tooltip.style.boxShadow = '0 4px 12px rgba(0,0,0,0.3)';
      tooltip.style.pointerEvents = 'none';
      tooltip.style.opacity = '0';
      tooltip.style.transition = 'opacity 0.2s';
      tooltip.style.whiteSpace = 'nowrap';
      tooltip.style.zIndex = '100';
      buttonEl.appendChild(tooltip);
    }
    setTimeout(() => { tooltip.style.opacity = '1'; }, 10);
    
    setTimeout(() => {
      if (icon) {
        icon.className = 'bi bi-copy';
        icon.style.color = '';
      }
      if (tooltip) {
        tooltip.style.opacity = '0';
        setTimeout(() => tooltip.remove(), 200);
      }
    }, 2000);
  }

  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(cleanText)
      .then(showSuccess)
      .catch(err => {
        console.error('Failed to copy using navigator.clipboard: ', err);
        fallbackCopy(cleanText);
      });
  } else {
    fallbackCopy(cleanText);
  }

  function fallbackCopy(val) {
    try {
      const textarea = document.createElement('textarea');
      textarea.value = val;
      textarea.style.position = 'fixed';
      textarea.style.opacity = '0';
      document.body.appendChild(textarea);
      textarea.select();
      const successful = document.execCommand('copy');
      document.body.removeChild(textarea);
      if (successful) {
        showSuccess();
      } else {
        alert('Could not copy. Please select and copy manually.');
      }
    } catch (err) {
      console.error('Fallback copy failed: ', err);
      alert('Could not copy. Please select and copy manually.');
    }
  }
}

