// Package handler serves GET /api/release: the latest Cratebridge release.
package handler

import (
	"encoding/json"
	"fmt"
	"log"
	"maps"
	"net/http"
	"slices"
	"time"
)

// Variables so the test can point them at a fake GitHub.
var (
	latestURL = "https://api.github.com/repos/tsaqifimtinan/cratebridge/releases/latest"
	client    = &http.Client{Timeout: 5 * time.Second}
)

const dmgName = "Cratebridge.dmg"

type release struct {
	Version       string `json:"version"`
	PublishedAt   string `json:"published_at"`
	Size          int64  `json:"size"`
	DownloadCount int    `json:"download_count"`
	URL           string `json:"url"`
}

func fetch() (release, error) {
	resp, err := client.Get(latestURL)
	if err != nil {
		return release{}, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return release{}, fmt.Errorf("github: %s", resp.Status)
	}

	var gh struct {
		TagName     string `json:"tag_name"`
		PublishedAt string `json:"published_at"`
		Assets      []struct {
			Name          string `json:"name"`
			Size          int64  `json:"size"`
			DownloadCount int    `json:"download_count"`
			URL           string `json:"browser_download_url"`
		} `json:"assets"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&gh); err != nil {
		return release{}, err
	}
	for _, a := range gh.Assets {
		if a.Name == dmgName {
			return release{gh.TagName, gh.PublishedAt, a.Size, a.DownloadCount, a.URL}, nil
		}
	}
	return release{}, fmt.Errorf("release %s has no %s", gh.TagName, dmgName)
}

func fail(w http.ResponseWriter, status int, msg string) {
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	fmt.Fprintf(w, "{\"error\":%q}\n", msg)
}

// Handler is the Vercel Function entry point.
func Handler(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "application/json")
	// Both checks come before GitHub: a query string would skip the edge cache
	// and let anyone spend our rate limit.
	if r.Method != http.MethodGet {
		w.Header().Set("Allow", http.MethodGet)
		fail(w, http.StatusMethodNotAllowed, "method not allowed")
		return
	}
	if r.URL.RawQuery != "" || r.URL.ForceQuery {
		// Names only: values can be tokens.
		log.Printf("rejected query parameters: %q", slices.Collect(maps.Keys(r.URL.Query())))
		fail(w, http.StatusBadRequest, "query string not allowed")
		return
	}
	rel, err := fetch()
	if err != nil {
		log.Print(err)
		fail(w, http.StatusBadGateway, "release info unavailable")
		return
	}
	// s-maxage: Vercel's edge keeps it for an hour, browsers revalidate.
	w.Header().Set("Cache-Control", "public, max-age=0, s-maxage=3600")
	json.NewEncoder(w).Encode(rel)
}
