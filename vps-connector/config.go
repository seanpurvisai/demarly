package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"time"
)

const fallbackHermes = "http://127.0.0.1:8642"

type pairing struct {
	Link      string `json:"link_public_id"`
	Socket    string `json:"socket_token"`
	MCP       string `json:"mcp_token"`
	SocketURL string `json:"websocket_path"`
	MCPURL    string `json:"mcp_path"`
}

type config struct {
	pairing
	Origin         string      `json:"origin"`
	Harness        string      `json:"harness"`
	HermesHome     string      `json:"hermes_home,omitempty"`
	Agent          string      `json:"agent_id,omitempty"`
	WakeURL        string      `json:"wake_url,omitempty"`
	WakeKeyFile    string      `json:"wake_key_file,omitempty"`
	DevHTTP        bool        `json:"dev_http,omitempty"`
	Foreground     bool        `json:"foreground,omitempty"`
	ServiceMode    serviceMode `json:"service_mode,omitempty"`
	GatewayRestart string      `json:"gateway_restart,omitempty"`
}

func configDir() (string, error) {
	dir, err := os.UserConfigDir()
	return filepath.Join(dir, "demarly-vps"), err
}

func validateOrigin(raw string, dev bool) (string, error) {
	u, err := url.Parse(raw)
	if err != nil || u.Hostname() == "" || u.User != nil || u.RawQuery != "" || u.ForceQuery ||
		u.Fragment != "" || (u.Path != "" && u.Path != "/") {
		return "", errors.New("provide a valid Demarly origin")
	}
	host := u.Hostname()
	local := host == "localhost" || host == "127.0.0.1" || host == "::1" || host == "host.docker.internal"
	if u.Scheme != "https" && !(dev && local && u.Scheme == "http") {
		return "", errors.New("the Demarly origin requires HTTPS")
	}
	return u.Scheme + "://" + u.Host, nil
}

func validatePairing(p pairing) error {
	if !strings.HasPrefix(p.Link, "lnk_") || strings.ContainsAny(p.Link, "/?#\\") ||
		!strings.HasPrefix(p.Socket, "dvs_") || !strings.HasPrefix(p.MCP, "dml_") ||
		p.SocketURL != "/api/vps/ws/"+p.Link || p.MCPURL != "/mcp/l/"+p.Link {
		return errors.New("invalid enrollment data")
	}
	return nil
}

func secureWrite(path string, data []byte, mode os.FileMode) error {
	file, err := os.CreateTemp(filepath.Dir(path), ".demarly-vps-*")
	if err != nil {
		return err
	}
	defer os.Remove(file.Name())
	defer file.Close()
	if err = file.Chmod(mode.Perm()); err != nil {
		return err
	}
	if _, err = file.Write(data); err != nil {
		return err
	}
	if err = file.Sync(); err != nil {
		return err
	}
	if err = file.Close(); err != nil {
		return err
	}
	return os.Rename(file.Name(), path)
}

func readPrivate(path string) ([]byte, error) {
	file, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	info, err := file.Stat()
	if err != nil || !info.Mode().IsRegular() || info.Mode().Perm()&0o077 != 0 {
		return nil, errors.New("private state requires an owner-only regular file")
	}
	if info.Size() > 1<<20 {
		return nil, errors.New("private state exceeds the size limit")
	}
	return io.ReadAll(io.LimitReader(file, 1<<20))
}

func writeJSON(path string, value any) error {
	body, err := json.Marshal(value)
	if err != nil {
		return err
	}
	return secureWrite(path, body, 0o600)
}

func readConfig(dir string) (config, error) {
	var c config
	body, err := readPrivate(filepath.Join(dir, "pairing.json"))
	if err != nil {
		return c, err
	}
	if err := json.Unmarshal(body, &c); err != nil {
		return c, errors.New("invalid local pairing file")
	}
	if c.ServiceMode == "" {
		c.ServiceMode = serviceSystemd
		if c.Foreground {
			c.ServiceMode = serviceForeground
		}
	}
	switch c.ServiceMode {
	case serviceSystemd, serviceDetached, serviceForeground:
	default:
		return c, errors.New("invalid local connector service mode")
	}
	if _, err := validateOrigin(c.Origin, c.DevHTTP); err != nil {
		return c, err
	}
	if c.Harness == "mailbox" {
		if err := validateWake(c.WakeURL, ""); err != nil {
			return c, err
		}
	}
	return c, validatePairing(c.pairing)
}

func client(timeout time.Duration) *http.Client {
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.Proxy = nil
	transport.ResponseHeaderTimeout = 10 * time.Second
	return &http.Client{
		Timeout: timeout, Transport: transport,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
}

func redeem(origin, harness, code string) (pairing, error) {
	var p pairing
	body, _ := json.Marshal(map[string]string{"code": code, "harness": harness})
	response, err := client(15*time.Second).Post(origin+"/api/vps/redeem", "application/json", bytes.NewReader(body))
	if err != nil {
		return p, errors.New("pairing endpoint could not be reached")
	}
	defer response.Body.Close()
	if response.StatusCode != http.StatusOK {
		return p, fmt.Errorf("pairing rejected (HTTP %d)", response.StatusCode)
	}
	if err := json.NewDecoder(io.LimitReader(response.Body, 16384)).Decode(&p); err != nil {
		return p, errors.New("invalid pairing response")
	}
	return p, validatePairing(p)
}
