/* The visible caption follows one ordinary, translatable status text node.
   Nothing observes application data or infers progress from a translated sentence. */
(() => {
  'use strict';
  if (!window.customElements || customElements.get('rf-wait')) return;
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const span = (name, copy) => {
    const node = document.createElement('span');
    node.className = 'rf-wait-' + name;
    if (copy != null) node.dataset.copy = copy;
    return node;
  };
  // Keep joining scripts and combining marks intact. East Asian glyphs have
  // individual landings, other scripts use word boundaries, including RTL.
  const parts = /[\p{sc=Han}\p{sc=Hiragana}\p{sc=Katakana}\p{sc=Hangul}]\p{M}*|\s+|[^\s\p{sc=Han}\p{sc=Hiragana}\p{sc=Katakana}\p{sc=Hangul}]+/gu;

  function hops(actor, track) {
    const origin = track.getBoundingClientRect();
    const size = actor.getBoundingClientRect().width;
    if (!size || !origin.width || !actor.animate || motion.matches) return [];
    const words = [...track.querySelectorAll('.rf-wait-word')];
    const top = words[0]?.offsetTop;
    // Only the top line has room overhead. Measure once per layout, never per frame.
    const stops = words.filter(word => word.offsetTop === top).map(word => {
      const rect = word.getBoundingClientRect();
      return {word, x: rect.left + rect.width / 2 - origin.left - size / 2,
        y: rect.top - origin.top + (rect.height - parseFloat(getComputedStyle(word).fontSize) * .87) / 2 - size * 44 / 48};
    });
    if (!stops.length) return [];
    const route = stops.concat(stops.slice(1, -1).reverse());
    const middle = Math.floor(stops.length / 2);
    route.push(...route.splice(0, middle));
    const frames = [], presses = new Map();
    const timing = {duration: 540 * route.length, iterations: Infinity};
    for (let i = 0; i < route.length; i++) {
      const a = route[i], b = route[(i + 1) % route.length], dx = b.x - a.x;
      const height = Math.min(22, 11 + Math.abs(dx) * .14);
      const frame = (time, x, y, sx, sy, angle) => frames.push({
        offset: (i + time) / route.length,
        transform: 'translate(' + x + 'px,' + y + 'px) rotate(' + angle + 'deg) scale(' + sx + ',' + sy + ')'
      });
      if (!i) frame(0, a.x, a.y, 1, 1, 0);
      frame(.09, a.x, a.y + 2, 1.12, .84, 0);
      frame(.18, a.x, a.y, 1, 1, 0);
      for (let k = 1; k <= 10; k++) {
        const t = k / 10, lift = 4 * t * (1 - t);
        frame(.18 + .82 * t, a.x + dx * t, a.y + (b.y - a.y) * t - lift * height,
          1 - .04 * lift, 1 + .04 * lift, Math.sign(dx) * 8 * lift);
      }
      if (!presses.has(a.word)) presses.set(a.word, []);
      const press = presses.get(a.word);
      for (const [time, dy] of [[0, 0], [.09, 2], [.2, 0], [.29, -.5], [.42, 0]]) {
        press.push({offset:(i + time) / route.length, transform:'translateY(' + dy + 'px)'});
      }
    }
    return [actor.animate(frames, timing), ...Array.from(presses, ([word, keys]) => word.animate(keys, timing))];
  }

  class WaitCompanion extends HTMLElement {
    connectedCallback() {
      this.inline = this.hasAttribute('compact');
      this.removeAttribute('started');
      this.source = this.firstElementChild;
      this.animations = [];
      this.changed = new MutationObserver(() => this.draw());
      this.changed.observe(this.source, {childList:true, characterData:true, subtree:true});
      this.draw();
      if (this.inline) return;
      this.resize = new ResizeObserver(() => this.layoutHops());
      this.resize.observe(this.track);
      this.preference = () => this.layoutHops();
      motion.addEventListener('change', this.preference);
      this.start = setTimeout(() => { this.ready = true; this.layoutHops(); }, 320);
    }

    disconnectedCallback() {
      clearTimeout(this.start);
      this.ready = false;
      this.changed.disconnect();
      this.resize?.disconnect();
      if (this.preference) motion.removeEventListener('change', this.preference);
      this.stopHops();
    }

    draw() {
      const [title, suffix = ''] = this.source.textContent.split(/(?:…|\.{3})(.*)/su);
      // A new elapsed time must not restart a jump or re-announce the animation.
      if (this.titleText === title) {
        this.tail.dataset.copy = suffix;
        return;
      }
      this.titleText = title;
      this.stopHops();
      const stage = span('visual');
      stage.setAttribute('aria-hidden', 'true');
      stage.setAttribute('data-rf-verbatim', '');
      this.track = span('track');
      if (this.inline) this.track.append(span('word', title));
      else {
        for (const part of title.match(parts) || []) {
          this.track.append(span(/[\p{L}\p{N}]/u.test(part) ? 'word' : 'gap', part));
        }
      }
      this.track.append(span('dots', '…'));
      this.tail = span('tail', suffix);
      this.actor = this.inline ? null : document.querySelector('#alModeAI .rf-pearl-companion')?.cloneNode(true);
      if (this.actor) {
        this.actor.classList.add('rf-wait-actor');
        this.track.append(this.actor);
      }
      stage.append(this.track, this.tail);
      if (this.lastElementChild === this.source) this.append(stage);
      else this.lastElementChild.replaceWith(stage);
      this.resize?.disconnect();
      this.resize?.observe(this.track);
    }

    stopHops() {
      for (const animation of this.animations) animation.cancel();
      this.animations = [];
    }

    layoutHops() {
      this.stopHops();
      if (!this.ready || !this.actor || !this.isConnected) return;
      this.toggleAttribute('started', true);
      this.animations = hops(this.actor, this.track);
      this.toggleAttribute('moving', this.animations.length > 0);
    }
  }
  customElements.define('rf-wait', WaitCompanion);

  // Call only from a real pending branch. Existing completion, empty and error
  // writes remove this child, which tears down its observers and animations.
  window.RFWait = function RFWait(host, text = host.textContent, compact = false) {
    const current = host.firstElementChild;
    if (current?.localName === 'rf-wait' && current.hasAttribute('compact') === compact) {
      if (current.textContent !== text) current.firstElementChild.textContent = text;
      return;
    }
    const wait = document.createElement('rf-wait');
    if (compact) wait.setAttribute('compact', '');
    const source = span('source');
    source.textContent = text;
    wait.append(source);
    host.replaceChildren(wait);
  };
})();
