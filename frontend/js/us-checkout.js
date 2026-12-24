// Dedicated US Checkout & Urgency Script — Brand Theme Compatible
(function() {
  const API_BASE = '/api';
  const PURCHASED_KEY = 'us_ac_purchased';

  // ── Countdown to the real end of the $15 price (same moment for everyone) ─────
  const PROMO_END_MS = new Date('2027-01-01T00:00:00+01:00').getTime();
  const currentPrice = () => (Date.now() < PROMO_END_MS ? '$15' : '$40');

  function initCountdown() {
    let timer = null;
    const update = () => {
      const left = PROMO_END_MS - Date.now();
      if (left <= 0) {
        clearInterval(timer);
        document.querySelectorAll('.us-price-current, .price-current').forEach(el => { el.textContent = '$40'; });
        document.querySelectorAll('.urgency-bar, .price-urgency-badge, .price-warning-notice, .showcase__pill-badge, .showcase__price-pill .old, .mid-cta__old, .mid-cta__arrow, .sticky-old, .value-table__row--total')
          .forEach(el => { el.style.display = 'none'; });
        return;
      }
      const timerEl = document.getElementById('us-countdown');
      if (!timerEl) return;
      const pad = n => String(n).padStart(2, '0');
      const sec = Math.floor(left / 1000);
      const days = Math.floor(sec / 86400);
      const clock = `${pad(Math.floor(sec % 86400 / 3600))}:${pad(Math.floor(sec % 3600 / 60))}:${pad(sec % 60)}`;
      timerEl.textContent = days ? `${days} day${days === 1 ? '' : 's'} ${clock}` : clock;
    };
    timer = setInterval(update, 1000);
    update();
  }

  // ── Modal State Control ──────────────────────────────────────────────────────
  window.openCheckout = window.openUSCheckout = function() {
    if (localStorage.getItem('ac_purchased') === 'true' || localStorage.getItem(PURCHASED_KEY) === 'true') {
      window.location.href = '/library';
      return;
    }
    const modal = document.getElementById('us-checkout-modal') || document.getElementById('checkout-modal');
    if (modal) {
      modal.classList.add('open');
      document.body.style.overflow = 'hidden';
    }
  };

  window.closeCheckout = window.closeUSCheckout = function() {
    const modal = document.getElementById('us-checkout-modal') || document.getElementById('checkout-modal');
    if (modal) {
      modal.classList.remove('open');
      document.body.style.overflow = '';
    }
  };

  // ── Returning Customer CTA Swap ──────────────────────────────────────────────
  function checkReturningCustomer() {
    if (localStorage.getItem('ac_purchased') === 'true' || localStorage.getItem(PURCHASED_KEY) === 'true') {
      document.querySelectorAll('.btn--mega, .nav__cta, .urgency-bar__cta, .sticky-cta-bar__btn').forEach(btn => {
        btn.innerHTML = 'Access Your Library <i class="bi bi-arrow-right"></i>';
        btn.onclick = function(e) {
          e.preventDefault();
          window.location.href = '/library';
        };
      });
    }
  }

  // ── Lead Form & Payment Initialization ────────────────────────────────────────
  document.addEventListener('DOMContentLoaded', () => {
    initCountdown();
    checkReturningCustomer();

    const form = document.getElementById('us-checkout-form') || document.getElementById('lead-form');
    if (!form) return;

    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const nameInput = document.getElementById('us-name') || document.getElementById('name');
      const emailInput = document.getElementById('us-email') || document.getElementById('email');
      const btn = document.getElementById('us-submit-btn') || document.getElementById('submit-lead');
      const errorEl = document.getElementById('us-checkout-error') || document.getElementById('payment-error');

      const name = nameInput ? nameInput.value.trim() : '';
      const email = emailInput ? emailInput.value.trim().toLowerCase() : '';
      if (!name || !email) return;

      if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<span class="spinner-border spinner-border-sm"></span> Initializing Secure Checkout...';
      }
      if (errorEl) errorEl.style.display = 'none';

      try {
        const ref = new URLSearchParams(window.location.search).get('ref') || localStorage.getItem('ac_referral_code');

        const res = await fetch(`${API_BASE}/payments/initialize`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            name: name,
            email: email,
            country: 'US',
            currency: 'USD',
            payment_method: 'card',
            referral_code: ref || null,
          }),
        });

        const data = await res.json();
        if (!res.ok) {
          throw new Error(data.detail || 'Failed to initialize payment');
        }

        if (data.redirect_url) {
          window.location.href = data.redirect_url;
        } else {
          throw new Error('No redirect URL returned from gateway');
        }
      } catch (err) {
        if (errorEl) {
          errorEl.textContent = err.message || 'Payment processing error. Please try again.';
          errorEl.style.display = 'block';
        }
        if (btn) {
          btn.disabled = false;
          btn.innerHTML = `Complete Instant Access — <span class="price-current">${currentPrice()}</span> <i class="bi bi-arrow-right"></i>`;
        }
      }
    });
  });
})();
