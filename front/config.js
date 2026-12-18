// URL de l'API.
// - En local ou sur Render (front servi par l'API) : même origine, rien à régler.
// - Sur Vercel : remplacer l'URL ci-dessous par celle de l'API Render, ou passer ?api=https://... une fois.
window.API_URL_DEFAUT = "https://copilote-ateliers-michel-api-ze45.onrender.com";

(function () {
  const p = new URLSearchParams(location.search).get("api");
  let memo = null;
  try {
    if (p) localStorage.setItem("api_url", p);
    memo = localStorage.getItem("api_url");
  } catch (e) { /* stockage indisponible : on garde le défaut */ }
  const memeOrigine = location.port === "8000" || location.hostname.endsWith(".onrender.com");
  window.API_URL = (p || memo || (memeOrigine ? "" : window.API_URL_DEFAUT)).replace(/\/$/, "");
})();
