/*
 * The guided tour: it dims the screen, lights up one real element of the
 * page at a time and explains it in a bubble next to it, moving from page
 * to page. The steps come from app/tours.py (`window.hogarTour.start(tour)`).
 *
 * Elements are found by their data-tour="..." attribute (set in Python with
 * ui_helpers.tour_target). A step whose element isn't on the page is shown
 * without a highlight if it has a `missing` text, or skipped.
 *
 * Steps with `tap: true` let the person tap the lit element (a tab, the
 * "Semana" toggle...) to go on; everything else on the page is covered, so
 * nothing is changed by accident during the tour.
 *
 * The tour survives page changes: where it is is kept in sessionStorage
 * (this tab only) and picked up when the next page has connected.
 */
(() => {
  const STORE = 'hogar-tour';
  const WAIT_MS = 2500;  // how long to wait for a step's element to appear
  const PAD = 6;         // room around the lit element
  const GAP = 12;        // between the element and the bubble

  let tour = null;       // {name, steps: [...], index}
  let dom = null;        // the overlay's elements
  let target = null;     // the lit element, or null
  let frame = 0;
  let token = 0;         // a newer show() makes older ones give up
  let menuClosedSince = 0;
  // What each step found, for the tests: kept across pages until the next tour starts
  const LOG = 'hogar-tour-log';
  const record = (entry) => {
    const all = JSON.parse(sessionStorage.getItem(LOG) || '[]');
    all.push(entry);
    sessionStorage.setItem(LOG, JSON.stringify(all));
  };

  const save = () => sessionStorage.setItem(STORE, JSON.stringify(tour));
  const forget = () => sessionStorage.removeItem(STORE);
  const step = () => tour && tour.steps[tour.index];

  // ---------- Finding the element ----------

  function find(s) {
    let el = document.querySelector(`[data-tour="${s.target}"]`);
    if (!el) return null;
    // Inputs and selects get the attribute on the inner <input>: light the whole field
    el = el.closest('.q-field') || el;
    if (s.part) el = el.querySelector(s.part);  // just a part of it (the "Semana" button)
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 ? el : null;
  }

  function waitFor(s, mine) {
    const until = Date.now() + WAIT_MS;
    return new Promise((resolve) => {
      const look = () => {
        if (mine !== token) return resolve(null);
        const el = find(s);
        if (el || Date.now() > until) return resolve(el);
        setTimeout(look, 100);
      };
      look();
    });
  }

  const avatar = () => document.querySelector('[data-tour="avatar"]');
  const menuOpen = () => !!document.querySelector('.q-menu');

  // ---------- The overlay ----------

  function build() {
    if (dom) return;
    const root = document.createElement('div');
    root.className = 'hogar-tour';
    root.innerHTML = `
      <div class="hogar-tour__hole"></div>
      <div class="hogar-tour__block" data-side="top"></div>
      <div class="hogar-tour__block" data-side="bottom"></div>
      <div class="hogar-tour__block" data-side="left"></div>
      <div class="hogar-tour__block" data-side="right"></div>
      <div class="hogar-tour__cover"></div>
      <div class="hogar-tour__tap"></div>
      <div class="hogar-tour__pop" role="dialog" aria-live="polite">
        <div class="hogar-tour__head">
          <span class="hogar-tour__count"></span>
          <button class="hogar-tour__close" type="button" aria-label="Salir del recorrido">
            <i class="q-icon notranslate material-icons" aria-hidden="true">close</i>
          </button>
        </div>
        <div class="hogar-tour__title"></div>
        <div class="hogar-tour__text"></div>
        <div class="hogar-tour__hint">
          <i class="q-icon notranslate material-icons" aria-hidden="true">touch_app</i><span></span>
        </div>
        <div class="hogar-tour__actions">
          <button class="hogar-tour__back" type="button"></button>
          <button class="hogar-tour__next" type="button"></button>
        </div>
      </div>`;
    document.body.appendChild(root);
    const $ = (sel) => root.querySelector(sel);
    dom = {
      root,
      hole: $('.hogar-tour__hole'),
      blocks: [...root.querySelectorAll('.hogar-tour__block')],
      cover: $('.hogar-tour__cover'),
      tap: $('.hogar-tour__tap'),
      pop: $('.hogar-tour__pop'),
      count: $('.hogar-tour__count'),
      title: $('.hogar-tour__title'),
      text: $('.hogar-tour__text'),
      hint: $('.hogar-tour__hint'),
      back: $('.hogar-tour__back'),
      next: $('.hogar-tour__next'),
    };
    $('.hogar-tour__close').addEventListener('click', stop);
    dom.back.addEventListener('click', () => {
      if (tour.index === 0) stop(); else show(tour.index - 1, -1);
    });
    dom.next.addEventListener('click', () => next());
    frame = requestAnimationFrame(place);
  }

  function next() {
    if (tour.index >= tour.steps.length - 1) stop(); else show(tour.index + 1, 1);
  }

  function setRect(el, left, top, width, height) {
    el.style.left = `${left}px`;
    el.style.top = `${top}px`;
    el.style.width = `${Math.max(0, width)}px`;
    el.style.height = `${Math.max(0, height)}px`;
  }

  // Every frame: follow the element (the page scrolls, redraws, rotates)
  function place() {
    if (!dom) return;
    frame = requestAnimationFrame(place);
    const s = step();
    if (!s) return;
    const vw = window.innerWidth;
    const vh = window.innerHeight;

    if (target && !target.isConnected) target = find(s);  // the page redrew it
    // The menu closes on any tap outside it: open it again while its step is shown
    if (s.menu && target && !menuOpen()) {
      menuClosedSince = menuClosedSince || Date.now();
      if (Date.now() - menuClosedSince > 400) {
        menuClosedSince = 0;
        avatar() && avatar().click();
      }
    } else {
      menuClosedSince = 0;
    }

    let r;
    if (target) {
      const b = target.getBoundingClientRect();
      r = {left: b.left - PAD, top: b.top - PAD, width: b.width + 2 * PAD, height: b.height + 2 * PAD};
    } else {
      r = {left: vw / 2, top: vh / 2, width: 0, height: 0};  // nothing lit: all dimmed
    }
    const right = r.left + r.width;
    const bottom = r.top + r.height;
    setRect(dom.hole, r.left, r.top, r.width, r.height);
    dom.hole.classList.toggle('hogar-tour__hole--none', !target);
    const [top, bot, left, rgt] = dom.blocks;
    setRect(top, 0, 0, vw, r.top);
    setRect(bot, 0, bottom, vw, vh - bottom);
    setRect(left, 0, r.top, r.left, r.height);
    setRect(rgt, right, r.top, vw - right, r.height);
    setRect(dom.cover, r.left, r.top, r.width, r.height);
    dom.cover.style.display = target && s.tap ? 'none' : 'block';
    dom.tap.style.display = target && s.tap ? 'block' : 'none';
    dom.tap.style.left = `${r.left + r.width / 2}px`;
    dom.tap.style.top = `${r.top + r.height / 2}px`;

    // The bubble: below the element if it fits, else above, else at the bottom
    const pop = dom.pop;
    const pw = Math.min(360, vw - 24);
    pop.style.width = `${pw}px`;
    const ph = pop.offsetHeight;
    let px, py;
    if (!target) {
      px = (vw - pw) / 2;
      py = (vh - ph) / 2;
    } else if (s.place === 'bottom') {
      px = (vw - pw) / 2;
      py = vh - ph - 12;
    } else {
      px = Math.min(Math.max(12, r.left + r.width / 2 - pw / 2), vw - pw - 12);
      if (vh - bottom >= ph + GAP + 12) py = bottom + GAP;
      else if (r.top >= ph + GAP + 12) py = r.top - ph - GAP;
      else py = vh - ph - 12;
    }
    pop.style.left = `${px}px`;
    pop.style.top = `${py}px`;
  }

  // ---------- Steps ----------

  async function show(index, direction = 1) {
    const mine = ++token;
    tour.index = index;
    save();
    const s = step();
    if (!s) return stop();
    if (s.page && location.pathname !== s.page) {
      location.href = s.page;  // the next page picks the tour up (resume)
      return;
    }
    build();
    dom.root.classList.add('hogar-tour--busy');
    target = null;
    if (s.menu && !menuOpen() && avatar()) avatar().click();

    const el = s.target ? await waitFor(s, mine) : null;
    if (mine !== token || !dom) return;
    if (s.target) record({index, target: s.target, found: !!el, page: location.pathname});
    if (s.target && !el && !s.missing) {
      // Not on the page and nothing to say about it: on to the next one
      const following = index + direction;
      if (following < 0) return show(0, 1);
      if (following >= tour.steps.length) return stop();
      return show(following, direction);
    }
    target = el;
    if (el && !s.menu) el.scrollIntoView({block: 'center', behavior: 'smooth'});

    const last = index === tour.steps.length - 1;
    dom.count.textContent = `${index + 1} de ${tour.steps.length}`;
    dom.title.textContent = s.title;
    dom.text.textContent = el ? s.text : (s.missing || s.text);
    dom.hint.style.display = el && s.tap ? 'flex' : 'none';
    dom.hint.querySelector('span').textContent = s.tap_hint || 'Tócalo para seguir';
    dom.back.textContent = index === 0 ? (s.back_label || 'Salir') : 'Atrás';
    dom.next.textContent = s.next_label || (last ? 'Terminar' : 'Siguiente');
    dom.root.classList.remove('hogar-tour--busy');
    dom.next.focus({preventScroll: true});

    if (el && s.tap) {
      el.addEventListener('click', () => {
        if (mine !== token) return;
        // A link loads the next page, which carries on from the next step
        tour.index = index + 1;
        save();
        setTimeout(() => { if (mine === token) show(index + 1, 1); }, 450);
      }, {once: true});
    }
  }

  function stop() {
    token++;
    forget();
    tour = null;
    target = null;
    cancelAnimationFrame(frame);
    if (dom) dom.root.remove();
    dom = null;
  }

  function start(newTour) {
    stop();
    sessionStorage.removeItem(LOG);
    tour = {...newTour, index: 0};
    show(0, 1);
  }

  // ---------- Carrying on after a page change ----------

  function resume() {
    let saved = null;
    try { saved = JSON.parse(sessionStorage.getItem(STORE) || 'null'); } catch (e) { /* ignore */ }
    if (!saved || !saved.steps) return;
    if (location.pathname === '/login') return forget();  // logged out mid-tour
    const s = saved.steps[saved.index];
    if (s && s.page && s.page !== location.pathname) return forget();  // went elsewhere (back button)
    const until = Date.now() + 15000;
    const wait = () => {
      if (window.did_handshake === true) {
        if (!tour) { tour = saved; show(saved.index, 1); }
      } else if (Date.now() < until) {
        setTimeout(wait, 100);
      }
    };
    wait();
  }

  document.addEventListener('keydown', (e) => {
    if (tour && e.key === 'Escape') stop();
  });

  window.hogarTour = {
    start, stop,
    active: () => !!tour,
    log: () => JSON.parse(sessionStorage.getItem(LOG) || '[]'),
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', resume);
  else resume();
})();
