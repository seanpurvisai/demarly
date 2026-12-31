package main

import (
	"bufio"
	"bytes"
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
)

var runID = regexp.MustCompile(`^[a-zA-Z0-9_-]{1,200}$`)

type hermes struct {
	base       string
	key        string
	durable    bool
	idempotent bool
	ledger     string // Private admission records keyed by the Demarly job's idempotency key.
	secret     []string
	client     *http.Client
	stream     *http.Client
}

type snapshot struct {
	ID         string          `json:"run_id"`
	Admission  string          `json:"admission_id"`
	Generation int             `json:"execution_generation"`
	Status     string          `json:"status"`
	Output     string          `json:"output"`
	Error      json.RawMessage `json:"error"`
	Usage      map[string]any  `json:"usage"`
	Runtime    map[string]any  `json:"runtime"`
	Pending    []hermesEvent   `json:"pending_controls"`
	Approval   *hermesEvent    `json:"approval"`
}

type hermesEvent struct {
	Event       string          `json:"event"`
	Kind        string          `json:"kind"`
	Run         string          `json:"run_id"`
	Prompt      string          `json:"prompt_id"`
	Request     string          `json:"request_id"`
	Generation  int             `json:"execution_generation"`
	Question    string          `json:"question"`
	Description string          `json:"description"`
	Command     string          `json:"command"`
	Tool        string          `json:"tool"`
	ToolName    string          `json:"tool_name"`
	ToolCall    string          `json:"tool_call_id"`
	Preview     string          `json:"preview"`
	Delta       string          `json:"delta"`
	Seq         *int64          `json:"seq"`
	ToolError   json.RawMessage `json:"error"`
}

type gateKey struct {
	Gate       string `json:"gate"`
	Request    string `json:"request_id"`
	Generation int    `json:"generation"`
}

func (e hermesEvent) gate() gateKey {
	kind, _, _ := strings.Cut(e.Event, ".")
	return gateKey{cmp.Or(e.Kind, kind), cmp.Or(e.Prompt, e.Request), e.Generation}
}

// Older gateways expose a pending approval separately from pending_controls.
func (s *snapshot) controls() []hermesEvent {
	if s.Approval == nil || s.Status != "waiting_for_approval" {
		return s.Pending
	}
	legacy := *s.Approval
	legacy.Kind = "approval"
	return append(s.Pending, legacy)
}

func newHermes(c config) *hermes {
	env, _ := os.ReadFile(filepath.Join(c.HermesHome, ".env"))
	key := envValues(env)["API_SERVER_KEY"]
	if key == "" {
		key = os.Getenv("API_SERVER_KEY")
	}
	return &hermes{base: fallbackHermes, key: key, secret: []string{key, c.MCP, c.Socket},
		client: client(8 * time.Second), stream: client(65 * time.Second)}
}

func (h *hermes) sanitize(value string) string {
	for _, secret := range h.secret {
		if secret != "" {
			value = strings.ReplaceAll(value, secret, "[redacted]")
		}
	}
	return strings.ToValidUTF8(value[:min(len(value), 20000)], "")
}

func (h *hermes) request(ctx context.Context, method, path string, body []byte) (*http.Request, error) {
	req, err := http.NewRequestWithContext(ctx, method, h.base+path, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Authorization", "Bearer "+h.key)
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	return req, nil
}

type httpFailure int

func (e httpFailure) Error() string { return fmt.Sprintf("Hermes returned HTTP %d", int(e)) }

func (h *hermes) json(ctx context.Context, method, path string, body []byte, key string, dest any) error {
	req, err := h.request(ctx, method, path, body)
	if err != nil {
		return err
	}
	if key != "" {
		req.Header.Set("Idempotency-Key", key)
	}
	if method == http.MethodPost && path == "/v1/runs" && !h.durable {
		// Hermes may execute the request even if the connection dies before headers.
		req.GetBody = nil
	}
	resp, err := h.client.Do(req)
	if err != nil {
		return errors.New("Hermes loopback request failed")
	}
	defer resp.Body.Close()
	if resp.StatusCode >= 300 {
		return httpFailure(resp.StatusCode)
	}
	if dest != nil {
		return json.NewDecoder(io.LimitReader(resp.Body, 1<<20)).Decode(dest)
	}
	return nil
}

func (h *hermes) probe(ctx context.Context) error {
	if h.key == "" {
		return errors.New("Hermes requires an API_SERVER_KEY in its active profile")
	}
	var capabilities struct {
		Platform string                     `json:"platform"`
		Features map[string]json.RawMessage `json:"features"`
	}
	if err := h.json(ctx, http.MethodGet, "/v1/capabilities", nil, "", &capabilities); err != nil {
		return err
	}
	if capabilities.Platform != "hermes-agent" {
		return errors.New("the loopback listener did not identify as Hermes")
	}
	for _, key := range []string{"run_submission", "run_status", "run_events_sse", "run_stop"} {
		if string(capabilities.Features[key]) != "true" {
			return fmt.Errorf("Hermes does not advertise %s", key)
		}
	}
	var idempotency struct {
		Supported bool `json:"supported"`
		Durable   bool `json:"durable"`
	}
	// Only use a retry when Hermes advertises durable deduplication.
	if json.Unmarshal(capabilities.Features["runs_idempotency"], &idempotency) == nil && idempotency.Supported {
		h.idempotent = true
		h.durable = idempotency.Durable
	}
	return nil
}

func (h *hermes) status(ctx context.Context, id string) (snapshot, error) {
	var state snapshot
	err := h.json(ctx, http.MethodGet, "/v1/runs/"+id, nil, "", &state)
	if err == nil && state.ID != id {
		err = errors.New("Hermes returned a different run ID")
	}
	return state, err
}

func sameExecution(original, current snapshot) bool {
	return original.ID == current.ID && (original.Admission == "" || original.Admission == current.Admission) &&
		(original.Generation == 0 || original.Generation == current.Generation)
}

func (h *hermes) stop(ctx context.Context, original snapshot) error {
	current, err := h.status(ctx, original.ID)
	if err != nil {
		return err
	}
	if !sameExecution(original, current) {
		return errors.New("Hermes execution changed")
	}
	if terminalName(current.Status) != "" || current.Status == "stopping" {
		return nil
	}
	return h.json(ctx, http.MethodPost, "/v1/runs/"+original.ID+"/stop", nil, "", nil)
}

func (h *hermes) control(ctx context.Context, original snapshot, command wire) bool {
	current, err := h.status(ctx, original.ID)
	// Hermes may identify the execution only on the pending prompt, which is matched exactly below.
	if err != nil || !sameExecution(original, current) ||
		(current.Generation != 0 && current.Generation != command.Generation) {
		return false
	}
	for _, prompt := range current.controls() {
		if prompt.gate() != command.gateKey {
			continue
		}
		data := map[string]any{"request_id": command.Request}
		if command.Generation > 0 {
			data["execution_generation"] = command.Generation
		}
		if command.Gate == "approval" && (command.Choice == "once" || command.Choice == "deny") {
			data["choice"] = command.Choice
		} else if command.Gate == "clarify" && command.Generation > 0 && command.Answer != "" {
			data["answer"] = command.Answer
		} else {
			return false
		}
		body, _ := json.Marshal(data)
		return h.json(ctx, http.MethodPost, "/v1/runs/"+original.ID+"/"+command.Gate, body, "", nil) == nil
	}
	return false
}

func (h *hermes) events(ctx context.Context, id string, last int64, out chan<- hermesEvent) {
	defer close(out)
	for ctx.Err() == nil {
		h.streamOnce(ctx, id, &last, out)
		select {
		case <-ctx.Done():
		case <-time.After(time.Second):
		}
	}
}

func (h *hermes) streamOnce(ctx context.Context, id string, last *int64, out chan<- hermesEvent) {
	req, err := h.request(ctx, http.MethodGet, "/v1/runs/"+id+"/events", nil)
	if err != nil {
		return
	}
	req.Header.Set("Accept", "text/event-stream")
	if *last >= 0 {
		req.Header.Set("Last-Event-ID", strconv.FormatInt(*last, 10))
	}
	resp, err := h.stream.Do(req)
	if err != nil {
		return
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return
	}
	const maxEvent = 1 << 20
	scanner := bufio.NewScanner(resp.Body)
	scanner.Buffer(make([]byte, 4096), maxEvent)
	var data bytes.Buffer
	for scanner.Scan() {
		line := scanner.Bytes()
		if part, ok := bytes.CutPrefix(line, []byte("data:")); ok {
			part = bytes.TrimPrefix(part, []byte(" "))
			if data.Len()+len(part) >= maxEvent { // Leave room for the SSE newline.
				return
			}
			data.Write(part)
			data.WriteByte('\n')
		}
		if len(line) != 0 || data.Len() == 0 {
			continue
		}
		var event hermesEvent
		valid := json.Unmarshal(data.Bytes(), &event) == nil && event.Run == id && event.Seq != nil && *event.Seq > *last
		data.Reset()
		if valid {
			select {
			case out <- event:
				*last = *event.Seq
			case <-ctx.Done():
				return
			}
		}
	}
}

func terminalName(state string) string {
	switch state {
	case "completed", "failed", "cancelled":
		return "run." + state
	case "interrupted", "unknown", "execution_unknown", "timed_out":
		return "run.failed"
	default:
		return ""
	}
}

// Keep these reasons the same as the runs_http adapter's.
func outcomeError(status, detail string) string {
	switch status {
	case "unknown", "execution_unknown":
		return "Hermes could not confirm the execution outcome. Resolve the unknown run in Hermes before retrying."
	case "interrupted":
		return strings.TrimSpace("Hermes reported that the run was interrupted. " + detail)
	case "timed_out":
		return strings.TrimSpace("Hermes reported that the run timed out. " + detail)
	default:
		return detail
	}
}

func (h *hermes) run(ctx context.Context, job wire, commands <-chan wire, emit func(string, map[string]any)) {
	// A bounded admission gets a chance to return its run ID even if the socket is fenced mid-request.
	admitting, cancel := context.WithTimeout(context.WithoutCancel(ctx), 16*time.Second)
	original, err := h.admit(admitting, job)
	cancel()
	if err != nil {
		emit("run.failed", map[string]any{"error": err.Error()})
		return
	}
	ended := false
	defer func() {
		if !ended {
			stopping, cancel := context.WithTimeout(context.Background(), 10*time.Second)
			defer cancel()
			_ = h.stop(stopping, original)
		}
	}()
	if job.Seq == 0 {
		emit("run.started", map[string]any{"remote_id": original.ID, "hermes_seq": -1})
	}
	reading, stopStream := context.WithCancel(ctx)
	defer stopStream()
	var events <-chan hermesEvent
	resumed := job.Type == "resume" && job.Seq > 0
	// Older connector builds did not record an SSE cursor. Use status in that case.
	if !resumed || job.HermesSeq != nil {
		last := int64(-1)
		if job.HermesSeq != nil {
			last = *job.HermesSeq
		}
		stream := make(chan hermesEvent, 32)
		events = stream
		go h.events(reading, original.ID, last, stream)
	}
	timer := time.NewTicker(2 * time.Second)
	defer timer.Stop()
	seen := make(map[gateKey]bool)
	if job.Request != "" {
		seen[job.gateKey] = false
	}
	stopped := false
	apply := func(state snapshot) bool {
		if !sameExecution(original, state) {
			emit("run.failed", map[string]any{"error": "Hermes execution identity changed."})
			return true
		}
		if original.Admission == "" {
			original.Admission = state.Admission
		}
		if original.Generation == 0 {
			original.Generation = state.Generation
		}
		if name := terminalName(state.Status); name != "" {
			ended = true
			// An uncertain outcome ends this attempt, but does not confirm a requested stop.
			settled := state.Status == "completed" || state.Status == "failed" || state.Status == "cancelled"
			var detail string
			_ = json.Unmarshal(state.Error, &detail)
			runtime := make(map[string]string)
			for _, key := range []string{"provider", "model"} {
				if value, ok := state.Runtime[key].(string); ok {
					runtime[key] = h.sanitize(value)
				}
			}
			emit(name, map[string]any{"output": h.sanitize(state.Output), "error": h.sanitize(outcomeError(state.Status, detail)),
				"usage": state.Usage, "runtime": runtime, "settled": settled})
			return true
		}
		pending := state.controls()
		if resumed {
			for key, resolved := range seen {
				if !resolved && !slices.ContainsFunc(pending, func(prompt hermesEvent) bool { return prompt.gate() == key }) {
					settleGate(key, seen, emit)
				}
			}
		}
		for _, prompt := range pending {
			h.forwardGate(prompt, seen, emit)
		}
		return false
	}
	finish := func() bool {
		state, err := h.status(ctx, original.ID)
		if missingRun(err) {
			emit("run.failed", map[string]any{"error": "Hermes no longer has the recorded run."})
			return true
		}
		return err == nil && apply(state)
	}
	if apply(original) {
		return
	}
	for {
		select {
		case <-ctx.Done():
			return
		case command := <-commands:
			if command.Type == "stop" && !stopped {
				stopped = h.stop(ctx, original) == nil
			} else if command.Type == "control" && !seen[command.gateKey] && h.control(ctx, original, command) {
				settleGate(command.gateKey, seen, emit)
			}
		case event, ok := <-events:
			if !ok {
				return
			}
			if strings.HasPrefix(event.Event, "run.") && terminalName(strings.TrimPrefix(event.Event, "run.")) != "" {
				if finish() {
					return
				}
			} else if !resumed || (!strings.HasPrefix(event.Event, "clarify.") &&
				!strings.HasPrefix(event.Event, "approval.")) {
				h.forward(event, seen, func(name string, data map[string]any) {
					data["hermes_seq"] = *event.Seq
					emit(name, data)
				})
			}
		case <-timer.C:
			if finish() {
				return
			}
		}
	}
}

func (h *hermes) forwardGate(event hermesEvent, seen map[gateKey]bool, emit func(string, map[string]any)) {
	key := event.gate()
	if key.Request == "" || (key.Gate != "clarify" && key.Gate != "approval") {
		return
	}
	if _, exists := seen[key]; exists {
		return
	}
	seen[key] = false
	question := event.Question
	if key.Gate == "approval" {
		question = strings.TrimSpace(event.Description + " " + event.Command)
	}
	if question == "" {
		question = "Hermes needs a response before continuing."
	}
	emit("gate.requested", map[string]any{
		"gate": key.Gate, "request_id": key.Request, "generation": key.Generation, "question": h.sanitize(question),
	})
}

func (h *hermes) forward(event hermesEvent, seen map[gateKey]bool, emit func(string, map[string]any)) {
	switch event.Event {
	case "clarify.request", "clarify.requested", "approval.request", "approval.requested":
		h.forwardGate(event, seen, emit)
	case "clarify.settled", "approval.settled", "approval.responded":
		settleGate(event.gate(), seen, emit)
	case "message.delta":
		emit(event.Event, map[string]any{"delta": h.sanitize(event.Delta)})
	case "tool.started", "tool.completed", "tool.failed":
		name := cmp.Or(event.ToolName, event.Tool)
		kind := event.Event
		if kind == "tool.completed" && string(event.ToolError) == "true" {
			kind = "tool.failed"
		}
		emit(kind, map[string]any{
			"tool_name": h.sanitize(name), "tool_call_id": h.sanitize(event.ToolCall), "result": h.sanitize(event.Preview),
		})
	}
}

func settleGate(key gateKey, seen map[gateKey]bool, emit func(string, map[string]any)) {
	if key.Request == "" || (key.Gate != "clarify" && key.Gate != "approval") || seen[key] {
		return
	}
	seen[key] = true
	emit("gate.settled", map[string]any{
		"gate": key.Gate, "request_id": key.Request, "generation": key.Generation,
	})
}
