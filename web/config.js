// Runtime configuration for the cheapchop PWA. This file contains no secrets.
//
// Same-origin (default): leave apiBase as "". The PWA calls /v1/* on the server
// that delivered it, which is how `cheapchop serve` and the Dockerfile run it.
//
// Separate static hosting (for example Cloudflare Pages / Netlify / GitHub Pages):
// set apiBase to your API origin, add that static origin to CHEAPCHOP_CORS_ORIGINS
// on the API, and serve this directory as-is. Never put an API token here; the
// public PWA does not accept token entry (production injects it server-side).
window.CHEAPCHOP_CONFIG = {
  apiBase: ""
};
