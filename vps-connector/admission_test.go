package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sync/atomic"
	"testing"
	"time"
)

// Released Hermes builds do not advertise runs_idempotency. The connector must still work and must
// never submit the same handoff twice.
func TestAdmitOnceWithoutHermesIdempotency(t *testing.T) {
	posts := 0
	fail := false
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch {
		case r.URL.Path == "/v1/capabilities":
			io.WriteString(w, `{"platform":"hermes-agent","features":{"run_submission":true,"run_status":true,"run_events_sse":true,"run_stop":true}}`)
		case r.Method == http.MethodPost && r.URL.Path == "/v1/runs":
			posts++
			if fail {
				w.WriteHeader(500)
				return
			}
			w.WriteHeader(202)
			io.WriteString(w, `{"run_id":"run_one","status":"running"}`)
		case r.Method == http.MethodGet && r.URL.Path == "/v1/runs/run_one":
			io.WriteString(w, `{"run_id":"run_one","status":"running"}`)
		default:
			w.WriteHeader(404)
		}
	}))
	defer server.Close()
	dir := t.TempDir()
	h := &hermes{base: server.URL, key: "k", client: server.Client(), ledger: filepath.Join(dir, "admissions.json")}
	ctx := context.Background()
	if err := h.probe(ctx); err != nil {
		t.Fatalf("probe must accept Hermes without runs_idempotency: %v", err)
	}
	if h.idempotent {
		t.Fatal("idempotency was not advertised")
	}
	job := func(key string) wire {
		return wire{Key: key, Job: &struct {
			Input string `json:"input"`
		}{Input: "task"}}
	}

	first, err := h.admit(ctx, job("ho_a:1"))
	if err != nil || first.ID != "run_one" || posts != 1 {
		t.Fatalf("first admission: %v %v posts=%d", first, err, posts)
	}
	// A redelivered job resumes the recorded run instead of submitting again, even after a restart.
	h2 := &hermes{base: server.URL, key: "k", client: server.Client(), ledger: h.ledger}
	again, err := h2.admit(ctx, job("ho_a:1"))
	if err != nil || again.ID != "run_one" || posts != 1 {
		t.Fatalf("redelivery resubmitted: %v %v posts=%d", again, err, posts)
	}

	// A server error can follow admission. It must never cause a second submission.
	fail = true
	if _, err := h.admit(ctx, job("ho_b:1")); !errors.Is(err, errAdmissionUncertain) {
		t.Fatalf("expected uncertain admission, got %v", err)
	}
	fail = false
	if _, err := h.admit(ctx, job("ho_b:1")); !errors.Is(err, errAdmissionUncertain) || posts != 2 {
		t.Fatalf("uncertain admission was resubmitted: %v posts=%d", err, posts)
	}

	// A submission whose outcome was lost (recorded but no run ID) is never sent again.
	entries, err := h.readLedger()
	if err != nil {
		t.Fatal(err)
	}
	entries["ho_c:1"] = admissionRecord{}
	if err := h.writeLedger(entries, "ho_c:1"); err != nil {
		t.Fatal(err)
	}
	if _, err := h.admit(ctx, job("ho_c:1")); !errors.Is(err, errAdmissionUncertain) || posts != 2 {
		t.Fatalf("uncertain admission was resubmitted: %v posts=%d", err, posts)
	}
}

func TestLegacyPostIsNotReplayedAfterDroppingAReusedConnection(t *testing.T) {
	var posts atomic.Int32
	warmed := make(chan string, 1)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodGet {
			warmed <- r.RemoteAddr
			io.WriteString(w, `{}`)
			return
		}
		if r.Header.Get("Idempotency-Key") != "" {
			t.Error("legacy POST sent an idempotency header")
		}
		if posts.Add(1) != 1 {
			io.WriteString(w, `{"run_id":"duplicate"}`)
			return
		}
		defer r.Body.Close()
		if n, err := io.Copy(io.Discard, r.Body); err != nil || n == 0 {
			t.Error("Hermes did not receive a complete submission")
		}
		if r.RemoteAddr != <-warmed {
			t.Error("POST did not reuse the warmed connection")
		}
		conn, _, err := w.(http.Hijacker).Hijack()
		if err != nil {
			t.Error(err)
			return
		}
		conn.Close()
	}))
	defer server.Close()
	h := &hermes{base: server.URL, client: server.Client(), ledger: filepath.Join(t.TempDir(), admissionLedger)}
	var response map[string]any
	if err := h.json(t.Context(), http.MethodGet, "/warm", nil, "", &response); err != nil {
		t.Fatal(err)
	}
	job := wire{Key: "ho_crash:1", Job: &struct {
		Input string `json:"input"`
	}{Input: "task"}}
	for range 2 {
		if _, err := h.admit(t.Context(), job); !errors.Is(err, errAdmissionUncertain) {
			t.Fatalf("expected uncertainty: %v", err)
		}
	}
	if count := posts.Load(); count != 1 {
		t.Fatalf("transport or redelivery sent %d POSTs", count)
	}
}

func TestAdmissionLedgerFailsClosedAndKeepsUnacknowledgedRuns(t *testing.T) {
	h := &hermes{ledger: filepath.Join(t.TempDir(), admissionLedger)}
	testJob := wire{Key: "blocked"}
	for _, data := range []string{`null`, `{"blocked":null}`, `{"blocked":"invalid/run"}`, `{"blocked":`} {
		if err := os.WriteFile(h.ledger, []byte(data), 0o600); err != nil {
			t.Fatal(err)
		}
		if _, err := h.admit(t.Context(), testJob); !errors.Is(err, errLedgerInvalid) {
			t.Fatalf("expected refusal for %s: %v", data, err)
		}
	}
	entries := make(map[string]admissionRecord)
	for index := range maxLedgerEntries {
		entries[fmt.Sprint(index)] = admissionRecord{}
	}
	entries["live"] = admissionRecord{ID: "run_live"}
	if err := h.writeLedger(entries, "live"); err != nil {
		t.Fatal(err)
	}
	saved, err := h.readLedger()
	if err != nil || saved["live"].ID != "run_live" || len(saved) != maxLedgerEntries+1 {
		t.Fatalf("lost tracked admission, %d entries: %v", len(saved), err)
	}
	now := time.Now().UTC()
	saved["oldest"] = admissionRecord{ID: "oldest", AcknowledgedAt: now.Add(-2 * time.Hour)}
	saved["newer"] = admissionRecord{AcknowledgedAt: now}
	saved["older"] = admissionRecord{AcknowledgedAt: now.Add(-time.Hour)}
	saved["0"] = admissionRecord{AcknowledgedAt: now.Add(-3 * time.Hour)}
	delete(saved, "1") // Leave room for the newest acknowledged entry.
	delete(saved, "2")
	if err := h.writeLedger(saved, "0"); err != nil {
		t.Fatal(err)
	}
	pruned, err := h.readLedger()
	if _, protected := pruned["0"]; !protected || len(pruned) != maxLedgerEntries {
		t.Fatalf("pruning removed the live key or retained excess entries: %v", err)
	}
	if _, kept := pruned["newer"]; !kept || pruned["live"].ID != "run_live" {
		t.Fatal("pruning lost the newest acknowledged record or an unresolved run")
	}
	for _, key := range []string{"oldest", "older"} {
		if _, kept := pruned[key]; kept {
			t.Fatalf("pruning retained %q", key)
		}
	}
}
