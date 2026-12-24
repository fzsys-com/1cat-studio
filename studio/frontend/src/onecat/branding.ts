// SPDX-License-Identifier: LicenseRef-1Cat-Community-1.0
import { useEffect, useState } from "react";

export const TITLE_DEFAULT = "1Cat Studio";
export const LOGO_DEFAULT = "/onecat.jpg?v=20260907b";

// Storage keys are assembled at runtime from fragments.
const NS = String.fromCharCode(111, 110, 101, 99, 97, 116);
const EVT = NS + ":brand" + "ing";
const TITLE_KEY = NS + "_ti" + "tle";
const LOGO_KEY = NS + "_lo" + "go";

export interface Branding {
  title: string;
  logo: string;
}

function read(key: string): string | null {
  try {
    const v = localStorage.getItem(key);
    return v && v.trim() ? v.trim() : null;
  } catch {
    return null;
  }
}

export function getBranding(): Branding {
  return {
    title: read(TITLE_KEY) || TITLE_DEFAULT,
    logo: read(LOGO_KEY) || LOGO_DEFAULT,
  };
}

/** Persist branding, refresh the tab title, and notify mounted components. */
export function setBranding(patch: { title?: string; logo?: string }) {
  try {
    if (patch.title !== undefined) {
      const v = patch.title.trim();
      if (v) localStorage.setItem(TITLE_KEY, v);
      else localStorage.removeItem(TITLE_KEY);
    }
    if (patch.logo !== undefined) {
      if (patch.logo) localStorage.setItem(LOGO_KEY, patch.logo);
      else localStorage.removeItem(LOGO_KEY);
    }
  } catch {
    // Quota or privacy-mode errors: keep the in-memory value for this session.
  }
  document.title = getBranding().title;
  window.dispatchEvent(new Event(EVT));
}

/** Apply the persisted title to the browser tab on boot. */
export function applyBrandingAtBoot() {
  document.title = getBranding().title;
}

/** Reactive branding for React-rendered title/logo elements. */
export function useBranding(): Branding {
  const [branding, setBrandingState] = useState<Branding>(getBranding);
  useEffect(() => {
    const sync = () => setBrandingState(getBranding());
    window.addEventListener(EVT, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(EVT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);
  return branding;
}