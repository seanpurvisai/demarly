package main

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

func TestOriginAndWakeRequireExpectedNetwork(t *testing.T) {
	for _, raw := range []string{"http://example.org", "https://name:secret@example.org", "https://example.org/path"} {
		if _, err := validateOrigin(raw, false); err == nil {
			t.Fatalf("accepted origin %s", raw)
		}
	}
	if got, err := validateOrigin("https://example.org/", false); err != nil || got != "https://example.org" {
		t.Fatalf("expected valid HTTPS origin, got %q, %v", got, err)
	}
	if validateWake("http://localhost.example.org:8643/wake", "") == nil ||
		validateWake("http://127.0.0.1:8643/wake", "") != nil {
		t.Fatal("mailbox must use an explicit loopback IP")
	}
}

func TestHermesConfigInstallRepeatAndRestoreOwnedEntries(t *testing.T) {
	home := t.TempDir()
	state := t.TempDir()
	c := config{HermesHome: home}
	yamlPath := filepath.Join(home, "config.yaml")
	envPath := filepath.Join(home, ".env")
	baseline := "mcp_servers:\n  other:\n    command: keep-me\n  demarly:\n    command: old-value\ngateway:\n  api_server:\n    enabled: false\n"
	if err := os.WriteFile(yamlPath, []byte(baseline), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(envPath, []byte("API_SERVER_KEY=private\nOTHER=keep-me\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := applyHermes(c, state, false); err != nil {
		t.Fatal(err)
	}
	installed, _ := os.ReadFile(yamlPath)
	if strings.Contains(string(installed), "private") || !strings.Contains(string(installed), "mcp-stdio") {
		t.Fatalf("unexpected MCP config: %s", installed)
	}
	if err := applyHermes(c, state, false); err != nil {
		t.Fatal(err)
	}
	repeated, _ := os.ReadFile(yamlPath)
	if string(installed) != string(repeated) {
		t.Fatal("repeated setup rewrote the active config")
	}
	if err := os.WriteFile(yamlPath, []byte(strings.ReplaceAll(string(repeated), "keep-me", "owner-update")), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := applyHermes(c, state, true); err != nil {
		t.Fatal(err)
	}
	restored, _ := os.ReadFile(yamlPath)
	if !strings.Contains(string(restored), "old-value") || !strings.Contains(string(restored), "owner-update") ||
		!strings.Contains(string(restored), "enabled: true") {
		t.Fatalf("expected the original MCP entry, latest unrelated edits and the Runs API left on: %s", restored)
	}
	env, _ := os.ReadFile(envPath)
	if !strings.HasPrefix(string(env), "API_SERVER_KEY=private\nOTHER=keep-me\n") ||
		!strings.Contains(string(env), "API_SERVER_ENABLED=true") {
		t.Fatalf("uninstall must keep the Runs API key and settings: %q", env)
	}
}

func TestHermesAdmissionControlsAndStopUseExactExecution(t *testing.T) {
	var posts []string
	var controls []map[string]any
	var keys []string
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer test-key" {
			t.Error("missing local authentication")
		}
		switch {
		case r.URL.Path == "/v1/capabilities":
			io.WriteString(w, `{"platform":"hermes-agent","features":{"run_submission":true,"run_status":true,
"run_events_sse":true,"run_stop":true,"runs_idempotency":{"supported":true,"durable":true}}}`)
		case r.Method == "GET":
			io.WriteString(w, `{"run_id":"run_one","admission_id":"admission","execution_generation":7,"status":"waiting_for_approval",
"approval":{"request_id":"legacy","execution_generation":7},
"pending_controls":[{"kind":"clarify","prompt_id":"question","execution_generation":7},
{"kind":"approval","prompt_id":"permission","execution_generation":7}]}`)
		default:
			posts = append(posts, r.URL.Path)
			if r.URL.Path == "/v1/runs" {
				keys = append(keys, r.Header.Get("Idempotency-Key"))
				body, _ := io.ReadAll(r.Body)
				var message map[string]string
				if json.Unmarshal(body, &message) != nil || message["instructions"] != hermesInstructions {
					t.Error("canonical Hermes instructions missing")
				}
				if len(keys) == 1 {
					w.WriteHeader(503)
				} else {
					w.WriteHeader(202)
					io.WriteString(w, `{"run_id":"run_one","admission_id":"admission","execution_generation":7}`)
				}
			} else if strings.HasSuffix(r.URL.Path, "/stop") {
				if raw, _ := io.ReadAll(r.Body); len(raw) != 0 {
					t.Error("stop must use an empty body")
				}
			} else {
				var body map[string]any
				if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
					t.Error(err)
				}
				controls = append(controls, body)
			}
		}
	}))
	defer server.Close()
	h := &hermes{base: server.URL, key: "test-key", client: server.Client(),
		ledger: filepath.Join(t.TempDir(), admissionLedger)}
	ctx := context.Background()
	if err := h.probe(ctx); err != nil {
		t.Fatal(err)
	}
	j := wire{Key: "demarly:ho_test:1", Job: &struct {
		Input string `json:"input"`
	}{Input: "A task"}}
	admitted, err := h.admit(ctx, j)
	if err != nil || !reflect.DeepEqual(keys, []string{j.Key, j.Key}) {
		t.Fatalf("admission did not reuse the key: %v", err)
	}
	if h.control(ctx, admitted, wire{gateKey: gateKey{"clarify", "question", 6}, Answer: "stale"}) ||
		h.control(ctx, admitted, wire{gateKey: gateKey{"approval", "another", 7}, Choice: "once"}) {
		t.Fatal("stale control reached Hermes")
	}
	if !h.control(ctx, admitted, wire{gateKey: gateKey{"clarify", "question", 7}, Answer: "answer"}) ||
		!h.control(ctx, admitted, wire{gateKey: gateKey{"approval", "permission", 7}, Choice: "deny"}) ||
		!h.control(ctx, admitted, wire{gateKey: gateKey{"approval", "legacy", 7}, Choice: "once"}) {
		t.Fatal("valid control failed")
	}
	if len(controls) != 3 || controls[0]["answer"] != "answer" || controls[1]["choice"] != "deny" ||
		controls[2]["request_id"] != "legacy" || controls[2]["choice"] != "once" ||
		controls[0]["execution_generation"] != float64(7) || controls[1]["request_id"] != "permission" {
		t.Fatal("wrong canonical control body")
	}
	stale := admitted
	stale.Generation = 8
	if h.stop(ctx, stale) == nil || h.stop(ctx, admitted) != nil ||
		!reflect.DeepEqual(posts, []string{"/v1/runs", "/v1/runs", "/v1/runs/run_one/clarify",
			"/v1/runs/run_one/approval", "/v1/runs/run_one/approval", "/v1/runs/run_one/stop"}) {
		t.Fatal("stop did not fence the wrong execution")
	}
}

func TestHermesStreamResumesAndBoundsMultilineEvents(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Last-Event-ID") != "7" {
			t.Error("missing resume cursor")
		}
		// Each line fits the scanner, but the last event exceeds the 1 MiB limit.
		padding := strings.Repeat(" ", 1<<19)
		io.WriteString(w, strings.Join([]string{
			": heartbeat", "", "data: malformed", "",
			`data: {"run_id":"other","seq":99}`, "",
			`data: {"run_id":"one","seq":7}`, "",
			`data: {"run_id":"one",`, `data:"seq":8,"delta":"first"}`, "",
			`data: {"run_id":"one","seq":9,"delta":"second"}`, "",
			`data: {"run_id":"one",` + padding, "data: " + padding + `"seq":10}`, "", "",
		}, "\r\n"))
	}))
	defer server.Close()
	h := hermes{base: server.URL, stream: server.Client()}
	last, out := int64(7), make(chan hermesEvent, 8)
	h.streamOnce(t.Context(), "one", &last, out)
	if last != 9 || len(out) != 2 || (<-out).Delta != "first" || (<-out).Delta != "second" {
		t.Fatalf("expected exactly the two fresh events through cursor 9, got cursor %d", last)
	}
}

func TestOutboxCommitsInOrderAndIgnoresForeignAcks(t *testing.T) {
	s := session{run: &localRun{id: "current"}}
	for _, kind := range []string{"run.started", "message.delta", "run.completed"} {
		if _, err := s.collect(wire{Type: "event", Run: "current", Event: kind}); err != nil {
			t.Fatal(err)
		}
	}
	ctx := context.Background()
	s.handle(ctx, wire{Type: "ack", Run: "foreign", Seq: 2})
	s.handle(ctx, wire{Type: "ack", Run: "current", Seq: 4})
	if len(s.run.outbox) != 3 || !s.run.terminal {
		t.Fatal("unexpected ack removed buffered events")
	}
	s.handle(ctx, wire{Type: "ack", Run: "current", Seq: 2})
	if len(s.run.outbox) != 1 || s.run.outbox[0].Seq != 3 {
		t.Fatal("unacknowledged terminal event must replay")
	}
}

func TestMailboxWakeCarriesStableCorrelation(t *testing.T) {
	var calls int
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls++
		if r.Header.Get("Idempotency-Key") != "ho_test:2" || r.Header.Get("Authorization") != "Bearer test-key" {
			t.Error("missing local wake identity")
		}
		w.WriteHeader(http.StatusAccepted)
	}))
	defer server.Close()
	key := filepath.Join(t.TempDir(), "wake-key")
	if err := os.WriteFile(key, []byte("test-key"), 0o600); err != nil {
		t.Fatal(err)
	}
	payload := []byte(`{"correlation":"ho_test:2","agent":"agt_test","handoff":"ho_test"}`)
	if err := wakeMailbox(context.Background(), config{WakeURL: server.URL, WakeKeyFile: key}, server.Client(), payload); err != nil {
		t.Fatal(err)
	}
	if calls != 1 {
		t.Fatalf("expected a single local wake, got %d", calls)
	}
}
