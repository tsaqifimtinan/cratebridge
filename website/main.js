// The download URL. The same URL is written into the hrefs in index.html so the
// links work with JavaScript off: change both.
const DOWNLOAD_URL = "https://github.com/tsaqifimtinan/cratebridge/releases/latest/download/Cratebridge.dmg";

for (const link of document.querySelectorAll("[data-download]")) link.href = DOWNLOAD_URL;
