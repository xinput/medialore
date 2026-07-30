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

async function subscribeToPush(vapidPublicKey) {
  const registration = await serviceWorkerReadyOrTimeout();
  const permission = await Notification.requestPermission();
  if (permission !== 'granted') {
    throw new Error('Notification permission denied');
  }

  const desiredKey = urlBase64ToUint8Array(vapidPublicKey);
  const existingSubscription = await registration.pushManager.getSubscription();
  if (
    existingSubscription &&
    !arrayBuffersEqual(existingSubscription.options?.applicationServerKey, desiredKey)
  ) {
    // The server's VAPID key changed since this browser last subscribed.
    // The browser refuses to subscribe with a new key while an old
    // subscription is active, so drop it first.
    await existingSubscription.unsubscribe();
  }

  const subscription = await registration.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: desiredKey,
  });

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
}

async function unsubscribeFromPush() {
  const registration = await serviceWorkerReadyOrTimeout();
  const subscription = await registration.pushManager.getSubscription();
  if (!subscription) {
    return;
  }

  const endpoint = subscription.endpoint;
  await subscription.unsubscribe();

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
}
