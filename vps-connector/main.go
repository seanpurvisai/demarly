package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"
)

const unitName = "demarly-vps.service"

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if err := command(ctx, os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, err)
		if errors.Is(err, errFenced) {
			os.Exit(78)
		}
		os.Exit(1)
	}
}

func command(ctx context.Context, args []string) error {
	if len(args) == 0 {
		return errors.New("usage: demarly-vps setup|status|run|uninstall|mcp-stdio")
	}
	dir, err := configDir()
	if err != nil {
		return err
	}
	flags := flag.NewFlagSet(args[0], flag.ContinueOnError)
	state := flags.String("state-dir", dir, "local state directory")
	var inheritLock bool
	if args[0] == "supervise" {
		flags.BoolVar(&inheritLock, "inherit-lock", false, "use the launcher-held supervisor lock")
	}
	if args[0] == "setup" {
		c := config{}
		flags.StringVar(&c.Origin, "origin", "", "HTTPS Demarly origin")
		flags.StringVar(&c.Harness, "harness", "auto", "auto, hermes, mailbox or openclaw")
		flags.StringVar(&c.HermesHome, "hermes-home", "", "explicit active Hermes profile directory")
		flags.StringVar(&c.WakeURL, "wake-url", "", "generic loopback wake endpoint")
		flags.StringVar(&c.WakeKeyFile, "wake-key-file", "", "optional private file with the wake bearer")
		flags.BoolVar(&c.DevHTTP, "dev-http", false, "allow HTTP loopback or Docker host for local verification")
		flags.BoolVar(&c.Foreground, "foreground", false, "configure and check without installing a background service")
		stdin := flags.Bool("code-stdin", false, "read pairing code on stdin")
		reload := flags.Bool("reload", false, "check whether Hermes needs a gateway restart to load the Runs API")
		if err := flags.Parse(args[1:]); err != nil {
			return err
		}
		if flags.NArg() != 0 || !*stdin {
			return errors.New("setup requires --origin and --code-stdin")
		}
		return setup(ctx, *state, c, *reload)
	}
	if err := flags.Parse(args[1:]); err != nil {
		return err
	}
	if flags.NArg() != 0 {
		return errors.New("unexpected arguments")
	}
	if args[0] == "uninstall" {
		return uninstall(ctx, *state)
	}
	if args[0] == "service-start" {
		unlock, err := takeLock(*state)
		if err != nil {
			return err
		}
		defer unlock()
		c, err := readConfig(*state)
		if err != nil || c.ServiceMode != serviceDetached || c.Agent == "" {
			return errors.New("the detached connector is not configured")
		}
		return startDetached(*state)
	}
	c, err := readConfig(*state)
	if err != nil {
		return errors.New("local pairing is unavailable; complete setup first")
	}
	switch args[0] {
	case "supervise":
		if c.ServiceMode != serviceDetached || c.Agent == "" {
			return errors.New("the detached connector is not configured")
		}
		return supervise(ctx, *state, inheritLock)
	case "run":
		if c.ServiceMode != serviceSystemd {
			return runTracked(ctx, *state, c)
		}
		return daemon(ctx, *state, c)
	case "status":
		return reportStatus(ctx, *state, c)
	case "mcp-stdio":
		return serveStdio(c)
	default:
		return errors.New("unknown connector command")
	}
}

func exists(path string) bool {
	_, err := os.Stat(path)
	return err == nil
}

func detect(c *config) error {
	home, err := os.UserHomeDir()
	if err != nil {
		return err
	}
	_, hermesCLI := exec.LookPath("hermes")
	_, openClawCLI := exec.LookPath("openclaw")
	explicit := c.HermesHome != ""
	if c.HermesHome == "" {
		c.HermesHome = os.Getenv("HERMES_HOME")
		explicit = c.HermesHome != ""
	}
	if c.HermesHome == "" {
		c.HermesHome = filepath.Join(home, ".hermes")
	}
	if c.Harness == "auto" {
		hermesFound := hermesCLI == nil && (explicit || exists(c.HermesHome))
		switch {
		case !explicit && hermesFound && openClawCLI == nil:
			return errors.New("both Hermes and OpenClaw were detected; select the intended harness")
		case hermesFound:
			c.Harness = "hermes"
		case openClawCLI == nil:
			c.Harness = "openclaw"
		default:
			c.Harness = "mailbox"
		}
	}
	switch c.Harness {
	case "hermes":
		if hermesCLI != nil {
			return errors.New("the Hermes CLI is unavailable on this shell")
		}
		if !explicit {
			profiles, err := os.ReadDir(filepath.Join(c.HermesHome, "profiles"))
			if err == nil {
				for _, profile := range profiles {
					if profile.IsDir() {
						return errors.New("Hermes profiles exist; set HERMES_HOME or select --hermes-home")
					}
				}
			}
		}
		c.HermesHome, err = filepath.Abs(c.HermesHome)
		return err
	case "openclaw":
		return errors.New("OpenClaw detected; native Gateway setup is pending; use mailbox with a verified local receiver")
	case "mailbox":
		c.HermesHome = ""
		return validateWake(c.WakeURL, c.WakeKeyFile)
	default:
		return errors.New("unknown harness")
	}
}

func validateWake(raw, keyPath string) error {
	u, err := url.Parse(raw)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.User != nil ||
		u.Port() == "" || u.Fragment != "" || u.RawQuery != "" ||
		(u.Hostname() != "127.0.0.1" && u.Hostname() != "::1") {
		return errors.New("mailbox needs a documented loopback --wake-url with an explicit port")
	}
	if keyPath != "" {
		if !filepath.IsAbs(keyPath) {
			return errors.New("the wake key file path must be absolute")
		}
		if _, err := readPrivate(keyPath); err != nil {
			return errors.New("could not read the private mailbox wake key")
		}
	}
	return nil
}

func takeLock(dir string) (func(), error) {
	info, err := os.Lstat(dir)
	if err != nil || !info.IsDir() || info.Mode().Perm()&0o077 != 0 {
		return nil, errors.New("the connector state directory must be private")
	}
	file, err := os.OpenFile(filepath.Join(dir, "setup.lock"), os.O_RDWR|os.O_CREATE, 0o600)
	if err != nil {
		return nil, err
	}
	if err := syscall.Flock(int(file.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		file.Close()
		return nil, errors.New("another setup or uninstall is running")
	}
	return func() { file.Close() }, nil
}

func setup(ctx context.Context, dir string, c config, reload bool) error {
	var err error
	c.Origin, err = validateOrigin(c.Origin, c.DevHTTP)
	if err != nil {
		return err
	}
	dir, err = filepath.Abs(dir)
	if err != nil {
		return err
	}
	if err := detect(&c); err != nil {
		return err
	}
	if c.Harness == "hermes" && !reload && !c.Foreground {
		return errors.New("verify the Hermes gateway is idle, then pass --reload")
	}
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return err
	}
	unlock, err := takeLock(dir)
	if err != nil {
		return err
	}
	defer unlock()
	path := filepath.Join(dir, "pairing.json")
	prior, err := readConfig(dir)
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		return err
	}
	if prior.Harness != "" &&
		(prior.Origin != c.Origin || prior.Harness != c.Harness || prior.HermesHome != c.HermesHome ||
			(prior.ServiceMode == serviceForeground) != c.Foreground) {
		return errors.New("this installation uses a different origin, profile or service mode")
	}
	c.ServiceMode = chooseServiceMode(ctx, c.Foreground, prior.ServiceMode, runLocal)
	c.GatewayRestart = prior.GatewayRestart
	rawCode, err := io.ReadAll(io.LimitReader(os.Stdin, 130))
	if err != nil || len(rawCode) >= 130 {
		return errors.New("invalid pairing code on stdin")
	}
	code := strings.TrimSpace(string(rawCode))
	if code == "" && prior.Socket == "" {
		return errors.New("provide a one-time pairing code on stdin")
	}
	if code == "" && prior.Agent != "" && !c.Foreground &&
		c.WakeURL == prior.WakeURL && c.WakeKeyFile == prior.WakeKeyFile && binaryCurrent(dir) &&
		daemonRunning(ctx, dir, prior.ServiceMode) && status(ctx, prior) == nil {
		if prior.ServiceMode == serviceDetached {
			if err := ensureCron(ctx, dir); err != nil {
				return err
			}
		}
		return reportStatus(ctx, dir, prior)
	}
	c.pairing = prior.pairing
	c.Agent = prior.Agent
	if code != "" {
		p, err := redeem(c.Origin, c.Harness, code)
		if err != nil {
			return err
		}
		c.pairing = p
		c.Agent = ""
	}
	if err := writeJSON(path, c); err != nil {
		return err
	}
	if err := installBinary(dir); err != nil {
		return err
	}
	var hermesPending bool
	if c.Harness == "hermes" {
		if err := applyHermes(c, dir, false); err != nil {
			return err
		}
		if reload {
			c.GatewayRestart = reloadGateway(ctx, c)
		}
		if reload {
			hermesPending = c.GatewayRestart != "" && c.GatewayRestart != reloadMCPInstruction
		} else if err := waitForHermes(ctx, c); err != nil {
			return err
		}
		if _, err := hermesCommand(ctx, c, "mcp", "test", "demarly"); err != nil {
			return err
		}
	}
	c.Agent, err = mcpRegister(c)
	if err != nil {
		return err
	}
	if err := writeJSON(path, c); err != nil {
		return err
	}
	if c.Foreground {
		conn, err := dial(ctx, c, instanceID(), true)
		if err != nil {
			return err
		}
		conn.Close()
	} else {
		if c.ServiceMode == serviceSystemd {
			fallback, err := installSystemd(ctx, dir)
			if err != nil {
				if prior.ServiceMode != "" || !fallback {
					return fmt.Errorf("could not start the user systemd service: %w", err)
				}
				fmt.Fprintln(os.Stderr, "The user systemd service could not be installed. Starting the detached connector.")
				c.ServiceMode = serviceDetached
				if err := writeJSON(path, c); err != nil {
					return err
				}
			}
		}
		if c.ServiceMode == serviceDetached {
			if err := restartDetached(ctx, dir); err != nil {
				return fmt.Errorf("no user systemd service is configured and detached startup failed: %w", err)
			}
		}
		if err := waitForDaemon(ctx, dir, c.ServiceMode); err != nil {
			return err
		}
		if !hermesPending {
			if err := waitForStatus(ctx, c); err != nil {
				return err
			}
		}
	}
	printGatewayRestart(c)
	if hermesPending {
		fmt.Printf("%s %s paired. Hermes Runs API is unavailable.\n", c.Harness, c.Agent)
		if !c.Foreground {
			fmt.Println("The connector daemon is running and will connect when the Hermes Runs API becomes available.")
		}
		return nil
	}
	mode := "connected"
	if c.Foreground {
		mode = "connection verified"
	}
	fmt.Printf("%s %s %s\n", c.Harness, c.Agent, mode)
	return nil
}

// binaryCurrent reports whether the installed connector is the program running now. A newer
// verified download run as `setup` with no code must replace and restart an online connector.
func binaryCurrent(dir string) bool {
	source, err := os.Executable()
	if err != nil {
		return true
	}
	binary := filepath.Join(dir, "demarly-vps")
	if source == binary {
		return true
	}
	running, err := os.ReadFile(source)
	if err != nil {
		return true
	}
	installed, err := os.ReadFile(binary)
	return err == nil && bytes.Equal(running, installed)
}

func installBinary(dir string) error {
	source, err := os.Executable()
	if err != nil {
		return err
	}
	binary := filepath.Join(dir, "demarly-vps")
	if source == binary {
		return nil
	}
	body, err := os.ReadFile(source)
	if err != nil {
		return err
	}
	return secureWrite(binary, body, 0o700)
}

type localRunner func(ctx context.Context, env []string, input string, name string, args ...string) (string, error)

func runLocal(ctx context.Context, env []string, input string, name string, args ...string) (string, error) {
	bounded, cancel := context.WithTimeout(ctx, 40*time.Second)
	defer cancel()
	command := exec.CommandContext(bounded, name, args...)
	command.Env = env
	command.Stdin = strings.NewReader(input)
	command.WaitDelay = 2 * time.Second
	body, err := command.Output()
	if err != nil {
		var exit *exec.ExitError
		if errors.As(err, &exit) {
			body = append(append(body, '\n'), exit.Stderr...)
		}
		return string(body), fmt.Errorf("%s %s failed: %w", name, strings.Join(args, " "), err)
	}
	return string(body), nil
}

func hermesCommand(ctx context.Context, c config, args ...string) (string, error) {
	env := append(os.Environ(), "HERMES_HOME="+c.HermesHome)
	return runLocal(ctx, env, "", "hermes", args...)
}

func reloadGateway(ctx context.Context, c config) string {
	return gatewayAction(ctx, c, newHermes(c).probe, func(args ...string) (string, error) {
		return hermesCommand(ctx, c, args...)
	}, func() error { return waitForHermes(ctx, c) })
}

func gatewayAction(ctx context.Context, c config, probe func(context.Context) error,
	cli func(...string) (string, error), verifyRestart func() error) string {
	if err := probe(ctx); err == nil {
		return reloadMCPInstruction
	} else if reason := runsConfigurationIssue(err); reason != "" {
		return reason
	}
	status, _ := cli("gateway", "status")
	if systemGateway(status) {
		return restartSystemGateway
	}
	output, err := cli("gateway", "restart", "--detach")
	if systemGateway(output) {
		return restartSystemGateway
	}
	if err == nil {
		if err := verifyRestart(); err == nil {
			return ""
		} else if reason := runsConfigurationIssue(err); reason != "" {
			return reason
		}
	}
	cliPath, err := exec.LookPath("hermes")
	if err != nil {
		cliPath = "hermes"
	}
	profile := shellQuote("HERMES_HOME=" + c.HermesHome)
	command := shellQuote(cliPath) + " gateway restart --detach"
	return "After the current Hermes run finishes, restart the active user gateway from a separate shell or job as the same Linux user. " +
		"With user systemd, run `systemd-run --user --collect --setenv=" + profile + " -- " + command + "`. " +
		"For a manually launched gateway, run `nohup setsid env " + profile + " " + command + " </dev/null >/dev/null 2>&1 &`. " +
		"Then run demarly-vps status to confirm the Runs API came online."
}

func systemGateway(output string) bool {
	lower := strings.ToLower(output)
	for _, marker := range []string{"requires root", "system-wide service", "interactive authentication required",
		"system gateway service is running", "system gateway service is stopped"} {
		if strings.Contains(lower, marker) {
			return true
		}
	}
	return false
}

func runsConfigurationIssue(err error) string {
	var status httpFailure
	if errors.As(err, &status) && (status == http.StatusUnauthorized || status == http.StatusForbidden) {
		return "Hermes rejected the Runs API key. Verify that setup is using the active profile and its API_SERVER_KEY, then run demarly-vps status."
	}
	return ""
}

const reloadMCPInstruction = "The Hermes Runs API is reachable. To load the Demarly MCP entry, send /reload-mcp in a Hermes chat."
const restartSystemGateway = "Ask the VPS host operator to restart the system Hermes gateway service for this profile. Then run demarly-vps status."

func printGatewayRestart(c config) {
	if c.GatewayRestart == reloadMCPInstruction {
		fmt.Fprintln(os.Stderr, c.GatewayRestart)
	} else if c.GatewayRestart != "" {
		fmt.Fprintln(os.Stderr, "Hermes Runs API is unavailable.", c.GatewayRestart)
	}
}

func waitForHermes(ctx context.Context, c config) error {
	h := newHermes(c)
	wait, cancel := context.WithTimeout(ctx, 20*time.Second)
	defer cancel()
	for {
		err := h.probe(wait)
		if err == nil {
			return nil
		}
		select {
		case <-wait.Done():
			return err
		case <-time.After(time.Second):
		}
	}
}

func unitPath() (string, error) {
	dir, err := os.UserConfigDir()
	return filepath.Join(dir, "systemd", "user", unitName), err
}

func systemctl(ctx context.Context, args ...string) error {
	_, err := runLocal(ctx, nil, "", "systemctl", append([]string{"--user"}, args...)...)
	return err
}

func unitQuote(path string) string {
	return strings.ReplaceAll(strconv.Quote(path), "%", "%%")
}

func unitStartLine(dir string) string {
	return "ExecStart=:" + unitQuote(filepath.Join(dir, "demarly-vps")) +
		" run --state-dir " + unitQuote(dir)
}

func ownsUnit(body []byte, dir string) bool {
	return strings.HasPrefix(string(body), "# Managed by demarly-vps\n") &&
		strings.Contains(string(body), "\n"+unitStartLine(dir)+"\n")
}

// The first result says whether it is safe to start detached after this failure.
func installSystemd(ctx context.Context, dir string) (bool, error) {
	path, err := unitPath()
	if err != nil {
		return true, err
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return true, err
	}
	current, _, err := optionalFile(path)
	if err != nil {
		return false, err
	}
	if current != nil && !ownsUnit(current, dir) {
		return true, errors.New("the connector unit path is already occupied")
	}
	unit := "# Managed by demarly-vps\n[Unit]\nDescription=Demarly VPS connector\n" +
		"[Service]\nType=simple\n" + unitStartLine(dir) +
		"\nRestart=on-failure\nRestartPreventExitStatus=78\nRestartSec=3\nTimeoutStopSec=30\nUMask=0077\n" +
		"NoNewPrivileges=true\n[Install]\nWantedBy=default.target\n"
	if err := secureWrite(path, []byte(unit), 0o644); err != nil {
		return current == nil, err
	}
	if err := systemctl(ctx, "daemon-reload"); err != nil {
		if current != nil {
			return false, err
		}
		cleanup := os.Remove(path)
		return cleanup == nil, errors.Join(err, cleanup)
	}
	if err := systemctl(ctx, "enable", unitName); err != nil {
		if current != nil {
			return false, err
		}
		cleanup := removeSystemd(ctx, path, false)
		return cleanup == nil, errors.Join(err, cleanup)
	}
	if err := systemctl(ctx, "restart", unitName); err != nil {
		if current != nil {
			return false, err
		}
		cleanup := removeSystemd(ctx, path, true)
		return cleanup == nil, errors.Join(err, cleanup)
	}
	return false, nil
}

func removeSystemd(ctx context.Context, path string, started bool) error {
	args := []string{"--no-reload", "disable", unitName}
	if started {
		args = []string{"--no-reload", "disable", "--now", unitName}
	}
	if err := systemctl(ctx, args...); err != nil {
		return err
	}
	if err := os.Remove(path); err != nil {
		return err
	}
	return systemctl(ctx, "daemon-reload")
}

func status(ctx context.Context, c config) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, c.Origin+"/api/vps/status/"+c.Link, nil)
	if err != nil {
		return err
	}
	req.Header.Set("Authorization", "Bearer "+c.Socket)
	res, err := client(5 * time.Second).Do(req)
	if err != nil {
		return errors.New("Demarly status is unavailable")
	}
	defer res.Body.Close()
	if res.StatusCode == 401 || res.StatusCode == 403 {
		return errFenced
	}
	var status struct {
		Online bool   `json:"online"`
		Agent  string `json:"agent_id"`
	}
	if res.StatusCode != 200 || json.NewDecoder(io.LimitReader(res.Body, 4096)).Decode(&status) != nil ||
		!status.Online || status.Agent != c.Agent {
		return errors.New("VPS connector is offline")
	}
	return nil
}

func reportStatus(ctx context.Context, dir string, c config) error {
	running := daemonRunning(ctx, dir, c.ServiceMode)
	state := "stopped"
	if running {
		state = "running"
	}
	fmt.Printf("Service mode: %s. Daemon: %s.\n", c.ServiceMode, state)
	if err := status(ctx, c); err != nil {
		if running && c.Harness == "hermes" && !errors.Is(err, errFenced) && newHermes(c).probe(ctx) != nil {
			if c.GatewayRestart == reloadMCPInstruction || c.GatewayRestart == "" {
				fmt.Fprintln(os.Stderr, "Hermes Runs API is unavailable.")
			} else {
				printGatewayRestart(c)
			}
		}
		return err
	}
	if c.GatewayRestart == reloadMCPInstruction {
		printGatewayRestart(c)
	}
	if !running {
		return errors.New("the local connector daemon is stopped")
	}
	fmt.Printf("%s %s connected\n", c.Harness, c.Agent)
	return nil
}

func waitForDaemon(ctx context.Context, dir string, mode serviceMode) error {
	wait, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	for !daemonRunning(wait, dir, mode) {
		select {
		case <-wait.Done():
			return fmt.Errorf("the %s connector daemon did not start", mode)
		case <-time.After(100 * time.Millisecond):
		}
	}
	return nil
}

func waitForStatus(ctx context.Context, c config) error {
	wait, cancel := context.WithTimeout(ctx, 20*time.Second)
	defer cancel()
	for {
		err := status(wait, c)
		if err == nil || errors.Is(err, errFenced) {
			return err
		}
		select {
		case <-wait.Done():
			return err
		case <-time.After(time.Second):
		}
	}
}

func uninstall(ctx context.Context, dir string) error {
	dir, err := filepath.Abs(dir)
	if err != nil {
		return err
	}
	if _, err := os.Stat(dir); errors.Is(err, os.ErrNotExist) {
		return nil
	}
	unlock, err := takeLock(dir)
	if err != nil {
		return err
	}
	defer unlock()
	c, err := readConfig(dir)
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		return err
	}
	if c.ServiceMode == serviceDetached {
		if err := uninstallDetached(ctx, dir); err != nil {
			return err
		}
	}
	if c.ServiceMode == serviceSystemd {
		path, err := unitPath()
		if err != nil {
			return err
		}
		content, _, err := optionalFile(path)
		if err != nil {
			return err
		}
		if ownsUnit(content, dir) {
			if err := removeSystemd(ctx, path, true); err != nil {
				return err
			}
		}
	}
	if c.ServiceMode == serviceForeground {
		if err := stopDetached(ctx, dir); err != nil {
			return err
		}
	}
	if c.Harness == "hermes" {
		if err := applyHermes(c, dir, true); err != nil {
			return err
		}
	}
	for _, name := range []string{
		"pairing.json", "hermes-entries.json", "demarly-vps", daemonLog, daemonPID, supervisorPID, fenceFile, cronMarker,
		admissionLedger,
	} {
		if err := os.Remove(filepath.Join(dir, name)); err != nil && !errors.Is(err, os.ErrNotExist) {
			return err
		}
	}
	fmt.Println("VPS connector removed from this host")
	return nil
}
