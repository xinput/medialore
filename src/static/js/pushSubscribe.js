function getCsrfToken() {
  const match = document.cookie.match(/csrftoken=([^;]+)/);
  if (!match) {
    throw new Error('CSRF token not found — try reloading the page');
  }
  return match[1];
}

function urlBase64ToUint8Array(base64String) {
  const padding = '='.repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
  const rawData = window.atob(base64);
  const outputArray = new Uint8Array(rawData.length);
  for (let i = 0; i < rawData.length; ++i) {
    outputArray[i] = rawData.charCodeAt(i);
  }
  return outputArray;
}

function arrayBuffersEqual(a, b) {
  if (!a || !b || a.byteLength !== b.byteLength) {
    return false;
  }
  const viewA = new Uint8Array(a);
  const viewB = new Uint8Array(b);
  return viewA.every((byte, i) => byte === viewB[i]);
}

function serviceWorkerReadyOrTimeout(timeoutMs = 8000) {
  return Promise.race([
    navigator.serviceWorker.ready,
    new Promise((_, reject) =>
      setTimeout(
        () => reject(new Error('Service worker did not activate in time — try reloading the page')),
        timeoutMs
      )
    ),
  ]);
}

function notificationPermissionOrTimeout(timeoutMs = 8000) {
  return Promise.race([
    Notification.requestPermission(),
    new Promise((_, reject) =>
      setTimeout(
        () =>
          reject(
            new Error(
              'Notification permission prompt did not respond in time — try reopening the app from your Home Screen icon'
            )
          ),
        timeoutMs
      )
    ),
  ]);
}

function isIosStandaloneRequired() {
  const isIos = /iPad|iPhone|iPod/.test(navigator.userAgent) && !window.MSStream;
  if (!isIos) {
    return false;
  }
  const isStandalone =
    window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true;
  return !isStandalone;
}

async function subscribeToPush(vapidPublicKey, onStatus = console.log) {
  if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
    throw new Error('Push notifications are not supported in this browser.');
  }
  if (isIosStandaloneRequired()) {
    throw new Error(
      'On iOS, push notifications only work after adding this site to your Home Screen (Share → Add to Home Screen) and opening it from there.'
    );
  }

  onStatus('Waiting for service worker…');
  const registration = await serviceWorkerReadyOrTimeout();

  onStatus('Requesting notification permission…');
  const permission = await notificationPermissionOrTimeout();
  if (permission !== 'granted') {
    throw new Error('Notification permission denied (current state: ' + permission + ')');
  }

  onStatus('Permission granted, subscribing…');
  const desiredKey = urlBase64ToUint8Array(vapidPublicKey);
  const existingSubscription = await registration.pushManager.getSubscription();
  if (
    existingSubscription &&
    !arrayBuffersEqual(existingSubscription.options?.applicationServerKey, desiredKey)
  ) {
    // The server's VAPID key changed since this browser last subscribed.
    // The browser refuses to subscribe with a new key while an old
    // subscription is active, so drop it first.
    onStatus('Dropping stale subscription (VAPID key changed)…');
    await existingSubscription.unsubscribe();
  }

  const subscription = await registration.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: desiredKey,
  });

  onStatus('Registering subscription with server…');
  const response = await fetch('/push/subscribe', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-CSRFToken': getCsrfToken(),
    },
    body: JSON.stringify(subscription.toJSON()),
  });
  if (!response.ok) {
    throw new Error('Server error: ' + response.status);
  }
  onStatus('Subscribed successfully.');
}

async function unsubscribeFromPush(onStatus = console.log) {
  if (!('serviceWorker' in navigator) || !('PushManager' in window)) {
    onStatus('Push notifications are not supported in this browser.');
    return;
  }

  onStatus('Waiting for service worker…');
  const registration = await serviceWorkerReadyOrTimeout();

  onStatus('Checking for existing subscription…');
  const subscription = await registration.pushManager.getSubscription();
  if (!subscription) {
    onStatus('No active subscription on this browser.');
    return;
  }

  const endpoint = subscription.endpoint;
  await subscription.unsubscribe();

  onStatus('Removing subscription from server…');
  const response = await fetch('/push/unsubscribe', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-CSRFToken': getCsrfToken(),
    },
    body: JSON.stringify({ endpoint }),
  });
  if (!response.ok) {
    throw new Error('Server error: ' + response.status);
  }
  onStatus('Unsubscribed successfully.');
}
