package main

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"os"
	"path/filepath"
	"sort"
	"time"
)

const (
	admissionLedger  = "admissions.json"
	maxLedgerEntries = 500
)

var (
	errAdmissionUncertain = errors.New("Hermes admission outcome is unknown. The connector will not submit this handoff again.")
	errLedgerInvalid      = errors.New("The Hermes admission record is unreadable or invalid. The connector blocked submission.")
	errLedgerWrite        = errors.New("The connector could not save the Hermes admission record.")
)

type admissionRecord struct {
	ID             string    `json:"run_id,omitempty"`
	Admission      string    `json:"admission_id,omitempty"`
	Generation     int       `json:"execution_generation,omitempty"`
	AcknowledgedAt time.Time `json:"acknowledged_at,omitzero"`
}

func (r admissionRecord) identity() snapshot {
	return snapshot{ID: r.ID, Admission: r.Admission, Generation: r.Generation}
}

func (r *admissionRecord) setIdentity(state snapshot) {
	r.ID, r.Admission, r.Generation = state.ID, state.Admission, state.Generation
}

func (h *hermes) readLedger() (map[string]admissionRecord, error) {
	if h.ledger == "" {
		return nil, errLedgerInvalid
	}
	data, err := readPrivate(h.ledger)
	if errors.Is(err, os.ErrNotExist) {
		return map[string]admissionRecord{}, nil
	}
	var raw map[string]json.RawMessage
	if err != nil || json.Unmarshal(data, &raw) != nil || raw == nil {
		return nil, errLedgerInvalid
	}
	entries := make(map[string]admissionRecord, len(raw))
	for key, value := range raw {
		var entry *admissionRecord
		if len(value) > 0 && value[0] == '"' {
			// Older installations recorded only the run ID, or an empty string before the POST.
			entry = &admissionRecord{}
			if json.Unmarshal(value, &entry.ID) != nil {
				return nil, errLedgerInvalid
			}
		} else if json.Unmarshal(value, &entry) != nil || entry == nil {
			return nil, errLedgerInvalid
		}
		if key == "" || entry.Generation < 0 || (entry.ID != "" && !runID.MatchString(entry.ID)) ||
			(entry.ID == "" && (entry.Admission != "" || entry.Generation != 0)) {
			return nil, errLedgerInvalid
		}
		entries[key] = *entry
	}
	return entries, nil
}

func (h *hermes) writeLedger(entries map[string]admissionRecord, live string) error {
	if len(entries) > maxLedgerEntries {
		var acknowledged []string
		for key, entry := range entries {
			if key != live && !entry.AcknowledgedAt.IsZero() {
				acknowledged = append(acknowledged, key)
			}
		}
		sort.Slice(acknowledged, func(i, j int) bool {
			return entries[acknowledged[i]].AcknowledgedAt.Before(entries[acknowledged[j]].AcknowledgedAt)
		})
		for _, key := range acknowledged[:min(len(acknowledged), len(entries)-maxLedgerEntries)] {
			delete(entries, key)
		}
	}
	data, err := json.Marshal(entries)
	if err != nil || len(data) > 1<<20 || secureWrite(h.ledger, data, 0o600) != nil {
		return errLedgerWrite
	}
	dir, err := os.Open(filepath.Dir(h.ledger))
	if err != nil {
		return errLedgerWrite
	}
	defer dir.Close()
	if dir.Sync() != nil {
		return errLedgerWrite
	}
	return nil
}

func (h *hermes) acknowledge(key string) error {
	entries, err := h.readLedger()
	if err != nil {
		return err
	}
	entry, found := entries[key]
	if !found || !entry.AcknowledgedAt.IsZero() {
		return nil
	}
	entry.AcknowledgedAt = time.Now().UTC()
	entries[key] = entry
	return h.writeLedger(entries, key)
}

// Verify known executions at startup. Keep every unacknowledged record until Demarly has
// received the outcome, even if Hermes already reports the run as terminal.
func (h *hermes) reconcile(ctx context.Context) error {
	entries, err := h.readLedger()
	if err != nil {
		return err
	}
	changed := false
	for key, entry := range entries {
		if ctx.Err() != nil {
			break
		}
		if entry.ID == "" || !entry.AcknowledgedAt.IsZero() {
			continue
		}
		if state, err := h.status(ctx, entry.ID); err == nil && sameExecution(entry.identity(), state) {
			previous := entry
			entry.setIdentity(state)
			entries[key] = entry
			changed = changed || entry != previous
		}
	}
	if changed {
		return h.writeLedger(entries, "")
	}
	return nil
}

func (h *hermes) admit(ctx context.Context, job wire) (snapshot, error) {
	entries, err := h.readLedger()
	if err != nil {
		return snapshot{}, err
	}
	entry, found := entries[job.Key]
	if found || job.Type == "resume" {
		if job.Remote != "" {
			if !runID.MatchString(job.Remote) || (entry.ID != "" && job.Remote != entry.ID) {
				return snapshot{}, errors.New("The Hermes run ID differs between Demarly and the connector.")
			}
			if entry.ID == "" {
				entry.ID = job.Remote
			}
		}
		if entry.ID == "" {
			return snapshot{}, errAdmissionUncertain
		}
		state, err := h.recoverRun(ctx, entry.identity())
		if err != nil {
			return snapshot{}, err
		}
		entry.setIdentity(state)
		if !found || entries[job.Key] != entry {
			entries[job.Key] = entry
			if err := h.writeLedger(entries, job.Key); err != nil {
				return snapshot{}, err
			}
		}
		return state, nil
	}
	entries[job.Key] = entry
	if err := h.writeLedger(entries, job.Key); err != nil {
		return snapshot{}, err
	}
	state, err := h.submit(ctx, job)
	var rejection httpFailure
	if errors.As(err, &rejection) && rejection >= 400 && rejection < 500 {
		return snapshot{}, rejection
	}
	if err != nil || !runID.MatchString(state.ID) {
		return snapshot{}, errAdmissionUncertain
	}
	entry.setIdentity(state)
	entries[job.Key] = entry
	if err := h.writeLedger(entries, job.Key); err != nil {
		return snapshot{}, errors.Join(errAdmissionUncertain, err)
	}
	return state, nil
}

func (h *hermes) submit(ctx context.Context, job wire) (snapshot, error) {
	var key string
	if h.idempotent {
		key = job.Key
	}
	body, _ := json.Marshal(map[string]string{"input": job.Job.Input, "instructions": hermesInstructions})
	var state snapshot
	err := h.json(ctx, http.MethodPost, "/v1/runs", body, key, &state)
	var status httpFailure
	if err != nil && h.durable && ctx.Err() == nil && (!errors.As(err, &status) || status == 503) {
		state = snapshot{}
		err = h.json(ctx, http.MethodPost, "/v1/runs", body, key, &state)
	}
	return state, err
}

func missingRun(err error) bool {
	var status httpFailure
	return errors.As(err, &status) && (status == http.StatusNotFound || status == http.StatusGone)
}

func (h *hermes) recoverRun(ctx context.Context, original snapshot) (snapshot, error) {
	for {
		state, err := h.status(ctx, original.ID)
		if err == nil {
			if !sameExecution(original, state) {
				return snapshot{}, errors.New("Hermes execution identity changed.")
			}
			return state, nil
		}
		if missingRun(err) {
			return snapshot{}, errors.New("Hermes no longer has the recorded run. The connector will not submit this handoff again.")
		}
		select {
		case <-ctx.Done():
			return snapshot{}, errors.New("The connector could not retrieve the recorded Hermes run.")
		case <-time.After(time.Second):
		}
	}
}
