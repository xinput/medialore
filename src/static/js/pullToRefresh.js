(function () {
  function isStandalone() {
    return (
      window.matchMedia('(display-mode: standalone)').matches ||
      window.navigator.standalone === true
    );
  }

  // Most mobile browsers already provide pull-to-refresh in a regular tab.
  // It's only missing once the app is installed as a standalone PWA.
  if (!isStandalone()) {
    return;
  }

  const PULL_THRESHOLD = 80;
  const MAX_PULL = 120;
  const HIDDEN_OFFSET = -48;

  let startY = null;
  let pulling = false;
  let indicator = null;

  function setPull(distance) {
    const clamped = Math.min(distance, MAX_PULL);
    const offset = HIDDEN_OFFSET + clamped;
    const rotation = (clamped / MAX_PULL) * 360;
    indicator.style.transform = `translate(-50%, ${offset}px) rotate(${rotation}deg)`;
    indicator.style.opacity = Math.min(1, clamped / 40);
  }

  function reset() {
    indicator.classList.remove('is-pulling');
    indicator.style.transform = '';
    indicator.style.opacity = '';
  }

  document.addEventListener('DOMContentLoaded', () => {
    indicator = document.getElementById('pull-refresh-indicator');
    if (!indicator) {
      return;
    }

    function cancel() {
      reset();
      pulling = false;
      startY = null;
    }

    document.addEventListener(
      'touchstart',
      (event) => {
        if (window.scrollY > 0 || event.touches.length > 1) {
          cancel();
          return;
        }
        startY = event.touches[0].clientY;
        pulling = true;
        indicator.classList.add('is-pulling');
      },
      { passive: true },
    );

    document.addEventListener(
      'touchmove',
      (event) => {
        if (!pulling || startY === null) {
          return;
        }
        if (event.touches.length > 1) {
          cancel();
          return;
        }
        const deltaY = event.touches[0].clientY - startY;
        if (deltaY <= 0) {
          cancel();
          return;
        }
        setPull(deltaY);
      },
      { passive: true },
    );

    document.addEventListener('touchend', (event) => {
      if (!pulling || startY === null) {
        return;
      }
      const endY = event.changedTouches[0]?.clientY ?? startY;
      const deltaY = endY - startY;
      pulling = false;
      startY = null;

      if (deltaY >= PULL_THRESHOLD) {
        indicator.classList.add('is-loading');
        window.location.reload();
      } else {
        reset();
      }
    });

    // The OS or browser can interrupt a touch sequence (incoming call,
    // edge-swipe-back, etc.) without ever firing touchend - without this,
    // the indicator would be stuck mid-pull until the next gesture.
    document.addEventListener('touchcancel', cancel);
  });
})();
