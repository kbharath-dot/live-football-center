// Simple client-side PIN gate. NOTE: this is a soft deterrent, not real security - all of this
// code ships to the browser, so anyone with dev tools can read the PIN or flip localStorage
// directly. It only stops casual visitors from landing on the page.
(function () {
  const PIN = "8051";
  const MAX_ATTEMPTS = 3;
  const LOCKOUT_MS = 60 * 60 * 1000; // 1 hour
  const IDLE_TIMEOUT_MS = 25 * 60 * 1000; // auto-logout after 25 min idle / backgrounded

  const STORAGE_UNLOCKED = "lfc_unlocked";
  const STORAGE_ATTEMPTS = "lfc_attempts";
  const STORAGE_LOCK_UNTIL = "lfc_lock_until";
  const STORAGE_LAST_ACTIVE = "lfc_last_active";

  const lockScreen = document.getElementById("lock-screen");
  const appRoot = document.getElementById("app-root");
  const form = document.getElementById("lock-form");
  const input = document.getElementById("lock-pin");
  const message = document.getElementById("lock-message");
  const submitBtn = form.querySelector("button[type=submit]");

  let lockoutTimer = null;
  let idleInterval = null;
  let idleListenersAttached = false;

  function isUnlocked() {
    return localStorage.getItem(STORAGE_UNLOCKED) === "true";
  }

  function touchActivity() {
    if (isUnlocked()) {
      localStorage.setItem(STORAGE_LAST_ACTIVE, String(Date.now()));
    }
  }

  function getLastActive() {
    return parseInt(localStorage.getItem(STORAGE_LAST_ACTIVE) || "0", 10);
  }

  function getAttempts() {
    return parseInt(localStorage.getItem(STORAGE_ATTEMPTS) || "0", 10);
  }

  function getLockUntil() {
    return parseInt(localStorage.getItem(STORAGE_LOCK_UNTIL) || "0", 10);
  }

  function setDisabled(disabled) {
    input.disabled = disabled;
    submitBtn.disabled = disabled;
  }

  function reveal() {
    lockScreen.classList.add("hidden");
    appRoot.classList.remove("hidden");
    localStorage.setItem(STORAGE_LAST_ACTIVE, String(Date.now()));
    startIdleWatch();
    if (typeof window.fetchMatches === "function") {
      window.fetchMatches();
    }
  }

  function lockSession(reason) {
    localStorage.removeItem(STORAGE_UNLOCKED);
    localStorage.removeItem(STORAGE_LAST_ACTIVE);
    stopIdleWatch();
    appRoot.classList.add("hidden");
    lockScreen.classList.remove("hidden");
    input.value = "";
    message.textContent = reason || "";
    if (!checkLockout()) {
      setDisabled(false);
      input.focus();
    }
  }

  function checkIdle() {
    if (!isUnlocked()) return;
    const lastActive = getLastActive();
    if (lastActive && Date.now() - lastActive >= IDLE_TIMEOUT_MS) {
      lockSession("Session timed out after 25 minutes of inactivity. Enter PIN to continue.");
    }
  }

  function startIdleWatch() {
    if (idleListenersAttached) return;
    idleListenersAttached = true;
    ["click", "keydown", "mousemove", "scroll", "touchstart", "wheel"].forEach((evt) => {
      document.addEventListener(evt, touchActivity, { passive: true });
    });
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") {
        checkIdle();
      }
    });
    window.addEventListener("focus", checkIdle);
    idleInterval = setInterval(checkIdle, 15000);
  }

  function stopIdleWatch() {
    if (idleInterval) {
      clearInterval(idleInterval);
      idleInterval = null;
    }
  }

  function showLockedMessage() {
    const remainingMs = getLockUntil() - Date.now();
    const mins = Math.max(1, Math.ceil(remainingMs / 60000));
    message.textContent = `Too many attempts. Try again in ${mins} minute${mins === 1 ? "" : "s"}.`;
    setDisabled(true);
  }

  // Returns true if currently locked out.
  function checkLockout() {
    const lockUntil = getLockUntil();
    if (!lockUntil) return false;

    if (Date.now() < lockUntil) {
      showLockedMessage();
      if (!lockoutTimer) {
        lockoutTimer = setInterval(() => {
          if (Date.now() >= getLockUntil()) {
            clearInterval(lockoutTimer);
            lockoutTimer = null;
            localStorage.removeItem(STORAGE_LOCK_UNTIL);
            localStorage.removeItem(STORAGE_ATTEMPTS);
            setDisabled(false);
            message.textContent = "";
            input.focus();
          } else {
            showLockedMessage();
          }
        }, 1000);
      }
      return true;
    }

    // Lockout period has passed.
    localStorage.removeItem(STORAGE_LOCK_UNTIL);
    localStorage.removeItem(STORAGE_ATTEMPTS);
    setDisabled(false);
    message.textContent = "";
    return false;
  }

  if (isUnlocked()) {
    const lastActive = getLastActive();
    if (lastActive && Date.now() - lastActive >= IDLE_TIMEOUT_MS) {
      localStorage.removeItem(STORAGE_UNLOCKED);
      localStorage.removeItem(STORAGE_LAST_ACTIVE);
      if (!checkLockout()) {
        message.textContent = "Session timed out after 25 minutes of inactivity. Enter PIN to continue.";
      }
    } else {
      reveal();
    }
  } else {
    checkLockout();
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (checkLockout()) return;

    if (input.value.trim() === PIN) {
      localStorage.setItem(STORAGE_UNLOCKED, "true");
      localStorage.removeItem(STORAGE_ATTEMPTS);
      localStorage.removeItem(STORAGE_LOCK_UNTIL);
      reveal();
      return;
    }

    const attempts = getAttempts() + 1;
    if (attempts >= MAX_ATTEMPTS) {
      localStorage.setItem(STORAGE_LOCK_UNTIL, String(Date.now() + LOCKOUT_MS));
      localStorage.setItem(STORAGE_ATTEMPTS, "0");
      showLockedMessage();
    } else {
      localStorage.setItem(STORAGE_ATTEMPTS, String(attempts));
      const remaining = MAX_ATTEMPTS - attempts;
      message.textContent = `Incorrect PIN. ${remaining} attempt${remaining === 1 ? "" : "s"} remaining.`;
    }
    input.value = "";
    input.focus();
  });
})();
