package main

import (
	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"
)

type serviceMode string

const (
	serviceSystemd    serviceMode = "systemd"
	serviceDetached   serviceMode = "detached"
	serviceForeground serviceMode = "foreground"
)

const (
	supervisorPID  = "supervisor.pid"
	supervisorLock = "supervisor.lock"
	daemonPID      = "daemon.pid"
	fenceFile      = "service.fenced"
	cronMarker     = "cron.enabled"
	daemonLog      = "daemon.log"
)

func chooseServiceMode(ctx context.Context, foreground bool, prior serviceMode, run localRunner) serviceMode {
	if foreground {
		return serviceForeground
	}
	if prior != "" {
		return prior
	}
	if _, err := run(ctx, nil, "", "systemctl", "--user", "show-environment"); err == nil {
		return serviceSystemd
	}
	return serviceDetached
}

func shellQuote(value string) string {
	return "'" + strings.ReplaceAll(value, "'", "'\"'\"'") + "'"
}

func updateCron(ctx context.Context, dir string, install bool, run localRunner) error {
	if strings.ContainsAny(dir, "\r\n") {
		return errors.New("the state path contains a newline")
	}
	home, err := os.UserHomeDir()
	if err != nil {
		return err
	}
	// Use a stable path across state directories and across login and cron environments.
	lockDir := filepath.Join(home, ".config", "demarly-vps")
	if err := os.MkdirAll(lockDir, 0o700); err != nil {
		return err
	}
	lock, err := waitForLock(ctx, filepath.Join(lockDir, "cron.lock"))
	if err != nil {
		return err
	}
	defer lock.Close()
	command := shellQuote(filepath.Join(dir, "demarly-vps")) + " service-start --state-dir " + shellQuote(dir)
	command = strings.ReplaceAll(command, "%", "\\%") + " # demarly-vps"
	boot, check := "@reboot "+command, "*/5 * * * * "+command
	env := append(os.Environ(), "LC_ALL=C")
	current, err := readCron(ctx, env, run)
	if err != nil {
		return err
	}
	for range 5 {
		next := mergeCron(current, boot, check, install)
		if current == next {
			return nil
		}
		// crontab has no compare-and-swap operation. Rebase on any change by a tool that
		// does not take our lock and submit only against the latest verified snapshot.
		latest, err := readCron(ctx, env, run)
		if err != nil {
			return err
		}
		if current != latest {
			current = latest
			continue
		}
		if _, err := run(ctx, env, next, "crontab", "-"); err != nil {
			return errors.New("the user crontab could not be updated")
		}
		return nil
	}
	return errors.New("the user crontab kept changing")
}

func readCron(ctx context.Context, env []string, run localRunner) (string, error) {
	current, err := run(ctx, env, "", "crontab", "-l")
	if err != nil {
		if errors.Is(err, exec.ErrNotFound) {
			return "", errors.New("crontab is not installed")
		}
		if !strings.HasPrefix(strings.TrimSpace(current), "no crontab for ") {
			return "", errors.New("the user crontab could not be read")
		}
		return "", nil
	}
	return current, nil
}

func mergeCron(current, boot, check string, install bool) string {
	var lines []string
	owned := map[string]bool{boot: false, check: false}
	if current != "" {
		for _, line := range strings.Split(strings.TrimSuffix(current, "\n"), "\n") {
			if seen, managed := owned[line]; managed {
				if !install || seen {
					continue
				}
				owned[line] = true
			}
			lines = append(lines, line)
		}
	}
	if install {
		for _, line := range []string{boot, check} {
			if !owned[line] {
				lines = append(lines, line)
			}
		}
	}
	next := strings.Join(lines, "\n")
	if len(lines) > 0 {
		next += "\n"
	}
	return next
}

func tryLock(path string) (*os.File, error) {
	lock, err := os.OpenFile(path, os.O_RDWR|os.O_CREATE, 0o600)
	if err != nil {
		return nil, err
	}
	if err := syscall.Flock(int(lock.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		lock.Close()
		return nil, err
	}
	return lock, nil
}

func waitForLock(ctx context.Context, path string) (*os.File, error) {
	wait, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	for {
		lock, err := tryLock(path)
		if !errors.Is(err, syscall.EWOULDBLOCK) {
			return lock, err
		}
		select {
		case <-wait.Done():
			return nil, wait.Err()
		case <-time.After(100 * time.Millisecond):
		}
	}
}

// Include the Linux process start time so an old pidfile cannot target a reused PID.
func processStart(pid int) (string, error) {
	stat, err := os.ReadFile(fmt.Sprintf("/proc/%d/stat", pid))
	if err != nil {
		return "", err
	}
	end := strings.LastIndexByte(string(stat), ')')
	fields := strings.Fields(string(stat[end+1:]))
	if end < 0 || len(fields) <= 19 || fields[0] == "Z" {
		return "", os.ErrProcessDone
	}
	boot, err := os.ReadFile("/proc/sys/kernel/random/boot_id")
	return strings.TrimSpace(string(boot)) + ":" + fields[19], err
}

func recordProcess(dir, name string, process *os.Process) error {
	start, err := processStart(process.Pid)
	if err != nil {
		return err
	}
	body := fmt.Sprintf("%d %s\n", process.Pid, start)
	return secureWrite(filepath.Join(dir, name), []byte(body), 0o600)
}

func serviceProcess(dir, name string) *os.Process {
	body, err := readPrivate(filepath.Join(dir, name))
	if err != nil {
		return nil
	}
	fields := strings.Fields(string(body))
	if len(fields) != 2 {
		return nil
	}
	pid, err := strconv.Atoi(fields[0])
	if err != nil || pid <= 1 {
		return nil
	}
	process, err := os.FindProcess(pid)
	if err != nil {
		return nil
	}
	if start, err := processStart(pid); err != nil || start != fields[1] {
		process.Release()
		return nil
	}
	return process
}

// The caller holds the setup lock, including when called by cron.
func startDetached(dir string) error {
	if process := serviceProcess(dir, supervisorPID); process != nil {
		process.Release()
		return nil
	}
	if exists(filepath.Join(dir, fenceFile)) {
		return nil
	}
	lock, err := tryLock(filepath.Join(dir, supervisorLock))
	if errors.Is(err, syscall.EWOULDBLOCK) {
		return nil
	}
	if err != nil {
		return err
	}
	defer lock.Close()
	log, err := os.OpenFile(filepath.Join(dir, daemonLog), os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600)
	if err != nil {
		return err
	}
	defer log.Close()
	command := exec.Command(filepath.Join(dir, "demarly-vps"), "supervise", "--state-dir", dir, "--inherit-lock")
	command.ExtraFiles = []*os.File{lock}
	command.Stdout, command.Stderr = log, log
	command.SysProcAttr = &syscall.SysProcAttr{Setsid: true}
	if err := command.Start(); err != nil {
		return err
	}
	deadline := time.Now().Add(5 * time.Second)
	for time.Now().Before(deadline) {
		if supervisorRunning(dir) {
			return command.Process.Release()
		}
		if _, err := processStart(command.Process.Pid); err != nil {
			_ = command.Wait()
			return errors.New("the detached supervisor exited before recording its identity")
		}
		time.Sleep(50 * time.Millisecond)
	}
	_ = command.Process.Kill()
	_ = command.Wait()
	return errors.New("the detached supervisor did not record its identity")
}

func supervise(ctx context.Context, dir string, inheritLock bool) error {
	var lock *os.File
	var err error
	if inheritLock {
		lock = os.NewFile(3, supervisorLock)
		syscall.CloseOnExec(3)
		// Verify that the inherited descriptor is the lock for this state directory.
		expected, statErr := os.Stat(filepath.Join(dir, supervisorLock))
		actual, fileErr := lock.Stat()
		if statErr != nil || fileErr != nil || !os.SameFile(expected, actual) {
			lock.Close()
			return errors.New("invalid inherited supervisor lock")
		}
		err = syscall.Flock(int(lock.Fd()), syscall.LOCK_EX|syscall.LOCK_NB)
	} else {
		lock, err = tryLock(filepath.Join(dir, supervisorLock))
	}
	if lock != nil {
		defer lock.Close()
	}
	if errors.Is(err, syscall.EWOULDBLOCK) {
		return nil
	}
	if err != nil {
		return err
	}
	if exists(filepath.Join(dir, fenceFile)) {
		return nil
	}
	if err := recordProcess(dir, supervisorPID, &os.Process{Pid: os.Getpid()}); err != nil {
		return err
	}
	defer os.Remove(filepath.Join(dir, supervisorPID))
	for ctx.Err() == nil {
		command := exec.CommandContext(ctx, filepath.Join(dir, "demarly-vps"), "run", "--state-dir", dir)
		command.Stdout, command.Stderr = os.Stdout, os.Stderr
		command.SysProcAttr = &syscall.SysProcAttr{Pdeathsig: syscall.SIGTERM}
		command.Cancel = func() error { return command.Process.Signal(syscall.SIGTERM) }
		command.WaitDelay = 25 * time.Second
		if err := command.Start(); err != nil {
			fmt.Fprintln(os.Stderr, "could not start the connector daemon:", err)
		} else {
			err := command.Wait()
			var exit *exec.ExitError
			if errors.As(err, &exit) && exit.ExitCode() == 78 {
				return secureWrite(filepath.Join(dir, fenceFile), nil, 0o600)
			}
		}
		select {
		case <-ctx.Done():
			return nil
		case <-time.After(3 * time.Second):
		}
	}
	return nil
}

func runTracked(ctx context.Context, dir string, c config) error {
	lock, err := os.OpenFile(filepath.Join(dir, "daemon.lock"), os.O_RDWR|os.O_CREATE, 0o600)
	if err != nil {
		return err
	}
	defer lock.Close()
	if err := syscall.Flock(int(lock.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		return errors.New("another connector daemon is already running")
	}
	process := &os.Process{Pid: os.Getpid()}
	if err := recordProcess(dir, daemonPID, process); err != nil {
		return err
	}
	defer os.Remove(filepath.Join(dir, daemonPID))
	return daemon(ctx, dir, c)
}

func stopDetached(ctx context.Context, dir string) error {
	wait, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	for {
		process := serviceProcess(dir, supervisorPID)
		if process == nil {
			lock, err := tryLock(filepath.Join(dir, supervisorLock))
			if err == nil {
				lock.Close()
				process = serviceProcess(dir, daemonPID)
				if process == nil {
					return nil
				}
			} else if !errors.Is(err, syscall.EWOULDBLOCK) {
				return err
			}
		}
		if process != nil {
			err := process.Signal(syscall.SIGTERM)
			process.Release()
			if err != nil && !errors.Is(err, os.ErrProcessDone) {
				return err
			}
			break
		}
		select {
		case <-wait.Done():
			return errors.New("the detached supervisor did not record its identity")
		case <-time.After(100 * time.Millisecond):
		}
	}
	for daemonRunning(ctx, dir, serviceDetached) || supervisorRunning(dir) {
		select {
		case <-wait.Done():
			return errors.New("the detached connector did not stop")
		case <-time.After(100 * time.Millisecond):
		}
	}
	return nil
}

func supervisorRunning(dir string) bool {
	process := serviceProcess(dir, supervisorPID)
	if process == nil {
		return false
	}
	process.Release()
	return true
}

func daemonRunning(ctx context.Context, dir string, mode serviceMode) bool {
	switch mode {
	case serviceSystemd:
		return systemctl(ctx, "is-active", "--quiet", unitName) == nil
	case serviceDetached, serviceForeground:
		process := serviceProcess(dir, daemonPID)
		if process != nil {
			process.Release()
			return true
		}
	}
	return false
}

func restartDetached(ctx context.Context, dir string) error {
	if err := stopDetached(ctx, dir); err != nil {
		return err
	}
	if err := os.Remove(filepath.Join(dir, fenceFile)); err != nil && !errors.Is(err, os.ErrNotExist) {
		return err
	}
	if err := startDetached(dir); err != nil {
		return fmt.Errorf("could not start the detached connector: %w", err)
	}
	return ensureCron(ctx, dir)
}

func ensureCron(ctx context.Context, dir string) error {
	if err := updateCron(ctx, dir, true, runLocal); err != nil {
		fmt.Fprintln(os.Stderr, "Connector reboot persistence is unavailable:", err)
		return nil
	}
	return secureWrite(filepath.Join(dir, cronMarker), nil, 0o600)
}

func uninstallDetached(ctx context.Context, dir string) error {
	if err := updateCron(ctx, dir, false, runLocal); err != nil && exists(filepath.Join(dir, cronMarker)) {
		return err
	}
	return stopDetached(ctx, dir)
}
