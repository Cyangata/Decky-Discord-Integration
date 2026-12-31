import { useEffect, useRef, type RefObject } from "react";

// SteamUI controller analog enum (`chunk~6780060d19.js`): Right Stick in GamepadUI
const STEAM_GAMEPAD_ANALOG_SCROLL = 47;

const STICK_DEADZONE = 0.14;
const MAX_ROTATE_X_DEG = 8.0;
const MAX_ROTATE_Y_DEG = 9.5;
const MAX_SHIFT_PX = 1.5;
const LERP_FACTOR = 0.16;
const SETTLE_EPSILON = 0.015;
// Auto-return to rest if Steam analog events stop arriving (e.g. stick released)
const ANALOG_IDLE_RESET_MS = 180;
// Slow fallback check interval for Web Gamepad API only while visible & no Steam analog received
const GAMEPAD_POLL_IDLE_MS = 160;

interface SteamInputAnalogApi {
  SteamClient?: {
    Input?: {
      RegisterForControllerAnalogInputMessages?: (
        cb: (
          controllerIdx: number,
          actionId: number,
          pressed: boolean,
          x: number,
          y: number
        ) => void
      ) => { unregister?: () => void };
      EnableControllerAnalogInputMessages?: (enable: boolean) => void;
    };
  };
}

function normalizeAxis(raw: number): number {
  if (!Number.isFinite(raw)) return 0;
  // Steam analog messages may arrive as [-1, 1] or signed 16-bit [-32768, 32767]
  const scaled = Math.abs(raw) > 1.5 ? raw / 32767 : raw;
  const clamped = Math.max(-1, Math.min(1, scaled));
  const abs = Math.abs(clamped);
  if (abs < STICK_DEADZONE) return 0;
  return (Math.sign(clamped) * (abs - STICK_DEADZONE)) / (1 - STICK_DEADZONE);
}

/**
 * Drives a subtle, margin-safe 3D tilt on a target element (e.g. the app
 * capsule + platform badge) when moving Right Stick (R) inside the QAM.
 *
 * Performance guarantees:
 *  - Mutates DOM transform directly (zero React re-renders).
 *  - Automatically pauses and releases GPU `will-change` whenever the card is
 *    hidden, scrolled out of view, unmounted, or at rest (0% idle CPU/RAM).
 */
export function useRightStickTilt(
  cardRef: RefObject<HTMLDivElement | null>,
  sheenRef: RefObject<HTMLDivElement | null>,
  enabled: boolean
): void {
  const enabledRef = useRef(enabled);
  enabledRef.current = enabled;

  useEffect(() => {
    const el = cardRef.current;
    if (!el || !enabled) {
      if (el) {
        el.style.transform = "";
        el.style.willChange = "auto";
      }
      if (sheenRef.current) {
        sheenRef.current.style.opacity = "0";
      }
      return;
    }

    let disposed = false;
    let visible = !document.hidden;
    let rafId: number | null = null;
    let analogResetTimer: number | null = null;
    let gamepadPollTimer: number | null = null;
    let sawSteamAnalog = false;

    let targetX = 0;
    let targetY = 0;
    let curX = 0;
    let curY = 0;

    const resetVisualImmediate = () => {
      targetX = 0;
      targetY = 0;
      curX = 0;
      curY = 0;
      if (rafId !== null) {
        window.cancelAnimationFrame(rafId);
        rafId = null;
      }
      const node = cardRef.current;
      if (node) {
        node.style.transform = "";
        node.style.willChange = "auto";
      }
      if (sheenRef.current) {
        sheenRef.current.style.opacity = "0";
      }
    };

    const tick = () => {
      rafId = null;
      if (disposed || !visible || !enabledRef.current) {
        resetVisualImmediate();
        return;
      }

      // While animating via Web Gamepad fallback, sample at frame rate for 60 FPS smoothness
      if (!sawSteamAnalog) {
        const [gx, gy] = readWebGamepadRightStick();
        targetX = gx;
        targetY = gy;
      }

      curX += (targetX - curX) * LERP_FACTOR;
      curY += (targetY - curY) * LERP_FACTOR;

      const settled =
        Math.abs(targetX) < SETTLE_EPSILON &&
        Math.abs(targetY) < SETTLE_EPSILON &&
        Math.abs(curX) < SETTLE_EPSILON &&
        Math.abs(curY) < SETTLE_EPSILON;

      const node = cardRef.current;
      if (settled) {
        curX = 0;
        curY = 0;
        if (node) {
          node.style.transform = "";
          node.style.willChange = "auto";
        }
        if (sheenRef.current) {
          sheenRef.current.style.opacity = "0";
        }
        return;
      }

      if (node) {
        const rotY = curX * MAX_ROTATE_Y_DEG;
        const rotX = -curY * MAX_ROTATE_X_DEG;
        const shiftX = curX * MAX_SHIFT_PX;
        const shiftY = curY * MAX_SHIFT_PX;
        node.style.willChange = "transform";
        node.style.transform = `translate3d(${shiftX.toFixed(2)}px, ${shiftY.toFixed(2)}px, 0) rotateX(${rotX.toFixed(2)}deg) rotateY(${rotY.toFixed(2)}deg)`;
      }

      const sheen = sheenRef.current;
      if (sheen) {
        const intensity = Math.min(1, Math.hypot(curX, curY));
        const gx = 50 + curX * 32;
        const gy = 50 + curY * 32;
        sheen.style.background = `radial-gradient(circle at ${gx.toFixed(1)}% ${gy.toFixed(1)}%, rgba(255,255,255,0.22), rgba(255,255,255,0) 68%)`;
        sheen.style.opacity = (intensity * 0.65).toFixed(3);
      }

      rafId = window.requestAnimationFrame(tick);
    };

    const wake = (nx: number, ny: number) => {
      if (disposed || !visible || !enabledRef.current) return;
      targetX = nx;
      targetY = ny;
      if (
        rafId === null &&
        (Math.abs(targetX - curX) >= SETTLE_EPSILON ||
          Math.abs(targetY - curY) >= SETTLE_EPSILON)
      ) {
        rafId = window.requestAnimationFrame(tick);
      }
    };

    // 1. Primary event-driven Steam Input analog listener (0% CPU when idle)
    let unregisterAnalog: (() => void) | undefined;
    try {
      const steamInput = (window as unknown as SteamInputAnalogApi).SteamClient?.Input;
      if (typeof steamInput?.RegisterForControllerAnalogInputMessages === "function") {
        const reg = steamInput.RegisterForControllerAnalogInputMessages(
          (_controllerIdx, actionId, _pressed, x, y) => {
            if (!visible || !enabledRef.current) return;
            if (actionId !== STEAM_GAMEPAD_ANALOG_SCROLL) return;
            if (!sawSteamAnalog) {
              sawSteamAnalog = true;
              stopFallbackPoll();
            }
            const nx = normalizeAxis(x);
            const ny = normalizeAxis(y);
            wake(nx, ny);
            if (analogResetTimer !== null) {
              window.clearTimeout(analogResetTimer);
            }
            if (nx !== 0 || ny !== 0) {
              analogResetTimer = window.setTimeout(() => {
                analogResetTimer = null;
                wake(0, 0);
              }, ANALOG_IDLE_RESET_MS);
            }
          }
        );
        unregisterAnalog = reg?.unregister;
      }
    } catch {
      // Fall back silently to Web Gamepad API below
    }

    const readWebGamepadRightStick = (): [number, number] => {
      try {
        const pads = navigator.getGamepads?.();
        if (!pads) return [0, 0];
        let rx = 0;
        let ry = 0;
        for (let i = 0; i < pads.length; i += 1) {
          const pad = pads[i];
          if (!pad || !pad.connected || pad.axes.length < 4) continue;
          const ax = normalizeAxis(pad.axes[2]);
          const ay = normalizeAxis(pad.axes[3]);
          if (Math.hypot(ax, ay) > Math.hypot(rx, ry)) {
            rx = ax;
            ry = ay;
          }
        }
        return [rx, ry];
      } catch {
        return [0, 0];
      }
    };

    // 2. Lightweight fallback via standard Web Gamepad API (Right Stick = axes[2], axes[3])
    //    Runs only while visible AND no Steam analog events have been seen.
    const pollGamepad = () => {
      if (disposed || !visible || !enabledRef.current || sawSteamAnalog) return;
      const [rx, ry] = readWebGamepadRightStick();
      wake(rx, ry);
    };

    const startFallbackPoll = () => {
      if (gamepadPollTimer !== null || sawSteamAnalog || !visible) return;
      gamepadPollTimer = window.setInterval(pollGamepad, GAMEPAD_POLL_IDLE_MS);
    };

    const stopFallbackPoll = () => {
      if (gamepadPollTimer !== null) {
        window.clearInterval(gamepadPollTimer);
        gamepadPollTimer = null;
      }
    };

    // 3. Visibility & IntersectionObserver: completely stop work when QAM is hidden/off-screen
    const onVisibilityChange = () => {
      visible = !document.hidden;
      if (!visible) {
        stopFallbackPoll();
        resetVisualImmediate();
      } else {
        startFallbackPoll();
      }
    };
    document.addEventListener("visibilitychange", onVisibilityChange);

    let observer: IntersectionObserver | undefined;
    if (typeof IntersectionObserver !== "undefined") {
      observer = new IntersectionObserver(
        (entries) => {
          const isIntersecting = entries.some((entry) => entry.isIntersecting);
          visible = isIntersecting && !document.hidden;
          if (!visible) {
            stopFallbackPoll();
            resetVisualImmediate();
          } else {
            startFallbackPoll();
          }
        },
        { threshold: 0.05 }
      );
      observer.observe(el);
    }

    if (visible) {
      startFallbackPoll();
    }

    return () => {
      disposed = true;
      stopFallbackPoll();
      if (analogResetTimer !== null) {
        window.clearTimeout(analogResetTimer);
      }
      document.removeEventListener("visibilitychange", onVisibilityChange);
      observer?.disconnect();
      try {
        unregisterAnalog?.();
      } catch {
        // Ignore SteamUI unregister cleanup errors
      }
      resetVisualImmediate();
    };
  }, [cardRef, sheenRef, enabled]);
}
