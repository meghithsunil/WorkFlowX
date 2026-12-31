import { useEffect, useRef, useState } from "react";

function isWebGLAvailable() {
  try {
    const canvas = document.createElement("canvas");
    return Boolean(
      window.WebGLRenderingContext &&
        (canvas.getContext("webgl2") ||
          canvas.getContext("webgl") ||
          canvas.getContext("experimental-webgl"))
    );
  } catch {
    return false;
  }
}

export default function VantaBackground() {
  const containerRef = useRef(null);
  const effectRef = useRef(null);
  const [reducedMotion, setReducedMotion] = useState(() =>
    typeof window !== "undefined" &&
    window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches
  );

  useEffect(() => {
    const mediaQuery = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    if (!mediaQuery) return undefined;

    const handleChange = (event) => {
      setReducedMotion(event.matches);
    };

    mediaQuery.addEventListener("change", handleChange);
    return () => mediaQuery.removeEventListener("change", handleChange);
  }, []);

  useEffect(() => {
    if (reducedMotion || !containerRef.current || !isWebGLAvailable()) {
      if (effectRef.current) {
        effectRef.current.destroy();
        effectRef.current = null;
      }
      return undefined;
    }

    let cancelled = false;

    async function initVanta() {
      try {
        const [threeMod, birdsMod] = await Promise.all([
          import("three"),
          import("vanta/dist/vanta.birds.min"),
        ]);

        if (cancelled || !containerRef.current) return;

        const THREE = threeMod.default || threeMod;
        const BIRDS = birdsMod.default || birdsMod;

        if (!window.THREE) window.THREE = THREE;

        if (effectRef.current) {
          effectRef.current.destroy();
          effectRef.current = null;
        }

        effectRef.current = BIRDS({
          el: containerRef.current,
          THREE,
          mouseControls: true,
          touchControls: true,
          gyroControls: false,
          minHeight: 200.0,
          minWidth: 200.0,
          scale: 1.0,
          scaleMobile: 1.0,
          backgroundColor: 0x07192f,
          backgroundAlpha: 1,
          color1: 0x187765,
          color2: 0x00d1ff,
          colorMode: "varianceGradient",
          quantity: 3,
          birdSize: 1.2,
          wingSpan: 30,
          speedLimit: 3,
          separation: 20,
          alignment: 20,
          cohesion: 79,
        });
      } catch (err) {
        // Fallback static background remains visible if WebGL initialization fails.
        console.error("[VantaBackground] Failed to initialize VANTA.BIRDS:", err);
      }
    }

    initVanta();

    return () => {
      cancelled = true;
      if (effectRef.current) {
        try {
          effectRef.current.destroy();
        } catch {
          // Ignore cleanup errors on already-disposed canvas.
        }
        effectRef.current = null;
      }
    };
  }, [reducedMotion]);

  return (
    <div
      aria-hidden="true"
      className="pointer-events-none fixed inset-0 z-0 overflow-hidden bg-[#07192f]"
    >
      {/* Static gradient fallback when WebGL is unavailable or reduced-motion is enabled */}
      <div className="absolute inset-0 bg-[radial-gradient(ellipse_at_top_right,rgba(0,209,255,0.14),transparent_58%),radial-gradient(ellipse_at_bottom_left,rgba(24,119,101,0.18),transparent_55%)]" />
      <div ref={containerRef} className="absolute inset-0 w-full h-full" />
      {/* Subtle dark overlay for form card readability */}
      <div className="absolute inset-0 bg-[#07192f]/20" />
    </div>
  );
}
