package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/gorilla/websocket"
)

const (
	schema       = "demarly.vps.v1"
	socketWait   = 75 * time.Second
	heartbeat    = 10 * time.Second
	maxFrameSize = 256 << 10
)

var errFenced = errors.New("VPS socket was revoked or replaced")

type wire struct {
	Schema    string         `json:"schema"`
	Type      string         `json:"type"`
	Instance  string         `json:"instance_id,omitempty"`
	Agent     string         `json:"agent_id,omitempty"`
	Check     bool           `json:"check_only,omitempty"`
	Run       string         `json:"run_id,omitempty"`
	Remote    string         `json:"remote_id,omitempty"`
	Runs      []string       `json:"runs,omitempty"`
	Handoff   string         `json:"handoff_id,omitempty"`
	Revision  int64          `json:"revision,omitempty"`
	Seq       int64          `json:"seq,omitempty"`
	HermesSeq *int64         `json:"hermes_seq,omitempty"`
	Event     string         `json:"event,omitempty"`
	Data      map[string]any `json:"data,omitempty"`
	Key       string         `json:"idempotency_key,omitempty"`
	Job       *struct {
		Input string `json:"input"`
	} `json:"job,omitempty"`
	Wake json.RawMessage `json:"wake,omitempty"`
	gateKey
	Choice string `json:"choice,omitempty"`
	Answer string `json:"answer,omitempty"`
}

func instanceID() string {
	var token [16]byte
	_, _ = rand.Read(token[:])
	token[6] = token[6]&15 | 0x40
	token[8] = token[8]&63 | 0x80
	raw := hex.EncodeToString(token[:])
	return raw[:8] + "-" + raw[8:12] + "-" + raw[12:16] + "-" + raw[16:20] + "-" + raw[20:]
}

func dial(ctx context.Context, c config, instance string, check bool) (*websocket.Conn, error) {
	socketURL := "ws" + strings.TrimPrefix(c.Origin, "http") + c.SocketURL
	headers := http.Header{"Authorization": {"Bearer " + c.Socket}}
	dialer := websocket.Dialer{Subprotocols: []string{schema}, HandshakeTimeout: 5 * time.Second}
	conn, response, err := dialer.DialContext(ctx, socketURL, headers)
	if err != nil {
		if response != nil && (response.StatusCode == 401 || response.StatusCode == 403) {
			return nil, errFenced
		}
		return nil, errors.New("Demarly socket unavailable")
	}
	conn.SetReadLimit(maxFrameSize)
	if conn.Subprotocol() != schema || send(conn, wire{Type: "hello", Instance: instance, Check: check}) != nil {
		conn.Close()
		return nil, errors.New("Demarly socket negotiation failed")
	}
	_ = conn.SetReadDeadline(time.Now().Add(5 * time.Second))
	var reply wire
	err = conn.ReadJSON(&reply)
	if err != nil || reply.Schema != schema || reply.Type != "welcome" || reply.Agent != c.Agent {
		conn.Close()
		if websocket.IsCloseError(err, 4401, 4409) {
			return nil, errFenced
		}
		return nil, errors.New("Demarly socket welcome failed")
	}
	_ = conn.SetReadDeadline(time.Time{})
	return conn, nil
}

func send(conn *websocket.Conn, message wire) error {
	message.Schema = schema
	_ = conn.SetWriteDeadline(time.Now().Add(5 * time.Second))
	return conn.WriteJSON(message)
}

type socketRead struct {
	message wire
	err     error
}

func readSocket(ctx context.Context, conn *websocket.Conn, results chan<- socketRead) {
	defer close(results)
	for {
		var message wire
		err := conn.ReadJSON(&message)
		select {
		case results <- socketRead{message, err}:
		case <-ctx.Done():
			return
		}
		if err != nil {
			return
		}
	}
}

type localRun struct {
	id       string
	key      string
	next     int64
	terminal bool
	outbox   []wire
	commands chan wire
	cancel   context.CancelFunc
	done     chan struct{}
}

type session struct {
	config   config
	hermes   *hermes
	instance string
	run      *localRun
	events   chan wire
	last     time.Time
	nudges   chan wire
	wakes    chan wire
}

func daemon(ctx context.Context, dir string, c config) error {
	s := &session{
		config: c, instance: instanceID(), last: time.Now(), events: make(chan wire, 64),
		nudges: make(chan wire, 20), wakes: make(chan wire, 20),
	}
	if c.Harness == "hermes" {
		reported := false
		for {
			s.hermes = newHermes(c)
			s.hermes.ledger = filepath.Join(dir, admissionLedger)
			err := s.hermes.probe(ctx)
			if err == nil {
				break
			}
			if !reported {
				fmt.Fprintln(os.Stderr, "Waiting for the Hermes Runs API:", err)
				reported = true
			}
			select {
			case <-ctx.Done():
				return nil
			case <-time.After(3 * time.Second):
			}
		}
		recovery, cancel := context.WithTimeout(ctx, 5*time.Second)
		if err := s.hermes.reconcile(recovery); err != nil {
			fmt.Fprintln(os.Stderr, err)
		}
		cancel()
		s.last = time.Now()
	} else if c.Harness == "mailbox" {
		go mailboxWorker(ctx, c, s.nudges, s.wakes)
	} else {
		return errors.New("unsupported VPS harness")
	}
	defer s.endRun()
	retry := time.Second
	for ctx.Err() == nil {
		if time.Since(s.last) >= socketWait {
			return errors.New("Demarly connection lease ended")
		}
		connectCtx, cancel := context.WithDeadline(ctx, s.last.Add(socketWait))
		conn, err := dial(connectCtx, c, s.instance, false)
		cancel()
		if err == nil {
			s.last = time.Now()
			retry = time.Second
			err = s.connected(ctx, conn)
			conn.Close()
		}
		if errors.Is(err, errFenced) {
			return err
		}
		timer := time.NewTimer(retry)
	retrying:
		for {
			select {
			case event := <-s.events:
				if _, err := s.collect(event); err != nil {
					timer.Stop()
					return err
				}
			case <-ctx.Done():
				break retrying
			case <-timer.C:
				break retrying
			}
		}
		timer.Stop()
		retry = min(2*retry, 8*time.Second)
	}
	return nil
}

func (s *session) collect(event wire) (wire, error) {
	if s.run == nil || s.run.id != event.Run {
		return wire{}, nil
	}
	if len(s.run.outbox) >= 2048 {
		return wire{}, errors.New("Demarly event buffer filled before acknowledgement")
	}
	s.run.next++
	event.Seq = s.run.next
	s.run.outbox = append(s.run.outbox, event)
	if strings.HasPrefix(event.Event, "run.") && event.Event != "run.started" {
		s.run.terminal = true
	}
	return event, nil
}

func (s *session) collectAndSend(conn *websocket.Conn, event wire) error {
	message, err := s.collect(event)
	if err == nil && message.Type != "" {
		err = send(conn, message)
	}
	return err
}

func (s *session) connected(ctx context.Context, conn *websocket.Conn) error {
	reading, cancel := context.WithCancel(ctx)
	defer cancel()
	incoming := make(chan socketRead)
	go readSocket(reading, conn, incoming)
	if s.run != nil {
		for _, message := range s.run.outbox {
			if err := send(conn, message); err != nil {
				return err
			}
		}
	}
	tick := time.NewTicker(heartbeat)
	defer tick.Stop()
	for {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-tick.C:
			if time.Since(s.last) >= 3*heartbeat {
				return errors.New("Demarly heartbeat timed out")
			}
			pulse := wire{Type: "heartbeat"}
			if s.run != nil && !s.run.terminal {
				pulse.Runs = []string{s.run.id}
			}
			if err := send(conn, pulse); err != nil {
				return err
			}
		case event := <-s.events:
			if err := s.collectAndSend(conn, event); err != nil {
				return err
			}
		case wake := <-s.wakes:
			if err := send(conn, wake); err != nil {
				return err
			}
		case read, ok := <-incoming:
			if !ok {
				return errors.New("Demarly socket disconnected")
			}
			if websocket.IsCloseError(read.err, 4401, 4409) {
				return errFenced
			}
			if read.err != nil || read.message.Schema != schema {
				return errors.New("Demarly socket interrupted")
			}
			s.last = time.Now()
			s.handle(ctx, read.message)
		}
	}
}

func (s *session) handle(ctx context.Context, message wire) {
	switch message.Type {
	case "job", "resume":
		if s.hermes == nil || message.Run == "" || message.Key == "" || s.run != nil ||
			(message.Type == "job" && message.Job == nil) {
			return
		}
		s.startRun(ctx, message)
	case "ack":
		r := s.run
		if r == nil || message.Run != r.id || message.Seq > r.next {
			return
		}
		for len(r.outbox) > 0 && r.outbox[0].Seq <= message.Seq {
			r.outbox = r.outbox[1:]
		}
		if r.terminal && len(r.outbox) == 0 {
			s.endRun()
			if err := s.hermes.acknowledge(r.key); err != nil {
				fmt.Fprintln(os.Stderr, err)
			}
		}
	case "discard":
		if s.run != nil && s.run.id == message.Run {
			s.endRun()
		}
	case "stop", "control":
		if s.run != nil && s.run.id == message.Run && !s.run.terminal {
			select {
			case s.run.commands <- message:
			default: // Demarly repeats unconfirmed controls.
			}
		}
	case "nudge":
		if s.hermes == nil && message.Revision > 0 && message.Handoff != "" && len(message.Wake) <= 4096 {
			select {
			case s.nudges <- message:
			default:
			}
		}
	}
}

func (s *session) startRun(ctx context.Context, job wire) {
	runCtx, cancel := context.WithCancel(ctx)
	r := &localRun{id: job.Run, key: job.Key, next: job.Seq,
		commands: make(chan wire, 4), cancel: cancel, done: make(chan struct{})}
	s.run = r
	go func() {
		defer close(r.done)
		s.hermes.run(runCtx, job, r.commands, func(name string, data map[string]any) {
			select {
			case s.events <- wire{Type: "event", Run: r.id, Event: name, Data: data}:
			case <-runCtx.Done():
			}
		})
	}()
}

func (s *session) endRun() {
	if s.run != nil {
		s.run.cancel()
		<-s.run.done
		s.run = nil
	}
}

func mailboxWorker(ctx context.Context, c config, nudges <-chan wire, delivered chan<- wire) {
	httpClient := client(8 * time.Second)
	acks := make(map[string]int64)
	for {
		select {
		case <-ctx.Done():
			return
		case message := <-nudges:
			if acks[message.Handoff] < message.Revision {
				if err := wakeMailbox(ctx, c, httpClient, message.Wake); err != nil {
					continue
				}
				if len(acks) >= 512 {
					clear(acks)
				}
				acks[message.Handoff] = message.Revision
			}
			select {
			case delivered <- wire{Type: "nudge_ack", Handoff: message.Handoff, Revision: message.Revision}:
			case <-ctx.Done():
				return
			}
		}
	}
}

func wakeMailbox(ctx context.Context, c config, httpClient *http.Client, body []byte) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.WakeURL, bytes.NewReader(body))
	if err != nil {
		return err
	}
	var metadata struct {
		Correlation string `json:"correlation"`
	}
	if json.Unmarshal(body, &metadata) != nil || metadata.Correlation == "" {
		return errors.New("invalid mailbox notification")
	}
	req.Header.Set("Idempotency-Key", metadata.Correlation)
	req.Header.Set("Content-Type", "application/json")
	if c.WakeKeyFile != "" {
		key, err := readPrivate(c.WakeKeyFile)
		if err != nil {
			return err
		}
		req.Header.Set("Authorization", "Bearer "+strings.TrimSpace(string(key)))
	}
	response, err := httpClient.Do(req)
	if err != nil {
		return err
	}
	defer response.Body.Close()
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		return fmt.Errorf("local wake returned HTTP %d", response.StatusCode)
	}
	return nil
}
