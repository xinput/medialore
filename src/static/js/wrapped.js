// Wrapped story player (Alpine component).
// Every <section data-slide> inside the component is one slide, in DOM order;
// refresh() counts them again when slides are added later (time machine).
// Tap the left third to go back, the rest to go forward, swipe sideways,
// use the arrow keys, press and hold to pause, Escape closes to Home.
// Slides advance on their own after `duration` ms, except with reduced motion.
(function () {
  'use strict';

  // The story is always dark: pin the browser bar colour, whatever the theme.
  // Loaded in <head> before themeSwitcher.js, which reads this attribute.
  document.documentElement.dataset.themeColor = '#05080B';

  var TAP_MAX_MS = 400;
  var TAP_MAX_MOVE = 12;
  var SWIPE_MIN = 40;
  var COUNT_UP_MS = 1500;
  var TRANSPARENT_PIXEL =
    'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=';
  var numberFormat = new Intl.NumberFormat('en-US');

  function prefersReducedMotion() {
    return Boolean(
      window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches
    );
  }

  function isExporting() {
    return Boolean(document.documentElement.dataset.exporting);
  }

  // Count an element's number up from 0 to data-count-to, ease-out.
  function countUp(el) {
    var target = parseInt(el.dataset.countTo, 10);
    if (isNaN(target)) return;
    if (el._wrappedFrame) cancelAnimationFrame(el._wrappedFrame);
    if (prefersReducedMotion() || isExporting()) {
      el.textContent = numberFormat.format(target);
      return;
    }
    var start = null;
    function step(now) {
      if (start === null) start = now;
      var t = Math.min(1, (now - start) / COUNT_UP_MS);
      var eased = 1 - Math.pow(1 - t, 3);
      el.textContent = numberFormat.format(Math.round(target * eased));
      el._wrappedFrame = t < 1 ? requestAnimationFrame(step) : null;
    }
    el.textContent = numberFormat.format(0);
    el._wrappedFrame = requestAnimationFrame(step);
  }

  function stageColor(root) {
    var stage = root.querySelector('.wr-stage');
    return stage ? getComputedStyle(stage).backgroundColor : null;
  }

  window.wrappedStory = function (options) {
    var settings = options || {};

    return {
      index: 0,
      count: settings.count || 0,
      duration: settings.duration || 7000,
      elapsed: 0,
      held: false,
      exporting: false,
      message: '',
      _messageTimer: null,
      autoplay: !prefersReducedMotion(),
      _press: null,
      _last: null,
      _frame: null,

      init: function () {
        var self = this;
        this._onSwap = function () {
          self.refresh();
        };
        this._onVisibility = function () {
          self._last = null;
        };
        this.$root.addEventListener('htmx:afterSwap', this._onSwap);
        document.addEventListener('visibilitychange', this._onVisibility);
        this.refresh();
        var tick = function (now) {
          self.tick(now);
          self._frame = requestAnimationFrame(tick);
        };
        this._frame = requestAnimationFrame(tick);
      },

      // Alpine calls this when the component is removed.
      destroy: function () {
        if (this._frame) cancelAnimationFrame(this._frame);
        this._frame = null;
        document.removeEventListener('visibilitychange', this._onVisibility);
        this.$root.removeEventListener('htmx:afterSwap', this._onSwap);
      },

      slides: function () {
        return Array.prototype.slice.call(this.$root.querySelectorAll('[data-slide]'));
      },

      // Count the slides again (after slides were added or removed).
      refresh: function () {
        var slides = this.slides();
        // Slides can arrive before the open one: keep showing the same slide
        var open = slides.findIndex(function (slide) {
          return slide.hasAttribute('data-active');
        });
        this.count = slides.length;
        if (open >= 0) this.index = open;
        if (this.index > this.count - 1) this.index = Math.max(0, this.count - 1);
        this.show();
      },

      goTo: function (i) {
        if (this.count === 0) return;
        this.index = Math.max(0, Math.min(this.count - 1, i));
        this.elapsed = 0;
        this.show();
      },

      next: function () {
        if (this.index < this.count - 1) {
          this.goTo(this.index + 1);
        } else {
          this.elapsed = this.duration;
        }
      },

      prev: function () {
        this.goTo(this.index - 1);
      },

      hold: function (on) {
        this.held = Boolean(on);
      },

      // Progress of bar i, 0..1: done, current or still to come.
      fill: function (i) {
        if (i < this.index) return 1;
        if (i > this.index) return 0;
        if (!this.autoplay) return 1;
        return Math.min(1, this.elapsed / this.duration);
      },

      show: function () {
        var current = this.index;
        this.slides().forEach(function (slide, n) {
          var active = n === current;
          // Count up only when a slide opens, not when an open one is shown again
          var opening = active && !slide.hasAttribute('data-active');
          slide.hidden = !active;
          slide.toggleAttribute('data-active', active);
          if (opening) slide.querySelectorAll('[data-count-to]').forEach(countUp);
        });
      },

      tick: function (now) {
        var last = this._last;
        this._last = now;
        if (last === null || !this.autoplay || this.held || document.hidden) return;
        if (this.index >= this.count - 1 && this.elapsed >= this.duration) return;
        this.elapsed += now - last;
        if (this.elapsed >= this.duration) this.next();
      },

      // Render the open slide to a PNG, then share it or download it.
      share: async function () {
        if (this.exporting) return;
        if (!window.modernScreenshot) {
          this.notify("Couldn't create the image");
          return;
        }
        var slide = this.slides()[this.index];
        if (!slide) return;
        var year = this.$root.dataset.year || '';
        var name = 'medialore-wrapped-' + year + '-' + slide.dataset.slide + '.png';
        var wasHeld = this.held;
        this.exporting = true;
        this.hold(true);
        document.documentElement.dataset.exporting = '1';
        try {
          // Settle the final numbers before the picture is taken
          slide.querySelectorAll('[data-count-to]').forEach(countUp);
          var blob = await window.modernScreenshot.domToBlob(slide, {
            type: 'image/png',
            scale: 2,
            // Slides are see-through over the stage: paint the stage colour
            backgroundColor: stageColor(this.$root),
            // A poster that cannot be fetched (CORS) becomes an empty area
            fetch: { placeholderImage: TRANSPARENT_PIXEL }
          });
          if (!blob) throw new Error('empty image');
          var file = new File([blob], name, { type: 'image/png' });
          if (navigator.canShare && navigator.canShare({ files: [file] })) {
            await navigator.share({ files: [file] });
          } else {
            var url = URL.createObjectURL(blob);
            var link = document.createElement('a');
            link.href = url;
            link.download = name;
            document.body.appendChild(link);
            link.click();
            link.remove();
            setTimeout(function () { URL.revokeObjectURL(url); }, 10000);
          }
        } catch (error) {
          // Closing the share sheet is not a failure
          if (!error || error.name !== 'AbortError') this.notify("Couldn't create the image");
        } finally {
          delete document.documentElement.dataset.exporting;
          this.exporting = false;
          this.hold(wasHeld);
        }
      },

      notify: function (text) {
        var self = this;
        this.message = text;
        clearTimeout(this._messageTimer);
        this._messageTimer = setTimeout(function () { self.message = ''; }, 4000);
      },

      pointerDown: function (event) {
        if (event.button > 0 || event.target.closest('a, button')) return;
        this._press = { x: event.clientX, y: event.clientY, at: Date.now() };
        // Keep receiving pointerup when the finger or mouse leaves the slides,
        // so a press that ends outside still releases the hold.
        try {
          event.currentTarget.setPointerCapture(event.pointerId);
        } catch (e) {}
        this.hold(true);
      },

      pointerUp: function (event) {
        var press = this._press;
        this._press = null;
        this.hold(false);
        if (!press) return;
        var dx = event.clientX - press.x;
        var dy = event.clientY - press.y;
        if (Math.abs(dx) >= SWIPE_MIN && Math.abs(dx) > Math.abs(dy)) {
          if (dx < 0) this.next();
          else this.prev();
          return;
        }
        var isTap = Date.now() - press.at <= TAP_MAX_MS &&
          Math.abs(dx) <= TAP_MAX_MOVE && Math.abs(dy) <= TAP_MAX_MOVE;
        if (!isTap) return;
        var box = event.currentTarget.getBoundingClientRect();
        if (event.clientX - box.left < box.width / 3) this.prev();
        else this.next();
      },

      onKey: function (event) {
        if (event.altKey || event.ctrlKey || event.metaKey) return;
        if (event.key === 'ArrowRight') {
          event.preventDefault();
          this.next();
        } else if (event.key === 'ArrowLeft') {
          event.preventDefault();
          this.prev();
        } else if (event.key === 'Escape') {
          this.close();
        }
      },

      close: function () {
        window.location.href = this.$root.dataset.homeUrl || '/';
      }
    };
  };
})();
