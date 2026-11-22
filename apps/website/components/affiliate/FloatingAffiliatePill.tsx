'use client';

import React, { useState, useEffect } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { Sparkles, ArrowRight, X } from 'lucide-react';

export default function FloatingAffiliatePill() {
  const pathname = usePathname();
  const [isVisible, setIsVisible] = useState(false);

  useEffect(() => {
    // Check if user dismissed it in this session
    const dismissed = sessionStorage.getItem('affiliate_pill_dismissed');
    if (!dismissed) {
      // Delay entrance slightly for smoother UX
      const timer = setTimeout(() => setIsVisible(true), 1200);
      return () => clearTimeout(timer);
    }
  }, []);

  const handleDismiss = (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsVisible(false);
    sessionStorage.setItem('affiliate_pill_dismissed', 'true');
  };

  // Hide on affiliate pages to prevent redundancy
  if (!isVisible || pathname?.startsWith('/affiliate')) {
    return null;
  }

  return (
    <aside
      aria-label="Campus Ambassador Notification"
      className="fixed bottom-5 left-4 sm:left-6 z-40 animate-in fade-in slide-in-from-bottom-4 duration-300"
    >
      <div className="flex items-center gap-2 bg-[#0b0f19]/95 backdrop-blur-md border border-[#d4af37]/40 hover:border-[#d4af37] text-white rounded-full py-2 px-3.5 sm:px-4 shadow-2xl transition group">
        <Link
          href="/affiliate"
          className="flex items-center gap-2 text-xs font-semibold focus:outline-none"
        >
          <span className="flex items-center justify-center w-5 h-5 rounded-full bg-[#d4af37]/15 text-[#d4af37]">
            <Sparkles className="w-3 h-3" />
          </span>
          <span className="hidden sm:inline text-slate-200">Earn 60% Commission</span>
          <span className="sm:hidden text-slate-200">Earn 60%</span>
          <span className="text-slate-600">·</span>
          <span className="text-[#d4af37] font-bold">₦3,000/sale</span>
          <ArrowRight className="w-3.5 h-3.5 text-[#d4af37] group-hover:translate-x-0.5 transition-transform" />
        </Link>
        <button
          onClick={handleDismiss}
          className="text-slate-500 hover:text-slate-300 p-0.5 rounded-full hover:bg-white/10 transition ml-1"
          aria-label="Dismiss affiliate banner"
        >
          <X className="w-3.5 h-3.5" />
        </button>
      </div>
    </aside>
  );
}
