// Live Real-Time Buyer Counter (Displays ONLY when live sales reach 500+)
(function() {
  const el = document.getElementById('scarcity-num');
  const container = document.getElementById('scarcity-container') || (el ? el.closest('.scarcity') : null);
  if (!el) return;

  async function updateLiveSalesCount() {
    try {
      const res = await fetch('/api/public/sales-count');
      const data = await res.json();
      if (data && typeof data.sales_count === 'number') {
        const count = data.sales_count;
        el.textContent = count;
        // Only show live buyer counter once total verified sales reach 500+
        if (container) {
          container.style.display = (count >= 500) ? 'flex' : 'none';
        }
      }
    } catch (e) {
      /* ignore transient network errors */
    }
  }

  updateLiveSalesCount();
  // Refresh live count every 30 seconds
  setInterval(updateLiveSalesCount, 30000);
})();
