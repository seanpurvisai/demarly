package main

import (
	"bytes"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"gopkg.in/yaml.v3"
)

type entry struct {
	Original  *string `json:"original"`
	Installed string  `json:"installed"`
}

type backup struct {
	Home string           `json:"home"`
	YAML map[string]entry `json:"yaml"`
	Env  map[string]entry `json:"env"`
}

func optionalFile(path string) ([]byte, os.FileMode, error) {
	info, err := os.Lstat(path)
	if errors.Is(err, os.ErrNotExist) {
		return nil, 0o600, nil
	}
	if err != nil {
		return nil, 0, err
	}
	if !info.Mode().IsRegular() {
		return nil, 0, errors.New("configuration path must be a regular file")
	}
	body, err := os.ReadFile(path)
	return body, info.Mode().Perm(), err
}

func envKey(line string) (string, string, bool) {
	line = strings.TrimSpace(line)
	line = strings.TrimSpace(strings.TrimPrefix(line, "export "))
	key, value, ok := strings.Cut(line, "=")
	if !ok || strings.HasPrefix(key, "#") {
		return "", "", false
	}
	value = strings.TrimSpace(value)
	if len(value) >= 2 && ((value[0] == '"' && value[len(value)-1] == '"') ||
		(value[0] == '\'' && value[len(value)-1] == '\'')) {
		value = value[1 : len(value)-1]
	} else if raw, _, ok := strings.Cut(value, " #"); ok {
		value = strings.TrimSpace(raw)
	}
	return strings.TrimSpace(key), value, true
}

func envValues(data []byte) map[string]string {
	values := make(map[string]string)
	for _, line := range strings.Split(string(data), "\n") {
		if key, value, ok := envKey(line); ok {
			values[key] = value
		}
	}
	return values
}

func editEnv(data []byte, entries map[string]entry, restore bool) ([]byte, error) {
	lines := strings.Split(strings.TrimSuffix(string(data), "\n"), "\n")
	if len(data) == 0 {
		lines = nil
	}
	for key, edit := range entries {
		index := -1
		var current *string
		for i, line := range lines {
			if name, _, ok := envKey(line); ok && name == key {
				if index >= 0 {
					return nil, fmt.Errorf("duplicate Hermes setting %s", key)
				}
				index = i
				current = &lines[i]
			}
		}
		value := &edit.Installed
		if restore {
			if !sameEntry(current, value) {
				continue
			}
			value = edit.Original
		} else if !sameEntry(current, value) && !sameEntry(current, edit.Original) {
			return nil, fmt.Errorf("Hermes setting %s was changed outside setup", key)
		}
		switch {
		case index >= 0 && value == nil:
			lines = append(lines[:index], lines[index+1:]...)
		case index >= 0:
			lines[index] = *value
		case value != nil:
			lines = append(lines, *value)
		}
	}
	if len(lines) == 0 {
		return nil, nil
	}
	return []byte(strings.Join(lines, "\n") + "\n"), nil
}

func sameEntry(a, b *string) bool {
	if a == nil || b == nil {
		return a == b
	}
	return *a == *b
}

func yamlRoot(data []byte) (*yaml.Node, error) {
	if len(bytes.TrimSpace(data)) == 0 {
		return &yaml.Node{Kind: yaml.MappingNode, Tag: "!!map"}, nil
	}
	var document yaml.Node
	dec := yaml.NewDecoder(bytes.NewReader(data))
	if err := dec.Decode(&document); err != nil || len(document.Content) != 1 ||
		document.Content[0].Kind != yaml.MappingNode {
		return nil, errors.New("Hermes config must be a YAML mapping")
	}
	var extra yaml.Node
	if dec.Decode(&extra) == nil {
		return nil, errors.New("Hermes config uses multiple YAML documents")
	}
	return document.Content[0], nil
}

func findKey(node *yaml.Node, key string) (int, error) {
	if node.Kind != yaml.MappingNode {
		return -1, errors.New("Hermes config entry is not a writable YAML mapping")
	}
	index := -1
	for i := 0; i < len(node.Content); i += 2 {
		if node.Content[i].Value == "<<" {
			return -1, errors.New("Hermes config entry uses a YAML merge")
		}
		if node.Content[i].Value == key {
			if index != -1 {
				return -1, errors.New("Hermes config contains duplicate keys")
			}
			index = i
		}
	}
	return index, nil
}

func yamlEntry(root *yaml.Node, keys []string) (*string, error) {
	for _, key := range keys {
		i, err := findKey(root, key)
		if i < 0 || err != nil {
			return nil, err
		}
		root = root.Content[i+1]
	}
	if root.Kind == yaml.AliasNode || root.Anchor != "" {
		return nil, errors.New("Hermes config entry uses a YAML anchor")
	}
	content, err := yaml.Marshal(root)
	value := string(content)
	return &value, err
}

func setYAML(root *yaml.Node, path []string, value *string) error {
	key := path[0]
	index, err := findKey(root, key)
	if err != nil {
		return err
	}
	if len(path) == 1 && value == nil {
		if index >= 0 {
			root.Content = append(root.Content[:index], root.Content[index+2:]...)
		}
		return nil
	}
	var node *yaml.Node
	if index >= 0 {
		node = root.Content[index+1]
	} else {
		node = &yaml.Node{Kind: yaml.MappingNode, Tag: "!!map"}
		root.Content = append(root.Content, &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!str", Value: key}, node)
	}
	if len(path) > 1 {
		return setYAML(node, path[1:], value)
	}
	var doc yaml.Node
	if err := yaml.Unmarshal([]byte(*value), &doc); err != nil || len(doc.Content) != 1 {
		return errors.New("invalid Hermes entry backup")
	}
	*node = *doc.Content[0]
	return nil
}

func formattedYAML(value any) string {
	body, _ := yaml.Marshal(value)
	return string(body)
}

func planHermes(c config, dir string, env []byte, root *yaml.Node) (backup, error) {
	plan := backup{Home: c.HermesHome, YAML: make(map[string]entry), Env: make(map[string]entry)}
	demarly := []string{"mcp_servers", "demarly"}
	entryBefore, err := yamlEntry(root, demarly)
	if err != nil {
		return plan, err
	}
	desired := formattedYAML(map[string]any{
		"command": filepath.Join(dir, "demarly-vps"),
		"args":    []string{"mcp-stdio", "--state-dir", dir},
	})
	plan.YAML["mcp_servers.demarly"] = entry{Original: entryBefore, Installed: desired}
	disabled, err := yamlEntry(root, []string{"gateway", "api_server", "enabled"})
	if err != nil {
		return plan, err
	}
	if disabled != nil && strings.TrimSpace(*disabled) == "false" {
		plan.YAML["gateway.api_server.enabled"] = entry{Original: disabled, Installed: "true\n"}
	}
	values := envValues(env)
	if host := values["API_SERVER_HOST"]; host != "" && host != "127.0.0.1" {
		return plan, errors.New("the active Hermes API_SERVER_HOST must be 127.0.0.1")
	}
	if port := values["API_SERVER_PORT"]; port != "" && port != "8642" {
		return plan, errors.New("the active Hermes API_SERVER_PORT must be 8642")
	}
	desiredEnv := map[string]string{"API_SERVER_ENABLED": "true", "API_SERVER_HOST": "127.0.0.1", "API_SERVER_PORT": "8642"}
	if values["API_SERVER_KEY"] == "" {
		key := os.Getenv("API_SERVER_KEY")
		if key == "" {
			var secret [32]byte
			_, _ = rand.Read(secret[:])
			key = hex.EncodeToString(secret[:])
		}
		if strings.ContainsAny(key, "\r\n# \"'") {
			return plan, errors.New("set API_SERVER_KEY in the active profile's private .env")
		}
		desiredEnv["API_SERVER_KEY"] = key
	}
	for _, line := range strings.Split(string(env), "\n") {
		key, _, ok := envKey(line)
		if desired, touches := desiredEnv[key]; ok && touches {
			if values[key] != desired {
				plan.Env[key] = entry{Original: &line, Installed: key + "=" + desired}
			}
			delete(desiredEnv, key)
		}
	}
	for key, value := range desiredEnv {
		plan.Env[key] = entry{Installed: key + "=" + value}
	}
	return plan, nil
}

func applyHermes(c config, dir string, restore bool) error {
	yamlPath := filepath.Join(c.HermesHome, "config.yaml")
	envPath := filepath.Join(c.HermesHome, ".env")
	backupPath := filepath.Join(dir, "hermes-entries.json")
	yamlBody, yamlMode, err := optionalFile(yamlPath)
	if err != nil {
		return err
	}
	root, err := yamlRoot(yamlBody)
	if err != nil {
		return err
	}
	env, _, err := optionalFile(envPath)
	if err != nil {
		return err
	}
	var plan backup
	stored, err := readPrivate(backupPath)
	switch {
	case err == nil:
		if json.Unmarshal(stored, &plan) != nil || plan.Home != c.HermesHome {
			return errors.New("Hermes entry backup does not match the active profile")
		}
	case errors.Is(err, os.ErrNotExist) && restore:
		return nil
	case errors.Is(err, os.ErrNotExist):
		plan, err = planHermes(c, dir, env, root)
		if err != nil {
			return err
		}
		if err := writeJSON(backupPath, plan); err != nil {
			return err
		}
	default:
		return err
	}
	// Uninstall removes only the Demarly MCP entry. The Runs API settings (key, loopback listener,
	// enabled flag) stay: the running gateway may have loaded them, and removing or regenerating the
	// key would make a later re-pair present a key the gateway rejects until an operator restarts it.
	afterEnv := env
	if !restore {
		afterEnv, err = editEnv(env, plan.Env, false)
		if err != nil {
			return err
		}
	}
	changed := false
	for path, edit := range plan.YAML {
		if restore && path != "mcp_servers.demarly" {
			continue
		}
		keys := strings.Split(path, ".")
		current, err := yamlEntry(root, keys)
		if err != nil {
			return err
		}
		value := &edit.Installed
		if restore && path != "mcp_servers.demarly" {
			continue
		}
		if restore {
			if !sameEntry(current, value) {
				continue
			}
			value = edit.Original
		} else if !sameEntry(current, value) && !sameEntry(current, edit.Original) {
			return errors.New("the Hermes Demarly configuration was changed outside setup")
		}
		if !sameEntry(current, value) {
			if err := setYAML(root, keys, value); err != nil {
				return err
			}
			changed = true
		}
	}
	if changed {
		updated, err := yaml.Marshal(root)
		if err != nil {
			return err
		}
		if err := secureWrite(yamlPath, updated, yamlMode); err != nil {
			return err
		}
	}
	if !bytes.Equal(env, afterEnv) {
		return secureWrite(envPath, afterEnv, 0o600)
	}
	return nil
}
