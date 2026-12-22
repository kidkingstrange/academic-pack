/* The Scale Group edition: every book drawn as one matching cloth-bound set.
   One typeface, one foil, one cloth colour per subject, and a mark that
   illustrates each book's idea. Used by the homepage shelf, catalogue and dialogs. */
(function () {
  'use strict';

  var range = function (n) { return Array.from({ length: n }, function (_, i) { return i; }); };
  var draw = function (n, fn) { return range(n).map(fn).join(''); };
  var circle = function (x, y, r, fill) { return '<circle cx="' + x + '" cy="' + y + '" r="' + r + '"' + (fill ? ' class="f"' : '') + '/>'; };
  var line = function (a, b, c, d) { return '<line x1="' + a + '" y1="' + b + '" x2="' + c + '" y2="' + d + '"/>'; };
  var rect = function (x, y, w, h, fill) { return '<rect x="' + x + '" y="' + y + '" width="' + w + '" height="' + h + '"' + (fill ? ' class="f"' : '') + '/>'; };
  var path = function (d, fill) { return '<path d="' + d + '"' + (fill ? ' class="f"' : '') + '/>'; };

  // Drawn on a 100 x 100 field
  var MARKS = {
    doorway: function () { return draw(8, function (i) { var w = 46 - i * 5.4; return path('M' + (50 - w) + ' 100V' + w + 'A' + w + ' ' + w + ' 0 0 1 ' + (50 + w) + ' ' + w + 'V100'); }) + rect(46, 62, 8, 38, 1); },
    dialogue: function () { return draw(8, function (i) { return circle(33, 50, 4 + i * 4) + circle(67, 50, 4 + i * 4); }); },
    unravel: function () { var d = 'M30 50'; for (var a = 0; a < 44; a++) { var t = a * 0.62, r = 1 + a * 0.62; d += 'L' + (30 + Math.cos(t) * r).toFixed(1) + ' ' + (50 + Math.sin(t) * r).toFixed(1); } return path(d + 'L98 50') + circle(96, 50, 3, 1); },
    halves: function () { return draw(9, function (i) { var r = 4 + i * 4.4; return path('M47 ' + (44 - r) + 'A' + r + ' ' + r + ' 0 0 0 47 ' + (44 + r)) + path('M53 ' + (56 - r) + 'A' + r + ' ' + r + ' 0 0 1 53 ' + (56 + r)); }); },
    funnel: function () { return draw(13, function (i) { return path('M' + (2 + i * 8) + ' 4C' + (2 + i * 8) + ' 52 ' + (44 + i) + ' 48 ' + (44 + i) + ' 98'); }); },
    globe: function () { return circle(50, 50, 46) + draw(4, function (i) { return '<ellipse cx="50" cy="50" rx="' + (9 + i * 10) + '" ry="46"/>'; }) + line(4, 50, 96, 50) + line(10, 28, 90, 28) + line(10, 72, 90, 72) + line(50, 4, 50, 96); },
    sunburst: function () { return draw(36, function (i) { var a = i * Math.PI / 18, r = i % 2 ? 34 : 47; return line((50 + Math.cos(a) * 12).toFixed(1), (50 + Math.sin(a) * 12).toFixed(1), (50 + Math.cos(a) * r).toFixed(1), (50 + Math.sin(a) * r).toFixed(1)); }) + circle(50, 50, 6, 1); },
    towers: function () { return [40, 64, 92, 74, 52].map(function (h, i) { return draw(4, function (k) { return line(6 + i * 19 + k * 4, 100, 6 + i * 19 + k * 4, 100 - h); }); }).join(''); },
    orbits: function () { return draw(6, function (i) { return '<ellipse cx="50" cy="50" rx="47" ry="17" transform="rotate(' + i * 30 + ' 50 50)"/>'; }); },
    discs: function () { return draw(12, function (i) { return '<ellipse cx="50" cy="' + (90 - i * 7) + '" rx="40" ry="8"/>'; }); },
    flow: function () { return draw(12, function (i) { var y = 6 + i * 8; return path('M0 ' + y + 'C22 ' + (y - 14) + ' 30 ' + (y + 14) + ' 50 ' + y + 'S78 ' + (y - 14) + ' 100 ' + y); }); },
    sieve: function () { return draw(8, function (r) { return draw(8, function (c) { return circle(8 + c * 12, 8 + r * 12, Math.max(.7, 4.6 - r * .58), 1); }); }); },
    vault: function () { return draw(9, function (i) { var r = 47 - i * 5; return path('M50 ' + (50 - r) + 'L' + (50 + r) + ' 50L50 ' + (50 + r) + 'L' + (50 - r) + ' 50Z'); }); },
    growth: function () { return draw(10, function (i) { var s = 9 + i * 9; return rect(4, 96 - s, s, s, i === 0); }); },
    stairs: function () { return draw(7, function (i) { var o = i * 6; var d = 'M' + o + ' 100'; for (var k = 0; k < 6 - (i > 3 ? 1 : 0); k++) { d += 'V' + (84 - k * 16 + o * .9).toFixed(1) + 'H' + Math.min(100, o + (k + 1) * 16); } return path(d); }); },
    eye: function () { return draw(7, function (i) { var h = 6 + i * 7; return path('M2 50Q50 ' + (50 - h * 1.8) + ' 98 50Q50 ' + (50 + h * 1.8) + ' 2 50Z'); }) + circle(50, 50, 5, 1); },
    expand: function () { return draw(9, function (i) { var s = 6 + i * 11; return rect(50 - s / 2, 50 - s / 2, s, s, i === 0); }); },
    mastery: function () { return draw(9, function (i) { return circle(50, 50, 6 + i * 5); }) + circle(50, 50, 3, 1); },
    unspoken: function () { return draw(12, function (i) { var y = 6 + i * 8, a = [62, 20, 44, 78, 30, 54, 12, 70, 38, 58, 24, 48][i]; return line(0, y, a, y) + line(a + 14, y, 100, y); }); },
    summit: function () { return draw(9, function (i) { var k = i * 5.2; return path('M' + (2 + k) + ' 94L50 ' + (6 + i * 9.6) + 'L' + (98 - k) + ' 94Z'); }); },
    alliance: function () { return draw(8, function (i) { var o = i * 5.6; return path('M' + o + ' 6L' + (46 - 0) + ' 50L' + o + ' 94') + path('M' + (100 - o) + ' 6L54 50L' + (100 - o) + ' 94'); }); },
    bloom: function () { return draw(12, function (i) { return '<ellipse cx="50" cy="27" rx="9" ry="23" transform="rotate(' + i * 30 + ' 50 50)"/>'; }); },
    fork: function () { return draw(11, function (i) { return path('M' + (45 + i) + ' 100V62C' + (45 + i) + ' 34 ' + i * 10 + ' 40 ' + i * 10 + ' 2'); }); },
    fence: function () { return draw(17, function (i) { var x = 2 + i * 6, inside = x > 30 && x < 70; return inside ? line(x, 2, x, 28) + line(x, 72, x, 98) : line(x, 2, x, 98); }) + circle(50, 50, 7, 1); },
    horizon: function () { return path('M22 50A28 28 0 0 1 78 50Z', 1) + draw(8, function (i) { var y = 56 + i * i * .62 + i * 1.6, w = 48 - i * 2.4; return line(50 - w, y, 50 + w, y); }); },
    forward: function () { return draw(10, function (i) { return path('M' + (2 + i * 6) + ' 6L' + (42 + i * 6) + ' 50L' + (2 + i * 6) + ' 94'); }); },
    balance: function () { return line(2, 62, 98, 62) + path('M50 62L62 92H38Z', 1) + draw(5, function (i) { return circle(22, 40, 4 + i * 4.4); }) + draw(5, function (i) { return rect(78 - (4 + i * 4.4), 40 - (4 + i * 4.4), 8 + i * 8.8, 8 + i * 8.8); }); },
    score: function () { return draw(12, function (i) { var h = 8 + i * i * .68; return rect(2 + i * 8.2, 98 - h, 5, h, i === 11); }); },
    result: function () { return draw(5, function (i) { return circle(50, 50, 10 + i * 9); }) + line(50, 0, 50, 100) + line(0, 50, 100, 50) + circle(50, 50, 4, 1); },
    ascent: function () { return draw(11, function (i) { var y = 96 - i * 1.2; return path('M0 ' + y + 'L' + (20 + i) + ' ' + (62 + i * 3.1) + 'L34 ' + (74 + i * 2) + 'L62 ' + (8 + i * 8) + 'L100 ' + y); }); },
    thirty: function () { return draw(6, function (r) { return draw(5, function (c) { return circle(14 + c * 18, 6 + r * 17.6, 6, r * 5 + c < 19); }); }); },
    focus: function () { return circle(50, 50, 47) + circle(50, 50, 44) + circle(50, 50, 7, 1); },
    compass: function () { return circle(50, 50, 47) + draw(8, function (i) { var l = i % 2 ? 28 : 47; return '<path d="M50 ' + (50 - l) + 'L55 45L50 50Z" class="f" transform="rotate(' + i * 45 + ' 50 50)"/><path d="M50 ' + (50 - l) + 'L45 45L50 50Z" transform="rotate(' + i * 45 + ' 50 50)"/>'; }); }
  };

  // id: [title on the book, cloth, mark]
  var SET = {
    'how-to-close-high-paying-clients-in-the-dms': ['Close High-Paying Clients in the DMs', 'sales', 'dialogue'],
    'how-to-build-a-high-converting-whatsapp': ['The WhatsApp Sales Funnel', 'sales', 'funnel'],
    'how-to-sell-digital-products-globally': ['Sell Digital Products Globally', 'sales', 'globe'],
    'naira-ads': ['Naira Ads', 'sales', 'sunburst'],
    'how-to-land-high-paying-corporate-clients': ['Land Corporate Clients', 'sales', 'towers'],
    'how-to-build-a-business-that-functions-without': ['A Business That Functions Without You', 'business', 'orbits'],
    'how-to-fund-your-business-with-upfront': ['Fund Your Business Upfront', 'business', 'discs'],
    'how-to-maintain-positive-cash-flow-under': ['Positive Cash Flow Under Pressure', 'business', 'flow'],
    'how-to-qualify-and-filter-out-low': ['Filter Out Low-Paying Clients', 'business', 'sieve'],
    'how-to-stop-worrying-about-money': ['Stop Worrying About Money', 'business', 'vault'],
    'how-to-transition-from-a-side-hustle-to': ['From Side Hustle to Enterprise', 'business', 'growth'],
    'how-to-ask-for-the-promotion-and': ['Ask for the Promotion and Get It', 'career', 'stairs'],
    'how-to-get-seen-by-the-people-who-actually-decide': ['Get Seen by the People Who Decide', 'career', 'eye'],
    'how-to-expand-your-role-before-anyone': ['Expand Your Role Before Anyone Asks', 'career', 'expand'],
    'how-to-master-your-role-so-well': ['Master Your Role', 'career', 'mastery'],
    'how-to-navigate-the-unspoken-rules-and': ['The Unspoken Rules', 'career', 'unspoken'],
    'how-to-think-like-a-leader-before-you-have': ['Think Like a Leader', 'career', 'summit'],
    'how-to-turn-your-boss-into-your-biggest': ['When Your Boss Is Angry With You', 'career', 'alliance'],
    'how-to-do-your-ideas': ['How to Do Your Ideas', 'career', 'unravel'],
    'what-to-do-after-a-breakup': ['What to Do After a Breakup', 'mindset', 'halves'],
    'how-to-heal-your-body-from-stress': ['Heal Your Body from Stress', 'mindset', 'bloom'],
    'how-to-overcome-decision-paralysis': ['Overcome Decision Paralysis', 'mindset', 'fork'],
    'how-to-set-boundaries-with-family': ['Set Boundaries with Family', 'mindset', 'fence'],
    'how-to-stay-calm-in-chaos': ['Stay Calm in Chaos', 'mindset', 'horizon'],
    'how-to-stop-learning-and-start-executing': ['Stop Learning, Start Executing', 'mindset', 'forward'],
    'quitting-the-handjob': ['Quitting The Handjob', 'mindset', 'doorway'],
    'book4': ['Get Good at Hard Things', 'education', 'ascent'],
    'book2': ['How to Score High in Any Exam', 'education', 'score'],
    'book1': ['Balance Your Academics and Your Business', 'education', 'balance'],
    'book3': ['Result-Oriented Learning', 'education', 'result'],
    'book6': ['Focus Template', 'education', 'focus'],
    'book5': ['30-Day Study Tracker', 'education', 'thirty'],
    'book7': ['Exam Survival Guide', 'education', 'compass']
  };

  var mark = function (name) { return '<svg class="ed__mark" viewBox="-1 -1 102 102" aria-hidden="true">' + MARKS[name]() + '</svg>'; };

  window.Editions = {
    order: Object.keys(SET),
    has: function (id) { return !!SET[id]; },
    title: function (id) { return SET[id][0]; },
    cover: function (id) {
      var b = SET[id];
      return '<span class="ed ed--' + b[1] + '"><span class="ed__title">' + b[0] + '</span>' + mark(b[2]) + '<span class="ed__author">Itoya David</span></span>';
    },
    spine: function (id) {
      var b = SET[id];
      return '<span class="spine ed--' + b[1] + '"><span class="spine__title">' + b[0] + '</span><i class="spine__foot"></i></span>';
    },
    // Library products arrive from the server by title; an unknown title still gets a plain edition
    coverFor: function (title) {
      var slug = function (t) { return t.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, ''); };
      var s = slug(title);
      var id = Object.keys(SET).find(function (k) {
        var own = slug(SET[k][0]);
        return s.indexOf(k) === 0 || s.indexOf(own) === 0 || s.indexOf('how-to-' + own) === 0;
      }) || ({ 'what-to-do-when-your-boss-is-angry-with-you': 'how-to-turn-your-boss-into-your-biggest' })[s];
      if (id) return Editions.cover(id);
      var safe = document.createElement('i');
      safe.textContent = title;
      return '<span class="ed ed--education"><span class="ed__title">' + safe.innerHTML + '</span>' + mark('focus') + '<span class="ed__author">Itoya David</span></span>';
    },
    boxset: function () {
      var ids = Object.keys(SET).filter(function (id) { return SET[id][1] === 'education'; });
      return '<span class="boxset__front">' + Editions.cover(ids[0]) + '</span>' + ids.slice(1).map(Editions.spine).join('');
    }
  };

  // Fill the placeholders written into the page: <span data-edition="id"> and <div data-boxset>
  document.querySelectorAll('[data-edition]').forEach(function (el) { el.innerHTML = Editions.cover(el.dataset.edition); });
  document.querySelectorAll('[data-boxset]').forEach(function (el) { el.innerHTML = Editions.boxset(); });
})();
