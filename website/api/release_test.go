package handler

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestHandler(t *testing.T) {
	const ok = `{"tag_name":"v1.0.0","published_at":"2026-12-30T10:54:34Z","assets":[
		{"name":"Cratebridge.dmg.sha256","size":82,"download_count":1,"browser_download_url":"sha"},
		{"name":"Cratebridge.dmg","size":17101958,"download_count":6,"browser_download_url":"dmg"}]}`
	const noDMG = `{"tag_name":"v1.0.0","assets":[{"name":"Cratebridge.dmg.sha256"}]}`

	for _, tc := range []struct {
		name   string
		status int
		body   string
		delay  time.Duration
		want   int
	}{
		{"success", 200, ok, 0, 200},
		{"no DMG asset", 200, noDMG, 0, 502},
		{"forbidden", 403, `{}`, 0, 502},
		{"rate limited", 429, `{}`, 0, 502},
		{"timeout", 200, ok, 200 * time.Millisecond, 502},
	} {
		t.Run(tc.name, func(t *testing.T) {
			github := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				time.Sleep(tc.delay)
				w.WriteHeader(tc.status)
				w.Write([]byte(tc.body))
			}))
			defer github.Close()
			oldURL, oldClient := latestURL, client
			defer func() { latestURL, client = oldURL, oldClient }()
			latestURL, client = github.URL, &http.Client{Timeout: 50 * time.Millisecond}

			rec := httptest.NewRecorder()
			Handler(rec, httptest.NewRequest("GET", "/api/release", nil))

			if rec.Code != tc.want {
				t.Fatalf("status = %d, want %d: %s", rec.Code, tc.want, rec.Body)
			}
			cache := rec.Header().Get("Cache-Control")
			if tc.want != 200 {
				if cache != "no-store" {
					t.Errorf("error Cache-Control = %q", cache)
				}
				return
			}
			if !strings.Contains(cache, "s-maxage=3600") {
				t.Errorf("Cache-Control = %q", cache)
			}
			want := `{"version":"v1.0.0","published_at":"2026-12-30T10:54:34Z","size":17101958,"download_count":6,"url":"dmg"}` + "\n"
			if got := rec.Body.String(); got != want {
				t.Errorf("body = %s", got)
			}
		})
	}
}

func TestRejectedBeforeGitHub(t *testing.T) {
	calls := 0
	github := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { calls++ }))
	defer github.Close()
	oldURL := latestURL
	defer func() { latestURL = oldURL }()
	latestURL = github.URL

	for _, tc := range []struct {
		method, target string
		want           int
	}{
		{"GET", "/api/release?x=1", 400},
		{"GET", "/api/release?", 400},
		{"POST", "/api/release", 405},
		{"HEAD", "/api/release", 405},
		{"DELETE", "/api/release?x=1", 405},
	} {
		rec := httptest.NewRecorder()
		Handler(rec, httptest.NewRequest(tc.method, tc.target, nil))
		if rec.Code != tc.want {
			t.Errorf("%s %s = %d, want %d", tc.method, tc.target, rec.Code, tc.want)
		}
		if cache := rec.Header().Get("Cache-Control"); cache != "no-store" {
			t.Errorf("%s %s Cache-Control = %q", tc.method, tc.target, cache)
		}
		if tc.want == 405 && rec.Header().Get("Allow") != "GET" {
			t.Errorf("%s %s Allow = %q", tc.method, tc.target, rec.Header().Get("Allow"))
		}
	}
	if calls != 0 {
		t.Errorf("GitHub was called %d times", calls)
	}
}

// On Vercel, RequestURI is the bare path even when the caller sent a query
// string; only URL.RawQuery carries it. Seen in preview logs.
func TestVercelRequestShape(t *testing.T) {
	github := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"assets":[{"name":"Cratebridge.dmg"}]}`))
	}))
	defer github.Close()
	oldURL := latestURL
	defer func() { latestURL = oldURL }()
	latestURL = github.URL

	for query, want := range map[string]int{"": 200, "x=1": 400} {
		req := httptest.NewRequest("GET", "/api/release", nil)
		req.URL.RawQuery = query
		rec := httptest.NewRecorder()
		Handler(rec, req)
		if rec.Code != want {
			t.Errorf("RawQuery %q = %d, want %d", query, rec.Code, want)
		}
	}
}
