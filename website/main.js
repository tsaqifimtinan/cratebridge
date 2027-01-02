// The download URL. The same URL is written into the hrefs in index.html so the
// links work with JavaScript off: change both.
const DOWNLOAD_URL = "https://github.com/tsaqifimtinan/cratebridge/releases/latest/download/Cratebridge.dmg";

for (const link of document.querySelectorAll("[data-download]")) link.href = DOWNLOAD_URL;

// Latest version and size. On any failure the text in index.html stays.
fetch("/api/release")
  .then((res) => (res.ok ? res.json() : Promise.reject(res.status)))
  .then(({ version, size }) => {
    document.querySelector("[data-version]").textContent = ` / ${version}`;
    document.querySelector("[data-size]").textContent = `${Math.round(size / 1e6)} MB`;
  })
  .catch(() => {});
