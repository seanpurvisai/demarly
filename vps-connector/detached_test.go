package main

import (
	"context"
	"errors"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestChooseServiceMode(t *testing.T) {
	for _, tc := range []struct {
		name       string
		foreground bool
		prior      serviceMode
		probeErr   error
		want       serviceMode
		probes     int
	}{
		{name: "user systemd", want: serviceSystemd, probes: 1},
		{name: "no user session", probeErr: errors.New("no user bus"), want: serviceDetached, probes: 1},
		{name: "explicit foreground", foreground: true, want: serviceForeground},
		{name: "preserve detached mode with a new session", prior: serviceDetached, want: serviceDetached},
		{name: "preserve existing unit", prior: serviceSystemd, probeErr: errors.New("no user bus"), want: serviceSystemd},
	} {
		t.Run(tc.name, func(t *testing.T) {
			probes := 0
			run := func(_ context.Context, _ []string, _ string, name string, args ...string) (string, error) {
				probes++
				if name != "systemctl" || !slices.Equal(args, []string{"--user", "show-environment"}) {
					t.Fatalf("unexpected command %s %v", name, args)
				}
				return "", tc.probeErr
			}
			if got := chooseServiceMode(t.Context(), tc.foreground, tc.prior, run); got != tc.want || probes != tc.probes {
				t.Fatalf("got mode %q after %d probes, want %q after %d", got, probes, tc.want, tc.probes)
			}
		})
	}
}

func TestUpdateCronOnlyChangesOwnedLines(t *testing.T) {
	t.Setenv("HOME", t.TempDir())
	dir := "/tmp/founder's 100% state"
	const other = "MAILTO=founder\n\n0 0 * * * /opt/backup # demarly-vps\n"
	table := other
	writes := 0
	run := func(_ context.Context, _ []string, input string, name string, args ...string) (string, error) {
		if name != "crontab" || len(args) != 1 {
			t.Fatalf("unexpected command %s %v", name, args)
		}
		switch args[0] {
		case "-l":
			return table, nil
		case "-":
			table = input
			writes++
			return "", nil
		default:
			t.Fatalf("unexpected argument %s", args[0])
			return "", nil
		}
	}
	for i := 0; i < 2; i++ {
		if err := updateCron(t.Context(), dir, true, run); err != nil {
			t.Fatal(err)
		}
	}
	if writes != 1 || !strings.HasPrefix(table, other) || strings.Count(table, "service-start") != 2 ||
		!strings.Contains(table, "@reboot ") || !strings.Contains(table, "*/5 * * * * ") ||
		!strings.Contains(table, `founder'"'"'s 100\% state`) {
		t.Fatalf("unexpected crontab after install (%d writes): %q", writes, table)
	}
	if err := updateCron(t.Context(), "/tmp/another", true, run); err != nil {
		t.Fatal(err)
	}
	another := table[strings.Index(table, "@reboot '/tmp/another/"):]
	for i := 0; i < 2; i++ {
		if err := updateCron(t.Context(), dir, false, run); err != nil {
			t.Fatal(err)
		}
	}
	if writes != 3 || table != other+another {
		t.Fatalf("unexpected crontab after removal (%d writes): %q", writes, table)
	}
}

func TestUpdateCronDistinguishesMissingTableFromReadFailure(t *testing.T) {
	t.Setenv("HOME", t.TempDir())
	for _, response := range []string{"no crontab for agent\n", "permission denied\n"} {
		t.Run(strings.TrimSpace(response), func(t *testing.T) {
			wrote := false
			run := func(_ context.Context, _ []string, _ string, _ string, args ...string) (string, error) {
				if args[0] == "-l" {
					return response, errors.New("crontab exited nonzero")
				}
				wrote = true
				return "", nil
			}
			err := updateCron(t.Context(), "/tmp/state", true, run)
			missing := strings.HasPrefix(response, "no crontab")
			if wrote != missing || (err == nil) != missing {
				t.Fatalf("got crontab write=%v, error=%v", wrote, err)
			}
		})
	}
}

func TestUpdateCronRebasesAndSerializesInstallations(t *testing.T) {
	t.Setenv("HOME", t.TempDir())
	const original = "# existing\n"
	const external = "1 2 * * * /opt/backup\n"
	table := original
	var reads int
	var command sync.Mutex
	firstRead := make(chan struct{})
	release := make(chan struct{})
	run := func(_ context.Context, _ []string, input string, _ string, args ...string) (string, error) {
		// flock is invisible to the race detector. Fail on overlap instead of
		// serializing the installers in the fake crontab.
		if !command.TryLock() {
			return "", errors.New("overlapping crontab commands")
		}
		defer command.Unlock()
		if args[0] == "-l" {
			reads++
			if reads == 1 {
				close(firstRead)
				<-release
			} else if reads == 2 {
				table += external
			}
			return table, nil
		}
		table = input
		return "", nil
	}
	finished := make(chan error, 2)
	go func() { finished <- updateCron(t.Context(), "/tmp/one", true, run) }()
	<-firstRead
	blocked, cancel := context.WithTimeout(t.Context(), 50*time.Millisecond)
	defer cancel()
	if err := updateCron(blocked, "/tmp/two", true, run); !errors.Is(err, context.DeadlineExceeded) {
		close(release)
		t.Fatalf("second installation was not locked out: %v", err)
	}
	go func() { finished <- updateCron(t.Context(), "/tmp/two", true, run) }()
	close(release)
	for range 2 {
		if err := <-finished; err != nil {
			t.Fatal(err)
		}
	}
	if !strings.HasPrefix(table, original+external) ||
		strings.Count(table, "service-start --state-dir '/tmp/one'") != 2 ||
		strings.Count(table, "service-start --state-dir '/tmp/two'") != 2 {
		t.Fatalf("crontab lost entries: %q", table)
	}
}

func TestSecondSupervisorExitsBeforePublishing(t *testing.T) {
	dir := t.TempDir()
	lock, err := tryLock(filepath.Join(dir, supervisorLock))
	if err != nil {
		t.Fatal(err)
	}
	defer lock.Close()
	if err := supervise(t.Context(), dir, false); err != nil || exists(filepath.Join(dir, supervisorPID)) {
		t.Fatalf("second supervisor started: %v", err)
	}
}
