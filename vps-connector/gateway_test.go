package main

import (
	"context"
	"errors"
	"slices"
	"strings"
	"testing"
)

func TestGatewayActionUsesReloadOnlyWhenRunsReachable(t *testing.T) {
	for _, tc := range []struct {
		name       string
		probe      error
		status     string
		restart    string
		restartErr error
		verified   error
		want       string
		calls      []string
	}{
		{name: "reachable", want: reloadMCPInstruction},
		{name: "invalid bearer", probe: httpFailure(401), want: "Hermes rejected the Runs API key."},
		{name: "system service", probe: httpFailure(404), status: "System gateway service is running",
			want: restartSystemGateway, calls: []string{"gateway status"}},
		{name: "scope denied", probe: httpFailure(404), restart: "System gateway restart requires root.",
			restartErr: errors.New("failed"), want: restartSystemGateway,
			calls: []string{"gateway status", "gateway restart --detach"}},
		{name: "own run", probe: httpFailure(404), restartErr: errors.New("self restart refused"),
			want:  "After the current Hermes run finishes",
			calls: []string{"gateway status", "gateway restart --detach"}},
		{name: "unverified restart", probe: httpFailure(404), verified: httpFailure(404),
			want:  "After the current Hermes run finishes",
			calls: []string{"gateway status", "gateway restart --detach"}},
		{name: "successful restart", probe: httpFailure(404),
			calls: []string{"gateway status", "gateway restart --detach"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var calls []string
			got := gatewayAction(t.Context(), config{HermesHome: "/home/agent/profile"},
				func(context.Context) error { return tc.probe },
				func(args ...string) (string, error) {
					calls = append(calls, strings.Join(args, " "))
					if args[1] == "status" {
						return tc.status, nil
					}
					return tc.restart, tc.restartErr
				},
				func() error { return tc.verified })
			if (tc.want == "" && got != "") || !strings.Contains(got, tc.want) || !slices.Equal(calls, tc.calls) {
				t.Fatalf("got %q and %v, want %q and %v", got, calls, tc.want, tc.calls)
			}
		})
	}
}
