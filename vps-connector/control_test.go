package main

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"reflect"
	"sync"
	"testing"
	"time"
)

func TestControlMatchesTheExecutionThatHermesReports(t *testing.T) {
	const omitted = 0
	for _, tc := range []struct {
		name                            string
		admitted, status, prompt, reply int
		gate                            string
		delivered                       bool
	}{
		{"prompt only", omitted, omitted, 7, 7, "clarify", true},
		{"prompt only approval", omitted, omitted, 7, 7, "approval", true},
		{"status and prompt", 7, 7, 7, 7, "clarify", true},
		{"legacy approval", omitted, omitted, omitted, omitted, "approval", true},
		{"clarify without an execution", omitted, omitted, omitted, omitted, "clarify", false},
		{"stale reply", omitted, omitted, 7, 6, "clarify", false},
		{"newer prompt", omitted, omitted, 8, 7, "clarify", false},
		{"reply without an execution", omitted, omitted, 7, omitted, "approval", false},
		{"status moved on", omitted, 8, 7, 7, "clarify", false},
		{"admitted execution changed", 7, 8, 8, 8, "clarify", false},
		{"admitted execution no longer reported", 7, omitted, 7, 7, "clarify", false},
		{"status without a prompt execution", 7, 7, omitted, 7, "clarify", false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var bodies []map[string]any
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method == http.MethodPost {
					var body map[string]any
					_ = json.NewDecoder(r.Body).Decode(&body)
					bodies = append(bodies, body)
					return
				}
				state := map[string]any{"run_id": "run_one", "status": "running"}
				prompt := map[string]any{"kind": tc.gate, "prompt_id": "prompt"}
				if tc.status != omitted {
					state["execution_generation"] = tc.status
				}
				if tc.prompt != omitted {
					prompt["execution_generation"] = tc.prompt
				}
				state["pending_controls"] = []any{prompt}
				_ = json.NewEncoder(w).Encode(state)
			}))
			defer server.Close()
			h := &hermes{base: server.URL, client: server.Client()}
			command := wire{gateKey: gateKey{tc.gate, "prompt", tc.reply}}
			want := map[string]any{"request_id": "prompt"}
			if tc.gate == "clarify" {
				command.Answer, want["answer"] = "blue", "blue"
			} else {
				command.Choice, want["choice"] = "once", "once"
			}
			if tc.reply != omitted {
				want["execution_generation"] = float64(tc.reply)
			}
			got := h.control(t.Context(), snapshot{ID: "run_one", Generation: tc.admitted}, command)
			if got != tc.delivered || len(bodies) != map[bool]int{true: 1}[tc.delivered] {
				t.Fatalf("delivered %v with %v", got, bodies)
			}
			if tc.delivered && !reflect.DeepEqual(bodies[0], want) {
				t.Fatalf("got %v, want %v", bodies[0], want)
			}
		})
	}
}

// The connector asks, receives the owner's reply and finishes, while only the prompt names the execution.
func TestAnswerReachesAPromptThatAloneNamesTheExecution(t *testing.T) {
	var mu sync.Mutex
	answer, stops := "", 0
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		switch r.Method + " " + r.URL.Path {
		case "POST /v1/runs":
			w.WriteHeader(http.StatusAccepted)
			fmt.Fprint(w, `{"run_id":"run_one","status":"started"}`)
		case "GET /v1/runs/run_one/events":
			w.Header().Set("Content-Type", "text/event-stream")
			fmt.Fprint(w, `data: {"event":"clarify.request","run_id":"run_one","seq":0,"kind":"clarify",`+
				`"prompt_id":"prompt","execution_generation":7,"question":"Which color?"}`+"\n\n")
		case "GET /v1/runs/run_one":
			if answer != "" {
				fmt.Fprintf(w, `{"run_id":"run_one","status":"completed","output":%q}`, answer)
				return
			}
			fmt.Fprint(w, `{"run_id":"run_one","status":"running","pending_controls":[{"kind":"clarify",
"prompt_id":"prompt","execution_generation":7,"question":"Which color?"}]}`)
		case "POST /v1/runs/run_one/clarify":
			var body struct {
				Request    string `json:"request_id"`
				Generation int    `json:"execution_generation"`
				Answer     string `json:"answer"`
			}
			if json.NewDecoder(r.Body).Decode(&body) != nil || body.Request != "prompt" || body.Generation != 7 {
				w.WriteHeader(http.StatusConflict)
				return
			}
			answer = body.Answer
		default:
			stops++
		}
	}))
	defer server.Close()
	s := &session{events: make(chan wire, 64), hermes: &hermes{base: server.URL, client: server.Client(),
		stream: server.Client(), ledger: filepath.Join(t.TempDir(), admissionLedger)}}
	defer s.endRun()
	var job wire
	if err := json.Unmarshal([]byte(`{"type":"job","run_id":"handoff","idempotency_key":"demarly:handoff:1",
"job":{"input":"A task"}}`), &job); err != nil {
		t.Fatal(err)
	}
	s.handle(t.Context(), job)
	deadline := time.After(10 * time.Second)
	var names []string
	for !s.run.terminal {
		select {
		case event := <-s.events:
			if _, err := s.collect(event); err != nil {
				t.Fatal(err)
			}
			names = append(names, event.Event)
			if event.Event == "gate.requested" {
				reply := wire{Type: "control", Run: "handoff", Answer: "stale"}
				reply.gateKey = gateKey{"clarify", "prompt", 6}
				s.handle(t.Context(), reply)
				reply.Answer, reply.Generation = "blue", event.Data["generation"].(int)
				s.handle(t.Context(), reply)
			}
			if event.Event == "run.completed" && event.Data["output"] != "blue" {
				t.Fatalf("Hermes received %v", event.Data["output"])
			}
		case <-deadline:
			t.Fatalf("the answer was not delivered: %v", names)
		}
	}
	mu.Lock()
	defer mu.Unlock()
	if want := []string{"run.started", "gate.requested", "gate.settled", "run.completed"}; !reflect.DeepEqual(names, want) || stops != 0 {
		t.Fatalf("got %v, want %v, stops %d", names, want, stops)
	}
}
