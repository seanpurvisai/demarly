package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

const unknownReason = "Hermes could not confirm the execution outcome. Resolve the unknown run in Hermes before retrying."

// outcomeGateway admits run_1, run_2 and so on. Each run reports `status` once `ended` is set, on the
// event stream only when `stream` is set.
type outcomeGateway struct {
	*httptest.Server
	status  string
	stream  bool
	ended   atomic.Bool
	submits atomic.Int32
	stops   atomic.Int32
}

func newOutcomeGateway(t *testing.T, status string, stream bool) *outcomeGateway {
	g := &outcomeGateway{status: status, stream: stream}
	g.Server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		id := strings.Split(strings.TrimPrefix(r.URL.Path, "/v1/runs/"), "/")[0]
		switch {
		case r.Method == http.MethodPost && r.URL.Path == "/v1/runs":
			w.WriteHeader(http.StatusAccepted)
			fmt.Fprintf(w, `{"run_id":"run_%d","status":"started"}`, g.submits.Add(1))
		case strings.HasSuffix(r.URL.Path, "/stop"):
			g.stops.Add(1)
		case strings.HasSuffix(r.URL.Path, "/events"):
			w.Header().Set("Content-Type", "text/event-stream")
			if g.stream && g.ended.Load() {
				fmt.Fprintf(w, "data: {\"event\":\"run.%s\",\"run_id\":\"%s\",\"seq\":0}\n\n", g.status, id)
			}
		case g.ended.Load():
			fmt.Fprintf(w, `{"run_id":"%s","status":"%s","error":"Remote detail."}`, id, g.status)
		default:
			fmt.Fprintf(w, `{"run_id":"%s","status":"running"}`, id)
		}
	}))
	t.Cleanup(g.Close)
	return g
}

func (g *outcomeGateway) hermes(t *testing.T) *hermes {
	return &hermes{base: g.URL, key: "test-key", client: g.Client(), stream: g.Client(),
		ledger: filepath.Join(t.TempDir(), admissionLedger)}
}

func outcomeJob(run string) wire {
	var job wire
	_ = json.Unmarshal([]byte(fmt.Sprintf(
		`{"type":"job","run_id":%q,"idempotency_key":"demarly:%s:1","job":{"input":"A task"}}`, run, run)), &job)
	return job
}

// Drive the session that the daemon uses until its current run reports a terminal event.
func collectOutcome(t *testing.T, s *session) wire {
	t.Helper()
	deadline := time.After(10 * time.Second)
	for {
		select {
		case event := <-s.events:
			collected, err := s.collect(event)
			if err != nil {
				t.Fatal(err)
			}
			if s.run.terminal {
				return collected
			}
		case <-deadline:
			t.Fatal("the run did not end")
		}
	}
}

func TestUncertainOutcomeEndsTheRunAndReleasesTheQueue(t *testing.T) {
	for status, reason := range map[string]string{
		"unknown":           unknownReason,
		"execution_unknown": unknownReason,
		"timed_out":         "Hermes reported that the run timed out. Remote detail.",
		"interrupted":       "Hermes reported that the run was interrupted. Remote detail.",
	} {
		for _, source := range []string{"event", "poll"} {
			t.Run(status+"/"+source, func(t *testing.T) {
				t.Parallel()
				g := newOutcomeGateway(t, status, source == "event")
				g.ended.Store(true)
				s := &session{hermes: g.hermes(t), events: make(chan wire, 64)}
				defer s.endRun()
				for i, run := range []string{"first", "second"} {
					s.handle(t.Context(), outcomeJob(run))
					if s.run == nil || s.run.id != run {
						t.Fatalf("the queue did not accept the %s job", run)
					}
					event := collectOutcome(t, s)
					if event.Event != "run.failed" || event.Data["error"] != reason || event.Data["settled"] != false {
						t.Fatalf("unexpected outcome: %s %v", event.Event, event.Data)
					}
					s.handle(t.Context(), wire{Type: "ack", Run: run, Seq: event.Seq})
					if s.run != nil {
						t.Fatal("an acknowledged outcome still holds the connector")
					}
					if g.submits.Load() != int32(i+1) || g.stops.Load() != 0 {
						t.Fatalf("submits %d, stops %d", g.submits.Load(), g.stops.Load())
					}
				}
			})
		}
	}
}

func TestStopIsNotSentAfterAnUncertainOutcome(t *testing.T) {
	for _, status := range []string{"unknown", "execution_unknown", "timed_out", "interrupted", "stopping"} {
		g := newOutcomeGateway(t, status, false)
		h := g.hermes(t)
		if err := h.stop(t.Context(), snapshot{ID: "run_1"}); err != nil || g.stops.Load() != 1 {
			t.Fatalf("a running execution must receive the stop: %v", err)
		}
		g.ended.Store(true)
		if err := h.stop(t.Context(), snapshot{ID: "run_1"}); err != nil || g.stops.Load() != 1 {
			t.Fatalf("%s: stop reached an ended run: %v", status, err)
		}
	}
}

func TestResumeReportsAnUncertainOutcomeWithoutResubmitting(t *testing.T) {
	g := newOutcomeGateway(t, "unknown", false)
	g.ended.Store(true)
	job := outcomeJob("resumed")
	job.Type, job.Job, job.Remote, job.Seq = "resume", nil, "run_1", 3
	var events []string
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	g.hermes(t).run(ctx, job, make(chan wire), func(name string, data map[string]any) {
		events = append(events, fmt.Sprint(name, " ", data["error"]))
	})
	if len(events) != 1 || events[0] != "run.failed "+unknownReason || g.submits.Load() != 0 || g.stops.Load() != 0 {
		t.Fatalf("events %v, submits %d, stops %d", events, g.submits.Load(), g.stops.Load())
	}
}
